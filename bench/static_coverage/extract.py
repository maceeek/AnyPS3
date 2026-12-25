"""Collect every shader program and texture header of the game data (read-only, in memory)."""
from collections import defaultdict
import glob
import hashlib
from multiprocessing import Pool
import os
import struct

from . import containers as C

# Sections whose elements are 32-byte texture headers (found by testing every 32-byte array section of every file, see README.md).
TEXTURE_SECTIONS = {0x5200, 0x5400, 0x5410, 0x5700, 0x5920, 0xe700}
AUDIO = ('streaming_sound', 'streaming_dialogue')   # VAG streams, the only files that are not read


def texture_like(words):
    """The words 1, 3, 6 and 2 look like TEXTURE_FORMAT/CONTROL0/IMAGE_RECT/ADDRESS of an enabled unit."""
    form = (words[1] >> 8) & 0x9f
    return bool(not words[1] >> 24 and 0x81 <= form <= 0x9f and words[1] & 3 in (1, 2) and 1 <= (words[1] >> 4 & 15) <= 3 and
                words[3] >> 31 and words[6] >> 16 and words[6] & 0xffff and words[2] & 15 and words[2] & 0xf00)


def sha(data):
    return hashlib.sha256(data).hexdigest()[:16]


class Collection:
    def __init__(self):
        self.fragments = {}                    # (control, microcode) -> [place]
        self.vertices = {}                     # (microcode, constants) -> [place]
        self.headers = {}                      # sha -> VertexProgram fields that are not part of the key
        self.textures = defaultdict(list)      # 8 words with offset 0 -> [place]
        self.unlisted = defaultdict(int)       # (file, section) of texture-like elements outside TEXTURE_SECTIONS
        self.odd_elements = []                 # elements of TEXTURE_SECTIONS that are not texture-like
        self.files = self.bytes = 0
        self.skipped = []
        self.elves = []
        self.stray = defaultdict(lambda: [0, 0])   # fragment blobs in 0x33001 sections: [parsed, not parsed]
        self.errors = []

    def fragment(self, data, program, place):
        code = data[program.code:program.code + program.size]
        self.fragments.setdefault((program.control, code), []).append((*place, program.offset))

    def vertex(self, data, program, place):
        code = data[program.code:program.code + 16 * program.count]
        self.vertices.setdefault((code, program.constants), []).append((*place, program.offset))
        self.headers[sha(code)] = (program.inputs, program.outputs)

    def merge(self, other):
        for name in ('fragments', 'vertices', 'textures'):
            mine = getattr(self, name)
            for key, places in getattr(other, name).items():
                mine.setdefault(key, []).extend(places)
        self.headers.update(other.headers)
        for key, n in other.unlisted.items():
            self.unlisted[key] += n
        for key, (a, b) in other.stray.items():
            self.stray[key][0] += a
            self.stray[key][1] += b
        self.files += other.files
        self.bytes += other.bytes
        for name in ('skipped', 'elves', 'errors', 'odd_elements'):
            getattr(self, name).extend(getattr(other, name))

    def __getstate__(self):   # defaultdict(lambda) does not pickle
        state = dict(self.__dict__)
        state['stray'] = dict(self.stray)
        return state

    def __setstate__(self, state):
        self.__dict__.update(state)
        self.stray = defaultdict(lambda: [0, 0], state['stray'])


def scan_file(out, data, place):
    """Programs and texture headers of one inflated file."""
    kind = place[1].rsplit('/', 1)[-1]
    for at, sections in C.ighw_files(data):
        by_kind = {s.kind: s for s in sections}
        for s in sections:
            if s.array and s.count and s.size == 32 * s.count:
                for i in range(s.count):
                    words = struct.unpack_from('>8I', data, at + s.offset + 32 * i)
                    like = texture_like(words)
                    if s.kind in TEXTURE_SECTIONS:
                        if like:
                            out.textures[(0, *words[1:])].append((*place, at + s.offset + 32 * i))
                        else:
                            out.odd_elements.append((*place, s.kind, at + s.offset + 32 * i, tuple(f'{w:08x}' for w in words)))
                    elif like:
                        out.unlisted[kind, s.kind] += 1
        # 0x33001: fragment programs of a material; 0x33002: (u64 name, u32 bytes, u32 offset) of each variant in it.
        if 0x33001 in by_kind:
            blob, table = by_kind[0x33001], by_kind.get(0x33002)
            if table is None:
                out.errors.append((*place, at, 'section 0x33001 without 0x33002'))
                continue
            for i in range(table.size // 16):
                name, size, offset = struct.unpack_from('>QII', data, at + table.offset + 16 * i)
                if not name and not size:
                    continue
                program = C.fragment_header(data, at + blob.offset + offset) if offset + size <= blob.size else None
                out.stray[kind][program is None] += 1
                if program:
                    out.fragment(data, program, place)
                else:
                    out.errors.append((*place, at + blob.offset + offset, f'0x33001 variant {i} has no valid program header'))


def scan_archive(path):
    out = Collection()
    archive = C.Psarc(path)
    name = '/'.join(path.replace('\\', '/').split('/')[-2:])
    for index, file, length in archive.files():
        if file.rsplit('/', 1)[-1].startswith(AUDIO):
            out.skipped.append((name, file, length))
            continue
        data = archive.read(index)
        out.files += 1
        out.bytes += len(data)
        if b'\x7fELF' in data:
            out.elves.append((name, file, data.count(b'\x7fELF')))
        scan_file(out, data, (name, file))
    archive.close()
    return out


def scan_executable(path):
    out = Collection()
    data = open(path, 'rb').read()
    fragments, vertices = C.find_programs(data, 4)
    place = ('EBOOT', os.path.basename(path))
    for program in fragments:
        out.fragment(data, program, place)
    for program in vertices:
        out.vertex(data, program, place)
    # Texture headers of the executable (built-in textures): same layout, no section table to find them by.
    for at in range(0, len(data) - 32, 4):
        if data[at + 4] == 0 and data[at + 12] & 0x80 and data[at + 7] & 0xf8 in (0x28, 0x18, 0x38) and not any(data[at:at + 4]):
            words = struct.unpack_from('>8I', data, at)
            if texture_like(words) and not words[3] & 0x7f and words[7] >> 20 in (0, 1) and not words[1] >> 20 and words[2] < 0x01000000:
                out.textures[(0, *words[1:])].append((*place, at))
    out.files, out.bytes = 1, len(data)
    return out


def archives(usrdir):
    return sorted(glob.glob(os.path.join(usrdir, '**', '*.PSARC'), recursive=True), key=os.path.getsize, reverse=True)


def collect(usrdir, executable, jobs=8, only=None):
    paths = [p for p in archives(usrdir) if not only or any(o.lower() in p.lower() for o in only)]
    out = scan_executable(executable)
    with Pool(min(jobs, max(1, len(paths)))) as pool:
        for part in pool.imap(scan_archive, paths, 1):
            out.merge(part)
    return out, paths


def level(place):
    return place[0].split('/')[0]
