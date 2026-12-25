"""Native checker around the real RSX code: every program and texture header runs through the runtime's own translators and decoders.

The C++ is the generated runtime (the source the tests compile), with a main that reads records from stdin and prints one line per record.
Records (all big-endian u32): kind, id, n, then n words.
  F  control, variant, microcode...  fragment program (variant: run-time state class, see texture_unit)
  V  first, count, code..., (register, 4 words)...   vertex program
  T  the 8 words of a texture header (offset, format, address, control0, control1, filter, rect, control3)
No window, no swapchain, no game; ANYPS3_VK_DEVICE=lavapipe provides the device object that owns the GLSL compiler.
"""
import os
from pathlib import Path
import struct
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tests.test_rsx_graphics import native_source as graphics_source  # noqa: E402
from tests.test_rsx_vk import LIBRARIES  # noqa: E402

F, V, T = 0x46, 0x56, 0x54
VARIANTS = ('2D', 'cube/border/alpha-kill', 'depth compare', 'disabled units', '4 packed targets', 'lines', 'volume')

MAIN = r'''
#include <unistd.h>
namespace coverage {
static std::string clean(std::string s){for(auto& c:s)if(c=='\n' || c=='\t' || c=='\r')c=' ';if(s.size()>400)s.resize(400);return s;}
static void write_text(const char* kind,unsigned id,const std::string& text){   // the GLSL, for the comparison with the shader cache
 static const char* root=std::getenv("COVERAGE_GLSL");if(!root)return;
 std::ofstream(std::string(root)+"/"+kind+"-"+std::to_string(id)+".glsl")<<text;}
static std::uint64_t fnv(const std::string& s){std::uint64_t h=1469598103934665603ull;for(unsigned char c:s)h=(h^c)*1099511628211ull;return h;}
struct Guest {PpuState s;Guest(){setup_draw(s,8,8,32,false);}};
// Sampler and target state is run-time state, not part of the program. The variants cover the ways it changes the generated GLSL:
// 0 linear 2x2 ARGB8 2D; 1 FP16 cube map, border wrap, alpha kill; 2 24-bit depth texture with comparison; 3 disabled units;
// 4 four packed integer targets with a logic operation; 5 line rasterization; 6 volume texture.
static void texture_unit(PpuState& s,unsigned unit,unsigned variant){
 auto& R=s.rsx.registers;const unsigned b=0x1a00+unit*32;R[b]=0x2000;R[b+4]=0x00010029|(0xa5u<<8);R[b+8]=0x00030303;R[b+12]=0x80000000;R[b+16]=0xaae4;R[b+20]=0x02020000;R[b+24]=0x00020002;R[0x1840+unit*4]=8;
 if(variant==1){R[b+4]=0x0001002d|(0x9au<<8);R[b+8]=0x00040404;R[b+12]|=4;R[0x1840+unit*4]=0;}
 if(variant==2){R[b+4]=0x00010029|(0xb0u<<8);R[b+8]=0x30030303;}
 if(variant==6){R[b+4]=0x00010039|(0x85u<<8);R[0x1840+unit*4]=2u<<20;}}
static void fragment(NativeVulkan& vk,unsigned id,const std::vector<unsigned>& w){
 const unsigned variant=w[1];
 Guest guest;auto& s=guest.s;auto& R=s.rsx.registers;R[0x1d60]=w[0];R[0x8e4]=0x10000|1;
 if(variant==4){R[0x208]=(R[0x208]&~31u)|5;R[0x220]=0x1f;R[0x374]=1;R[0x378]=0x1506;}
 for(std::size_t i=2;i<w.size();++i)s.memory.store(0xc0010000+4*(i-2),4,w[i]);
 std::string status="ok",where="parse",detail;unsigned units=0,inputs=0;std::set<unsigned> ops;
 try{
  const auto fp=rsxdraw::load_fragment_program(s,rsxdraw::Reg{s.rsx});std::array<rsxdraw::Texture,16> textures{};
  for(const auto& i:fp){const unsigned op=((i.d>>24)&63)|((i.s1>>31)<<6);ops.insert(op);
   if((i.s0&3)==1 || (i.s1&3)==1 || (i.s2&3)==1)inputs|=1u<<((i.d>>13)&15);
   if(op==23 || op==24 || op==25 || op==47 || op==49 || op==51 || op==52)units|=1u<<((i.d>>17)&15);}
  where="texture";for(unsigned u=0;u<16;++u)if(units&(1u<<u)){if(variant==3){textures[u].null_texture=true;continue;}texture_unit(s,u,variant);textures[u]=rsxdraw::decode_texture(s,rsxdraw::Reg{s.rsx},u);}
  where="translate";rsxvk::FragmentFailure failure;
  const auto source=rsxgraphics::fragment_source_uncached(fp,rsxdraw::Reg{s.rsx},variant==4?4:1,textures,variant==5,&failure,rsxgraphics::fragment_discard_state(rsxdraw::Reg{s.rsx}));
  if(!source){status="rejected";detail=failure.reason+" | "+rsxgraphics::fragment_failure(fp,failure,rsxdraw::Reg{s.rsx});const auto at=detail.find('[');
   if(at!=std::string::npos)detail=failure.reason+" | instruction="+std::to_string(failure.instruction)+" "+detail.substr(at);}
  else{if(!variant)write_text("fs",id,*source);where="glslang";(void)vk.compile_glsl(*source,GLSLANG_STAGE_FRAGMENT);}
 }catch(const std::exception& e){status="error";detail=e.what();}
 std::printf("F%u\t%u\t%s\t%s\t%x\t%x\t",variant,id,status.c_str(),where.c_str(),units,inputs);for(unsigned o:ops)std::printf("%u,",o);std::printf("\t%s\n",clean(detail).c_str());
}
static void constants(NativeRsx& g,const std::vector<unsigned>& w,std::size_t at){
 // What the game uploads at run time is unknown here: every register counts as written (1.0), the program's own literals are real.
 for(unsigned i=0;i<468*4;++i){g.transform_constants[i]=0x3f800000;g.transform_constants_written[i]=true;}
 for(;at+4<w.size();at+=5)for(unsigned c=0;c<4;++c)g.transform_constants[w[at]*4+c]=w[at+1+c];}
static std::string interpret(NativeRsx& g,unsigned start){   // the CPU reference that a rejected program falls back to
 std::array<rsxdraw::Vec4,16> input;for(auto& v:input)v={.25f,.5f,.75f,1.f};
 try{(void)rsxdraw::run_vertex_program(g,start,input);return "ok";}catch(const std::exception& e){return e.what();}}
static void vertex(NativeVulkan& vk,unsigned id,const std::vector<unsigned>& w){
 const unsigned first=w[0],count=w[1];Guest guest;auto& g=guest.s.rsx;
 for(unsigned i=0;i<544*4;++i){g.transform_program[i]=0;g.transform_program_written[i]=false;}
 for(unsigned i=0;i<count*4;++i){g.transform_program[first*4+i]=w[2+i];g.transform_program_written[first*4+i]=true;}
 constants(g,w,2+count*4);g.registers[0x1ea0]=first;
 std::string status="ok",where="translate",detail;std::set<unsigned> vec,sca;bool relative=false,indexed=false;
 for(unsigned i=0;i<count;++i){const auto* d=&w[2+i*4];vec.insert((d[1]>>22)&31);sca.insert((d[1]>>27)&31);relative|=(d[3]&2)!=0;indexed|=(d[0]&(1u<<27))!=0;}
 try{const auto source=rsxgraphics::hardware_vertex_uncached(g,true,false);
  if(!source){status="rejected";
   // Name the instructions the translation refuses: each one alone, as a one-instruction program (branch targets excluded).
   for(unsigned i=0;i<count;++i){NativeRsx one;constants(one,w,2+count*4);const unsigned op=(w[2+i*4+1]>>27)&31;if(op==9 || op==10 || op==12 || op==17 || op==18)continue;
    for(unsigned c=0;c<4;++c){one.transform_program[c]=w[2+i*4+c]|(c==3);one.transform_program_written[c]=true;}
    if(!rsxvk::vertex_shader(one,0,true,true)){char b[160];std::snprintf(b,sizeof b,"#%u vec=%u sca=%u words=%08x,%08x,%08x,%08x; ",i,(w[2+i*4+1]>>22)&31,op,w[2+i*4],w[3+i*4],w[4+i*4],w[5+i*4]);detail+=b;}}
   detail+="cpu="+interpret(g,first);}
  else{write_text("vs",id,*source);where="glslang";(void)vk.compile_glsl(*source,GLSLANG_STAGE_VERTEX);
   where="immediate";const auto second=rsxgraphics::hardware_vertex_uncached(g,false,true);if(!second)status="rejected";else (void)vk.compile_glsl(*second,GLSLANG_STAGE_VERTEX);where="glslang";}
 }catch(const std::exception& e){status="error";detail=e.what();}
 std::printf("V\t%u\t%s\t%s\t%d%d\t",id,status.c_str(),where.c_str(),int(relative),int(indexed));for(unsigned o:vec)std::printf("v%u,",o);for(unsigned o:sca)std::printf("s%u,",o);std::printf("\t%s\n",clean(detail).c_str());
}
static void texture(PpuState& s,unsigned id,const std::vector<unsigned>& w){
 // The offset is assigned when the asset is loaded; 0 keeps the size and layout checks of the real words.
 auto& R=s.rsx.registers;const unsigned b=0x1a00;R[b]=0;R[b+4]=w[1];R[b+8]=w[2];R[b+12]=w[3];R[b+16]=w[4];R[b+20]=w[5];R[b+24]=w[6];R[b+28]=0;R[0x1840]=w[7];
 try{const auto t=rsxdraw::decode_texture(s,rsxdraw::Reg{s.rsx},0,false,true);
  std::printf("T\t%u\tok\t%x\t%u\t%d\t%u\t%u\t%d\n",id,t.format,t.dimension,int(t.cube),t.mip_count,t.signed_mask,int(rsxgraphics::implicit_sampler(t)));
 }catch(const std::exception& e){std::printf("T\t%u\terror\t%s\n",id,clean(e.what()).c_str());}
}
static int run(){
 NativeVulkan vk;Guest big;big.s.rsx.local_size=0x10000000;big.s.memory.map(0xc0800000,0xf800000,6,nullptr,0);
 auto word=[](unsigned& v){unsigned char b[4];if(std::fread(b,1,4,stdin)!=4)return false;v=unsigned(b[0])<<24|unsigned(b[1])<<16|unsigned(b[2])<<8|b[3];return true;};
 unsigned kind,id,n;while(word(kind) && word(id) && word(n)){std::vector<unsigned> w(n);for(auto& v:w)if(!word(v))throw std::runtime_error("truncated record");
  if(kind=='F')fragment(vk,id,w);else if(kind=='V')vertex(vk,id,w);else if(kind=='T')texture(big.s,id,w);else throw std::runtime_error("unknown record");}
 return 0;}
}
int main(){try{return coverage::run();}catch(const std::exception& e){std::fprintf(stderr,"FAIL %s\n",e.what());return 1;}}
'''


def native_source():
    source = graphics_source().split('int main(int argc,char** argv)')[0]
    private = '    private:\n    std::map<std::string,std::shared_ptr<ComputePipeline>> compute_pipelines;'
    if source.count(private) != 1:
        raise RuntimeError('NativeVulkan::compile_glsl moved; adapt the harness')
    # Only the access specifier changes: the harness calls the runtime's own GLSL compiler entry point.
    return '#include <fstream>\n' + source.replace(private, private.replace('private:', 'public:')) + MAIN


def build(output, optimize='-O1'):
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    source = output.with_suffix('.cpp')
    text = native_source()
    if output.exists() and source.exists() and source.read_text() == text:
        return output
    source.write_text(text)
    subprocess.run(['c++', '-std=c++17', optimize, '-w', '-pthread', '-DANYPS3_VULKAN', '-DANYPS3_RSX_VK', str(source), *LIBRARIES, '-o', str(output)], check=True)
    return output


def record(kind, ident, words):
    return struct.pack(f'>3I{len(words)}I', kind, ident, len(words), *words)


def environment():
    env = {k: v for k, v in os.environ.items() if not k.startswith('ANYPS3_')}
    env.update(SDL_AUDIODRIVER='dummy', ANYPS3_AUDIO_SINK='null', ANYPS3_VK_DEVICE='lavapipe', VK_DRIVER_FILES='/usr/share/vulkan/icd.d/lvp_icd.json', LP_NUM_THREADS='1')
    return env


def run(binary, records, jobs=8, glsl=None):
    """Lines (split at tabs) for `records` = [(kind, id, words)], spread over `jobs` processes; a crash names the record."""
    env = environment()
    if glsl:
        env['COVERAGE_GLSL'] = str(glsl)
    import tempfile
    out, children = [], []
    for j in range(jobs):
        part = records[j::jobs]
        if part:
            data = tempfile.TemporaryFile(dir='/dev/shm')
            data.write(b''.join(record(*r) for r in part))
            data.seek(0)
            result = tempfile.TemporaryFile(dir='/dev/shm')
            children.append((part, subprocess.Popen([str(binary)], stdin=data, stdout=result, stderr=subprocess.PIPE, env=env), result))
            data.close()
    for part, child, result in children:
        error = child.stderr.read().decode()
        code = child.wait()
        child.stderr.close()
        result.seek(0)
        lines = [line.split('\t') for line in result.read().decode('utf-8', 'replace').splitlines()]
        result.close()
        if code or len(lines) != len(part):
            raise RuntimeError(f'harness exit {code} after {len(lines)} of {len(part)} records, next {part[len(lines)][:2] if len(lines) < len(part) else None}: {error[-2000:]}')
        out += lines
    return out
