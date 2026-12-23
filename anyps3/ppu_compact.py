"""Compact guest memory and FP forms for translated PPU pages.

Translated game code is cold in the cache sense: a frame walks through more than a megabyte of host text once, and the guest
thread spent most of its cycles waiting for instruction fetches from L3 (HIRES10: 60 % of the dispatch slots empty, 4-6 L2
instruction misses per 1000 instructions). An inlined admission check is ~60 bytes per guest load or store and another ~60
for an lfs. The stubs below hold one shared copy of each form in a few hot cache lines; a use costs a call and one branch.

ppu_page_load/store<N>, ppu_page_lfs/stfs, ppu_page_lvx/stvx have the contract of ppu_try_load/ppu_try_store (ppu_memory.py):
true = done through the inline view, false = nothing happened and the caller publishes PC/steps and takes the admitted path.
The admission test is the same one (address below 4 GiB, inside one 4 KiB page, no blocker bit of the access kind) and the
guest access is the same single byte-reversed MOVBE (VMOVDQA for quadwords: one atomic access on every AVX processor, see
GuestMemory::atomic_load16). The answer comes back in the carry flag. The stubs only touch the registers named as operands or
clobbers; the redzone clobber (GCC 15) lets them push a return address in a leaf page function. Other compilers or ISAs use
the inlined forms.
"""

CPP = r'''
#if defined(__x86_64__) && defined(__MOVBE__) && defined(__AVX__) && defined(__linux__) && defined(__GNUC__) && !defined(__clang__) && __GNUC__>=15 && !defined(ANYPS3_PPU_INLINE_ACCESS)
#define ANYPS3_PPU_STUBS 1
#endif
#if defined(ANYPS3_PPU_STUBS)
// rdi: PpuState, rax: guest address, rsi: store value or private quadword; scratch rdx (view base), rcx.
#define ANYPS3_PPU_STUB [[gnu::naked,gnu::noinline,gnu::used,gnu::hot]] inline
#define ANYPS3_PPU_STUB_IN "movq %c0(%%rdi),%%rdx\n\tmovq (%%rdx),%%rdx\n\t"
#define ANYPS3_PPU_STUB_SPAN "movabsq $0xffffffff00000fff,%%rcx\n\tandq %%rax,%%rcx\n\tcmpq %1,%%rcx\n\tja 1f\n\t"
#define ANYPS3_PPU_STUB_PAGE "movl %%eax,%%ecx\n\tshrl $12,%%ecx\n\ttestb %2,%c3(%%rdx,%%rcx)\n\tjne 1f\n\t"
#define ANYPS3_PPU_STUB_OUT "\n\tret\n1:\tstc\n\tret"
#pragma GCC diagnostic push
#pragma GCC diagnostic ignored "-Winvalid-offsetof"
#define ANYPS3_PPU_STUB_ARGS(limit,block) "i"(__builtin_offsetof(PpuState,ppu_inline_base)),"i"(limit),"i"(int(GuestMemory::InlineFlat::block)),"i"(-std::int64_t(GuestMemory::InlineFlat::pages))
// TESTB clears the carry flag and nothing after it writes flags: carry clear = done.
template<unsigned N> ANYPS3_PPU_STUB void ppu_stub_load(){
    if constexpr(N==1)asm(ANYPS3_PPU_STUB_IN ANYPS3_PPU_STUB_SPAN ANYPS3_PPU_STUB_PAGE "movzbl (%%rdx,%%rax),%%eax" ANYPS3_PPU_STUB_OUT::ANYPS3_PPU_STUB_ARGS(4095,load_block));
    else if constexpr(N==2)asm(ANYPS3_PPU_STUB_IN ANYPS3_PPU_STUB_SPAN ANYPS3_PPU_STUB_PAGE "movbew (%%rdx,%%rax),%%cx\n\tmovzwl %%cx,%%eax" ANYPS3_PPU_STUB_OUT::ANYPS3_PPU_STUB_ARGS(4094,load_block));
    else if constexpr(N==4)asm(ANYPS3_PPU_STUB_IN ANYPS3_PPU_STUB_SPAN ANYPS3_PPU_STUB_PAGE "movbel (%%rdx,%%rax),%%eax" ANYPS3_PPU_STUB_OUT::ANYPS3_PPU_STUB_ARGS(4092,load_block));
    else asm(ANYPS3_PPU_STUB_IN ANYPS3_PPU_STUB_SPAN ANYPS3_PPU_STUB_PAGE "movbeq (%%rdx,%%rax),%%rax" ANYPS3_PPU_STUB_OUT::ANYPS3_PPU_STUB_ARGS(4088,load_block));
}
template<unsigned N> ANYPS3_PPU_STUB void ppu_stub_store(){
    if constexpr(N==1)asm(ANYPS3_PPU_STUB_IN ANYPS3_PPU_STUB_SPAN ANYPS3_PPU_STUB_PAGE "movb %%sil,(%%rdx,%%rax)" ANYPS3_PPU_STUB_OUT::ANYPS3_PPU_STUB_ARGS(4095,store_block));
    else if constexpr(N==2)asm(ANYPS3_PPU_STUB_IN ANYPS3_PPU_STUB_SPAN ANYPS3_PPU_STUB_PAGE "movbew %%si,(%%rdx,%%rax)" ANYPS3_PPU_STUB_OUT::ANYPS3_PPU_STUB_ARGS(4094,store_block));
    else if constexpr(N==4)asm(ANYPS3_PPU_STUB_IN ANYPS3_PPU_STUB_SPAN ANYPS3_PPU_STUB_PAGE "movbel %%esi,(%%rdx,%%rax)" ANYPS3_PPU_STUB_OUT::ANYPS3_PPU_STUB_ARGS(4092,store_block));
    else asm(ANYPS3_PPU_STUB_IN ANYPS3_PPU_STUB_SPAN ANYPS3_PPU_STUB_PAGE "movbeq %%rsi,(%%rdx,%%rax)" ANYPS3_PPU_STUB_OUT::ANYPS3_PPU_STUB_ARGS(4088,store_block));
}
// lfs: the word is loaded once. fp_widen of a normal binary32 or zero is the host widening; for the others (denormal, infinity,
// NaN: the exponent field is all zeros or ones) the raw word returns with the zero flag set and fp_widen_special converts it.
ANYPS3_PPU_STUB void ppu_stub_lfs(){
    asm(ANYPS3_PPU_STUB_IN ANYPS3_PPU_STUB_SPAN ANYPS3_PPU_STUB_PAGE
        "movbel (%%rdx,%%rax),%%eax\n\t"
        "leal (%%rax,%%rax),%%ecx\n\t"         // magnitude << 1
        "leal -0x01000000(%%rcx),%%edx\n\t"    // exponent-1 in the top byte: 0..253 for normal numbers
        "cmpl $0xfe000000,%%edx\n\tjae 2f\n\t"
        "vmovd %%eax,%%xmm0\n\tvcvtss2sd %%xmm0,%%xmm0,%%xmm0\n\tvmovq %%xmm0,%%rax\n\t"
        "3:\torl $1,%%ecx\n\tret\n"            // carry clear, zero clear
        "2:\tshlq $32,%%rax\n\ttestl %%ecx,%%ecx\n\tje 3b\n\t" // +-0 keeps only its sign
        "shrq $32,%%rax\n\txorl %%ecx,%%ecx\n\tret\n" // carry clear, zero set
        "1:\torl $1,%%ecx\n\tstc\n\tret"::ANYPS3_PPU_STUB_ARGS(4092,load_block));
}
// stfs: fp_store_single for exponents above 896 and +-0; smaller magnitudes are refused like a blocked access (the caller's
// slow path converts them).
ANYPS3_PPU_STUB void ppu_stub_stfs(){
    asm(ANYPS3_PPU_STUB_IN ANYPS3_PPU_STUB_SPAN ANYPS3_PPU_STUB_PAGE
        "movq %%rsi,%%rcx\n\tshrq $52,%%rcx\n\tandl $2047,%%ecx\n\tcmpl $896,%%ecx\n\tjbe 2f\n"
        "3:\tpushq %%rsi\n\tmovq %%rsi,%%rcx\n\tshrq $29,%%rcx\n\tandl $0x3fffffff,%%ecx\n\tshrq $62,%%rsi\n\tshll $30,%%esi\n\torl %%esi,%%ecx\n\tpopq %%rsi\n\t"
        "movbel %%ecx,(%%rdx,%%rax)\n\tclc\n\tret\n"
        "2:\tleaq (%%rsi,%%rsi),%%rcx\n\ttestq %%rcx,%%rcx\n\tje 3b\n"
        "1:\tstc\n\tret"::ANYPS3_PPU_STUB_ARGS(4092,store_block));
}
// Quadwords: the address is 16-byte aligned by the instruction. Private side: 16 bytes of PpuState::vr.
ANYPS3_PPU_STUB void ppu_stub_lvx(){
    asm(ANYPS3_PPU_STUB_IN ANYPS3_PPU_STUB_SPAN ANYPS3_PPU_STUB_PAGE "vmovdqa (%%rdx,%%rax),%%xmm0\n\tvmovdqu %%xmm0,(%%rsi)" ANYPS3_PPU_STUB_OUT::ANYPS3_PPU_STUB_ARGS(4080,load_block));
}
ANYPS3_PPU_STUB void ppu_stub_stvx(){
    asm(ANYPS3_PPU_STUB_IN ANYPS3_PPU_STUB_SPAN ANYPS3_PPU_STUB_PAGE "vmovdqu (%%rsi),%%xmm0\n\tvmovdqa %%xmm0,(%%rdx,%%rax)" ANYPS3_PPU_STUB_OUT::ANYPS3_PPU_STUB_ARGS(4080,store_block));
}
#pragma GCC diagnostic pop
[[gnu::always_inline]] inline bool ppu_page_lfs(PpuState& s,std::uint64_t ea,std::uint64_t& value){
    std::uint64_t v=ea;bool blocked,raw;
    asm volatile("call %P3":"+a"(v),"=@ccc"(blocked),"=@ccz"(raw):"i"(&ppu_stub_lfs),"D"(&s):"rdx","rcx","xmm0","redzone");
    if(__builtin_expect(raw,0))v=fp_widen_special(static_cast<std::uint32_t>(v));
    value=v;return !blocked;
}
[[gnu::always_inline]] inline bool ppu_page_stfs(PpuState& s,std::uint64_t ea,std::uint64_t value){
    bool blocked;asm volatile("call %P1":"=@ccc"(blocked):"i"(&ppu_stub_stfs),"D"(&s),"a"(ea),"S"(value):"rdx","rcx","redzone");return !blocked;
}
template<unsigned N> [[gnu::always_inline]] inline bool ppu_page_load(PpuState& s,std::uint64_t ea,std::uint64_t& value){
    std::uint64_t v=ea;bool blocked;
    asm volatile("call %P2":"+a"(v),"=@ccc"(blocked):"i"(&ppu_stub_load<N>),"D"(&s):"rdx","rcx","redzone");value=v;return !blocked;
}
template<unsigned N> [[gnu::always_inline]] inline bool ppu_page_store(PpuState& s,std::uint64_t ea,std::uint64_t value){
    bool blocked;asm volatile("call %P1":"=@ccc"(blocked):"i"(&ppu_stub_store<N>),"D"(&s),"a"(ea),"S"(value):"rdx","rcx","redzone");return !blocked;
}
[[gnu::always_inline]] inline bool ppu_page_lvx(PpuState& s,std::uint64_t ea,std::uint8_t* out){
    bool blocked;asm volatile("call %P2":"=@ccc"(blocked),"=m"(*reinterpret_cast<std::uint8_t(*)[16]>(out)):"i"(&ppu_stub_lvx),"D"(&s),"a"(ea),"S"(out):"rdx","rcx","xmm0","redzone");
    return !blocked;
}
[[gnu::always_inline]] inline bool ppu_page_stvx(PpuState& s,std::uint64_t ea,const std::uint8_t* in){
    bool blocked;asm volatile("call %P1":"=@ccc"(blocked):"i"(&ppu_stub_stvx),"D"(&s),"a"(ea),"S"(in),"m"(*reinterpret_cast<const std::uint8_t(*)[16]>(in)):"rdx","rcx","xmm0","redzone");
    return !blocked;
}
#else
template<unsigned N> [[gnu::always_inline]] inline bool ppu_page_load(PpuState& s,std::uint64_t ea,std::uint64_t& value){return ppu_try_load<N>(s,ea,value);}
template<unsigned N> [[gnu::always_inline]] inline bool ppu_page_store(PpuState& s,std::uint64_t ea,std::uint64_t value){return ppu_try_store<N>(s,ea,value);}
[[gnu::always_inline]] inline bool ppu_page_lfs(PpuState& s,std::uint64_t ea,std::uint64_t& value){
    if(!ppu_try_load<4>(s,ea,value))return false;
    value=fp_widen(static_cast<std::uint32_t>(value));return true;
}
[[gnu::always_inline]] inline bool ppu_page_stfs(PpuState& s,std::uint64_t ea,std::uint64_t value){
    const unsigned exp=(value>>52)&2047;
    return (exp>896 || !(value&UINT64_C(0x7fffffffffffffff))) && ppu_try_store<4>(s,ea,fp_store_single(value));
}
[[gnu::always_inline]] inline bool ppu_page_lvx(PpuState& s,std::uint64_t ea,std::uint8_t* out){return ppu_try_read_bytes(s,ea,out,16);}
[[gnu::always_inline]] inline bool ppu_page_stvx(PpuState& s,std::uint64_t ea,const std::uint8_t* in){return ppu_try_write_bytes(s,ea,in,16);}
#endif
// Lazy FP arithmetic: one shared copy per operation and precision. ok=0: not a lazy case, nothing happened; the caller
// publishes PC/steps and calls the exact form (fp_*_lazy), which decides again. The lazy case reads neither.
struct PpuFpResult {std::uint64_t value,ok;};
template<unsigned Op,unsigned Precision> [[gnu::noinline,gnu::hot]] inline PpuFpResult ppu_fp_try(PpuState& s,std::uint64_t a,std::uint64_t b,std::uint64_t c){
    PpuFpResult r{};r.ok=fp_lazy(s,a,b,c,Precision,Op,r.value);return r;
}
'''
