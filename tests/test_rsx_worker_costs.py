"""Work the RSX worker does once instead of per FIFO exit, rebind or upload.

Expectations are independent of the reused state: protected pages are named by the addresses the test maps, guest bytes and texels are
literals written by the test, interval unions are checked against a per-unit bitmap.
"""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from tests.test_rsx_graphics import native_source as graphics_source
from tests.test_rsx_vk import LIBRARIES

MAIN = r'''
#define CHECK(x) do{if(!(x))throw std::runtime_error(std::string("line ")+std::to_string(__LINE__)+": " #x);}while(0)
using HG=GuestMemory::HostGuard;
// Shader register reads are replaced in one pass: the text and its expected form are built side by side from the same tokens.
static void registers(){
 std::uint64_t seed=0x9e3779b97f4a7c15ull;auto next=[&](unsigned n){seed^=seed<<13;seed^=seed>>7;seed^=seed<<17;return unsigned(seed%n);};
 const char* lanes[]={"l","0","output_lane"};
 const char* literals[]={"rd(q[1],3u,true)","rd(q[l],96u,true)","rd(q[l],48u,false)","rd(q[l],05u,true)","rd(q[0],5,true)","rd(q[0],5u,true","rd(q[l]+5u,true)","rd(q[","rd(","q[0]","vec4 v=","\n","a*b+","rd(q[0],0u,(R(0x1d60u)&0x40u)==0u)","rd(q[output_lane],100u,true)","rd(q[0],7u,maybe)"};
 double worst=0;
 for(unsigned round=0;round<400;++round){std::string text,want;const unsigned tokens=round?next(120):6000;
  for(unsigned i=0;i<tokens;++i){
   if(next(3)){std::string t=literals[next(16)];text+=t;for(std::size_t p=0;(p=t.find("q[l]",p))!=std::string::npos;p+=4)t[p+2]='0';want+=t;text+=' ';want+=' ';continue;}
   const bool half=next(2);const unsigned n=next(half?96:48);
   text+="rd(q["+std::string(lanes[next(3)])+"],"+std::to_string(n)+"u,"+(half?"true":"false")+")";want+=(half?"H":"R")+std::to_string(n);
   if(!next(4)){text+="+q[l].cc[0]";want+="+q[0].cc[0]";}}
  const auto start=std::chrono::steady_clock::now();rsxgraphics::scalar_registers(text);
  worst=std::max(worst,std::chrono::duration<double,std::milli>(std::chrono::steady_clock::now()-start).count());CHECK(text==want);}
 std::printf("PASS registers, longest %.3f ms\n",worst);
}
static void unions(){
 std::uint64_t seed=88172645463325252ull;auto next=[&](unsigned n){seed^=seed<<13;seed^=seed>>7;seed^=seed<<17;return unsigned(seed%n);};
 for(unsigned round=0;round<4000;++round){
  std::array<bool,96> bits{};std::array<std::vector<HG::Span>,2> sets;
  for(auto& set:sets){unsigned at=next(6);while(at<90){const unsigned n=1+next(8);const auto end=std::min(at+n,96u);set.push_back({at,end});for(unsigned i=at;i<end;++i)bits[i]=true;at=end+1+next(9);}
   if(!next(8))set.clear();}
  bits={};for(const auto& set:sets)for(const auto& span:set)for(auto i=span.begin;i<span.end;++i)bits[i]=true;
  std::vector<HG::Span> want;for(unsigned i=0;i<96;){if(!bits[i]){++i;continue;}unsigned e=i;while(e<96 && bits[e])++e;want.push_back({i,e});i=e;}
  const auto got=HG::united(sets[0],sets[1]);CHECK(got.size()==want.size());
  for(std::size_t i=0;i<got.size();++i)CHECK(got[i].begin==want[i].begin && got[i].end==want[i].end);}
 std::puts("PASS unions");
}
static void refill(){
 GuestMemory m;const unsigned count=90;
 for(unsigned i=0;i<count;++i)m.map(0x10000000+i*0x20000,0x10000,i==7?2:6,nullptr,0);
 for(unsigned i=0;i<count;++i)m.store(0x10000000+i*0x20000+0xfffc,4,0xabc00000+i);
 m.enable_concurrency();m.enable_page_broker();auto& local=m.local_state();local.snapshot=m.parallel->snapshot.get();
 for(unsigned pass=0;pass<2;++pass)for(unsigned i=0;i<count;++i){const std::uint64_t base=0x10000000+i*0x20000;
  const auto* hit=m.refill_parallel_map(local,base+0xfffc,4,false);
  if(i==7){CHECK(!hit);CHECK(m.refill_parallel_map(local,base+0xfffc,4,true));continue;}
  CHECK(hit && hit->base==base && hit->end==base+0x10000);const auto* p=hit->pointer+0xfffc;
  CHECK(p[0]==0xab && p[1]==0xc0 && p[2]==0 && p[3]==i);
  CHECK(!m.refill_parallel_map(local,base+0xfffd,4,false));                       // runs past the mapping
  CHECK(!m.refill_parallel_map(local,base+0x10000,4,false));                      // hole
  CHECK(!m.refill_parallel_map(local,base-1,4,false));CHECK(!m.refill_parallel_map(local,base,0,false));}
 // A new publication replaces the spans with the maps.
 m.regions.erase(m.regions.begin()+3);m.mapping_changed();local.snapshot=m.parallel->snapshot.get();
 CHECK(!m.refill_parallel_map(local,0x10000000+3*0x20000,4,false));
 CHECK(m.refill_parallel_map(local,0x10000000+4*0x20000,4,false)->base==0x10000000+4*0x20000);
 std::puts("PASS refill");
}
static void select_texture(PpuState& s,unsigned offset,unsigned w,unsigned h,unsigned format=0xa5,unsigned pitch=0){
 auto& R=s.rsx.registers;R[0x1a00]=offset;R[0x1a04]=0x00010029u|(format<<8);R[0x1a08]=0x00030303;R[0x1a0c]=0x80000000;R[0x1a10]=0xaae4;R[0x1a14]=0x01010000;
 R[0x1a18]=(w<<16)|h;R[0x1840]=pitch?pitch:w*4;}
static bool readonly(rsxgraphics::Session& session,const std::uint8_t* p){for(const auto& span:session.guard.armed_readonly){const auto at=reinterpret_cast<std::uintptr_t>(p);if(at>=span.begin && at<span.end)return true;}return false;}
static void texture_guards(){
 PpuState s;setup_draw(s,8,8,32,false);texture_fp(s);s.memory.enable_concurrency();s.memory.enable_page_broker();NativeVulkan vk;
 rsxgraphics::Session session(vk,s);session.observe();s.rsx.graphics_session=&session;auto* local=s.memory.regions[1].bytes->data();
 select_texture(s,0x60000,8,8);session.texture_image(session.texture_metadata(0));
 select_texture(s,0x70000,8,8);session.texture_image(session.texture_metadata(0));
 CHECK(session.raw_textures.size()==2 && session.raw_textures[0].trusted && session.raw_textures[1].trusted);
 session.leave_fifo();CHECK(readonly(session,local+0x60000) && readonly(session,local+0x70000) && !readonly(session,local+0x68000));
 const auto builds=session.texture_guard_builds;
 // Only a surface changes: the texture set is not walked again and stays protected; the surface is protected too.
 session.enter_fifo();auto target=rsxdraw::bind_target(s,0xfeed0000,0x100000,256,8,8);session.bind(target,8,8,1,8,false);session.leave_fifo();
 CHECK(session.texture_guard_builds==builds && session.guard.touches(local+0x100000,1));
 CHECK(readonly(session,local+0x60000) && readonly(session,local+0x70000));
 // An erased entry gives up its page, a new one gains it.
 session.enter_fifo();session.erase_raw(0,nullptr);session.leave_fifo();CHECK(!readonly(session,local+0x60000) && readonly(session,local+0x70000));
 session.enter_fifo();select_texture(s,0x68000,8,8);session.texture_image(session.texture_metadata(0));session.leave_fifo();
 CHECK(!readonly(session,local+0x60000) && readonly(session,local+0x68000) && readonly(session,local+0x70000));
 // Membership unchanged, but the backing moved: still the explicit stop.
 session.guard.disarm();session.flush();session.clear_surfaces();auto owner=session.raw_textures[0].guard_owners[0].owner;
 session.raw_textures[0].guard_owners[0].data=session.raw_textures[1].guard_owners[0].data=local+1;session.texture_guard.owners[0].data=local+1;
 bool stopped=false;try{++session.ownership_revision;session.leave_fifo();}catch(const std::runtime_error& e){stopped=std::string(e.what())=="RSX texture backing guard changed";}CHECK(stopped);
 s.rsx.graphics_session=nullptr;std::puts("PASS texture guards");
}
static unsigned word(PpuState& s,unsigned address){return unsigned(s.memory.load(address,4));}
static void fill(rsxgraphics::Session& session,rsxgraphics::Surface& surface,unsigned argb){
 std::vector<std::uint8_t> p(std::size_t(surface.width)*surface.height*surface.samples*4);
 for(std::size_t i=0;i<p.size();i+=4){p[i]=argb>>16;p[i+1]=argb>>8;p[i+2]=argb;p[i+3]=argb>>24;}
 session.vk.graphics_transfer(*session.batch,surface.image,VK_IMAGE_ASPECT_COLOR_BIT,4,p.data());session.dirty_surface(surface);
}
static void sample_grid_guard(){
 PpuState s;setup_draw(s,8,8,256,false);s.rsx.renderer=std::make_unique<NativeVulkan>();rsxgraphics::Session session(*s.rsx.renderer,s);session.observe();s.rsx.graphics_session=&session;
 auto* local=s.memory.regions[1].bytes->data();
 // One tile maps both layouts through the same range, which is what the sample-grid rebind requires.
 auto& tile=s.rsx.tiles[0];tile.bound=true;tile.offset=0x80000;tile.size=0x10000;tile.pitch=256;
 auto wide=rsxdraw::bind_target(s,0xfeed0000,0x80000,256,16,8),narrow=rsxdraw::bind_target(s,0xfeed0000,0x80000,256,8,8);
 const auto at=[&](unsigned x,unsigned y){return 0xc0080000+wide.address(x,y,0);};
 auto& paths=rsxgraphics::fallback_stats();paths.enabled=true;
 for(unsigned y=0;y<8;++y)for(unsigned x=0;x<16;++x)s.memory.store(at(x,y),4,0x5a000000+y*16+x);
 // One sample per pixel owns the left half; doubling the samples reads the right half from guest memory.
 fill(session,session.bind(narrow,8,8,1,8,false),0x11223344);session.leave_fifo();CHECK(session.guard.touches(local+0x80000,1));
 session.enter_fifo();fill(session,session.bind(wide,8,8,2,8,false),0x55667788);CHECK(session.vk.graphics_surface_uploads>=1);
 session.leave_fifo();CHECK(session.guard.touches(local+0x80000,1));
 // The reduction keeps every byte on the device: nothing is unprotected, and the next exit has nothing to protect.
 session.enter_fifo();const auto calls=session.guard.protection_calls;session.bind(narrow,8,8,1,8,false);
 CHECK(session.guard.touches(local+0x80000,1) && session.guard.touches(local+(at(7,7)-0xc0000000),1));
 session.leave_fifo();CHECK(session.guard.protection_calls==calls && session.guard.touches(local+0x80000,1));
 session.enter_fifo();fill(session,session.surfaces.back(),0x01abcdef);session.leave_fifo();
 // A guest load through the observer retires both owners.
 for(unsigned y=0;y<8;++y)for(unsigned x=0;x<16;++x)CHECK(word(s,at(x,y))==(x<8?0x01abcdefu:0x55667788u));
 // Background branch: clean pages, the right half comes from what the guest wrote meanwhile.
 for(unsigned y=0;y<8;++y)for(unsigned x=8;x<16;++x)s.memory.store(at(x,y),4,0x77000000+y*16+x);
 session.clear_surfaces();fill(session,session.bind(narrow,8,8,1,8,false),0x99887766);session.leave_fifo();
 session.enter_fifo();{auto& both=session.bind(wide,8,8,2,8,false);session.dirty_surface(both);}session.leave_fifo();session.flush();
 for(unsigned y=0;y<8;++y)for(unsigned x=0;x<16;++x)CHECK(word(s,at(x,y))==(x<8?0x99887766u:0x77000000u+y*16+x));
 CHECK(paths.paths["surface_sample_grid_gpu_copy"]==3);paths.enabled=false;
 s.rsx.graphics_session=nullptr;std::puts("PASS sample grid guard");
}
static void merge_remainders(){
 PpuState s;setup_draw(s,8,8,256,false);s.rsx.renderer=std::make_unique<NativeVulkan>();rsxgraphics::Session session(*s.rsx.renderer,s);session.observe();s.rsx.graphics_session=&session;
 auto big=rsxdraw::bind_target(s,0xfeed0000,0x80000,256,16,16),top=rsxdraw::bind_target(s,0xfeed0000,0x80000,256,16,4),middle=rsxdraw::bind_target(s,0xfeed0000,0x80400,256,16,4);
 std::array<std::shared_ptr<rsxgraphics::Surface::ReadbackPlan>,2> plans;
 auto frame=[&](unsigned n,unsigned old_color,unsigned new_color,unsigned first){
  session.clear_surfaces();fill(session,session.bind(big,16,16,1,8,false),old_color);
  fill(session,session.bind(n?middle:top,16,4,1,8,false),new_color);
  std::shared_ptr<rsxgraphics::Surface::ReadbackPlan> plan;for(const auto& surface:session.surfaces)if(surface.partial)plan=surface.readback;
  CHECK(plan && plan->words.size()==16*12);session.flush();
  for(unsigned y=0;y<16;++y)for(unsigned x=0;x<16;++x)CHECK(word(s,0xc0080000+y*256+x*4)==(y>=first && y<first+4?new_color:old_color));
  return plan;};
 plans[0]=frame(0,0x11111111,0x22222222,0);CHECK(session.merge_remainder_hits==0);
 plans[1]=frame(1,0x33333333,0x44444444,4);CHECK(session.merge_remainder_hits==0 && plans[1]!=plans[0]);   // other bytes of the same owner
 CHECK(frame(0,0x55555555,0x66666666,0)==plans[0] && frame(1,0x77777777,0x88888888,4)==plans[1] && session.merge_remainder_hits==2);
 // Bounded in entries: distinct owners push the first ones out, and a dropped plan is rebuilt with the same bytes.
 for(unsigned i=0;i<session.merge_remainder_entries;++i){auto old=rsxdraw::bind_target(s,0xfeed0000,0x90000+i*0x1000,256,16,8),part=rsxdraw::bind_target(s,0xfeed0000,0x90000+i*0x1000,256,16,4);
  session.clear_surfaces();fill(session,session.bind(old,16,8,1,8,false),1);session.bind(part,16,4,1,8,false);session.flush();}
 CHECK(session.merge_remainders.size()==session.merge_remainder_entries);const auto hits=session.merge_remainder_hits;
 CHECK(frame(0,0x99999999,0xaaaaaaaa,0)!=plans[0] && session.merge_remainder_hits==hits);
 std::uint64_t bytes=0;for(const auto& e:session.merge_remainders)bytes+=e.bytes;CHECK(bytes==session.merge_remainder_bytes);
 s.rsx.graphics_session=nullptr;std::puts("PASS merge remainders");
}
static void uploads(){
 PpuState s;setup_draw(s,8,8,32,false);texture_fp(s);s.memory.enable_concurrency();s.memory.enable_page_broker();NativeVulkan vk;
 rsxgraphics::Session session(vk,s);session.observe();s.rsx.graphics_session=&session;
 // Descending sizes: each copy must not show what the previous one left in the shared buffer.
 struct Case {unsigned offset,w,h,format;};const Case cases[]={{0x200000,64,64,0xa5},{0x220000,5,3,0xa1},{0x221000,8,8,0xa5},{0x222000,4,2,0xa4}};
 auto byte=[](const Case& c,unsigned i){return std::uint8_t(i*29+c.offset/0x1000*7+3);};
 std::vector<std::shared_ptr<NativeVulkan::SampledImage>> images;std::vector<std::vector<std::uint8_t>> want;const GuestBacking* scratch=nullptr;
 for(const auto& c:cases){const unsigned bpp=c.format==0xa5?4:c.format==0xa4?2:1,pitch=c.w*bpp;for(unsigned i=0;i<pitch*c.h;++i)s.memory.store(0xc0000000+c.offset+i,1,byte(c,i));
  select_texture(s,c.offset,c.w,c.h,c.format,pitch);auto t=session.texture_metadata(0);
  {auto copy=t;rsxdraw::materialize_texture(s,copy);auto reused=t;auto dirty=std::make_shared<GuestBacking>(0x20000,0xee);rsxdraw::materialize_texture(s,reused,dirty);
   CHECK(reused.untiled==dirty && *reused.untiled==*copy.untiled);const auto* p=static_cast<const rsxdraw::Texture&>(reused).levels[0].data;for(unsigned i=0;i<pitch*c.h;++i)CHECK(p[i]==byte(c,i));}
  // Plan bytes that no run covers read as zero, also in a buffer that held something else.
  {auto gap=t;gap.plan=std::make_shared<rsxdraw::TexturePlan>(*t.plan);gap.plan->bytes+=32;auto dirty=std::make_shared<GuestBacking>(0x20000,0xee);rsxdraw::materialize_texture(s,gap,dirty);
   CHECK(gap.untiled->size()==t.plan->bytes+32);for(unsigned i=0;i<32;++i)CHECK((*gap.untiled)[t.plan->bytes+i]==0);}
  CHECK(session.texture_image(t));const auto& entry=session.raw_textures.back();CHECK(entry.plan && entry.owners.empty() && entry.trusted);
  if(!scratch){scratch=session.upload_scratch.get();}CHECK(scratch && session.upload_scratch.get()==scratch && session.upload_scratch.use_count()==1);}
 // The device block: header words, then the exact raw bytes, then zeros to the word.
 {auto batch=vk.graphics_batch();std::vector<unsigned> head(2576+8+5,0);head[0]=0x81;head[1]=1;head[2]=head.size();head[5]=4;head[2065]=1;head[2064+31]=2576;head[3]=2584;
  const unsigned level[]={0,5,0,0,0,0x81,0,1,0,5,1,1};std::copy_n(level,12,head.begin()+2576);head[2584]=0;head[2585]=5;head[2586]=1;head[2587]=1;
  std::memset(static_cast<char*>(batch->map)+batch->used,0xcc,65536);const std::uint8_t raw[]={10,20,30,40,50};
  const auto before=batch->upload_bytes;vk.graphics_decode_texture(*batch,head,raw,5,20);CHECK(batch->upload_bytes-before==head.size()*4+8);
  bool found=false;const auto* map=static_cast<const std::uint8_t*>(batch->map);
  for(std::size_t at=0;at+head.size()*4+8<=batch->used && !found;at+=4)if(!std::memcmp(map+at,head.data(),28) && !std::memcmp(map+at+32,head.data()+8,head.size()*4-32)){
   const std::uint8_t tail[]={10,20,30,40,50,0,0,0};CHECK(!std::memcmp(map+at+head.size()*4,tail,8));found=true;}
  CHECK(found);head[2]=1;bool stopped=false;try{vk.graphics_decode_texture(*batch,head,raw,5,20);}catch(const std::runtime_error&){stopped=true;}CHECK(stopped);}
 s.rsx.graphics_session=nullptr;std::puts("PASS uploads");
}
static void texture_lookups(){
 PpuState s;setup_draw(s,8,8,32,false);texture_fp(s);s.memory.enable_concurrency();s.memory.enable_page_broker();NativeVulkan vk;
 rsxgraphics::Session session(vk,s);session.observe();s.rsx.graphics_session=&session;const auto* local=s.memory.regions[1].bytes->data();auto& R=s.rsx.registers;
 // More keys than memo slots: every lookup names the bytes of its own address, on any unit order.
 for(unsigned pass=0;pass<2;++pass)for(unsigned i=0;i<900;++i){const unsigned n=pass?(i*331)%900:i;select_texture(s,0x200000+n*64,1,1,0xa5,64);
  const auto t=session.texture_metadata(0);CHECK(t.plan->runs[0].data==local+0x200000+n*64 && t.levels[0].width==1);}
 auto pixel=[&](const rsxdraw::Texture& t){auto at=vk.graphics_transfer(*session.batch,session.texture_image(t),VK_IMAGE_ASPECT_COLOR_BIT,4);vk.graphics_finish(*session.batch);
  const auto* p=static_cast<const std::uint8_t*>(session.batch->map)+at;const unsigned v=(unsigned(p[3])<<24)|(unsigned(p[0])<<16)|(unsigned(p[1])<<8)|p[2];vk.graphics_reset(*session.batch);return v;};
 const unsigned A=0x60000,B=0x68000;s.memory.store(0xc0000000+A,4,0xff010203);s.memory.store(0xc0000000+B,4,0xff040506);
 auto meta=[&](unsigned offset,unsigned filter){select_texture(s,offset,8,8);R[0x1a14]=filter;return session.texture_metadata(0);};
 const auto near_a=meta(A,0x01010000),linear_a=meta(A,0x02020000),near_b=meta(B,0x01010000);
 CHECK(near_a.content && near_a.content!=linear_a.content && near_a.content!=near_b.content && linear_a.content!=near_b.content);
 CHECK(meta(B,0x01010000).content==near_b.content);
 const auto image_a=session.texture_image(near_a),image_l=session.texture_image(linear_a),image_b=session.texture_image(near_b);
 CHECK(image_a!=image_l && image_a!=image_b && image_l!=image_b);
 for(unsigned i=0;i<3;++i)CHECK(session.texture_image(near_a)==image_a && session.texture_image(linear_a)==image_l && session.texture_image(near_b)==image_b);
 CHECK(session.content_hits>=6);
 // The same content number after a guest write, a GPU invalidation and an eviction: always the current bytes.
 CHECK(pixel(near_a)==0xff010203);s.memory.store(0xc0000000+A,4,0xff0a0b0c);CHECK(pixel(near_a)==0xff0a0b0c && pixel(near_b)==0xff040506);
 session.texture_image(near_b);session.texture_image(near_a);session.erase_raw(0,nullptr);s.memory.store(0xc0000000+B,4,0xff112233);
 CHECK(pixel(near_a)==0xff0a0b0c && pixel(near_b)==0xff112233);
 auto edited=near_a;rsxdraw::materialize_texture(s,edited);CHECK(!edited.content);
 s.rsx.graphics_session=nullptr;std::puts("PASS texture lookups");
}
int main(){setenv("ANYPS3_RSX_BACKEND","gpu",1);try{registers();unions();refill();texture_guards();sample_grid_guard();merge_remainders();uploads();texture_lookups();}catch(const std::exception& e){std::printf("FAIL %s\n",e.what());return 1;}}
'''


class WorkerCosts(unittest.TestCase):
    def test_reused_state_matches_fresh_state(self):
        with tempfile.TemporaryDirectory() as directory:
            cpp = Path(directory) / 'costs.cpp'
            cpp.write_text(graphics_source().split('int main(int argc,char** argv)')[0] + MAIN)
            result = subprocess.run(['c++', '-std=c++17', '-O1', '-Wall', '-Wextra', '-Werror', '-Wno-unused-function', '-pthread', '-DANYPS3_VULKAN',
                                     '-DANYPS3_RSX_VK', str(cpp), *LIBRARIES, '-o', str(cpp.with_suffix(''))], capture_output=True, text=True, timeout=900)
            self.assertEqual(result.returncode, 0, result.stderr[-8000:])
            env = dict(os.environ, VK_DRIVER_FILES='/usr/share/vulkan/icd.d/lvp_icd.json', ANYPS3_VK_DEVICE='lavapipe', SDL_AUDIODRIVER='dummy', ANYPS3_AUDIO_SINK='null')
            result = subprocess.run([str(cpp.with_suffix(''))], capture_output=True, text=True, env=env, timeout=300)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr[-4000:])
            for name in ('unions', 'refill', 'texture guards', 'sample grid guard', 'merge remainders', 'uploads', 'texture lookups'):
                self.assertIn('PASS ' + name, result.stdout)


if __name__ == '__main__':
    unittest.main()
