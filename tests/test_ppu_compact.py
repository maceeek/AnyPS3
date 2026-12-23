"""Shared access stubs and FP forms of translated PPU pages (ppu_compact.py).

Expectations are independent of the stubs: guest bytes are written and read as single big-endian bytes through the byte API,
lfs widening is the host's float->double conversion (NaN: Power ISA DOUBLE bit layout), stfs is the bit selection of the Power
ISA text assembled bit by bit, FP results are literals of exactly representable arithmetic with three different operands, and
register preservation is checked against patterns placed by the caller.
"""
from pathlib import Path
import os
import shutil
import struct
import subprocess
import tempfile
import unittest

from anyps3.ppu_emit import identity
from anyps3.program import compile_program
from anyps3.prx import make_image
from tests.test_ppufast_memory import host_has_movbe

BLR = 0x4E800020


def a_form(op, t, a, b, c, xo): return (op << 26) | (t << 21) | (a << 16) | (b << 11) | (c << 6) | (xo << 1)


# f2=3, f3=5, f4=7, f5=-2, f6=9; every result is exact in both precisions.
FP = [(10, a_form(63, 10, 2, 4, 3, 29), 22.0),    # fmadd  3*5+7
      (11, a_form(63, 11, 2, 4, 3, 28), 8.0),     # fmsub  3*5-7
      (12, a_form(63, 12, 2, 4, 3, 31), -22.0),   # fnmadd
      (13, a_form(59, 13, 2, 4, 3, 30), -8.0),    # fnmsubs
      (14, a_form(59, 14, 2, 5, 3, 29), 13.0),    # fmadds 3*5-2
      (15, a_form(63, 15, 2, 3, 0, 20), -2.0),    # fsub   3-5
      (16, a_form(59, 16, 4, 5, 0, 21), 5.0),     # fadds  7-2
      (17, a_form(63, 17, 4, 5, 0, 18), -3.5),    # fdiv   7/-2
      (18, a_form(63, 18, 4, 0, 5, 25), -14.0),   # fmul   7*-2
      (19, a_form(63, 19, 0, 6, 0, 22), 3.0)]     # fsqrt  9
# li r3,0; li r4,8; mtctr r4; lis r5,2; loop: lwzu r6,4(r5); add r3,r3,r6; bdnz loop; stw r3,0x40(r5); blr
LOOP = [0x38600000, 0x38800008, 0x7c8903a6, 0x3ca00002, 0x84c50004, 0x7c633214, 0x4200fff8, 0x90650040, BLR]

HARNESS = r'''
#include <cassert>
#include <random>
static_assert(ANYPS3_PPU_STUBS==1,"the stubs are what this test is for");
static std::uint64_t byte(PpuState& s,std::uint64_t a){return s.memory.load(a,1);}
template<unsigned N> static void widths(PpuState& s,std::mt19937_64& rng){
    auto& m=s.memory;const std::uint64_t page=0x20000,end=0x21000;
    auto put=[&](std::uint64_t a,std::uint64_t v){m.inline_suspend();for(unsigned i=0;i<N;++i)m.store(a+i,1,(v>>(8*(N-1-i)))&255);m.inline_resume();};
    auto get=[&](std::uint64_t a){m.inline_suspend();std::uint64_t v=0;for(unsigned i=0;i<N;++i)v=v<<8|byte(s,a+i);m.inline_resume();return v;};
    const std::uint64_t mask=N==8?~UINT64_C(0):(UINT64_C(1)<<(8*(N&7)))-1;
    for(unsigned k=0;k<200;++k){
        const std::uint64_t a=k==0?page:k==1?end-N:page+rng()%(4096-N+1),v=rng();std::uint64_t got=~v;
        put(a,v);assert(m.inline_view.active && ppu_page_load<N>(s,a,got) && got==(v&mask));
        const auto w=rng();assert(ppu_page_store<N>(s,a,w) && get(a)==(w&mask));
    }
    std::uint64_t x=0;
    put(end-N,UINT64_C(0x1122334455667788));
    for(unsigned i=1;i<N;++i){assert(!ppu_page_load<N>(s,end-N+i,x) && !ppu_page_store<N>(s,end-N+i,0));}           // crosses the page
    for(std::uint64_t high:{UINT64_C(0x100000000),UINT64_C(0x8000000000000000),UINT64_C(0xffffffff00000000)})
        assert(!ppu_page_load<N>(s,high+page,x) && !ppu_page_store<N>(s,high+page,0));                                 // above 4 GiB
    assert(!ppu_page_load<N>(s,0x7000000,x) && !ppu_page_store<N>(s,0x7000000,0));                                     // unmapped
    assert(ppu_page_load<N>(s,0x30000,x) && !ppu_page_store<N>(s,0x30000,0));                                          // read-only
    assert(get(end-N)==(UINT64_C(0x1122334455667788)&mask));
}
static double as_double(std::uint64_t v){double d;std::memcpy(&d,&v,8);return d;}
static std::uint64_t as_bits(double d){std::uint64_t v;std::memcpy(&v,&d,8);return v;}
static void singles(PpuState& s,std::mt19937_64& rng){
    std::uint64_t out=0;
    for(unsigned exponent=0;exponent<256;++exponent)for(unsigned sign=0;sign<2;++sign)for(unsigned k=0;k<12;++k){
        const std::uint32_t fraction=k==0?0:k==1?1:k==2?0x7fffff:k==3?0x400000:std::uint32_t(rng())&0x7fffff,word=(sign<<31)|(exponent<<23)|fraction;
        assert(ppu_page_store<4>(s,0x20100,word) && ppu_page_lfs(s,0x20100,out));
        float f;std::memcpy(&f,&word,4);
        const auto expect=exponent==255?(std::uint64_t(sign)<<63)|(UINT64_C(2047)<<52)|(std::uint64_t(fraction)<<29):as_bits(double(f));
        if(out!=expect){std::fprintf(stderr,"lfs %08x -> %016llx expected %016llx\n",word,(unsigned long long)out,(unsigned long long)expect);std::abort();}
    }
    assert(!ppu_page_lfs(s,0x20ffd,out) && !ppu_page_lfs(s,UINT64_C(0x100020100),out) && !ppu_page_lfs(s,0x7000000,out));
    for(unsigned exponent=0;exponent<2048;++exponent)for(unsigned k=0;k<8;++k){
        const std::uint64_t fraction=k<2?0:k==2?UINT64_C(0xfffffffffffff):rng()>>12,v=(std::uint64_t(k&1)<<63)|(std::uint64_t(exponent)<<52)|fraction;
        std::uint64_t word=0;assert(ppu_page_store<4>(s,0x20200,0xdeadbeef));
        const bool stored=ppu_page_stfs(s,0x20200,v);assert(ppu_page_load<4>(s,0x20200,word));
        std::uint32_t expect=0;                                    // WORD[0:1]=FRS[0:1], WORD[2:31]=FRS[5:34] (big-endian bit numbers)
        for(unsigned i=0;i<32;++i)expect=expect<<1|std::uint32_t((v>>(63-(i<2?i:i+3)))&1);
        const bool direct=exponent>896 || !(v<<1);
        assert(stored==direct && word==(direct?expect:0xdeadbeefu));
    }
    assert(!ppu_page_stfs(s,0x20ffd,as_bits(1.0)) && !ppu_page_stfs(s,0x30000,as_bits(1.0)));
}
static void quads(PpuState& s,std::mt19937_64& rng){
    std::array<std::uint8_t,16> in{},out{};
    for(std::uint64_t a:{0x20000ull,0x20ff0ull,0x20120ull}){
        for(auto& b:in)b=std::uint8_t(rng());
        assert(ppu_page_stvx(s,a,in.data()) && ppu_page_lvx(s,a,out.data()) && in==out);
        s.memory.inline_suspend();for(unsigned i=0;i<16;++i)assert(byte(s,a+i)==in[i]);s.memory.inline_resume();
    }
    const auto keep=out;assert(!ppu_page_lvx(s,0x7000000,out.data()) && !ppu_page_stvx(s,0x30000,in.data()) && !ppu_page_lvx(s,UINT64_C(0x100020000),out.data()) && out==keep);
}
// Everything a stub does not name stays: r8-r11 and xmm1-xmm15 hold patterns across the call, rsi keeps the store value.
template<class Stub> static void preserves(PpuState& s,Stub* stub,std::uint64_t ea,std::uint64_t value){
    std::uint64_t out[5]{},a=ea,v=value,x[2]{};void* target=reinterpret_cast<void*>(stub);
    asm volatile("movq $0x1008,%%r8\n\tmovq $0x1009,%%r9\n\tmovq $0x100a,%%r10\n\tmovq $0x100b,%%r11\n\tvmovq %%r8,%%xmm1\n\tvmovq %%r11,%%xmm15\n\t"
        "call *%[t]\n\tmovq %%r8,%[o0]\n\tmovq %%r9,%[o1]\n\tmovq %%r10,%[o2]\n\tmovq %%r11,%[o3]\n\tvmovq %%xmm1,%[x0]\n\tvmovq %%xmm15,%[x1]"
        :[o0]"=m"(out[0]),[o1]"=m"(out[1]),[o2]"=m"(out[2]),[o3]"=m"(out[3]),[x0]"=m"(x[0]),[x1]"=m"(x[1]),"+a"(a),"+S"(v)
        :[t]"b"(target),"D"(&s):"rcx","rdx","r8","r9","r10","r11","xmm0","xmm1","xmm15","memory","cc","redzone");
    assert(out[0]==0x1008 && out[1]==0x1009 && out[2]==0x100a && out[3]==0x100b && x[0]==0x1008 && x[1]==0x100b && v==value);
}
static void program(std::uint64_t pc,PpuState& s,std::uint64_t steps){
    s.pc=std::uint32_t(pc);s.lr=RETURN_SENTINEL;s.returned=false;const auto before=s.steps;anyps3_entry(s,false);assert(s.returned && s.steps-before==steps);
}
int main(){
    static const std::uint8_t code[]={@CODE@};static const std::uint8_t loop[]={@LOOP@};
    std::mt19937_64 rng(0x5eed);PpuState s;auto& m=s.memory;std::vector<std::uint8_t> zero(0x1000);
    m.map(0x10000,0x1000,5,code,sizeof(code));m.map(0x11000,0x1000,5,loop,sizeof(loop));
    m.map(0x20000,0x1000,6,zero.data(),zero.size());m.map(0x30000,0x1000,4,zero.data(),zero.size());
    m.enable_concurrency();m.enable_page_broker();
    std::uint64_t none=0;assert(!m.inline_view.active && !ppu_page_load<8>(s,0x20000,none) && !ppu_page_store<8>(s,0x20000,1)); // no section: always refused
    m.inline_resume();assert(m.inline_view.active);
    widths<1>(s,rng);widths<2>(s,rng);widths<4>(s,rng);widths<8>(s,rng);singles(s,rng);quads(s,rng);
    for(std::uint64_t ea:{0x20100ull,0x7000000ull}){
        preserves(s,&ppu_stub_load<1>,ea,1);preserves(s,&ppu_stub_load<2>,ea,1);preserves(s,&ppu_stub_load<4>,ea,1);preserves(s,&ppu_stub_load<8>,ea,1);
        preserves(s,&ppu_stub_store<1>,ea,1);preserves(s,&ppu_stub_store<2>,ea,1);preserves(s,&ppu_stub_store<4>,ea,1);preserves(s,&ppu_stub_store<8>,ea,1);
        preserves(s,&ppu_stub_lfs,ea,1);preserves(s,&ppu_stub_stfs,ea,as_bits(1.5));preserves(s,&ppu_stub_stfs,ea,1);
    }
    m.inline_suspend();
    for(const std::uint32_t fpscr:{0x02000000u,0u}){   // lazy form, then the exact form behind the same call
        s.fpscr=fpscr;const double in[]={3,5,7,-2,9};for(unsigned i=0;i<5;++i)s.fpr[2+i]=as_bits(in[i]);
        for(unsigned i=10;i<20;++i)s.fpr[i]=0;
        program(0x10000,s,@FPSTEPS@);
        const double expect[]={@EXPECT@};for(unsigned i=0;i<10;++i)if(as_double(s.fpr[10+i])!=expect[i]){std::fprintf(stderr,"f%u=%g\n",10+i,as_double(s.fpr[10+i]));std::abort();}
    }
    for(unsigned i=0;i<16;++i)m.store(0x20000+4*i,4,i==0?1000:i);
    program(0x11000,s,4+3*8+2);assert(s.r[3]==36 && m.load(0x20020+0x40,4)==36);
    std::puts("ok");
}
'''


def image():
    fp = [w for _, w, _ in FP] + [BLR]
    words = {0x10000: fp, 0x11000: LOOP}
    segments = [(a, 5, struct.pack(f'>{len(w)}I', *w)) for a, w in words.items()]
    return make_image(segments + [(0x40000, 6, struct.pack('>II', 0x10000, 0))], entry=0x40000), segments


class PpuCompactEmission(unittest.TestCase):
    def test_tight_loops_keep_the_inlined_form(self):
        built, _ = image()
        source = compile_program(built, process_entry=True, extra_entries=(0x10000, 0x11000)).cpp()
        page = source[source.index('void page_11(PpuState& state) {'):]
        body, tail = page[page.index('ppu_11010:'):page.index('ppu_1101c:')], page[page.index('ppu_1101c:'):]
        self.assertIn('ppu_try_load<4>(', body)
        self.assertNotIn('ppu_page_', body)
        self.assertIn('ppu_page_store<4>(', tail[:2000])


    def test_identities_emit_no_register_traffic(self):
        self.assertTrue(identity(0x60000000))                                   # nop
        for r in range(32):
            self.assertTrue(identity(0x7c000378 | r << 21 | r << 16 | r << 11))   # or rx,rx,rx
            self.assertFalse(identity(0x7c000379 | r << 21 | r << 16 | r << 11))  # or. sets CR0
        for word in (0x60000001, 0x60010000, 0x60200000, 0x7c0802a6, 0x7c832378 ^ 0x200000, 0x64000000, 0x7fe3fb78):
            self.assertFalse(identity(word), hex(word))
        words = [0x38600007, 0x60000000, 0x7ffffb78, 0x38630001, BLR]             # li r3,7; nop; or r31,r31,r31; addi r3,r3,1; blr
        built = make_image([(0x10000, 5, struct.pack('>5I', *words)), (0x40000, 6, struct.pack('>II', 0x10000, 0))], entry=0x40000)
        source = compile_program(built, process_entry=True, extra_entries=(0x10000,)).cpp()
        page = source[source.index('void page_10(PpuState& state) {'):]
        page = page[:page.index('head_out: __attribute__')]
        self.assertNotIn('gpr31', page)
        self.assertNotIn('gpr0', page)
        self.assertIn('steps_v+=5;', page)


@unittest.skipUnless(shutil.which('c++') and host_has_movbe(), 'Requires a native C++ compiler and MOVBE')
class PpuCompact(unittest.TestCase):
    def test_stubs(self):
        version = subprocess.run(['c++', '-dumpversion'], capture_output=True, text=True).stdout.split('.')[0]
        macros = subprocess.run(['c++', '-dM', '-E', '-x', 'c++', os.devnull], capture_output=True, text=True).stdout
        if '__clang__' in macros or int(version) < 15:
            self.skipTest('stubs need GCC 15')
        built, segments = image()
        source = compile_program(built, process_entry=True, extra_entries=(0x10000, 0x11000)).cpp()
        source = source.replace('int main(int argc, char** argv)', 'int original_main(int argc, char** argv)')
        harness = HARNESS
        for key, value in (('@CODE@', ','.join(map(str, segments[0][2]))), ('@LOOP@', ','.join(map(str, segments[1][2]))),
                           ('@FPSTEPS@', str(len(FP) + 1)), ('@EXPECT@', ','.join(repr(v) for *_, v in FP))):
            harness = harness.replace(key, value)
        for flags in (['-mmovbe', '-mavx'], ['-march=native', '-ffp-contract=off']):
            with self.subTest(flags=flags), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                (root / 'test.cpp').write_text(source + harness)
                build = subprocess.run(['c++', '-std=c++17', '-O2', *flags, '-Wall', '-Wextra', '-Werror', '-pthread', str(root / 'test.cpp'),
                                        '-o', str(root / 'test')], capture_output=True, text=True, timeout=900)
                self.assertEqual(build.returncode, 0, build.stderr[-6000:])
                run = subprocess.run([str(root / 'test')], capture_output=True, text=True, timeout=120,
                                     env={'SDL_AUDIODRIVER': 'dummy', 'ANYPS3_AUDIO_SINK': 'null', 'PATH': '/usr/bin:/bin'})
                self.assertEqual((run.returncode, run.stdout), (0, 'ok\n'), run.stderr[-3000:])


if __name__ == '__main__':
    unittest.main()
