"""What the PPU and SPU side of the exact program a game build would translate cannot do (nothing is generated or run):
instructions, switch targets, imports, LV2 syscalls, SPU channels, MFC commands and STOP codes without an implementation.

python -m bench.static_coverage.translators EBOOT.elf --firmware DIR --key-file KEY --profile PROFILE --opcodes SPUOpcodes.h -o FILE.json
"""
import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path
import re
import tempfile

from anyps3 import build_game
from anyps3.errors import AnyPS3Error
from anyps3.spu import lift as spu_lift
from anyps3.spu_scan import opcode_table

BCTR = 0x4e800420
SOURCES = ('services', 'lv2_fs_ext', 'lv2_sync_ext', 'lv2_spu_ext', 'lv2_rsx_net_ext')
# What spu.py implements: spu_write_channel, spu_read_channel, spu_channel_count, the MFC commands and spu_stop.
WRITE = {1, 2, 7, 14, 16, 17, 18, 19, 20, 21, 22, 23, 26, 28, 30}
READ = {0, 3, 4, 8, 11, 12, 13, 15, 24, 25, 27, 29}
COMMANDS = {0x20, 0x21, 0x22, 0x24, 0x25, 0x26, 0x40, 0x41, 0x42, 0x44, 0x45, 0x46, 0xb0, 0xb4, 0xd0}
STOPS = {0x1, 0x100, 0x101, 0x102, 0x110, 0x111}


class _Captured(Exception):
    pass


def capture(game, firmware, profile, key):
    """The Program that build_game translates, taken before any C++ is generated."""
    original, result = build_game.compile_program, {}

    def stop(image, **options):
        result['image'], result['program'] = image, original(image, **options)
        raise _Captured

    images = build_game.augment_spu_program

    def spu(*args):
        result['spu'] = images(*args)
        return result['spu']

    build_game.compile_program, build_game.augment_spu_program = stop, spu
    try:
        with tempfile.TemporaryDirectory(dir='/dev/shm') as d:
            build_game.build(game, firmware, profile, key, Path(d) / 'bundle')
    except _Captured:
        pass
    finally:
        build_game.compile_program, build_game.augment_spu_program = original, images
    return result


def signed32(value):
    return value - (1 << 32) if value >> 31 else value


def switch_targets(word, pc, limit=1024):
    """Targets of a GCC switch whose table of signed 32-bit offsets follows its bctr; it ends where the first case begins."""
    base, targets = pc + 4, []
    while len(targets) < limit and base + 4 * len(targets) < min([t for t in targets if t > pc], default=1 << 32):
        offset = signed32(word(base + 4 * len(targets)))
        if offset & 3 or not offset or not -0x20000 < offset < 0x20000:
            break
        targets.append(base + offset)
    return targets


def loads_toc(words):
    """A call through a descriptor or an import stub loads r2 next to its bctr; a switch does not."""
    return any(w >> 26 in (32, 58) and w >> 21 & 31 == 2 for w in words)


def syscall_numbers(operations):
    """sc address -> numbers `li r11,N` can give it, following the control flow backwards inside the function."""
    before = defaultdict(list)
    for pc, inst in operations.items():
        for target in inst.successors:
            before[target].append(pc)
    found = {}
    for pc in (pc for pc, inst in operations.items() if inst.mnemonic == 'sc'):
        numbers, seen, pending = set(), set(), [pc]
        while pending and len(seen) < 4000:
            at = pending.pop()
            for p in before[at]:
                word = operations[p].word
                if p in seen or (p != at - 4 and word >> 26 == 18 and word & 1):
                    continue
                seen.add(p)
                if word >> 16 == 0x3960:
                    numbers.add(word & 0xffff)
                else:
                    pending.append(p)
        found[pc] = numbers
    return found


def implemented_syscalls():
    root = Path(build_game.__file__).parent
    text = ''.join((root / f'{name}.py').read_text() for name in SOURCES)
    return {int(n) for n in re.findall(r'case (\d+):|number==(\d+)', text) for n in n if n} | set(range(707, 726))


def reachable(operations, roots):
    """Address -> predecessor over direct branches and calls. Calls through pointers are not followed, so absence proves nothing."""
    parent, pending = dict.fromkeys(roots), list(roots)
    while pending:
        pc = pending.pop()
        for target in operations[pc].successors if pc in operations else ():
            if target not in parent:
                parent[target] = pc
                pending.append(target)
    return parent


def ppu(image, program):
    operations = {i.address: i for i in program.operations}
    heads, tables = program.block_entries(), {t['dispatch'] for t in program.jump_tables}
    first_module = 0x20000000
    parent = reachable(operations, [pc for pc in operations if pc < first_module])
    exports, spans = {}, []
    for module in program.native_modules:
        functions = [(f['code'], f"{module['name']}.{lib['library']}.{f['nid']}") for lib in module['exports'] for f in lib['functions']]
        exports.update(functions)
        spans.append((min(a for a, _ in functions) & ~0xffff, module['name']))

    def owner(pc):
        return max([(0, 'EBOOT')] + [s for s in spans if s[0] <= pc])[1]

    def place(pc):
        """Where it is and the first firmware export on the direct path from game code."""
        path, at = [], pc
        while pc in parent and at is not None and at >= first_module:
            path += [exports[at]] if at in exports else []
            at = parent[at]
        return {'address': hex(pc), 'module': owner(pc), 'direct_from_game': pc in parent, 'through': path[-1] if path else None}

    word = lambda a: int.from_bytes(image.read_virtual(a, 4), 'big')
    switches = []
    for pc, inst in sorted(operations.items()):
        if inst.word == BCTR and pc not in tables and not loads_toc([operations[pc - 4 * k].word for k in range(1, 9) if pc - 4 * k in operations]):
            targets = set(switch_targets(word, pc))
            missing = sorted(t for t in targets if t not in heads)
            if missing or not targets:
                switches.append({**place(pc), 'targets': len(targets), 'missing': [hex(t) for t in missing]})
    known, syscalls, unknown = implemented_syscalls(), defaultdict(list), []
    for pc, numbers in sorted(syscall_numbers(operations).items()):
        unknown += [] if numbers else [hex(pc)]
        for n in numbers - known:
            syscalls[n].append(place(pc))
    return {'translated_instructions': len(operations), 'jump_tables': len(tables),
            'traps': [{**place(pc), 'reason': why, 'callers': [hex(a) for a, i in operations.items() if pc in i.successors][:4]} for pc, why in sorted(program.traps.items())],
            'switches_with_untranslated_targets': switches,
            'unimplemented_syscalls': {str(n): v for n, v in sorted(syscalls.items())}, 'syscalls_of_unknown_number': unknown}


def spu_words(words, base, names):
    """Findings [(kind, value, address)] of one code range. Data between the code can look like code, hence the neighbour checks."""
    found, name = [], lambda i: names.get(words[i] >> 21, 'UNK') if 0 <= i < len(words) else 'UNK'
    code = lambda i, after: all(name(j) != 'UNK' and (j == i or words[j] >= 1 << 21 or words[j] in STOPS) for j in range(i - 3, i + after))
    for i, word in enumerate(words):
        op, channel, at = name(i), word >> 7 & 127, base + 4 * i
        try:
            spu_lift(at & 0x3fffc, word)
        except AnyPS3Error:
            found.append(('unallocated word' if op == 'UNK' else 'instruction ' + op, None, at))
        if op in ('RDCH', 'WRCH', 'RCHCNT') and not word >> 14 & 127 and code(i, 4):
            if channel not in {'RDCH': READ, 'WRCH': WRITE}.get(op, set(range(128))):
                found.append((op, channel, at))
            if op == 'WRCH' and channel == 21:
                for j in range(i - 1, max(-1, i - 9), -1):     # only an immediate loaded right before the write is certain
                    if words[j] & 127 == word & 127 and name(j) in ('IL', 'ILA'):
                        value = words[j] >> 7 & 0xffff
                        found += [('MFC command', value, at)] if value not in COMMANDS else []
                        break
                    if name(j) not in ('IL', 'ILA', 'WRCH', 'HBR', 'HBRR', 'NOP', 'LNOP'):
                        break
        if op == 'STOP' and 0 < word < 0x4000 and word not in STOPS and code(i, 2):
            found.append(('STOP', word, at))
    return found


def spu(images, overlays, opcodes):
    names, _ = opcode_table(opcodes)
    sources = [(f'image{n}', s.virtual_address, image.data[s.offset:s.offset + s.file_size])
               for n, image in enumerate(images) for s in image.segments if s.type == 1 and s.flags & 1]
    sources += [(f'image{n}+overlay{k}', base, data) for n, group in enumerate(overlays) for k, (base, data) in enumerate(group)]
    seen, found, total = set(), defaultdict(list), 0
    for source, base, data in sources:
        if (base, data) in seen:
            continue
        seen.add((base, data))
        words = [int.from_bytes(data[i:i + 4], 'big') for i in range(0, len(data) - 3, 4)]
        total += len(words)
        for kind, value, at in spu_words(words, base, names):
            found[kind if value is None else f'{kind} {value:#x}'].append(f'{source} LS={at:#x}')
    return {'images': len(images), 'overlays': sum(map(len, overlays)), 'unique_ranges': len(seen), 'words': total,
            'findings': {k: [len(v), v[:4]] for k, v in sorted(found.items())}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('game', type=Path)
    for name in ('firmware', 'key-file', 'profile', 'opcodes'):
        parser.add_argument('--' + name, type=Path, required=True)
    parser.add_argument('-o', '--output', type=Path, required=True)
    args = parser.parse_args()
    captured = capture(args.game, args.firmware, args.profile, args.key_file)
    images, overlays, _ = captured['spu']
    result = {'ppu': ppu(captured['image'], captured['program']), 'spu': spu(images, overlays, args.opcodes)}
    args.output.write_text(json.dumps(result, indent=1) + '\n')
    print(json.dumps(result, indent=1))


if __name__ == '__main__':
    main()
