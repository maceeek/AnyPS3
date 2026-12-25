"""Read-only parsers for the containers of the game data: PSARC archives, IGHW files and NV40/RSX program headers.

Nothing is written; PSARC entries are inflated in memory, one file at a time.
"""
from dataclasses import dataclass
import struct
import zlib


class Psarc:
    """PSARC 1.3: 32-byte header, TOC (30-byte entries), block size table, 64 KiB zlib or stored blocks."""

    def __init__(self, path):
        self.path = path
        self.file = open(path, 'rb')
        magic, self.major, self.minor, codec, toc, entry_size, count, self.block, self.flags = struct.unpack('>4sHH4sIIIII', self.file.read(32))
        if magic != b'PSAR':
            raise ValueError(f'{path}: not a PSARC archive')
        if codec != b'zlib' or entry_size != 30:
            raise ValueError(f'{path}: unsupported PSARC codec {codec!r} / entry size {entry_size}')
        data = self.file.read(toc - 32)
        self.entries = []
        for i in range(count):
            e = data[i * 30:(i + 1) * 30]
            self.entries.append((int.from_bytes(e[16:20], 'big'), int.from_bytes(e[20:25], 'big'), int.from_bytes(e[25:30], 'big')))
        width = 2 if self.block <= 1 << 16 else 3 if self.block <= 1 << 24 else 4
        table = data[count * 30:]
        self.sizes = [int.from_bytes(table[i:i + width], 'big') for i in range(0, len(table) - width + 1, width)]
        self.names = self.read(0).decode('latin-1').split('\n')
        if len(self.names) != count - 1:
            raise ValueError(f'{path}: manifest has {len(self.names)} names for {count - 1} files')

    def read(self, index, limit=None):
        """The file `index` (0 is the manifest), or its first blocks covering `limit` bytes."""
        block, length, offset = self.entries[index]
        self.file.seek(offset)
        end = length if limit is None else min(length, limit)
        out, done = [], 0
        while done < end:
            stored = self.sizes[block]
            block += 1
            want = min(self.block, length - done)
            data = self.file.read(stored or self.block)
            # A stored block has its plain size (0 = a full block); everything else is one zlib stream.
            if stored and stored != want:
                data = zlib.decompress(data)
            elif data[:1] == b'\x78' and int.from_bytes(data[:2], 'big') % 31 == 0:
                try:
                    data = zlib.decompress(data)
                except zlib.error:
                    pass
            if len(data) < want:
                raise ValueError(f'{self.path}: short block in entry {index}')
            out.append(data[:want])
            done += want
        return b''.join(out)

    def files(self):
        for i, name in enumerate(self.names, 1):
            yield i, name, self.entries[i][1]

    def close(self):
        self.file.close()


@dataclass
class Section:
    kind: int
    offset: int
    count: int
    size: int      # total bytes
    array: bool    # an array of `count` elements, else one blob


def ighw_sections(data, at=0):
    """Sections of one IGHW 1.1 file at `at` (offsets are relative to it); None if it is another version."""
    if data[at:at + 4] != b'IGHW' or len(data) < at + 32:
        return None
    major, minor, count, _ = struct.unpack_from('>HHII', data, at + 4)
    if (major, minor) != (1, 1) or count > 4096 or at + 32 + 16 * count > len(data):
        return None
    out = []
    for i in range(count):
        kind, offset, n, size = struct.unpack_from('>IIII', data, at + 32 + 16 * i)
        array = bool(n >> 28)
        n &= 0x0fffffff
        out.append(Section(kind, offset, n, n * size if array else size, array))
    return out


def ighw_files(data):
    """(offset, sections) of every IGHW 1.1 file inside `data` (shaders.dat is a plain concatenation of them)."""
    at = data.find(b'IGHW')
    while at >= 0:
        sections = ighw_sections(data, at)
        if sections is not None:
            yield at, sections
        at = data.find(b'IGHW', at + 4)


# ---- fragment programs (NV40 encoding, halfword-swapped words in memory) ----
def fragment_words(data, at):
    w = struct.unpack_from('>4I', data, at)
    return [((x << 16) | (x >> 16)) & 0xffffffff for x in w]


def fragment_length(data, at, limit=4096):
    """Bytes of the program at `at` up to its END, walked like load_fragment_program_shared (rsx_draw.py); None without END."""
    start = at
    for _ in range(limit):
        if at + 16 > len(data):
            return None
        d, a, b, c = fragment_words(data, at)
        at += 16
        if not b >> 31 and ((a & 3) == 2 or (b & 3) == 2 or (c & 3) == 2):
            at += 16
        if d & 1:
            return at - start if at <= len(data) else None
    return None


def fragment_plausible(data, at, size):
    """Encoding constraints every compiled instruction satisfies; rejects data that merely ends in an odd word."""
    end = at + size
    while at < end:
        d, a, b, c = fragment_words(data, at)
        op = ((d >> 24) & 63) | ((b >> 31) << 6)
        if op > 69 or (op < 64 and (((a & 3) == 3) or ((b & 3) == 3) or ((c & 3) == 3))):
            return False
        at += 16
        if op < 64 and ((a & 3) == 2 or (b & 3) == 2 or (c & 3) == 2):
            at += 16
    return at == end


# ---- vertex programs (big-endian words) ----
def vertex_plausible(data, at, count):
    for i in range(count):
        d = struct.unpack_from('>4I', data, at + 16 * i)
        if d[0] >> 31 or ((d[1] >> 22) & 31) > 25 or ((d[1] >> 27) & 31) > 20:
            return False
    return bool(struct.unpack_from('>I', data, at + 16 * count - 4)[0] & 1)


# ---- program headers of the game's shader compiler (derived from the bytes, checked by the exact program length) ----
@dataclass(frozen=True)
class FragmentProgram:
    offset: int       # of the header
    code: int         # of the microcode
    size: int         # microcode bytes
    inputs: int       # texcoord mask word
    control: int      # value for NV4097_SET_SHADER_CONTROL (0x1d60)


@dataclass(frozen=True)
class VertexProgram:
    offset: int
    code: int
    count: int        # instructions
    inputs: int       # attribute mask (0x1ff0)
    outputs: int      # output mask (0x1ff4)
    constants: tuple  # ((register, 4 words), ...) literals the program brings along


def fragment_header(data, at):
    """{u16 patches, u16 bytes; u32 texcoords; u32 shader control; 0; u32 code offset; ...}: valid only if END is exactly at `bytes`."""
    if at + 0x30 > len(data):
        return None
    sizes, inputs, control, zero, code = struct.unpack_from('>5I', data, at)
    size = sizes & 0xffff
    if zero or not size or size & 15 or not 0x20 <= code <= 0x4000 or code & 15 or not control & 0x400 or control >> 24 > 48 or inputs >> 26:
        return None
    if at + code + size > len(data) or fragment_length(data, at + code) != size or not fragment_plausible(data, at + code, size):
        return None
    return FragmentProgram(at, at + code, size, inputs, control)


def vertex_header(data, at):
    """{u16 instructions, 0; u32 attributes; u32 outputs; 0x0020ffff; u32 code offset; u32 literals; u32 registers...; vec4s}."""
    if at + 0x30 > len(data) or data[at + 12:at + 16] != b'\x00\x20\xff\xff':
        return None
    sizes, inputs, outputs, _, code, literals = struct.unpack_from('>6I', data, at)
    count = sizes >> 16
    if sizes & 0xffff or not 0 < count <= 544 or code & 15 or not 0x20 <= code <= 0x4000 or literals > 468:
        return None
    if at + code + 16 * count > len(data) or not vertex_plausible(data, at + code, count):
        return None
    registers = struct.unpack_from(f'>{literals}I', data, at + 24)
    values = (at + 24 + 4 * literals + 15 - at & ~15) + at
    if values + 16 * literals > at + code or any(r >= 468 for r in registers):
        return None
    constants = tuple((r, struct.unpack_from('>4I', data, values + 16 * i)) for i, r in enumerate(registers))
    return VertexProgram(at, at + code, count, inputs, outputs, constants)


def find_programs(data, step=16):
    """Every program with a header in `data`; the headers are 16-byte aligned in memory, `step` 4 finds the others too."""
    fragments, vertices = [], []
    at, end = 0, len(data) - 0x30
    while True:   # vertex headers have a constant word
        at = data.find(b'\x00\x20\xff\xff', at)
        if at < 0:
            break
        if at >= 12 and not (at - 12) % 4:
            found = vertex_header(data, at - 12)
            if found:
                vertices.append(found)
        at += 1
    for at in range(0, end, step):
        # Fast rejection: word 3 is zero, the code offset is below 0x4000, the control word is not zero.
        if data[at + 12:at + 18] == b'\0\0\0\0\0\0' and data[at + 10] & 4 and data[at + 4] < 4:
            found = fragment_header(data, at)
            if found:
                fragments.append(found)
    return fragments, vertices
