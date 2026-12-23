"""SPU entry points that no static analysis sees: learned from a run, recognised by content.

A job kernel jumps into a module from outside (+0x20, +0x24, +0x30 ..., call tables), so its first block is a leader of no
translated source and the interpreter runs until the next one, at every launch.  ANYPS3_SPU_ENTRY_LOG=FILE makes the runtime
count each LS address where the interpreter was entered, keyed by the SHA-256 of the 32 bytes that follow it.  This tool puts the
frequent ones into the profile (`spu_entry_digests`); the next build gives every place of every SPU source whose following
32 bytes have such a digest a leader (spu_block.generate_blocks).  Neither LS nor effective addresses nor code bytes are kept, and
a leader is only an additional entry: each entry validates the bytes it executes, so a wrong or stale digest cannot change a result.

python -m anyps3.spu_entries LOG PROFILE.json [--minimum 64]
"""
import argparse
import hashlib
import json
from pathlib import Path

from .errors import AnyPS3Error

WINDOW = 32


def digest(code):
    return hashlib.sha256(code).hexdigest()[:32]


def check(digests):
    if not isinstance(digests, (list, tuple)) or len(digests) > 100000 or any(
            not isinstance(x, str) or len(x) != 32 or set(x) - set('0123456789abcdef') for x in digests):
        raise AnyPS3Error('Invalid SPU entry digests.')
    return frozenset(digests)


def entry_leaders(base, payload, digests):
    """Addresses in this source whose following WINDOW bytes were observed as an interpreter entry."""
    if not digests:
        return set()
    return {base + i for i in range(0, len(payload) - WINDOW + 1, 4) if digest(payload[i:i + WINDOW]) in digests}


def observed(path):
    """{digest: count}; the runtime appends a line whenever a count doubles, the last one of an entry holds."""
    counts = {}
    for number, line in enumerate(Path(path).read_text().splitlines(), 1):
        fields = line.split()
        try:
            if len(fields) != 4 or fields[0] != 'spu-entry-1' or len(fields[1]) != 2 * WINDOW:
                raise ValueError
            key, count = digest(bytes.fromhex(fields[1])), int(fields[2])
            int(fields[3], 16)
        except ValueError as error:
            raise AnyPS3Error(f'Invalid SPU entry log line {number}.') from error
        counts[key] = max(count, counts.get(key, 0))
    return counts


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('log', type=Path)
    parser.add_argument('profile', type=Path)
    # A scheduler slice may end inside a block and resume there in the interpreter; such places are many and rare.
    parser.add_argument('--minimum', type=int, default=64)
    args = parser.parse_args()
    counts = observed(args.log)
    profile = json.loads(args.profile.read_text())
    before = check(profile.get('spu_entry_digests', []))
    found = {k for k, n in counts.items() if n >= args.minimum}
    profile['spu_entry_digests'] = sorted(before | found)
    args.profile.write_text(json.dumps(profile, indent=2, ensure_ascii=False) + '\n')
    print(f'{len(counts)} entries observed, {len(found)} at least {args.minimum} times, {len(found - before)} new, '
          f'{len(before | found)} in the profile')


if __name__ == '__main__':
    main()
