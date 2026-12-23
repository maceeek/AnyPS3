"""Sample-grid draws (anyps3/rsx_graphics.py Session::sample_grid): one buffer used alternately as WxH single-sample and W/2 x H/2 4-sample.

Independent expectation: a CPU model of the 64x32 pixels (color and depth, LESS test). On the console, sample k of pixel (x,y) of the
centered 4-sample surface is the pixel (2x+(k&1), 2y+(k>>1)) of the single-sample view of the same bytes, at ((X+.5)/2,(Y+.5)/2) in pixel
units; rectangle edges on half pixels never touch a sample. Colors, depths and the occlusion counts must equal the model with the feature on
and off. With it on, every plain 4-sample draw takes the grid and the views never convert; a draw with a sample mask still uses planes.

The model is exact only without conversions of lazy images: the companion planes of a 4-sample surface lie a quarter pixel beside their
samples, so native pixels derived from them differ at half-pixel edges. Mode gridmask therefore checks the choice of path, not pixels.
"""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from tests.test_rsx_graphics import native_source as graphics_source
from tests.test_rsx_vk import LIBRARIES

MAIN = r'''
static const unsigned W=64,H=32;
struct Pixel {std::uint32_t color=0;unsigned z=64;};
static void view(PpuState& s,unsigned aa){
 auto& R=s.rsx.registers;const unsigned w=aa?W/2:W,h=aa?H/2:H;const float hw=w/2.f,hh=h/2.f;const float c[]={hw,hh,hw,hh};
 for(unsigned i=0;i<4;++i)s.rsx.transform_constants[24+i]=rsxdraw::float_bits(c[i]);
 R[0x208]=0x148|(aa<<12);R[0x200]=w<<16;R[0x204]=h<<16;
 R[0xa20]=R[0xa30]=rsxdraw::float_bits(hw);R[0xa24]=rsxdraw::float_bits(hh);R[0xa34]=rsxdraw::float_bits(-hh);
}
static void rectangle(PpuState& s,float x0,float y0,float x1,float y1,unsigned z,unsigned color){   // z in 1/64
 const float p[4][2]={{x0,y0},{x1,y0},{x1,y1},{x0,y1}};
 for(unsigned i=0;i<4;++i)for(unsigned c=0;c<4;++c)s.memory.store(0x70002000+i*16+c*4,4,rsxdraw::float_bits(c<2?p[i][c]:c==2?z/64.f:1.f));
 for(unsigned c=0;c<4;++c){const unsigned byte=(color>>(c==3?24:16-8*c))&255,w=rsxdraw::float_bits(byte/255.f);s.memory.store(0xc0001010+c*4,4,(w<<16)|(w>>16));}
 s.rsx.draw.primitive=8;s.rsx.draw.ranges={{0,4}};s.rsx.draw.indexed=false;rsx_execute_draw(s);
}
// A 4-sample draw samples the full-size tiled buffer it writes (texel 0,0 of a flat frame, times 0.5). Every pixel must get half of the color
// before the draw, also where the second triangle follows the first one: the draw reads a copy, as on the converting path.
static void feedback(){
 PpuState s;setup_draw(s,8,8,256,false);auto& r=s.rsx.registers;auto& tile=s.rsx.tiles[0];tile.bound=true;tile.offset=0x80000;tile.size=0x10000;tile.pitch=256;r[0x210]=0x81000;
 auto word=[&](unsigned i,unsigned w){s.memory.store(0xc0001000+i*4,4,(w<<16)|(w>>16));};
 for(unsigned i=0;i<4;++i)for(unsigned c=0;c<2;++c)s.memory.store(0x70002100+i*8+c*4,4,0);
 s.rsx.renderer=std::make_unique<NativeVulkan>();rsxgraphics::Session session(*s.rsx.renderer,s);session.observe();s.rsx.graphics_session=&session;rsx_execute_draw(s);
 r[0x1a00]=0x81000;r[0x1a04]=0x0001a529;r[0x1a08]=0x00030303;r[0x1a0c]=0x80000000;r[0x1a10]=0xaae4;r[0x1a14]=0x01010000;r[0x1a18]=0x80008;r[0x1840]=256;
 word(0,(23u<<24)|(15u<<9)|(4u<<13));word(1,1u|(0xe4u<<9)|(7u<<18));word(2,0);word(3,0);
 word(4,(2u<<24)|(15u<<9)|1u);word(5,(0xe4u<<9)|(7u<<18));word(6,2u|(0xe4u<<9));word(7,0);for(unsigned c=0;c<4;++c)word(8+c,0x3f000000);
 const float hw=2,p[4][2]={{0,0},{4,0},{4,4},{0,4}};for(unsigned i=0;i<4;++i)s.rsx.transform_constants[24+i]=rsxdraw::float_bits(hw);
 r[0x208]=0x148|(4u<<12);r[0x200]=r[0x204]=4u<<16;r[0xa20]=r[0xa30]=r[0xa24]=rsxdraw::float_bits(hw);r[0xa34]=rsxdraw::float_bits(-hw);
 for(unsigned i=0;i<4;++i)for(unsigned c=0;c<2;++c)s.memory.store(0x70002000+i*16+c*4,4,rsxdraw::float_bits(p[i][c]));
 s.rsx.draw.primitive=8;s.rsx.draw.ranges={{0,4}};rsx_execute_draw(s);assert(session.grid_draws==1);
 session.flush();auto target=rsxdraw::bind_target(s,0xfeed0000,0x81000,256,8,8);
 for(unsigned y=0;y<8;++y)for(unsigned x=0;x<8;++x)if(!near_argb(rsxdraw::read_be(target.at(x,y),4),0x40804020))throw std::runtime_error("feedback pixel "+std::to_string(x)+","+std::to_string(y));
 s.rsx.graphics_session=nullptr;std::puts("PASS feedback");
}
static unsigned lcg(unsigned& r){r=r*1664525u+1013904223u;return r>>16;}
int main(int argc,char** argv){try{
 const std::string mode=argc>1?argv[1]:"";const bool grid=mode=="grid" || mode=="gridmask",masks=mode!="grid";setenv("ANYPS3_RSX_BACKEND","gpu",1);if(mode=="feedback"){feedback();return 0;}
 PpuState s;setup_draw(s,W,H,W*4,false);auto& R=s.rsx.registers;
 R[0xa70]=1;R[0xa74]=1;R[0xa6c]=0x201;R[0x17cc]=1;
 s.rsx.renderer=std::make_unique<NativeVulkan>();rsxgraphics::Session owner(*s.rsx.renderer,s);auto* session=&owner;session->observe();s.rsx.graphics_session=session;
 std::vector<Pixel> model(W*H);unsigned r=argc>2?std::atoi(argv[2]):1,plain=0,masked=0;std::uint64_t passed=0;
 R[0xa6c]=0x207;view(s,0);rectangle(s,0,0,W,H,63,0xff102030u);for(auto& p:model)p={0xff102030u,63};passed+=W*H;R[0xa6c]=0x201;
 for(unsigned n=0;n<120;++n){
  const bool msaa=n%2;const unsigned aa=msaa?4:0,step=msaa?1:2;   // rectangle corners in half pixels of the view: whole pixels of the 64x32 grid
  unsigned a=lcg(r)%(W-1),b=a+1+lcg(r)%(W-a),c=lcg(r)%(H-1),d=c+1+lcg(r)%(H-c);const unsigned z=1+lcg(r)%62,color=0xff000000u|(lcg(r)<<8)|(lcg(r)&255);
  unsigned mask=15;if(msaa && masks && lcg(r)%10==0){mask=1+lcg(r)%14;++masked;}else plain+=msaa;
  R[0x1d7c]=0xfff00000u|(mask<<16)|(msaa?1u:0u);view(s,aa);
  rectangle(s,a*step/2.f,c*step/2.f,b*step/2.f,d*step/2.f,z,color);
  for(unsigned y=c;y<d;++y)for(unsigned x=a;x<b;++x){auto& p=model[y*W+x];if(msaa && !(mask>>((x&1)+2*(y&1))&1))continue;if(z<p.z){p={color,z};++passed;}}
 }
 session->flush();
 std::printf("grid_draws=%llu plain=%u masked=%u\n",(unsigned long long)session->grid_draws,plain,masked);
 if(mode!="gridmask"){for(unsigned y=0;y<H;++y)for(unsigned x=0;x<W;++x){const auto got=s.memory.load(0xc0100000+(y*W+x)*4,4),depth=s.memory.load(0xc0500000+(y*W+x)*4,4)>>8;const auto& p=model[y*W+x];
  const double want=p.z/64.0*16777215.0;
  if(!near_argb(got,p.color) || std::abs(double(depth)-want)>2)throw std::runtime_error("pixel "+std::to_string(x)+","+std::to_string(y)+" color "+std::to_string(got)+" want "+std::to_string(p.color)+" depth "+std::to_string(depth)+" want "+std::to_string(want));}
 if(s.rsx.draw.pixels!=passed)throw std::runtime_error("occlusion total "+std::to_string(s.rsx.draw.pixels)+" want "+std::to_string(passed));}
 // A masked draw converts to planes; the following plain draw finds the 4-sample owner and stays there until the next single-sample draw.
 assert(plain>40 && (masked>0)==masks && session->grid_draws==(grid?plain:0));
 s.rsx.graphics_session=nullptr;std::printf("PASS %s\n",mode.c_str());
}catch(const std::exception& e){std::fprintf(stderr,"FAIL %s\n",e.what());return 1;}}
'''
LAVAPIPE = '/usr/share/vulkan/icd.d/lvp_icd.json'
NVIDIA = '/usr/share/vulkan/icd.d/nvidia_icd.json'


class SampleGrid(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.directory = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.directory.cleanup)
        cpp = Path(cls.directory.name) / 'grid.cpp'
        cls.exe = cpp.with_suffix('')
        cpp.write_text(graphics_source().split('int main(int argc,char** argv)')[0].replace('class NativeVulkan {', 'class NativeVulkan {\npublic:', 1) + MAIN)
        result = subprocess.run(['c++', '-std=c++17', '-O1', '-Wall', '-Wextra', '-Werror', '-Wno-unused-function', '-pthread', '-DANYPS3_VULKAN',
                                 '-DANYPS3_RSX_VK', str(cpp), *LIBRARIES, '-o', str(cls.exe)], capture_output=True, text=True, timeout=900)
        assert result.returncode == 0, result.stderr[-12000:]

    def run_mode(self, mode, driver, device, seed, **extra):
        env = dict(os.environ, VK_DRIVER_FILES=driver, ANYPS3_VK_DEVICE=device, SDL_AUDIODRIVER='dummy', ANYPS3_AUDIO_SINK='null',
                   ANYPS3_RENDER_SCALE='2', ANYPS3_RENDER_SCALE_LAZY_NATIVE='1')
        env.pop('ANYPS3_RENDER_SCALE_SAMPLE_GRID', None)
        env.update(extra)
        result = subprocess.run([str(self.exe), mode, str(seed)], capture_output=True, text=True, env=env, timeout=300)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr[-6000:])
        self.assertIn('PASS ' + mode + '\n', result.stdout)

    def matrix(self, driver, device):
        for seed in (1, 2, 3):
            with self.subTest(seed=seed):
                self.run_mode('grid', driver, device, seed)
        self.run_mode('grid', driver, device, 4, ANYPS3_RSX_RECORDER='1', ANYPS3_RENDER_SCALE_MSAA='1', ANYPS3_RENDER_SCALE_MSAA_LOAD='1')
        self.run_mode('gridmask', driver, device, 5)
        self.run_mode('feedback', driver, device, 0)
        self.run_mode('planes', driver, device, 1, ANYPS3_RENDER_SCALE_LAZY_NATIVE='0')
        self.run_mode('planes', driver, device, 2, ANYPS3_RENDER_SCALE='1')

    def test_lavapipe(self):
        self.matrix(LAVAPIPE, 'lavapipe')

    @unittest.skipUnless(Path(NVIDIA).exists() and Path('/dev/nvidia0').exists(), 'Requires an NVIDIA GPU')
    def test_nvidia(self):
        self.matrix(NVIDIA, 'gpu')


if __name__ == '__main__':
    unittest.main()
