"""PPUFAST page emitter: block-granular accounting and registers in locals.

Each 4 KiB guest page becomes one C++ function. The step counter and the
next PC are page-function locals; architectural registers (GPR, FPR, CR,
LR, CTR, XER) are locals of each straight-line block:

* a block loads the registers it references at its head; every register an
  instruction writes is stored back right after that instruction
  (write-through). Reads never reload from PpuState inside a block, so guest
  stores and out-of-line calls cannot force reloads, and the CPU state is
  architecturally current after each instruction;
* steps are added once per block; the block head performs the existing
  scheduling-slice check, so the preemption cut stays block granular;
* every point where an exception may leave the block first publishes the
  exact PC and counted step number of that instruction ("sync"). For guest
  memory this happens only on the out-of-line path; for other throwing
  helpers (FP, VMX modes, reservations, indirect targets, traps) it precedes
  the instruction. A STOP therefore still reports the faulting instruction,
  its counted steps and the architectural registers before it, without any
  exception landing pad in the page function;
* runtime services (sc, HLE imports) get PC/steps published before the call,
  exactly like the per-instruction accounting; their PpuBlocked retry
  therefore repeats the same work;
* the hard step budget is checked at every block head: a block that would
  cross it is not entered and the stop reports that block's head PC with the
  exact executed step count (never more than the budget);
* per-instruction trace (and the exact mid-block budget cut) is a generator
  option for diagnostic builds (`trace=True`). Ordinary builds reject a
  runtime trace request explicitly instead of silently not tracing.

Bodies come from flow.lift. Their textual register accesses are rewritten to
locals; any form that would touch a localized field through `state` and is
not recognised here is rejected (fail closed), never silently mis-synced.
"""
from dataclasses import dataclass
import json
import re

from .errors import AnyPS3Error


@dataclass(frozen=True)
class EmitOptions:
    max_steps: int
    gpr_locals: bool = True
    trace: bool = False
    compact: bool = True


GPR = re.compile(r'(?<![\w.])r\[(\d+)\]')
FPR = re.compile(r'state\.fpr\[(\d+)\]')
COMPARE = re.compile(r'\bcompare\(state, (\d), ([^;]*)\);')
RECORD = re.compile(r'\brecord\(state, ([^;]*)\);')
BRANCH = re.compile(r'\bbranch_test\(state, (\d+), (\d+)\)')
SHIFT = re.compile(r'\barithmetic_shift\(state, ')
STATE_CALL = re.compile(r'\b([A-Za-z_]\w*)(?:<[^<>()]*>)?\(state\s*[,)]')
CALL = re.compile(r'\b([A-Za-z_][\w:]*)\s*(?:<[^<>()]*>)?\s*\(')
MEMORY_HELPERS = ('ppu_load', 'ppu_store', 'ppu_read_bytes', 'ppu_write_bytes')
# Helpers that receive `state` but touch only FPSCR/VSCR/VR, guest memory or
# the reservation; fp_compare/fp_move_field also write CR and are synchronised.
STATE_SAFE = re.compile(r'^(fp_\w+|vmx_\w+|scope|ppu_load|ppu_store|ppu_read_bytes|ppu_write_bytes|ppu_load_reserved|ppu_store_conditional)$')
CR_SYNC_CALLS = ('fp_compare(', 'fp_move_field(')
# Calls that can neither throw nor observe PpuState.
NOTHROW = {'UINT64_C', 'UINT32_C', 'INT64_C', 'INT32_C', 'Wide', 'rotl64', 'rotl32', 'sign_word', 'signed_word',
           'leading_zeroes', 'divide_integer', 'ppu_cmp', 'ppu_crset', 'ppu_bt', 'ppu_sra', 'static_cast',
           '__builtin_bswap16', '__builtin_bswap32', '__builtin_bswap64', 'for', 'if', 'while', 'switch',
           'sizeof', 'std::atomic_thread_fence', 'timebase_ticks', 'fp_widen', 'vmx_word', 'fp_subtract_operand', 'data',
           # Pure VMX byte/word helpers (vector.py): no state, no throw.
           'vmx_logic', 'vmx_select', 'vmx_permute', 'vmx_shift_left_double', 'vmx_merge', 'vmx_word_add', 'vmx_float_compare'}
TRANSFER_PRIMARY = (16, 18)
# Cell/PowerPC priority and dispatch-delay hints, all architectural no-ops:
# or 1,1,1 / or 6,6,6 (low / medium-low thread priority) and or 28..31,28..31,28..31
# (db8cyc..db16cyc). Guest wait loops are built from them.
SPIN_HINTS = frozenset(0x7C000378 | (n << 21) | (n << 16) | (n << 11) for n in (1, 6, 28, 29, 30, 31))

def identity(word):
    """ori r0,r0,0 (the preferred no-op) and or rx,rx,rx (Rc=0) leave every register as it is."""
    return word == 0x60000000 or (word & 0xfc0007ff) == 0x7c000378 and (word >> 21) & 31 == (word >> 16) & 31 == (word >> 11) & 31


HELPERS_CPP = r'''
// A block containing a guest spin hint issues one host spin-wait hint: the
// guest delay/priority request becomes a pause instead of vanishing, so wait
// loops leave the SMT sibling (SPU lanes, RSX worker) its pipeline share.
#if defined(__x86_64__) || defined(__i386__)
#define ANYPS3_SPIN_HINT() __builtin_ia32_pause()
#else
#define ANYPS3_SPIN_HINT() ((void)0)
#endif
// flow.py checked_target's stop, raised after the caller published PC/steps.
[[noreturn,gnu::noinline,gnu::cold]] inline void ppu_target_range(){throw std::runtime_error("branch target outside 32-bit space");}
// Page switch selector: word slot of pc in the page at base (0..1023 for an
// aligned in-page pc). Rotating instead of shifting keeps it a bijection:
// misaligned or out-of-page values land at >= 1024, never on a case.
[[maybe_unused,gnu::always_inline]] static inline std::uint32_t ppu_page_slot(std::uint32_t pc,std::uint32_t base){
    const std::uint32_t offset=pc-base;return (offset>>2)|(offset<<30);
}
// Host-call return prediction. A call (bl to another page, bctrl out of the
// page) whose continuation C is a head of the calling page pushes C and calls
// the callee as a host function; a bclr whose next PC equals the innermost
// pushed C pops it and returns to that host frame, which continues at C's
// block head by goto, the block ppu_dispatch(C) reaches. Only equality with
// the actual next PC is used, so any guest LR value stays exact.
// Invariant while guest code runs: ppu_ret_depth equals the number of live
// host call frames since anyps3_entry (its base). A pop returns exactly one
// frame. Every other page-function return (slice cut, runtime call, guest
// return to the host, STOP) leaves depth above the returning frame's own
// slot, so each frame passes it on unchanged up to anyps3_entry, which
// restores the base before it dispatches again (exceptions unwind the frames
// the same way). A full stack keeps the tail-call transfer; the limit
// (ANYPS3_PPU_RET_DEPTH, 0..64, anyps3_entry) never exceeds the array.
constexpr std::uint32_t PPU_RET_FULL=UINT32_MAX;
template<class S> [[maybe_unused,gnu::always_inline]] static inline std::uint32_t ppu_ret_push(S& state,std::uint32_t continuation){
    const std::uint32_t depth=state.ppu_ret_depth;
    if(depth>=state.ppu_ret_limit)return PPU_RET_FULL;
    state.ppu_ret_stack[depth]=continuation;state.ppu_ret_depth=depth+1;return depth;
}
template<class S> [[maybe_unused,gnu::always_inline]] static inline bool ppu_ret_pop(S& state,std::uint32_t pc){
    const std::uint32_t depth=state.ppu_ret_depth;
    if(!depth || state.ppu_ret_stack[depth-1]!=pc)return false;
    state.ppu_ret_depth=depth-1;return true;
}
// PPUFAST local-register forms of the flow.py CR/XER/CTR helpers.
[[maybe_unused,gnu::always_inline]] static inline unsigned ppu_cmp(std::uint64_t a,std::uint64_t b,bool wide,bool signed_compare,std::uint64_t xer){
    if(!wide){a&=UINT32_MAX;b&=UINT32_MAX;}
    if(signed_compare){const auto sign=wide?UINT64_C(0x8000000000000000):UINT64_C(0x80000000);a^=sign;b^=sign;}
    return (a<b?8u:a>b?4u:2u)|unsigned((xer>>31)&1);
}
[[maybe_unused,gnu::always_inline]] static inline std::uint32_t ppu_crset(std::uint32_t cr,unsigned field,unsigned nibble){
    const unsigned shift=(7-field)*4;return (cr&~(UINT32_C(15)<<shift))|(nibble<<shift);
}
[[maybe_unused,gnu::always_inline]] static inline bool ppu_bt(std::uint64_t& ctr,std::uint32_t cr,unsigned bo,unsigned bi){
    if(!(bo&4))--ctr;
    const bool count_ok=(bo&4) || ((ctr!=0)!=bool(bo&2));
    const bool condition_ok=(bo&16) || (((cr>>(31-bi))&1)==unsigned(bool(bo&8)));
    return count_ok && condition_ok;
}
[[maybe_unused,gnu::always_inline]] static inline std::uint64_t ppu_sra(std::uint64_t& xer,std::uint64_t value,unsigned amount,unsigned width){
    if(width==32)value&=UINT32_MAX;
    const bool negative=(value>>(width-1))&1;
    const auto discarded=amount>=width?value:amount?value&((UINT64_C(1)<<amount)-1):0;
    xer=(xer&~UINT64_C(0x20000000))|((negative && discarded)?UINT64_C(0x20000000):0);
    if(amount>=width)return negative?UINT64_MAX:0;
    if(width==32)value=((value&UINT32_MAX)^UINT64_C(0x80000000))-UINT64_C(0x80000000);
    return amount?(value>>amount)|(negative?UINT64_MAX<<(64-amount):0):value;
}
'''


def ret_call(callee, continuation):
    """Host call of `callee` with `continuation` pushed (HELPERS_CPP ppu_ret_*).

    Matched return: continue at the continuation's block head, as ppu_dispatch
    would. Any other return of the callee chain is passed on unchanged; a full
    stack falls through to the caller's tail transfer.
    """
    return (f"if(const std::uint32_t ppu_d=ppu_ret_push(state,0x{continuation:x}u);ppu_d!=PPU_RET_FULL){{{callee};"
            f"if(state.ppu_ret_depth!=ppu_d)return;steps_v=state.steps;goto ppu_{continuation:x};}}")


def step_slow_cpp(max_steps: int) -> str:
    """Exact per-instruction accounting for trace builds; block-head budget stop."""
    return '\n'.join([
        '[[noreturn,gnu::noinline,gnu::cold]] inline void ppu_step_limit(){throw std::runtime_error("execution step limit reached");}',
        '[[gnu::noinline,gnu::cold]] inline void ppu_step_slow(PpuState& state,std::uint32_t pc,std::uint64_t steps,std::uint64_t lr,std::uint64_t r1,std::uint64_t r3){',
        f'    if(steps>=UINT64_C({max_steps})){{state.pc=pc;state.steps=steps;throw std::runtime_error("execution step limit reached");}}',
        '    if(state.ppu_trace)std::fprintf(stderr,"trace pc=0x%08" PRIx32 " lr=0x%08" PRIx64 " r1=0x%08" PRIx64 " r3=0x%016" PRIx64 "\\n",pc,lr,r1,r3);',
        '}'])


def field(name):
    """Local name -> its PpuState field."""
    if name.startswith('gpr'):
        return f'state.r[{name[3:]}]'
    if name.startswith('fpr'):
        return f'state.fpr[{name[3:]}]'
    return {'cr_l': 'state.cr', 'lr_l': 'state.lr', 'ctr_l': 'state.ctr', 'xer_l': 'state.xer'}[name]


def declaration(name):
    return f'std::uint32_t {name}=state.cr;' if name == 'cr_l' else f'std::uint64_t {name}={field(name)};'


LOCAL = re.compile(r'\b(gpr\d+|fpr\d+|cr_l|lr_l|ctr_l|xer_l)\b')
STEPS = re.compile(r'\bstate\.steps\b')


def written_locals(body):
    names = set(re.findall(r'(?<![\w.])(gpr\d+|fpr\d+|cr_l|lr_l|ctr_l|xer_l)\s*(?:=(?!=)|\+=|-=|\|=|&=|\^=)', body))
    if any(not int(bo) & 4 for bo in re.findall(r'ppu_bt\(ctr_l,cr_l,(\d+),', body)):
        names.add('ctr_l')
    if 'ppu_sra(xer_l' in body:
        names.add('xer_l')
    return names


def call_arguments(text, start):
    """Split the argument list beginning after text[start-1]=='(' -> (args, end)."""
    depth, args, current, i = 0, [], [], start
    while i < len(text):
        c = text[i]
        if c in '([{':
            depth += 1
        elif c in ')]}':
            if depth == 0:
                args.append(''.join(current).strip())
                return args, i + 1
            depth -= 1
        elif c == ',' and depth == 0:
            args.append(''.join(current).strip())
            current = []
            i += 1
            continue
        current.append(c)
        i += 1
    raise AnyPS3Error(f"Unbalanced guest memory helper call: {text}")


MEMORY_CALL = re.compile(r'\b(ppu_load|ppu_store|ppu_read_bytes|ppu_write_bytes)(?:<(\d+)>)?\(state,')


LFS = re.compile(r'fp_widen\(static_cast<std::uint32_t>\(ppu_load<4>\(state, *([^()]+)\)\)\)')
STFS = re.compile(r'\bppu_store<4>\(state, *([^(),]+), *fp_store_single\(([^()]+)\)\)')
FP_LAZY = re.compile(r'\bfp_(add|multiply|divide|sqrt|fused)_lazy\(')
FP_OP = {'add': 1, 'multiply': 2, 'divide': 3, 'sqrt': 4, 'fused': 5}


def unlikely_unless(test, slow):
    return f'if(__builtin_expect(!{test},0)){{{slow}}}'


def expand_single(body, sync):
    """lfs/stfs as one access with its conversion (ppu_compact.py); the slow paths convert like the lifted form."""
    body = LFS.sub(lambda m: (f'({{const std::uint64_t ppu_a=({m[1]});std::uint64_t ppu_v;' + unlikely_unless(
        'ppu_page_lfs(state,ppu_a,ppu_v)', f'{sync}ppu_v=fp_widen(static_cast<std::uint32_t>(ppu_load_slow(state,ppu_a,4)));') + 'ppu_v;})'), body)
    return STFS.sub(lambda m: (f'({{const std::uint64_t ppu_a=({m[1]});' + unlikely_unless(
        f'ppu_page_stfs(state,ppu_a,{m[2]})', f'{sync}ppu_store_slow(state,ppu_a,4,fp_store_single({m[2]}));') + '})'), body)


def expand_fp(body, sync, address):
    """Lazy FP arithmetic through the shared copies; PC/steps are published only for the exact form."""
    m = FP_LAZY.search(body)
    if not m:
        return body
    args, end = call_arguments(body, m.end())
    kind, op = m[1], FP_OP[m[1]]
    operands = {'add': 2, 'multiply': 2, 'divide': 2, 'sqrt': 1, 'fused': 3}[kind]
    if args[0] != 'state' or len(args) < 1 + operands or any('_lazy' in a for a in args):
        raise AnyPS3Error(f"Unexpected lazy FP helper form at 0x{address:08x}: {body}")
    precision = args[1 + operands] if len(args) > 1 + operands else '53'
    negate = args[5] if len(args) > 5 else 'false'
    if precision not in ('24', '53') or negate not in ('true', 'false') or len(args) > (6 if kind == 'fused' else 2 + operands):
        raise AnyPS3Error(f"Unexpected lazy FP helper form at 0x{address:08x}: {body}")
    if negate == 'true':
        op = 6
    # fp_fused_lazy(state,a,c,b) computes a*c+b; fp_lazy takes (a,b,c).
    names = [f'ppu_x{i}' for i in range(operands)]
    order = {1: [names[0], '0', '0'], 2: [*names, '0'], 3: [names[0], names[-1], names[1] if operands > 1 else '0']}[operands]
    code = ('({' + ''.join(f'const std::uint64_t {n}={a};' for n, a in zip(names, args[1:])) +
            f'PpuFpResult ppu_f=ppu_fp_try<{op},{precision}>(state,{",".join(order)});' +
            unlikely_unless('ppu_f.ok', f'{sync}ppu_f.value=fp_{kind}_lazy(state,{",".join([*names, *args[1 + operands:]])});') + 'ppu_f.value;})')
    return body[:m.start()] + code + body[end:]


def expand_memory(body, sync, address, compact=False):
    """Fast path; publication only on the out-of-line path (GNU statement expressions).

    compact: the shared access stubs (ppu_compact.py) instead of the inlined admission check.
    """
    while True:
        m = MEMORY_CALL.search(body)
        if not m:
            return body
        args, end = call_arguments(body, m.end())
        helper, width = m[1], m[2]
        scalar = 'ppu_page_' if compact else 'ppu_try_'
        if helper == 'ppu_load' and len(args) == 1:
            code = (f'({{const std::uint64_t ppu_a=({args[0]});std::uint64_t ppu_v;' + unlikely_unless(
                f'{scalar}load<{width}>(state,ppu_a,ppu_v)', f'{sync}ppu_v=ppu_load_slow(state,ppu_a,{width});') + 'ppu_v;})')
        elif helper == 'ppu_store' and len(args) == 2:
            code = (f'({{const std::uint64_t ppu_a=({args[0]});const std::uint64_t ppu_s=({args[1]});' + unlikely_unless(
                f'{scalar}store<{width}>(state,ppu_a,ppu_s)', f'{sync}ppu_store_slow(state,ppu_a,{width},ppu_s);') + '})')
        elif helper in ('ppu_read_bytes', 'ppu_write_bytes') and len(args) == 3 and not width:
            kind = 'read' if helper == 'ppu_read_bytes' else 'write'
            # The quadword stubs need the alignment that lvx/stvx apply to the address.
            if compact and args[2] == '16' and '& ~UINT64_C(15)' in body[:m.start()]:
                test = f"ppu_page_{'lvx' if kind == 'read' else 'stvx'}(state,ppu_a&~UINT64_C(15),{args[1]})"
            else:
                test = f'ppu_try_{kind}_bytes(state,ppu_a,{args[1]},ppu_n)'
            code = (f'({{const std::uint64_t ppu_a=({args[0]});const unsigned ppu_n=({args[2]});' + unlikely_unless(
                test, f'{sync}ppu_{kind}_bytes_slow(state,ppu_a,{args[1]},ppu_n);') + '})')
        else:
            raise AnyPS3Error(f"Unexpected guest memory helper form at 0x{address:08x}: {body}")
        body = body[:m.start()] + code + body[end:]


class PageEmitter:
    def __init__(self, options: EmitOptions, heads, by_address, runtime_operation):
        self.options = options
        self.heads = heads
        self.by_address = by_address
        self.runtime_operation = runtime_operation
        self.pages = {}
        self.loop_heads = self.tight_loops()
        # Largest block count; anyps3_entry derives the budget bound from it (head_bound()).
        self.max_count = 0

    def tight_loops(self, span=256):
        """Heads of the blocks inside a loop of at most `span` guest bytes (direct backward branch within one page)."""
        inside = set()
        for inst in self.by_address.values():
            if inst.word >> 26 in TRANSFER_PRIMARY and not inst.word & 1 and inst.successors:
                target = inst.successors[0]
                if target <= inst.address < target + span and target >> 12 == inst.address >> 12:
                    inside.update(a for a in range(target, inst.address + 4, 4) if a in self.heads)
        return inside

    def head_bound(self):
        """K: below K steps no block can cross the budget (steps<K implies steps+count<=max_steps)."""
        return max(0, self.options.max_steps - self.max_count + 1)

    def page(self, number):
        return self.pages.setdefault(number, dict(cases=[], body=[]))

    # ---- body rewriting -------------------------------------------------
    def rewrite(self, body: str, address: int) -> str:
        body = body.replace('state.pc', 'pc_v')
        if not self.options.gpr_locals:
            return body
        body = GPR.sub(lambda m: f'gpr{m[1]}', body)
        body = FPR.sub(lambda m: f'fpr{m[1]}', body)
        body = body.replace('state.lr', 'lr_l').replace('state.ctr', 'ctr_l').replace('state.xer', 'xer_l')
        body = COMPARE.sub(lambda m: f'cr_l=ppu_crset(cr_l,{m[1]},ppu_cmp({m[2]},xer_l));', body)
        body = RECORD.sub(lambda m: f'cr_l=ppu_crset(cr_l,0,ppu_cmp({m[1]},0,true,true,xer_l));', body)
        body = BRANCH.sub(lambda m: f'ppu_bt(ctr_l,cr_l,{m[1]},{m[2]})', body)
        body = SHIFT.sub('ppu_sra(xer_l,', body)
        if any(call in body for call in CR_SYNC_CALLS):
            body = f'state.cr=cr_l;{{{body}}}cr_l=state.cr;'
        else:
            body = body.replace('state.cr', 'cr_l')
        for name in STATE_CALL.findall(body):
            if not STATE_SAFE.match(name):
                raise AnyPS3Error(f"PPU local-register emitter cannot prove helper {name} at 0x{address:08x} preserves registers.")
        for forbidden in ('state.r[', 'state.r)', 'state.lr', 'state.ctr', 'state.xer', 'state.fpr'):
            if forbidden in body:
                raise AnyPS3Error(f"PPU local-register emitter left {forbidden} at 0x{address:08x}: {body}")
        if re.search(r'\b(compare|record|branch_test|arithmetic_shift)\(state', body):
            raise AnyPS3Error(f"PPU local-register emitter left a CR/XER helper on state at 0x{address:08x}: {body}")
        if re.search(r'(?<![\w.])r\[', body):
            raise AnyPS3Error(f"PPU local-register emitter left a GPR array access at 0x{address:08x}: {body}")
        if 'state.cr' in body.replace('state.cr=cr_l;', '').replace('cr_l=state.cr;', ''):
            raise AnyPS3Error(f"PPU local-register emitter left CR on state at 0x{address:08x}: {body}")
        return body

    @staticmethod
    def needs_sync(body):
        """True if the instruction may throw/observe state outside the memory helpers' slow path."""
        if 'throw' in body or 'checked_target' in body:
            return True
        return bool(set(CALL.findall(body)) - NOTHROW - set(MEMORY_HELPERS))

    def reg(self, name):
        if not self.options.gpr_locals:
            return {'lr': 'state.lr', 'r1': 'state.r[1]', 'r3': 'state.r[3]'}[name]
        return {'lr': 'lr_l', 'r1': 'gpr1', 'r3': 'gpr3'}[name]

    # ---- page assembly ----------------------------------------------------
    def emit_block(self, block):
        count = len(block)
        first = block[0]
        page = self.page(first.address >> 12)
        page['cases'].append((first.address, f"goto ppu_{first.address:x};"))
        limit = self.options.max_steps - count if count <= self.options.max_steps else -1
        code = [f"ppu_{first.address:x}:"]
        self.max_count = max(self.max_count, count)
        if self.options.trace:
            code.append(f"    if(steps_v>=slice_v || *resched_v){{pc_v=0x{first.address:x};goto out;}}")
        else:
            # Budget at the head without a per-block compare: head_v (ppu_head_end,
            # anyps3_entry) is min(slice end, K) while steps<K, so no block below
            # it can cross the budget; from K on anyps3_entry admits one block per
            # dispatch by its recorded count (head_out: pc and count of this head).
            code.append(f"    if(steps_v>=head_v || *resched_v){{pc_v=0x{first.address:x};cnt_v={count};goto head_out;}}")
        if self.options.trace:
            code.append(f"    slow=trace_v || steps_v>UINT64_C({limit});" if limit >= 0 else "    slow=true;")
        else:
            if limit < 0:
                code.append(f"    state.pc=0x{first.address:x};state.steps=steps_v;ppu_step_limit();")
        if any(inst.word in SPIN_HINTS for inst in block):
            code.append("    ANYPS3_SPIN_HINT();")
        locals_ = {'lr_l', 'gpr1', 'gpr3'} if self.options.trace and self.options.gpr_locals else set()
        out, tail = [], None
        # Straight-line code pays for its size, a tight loop for its instruction count: loops keep the inlined forms.
        compact = self.options.compact and self.options.gpr_locals and first.address not in self.loop_heads

        def store(names):
            return ''.join(f'{field(n)}={n};' for n in sorted(names)) if self.options.gpr_locals else ''

        def publish(address, steps):
            return f'state.pc=0x{address:x};state.steps=steps_v+{steps};'
        for index, inst in enumerate(block):
            last = index == count - 1
            runtime_call = inst.word == 0 or inst.mnemonic == "sc"
            lines = []
            if self.options.trace:
                lines.append(f"if(__builtin_expect(slow,0)){{{publish(inst.address, index)}"
                             f"ppu_step_slow(state,0x{inst.address:x},steps_v+{index},{self.reg('lr')},{self.reg('r1')},{self.reg('r3')});}}")
            if runtime_call:
                if not last:
                    raise AnyPS3Error(f"Nonterminal runtime call in PPU block at 0x{inst.address:08x}.")
                call = self.runtime_operation(inst.address, inst.mnemonic, inst.cpp)
                lines.append(f"{publish(inst.address, index + 1)}{call}return;")
                out.append(f"    {{ /* {inst.word:08x} {inst.mnemonic} */ {' '.join(lines)} }}")
                tail = 'runtime'
                break
            if identity(inst.word) and not last:
                # Counted like every instruction (steps per block), no register traffic.
                out.append(f"    /* {inst.word:08x} {inst.mnemonic}: no-op */")
                continue
            body = inst.cpp.replace('if (taken && state.pc == RETURN_SENTINEL) return;',
                                    'if (taken && state.pc == RETURN_SENTINEL) { state.returned=true; STEPS_FINAL STORE_ALL goto out; }')
            body = self.rewrite(body, inst.address)
            locals_ |= set(LOCAL.findall(body))
            sync = publish(inst.address, index + 1)
            # bclr/bcctr: the 32-bit target check publishes only on its throw
            # path (the only reader of the published PC/steps there).
            body = body.replace('checked_target(target)', 'PPU_CHECKED_TARGET')
            lazy = FP_LAZY.search(body) is not None and compact
            # lfs/stfs and the lazy FP form sync on their own slow paths; only the rest of the statement counts here.
            calls = self.needs_sync(STFS.sub('', LFS.sub('0', FP_LAZY.sub('(', body))) if compact else body)
            if compact:
                body = expand_single(body, sync)
            body = body.replace('PPU_CHECKED_TARGET', f'({{if(__builtin_expect(target>UINT32_MAX,0)){{{sync}ppu_target_range();}}'
                                                      'static_cast<std::uint32_t>(target);})')
            if calls:
                lines.append(sync)
            if lazy:
                body = expand_fp(body, sync, inst.address)
            body = expand_memory(body, sync, inst.address, compact)
            written = store(written_locals(body))
            lines.append(body.replace('STORE_ALL', written) + written)
            out.append(f"    {{ /* {inst.word:08x} {inst.mnemonic} */ {' '.join(lines)} }}")
            primary, xo = inst.word >> 26, (inst.word >> 1) & 1023
            indirect = primary == 19 and xo in (16, 528)
            if not last and (indirect or primary in TRANSFER_PRIMARY):
                raise AnyPS3Error(f"Nonterminal transfer in PPU block at 0x{inst.address:08x}.")
            if last:
                tail = inst
        text = '\n'.join(out).replace('STEPS_FINAL', f'steps_v+={count};')
        decl = ' '.join(declaration(n) for n in sorted(locals_)) if self.options.gpr_locals else ''
        code.append(f"    {{ {decl}")
        code.append(text)
        if tail == 'runtime':
            code.append("    }")
            page['body'].extend(code)
            return
        code.append("    }")
        code.append(f"    steps_v+={count};")
        inst = tail
        primary, xo = inst.word >> 26, (inst.word >> 1) & 1023
        indirect = primary == 19 and xo in (16, 528)

        def transfer(target):
            if target in self.heads and target >> 12 == inst.address >> 12:
                return f"goto ppu_{target:x};"
            return f"@@XFER_{target:x}@@"
        continuation = (inst.address + 4) & 0xffffffff
        # Host-call form (functions(), HELPERS_CPP ppu_ret_*): only for a call
        # whose continuation is a head of this page, so the return can goto it.
        host_call = bool(inst.word & 1) and continuation in self.heads and continuation >> 12 == inst.address >> 12
        if indirect:
            if xo == 16:
                code.append("    if(ppu_ret_pop(state,pc_v)){state.steps=steps_v;state.pc=pc_v;return;}")
            # A target in this page re-enters the page's own dispatch switch; it
            # resolves heads and missing blocks exactly as ppu_dispatch would.
            code.append(f"    if((pc_v>>12)==0x{inst.address >> 12:x}u)goto ppu_dispatch_local;")
            if xo == 528 and host_call:
                code.append("    {state.steps=steps_v;state.pc=pc_v;" + ret_call('anyps3_dispatch_page(state)', continuation) +
                            "[[gnu::musttail]] return ppu_dispatch(state);}")
            else:
                code.append("    {state.steps=steps_v;state.pc=pc_v;[[gnu::musttail]] return ppu_dispatch(state);}")
        elif primary == 18:
            target = inst.successors[0]
            local = target in self.heads and target >> 12 == inst.address >> 12
            code.append("    " + (f"@@CALL_{target:x}_{continuation:x}@@" if host_call and not local else transfer(target)))
        elif primary == 16:
            target, fallthrough = inst.successors
            code.extend([f"    if(pc_v==0x{target:x}){transfer(target)}", "    " + transfer(fallthrough)])
        elif not inst.successors:
            code.append("    goto out;")
        else:
            code.append("    " + transfer((inst.address + 4) & 0xffffffff))
        page['body'].extend(code)

    def emit_trap(self, address, reason):
        page = self.page(address >> 12)
        page['cases'].append((address, f"goto ppu_{address:x};"))
        page['body'].append(
            f"ppu_{address:x}: state.pc=0x{address:x};state.steps=steps_v;"
            f"if(steps_v>=UINT64_C({self.options.max_steps}))throw std::runtime_error(\"execution step limit reached\");"
            f"state.steps=steps_v+1;throw std::runtime_error({json.dumps(reason)});")

    def emit_lifecycle(self, address, call):
        self.page(address >> 12)['cases'].append((address, f"{call} return;"))

    def functions(self):
        """(page, C++ text) for every page.

        A static transfer to another translated page tail-calls it directly
        (no dispatcher iteration); indirect transfers tail-call ppu_dispatch.
        The slice check at every block head still returns the whole chain to
        anyps3_entry, so scheduling, engines and exceptions are unchanged.
        """
        result = []
        def xfer(m):
            target = int(m[1], 16)
            if target >> 12 in self.pages:
                return f"{{state.steps=steps_v;state.pc=0x{target:x};[[gnu::musttail]] return page_{target >> 12:x}(state);}}"
            return f"{{pc_v=0x{target:x};goto out;}}"
        def call(m):
            target, continuation = int(m[1], 16), int(m[2], 16)
            if target >> 12 not in self.pages:
                return xfer(m)
            callee = f"page_{target >> 12:x}(state)"
            return f"{{state.steps=steps_v;state.pc=0x{target:x};{ret_call(callee, continuation)}[[gnu::musttail]] return {callee};}}"
        for number, code in sorted(self.pages.items()):
            code['body'] = [re.sub(r'@@CALL_([0-9a-f]+)_([0-9a-f]+)@@', call, re.sub(r'@@XFER_([0-9a-f]+)@@', xfer, line))
                            for line in code['body']]
            # Word slots, not raw PCs: GCC lowers a 4-byte-strided switch on
            # pc_v to a compare tree, the dense slot switch to one jump table.
            # ppu_page_slot is a bijection, so exactly the same pc_v values
            # reach each case and the default as with switch (pc_v).
            aligned = all(not address & 3 for address, _ in code['cases'])
            base = number << 12
            selector = f'ppu_page_slot(pc_v,0x{base:x}u)' if aligned else 'pc_v'
            cases = [f"    case 0x{(address - base) >> 2 if aligned else address:x}: /* 0x{address:x} */ {action}"
                     for address, action in code['cases']]
            missing = (f"    default: state.pc=pc_v;state.steps=steps_v;"
                       f"if(steps_v>=UINT64_C({self.options.max_steps}))throw std::runtime_error(\"execution step limit reached\");"
                       f"state.steps=steps_v+1;throw std::runtime_error(\"target has no statically translated block\");")
            # steps and reschedule are reference members: their addresses are
            # fixed, so the page reads/publishes them without reloading the
            # reference each time (every state.steps of the page goes through steps_p).
            body = [STEPS.sub('(*steps_p)', line) for line in
                    (*cases, missing, '    }', *code['body'], '    head_out: __attribute__((unused)); state.ppu_head_exit=(std::uint64_t(cnt_v)<<32)|pc_v;',
                     '    out: __attribute__((unused)); state.steps=steps_v;state.pc=pc_v;return;')]
            result.append((number, '\n'.join([
                f'void page_{number:x}(PpuState& state) {{',
                '    [[maybe_unused]] auto& r=state.r;',
                '    std::uint64_t* const steps_p=&state.steps;',
                '    std::uint64_t steps_v=*steps_p;[[maybe_unused]] const std::uint64_t slice_v=state.ppu_slice_end,head_v=state.ppu_head_end;[[maybe_unused]] const bool trace_v=state.ppu_trace;',
                '    [[maybe_unused]] const bool* const resched_v=&state.reschedule;',
                '    std::uint32_t pc_v=state.pc;[[maybe_unused]] std::uint32_t cnt_v=0;[[maybe_unused]] bool slow=false;',
                '    ppu_dispatch_local: __attribute__((unused));',
                f'    switch ({selector}) {{', *body,
                '}'])))
        return result
