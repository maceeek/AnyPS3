"""Held VSYNC flips and front-end labels (anyps3/rsx.py rsx_flip_display, rsx_graphics.py HeldFlip/front_label).

Independent expectation: a console command stream "draw, label A, flip 1, label B, draw, flip 2, label C" with a 200 ms vblank period.
The FIFO does not stop at a flip, only a second flip waits for the first one, so with t = the kick and V1, V2 = the next two vblanks:
  * label A and label B are visible long before V1, while flip 1 is not reported as done (head status bit 31, flip label 0x10);
  * flip 1 is reported at V1 (never earlier), label C only after V1, flip 2 at V2 and never at the vblank of flip 1;
  * the second reset of the flip label (0x10) does not swallow or precede the completion of flip 1.
ANYPS3_RSX_FLIP_ASYNC=0 keeps the blocking flip: label B appears only after V1.
ANYPS3_RSX_FRONT_LABELS=0 keeps labels behind the GPU prefix but still releases them before the vblank.
"""
from pathlib import Path
import os
import subprocess
import tempfile
import unittest
from tests.test_rsx_graphics import native_source as graphics_source
from tests.test_rsx_vk import LIBRARIES

ARTIFACTS = Path('local/ratchet/codex/heldflip/tests')
MAIN = r'''
static std::uint64_t mono_ns(){return std::uint64_t(std::chrono::duration_cast<std::chrono::nanoseconds>(std::chrono::steady_clock::now().time_since_epoch()).count());}
// A held flip of head 0 (mode 2), then at once a flip of head 1 in mode 1 without a label reset in between: the held one is shown and
// reported first, at its vblank, and the immediate one after it.
static void mixed(){
 setenv("ANYPS3_RSX_BACKEND","gpu",1);setenv("ANYPS3_RSX_WORKER","0",1);setenv("ANYPS3_SPU_THREADS","0",1);
 PpuState s;setup_draw(s,32,16,128,false);auto& g=s.rsx;auto& m=s.memory;
 m.map(0x80000000,0x10000,6,nullptr,0);g.dma=0x70008000;g.reports=0x80000000;g.driver=0x80004000;g.device=0x80008000;g.fifo_enabled=true;
 g.draw.primitive=0;g.draw.ranges.clear();g.flips=100;g.display_buffers[1]={32,16,128,0x100000};g.registers[0x60]=0x66616661;g.flip_modes[0]=2;g.flip_modes[1]=1;
 unsigned put=0x100;auto packet=[&](unsigned reg,unsigned value){m.store(0x70000000+put,4,(1u<<18)|reg);m.store(0x70000000+put+4,4,value);put+=8;};
 packet(0x1808,8);packet(0x1814,3u<<24);packet(0x1808,0);packet(0xe920,0x100000);packet(0xe924,0x100000);
 m.store(g.dma+0x44,4,0x100);m.store(g.dma+0x40,4,0x100);m.regions.push_back({0x71000000,6,m.regions[0].bytes});
 setenv("ANYPS3_RSX_WORKER","1",1);SpuWorkerSession life(s);auto& w=s.process.rsx_worker;assert(w.enabled);
 g.vblank_epoch_ns=mono_ns();const auto epoch=g.vblank_epoch_ns;g.context=0x55555555;m.store(g.dma+0x40,4,put);
 std::uint64_t first=0,second=0;const auto status=std::uint64_t(g.driver)+0x10b8+8;const auto limit=mono_ns()+UINT64_C(10000000000);
 while(!(first && second)){
  if(mono_ns()>limit)throw std::runtime_error("timeout first="+std::to_string(first)+" second="+std::to_string(second));
  (void)rsx_worker_request(s,4096);
  const bool other=m.load(status+0x40,4)>>31,held=m.load(status,4)>>31;const auto now=mono_ns();   // the later one is read first
  if(held && !first)first=now;
  if(other && !second)second=now;
  std::this_thread::sleep_for(std::chrono::microseconds(200));}
 w.queue->drain();const auto flips=g.flips;life.finish();
 std::fprintf(stderr,"first=%.1f second=%.1f\n",double(first-epoch)/1e6,double(second-epoch)/1e6);
 assert(flips==102 && first>=epoch+UINT64_C(199000000) && second>=first);std::puts("PASS mixed");
}
int main(int argc,char** argv){try{
 // Capture budget: "budget N" expects that captures 0..N-1 are allowed and capture N stops the run with N in the message.
 if(argc>2 && std::string(argv[1])=="budget"){
  const auto n=std::stoull(argv[2]);rsx_check_frame_budget(0);rsx_check_frame_budget(n-1);
  std::string text;try{rsx_check_frame_budget(n);}catch(const std::exception& e){text=e.what();}
  if(text!="headless RSX capture budget exhausted ("+std::to_string(n)+" frames)")throw std::runtime_error("budget: "+text);
  std::printf("PASS budget\n");return 0;
 }
 if(argc>1 && std::string(argv[1])=="mixed"){mixed();return 0;}
 const bool async=argc>1 && std::string(argv[1])=="async";
 setenv("ANYPS3_RSX_BACKEND","gpu",1);setenv("ANYPS3_RSX_WORKER","0",1);setenv("ANYPS3_SPU_THREADS","0",1);
 PpuState s;setup_draw(s,32,16,128,false);auto& g=s.rsx;auto& m=s.memory;
 m.map(0x80000000,0x10000,6,nullptr,0);g.dma=0x70008000;g.reports=0x80000000;g.driver=0x80004000;g.device=0x80008000;g.fifo_enabled=true;
 g.draw.primitive=0;g.draw.ranges.clear();g.flips=100;   // the first flips use the synchronous capture path
 g.display_buffers[1]={32,16,128,0x100000};
 g.registers[0x60]=0x66616661;
 unsigned put=0x100;auto packet=[&](unsigned reg,unsigned value){m.store(0x70000000+put,4,(1u<<18)|reg);m.store(0x70000000+put+4,4,value);put+=8;};
 auto label=[&](unsigned offset,unsigned value){packet(0x64,offset);packet(0x6c,value);};
 auto draw=[&]{packet(0x1808,8);packet(0x1814,3u<<24);packet(0x1808,0);};
 draw();label(0x10,0x80000000);label(0x400,0xa1);packet(0xe920,0x100000);label(0x410,0xb1);
 draw();label(0x10,0x80000000);packet(0xe920,0x100000);label(0x420,0xc1);
 m.store(g.dma+0x44,4,0x100);m.store(g.dma+0x40,4,0x100);
 m.regions.push_back({0x71000000,6,m.regions[0].bytes});
 setenv("ANYPS3_RSX_WORKER","1",1);
 SpuWorkerSession life(s);auto& w=s.process.rsx_worker;assert(w.enabled);
 g.vblank_epoch_ns=mono_ns();const auto epoch=g.vblank_epoch_ns;g.context=0x55555555;
 const auto period=UINT64_C(200000000);
 // Kick 20 ms after a vblank (the renderer and pipelines are created by the first draw, so warm up with an empty range first).
 m.store(g.dma+0x40,4,put);
 std::uint64_t a=0,b=0,c=0,done1=0,done2=0;const auto status=std::uint64_t(g.driver)+0x10b8+8;
 bool early_label=false;
 const auto limit=mono_ns()+UINT64_C(10000000000);
 while(!(c && done2)){
  if(mono_ns()>limit)throw std::runtime_error("timeout a="+std::to_string(a)+" b="+std::to_string(b)+" c="+std::to_string(c)+" done1="+std::to_string(done1)+" done2="+std::to_string(done2));
  (void)rsx_worker_request(s,4096);
  const auto flip_done=m.load(status,4)>>31;const auto now=mono_ns();
  if(!a && m.load(0x80000400,4)==0xa1)a=now;
  if(!b && m.load(0x80000410,4)==0xb1)b=now;
  if(!c && m.load(0x80000420,4)==0xc1)c=now;
  if(!done1 && flip_done){done1=now;if(m.load(0x80000010,4)==0 && !b)early_label=true;m.store(status,4,m.load(status,4)&0x7fffffff);}
  else if(done1 && !done2 && flip_done)done2=now;
  std::this_thread::sleep_for(std::chrono::microseconds(200));
 }
 w.queue->drain();
 const auto final_label=m.load(0x80000010,4);
 const auto flips=g.flips;
 life.finish();
 auto tick=[&](std::uint64_t t){return (t-epoch)/period;};auto ms=[&](std::uint64_t t){return double(t-epoch)/1e6;};
 std::fprintf(stderr,"a=%.1f b=%.1f c=%.1f done1=%.1f done2=%.1f\n",ms(a),ms(b),ms(c),ms(done1),ms(done2));
 assert(flips==102 && final_label==0 && !early_label);
 assert((done1-epoch)%period<30000000 && c>=done1-1000000);         // at the vblank, not somewhere in the frame
 if(async)assert(done2>done1 && tick(done2)==tick(done1)+1 && (done2-epoch)%period<30000000 && tick(c)==tick(done1));   // one flip per vblank; flip 2 waited for flip 1 only
 if(async)assert(b<done1 && tick(b)<tick(done1));                   // the FIFO passed the held flip
 else assert(b>=done1-1000000);                                     // blocking flip
 assert(a<done1);
 std::printf("PASS %s\n",async?"async":"blocking");
}catch(const std::exception& e){std::fprintf(stderr,"FAIL %s\n",e.what());return 1;}}
'''


class HeldFlip(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        ARTIFACTS.mkdir(parents=True, exist_ok=True)
        cpp = ARTIFACTS / 'heldflip.cpp'
        cls.exe = cpp.with_suffix('').resolve()
        cpp.write_text(graphics_source().split('int main(int argc,char** argv)')[0] + MAIN)
        result = subprocess.run(['c++', '-std=c++17', '-O1', '-Wall', '-Wextra', '-Werror', '-Wno-unused-function', '-pthread', '-DANYPS3_VULKAN',
                                 '-DANYPS3_RSX_VK', str(cpp), *LIBRARIES, '-o', str(cls.exe)], capture_output=True, text=True, timeout=600)
        cpp.with_suffix('.build.log').write_text(result.stdout + result.stderr)
        assert result.returncode == 0, result.stderr[-12000:]

    def run_mode(self, mode, **extra):
        with tempfile.TemporaryDirectory() as frames:
            env = dict(os.environ, LP_NUM_THREADS='4', ANYPS3_VK_DEVICE='lavapipe', VK_DRIVER_FILES='/usr/share/vulkan/icd.d/lvp_icd.json',
                       ANYPS3_SPU_WORKER='0', ANYPS3_VBLANK_HZ='5', ANYPS3_FRAME_DIR=frames, ANYPS3_FRAME_STRIDE='100000',
                       SDL_AUDIODRIVER='dummy', ANYPS3_AUDIO_SINK='null')
            for name in ('ANYPS3_RSX_FLIP_ASYNC', 'ANYPS3_RSX_FRONT_LABELS', 'ANYPS3_RSX_RECORDER', 'ANYPS3_PRESENT'):
                env.pop(name, None)
            env.update(extra)
            result = subprocess.run([str(self.exe), mode], capture_output=True, text=True, env=env, timeout=120)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr[-6000:])
        self.assertIn('PASS ' + mode, result.stdout)

    def test_fifo_passes_a_held_flip(self):
        self.run_mode('async')

    def test_fifo_passes_a_held_flip_with_recorder(self):
        self.run_mode('async', ANYPS3_RSX_RECORDER='1')

    def test_gpu_ordered_labels(self):
        self.run_mode('async', ANYPS3_RSX_FRONT_LABELS='0')

    def test_blocking_flip_is_unchanged(self):
        self.run_mode('blocking', ANYPS3_RSX_FLIP_ASYNC='0')

    def test_a_flip_in_another_mode_waits_for_the_held_one(self):
        self.run_mode('mixed')

    def budget(self, frames, limit=None):
        env = {k: v for k, v in os.environ.items() if k != 'ANYPS3_FRAME_LIMIT'}
        if limit is not None:
            env['ANYPS3_FRAME_LIMIT'] = limit
        return subprocess.run([str(self.exe), 'budget', str(frames)], capture_output=True, text=True, env=env, timeout=60)

    def test_capture_budget(self):
        for frames, limit in ((256, None), (256, ''), (1, '1'), (3000, '3000'), (100000, '100000')):
            result = self.budget(frames, limit)
            self.assertEqual((result.returncode, result.stdout), (0, 'PASS budget\n'), result.stderr)
        for limit in ('0', '-1', ' 5', '12x', '100001', '99999999999999999999999'):
            result = self.budget(1, limit)
            self.assertEqual(result.returncode, 1)
            self.assertIn('invalid ANYPS3_FRAME_LIMIT (1..100000)', result.stderr)

    def test_switch_grammar(self):
        with self.assertRaises(AssertionError):
            self.run_mode('async', ANYPS3_RSX_FLIP_ASYNC='yes')


if __name__ == '__main__':
    unittest.main()
