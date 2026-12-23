"""Texture plans across guest map / IO window changes (anyps3/rsx_texture_cache.py retain_plans).

Expectation, independent of the cache: a texture whose bytes stay where they were keeps its plan object (nothing is decoded), a texture
whose window, map, rights or tile changed reads what the new configuration names (or stops). Texel values are literals written by the test.
"""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from tests.test_rsx_graphics import native_source as graphics_source
from tests.test_rsx_vk import LIBRARIES

MAIN = r'''
int main(){
 setenv("ANYPS3_RSX_BACKEND","gpu",1);PpuState s;setup_draw(s,8,8,32,false);auto& R=s.rsx.registers;auto& m=s.memory;auto& gpu=s.rsx;
 m.map(0x40000000,0x200000,6,nullptr,0);gpu.io[4]=0x40000000;gpu.io[5]=0x40100000;gpu.io_flags[4]=gpu.io_flags[5]=1;
 auto& tile=gpu.tiles[0];tile.bound=true;tile.offset=0x80000;tile.size=0x10000;tile.pitch=256;
 s.rsx.renderer=std::make_unique<NativeVulkan>();rsxgraphics::Session session(*s.rsx.renderer,s);gpu.graphics_session=&session;session.observe();
 enum {Local,Tiled,Main,Second,Count};
 auto select=[&](unsigned n){   // 8x8 linear A8R8G8B8, pitch 32
  R[0x1a00]=n==Local?0x60000:n==Tiled?0x80000:n==Main?0x400000:0x500000;R[0x1a04]=0x0001a529u+(n>=Main);
  R[0x1a08]=0x00030303;R[0x1a0c]=0x80000000;R[0x1a10]=0xaae4;R[0x1a14]=0x01010000;R[0x1a18]=0x80008;R[0x1840]=32;};
 auto plan=[&](unsigned n){select(n);return session.texture_metadata(0).plan;};
 auto red=[&](unsigned n){select(n);auto t=session.texture_metadata(0);rsxdraw::materialize_texture(s,t);return unsigned(std::lround(rsxdraw::texel(t,t.levels[0],0,0)[0]*255));};
 auto stops=[&](unsigned n){try{plan(n);return false;}catch(const std::exception&){return true;}};
 m.store(0xc0060000,4,0xff110000);m.store(0xc0080000,4,0xff220000);m.store(0x40000000,4,0xff330000);m.store(0x40100000,4,0xff440000);
 std::array<std::shared_ptr<rsxdraw::TexturePlan>,Count> plans;for(unsigned n=0;n<Count;++n)plans[n]=plan(n);
 assert(red(Local)==0x11 && red(Tiled)==0x22 && red(Main)==0x33 && red(Second)==0x44);
 auto expect=[&](unsigned kept){for(unsigned n=0;n<Count;++n){const bool same=plan(n)==plans[n];if(same!=bool(kept>>n&1)){std::fprintf(stderr,"plan %u kept=%d\n",n,same);std::abort();}plans[n]=plan(n);}};
 auto find=[&](std::uint64_t base){return std::find_if(m.regions.begin(),m.regions.end(),[&](const auto& r){return r.base==base;});};
 const auto misses=session.texture_metadata_misses;
 m.map(0x30000000,0x100000,6,nullptr,0);expect(15);                                         // unrelated map added
 gpu.io[9]=0x30000000;gpu.io_flags[9]=1;expect(15);                                         // and an unrelated window
 gpu.io[9]=UINT32_MAX;gpu.io_flags[9]=0;m.regions.erase(find(0x30000000));expect(15);       // both removed
 assert(session.texture_metadata_misses==misses && session.plans_dropped==0 && session.plans_retained>=12);
 std::swap(gpu.io[4],gpu.io[5]);expect(3);assert(red(Main)==0x44 && red(Second)==0x33);     // main windows exchanged
 std::swap(gpu.io[4],gpu.io[5]);expect(3);assert(red(Main)==0x33 && red(Second)==0x44);
 gpu.io[5]=UINT32_MAX;assert(plan(Main)==plans[Main] && stops(Second));gpu.io[5]=0x40100000;assert(plan(Local)==plans[Local] && plan(Main)==plans[Main]);plans[Second]=plan(Second);
 {auto r=find(0x40000000);r->flags=2;assert(stops(Main) && stops(Second) && plan(Local)==plans[Local]);find(0x40000000)->flags=6;plans[Main]=plan(Main);plans[Second]=plan(Second);}
 m.regions.erase(find(0x40000000));m.map(0x40000000,0x200000,6,nullptr,0);m.store(0x40000000,4,0xff550000);   // new backing at the old address
 expect(3);assert(red(Main)==0x55 && red(Second)==0);
 tile.pitch=512;expect(0);tile.pitch=256;expect(0);assert(red(Tiled)==0x22);                // tile configuration: all decoded again
 {auto first=std::make_shared<GuestBacking>(0x1000);(*first)[0]=0xff;(*first)[1]=0x66;m.regions.insert(m.regions.begin(),{0x40000000,6,first});   // an earlier overlapping map wins
  assert(red(Main)==0x66);m.regions.erase(m.regions.begin());assert(red(Main)==0x55);}
 session.flush();gpu.graphics_session=nullptr;std::puts("PASS plan retention");
}
'''


class PlanRetention(unittest.TestCase):
    def test_plans_follow_their_bytes(self):
        with tempfile.TemporaryDirectory() as directory:
            cpp = Path(directory) / 'plans.cpp'
            cpp.write_text(graphics_source().split('int main(int argc,char** argv)')[0] + MAIN)
            result = subprocess.run(['c++', '-std=c++17', '-O1', '-Wall', '-Wextra', '-Werror', '-Wno-unused-function', '-pthread', '-DANYPS3_VULKAN',
                                     '-DANYPS3_RSX_VK', str(cpp), *LIBRARIES, '-o', str(cpp.with_suffix(''))], capture_output=True, text=True, timeout=900)
            self.assertEqual(result.returncode, 0, result.stderr[-8000:])
            env = dict(os.environ, VK_DRIVER_FILES='/usr/share/vulkan/icd.d/lvp_icd.json', ANYPS3_VK_DEVICE='lavapipe', SDL_AUDIODRIVER='dummy', ANYPS3_AUDIO_SINK='null')
            result = subprocess.run([str(cpp.with_suffix(''))], capture_output=True, text=True, env=env, timeout=300)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr[-4000:])
            self.assertIn('PASS plan retention', result.stdout)


if __name__ == '__main__':
    unittest.main()
