"""Run the existing native tests under AddressSanitizer+UBSan or ThreadSanitizer and collect the distinct reports.

    python scripts/sanitize/run.py asan|tsan OUT [-j N] [-k TEST_PATTERN] [tests/test_x.py ...]

OUT must be new. Nothing in the tests is edited; see README.md. The exit status is 0 when every module ran and no report was left
after the suppressions; reports never change the exit status of the tested programs, so a failed test is a separate result.
"""
import argparse
import gzip
import hashlib
import json
import os
import re
import subprocess
import sys
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
FRAME = re.compile(r'^\s*#\d+ (?:0x[0-9a-f]+ in )?(.*?)(?: ((?:/|[\w.]+/)[^\s:]*):(\d+)(?::\d+)?)?(?: \([^()]*\+0x[0-9a-f]+\).*)?$')
ACCESS = re.compile(r'(?i)^(previous )?(atomic )?(read|write) of|Mutex M\d+ (previously )?acquired')
UB = re.compile(r'^(\S+?):(\d+):(\d+): runtime error: (.*)$')
HEAD = re.compile(r'(?:ERROR|WARNING): (?:Address|Thread|Leak)Sanitizer: (.*)')


def options(mode, prefix):
    supp = HERE / f'{mode}.supp'
    if mode == 'tsan':
        return {'TSAN_OPTIONS': 'exitcode=0:halt_on_error=0:history_size=4:second_deadlock_stack=1:'
                                f'log_path={prefix}:suppressions={supp}'}
    ubsan = HERE / 'ubsan.supp'
    return {'ASAN_OPTIONS': 'halt_on_error=0:detect_leaks=0:detect_stack_use_after_return=1:strict_init_order=1:'
                            f'check_initialization_order=1:log_path={prefix}',
            'UBSAN_OPTIONS': f'print_stacktrace=1:halt_on_error=0:log_path={prefix}:suppressions={ubsan}'}


class Sources:
    """Maps a line of a generated translation unit back to the line of anyps3/*.py or tests/*.py that contains its text."""

    def __init__(self, directory):
        self.directory, self.cache = directory, {}
        self.index = defaultdict(list)
        for base in ('anyps3', 'tests'):
            for path in sorted((ROOT / base).rglob('*.py')):
                for number, text in enumerate(path.read_text().splitlines(), 1):
                    if len(text.strip()) > 5:
                        self.index[text.strip()].append(f'{path.relative_to(ROOT)}:{number}')

    def line(self, path, number):
        path = os.path.realpath(ROOT / path)
        if path not in self.cache:
            kept = self.directory / (hashlib.sha256(path.encode()).hexdigest()[:24] + '.gz')
            self.cache[path] = gzip.decompress(kept.read_bytes()).decode(errors='replace').splitlines() if kept.exists() else None
        lines = self.cache[path]
        return lines[number - 1].strip() if lines and number <= len(lines) else None

    def locate(self, path, number):
        text = self.line(path, number)
        if text is None:
            return None, None
        found = self.index.get(text, [])
        return (found[0] if found else 'generated'), text


def split(text):
    """Yield the single reports of one log file."""
    block = []
    for line in text.splitlines():
        if UB.match(line) or HEAD.search(line):
            if block:
                yield block
            block = [line]
        elif block:
            block.append(line)
    if block:
        yield block


def digest(block, sources):
    """(key, record): two reports are the same finding when their kind and the project frames on top of each stack are the same."""
    ub = UB.match(block[0])
    kind = ub.group(4) if ub else HEAD.search(block[0]).group(1)
    kind = re.sub(r'0x[0-9a-f]+', 'ADDR', re.sub(r' on (unknown )?address .*| \(pid=\d+\)', '', kind))
    if ub:
        kind = 'UB: ' + re.sub(r"-?\d[\d.e+-]*", 'N', kind)
    stacks, current, title, owners, decided = [], None, '', [], True
    for line in block[1:]:
        match = FRAME.match(line)
        if not match:
            if line.strip():
                current = None
                title = line.strip()
            continue
        if current is None:
            current, decided = [], False
            stacks.append((title if len(stacks) or not ub else 'at', current))
        function, path, number = match.groups()
        where, text = sources.locate(path, int(number)) if path else (None, None)
        if not decided and path and '/include/c++/' not in path:   # the first frame that is neither an interceptor nor a C++ header
            decided = True
            if len(owners) < 2 and ACCESS.search(title):
                owners.append('library' if not where else 'test' if where.startswith('tests/') else 'runtime')
        if where:
            current.append((re.sub(r'\(.*', '', function.replace('(anonymous namespace)', 'anon'))[:90], where, text))
    site = sources.locate(ub.group(1), int(ub.group(2))) if ub else (None, None)
    if ub:
        key = (kind, site[0], site[1])
    else:
        short = [tuple((f, w) for f, w, _ in s[:1]) for title, s in stacks if not re.search(r'created by|Mutex|allocated by', title)][:2]
        key = (kind, *sorted(short, key=str))
    owner = 'library' if 'library' in owners else 'test' if 'test' in owners else 'runtime'
    return key, dict(owner=owner, kind=kind, site=site, stacks=[(t, s[:8]) for t, s in stacks], raw='\n'.join(block[:120]))


def collect(out, modules):
    sources, found = Sources(out / 'sources'), {}
    for module in modules:
        for log in sorted((out / 'reports' / module).glob('*')):
            for block in split(log.read_text(errors='replace')):
                key, record = digest(block, sources)
                entry = found.setdefault(repr(key), dict(record, count=0, modules=set()))
                entry['count'] += 1
                entry['modules'].add(module)
    # Runtime findings first. 'test': an access by the test's own code against a running thread; 'library': one made inside a
    # library that is not instrumented, such as the Vulkan driver.
    rank = {'runtime': 0, 'test': 1, 'library': 2}
    entries = sorted(found.values(), key=lambda e: (rank[e['owner']], e['kind'], -e['count']))
    with (out / 'findings.md').open('w') as stream:
        for number, e in enumerate(entries, 1):
            stream.write(f"## {number}. {e['kind']}{'' if e['owner'] == 'runtime' else f" ({e['owner']})"}\n{e['count']}x in {', '.join(sorted(e['modules']))}\n")
            if e['site'][0]:
                stream.write(f"{e['site'][0]}: `{(e['site'][1] or '')[:200]}`\n")
            for title, frames in e['stacks'][:5]:
                stream.write(f'- {title}\n')
                for function, where, text in frames[:6]:
                    stream.write(f"    - {function} @ {where}: `{(text or '')[:170]}`\n")
            stream.write('\n')
    (out / 'findings.json').write_text(json.dumps([dict(e, modules=sorted(e['modules'])) for e in entries], indent=1))
    return entries


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('mode', choices=('asan', 'tsan'))
    parser.add_argument('out', type=Path)
    parser.add_argument('modules', nargs='*')
    parser.add_argument('-j', type=int, default=4)
    parser.add_argument('-k', action='append', default=[])
    parser.add_argument('--collect', action='store_true', help='only analyse the logs of an existing OUT again')
    args = parser.parse_args()
    out = args.out.resolve()
    paths = [Path(p) for p in args.modules] or sorted((ROOT / 'tests').glob('test_*.py'))
    paths = [p.resolve().relative_to(ROOT) for p in paths]
    if args.collect:
        print(len(collect(out, sorted(p.name for p in (out / 'reports').iterdir()))), 'distinct findings')
        return 0
    out.mkdir(parents=True)
    (out / 'sources').mkdir()

    def one(path):
        reports = out / 'reports' / path.stem
        reports.mkdir(parents=True)
        env = dict(os.environ, SDL_AUDIODRIVER='dummy', ANYPS3_AUDIO_SINK='null', ANYPS3_SANITIZE=args.mode,
                   ANYPS3_SANITIZE_SOURCES=str(out / 'sources'), PATH=f"{HERE / 'bin'}:{os.environ['PATH']}",
                   PYTHONDONTWRITEBYTECODE='1', **options(args.mode, reports / 'r'))
        env.pop('ANYPS3_AUDIO_AUDIBLE', None)
        begin = time.monotonic()
        command = [sys.executable, str(HERE / 'child.py'), str(path), *(x for k in args.k for x in ('-k', k))]
        result = subprocess.run(command, cwd=ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors='replace')
        (out / (path.stem + '.log')).write_text(result.stdout)
        ran = re.search(r'Ran (\d+) tests?', result.stdout)
        tail = result.stdout.strip().splitlines()[-1:] or ['']
        return dict(module=path.stem, tests=int(ran.group(1)) if ran else None, status=result.returncode, summary=tail[0],
                    seconds=round(time.monotonic() - begin), logs=len(list(reports.iterdir())))

    results = []
    with ThreadPoolExecutor(args.j) as pool:
        for future in as_completed([pool.submit(one, p) for p in paths]):
            results.append(future.result())
            print(json.dumps(results[-1]), flush=True)
            (out / 'results.json').write_text(json.dumps(sorted(results, key=lambda r: r['module']), indent=1))
    entries = collect(out, sorted(r['module'] for r in results))
    print(f"{len(results)} modules, {sum(r['status'] != 0 for r in results)} with failed tests, {len(entries)} distinct findings: {out / 'findings.md'}")
    return 0 if not entries and all(r['status'] == 0 for r in results) else 1


if __name__ == '__main__':
    raise SystemExit(main())
