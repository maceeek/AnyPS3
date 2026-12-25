"""Static questions about a fragment program whose answer depends on data the binary does contain (not a second translator).

divergent_derivatives: the runtime accepts TEX/TXP/TXB/DDX/DDY inside IF, but raises a fault flag when the four pixels of a quad disagree
about the branch (rsx_graphics_fp.py `quad_mask`), and that flag stops the run (rsx_graphics.py validate_pending). The analysis below says
whether the branch condition can differ inside a quad at all: a condition computed only from embedded constants is the same for the whole draw.
"""
from . import containers as C

DERIVATIVE = {21, 22, 23, 24, 49}
TEXTURE = {23, 24, 25, 47, 49}
COMPONENTWISE = {1, 2, 3, 4, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 31}
NO_SOURCES = {0, 18, 32, 33, 61, 62}
SOURCES = {2: 2, 3: 2, 4: 3, 25: 3, 31: 3, 38: 2, 43: 3, 46: 3, 54: 2, 56: 2, 58: 2, 59: 2, **{op: 2 for op in range(5, 16)}}


def instructions(code):
    """[(word offset, opcode, d, s0, s1, s2)] of the microcode."""
    at, out = 0, []
    while at < len(code):
        d, a, b, c = C.fragment_words(code, at)
        op = (d >> 24 & 63) | (b >> 31) << 6
        out.append((at // 4, op, d, a, b, c))
        at += 32 if op < 64 and 2 in (a & 3, b & 3, c & 3) else 16
    return out


def inputs(code):
    """Interpolated inputs that rsx_execute_draw counts as used (any source of type 1, also one the opcode ignores)."""
    return {d >> 13 & 15 for _, _, d, a, b, c in instructions(code) if 1 in (a & 3, b & 3, c & 3)}


def required_outputs(used):
    """Per input the vertex output mask bits (0x1ff4) it needs: (bits, all of them needed), as in rsx_execute_draw."""
    out = {}
    for i in used:
        if 1 <= i <= 13:
            out[i] = (5, False) if i == 1 else (10, False) if i == 2 else (0x10, True) if i == 3 else (1 << (i + 10), True) if i < 12 else (1 << i, True)
    return out


def available(need, mask):
    return all(mask & bits == bits if every else mask & bits for bits, every in need.values())


class _State:
    def __init__(self):
        self.r = bytearray(48 * 8)   # one flag per 16-bit half of every component: 1 = may differ inside a quad
        self.cc = [[0] * 4, [0] * 4]

    def copy(self):
        other = _State()
        other.r[:] = self.r
        other.cc = [list(c) for c in self.cc]
        return other

    def join(self, other):
        for i, v in enumerate(other.r):
            self.r[i] |= v
        for n in (0, 1):
            self.cc[n] = [a | b for a, b in zip(self.cc[n], other.cc[n])]


def _slots(index, half, component):
    if half:   # H[2r] = halves of R[r].xy, H[2r+1] = halves of R[r].zw
        at = (index // 2) * 8 + (index & 1) * 4 + component
        return (at,)
    at = index * 8 + component * 2
    return (at, at + 1)


def divergent_derivatives(code):
    """[(word offset of the derivative/texture instruction, word offset of the IF)] reached under a condition that may vary."""
    program = instructions(code)
    position = {w: n for n, (w, *_) in enumerate(program)}
    position[len(code) // 4] = len(program)
    found = []

    def source(state, raw, component):
        kind = raw & 3
        lane = raw >> (9 + 2 * component) & 3
        if kind == 0:
            return any(state.r[s] for s in _slots(raw >> 2 & 63, raw & 256, lane))
        return kind == 1

    def run(state, begin, end, varying):
        n = begin
        while n < end:
            w, op, d, a, b, c = program[n]
            test, bank = a >> 18 & 7, a >> 31
            lanes = [state.cc[bank][a >> (21 + 2 * i) & 3] for i in range(4)] if test not in (0, 7) else [0] * 4
            if op == 66:
                other, after = position[b & 0x7fffffff], position[c]
                inner = varying or ([w] if any(lanes) else None)
                left, right = state.copy(), state.copy()
                run(left, n + 1, other, inner)
                run(right, other, after, inner)
                left.join(right)
                state.r[:], state.cc = left.r, left.cc
                n = after
                continue
            if op in (67, 68):
                after = position[c]
                inner = varying or ([w] if any(lanes) else None)
                for _ in range(8):   # joins only grow; a few passes reach the fixed point of these short programs
                    body = state.copy()
                    run(body, n + 1, after, inner)
                    before = bytes(state.r), str(state.cc)
                    state.join(body)
                    if before == (bytes(state.r), str(state.cc)):
                        break
                n = after
                continue
            if op >= 64:
                n += 1
                continue
            if op in DERIVATIVE and varying and test:
                found.append((w, varying[0]))
            if op not in NO_SOURCES:
                raws = (a, b, c)[:SOURCES.get(op, 1)]
                every = any(source(state, raw, i) for raw in raws for i in range(4))
                half, index = d & 128, d >> 1 & 63
                values = {}
                for i in range(4):
                    if d >> (9 + i) & 1:
                        value = any(source(state, raw, i) for raw in raws) if op in COMPONENTWISE else every
                        values[i] = int(op in TEXTURE or op in (21, 22) or value or bool(varying) or bool(lanes[i]))
                for i, value in values.items():
                    if not d >> 30 & 1:
                        for s in _slots(index, half, i):
                            state.r[s] = value | (state.r[s] if test != 7 else 0)
                    if d & 256:
                        target = a >> 30 & 1
                        state.cc[target][i] = value | (state.cc[target][i] if test != 7 else 0)
            n += 1

    run(_State(), 0, len(program), None)
    return sorted(set(found))
