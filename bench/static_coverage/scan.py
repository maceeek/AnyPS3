"""Offline coverage of all levels: python -m bench.static_coverage.scan USRDIR EBOOT.elf --output DIR (see README.md)."""
import argparse
from collections import Counter, defaultdict
import json
import os
from pathlib import Path
import shutil
import struct
import tempfile

from . import extract, fragments, harness, recall


def words(data):
    return struct.unpack(f'>{len(data) // 4}I', data)


def example(places):
    p = places[0]
    return f'{p[0]}:{p[1]}@{p[2]:#x}'


def levels(places):
    return sorted({extract.level(p) for p in places})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('usrdir')
    parser.add_argument('executable')
    parser.add_argument('--output', required=True, help='directory for summary.json and the harness (outside git)')
    parser.add_argument('--jobs', type=int, default=8)
    parser.add_argument('--only', nargs='*', help='archive path substrings')
    parser.add_argument('--cache', help='shader cache directory (vk/) for the recall')
    args = parser.parse_args()
    output = Path(args.output)
    output.mkdir(parents=True, exist_ok=True)
    found, paths = extract.collect(args.usrdir, args.executable, args.jobs, args.only)
    binary = harness.build(output / 'build' / 'harness')
    records, owners = [], []
    for (control, code), places in found.fragments.items():
        for variant in range(len(harness.VARIANTS)):
            records.append((harness.F, len(owners), (control, variant, *words(code))))
        owners.append(('F', extract.sha(code), places, control))
    for (code, constants), places in found.vertices.items():
        records.append((harness.V, len(owners), (0, len(code) // 16, *words(code), *(x for r, v in constants for x in (r, *v)))))
        owners.append(('V', extract.sha(code), places, found.headers[extract.sha(code)]))
    for header, places in found.textures.items():
        records.append((harness.T, len(owners), header))
        owners.append(('T', ' '.join(f'{w:08x}' for w in header), places, None))
    glsl = Path(tempfile.mkdtemp(prefix='static-coverage-', dir='/dev/shm'))
    try:
        lines = harness.run(binary, records, args.jobs, glsl)
        recalled = recall.compare(args.cache, glsl) if args.cache else {}
        report(args, output, found, paths, owners, lines, recalled)
    finally:
        shutil.rmtree(glsl)


def report(args, output, found, paths, owners, lines, recalled):
    status, reasons, formats = Counter(), defaultdict(list), Counter()
    opcodes = {'F': Counter(), 'V': Counter()}
    for line in lines:
        kind, variant, ident = line[0][0], line[0][1:], int(line[1])
        _, name, places, extra = owners[ident]
        status[kind + (f' {harness.VARIANTS[int(variant)]}' if variant else ''), line[2]] += 1
        if line[2] != 'ok':
            text = line[-1]
            reasons[line[0], line[3] if kind != 'T' else 'decode', text.split(' | ')[0]].append((name, places, text))
        elif kind == 'T':
            formats[line[3], 'dim' + line[4], 'cube' if line[5] == '1' else '', 'swizzled' if not int(name.split()[1], 16) >> 8 & 0x20 else 'linear'] += len(places)
        if kind == 'V' or variant == '0':
            for op in line[6 if kind == 'F' else 5].split(','):
                if op:
                    opcodes[kind][op] += 1
    summary = {
        'archives': len(paths), 'files': found.files, 'bytes': found.bytes, 'skipped_audio_files': len(found.skipped), 'skipped_audio_bytes': sum(x[2] for x in found.skipped),
        'elf_images_in_archives': found.elves, 'parse_errors': found.errors, 'odd_texture_elements': found.odd_elements[:50], 'texture_like_elsewhere': [[*k, n] for k, n in found.unlisted.items()],
        'unique': {'fragment': len(found.fragments), 'vertex': len(found.vertices), 'texture_headers': len(found.textures)},
        'occurrences': {'fragment': sum(map(len, found.fragments.values())), 'vertex': sum(map(len, found.vertices.values())), 'texture_headers': sum(map(len, found.textures.values()))},
        'status': {f'{k} {s}': n for (k, s), n in sorted(status.items())},
        'opcodes': {k: dict(sorted(v.items(), key=lambda x: -x[1])) for k, v in opcodes.items()},
        'texture_formats': [[*k, n] for k, n in formats.most_common()],
        'vertex_outputs': sorted({f'{o[3][1]:#x}' for o in owners if o[0] == 'V'}),
        'fragment_controls': dict(Counter(f'{o[3]:#x}' for o in owners if o[0] == 'F')),
        'per_level': {}, 'findings': [], 'recall': {},
    }
    per = defaultdict(lambda: [set(), set()])
    for ident, (kind, name, places, _) in enumerate(owners):
        if kind != 'V':
            for lv in levels(places):
                per[lv][kind == 'T'].add(ident)
    summary['per_level'] = {lv: {'fragment': len(a), 'texture_headers': len(b)} for lv, (a, b) in sorted(per.items())}
    for (kind, where, reason), items in sorted(reasons.items(), key=lambda x: -len(x[1])):
        name, places, text = items[0]
        summary['findings'].append({'kind': kind, 'stage': where, 'reason': reason, 'programs': len(items), 'occurrences': sum(len(i[1]) for i in items),
                                    'levels': sorted({lv for i in items for lv in levels(i[1])}), 'example': name, 'at': example(places), 'detail': text})
    flow = [(name, code, places) for (_, code), places in found.fragments.items() for name in [extract.sha(code)] if any(i[1] >= 64 for i in fragments.instructions(code))]
    varying = [(name, places) for name, code, places in flow if fragments.divergent_derivatives(code)]
    masks = {outputs for _, outputs in found.headers.values()}
    lonely = [extract.sha(code) for _, code in found.fragments if not any(fragments.available(fragments.required_outputs(fragments.inputs(code)), m) for m in masks)]
    summary['static_analysis'] = {'fragment_programs_with_flow': len(flow), 'derivative_under_varying_condition': [[n, len(p), levels(p), example(p)] for n, p in varying],
                                  'fragment_programs_no_vertex_program_feeds': lonely}
    for stage, (static, cached, other) in recalled.items():
        hit = [b for b in cached if b in static]
        missed = [cached[b][0] for b in cached if b not in static]
        summary['recall'][stage] = {'cached_modules': sum(map(len, cached.values())), 'distinct_programs': len(cached), 'found_statically': len(hit),
                                    'modules_found': sum(len(cached[b]) for b in hit), 'static_programs': len(static), 'static_used_in_runs': len([b for b in static if b in cached]),
                                    'modules_without_program': len(other), 'missed': [os.path.basename(p) for p in missed]}
    (output / 'summary.json').write_text(json.dumps(summary, indent=1) + '\n')
    print(json.dumps({k: v for k, v in summary.items() if k not in ('per_level',)}, indent=1))


if __name__ == '__main__':
    main()
