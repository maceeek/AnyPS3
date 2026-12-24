"""Resident scaled depth and colour copies obey the guest memory and observer contract."""
import os
from pathlib import Path
import struct
import subprocess
import tempfile
import unittest
from tests.test_rsx_graphics import native_source
from tests.test_rsx_vk import LIBRARIES

MAIN = r'''
static unsigned depth_word(unsigned x,unsigned y,unsigned generation,unsigned visual=0){return (x*65539u+y*257u+generation*1234567u+visual*731u)&0xffffffu;}
static unsigned stencil_byte(unsigned x,unsigned y,unsigned generation,unsigned visual=0){return (x*29u+y*43u+generation*71u+visual*97u)&255u;}
static void owner_case(unsigned mode){
 setenv("ANYPS3_RENDER_SCALE","2",1);setenv("ANYPS3_RSX_GPU_SCALED_DEPTH","1",1);
 const bool concurrent=mode==2 || mode==10 || mode==12,linear=mode==1;
 PpuState s;auto& m=s.memory;auto& gpu=s.rsx;gpu.local_size=0x800000;
 m.map(0xc0100000,0x10000,6,nullptr,0);m.map(0xc0200000,0x10000,6,nullptr,0);
 std::vector<std::uint8_t> fill(0x10000,0xa5);m.transfer(0xc0200000,fill.data(),fill.size(),true);
 if(concurrent)m.enable_concurrency();
 if(mode==12)m.enable_page_broker();
 GuestMemory::RawPermit raw(m);
 unsigned callbacks=0;
 if(mode==8)m.host_access_observer=[&](const void*,std::uint64_t,bool){++callbacks;};
 auto& tile=gpu.tiles[0];if(!linear){tile.bound=true;tile.location=0;tile.offset=0x100000;tile.size=0x10000;tile.pitch=256;tile.bank=1;tile.compression=9;}
 gpu.renderer=std::make_unique<NativeVulkan>();auto& vk=*gpu.renderer;
 rsxgraphics::Session session(vk,s);session.observe();gpu.graphics_session=&session;
 if(concurrent){m.renderer_enabled=true;m.renderer_thread=std::this_thread::get_id();
  m.renderer_access=[&](const void* p,std::uint64_t n,bool write){if(m.observer_paused())return;
   GuestMemory::ObserverPause pause(m);
   if(m.host_access_observer && (m.host_access_observer.interested(p,n) || m.raw_cpu_dirty_interested(p,n,write)))m.host_access_observer.callback(p,n,write);};}
 auto from=rsxdraw::bind_target(s,0xfeed0000,0x100000,256,32,16);
 auto& original=session.bind(from,32,16,1,2,true);auto image=original.image;
 auto& R=gpu.registers;R[0xc184]=0xfeed0000;R[0xc198]=0x313371c3;R[0xc2fc]=1;R[0xc300]=3;R[0xc304]=3;
 R[0xc308]=R[0xc310]=0;R[0xc30c]=R[0xc314]=(8u<<16)|16;R[0xc318]=1966080;R[0xc31c]=2097152;
 R[0xc400]=(16u<<16)|32;R[0xc404]=(2u<<16)|256;R[0xc408]=0x100000;
 R[0x6188]=0xfeed0000;R[0x6300]=10;R[0x6304]=64u<<16;R[0x630c]=0x200000;
 rsxblit::Image input;input.context=0xfeed0000;input.offset=0x100000;input.pitch=256;input.bpp=4;input.width=32;input.height=16;
 auto output=input;output.offset=0x200000;output.pitch=64;output.width=16;output.height=8;
 for(unsigned generation=0;generation<2;++generation){
  for(unsigned pass=0;pass<2;++pass){const unsigned k=pass?2:1,w=32*k,h=16*k;
   std::vector<std::uint32_t> depth(w*h);std::vector<std::uint8_t> stencil(w*h);
   for(unsigned y=0;y<h;++y)for(unsigned x=0;x<w;++x){depth[y*w+x]=depth_word(x,y,generation,pass);stencil[y*w+x]=stencil_byte(x,y,generation,pass);}
   auto im=pass?image->visual:image;
   vk.graphics_transfer(*session.batch,im,VK_IMAGE_ASPECT_DEPTH_BIT,4,depth.data());
   vk.graphics_transfer(*session.batch,im,VK_IMAGE_ASPECT_STENCIL_BIT,1,stencil.data());
  }
  for(auto& surface:session.surfaces)if(surface.image==image)session.dirty_surface(surface);
  if(mode==3)for(auto& r:m.regions)if(r.base==0xc0100000)r.flags=4; // source read-only: must still succeed
  if(mode>=4){
   if(mode==4)for(auto& r:m.regions)if(r.base==0xc0200000)r.flags=4;
   if(mode==5)tile.bank^=1;
   if(mode==6)output.offset=input.offset;
   if(mode==7)input.context=0xfeed0001;
   if(mode==9)m.host_access_observer=[](const void*,std::uint64_t,bool){};
   std::shared_ptr<GuestMemory::CpuDirtyWatch> dirty;
   std::unique_ptr<GuestMemory::GpuPages> claim;
   std::optional<GuestMemory::RawYield> yield;
   if(mode==10)dirty=m.watch_cpu_dirty(m.range(0xc0200000,512,false));
   if(mode==11){GuestMemory::ObserverPause p(m);const auto r=m.range(0xc0200000,4,false);m.write_versions[reinterpret_cast<std::uintptr_t>(r.parts[0].data)/128]=0;}
   if(mode==12){yield.emplace(m);auto pin=m.regions[0].bytes;claim=std::make_unique<GuestMemory::GpuPages>(m,std::vector<GuestMemory::HostSpan>{{pin->data(),4096,pin}});}
   if(mode==13){m.regions[1].bytes=m.regions[0].bytes;m.mapping_changed();}
   const auto used=session.batch->used,count=session.surfaces.size(),download=session.batch->download_bytes;
   assert(!rsxblit::scaled_depth_gpu(s,input,output,1966080,2097152,false));
   assert(session.batch->used==used && session.surfaces.size()==count && session.batch->download_bytes==download);
   claim.reset();yield.reset();
   if(dirty)m.unwatch_cpu_dirty(dirty);
   if(mode==5)tile.bank^=1;
   // Prior external observers and reservation marks must remain visible on fallback.
   if(mode==8 || mode==11){rsxblit::scaled(s,0);
    assert(m.load(0xc0200000,4)==((depth_word(0,0,0)<<8)|stencil_byte(0,0,0)));
    if(mode==8)assert(callbacks>0);
    if(mode==11){GuestMemory::ObserverPause p(m);auto r=m.range(0xc0200000,4,false);
     // Architectural requirement: a token acquired before the write is invalidated.
     // The established CPU batching paths may mark a granule once per run.
     assert(m.write_versions[reinterpret_cast<std::uintptr_t>(r.parts[0].data)/128]>0);}
   }
   if(mode==4){bool fault=false;try{rsxblit::scaled(s,0);}catch(const std::runtime_error&){fault=true;}
    assert(fault && m.load(0xc0200000,4)==0xa5a5a5a5);}
   session.flush(false);gpu.graphics_session=nullptr;std::printf("PASS depth-owner decline mode=%u\n",mode);return;
  }
  const auto before=rsxgraphics::fallback_stats().paths["scaled_depth_gpu"],download=session.batch->download_bytes;
  rsxblit::scaled(s,0);
  assert(rsxgraphics::fallback_stats().paths["scaled_depth_gpu"]==before+1);
  assert(session.batch->download_bytes==download);
  auto dst=std::find_if(session.surfaces.begin(),session.surfaces.end(),[](const auto& surface){return surface.target.offset==0x200000;});
  assert(dst!=session.surfaces.end() && dst->dirty && dst->depth);
  const auto z=vk.graphics_transfer(*session.batch,dst->image->visual,VK_IMAGE_ASPECT_DEPTH_BIT,4);
  const auto st=vk.graphics_transfer(*session.batch,dst->image->visual,VK_IMAGE_ASPECT_STENCIL_BIT,1);
  vk.graphics_finish(*session.batch);
  const auto* bytes=static_cast<const std::uint8_t*>(session.batch->map);
  for(unsigned y=0;y<16;++y)for(unsigned x=0;x<32;++x){std::uint32_t d;std::memcpy(&d,bytes+z+(y*32+x)*4,4);
   assert((d&0xffffff)==depth_word(x*15/8,y*2,generation,1));assert(bytes[st+y*32+x]==stencil_byte(x*15/8,y*2,generation,1));}
  session.flush(false); // reset the batch; retain GPU ownership, no host pixel commit
 }
 // First CPU reader must get the last GPU copy, and padding stays untouched.
 for(unsigned y=0;y<8;++y)for(unsigned x=0;x<16;++x){const auto actual=m.load(0xc0200000+y*64+x*4,4);
  const auto expected=(depth_word(x*15/8,y*2,1)<<8)|stencil_byte(x*15/8,y*2,1);
  if(actual!=expected){std::fprintf(stderr,"mode=%u xy=%u,%u actual=%08llx expected=%08x\n",mode,x,y,(unsigned long long)actual,expected);throw std::runtime_error("CPU reader got stale depth bytes");}}
 assert(m.load(0xc0200200,4)==0xa5a5a5a5);
 // A later CPU write invalidates the image; it cannot be hidden by retained GPU bytes.
 m.store(0xc0200000,4,0x12345678);assert(m.load(0xc0200000,4)==0x12345678);
 session.flush(false);gpu.graphics_session=nullptr;std::printf("PASS depth-owner success mode=%u\n",mode);
}
// The same contract for a 32-bit colour source, which may be read as a rectangle. Guest words are A8R8G8B8, images hold R,G,B,A bytes.
static std::uint32_t colour_word(unsigned x,unsigned y,unsigned generation,unsigned visual=0){return x*2654435761u^y*40503u*65537u^generation*0x01234567u^visual*0x5a5a5a5au;}
static std::uint32_t image_word(std::uint32_t argb){return (argb>>16&255)|(argb&0xff00)|(argb&255)<<16|(argb&0xff000000u);}
enum ColourMode {whole_tiled,whole_linear,rectangle,older_layout,resident_target,concurrent_reader,colour_modes,outside=colour_modes,partial_source,wrong_bank};
static void colour_case(unsigned mode){
 setenv("ANYPS3_RENDER_SCALE","2",1);
 PpuState s;auto& m=s.memory;auto& gpu=s.rsx;gpu.local_size=0x800000;
 m.map(0xc0100000,0x10000,6,nullptr,0);m.map(0xc0200000,0x10000,6,nullptr,0);
 std::vector<std::uint8_t> fill(0x10000,0xa5);m.transfer(0xc0200000,fill.data(),fill.size(),true);m.transfer(0xc0100000,fill.data(),fill.size(),true);
 if(mode==concurrent_reader)m.enable_concurrency();
 GuestMemory::RawPermit raw(m);
 auto& tile=gpu.tiles[0];if(mode!=whole_linear){tile.bound=true;tile.location=0;tile.offset=0x100000;tile.size=0x10000;tile.pitch=256;tile.bank=1;tile.compression=0;}
 gpu.renderer=std::make_unique<NativeVulkan>();auto& vk=*gpu.renderer;
 rsxgraphics::Session session(vk,s);session.observe();gpu.graphics_session=&session;
 if(mode==concurrent_reader){m.renderer_enabled=true;m.renderer_thread=std::this_thread::get_id();
  m.renderer_access=[&](const void* p,std::uint64_t n,bool write){if(m.observer_paused())return;
   GuestMemory::ObserverPause pause(m);
   if(m.host_access_observer && (m.host_access_observer.interested(p,n) || m.raw_cpu_dirty_interested(p,n,write)))m.host_access_observer.callback(p,n,write);};}
 auto from=rsxdraw::bind_target(s,0xfeed0000,0x100000,256,32,16);
 if(mode==older_layout || mode==partial_source){   // a two-sample picture covers 64 pixels a row; the 32-pixel one below leaves its right half behind
  auto& old=session.bind(from,32,16,2,8,false);session.dirty_surface(old);}
 auto image=mode==partial_source?std::shared_ptr<NativeVulkan::GraphicsImage>():session.bind(from,32,16,1,8,false).image;
 if(mode==partial_source)session.bind(rsxdraw::bind_target(s,0xfeed0000,0x100000,256,16,16),16,16,1,8,false);
 if(mode==resident_target)session.bind(rsxdraw::bind_target(s,0xfeed0000,0x200000,64,16,8),16,8,1,8,false);
 const unsigned rx=mode==rectangle?3:mode==outside?8:0,ry=mode==rectangle?2:0,rw=mode==rectangle?24:32,rh=mode==rectangle?12:16,ow=16,oh=mode==rectangle?6:8;
 const unsigned dx=mode==rectangle?1572864:1966080,dy=2097152,xn=mode==rectangle?3:15,xd=mode==rectangle?2:8;
 const unsigned offset=0x100000+ry*256+rx*4;
 auto& R=gpu.registers;R[0xc184]=0xfeed0000;R[0xc198]=0x313371c3;R[0xc2fc]=1;R[0xc300]=3;R[0xc304]=3;
 R[0xc308]=R[0xc310]=0;R[0xc30c]=R[0xc314]=(oh<<16)|ow;R[0xc318]=dx;R[0xc31c]=dy;
 R[0xc400]=(rh<<16)|rw;R[0xc404]=(2u<<16)|256;R[0xc408]=offset;
 R[0x6188]=0xfeed0000;R[0x6300]=10;R[0x6304]=64u<<16;R[0x630c]=0x200000;
 auto& paths=rsxgraphics::fallback_stats().paths;const auto before=paths["scaled_colour_gpu"];
 for(unsigned generation=0;generation<2;++generation){
  if(image){for(unsigned pass=0;pass<2;++pass){const unsigned k=pass?2:1,w=32*k,h=16*k;std::vector<std::uint32_t> words(w*h);
    for(unsigned y=0;y<h;++y)for(unsigned x=0;x<w;++x)words[y*w+x]=image_word(colour_word(x,y,generation,pass));
    vk.graphics_transfer(*session.batch,pass?image->visual:image,VK_IMAGE_ASPECT_COLOR_BIT,4,words.data());}
   for(auto& surface:session.surfaces)if(surface.image==image)session.dirty_surface(surface);}
  if(mode==wrong_bank)tile.bank^=1;
  if(mode>=colour_modes){
   rsxblit::Image input;input.context=0xfeed0000;input.offset=offset;input.pitch=256;input.bpp=4;input.width=rw;input.height=rh;
   auto output=input;output.offset=0x200000;output.pitch=64;output.width=ow;output.height=oh;
   const auto used=session.batch->used,count=session.surfaces.size();
   assert(!rsxblit::scaled_depth_gpu(s,input,output,dx,dy,false));assert(session.batch->used==used && session.surfaces.size()==count);
   if(mode==wrong_bank)tile.bank^=1;
   if(mode==outside){   // columns past the picture come from guest memory: the ordinary path still delivers the exact bytes
    rsxblit::scaled(s,0);
    for(unsigned y=0;y<oh;++y)for(unsigned x=0;x<ow;++x){const unsigned sx=rx+std::min(x*xn/xd,rw-1);
     assert(m.load(0xc0200000+y*64+x*4,4)==(sx<32?colour_word(sx,y*2,generation):0xa5a5a5a5u));}}
   assert(paths["scaled_colour_gpu"]==before);session.flush(false);gpu.graphics_session=nullptr;std::printf("PASS colour-owner decline mode=%u\n",mode);return;
  }
  const auto download=session.batch->download_bytes;
  rsxblit::scaled(s,0);
  assert(paths["scaled_colour_gpu"]==before+generation+1 && session.batch->download_bytes==download);
  auto dst=std::find_if(session.surfaces.begin(),session.surfaces.end(),[](const auto& surface){return surface.target.offset==0x200000;});
  assert(dst!=session.surfaces.end() && dst->dirty && !dst->depth && dst->format==8);
  const auto at=vk.graphics_transfer(*session.batch,dst->image->visual,VK_IMAGE_ASPECT_COLOR_BIT,4);vk.graphics_finish(*session.batch);
  const auto* bytes=static_cast<const std::uint8_t*>(session.batch->map);
  for(unsigned y=0;y<oh*2;++y)for(unsigned x=0;x<ow*2;++x){std::uint32_t v;std::memcpy(&v,bytes+at+(y*ow*2+x)*4,4);
   assert(v==image_word(colour_word(rx*2+x*xn/xd,ry*2+y*2,generation,1)));}
  session.flush(false);
 }
 for(unsigned y=0;y<oh;++y)for(unsigned x=0;x<ow;++x)assert(m.load(0xc0200000+y*64+x*4,4)==colour_word(rx+x*xn/xd,ry+y*2,1));
 assert(m.load(0xc0200000+oh*64,4)==0xa5a5a5a5);
 // The source stays readable, and what the older layout still owns is untouched.
 if(mode==older_layout){const auto t=rsxdraw::bind_target(s,0xfeed0000,0x100000,256,64,16);
  for(unsigned x=0;x<64;x+=9)assert(m.load(0xc0100000+t.address(x,5),4)==(x<32?colour_word(x,5,1):0xa5a5a5a5u));}
 m.store(0xc0200000,4,0x12345678);assert(m.load(0xc0200000,4)==0x12345678);
 session.flush(false);gpu.graphics_session=nullptr;std::printf("PASS colour-owner success mode=%u\n",mode);
}
// NV3089 bilinear interpolation as an exact fraction: every tap weighted by its overlap, rounded half up. `texel` gives stored words.
template<class Texel> static std::uint32_t bilinear(unsigned x,unsigned y,unsigned step,unsigned w,unsigned h,Texel texel){
 const unsigned __int128 one=1u<<20;const unsigned __int128 px=static_cast<unsigned __int128>(x)*step,py=static_cast<unsigned __int128>(y)*step;
 std::uint32_t out=0;
 for(unsigned c=0;c<4;++c){unsigned __int128 sum=0;
  for(unsigned ty=0;ty<2;++ty)for(unsigned tx=0;tx<2;++tx){
   const auto ix=std::min<unsigned>(unsigned(px/one)+tx,w-1),iy=std::min<unsigned>(unsigned(py/one)+ty,h-1);
   const auto wx=tx?px%one:one-px%one,wy=ty?py%one:one-py%one;sum+=wx*wy*(texel(ix,iy)>>(8*c)&255);}
  out|=unsigned((2*sum+one*one)/(2*one*one))<<(8*c);}
 return out;
}
// The level's sections: a filtered rectangle of the tiled picture goes to one linear buffer whose width changes between effects.
static void filtered_case(){
 setenv("ANYPS3_RENDER_SCALE","2",1);
 PpuState s;auto& m=s.memory;auto& gpu=s.rsx;gpu.local_size=0x800000;
 m.map(0xc0100000,0x10000,6,nullptr,0);m.map(0xc0200000,0x10000,6,nullptr,0);
 std::vector<std::uint8_t> fill(0x10000,0xa5);m.transfer(0xc0200000,fill.data(),fill.size(),true);m.transfer(0xc0100000,fill.data(),fill.size(),true);
 GuestMemory::RawPermit raw(m);
 auto& tile=gpu.tiles[0];tile.bound=true;tile.location=0;tile.offset=0x100000;tile.size=0x10000;tile.pitch=256;tile.bank=1;tile.compression=0;
 gpu.renderer=std::make_unique<NativeVulkan>();auto& vk=*gpu.renderer;
 rsxgraphics::Session session(vk,s);session.observe();gpu.graphics_session=&session;
 auto image=session.bind(rsxdraw::bind_target(s,0xfeed0000,0x100000,256,32,16),32,16,1,8,false).image;
 auto& paths=rsxgraphics::fallback_stats().paths;const auto before=paths["scaled_colour_gpu"];
 std::vector<std::uint32_t> memory(256,0xa5a5a5a5u);unsigned copies=0;
 struct Section {unsigned rx,rw,step;};
 for(const Section& section:{Section{5,24,2097151},Section{5,24,2097151},Section{9,16,2097151},Section{2,28,1572864},Section{9,16,1048577}}){
  const unsigned generation=copies,rh=16,ow=section.rw/2,oh=8,step=section.step;
  for(unsigned pass=0;pass<2;++pass){const unsigned k=pass?2:1,w=32*k,h=16*k;std::vector<std::uint32_t> words(w*h);
   for(unsigned y=0;y<h;++y)for(unsigned x=0;x<w;++x)words[y*w+x]=image_word(colour_word(x,y,generation,pass));
   vk.graphics_transfer(*session.batch,pass?image->visual:image,VK_IMAGE_ASPECT_COLOR_BIT,4,words.data());}
  for(auto& surface:session.surfaces)if(surface.image==image)session.dirty_surface(surface);
  auto& R=gpu.registers;R[0xc184]=0xfeed0000;R[0xc198]=0x313371c3;R[0xc2fc]=1;R[0xc300]=3;R[0xc304]=3;
  R[0xc308]=R[0xc310]=0;R[0xc30c]=R[0xc314]=(oh<<16)|ow;R[0xc318]=R[0xc31c]=step;
  R[0xc400]=(rh<<16)|section.rw;R[0xc404]=(1u<<24)|(2u<<16)|256;R[0xc408]=0x100000+section.rx*4;
  R[0x6188]=0xfeed0000;R[0x6300]=10;R[0x6304]=(ow*4)<<16;R[0x630c]=0x200000;
  rsxblit::scaled(s,0);++copies;assert(paths["scaled_colour_gpu"]==before+copies);
  unsigned owners=0;const rsxgraphics::Surface* dst=nullptr;for(const auto& surface:session.surfaces)if(surface.target.offset==0x200000){++owners;dst=&surface;}
  assert(owners==1 && dst->dirty && dst->width==ow && dst->height==oh);
  const auto at=vk.graphics_transfer(*session.batch,dst->image->visual,VK_IMAGE_ASPECT_COLOR_BIT,4);vk.graphics_finish(*session.batch);
  const auto* bytes=static_cast<const std::uint8_t*>(session.batch->map);
  for(unsigned y=0;y<oh*2;++y)for(unsigned x=0;x<ow*2;++x){std::uint32_t v;std::memcpy(&v,bytes+at+(y*ow*2+x)*4,4);
   assert(v==bilinear(x,y,step,section.rw*2,rh*2,[&](unsigned tx,unsigned ty){return image_word(colour_word(section.rx*2+tx,ty,generation,1));}));}
  vk.graphics_reset(*session.batch);   // no session flush: the section stays dirty until the next layout releases it
  for(unsigned y=0;y<oh;++y)for(unsigned x=0;x<ow;++x)memory[y*ow+x]=bilinear(x,y,step,section.rw,rh,[&](unsigned tx,unsigned ty){return colour_word(section.rx+tx,ty,generation);});
 }
 // The last, narrower section covers only the first words: what older and wider ones left behind them reached guest memory.
 for(unsigned i=0;i<memory.size();++i)assert(m.load(0xc0200000+i*4,4)==memory[i]);
 session.flush(false);gpu.graphics_session=nullptr;std::printf("PASS filtered-owner copies=%u\n",copies);
}
// ANYPS3_FRAME_DEPTH reads every resident depth surface, newest first, and changes neither its ownership nor guest memory.
static void capture_case(){
 setenv("ANYPS3_RENDER_SCALE","2",1);
 PpuState s;auto& m=s.memory;auto& gpu=s.rsx;gpu.local_size=0x800000;m.map(0xc0100000,0x20000,6,nullptr,0);
 std::vector<std::uint8_t> fill(0x20000,0xa5);m.transfer(0xc0100000,fill.data(),fill.size(),true);
 GuestMemory::RawPermit raw(m);assert(rsx_graphics_depth(s).empty());
 gpu.renderer=std::make_unique<NativeVulkan>();auto& vk=*gpu.renderer;
 rsxgraphics::Session session(vk,s);session.observe();gpu.graphics_session=&session;
 auto put=[&](unsigned offset,unsigned w,unsigned h,unsigned samples,unsigned generation){
  const unsigned pitch=w*4*(samples>1?2:1);auto image=session.bind(rsxdraw::bind_target(s,0xfeed0000,offset,pitch,w*(samples>1?2:1),h*(samples==4?2:1)),w,h,samples,2,true).image;
  std::vector<std::uint32_t> words(w*h*samples);for(unsigned i=0;i<words.size();++i)words[i]=depth_word(i,offset>>16,generation);
  vk.graphics_transfer(*session.batch,image,VK_IMAGE_ASPECT_DEPTH_BIT,4,words.data());
  for(auto& surface:session.surfaces)if(surface.image==image)session.dirty_surface(surface);};
 put(0x100000,32,16,1,3);put(0x110000,16,8,4,5);
 (void)session.bind(rsxdraw::bind_target(s,0xfeed0000,0x118000,64,16,8),16,8,1,8,false);   // a colour surface is no depth source
 for(unsigned round=0;round<2;++round){const auto depths=rsx_graphics_depth(s);assert(depths.size()==2);
  const unsigned w[2]={16,32},h[2]={8,16},n[2]={4,1},at[2]={0x110000,0x100000},generation[2]={5,3};
  for(unsigned k=0;k<2;++k){const auto& d=depths[k];assert(d.age==k && d.width==w[k] && d.height==h[k] && d.samples==n[k] && d.bits==24 && d.offset==at[k]);
   assert(d.data.size()==std::size_t(w[k])*h[k]*n[k]*4);
   for(unsigned i=0;i<d.data.size()/4;++i){std::uint32_t v;std::memcpy(&v,d.data.data()+i*4,4);assert((v&0xffffff)==depth_word(i,at[k]>>16,generation[k]));}}
  unsigned dirty=0;for(const auto& surface:session.surfaces)dirty+=surface.depth && surface.dirty;assert(dirty==2);}
 const auto path=std::filesystem::path(std::getenv("DEPTH_FILE"));const auto depth=rsx_graphics_depth(s)[1];rsx_depth_write(path,depth);
 bool refused=false;try{rsx_depth_write(path,depth);}catch(const std::exception&){refused=true;}assert(refused);
 session.flush(true);assert(m.load(0xc0100000,4)>>8==depth_word(0,0x10,3));
 gpu.graphics_session=nullptr;std::printf("PASS depth capture\n");
}
int main(){try{setvbuf(stdout,nullptr,_IONBF,0);setenv("ANYPS3_RSX_FALLBACK_STATS","1",1);
 capture_case();
 filtered_case();
 for(unsigned mode=0;mode<14;++mode)owner_case(mode);
 for(unsigned mode=0;mode<=wrong_bank;++mode)colour_case(mode);
 }catch(const std::exception& e){std::fprintf(stderr,"DEPTH OWNER STOP %s\n",e.what());return 1;}}
'''


class DepthOwnerTests(unittest.TestCase):
    def test_guest_memory_ownership(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'test.cpp').write_text(native_source().split('int main(int argc,char** argv)')[0] + MAIN)
            build = subprocess.run(['c++', '-std=c++17', '-O1', '-Wall', '-Wextra', '-Werror',
                                    '-Wno-unused-function', '-pthread', '-DANYPS3_VULKAN', '-DANYPS3_RSX_VK',
                                    str(root / 'test.cpp'), *LIBRARIES, '-o', str(root / 'test')],
                                   capture_output=True, text=True, timeout=600)
            self.assertEqual(build.returncode, 0, build.stderr)
            env = dict(os.environ, SDL_AUDIODRIVER='dummy', ANYPS3_AUDIO_SINK='null', LP_NUM_THREADS='4',
                       VK_INSTANCE_LAYERS='VK_LAYER_KHRONOS_validation', VK_LAYER_VALIDATE_SYNC='1')
            env.pop('ANYPS3_AUDIO_AUDIBLE', None)
            env['DEPTH_FILE'] = str(root / 'depth.bin')
            result = subprocess.run([str(root / 'test')], capture_output=True, text=True, env=env, timeout=300)
            output = result.stdout + result.stderr
            self.assertEqual(result.returncode, 0, output)
            self.assertNotIn('Validation Error', output)
            self.assertNotIn('Validation Warning', output)
            self.assertEqual(result.stdout.count('PASS depth capture'), 1, output)
            data = (root / 'depth.bin').read_bytes()
            self.assertEqual(data[:8], b'APS3DEP1')
            self.assertEqual(struct.unpack('<6I', data[8:32]), (32, 16, 1, 24, 0x100000, 1))
            self.assertEqual([v & 0xffffff for v in struct.unpack('<512I', data[32:])], [(i * 65539 + 16 * 257 + 3 * 1234567) & 0xffffff for i in range(512)])
            self.assertEqual(result.stdout.count('PASS depth-owner'), 14, output)
            self.assertEqual(result.stdout.count('PASS colour-owner success'), 6, output)
            self.assertEqual(result.stdout.count('PASS colour-owner decline'), 3, output)
            self.assertEqual(result.stdout.count('PASS filtered-owner copies=5'), 1, output)
            print(result.stdout, flush=True)
