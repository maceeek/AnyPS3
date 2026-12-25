"""bench/static_coverage: parsers, analyses and the harness on synthetic data (no game data)."""
import os
import shutil
import struct
import tempfile
from types import SimpleNamespace
import unittest
import zlib

from bench.static_coverage import containers, extract, fragments, harness, recall, translators

IDENTITY = 0xe4 << 9
TRUE = 7 << 18 | 0xe4 << 21


def fp(op, dst=0, mask=15, src=(IDENTITY, IDENTITY, IDENTITY), end=False, test=TRUE, attribute=1, cc=False, raw=None):
    """One fragment instruction as it lies in memory (halfwords swapped)."""
    d = int(end) | dst << 1 | int(cc) << 8 | mask << 9 | attribute << 13 | (op & 63) << 24
    w = [d, src[0] | test, src[1], src[2]]
    if op >= 64:
        w[2], w[3] = 1 << 31 | raw[0], raw[1]
    return b''.join(struct.pack('>I', (x << 16 | x >> 16) & 0xffffffff) for x in w)


INPUT, CONSTANT = IDENTITY | 1, IDENTITY | 2
MOV, TEX, IF = 1, 23, 66
CONST = struct.pack('>4I', 0x00003f80, 0, 0, 0)
MOVE_IN = fp(MOV, src=(INPUT, IDENTITY, IDENTITY), end=True)
VP_MOVE = (0x401f9c6c, 0x0040000d, 0x8106c083, 0x6041ff81)


def fragment_blob(code, control=0x2008400):
    return struct.pack('>5I', len(code), 1, control, 0, 0x20) + bytes(12) + code


def vertex_blob(words, literals=()):
    head = struct.pack('>6I', len(words) // 4 << 16, 1, 1, 0x0020ffff, 0x40, len(literals))
    head += struct.pack(f'>{len(literals)}I', *(r for r, _ in literals))
    head += bytes(-len(head) % 16) + b''.join(struct.pack('>4I', *v) for _, v in literals)
    return head.ljust(0x40, b'\0') + struct.pack(f'>{len(words)}I', *words)


def psarc(files, block=64):
    names = '\n'.join(n for n, _ in files).encode()
    entries, sizes, data = [], [], b''
    for payload in [names, *(d for _, d in files)]:
        entries.append((len(sizes), len(payload), len(data)))
        for i in range(0, len(payload), block):
            plain = payload[i:i + block]
            packed = zlib.compress(plain, 9)
            stored = packed if len(packed) < len(plain) else plain
            sizes.append(0 if len(stored) == block else len(stored))
            data += stored
    toc = 32 + 30 * len(entries) + 2 * len(sizes)
    out = struct.pack('>4sHH4sIIIII', b'PSAR', 1, 3, b'zlib', toc, 30, len(entries), block, 0)
    for first, size, offset in entries:
        out += bytes(16) + first.to_bytes(4, 'big') + size.to_bytes(5, 'big') + (toc + offset).to_bytes(5, 'big')
    return out + b''.join(s.to_bytes(2, 'big') for s in sizes) + data


class Containers(unittest.TestCase):
    def test_psarc_compressed_stored_and_partial(self):
        noise = bytes((i * 167 + (i >> 3) * 59) & 255 for i in range(150))
        files = [('a/zero.dat', bytes(300)), ('b/noise.bin', noise)]
        with tempfile.NamedTemporaryFile(dir='/dev/shm') as f:
            f.write(psarc(files))
            f.flush()
            archive = containers.Psarc(f.name)
            self.assertEqual([n for _, n, _ in archive.files()], [n for n, _ in files])
            self.assertEqual([archive.read(1), archive.read(2)], [d for _, d in files])
            self.assertEqual(archive.read(2, 10), noise[:64])
            archive.close()

    def test_ighw_sections(self):
        data = b'xxxx' + b'IGHW' + struct.pack('>HHII', 1, 1, 2, 64) + bytes(16)
        data += struct.pack('>IIII', 0x5200, 64, 0x10000003, 32) + struct.pack('>IIII', 0x33001, 160, 1, 77)
        (at, sections), = containers.ighw_files(data)
        self.assertEqual(at, 4)
        self.assertEqual([(s.kind, s.offset, s.count, s.size, s.array) for s in sections], [(0x5200, 64, 3, 96, True), (0x33001, 160, 1, 77, False)])

    def test_program_headers(self):
        code = fp(MOV, src=(CONSTANT, IDENTITY, IDENTITY)) + CONST + MOVE_IN
        data = bytes(16) + fragment_blob(code)
        data += bytes(-len(data) % 16)
        second = len(data)
        data += vertex_blob(VP_MOVE, [(467, (1, 2, 3, 4))]) + bytes(64)
        (f,), (v,) = containers.find_programs(data)
        self.assertEqual((f.offset, data[f.code:f.code + f.size], f.control), (16, code, 0x2008400))
        self.assertEqual((v.offset, v.count, v.constants), (second, 1, ((467, (1, 2, 3, 4)),)))

    def test_header_with_wrong_length_is_not_a_program(self):
        blob = bytearray(fragment_blob(MOVE_IN + MOVE_IN))   # END is after 16 bytes, the header says 32
        self.assertEqual(containers.find_programs(bytes(blob) + bytes(64)), ([], []))


class DivergentDerivatives(unittest.TestCase):
    def program(self, condition):
        begin = fp(MOV, dst=1, src=(condition, IDENTITY, IDENTITY), cc=True) + (CONST if condition == CONSTANT else b'')
        words = len(begin) // 4
        end = words + 8
        branch = fp(IF, test=5 << 18 | 0xe4 << 21, raw=(end, end))
        return begin + branch + fp(TEX, src=(INPUT, IDENTITY, IDENTITY)) + MOVE_IN, (words + 4, words)

    def test_condition_from_an_input_varies(self):
        code, place = self.program(INPUT)
        self.assertEqual(fragments.divergent_derivatives(code), [place])

    def test_condition_from_a_constant_does_not(self):
        self.assertEqual(fragments.divergent_derivatives(self.program(CONSTANT)[0]), [])


class Recall(unittest.TestCase):
    def test_sampler_state_does_not_change_the_program_body(self):
        text = 'x bool returned=false;\nprecise vec4 R0;\n %s\n r=1;\n // scalar output'
        one = recall.fragment_body(text % 'a=implicit0(uv,1.0,killed);')
        two = recall.fragment_body(text % 'a=textureSample3(uv,2.0,killed);')
        self.assertEqual(one, two)
        self.assertNotEqual(one, recall.fragment_body(text % 'a=b;'))


class Translators(unittest.TestCase):
    def test_switch_targets_end_at_the_first_case(self):
        base = 0x1004
        memory = dict(zip(range(base, base + 12, 4), (12, 20, 0xfffffff0)))
        self.assertEqual(translators.switch_targets(lambda a: memory.get(a, 0x38600001), base - 4), [base + 12, base + 20, base - 16])

    def test_syscall_numbers_follow_the_flow_backwards(self):
        def op(word, *successors, mnemonic=''):
            return SimpleNamespace(word=word, successors=successors, mnemonic=mnemonic)
        operations = {0: op(0x3960008d, 4), 4: op(0x48000008, 12), 8: op(0x396000fd, 12), 12: op(0x44000002, 16, mnemonic='sc'), 16: op(0x4e800020)}
        self.assertEqual(translators.syscall_numbers(operations), {12: {141, 253}})
        self.assertEqual(sorted({141, 253} - translators.implemented_syscalls()), [253])

    def spu(self, *words):
        names = {0x10d: 'WRCH', 0x00d: 'RDCH', 0: 'STOP', 0x201: 'NOP', **{w >> 21: 'IL' for w in range(0x40800000, 0x41000000, 1 << 21)}}
        pad = [0x40200000] * 4
        return translators.spu_words([*pad, *words, *pad], 0x100, names)

    def test_spu_commands_channels_and_stops(self):
        load, write = lambda v: 0x40800005 | v << 7, 0x21a00a85
        self.assertEqual(self.spu(load(0x40), write), [])
        self.assertEqual(self.spu(load(0xc0), write), [('MFC command', 0xc0, 0x114)])
        self.assertEqual(self.spu(0x01a00c02, 0x01a00302, 0x102, 0x40200000, 0x40200000, 0x120), [('RDCH', 6, 0x114), ('STOP', 0x120, 0x124)])


@unittest.skipUnless(shutil.which('c++') and os.path.exists('/usr/share/vulkan/icd.d/lvp_icd.json'), 'needs a C++ compiler and lavapipe')
class Harness(unittest.TestCase):
    """The real translators of the runtime accept a good program and name the reason for a bad one."""

    @classmethod
    def setUpClass(cls):
        cls.directory = tempfile.TemporaryDirectory(dir='/dev/shm')
        cls.binary = harness.build(cls.directory.name + '/harness', '-O0')

    @classmethod
    def tearDownClass(cls):
        cls.directory.cleanup()

    def test_accepts_and_rejects(self):
        words = lambda code: struct.unpack(f'>{len(code) // 4}I', code)
        sample = fp(TEX, src=(INPUT, IDENTITY, IDENTITY), end=True)
        call = fp(65, raw=(0, 4)) + MOVE_IN
        bad_vertex = (VP_MOVE[0], VP_MOVE[1] & ~(31 << 22) | 25 << 22, *VP_MOVE[2:])
        header = (0, 0x0001a529, 0x00030303, 0x80000000, 0xaae4, 0x02020000, 0x00020002, 8)
        records = [(harness.F, v, (0x2008400, v, *words(sample))) for v in range(len(harness.VARIANTS))]
        records += [(harness.F, 90, (0x2008400, 0, *words(call))), (harness.F, 91, (0x2008400, 0, *words(fp(51, src=(INPUT, IDENTITY, IDENTITY), end=True)))),
                    (harness.V, 92, (0, 1, *VP_MOVE)), (harness.V, 93, (0, 1, *bad_vertex)),
                    (harness.T, 94, header), (harness.T, 95, (header[0], header[1] & ~0x1f00 | 0x1600, *header[2:]))]
        status = {int(line[1]): (line[2], line[-1]) for line in harness.run(self.binary, records, 2)}
        for good in (*range(len(harness.VARIANTS)), 92, 94):
            self.assertEqual(status[good][0], 'ok', status[good])
        for bad in (90, 91, 93, 95):
            with self.subTest(bad=bad):
                self.assertIn(status[bad][0], ('rejected', 'error'), status[bad])
                self.assertTrue(status[bad][1])


if __name__ == '__main__':
    unittest.main()
