"""Lazy native images (ANYPS3_RENDER_SCALE_LAZY_NATIVE=1): paired draws run for the visual companions only.

A CPU model (whole native cells, so every companion subtexel of a cell has the cell's value) predicts both images. Draws, clears and
copies must leave the native image stale without native work, and every consumer of native texels must see the model's values.
"""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from tests.test_rsx_recorder import MAIN as RECORDER_MAIN
from tests.test_rsx_graphics import native_source
from tests.test_rsx_vk import LIBRARIES

MAIN = r'''
static const std::string SAMPLE_FS="#version 450\nlayout(binding=17) uniform sampler2DArray src_;layout(location=0) out vec4 c;void main(){c=texelFetch(src_,ivec3(ivec2(gl_FragCoord.xy),0),0);}";
static void check(Gpu& g,const Model& model,unsigned samples,const char* where){
 std::uint64_t at[2][2];
 for(unsigned t=0;t<2;++t){at[t][1]=g.vk.graphics_transfer(*g.b,g.image[t]->visual,VK_IMAGE_ASPECT_COLOR_BIT,4);
  at[t][0]=g.vk.graphics_transfer(*g.b,g.image[t],VK_IMAGE_ASPECT_COLOR_BIT,4);assert(!g.image[t]->native_stale);}
 g.vk.graphics_finish(*g.b);
 for(unsigned t=0;t<2;++t)for(unsigned k=1;k<=2;++k){const auto* p=reinterpret_cast<const std::uint32_t*>(static_cast<const char*>(g.b->map)+at[t][k-1]);
  for(unsigned plane=0;plane<samples;++plane)for(unsigned y=0;y<16*k;++y)for(unsigned x=0;x<16*k;++x){
   const auto got=p[(plane*16*k+y)*16*k+x],want=model[t][(y/k)*16+x/k];
   if(got!=want)throw std::runtime_error(std::string(where)+" image "+std::to_string(t)+" scale "+std::to_string(k)+" plane "+std::to_string(plane)+" x "+std::to_string(x)+" y "+std::to_string(y)+" got "+std::to_string(got)+" want "+std::to_string(want));}}
}
static void random_model(const char* recorder,unsigned samples,unsigned seed){
 const bool msaa=std::getenv("ANYPS3_RENDER_SCALE_MSAA")!=nullptr;
 Gpu g(recorder);g.s.samples=samples;g.s.ms_ok=samples==2;for(auto& i:g.image)i=g.vk.graphics_image(*g.b,g.s.color,16,16,samples);
 Model model{};g.clear(0,0);g.clear(1,0);std::uint32_t r=seed;unsigned counted=0,unscaled=0;std::uint64_t cells=0;
 for(unsigned round=0;round<12;++round){cells=0;
  for(unsigned n=0;n<40;++n){const unsigned kind=lcg(r)%100,target=lcg(r)%2;
   if(kind<70){unsigned x0=lcg(r)%16,x1=lcg(r)%16,y0=lcg(r)%16,y1=lcg(r)%16;if(x0>x1)std::swap(x0,x1);if(y0>y1)std::swap(y0,y1);++x1;++y1;
    const std::uint32_t color=lcg(r)|(lcg(r)<<16);g.s.visibility=kind<6;g.s.scale_visual=kind<64;
    const auto skips=g.vk.graphics_native_skips;g.draw(target,x0,y0,x1,y1,color);
    const bool lazy=g.s.scale_visual;
    if(g.vk.graphics_native_skips-skips!=unsigned(lazy) || g.image[target]->native_stale!=lazy)throw std::runtime_error("lazy decision of a draw");
    if(g.s.visibility){++counted;cells+=std::uint64_t(x1-x0)*(y1-y0)*samples;}
    unscaled+=!g.s.scale_visual;
    for(unsigned y=y0;y<y1;++y)for(unsigned x=x0;x<x1;++x)model[target][y*16+x]=color;}
   else if(kind<85){const std::uint32_t color=lcg(r)|(lcg(r)<<16);g.clear(target,color);model[target].fill(color);assert(g.image[target]->native_stale);}
   else{const bool stale=g.image[target]->native_stale;g.vk.graphics_copy(*g.b,g.image[target],g.image[1-target]);model[1-target]=model[target];assert(g.image[1-target]->native_stale==stale);}
  }
  check(g,model,samples,recorder);
  // Whole native cells: the companion's counts divided by S*S equal the model's native sample counts exactly.
  std::uint64_t total=0;for(auto v:g.b->visibility)total+=v;
  // Unscaled draws of this scene have visibility off, so only counted paired draws contribute.
  if(total!=cells)throw std::runtime_error("occlusion counts "+std::to_string(total)+" expected "+std::to_string(cells));
  g.vk.graphics_reset(*g.b);
 }
 assert(counted && unscaled && g.vk.graphics_native_syncs);if(msaa && samples==2)assert(g.vk.graphics_ms_draws.load()>100);
 std::printf("PASS lazy native recorder=%s samples=%u counted=%u unscaled=%u syncs=%llu\n",recorder,samples,counted,unscaled,(unsigned long long)g.vk.graphics_native_syncs);
}
static void consumers(const char* recorder){
 Gpu g(recorder);g.s.visibility=false;g.s.scale_visual=true;Model model{};g.clear(0,0xff102030u);g.clear(1,0);model[0].fill(0xff102030u);
 g.draw(0,3,4,9,12,0xff4080c0u);for(unsigned y=4;y<12;++y)for(unsigned x=3;x<9;++x)model[0][y*16+x]=0xff4080c0u;
 assert(g.image[0]->native_stale);
 // An unscaled draw samples native texels of a stale input.
 auto s=g.s;s.scale_visual=false;s.scissor={{0,0},{16,16}};std::array<std::shared_ptr<NativeVulkan::GraphicsImage>,4> out{g.image[1]};
 std::array<std::shared_ptr<NativeVulkan::GraphicsImage>,20> in{};in[16]=g.image[0];
 (void)g.vk.graphics_draw(*g.b,s,out,{},VS,SAMPLE_FS,g.data,3,g.positions,0,0,0,1,in);model[1]=model[0];
 assert(!g.image[0]->native_stale && !g.image[1]->native_stale && g.vk.graphics_native_syncs>=1);
 check(g,model,1,"unscaled input");g.vk.graphics_reset(*g.b);
 // A CPU upload replaces a stale image: nothing of the companion may come back.
 g.draw(0,0,0,16,16,0xff000001u);assert(g.image[0]->native_stale);const auto syncs=g.vk.graphics_native_syncs;
 std::vector<std::uint32_t> pixels(256);for(unsigned i=0;i<256;++i)pixels[i]=0xff000000u+i*77u;
 g.vk.graphics_transfer(*g.b,g.image[0],VK_IMAGE_ASPECT_COLOR_BIT,4,pixels.data());for(unsigned i=0;i<256;++i)model[0][i]=pixels[i];
 assert(g.vk.graphics_native_syncs==syncs);check(g,model,1,"upload");g.vk.graphics_reset(*g.b);
 // Depth and stencil are restored separately and exactly.
 auto z=g.vk.graphics_image(*g.b,VK_FORMAT_D24_UNORM_S8_UINT,16,16,2,true);
 g.vk.graphics_clear_image(*g.b,z,{},0.5f,0xa5,VK_IMAGE_ASPECT_DEPTH_BIT|VK_IMAGE_ASPECT_STENCIL_BIT);assert(z->native_stale);
 const auto d=g.vk.graphics_transfer(*g.b,z,VK_IMAGE_ASPECT_DEPTH_BIT,4),st=g.vk.graphics_transfer(*g.b,z,VK_IMAGE_ASPECT_STENCIL_BIT,1);assert(!z->native_stale);
 g.vk.graphics_finish(*g.b);
 for(unsigned i=0;i<512;++i){std::uint32_t v;std::memcpy(&v,static_cast<const char*>(g.b->map)+d+i*4,4);v&=0xffffff;
  if((v!=0x7fffff && v!=0x800000) || static_cast<const unsigned char*>(g.b->map)[st+i]!=0xa5)throw std::runtime_error("stale depth/stencil restore");}
 g.vk.graphics_reset(*g.b);std::printf("PASS lazy native consumers recorder=%s\n",recorder);
}
int main(){try{setenv("ANYPS3_RENDER_SCALE","2",1);setenv("ANYPS3_RENDER_SCALE_LAZY_NATIVE","1",1);
 for(const char* recorder:{"0","1"}){for(unsigned samples:{1u,2u})random_model(recorder,samples,17*samples+5);consumers(recorder);}}
catch(const std::exception& e){std::fprintf(stderr,"FAIL lazy native %s\n",e.what());return 1;}}
'''


class LazyNativeTests(unittest.TestCase):
    def test_companion_only_draws_and_native_restore(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = native_source().split('int main(int argc,char** argv)')[0] + RECORDER_MAIN.split('int main()')[0] + MAIN
            (root / 'test.cpp').write_text(source)
            command = ['c++', '-std=c++17', '-O1', '-Wall', '-Wextra', '-Werror', '-Wno-unused-function', '-pthread', '-DANYPS3_VULKAN',
                       '-DANYPS3_RSX_VK', str(root / 'test.cpp'), *LIBRARIES, '-o', str(root / 'test')]
            result = subprocess.run(command, capture_output=True, text=True, timeout=400)
            self.assertEqual(result.returncode, 0, result.stderr[-4000:])
            env = dict(os.environ, SDL_AUDIODRIVER='dummy', ANYPS3_AUDIO_SINK='null', LP_NUM_THREADS='4',
                       VK_INSTANCE_LAYERS='VK_LAYER_KHRONOS_validation', VK_LAYER_VALIDATE_SYNC='1')
            env.pop('ANYPS3_AUDIO_AUDIBLE', None)
            if not env.get('ANYPS3_REQUIRE_NVIDIA') and not env.get('VK_DRIVER_FILES') and not env.get('VK_ICD_FILENAMES'):
                env.update(ANYPS3_VK_DEVICE='lavapipe', VK_DRIVER_FILES='/usr/share/vulkan/icd.d/lvp_icd.json')
            result = subprocess.run([str(root / 'test')], capture_output=True, text=True, env=env, timeout=300)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr[-4000:])
            self.assertNotIn('Validation Error', result.stdout + result.stderr)
            self.assertEqual(result.stdout.count('PASS lazy native'), 6, result.stdout)
            print(result.stdout, flush=True)
            # The same model with real 2x MSAA companions: one pass counts both planes. Lavapipe has no 2x sample count.
            nvidia = Path('/usr/share/vulkan/icd.d/nvidia_icd.json')
            if not nvidia.exists():
                if os.environ.get('ANYPS3_REQUIRE_NVIDIA'):
                    self.fail('NVIDIA ICD required')
                return
            env.pop('ANYPS3_VK_DEVICE', None)
            env.update(VK_DRIVER_FILES=str(nvidia), ANYPS3_RENDER_SCALE_MSAA='1', ANYPS3_RENDER_SCALE_MSAA_LOAD='1')
            result = subprocess.run([str(root / 'test')], capture_output=True, text=True, env=env, timeout=300)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr[-4000:])
            self.assertNotIn('Validation Error', result.stdout + result.stderr)
            self.assertEqual(result.stdout.count('PASS lazy native'), 6, result.stdout)
            print('NVIDIA 2x MSAA\n' + result.stdout, flush=True)


if __name__ == '__main__':
    unittest.main()
