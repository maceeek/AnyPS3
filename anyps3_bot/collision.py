"""Collision geometry of the loaded level (Ratchet & Clank: A Crack in Time, BCES00511), read-only.

Usage (all world coordinates returned are x, y, z with y up):
    import collision
    st = collision.load(read, regions)          # static level geometry, once per level
    dy = collision.dynamic(read, near=(x, z, 30))   # moving objects, call again for every decision
    h  = collision.floor(x, z, y, st, dy)       # highest walkable surface <= y+step, or None
        -> Hit(y, normal_y, kind, index, material, flags)
`read(addr, n)` returns n guest bytes; `regions` is [(start, end), ...] (or index.json rows) and is used
only by the signature fallback when the static root does not validate.
Format and evidence: COLLISION.md in the same directory.
"""
import math
import struct
from collections import namedtuple

ROOT = 0xF3D0A0          # .bss of the EXE: fixed address, not a heap address
SECTION = 0x2900         # IGHW section id of the static collision
SCALE = 1.0 / 1024.0
F_MESH, F_AOS, F_SOA, F_FREE, F_DYN = 0x100, 0x200, 0x400, 0x800, 0x1000
F_ACTIVE = 0x8           # clear: the body is switched off (broken tile, open door, smashed crate) and nothing collides with it

Hit = namedtuple('Hit', 'y ny kind index material flags')
Body = namedtuple('Body', 'kind index addr shape flags lo hi matrix tris materials')
# lo/hi: AABB (x,y,z); tris: list of ((x,y,z),(x,y,z),(x,y,z), material_id, tri_flags)


class CollisionError(RuntimeError):
    pass


def _xyz(v):                      # mirrors space: _emit swaps two corners to keep the winding
    return (v[2], v[1], v[0])


def _mul(M, v):
    return tuple(v[0]*M[0][j] + v[1]*M[1][j] + v[2]*M[2][j] + M[3][j] for j in range(3))


class _Mem:
    """Serves reads from one preloaded block, otherwise from the guest."""
    def __init__(self, read, base=0, data=b''):
        self.read, self.base, self.data = read, base, data

    def __call__(self, a, n):
        o = a - self.base
        if 0 <= o and o + n <= len(self.data):
            return self.data[o:o+n]
        return self.read(a, n)


# ---------------------------------------------------------------- primitives -> triangles (native z,y,x space)
def _box(c, A, h):
    P = [tuple(c[j] + sum(s[a]*h[a]*A[a][j] for a in range(3)) for j in range(3))
         for s in ((x, y, z) for x in (-1, 1) for y in (-1, 1) for z in (-1, 1))]
    F = ((0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1), (2, 3, 7, 6), (0, 2, 6, 4), (1, 5, 7, 3))
    return [t for a, b, c_, d in F for t in ((P[a], P[b], P[c_]), (P[a], P[c_], P[d]))]


def _basis(d):
    L = math.sqrt(sum(x*x for x in d)) or 1.0
    d = tuple(x/L for x in d)
    k = min(range(3), key=lambda i: abs(d[i]))
    e = [0.0]*3
    e[k] = 1.0
    u = (d[1]*e[2]-d[2]*e[1], d[2]*e[0]-d[0]*e[2], d[0]*e[1]-d[1]*e[0])
    n = math.sqrt(sum(x*x for x in u))
    u = tuple(x/n for x in u)
    w = (d[1]*u[2]-d[2]*u[1], d[2]*u[0]-d[0]*u[2], d[0]*u[1]-d[1]*u[0])
    return u, w


def _cylinder(p, q, r, n=16):
    u, w = _basis([q[j]-p[j] for j in range(3)])
    R = []
    for i in range(n):
        a = 2*math.pi*i/n
        o = [r*(math.cos(a)*u[j] + math.sin(a)*w[j]) for j in range(3)]
        R.append((tuple(p[j]+o[j] for j in range(3)), tuple(q[j]+o[j] for j in range(3))))
    T = []
    for i in range(n):
        (a, b), (c, d) = R[i], R[(i+1) % n]
        T += [(a, c, d), (a, d, b), (tuple(p), c, a), (tuple(q), b, d)]
    return T


def _sphere(c, r, n=12, m=6):
    def P(i, k):
        t, f = math.pi*k/m, 2*math.pi*i/n
        return (c[0]+r*math.sin(t)*math.cos(f), c[1]+r*math.cos(t), c[2]+r*math.sin(t)*math.sin(f))
    T = []
    for i in range(n):
        for k in range(m):
            a, b, d, e = P(i, k), P(i+1, k), P(i+1, k+1), P(i, k+1)
            if k:
                T.append((a, b, d))
            if k < m-1:
                T.append((a, d, e))
    return T


def _capsule(p, q, r):
    return _cylinder(p, q, r) + _sphere(p, r) + _sphere(q, r)


def _prim(t, R):
    """t: 0 box, 1 sphere, 2 capsule, 3 cylinder; R: flat row list."""
    if t == 0:
        return _box(R[0:3], (R[3:6], R[6:9], R[9:12]), R[12:15])
    if t == 1:
        return _sphere(R[0:3], R[3])
    return (_capsule if t == 2 else _cylinder)(R[0:3], R[3:6], R[6])


LANE = (0, 2, 4, 6, 1, 3, 5, 7)     # vertex i of a block of 8 -> SIMD lane
_AOS = {4: 0, 5: 1, 6: 2, 8: 3}
_ROWS = (15, 4, 7, 7)


# ---------------------------------------------------------------- shapes
def _mats(mem, a):
    n = struct.unpack('>I', mem(a, 4))[0]
    return struct.unpack('>%dI' % n, mem(a+4, 4*n)) if 0 < n <= 64 else ()


def _mesh(mem, ptr, M, palette):
    nv, vo, kind, nt, to, jo, mo, _ = struct.unpack('>8H', mem(ptr, 16))
    base = struct.unpack('>3i', mem(ptr+16, 12))
    if vo != 16 or nv > 512 or nt > 4096:
        raise CollisionError('mesh header at %x' % ptr)
    nb = (nv+7) >> 3
    raw = struct.unpack('>%dH' % (24*nb), mem(ptr+32, 48*nb))
    V = []
    for k in range(nv):
        if kind & 255:                          # skinned: plain x, y, z triplets
            V.append(tuple((base[j]+raw[3*k+j])*SCALE for j in range(3)))
            continue
        o = (k >> 3)*24 + LANE[k & 7]
        V.append(((base[0]+raw[o])*SCALE, (base[1]+raw[o+8])*SCALE, (base[2]+raw[o+16])*SCALE))
    if kind & 255 and jo and palette:            # vertices grouped by joint, joint matrices in the palette
        nj, a, b = struct.unpack('>3H', mem(ptr+jo, 6))
        J = struct.unpack('>%dH' % nj, mem(ptr+jo+a, 2*nj))
        N = struct.unpack('>%dH' % nj, mem(ptr+jo+b, 2*nj))
        k = 0
        for j, n in zip(J, N):
            f = struct.unpack('>16f', mem(palette+64*j, 64))
            P = [f[4*q:4*q+4] for q in range(4)]
            for i in range(k, min(k+n, nv)):
                V[i] = _mul(P, V[i])
            k += n
    W = [_xyz(_mul(M, v)) for v in V]
    flip = _mirrored(M)
    mi = mem(ptr+mo, nt)
    ids = _mats(mem, ptr+mo+((nt+15) & ~15)) if not kind & 255 else ()
    T = []
    for w, k in zip(struct.unpack('>%dI' % nt, mem(ptr+to, 4*nt)), mi):
        a, b, c = w & 511, w >> 9 & 511, w >> 18 & 511
        if flip:
            b, c = c, b
        if a < nv and b < nv and c < nv:
            T.append((W[a], W[b], W[c], ids[k] if k < len(ids) else k, w >> 27))
    return T, ids


def _mirrored(M):
    return (M[0][0]*(M[1][1]*M[2][2]-M[1][2]*M[2][1]) - M[0][1]*(M[1][0]*M[2][2]-M[1][2]*M[2][0])
            + M[0][2]*(M[1][0]*M[2][1]-M[1][1]*M[2][0])) < 0


def _emit(tris, M, mat):
    if _mirrored(M):
        return [(_xyz(_mul(M, a)), _xyz(_mul(M, b)), _xyz(_mul(M, c)), mat, 0) for a, b, c in tris]
    return [(_xyz(_mul(M, a)), _xyz(_mul(M, c)), _xyz(_mul(M, b)), mat, 0) for a, b, c in tris]


def _soa(mem, ptr, size, M):
    ids = _mats(mem, ptr+size)
    mat = ids[0] if ids else 0
    p = ptr + struct.unpack('>H', mem(ptr, 2))[0]
    T = []
    for t, n in enumerate(mem(ptr+16, 4)):
        while n > 0:
            g = min(4, n)
            R = struct.unpack('>%df' % (4*_ROWS[t]), mem(p+64, 16*_ROWS[t]))
            for l in range(g):
                T += _emit(_prim(t, R[l::4]), M, mat)
            p += 64 + 16*_ROWS[t]
            n -= g
    return T, ids


def _aos(mem, ptr, M):
    o, n = struct.unpack('>HH', mem(ptr, 4))
    if n > 256:
        raise CollisionError('shape list at %x' % ptr)
    d = mem(ptr+o, 80*n)
    ids = _mats(mem, ptr+o+80*n)
    T = []
    for k in range(n):
        tag, _, w2, _ = struct.unpack_from('>4I', d, 80*k)
        t = _AOS.get(tag >> 24)
        if t is None or (w2 >> 8) & 0xC0:       # 0xC0: break pieces, not in the world yet (local space)
            continue
        g = struct.unpack_from('>16f', d, 80*k+16)
        if t == 0:
            R = g[12:15] + g[0:3] + g[4:7] + g[8:11] + (g[3], g[7], g[11])
        elif t == 1:
            R = g[0:4]
        else:
            R = g[0:3] + g[4:7] + (g[3],)
        m = w2 & 255
        T += _emit(_prim(t, R), M, ids[m] if m < len(ids) else 0)
    return T, ids


def _body(mem, kind, i, addr, rec):
    ptr, size, flags, _, palette = struct.unpack_from('>IHHII', rec, 32)
    f = struct.unpack('>32f', rec)
    M = (f[12:15], f[16:19], f[20:23], f[24:27])
    if flags & F_MESH:
        T, ids = _mesh(mem, ptr, M, palette)
    elif flags & F_SOA:
        T, ids = _soa(mem, ptr, size, M)
    elif flags & F_AOS:
        T, ids = _aos(mem, ptr, M)
    else:
        T, ids = [], ()
    return Body(kind, i, addr, ptr, flags, _xyz(f[0:3]), _xyz(f[4:7]), M, T, ids)


# ---------------------------------------------------------------- static level
class Static:
    """bodies: list of Body; triangles(): all world triangles; candidates(x, z): triangles over a point."""
    CELL = 4.0

    def __init__(self, bodies, section, skipped):
        self.bodies, self.section, self.skipped = bodies, section, skipped
        self.grid, self.big = {}, []
        for b in bodies:
            for t in b.tris:
                x0, x1 = min(p[0] for p in t[:3]), max(p[0] for p in t[:3])
                z0, z1 = min(p[2] for p in t[:3]), max(p[2] for p in t[:3])
                c = [math.floor(v/self.CELL) for v in (x0, x1, z0, z1)]
                e = (b, t)
                if (c[1]-c[0]+1)*(c[3]-c[2]+1) > 1024:
                    self.big.append(e)
                    continue
                for i in range(c[0], c[1]+1):
                    for k in range(c[2], c[3]+1):
                        self.grid.setdefault((i, k), []).append(e)

    def triangles(self):
        return [t for b in self.bodies for t in b.tris]

    def candidates(self, x, z):
        return self.grid.get((math.floor(x/self.CELL), math.floor(z/self.CELL)), []) + self.big


def find_static(read, regions=None):
    """(section address, instance address, count) through the static root, else through the IGHW signature."""
    try:
        n, inst = struct.unpack('>II', read(ROOT, 8))
        if 0 < n < 65536 and inst % 16 == 0 and inst > 0x01200000:
            for off in (0x600, 0x400, 0x800, 0x200, 0xA00, 0xC00, 0x1000):
                h = struct.unpack('>4I', read(inst-off, 16))
                if h[0] == off and h[1] == n:
                    return inst-off, inst, n
    except (OSError, struct.error, CollisionError, KeyError, ValueError):
        pass
    for r in regions or ():
        a, b = (int(v, 16) if isinstance(v, str) else v for v in r[:2])
        if not 0x01200000 <= a < 0xC0000000:
            continue
        d = read(a, b-a)
        p = d.find(b'IGHW\0\1\0\1')
        while p >= 0:
            c = struct.unpack_from('>I', d, p+8)[0] if p+32 <= len(d) else 0
            for i in range(min(c, 64)):
                if p+48+16*i <= len(d):
                    s, o, _, _ = struct.unpack_from('>4I', d, p+32+16*i)
                    if s == SECTION:
                        h = struct.unpack('>4I', read(a+p+o, 16))
                        return a+p+o, a+p+o+h[0], h[1]
            p = d.find(b'IGHW\0\1\0\1', p+4)
    raise CollisionError('no static collision (level not loaded?)')


def load(read, regions=None):
    sec, inst, n = find_static(read, regions)
    first, count, mesh_off, mesh_size = struct.unpack('>4I', read(sec, 16))
    data = read(sec, mesh_off + mesh_size)
    mem = _Mem(read, sec, data)
    bodies, skipped = [], []
    for i in range(n):
        a = inst + 128*i
        try:
            bodies.append(_body(mem, 'static', i, a, mem(a, 128)))
        except (CollisionError, struct.error, IndexError, ValueError) as e:
            skipped.append((i, str(e)))
    return Static(bodies, sec, skipped)


# ---------------------------------------------------------------- dynamic objects
def dynamic(read, near=None, only=None):
    """Solid bodies currently in the world. near=(x, z, radius) limits the work to nearby objects,
    only=(index, ...) to these bodies."""
    base, = struct.unpack('>I', read(ROOT+0x20, 4))
    stride, used = struct.unpack('>II', read(ROOT+0x2C, 8))
    if stride != 128 or not base or used > 0x80000 or used % 128:
        raise CollisionError('dynamic body pool not valid')
    d = read(base, used)
    out = []
    for o in range(0, used, 128):
        if only is not None and o >> 7 not in only:
            continue
        flags, = struct.unpack_from('>H', d, o+38)
        lo, hi = struct.unpack_from('>3f', d, o), struct.unpack_from('>3f', d, o+16)
        if not flags & F_DYN or flags & F_FREE or not flags & F_ACTIVE or lo == hi:
            continue
        if near and not (lo[2]-near[2] <= near[0] <= hi[2]+near[2] and lo[0]-near[2] <= near[1] <= hi[0]+near[2]):
            continue
        try:
            out.append(_body(read, 'dynamic', o >> 7, base+o, d[o:o+128]))
        except (CollisionError, struct.error, IndexError, ValueError, OverflowError):
            continue                              # changed while it was being read
    return out


def boxes(read):
    """{index: (centre, size)} of all solid bodies: only their bounding boxes, cheap enough to follow movement all the time."""
    base, = struct.unpack('>I', read(ROOT+0x20, 4))
    stride, used = struct.unpack('>II', read(ROOT+0x2C, 8))
    if stride != 128 or not base or used > 0x80000 or used % 128:
        return {}
    d, out = read(base, used), {}
    for o in range(0, used, 128):
        flags, = struct.unpack_from('>H', d, o+38)
        lo, hi = struct.unpack_from('>3f', d, o), struct.unpack_from('>3f', d, o+16)
        if flags & F_DYN and flags & F_ACTIVE and not flags & F_FREE and lo != hi:
            out[o >> 7] = ((lo[2]+hi[2])/2, (lo[1]+hi[1])/2, (lo[0]+hi[0])/2), max(h-l for h, l in zip(hi, lo))
    return out


# ---------------------------------------------------------------- queries
def hits(x, z, static=None, dyn=()):
    """All surfaces on the vertical line, highest first. ny > 0: seen from above."""
    E = static.candidates(x, z) if static else []
    for b in dyn or ():
        if b.lo[0]-.1 <= x <= b.hi[0]+.1 and b.lo[2]-.1 <= z <= b.hi[2]+.1:
            E = E + [(b, t) for t in b.tris]
    out = []
    for b, (p, q, r, mat, _) in E:
        ax, az, bx, bz = q[0]-p[0], q[2]-p[2], r[0]-p[0], r[2]-p[2]
        d = az*bx - ax*bz                         # y component of (q-p) x (r-p)
        if abs(d) < 1e-9:
            continue
        u = ((z-p[2])*bx - (x-p[0])*bz)/d
        v = (az*(x-p[0]) - ax*(z-p[2]))/d
        if u < -1e-4 or v < -1e-4 or u+v > 1.0001:
            continue
        ay, by = q[1]-p[1], r[1]-p[1]
        nx, nz = ay*bz - az*by, ax*by - ay*bx
        out.append(Hit(p[1]+u*ay+v*by, d/math.sqrt(nx*nx+d*d+nz*nz), b.kind, b.index, mat, b.flags))
    out.sort(reverse=True)
    return out


def floor(x, z, y, static=None, dyn=(), step=0.3, min_ny=0.5, radius=0.0):
    """Highest surface facing up, not steeper than min_ny (0.5 = 60 degrees), at most `step` above y.
    radius > 0 also samples 8 points on a circle: the hero can stand on an edge with the centre outside."""
    best = None
    for i in range(9 if radius else 1):
        a = i*math.pi/4
        r = radius if i else 0.0
        for h in hits(x+r*math.sin(a), z+r*math.cos(a), static, dyn):
            if h.y <= y+step and h.ny >= min_ny:
                if best is None or h.y > best.y:
                    best = h
                break
    return best
