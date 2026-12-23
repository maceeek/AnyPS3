"""Surface layouts (Session::prepare_protection): the runs, words, owned bytes and pages of a picture against its pixel addresses."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from tests.test_rsx_graphics import native_source
from tests.test_rsx_vk import LIBRARIES

MAIN = r'''
#define CHECK(x) do{if(!(x))throw std::runtime_error("line "+std::to_string(__LINE__)+": " #x);}while(0)
static NativeVulkan* device=nullptr;
static double layout_case(unsigned tiled,unsigned bank,unsigned shift,unsigned pitch,unsigned w,unsigned h,unsigned samples,unsigned bpp,bool swizzled=false){
 PpuState s;auto& m=s.memory;auto& gpu=s.rsx;gpu.local_size=0x2000000;const unsigned size=0x580000;
 m.map(0xc0100000,size,6,nullptr,0);
 auto& tile=gpu.tiles[0];if(tiled){tile.bound=true;tile.location=0;tile.offset=0x100000;tile.size=size;tile.pitch=pitch;tile.bank=bank;tile.compression=0;}
 const unsigned gw=w*(samples>1?2:1),gh=h*(samples==4?2:1);
 rsxgraphics::Session session(*device,s);
 auto t=rsxdraw::bind_target(s,0xfeed0000,0x100000+shift,pitch,gw,gh,bpp);
 if(swizzled){t.swizzle_width=gw;t.swizzle_height=gh;}
 rsxgraphics::Surface surface{t,w,h,samples,bpp==4?8u:3u,false,false,{},{}};
 const auto start=std::chrono::steady_clock::now();session.prepare_protection(surface);
 const double ms=std::chrono::duration<double,std::milli>(std::chrono::steady_clock::now()-start).count();
 CHECK(surface.protectable && surface.readback);
 // Independent expectation: every byte of every pixel, one by one.
 const auto* base=t.mapping->parts[0].data;const std::size_t span=t.mapping->parts[0].size;CHECK(t.mapping->parts.size()==1);
 std::vector<std::uint32_t> logical(span,UINT32_MAX);std::size_t bytes=0;
 for(unsigned y=0;y<gh;++y)for(unsigned x=0;x<gw;++x)for(unsigned b=0;b<bpp;++b){const auto at=t.address(x,y,b);CHECK(at<span && logical[at]==UINT32_MAX);logical[at]=y*pitch+x*bpp+b;++bytes;}
 const auto& plan=*surface.readback;std::size_t covered=0,total=0;const std::uint8_t* last=nullptr;   // each run starts on a whole word
 for(const auto& run:plan.runs){CHECK(run.offset==covered && run.data==base+run.guest_offset && (!last || run.data>=last));last=run.data+run.size;
  for(unsigned b=0;b<run.size;++b){CHECK(plan.words[(run.offset+b)/4]+(run.offset+b)%4==logical[run.guest_offset+b]);}covered+=(run.size+3)/4*4;total+=run.size;}
 CHECK(total==bytes && plan.words.size()*4==covered);
 std::vector<bool> owned(span),pages(span/4096+2);const auto page0=reinterpret_cast<std::uintptr_t>(base)&~std::uintptr_t(4095);
 for(std::size_t i=0;i<surface.physical.size();++i){const auto& p=surface.physical[i];CHECK(p.begin<p.end && (!i || surface.physical[i-1].end<p.begin));
  for(auto a=p.begin;a<p.end;++a)owned.at(a-reinterpret_cast<std::uintptr_t>(base))=true;}
 for(std::size_t i=0;i<span;++i)CHECK(owned[i]==(logical[i]!=UINT32_MAX));
 for(const auto& p:surface.protection){CHECK(!(p.begin&4095) && !(p.end&4095));for(auto a=p.begin;a<p.end;a+=4096)pages.at((a-page0)/4096)=true;}
 const auto owner=reinterpret_cast<std::uintptr_t>(t.mapping->parts[0].owner->data()),stop=owner+t.mapping->parts[0].owner->size();std::vector<bool> expected(pages.size()),open(span);
 for(std::size_t i=0;i<span;++i)if(logical[i]!=UINT32_MAX){const auto page=(reinterpret_cast<std::uintptr_t>(base)+i)&~std::uintptr_t(4095);if(page>=owner && page+4096<=stop)expected[(page-page0)/4096]=true;else open[i]=true;}
 CHECK(pages==expected);
 std::vector<bool> exposed(span);for(const auto& p:surface.exposed)for(auto a=p.begin;a<p.end;++a)exposed.at(a-reinterpret_cast<std::uintptr_t>(base))=true;
 CHECK(exposed==open);
 // The second surface of the same shape comes from the layout cache and is identical.
 rsxgraphics::Surface again{t,w,h,samples,bpp==4?8u:3u,false,false,{},{}};const auto hits=session.layout_hits;session.prepare_protection(again);
 CHECK(session.layout_hits==hits+1 && again.readback==surface.readback && again.physical.size()==surface.physical.size());
 std::printf("PASS layout tiled=%u bank=%u shift=%u pitch=%u %ux%u samples=%u bpp=%u runs=%zu swizzled=%u %.2f ms\n",tiled,bank,shift,pitch,w,h,samples,bpp,plan.runs.size(),unsigned(swizzled),ms);return ms;
}
int main(){try{setvbuf(stdout,nullptr,_IONBF,0);NativeVulkan vk;device=&vk;
 for(unsigned bank=0;bank<4;++bank){layout_case(1,bank,0,8192,960,704,1,4);layout_case(1,bank,0,8192,960,704,2,4);}
 layout_case(1,1,48,8192,960,700,1,4);          // starts inside a group: partial groups at both ends of a row
 layout_case(1,2,8192*3+256,8192,511,333,1,4);  // a picture inside its tile, odd width
 layout_case(1,1,16,2048,300,200,1,2);
 layout_case(1,3,0,2560,320,180,4,4);
 layout_case(0,0,0,2048,512,352,1,4);layout_case(0,0,64,2560,300,200,2,4);layout_case(0,0,8,512,123,77,1,2);
 layout_case(0,0,0,2048,512,512,1,4,true);layout_case(0,0,0,256,128,128,1,2,true);layout_case(0,0,0,1024,256,64,1,4,true);layout_case(0,0,16,128,64,256,1,2,true);
 layout_case(0,0,0,2048,1024,1024,1,2,true);layout_case(0,0,0,1024,512,1024,1,2,true);layout_case(0,0,0,4,2,8,1,2,true);layout_case(0,0,0,2,1,16,1,2,true);layout_case(0,0,0,64,16,1,1,4,true);
 }catch(const std::exception& e){std::fprintf(stderr,"LAYOUT STOP %s\n",e.what());return 1;}}
'''


class LayoutTests(unittest.TestCase):
    def test_layouts_match_the_pixel_addresses(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'test.cpp').write_text(native_source().split('int main(int argc,char** argv)')[0] + MAIN)
            build = subprocess.run(['c++', '-std=c++17', '-O2', '-Wall', '-Wextra', '-Werror', '-Wno-unused-function', '-pthread',
                                    '-DANYPS3_VULKAN', '-DANYPS3_RSX_VK', str(root / 'test.cpp'), *LIBRARIES, '-o', str(root / 'test')],
                                   capture_output=True, text=True, timeout=600)
            self.assertEqual(build.returncode, 0, build.stderr[-6000:])
            env = dict(os.environ, SDL_AUDIODRIVER="dummy", ANYPS3_AUDIO_SINK="null", ANYPS3_RSX_LAYOUT_TRACE="1")
            env.pop('ANYPS3_AUDIO_AUDIBLE', None)
            result = subprocess.run([str(root / 'test')], capture_output=True, text=True, env=env, timeout=300)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertEqual(result.stdout.count('PASS layout'), 24, result.stdout)
            print(result.stdout, flush=True)


if __name__ == '__main__':
    unittest.main()
