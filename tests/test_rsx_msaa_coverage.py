"""Alpha-to-coverage draws under visual MSAA (ANYPS3_RENDER_SCALE_MSAA): the per-plane coverage test becomes gl_SampleMask.

A game fades objects with alpha-to-coverage in one pass and shades them in a second pass that tests for equal depth. Independent
expectation: both passes rasterize the same triangles, so exactly the samples that the first pass wrote (red) must be written by the
second one (blue) -- for steep, thin geometry too, where two rasterization paths round the depth differently. The planes drawn one by
one (MSAA off) are the reference for which samples the first pass covers.
"""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from tests.test_rsx_graphics import native_source as graphics_source
from tests.test_rsx_vk import LIBRARIES

MAIN = r'''
int main(int argc,char** argv){try{
 if(argc!=3){return 2;}
 const unsigned control=std::stoul(argv[2],nullptr,0),N=32;setenv("ANYPS3_RSX_BACKEND","gpu",1);
 PpuState s;setup_draw(s,N,N,N*2*4,false);auto& R=s.rsx.registers;R[0x208]|=3u<<12;R[0xa70]=1;R[0xa74]=1;
 for(unsigned i=0;i<N*N*2;++i)s.memory.store(0xc0500000+i*4,4,0xffffff00u);   // far depth
 s.rsx.renderer=std::make_unique<NativeVulkan>();auto& vk=*s.rsx.renderer;rsxgraphics::Session session(vk,s);session.observe();s.rsx.graphics_session=&session;
 auto quad=[&](unsigned i,float alpha){   // a strip .1 to .9 pixels high whose depth changes fast across it
  const float y=1.3f+1.9f*i,h=.1f+.055f*i,z0=.02f+.003f*i,z1=.97f;const float p[4][3]={{.3f,y,z0},{31.6f,y+.9f,z0+.4f},{31.6f,y+.9f+h,z1},{.3f,y+h,z1-.3f}};
  for(unsigned v=0;v<4;++v)for(unsigned c=0;c<4;++c)s.memory.store(0x70002000+v*16+c*4,4,rsxdraw::float_bits(c<3?p[v][c]:1.f));
  for(unsigned c=0;c<4;++c){const unsigned w=rsxdraw::float_bits(c==3?alpha:1.f);s.memory.store(0xc0001010+c*4,4,(w<<16)|(w>>16));}
  s.rsx.draw.primitive=8;s.rsx.draw.ranges={{0,4}};s.rsx.draw.indexed=false;rsx_execute_draw(s);};
 for(unsigned pass=0;pass<2;++pass)for(unsigned i=0;i<15;++i){
  R[0x1d7c]=pass?0xffff0001u:control;R[0xa6c]=pass?0x202:0x201;R[0xa70]=pass?0:1;R[0x324]=pass?0x00000001:0x00010000;quad(i,.35f+.05f*i);}
 std::shared_ptr<NativeVulkan::GraphicsImage> image;for(const auto& x:session.surfaces)if(!x.image->depth)image=x.image->visual;
 if(!image || image->layers!=2 || image->width!=2*N)throw std::runtime_error("no two-plane visual image");
 const auto at=vk.graphics_transfer(*session.batch,image,VK_IMAGE_ASPECT_COLOR_BIT,4);vk.graphics_finish(*session.batch);
 std::FILE* out=std::fopen(argv[1],"wb");std::fwrite(static_cast<const unsigned char*>(session.batch->map)+at,1,2*N*2*N*2*4,out);std::fclose(out);
 std::printf("ms_draws=%llu loads=%llu expands=%llu\n",(unsigned long long)vk.graphics_ms_draws.load(),(unsigned long long)vk.graphics_ms_loads.load(),(unsigned long long)vk.graphics_ms_expands.load());
 s.rsx.graphics_session=nullptr;
}catch(const std::exception& e){std::fprintf(stderr,"FAIL %s\n",e.what());return 1;}}
'''
NVIDIA = '/usr/share/vulkan/icd.d/nvidia_icd.json'
LAVAPIPE = '/usr/share/vulkan/icd.d/lvp_icd.json'


class MsaaCoverage(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.directory = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.directory.cleanup)
        cpp = Path(cls.directory.name) / 'coverage.cpp'
        cls.exe = cpp.with_suffix('')
        cpp.write_text(graphics_source().split('int main(int argc,char** argv)')[0].replace('class NativeVulkan {', 'class NativeVulkan {\npublic:', 1) + MAIN)
        result = subprocess.run(['c++', '-std=c++17', '-O1', '-Wall', '-Wextra', '-Werror', '-Wno-unused-function', '-pthread', '-DANYPS3_VULKAN',
                                 '-DANYPS3_RSX_VK', str(cpp), *LIBRARIES, '-o', str(cls.exe)], capture_output=True, text=True, timeout=900)
        assert result.returncode == 0, result.stderr[-12000:]

    def draw(self, driver, control, msaa, recorder=0):
        out = self.exe.with_name('planes.bin')
        env = dict(os.environ, VK_DRIVER_FILES=driver, SDL_AUDIODRIVER='dummy', ANYPS3_AUDIO_SINK='null', ANYPS3_RENDER_SCALE='2', ANYPS3_RSX_RECORDER=str(recorder),
                   ANYPS3_RENDER_SCALE_LAZY_NATIVE='1', ANYPS3_RENDER_SCALE_MSAA=str(msaa), ANYPS3_RENDER_SCALE_MSAA_LOAD=str(msaa),
                   VK_INSTANCE_LAYERS='VK_LAYER_KHRONOS_validation', ANYPS3_VK_DEVICE='lavapipe' if driver == LAVAPIPE else 'gpu')
        result = subprocess.run([str(self.exe), str(out), hex(control)], capture_output=True, text=True, env=env, timeout=300)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr[-6000:])
        self.assertNotIn('Validation Error', result.stdout + result.stderr)
        data = out.read_bytes()
        # The image format is RGBA: red and blue of every sample.
        samples = [(data[i] > 0, data[i + 2] > 0) for i in range(0, len(data), 4)]
        self.assertEqual([i for i, (first, second) in enumerate(samples) if first != second], [], 'samples written by one pass only')
        return [first for first, _ in samples], {k: int(v) for k, v in (f.split('=') for f in result.stdout.split())}

    def check(self, driver, two_samples):
        for control in (0xffff0001, 0xffff0011, 0xfffd0001, 0xfffe0011):   # plain, alpha-to-coverage, sample mask, both
            with self.subTest(control=hex(control)):
                planes, stats = self.draw(driver, control, 0)
                self.assertEqual(stats['ms_draws'], 0)
                self.assertGreater(sum(planes), 150)
                for recorder in (0, 1):
                    masked, stats = self.draw(driver, control, 1, recorder)
                    self.assertEqual((stats['ms_draws'], stats['expands']), (30, 1) if two_samples else (0, 0))
                    # An exact edge tie may fall on the other side (shifted geometry against sample locations).
                    self.assertLessEqual(sum(a != b for a, b in zip(planes, masked)), sum(planes) // 50)

    def test_lavapipe_draws_planes(self):
        self.check(LAVAPIPE, False)

    @unittest.skipUnless(Path(NVIDIA).exists(), 'Requires a device with two-sample images')
    def test_two_sample_images(self):
        self.check(NVIDIA, True)


if __name__ == '__main__':
    unittest.main()
