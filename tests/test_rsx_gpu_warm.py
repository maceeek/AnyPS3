"""GPU keep-warm thread (anyps3/rsx_vk_warm.py).

Independent expectation: dispatches run only from 100 ms to 15 s after the last submitted draw, about 2.2 ms of every 5 ms, and never while
another thread is inside vkDeviceWaitIdle. A device without a compute-only queue family (lavapipe) never gets the thread. The held
clocks themselves are a property of the driver: they are measured in the game (gpu-clock-*.csv), not asserted here.
"""
from pathlib import Path
import os
import subprocess
import tempfile
import unittest
from tests.test_rsx_graphics import native_source as graphics_source
from tests.test_rsx_vk import LIBRARIES

NVIDIA = '/usr/share/vulkan/icd.d/nvidia_icd.json'
MAIN = r'''
int main(int argc,char** argv){try{
 using W=NativeVulkan::GpuWarm;const std::uint64_t ms=1000000;
 assert(!W::due(5000*ms,0));                                              // nothing drawn yet
 assert(!W::due(5099*ms,5000*ms) && W::due(5100*ms,5000*ms));             // normal frame gaps stay untouched
 assert(W::due(19999*ms,5000*ms) && !W::due(20000*ms,5000*ms));           // and an idle game lets the GPU rest
 assert(W::next_iterations(100000,2200000)==100000);
 assert(W::next_iterations(100000,1)==200000 && W::next_iterations(100000,1000*ms)==50000);   // at most doubled/halved
 assert(W::next_iterations(3000000,1)==4000000 && W::next_iterations(1000,1000*ms)==1000);
 PpuState s;setup_draw(s,32,16,128,false);NativeVulkan vk;
 if(argc>1 && std::string(argv[1])=="none"){assert(!vk.gpu_warm);std::puts("PASS none");return 0;}
 assert(vk.gpu_warm);auto& w=*vk.gpu_warm;auto wait=[](unsigned n){std::this_thread::sleep_for(std::chrono::milliseconds(n));};
 wait(200);assert(w.dispatches==0);
 vk.gpu_warm_note();wait(250);assert(w.dispatches==0);                    // a submission without draws does not start it
 vk.gpu_warm_drawn=true;vk.gpu_warm_note();assert(!vk.gpu_warm_drawn);wait(60);assert(w.dispatches==0);
 const auto end=W::now()+1500*ms;unsigned idles=0;
 while(W::now()<end){NativeVulkan::check((NativeVulkan::vkDeviceWaitIdle)(vk.device),"idle");++idles;wait(1);}
 const auto n=w.dispatches.load(),busy=w.busy_ns.load();
 std::fprintf(stderr,"dispatches=%llu mean=%.2f ms idles=%u\n",(unsigned long long)n,double(busy)/double(n)/1e6,idles);
 assert(n>150 && n<400 && busy/n>1*ms && busy/n<5*ms && idles>50);
 w.last_draw=W::now()-15000*ms;wait(120);const auto stopped=w.dispatches.load();wait(250);assert(w.dispatches==stopped);
 std::puts("PASS warm");
}catch(const std::exception& e){std::fprintf(stderr,"FAIL %s\n",e.what());return 1;}}
'''


class GpuWarm(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.directory = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.directory.cleanup)
        cpp = Path(cls.directory.name) / 'warm.cpp'
        cls.exe = cpp.with_suffix('')
        cpp.write_text(graphics_source().split('int main(int argc,char** argv)')[0].replace('class NativeVulkan {', 'class NativeVulkan {\npublic:', 1) + MAIN)
        result = subprocess.run(['c++', '-std=c++17', '-O1', '-Wall', '-Wextra', '-Werror', '-Wno-unused-function', '-pthread', '-DANYPS3_VULKAN',
                                 '-DANYPS3_RSX_VK', str(cpp), *LIBRARIES, '-o', str(cls.exe)], capture_output=True, text=True, timeout=900)
        assert result.returncode == 0, result.stderr[-12000:]

    def run_mode(self, mode, driver, device, **extra):
        env = dict(os.environ, VK_DRIVER_FILES=driver, ANYPS3_VK_DEVICE=device, SDL_AUDIODRIVER='dummy', ANYPS3_AUDIO_SINK='null')
        env.pop('ANYPS3_RSX_GPU_WARM', None)
        env.update(extra)
        return subprocess.run([str(self.exe), mode], capture_output=True, text=True, env=env, timeout=120)

    def check(self, result, mode):
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr[-6000:])
        self.assertIn('PASS ' + mode, result.stdout)

    def test_lavapipe_has_no_warm_thread(self):
        lavapipe = '/usr/share/vulkan/icd.d/lvp_icd.json'
        self.check(self.run_mode('none', lavapipe, 'lavapipe'), 'none')
        self.check(self.run_mode('none', lavapipe, 'lavapipe', ANYPS3_RSX_GPU_WARM='1'), 'none')
        self.assertIn('invalid ANYPS3_RSX_GPU_WARM', self.run_mode('none', lavapipe, 'lavapipe', ANYPS3_RSX_GPU_WARM='yes').stderr)

    @unittest.skipUnless(Path(NVIDIA).exists() and Path('/dev/nvidia0').exists(), 'Requires an NVIDIA GPU')
    def test_discrete_gpu(self):
        self.check(self.run_mode('warm', NVIDIA, 'gpu'), 'warm')
        self.check(self.run_mode('none', NVIDIA, 'gpu', ANYPS3_RSX_GPU_WARM='0'), 'none')


if __name__ == '__main__':
    unittest.main()
