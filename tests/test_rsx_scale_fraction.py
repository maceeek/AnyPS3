"""ANYPS3_RENDER_SCALE=1.5 (1280x720 -> 1920x1080): visual companions that are not a whole number of times larger than the guest's images.

The expectation of every case comes from exact rational pixel positions: companion pixel X of an axis with V pixels over N guest texels has
its centre at (2X+1)*N/(2V) guest texels, so it shows guest texel ((2X+1)*N)/(2V). Every third centre of an exact 3/2 axis lies on a texel
boundary and belongs to the texel it begins. Odd guest sizes (the game's bloom chain ends in some) are rounded up.
"""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from tests.test_rsx_graphics import native_source
from tests.test_rsx_recorder import MAIN as RECORDER_MAIN
from tests.test_rsx_vk import LIBRARIES

MAIN = r'''
static unsigned size_of(unsigned n){return n%2?(3*n+1)/2:3*n/2;}
static unsigned cell(unsigned X,unsigned V,unsigned N){return unsigned((2ull*X+1)*N/(2ull*V));}
static bool tie(unsigned X,unsigned V,unsigned N){return (2ull*X+1)*N%(2ull*V)==0;}
[[noreturn]] static void stop(const std::string& s){throw std::runtime_error(s);}
static const std::string SAMPLE_FS="#version 450\nlayout(binding=17) uniform sampler2DArray src_;layout(location=0) out vec4 c;void main(){c=texelFetch(src_,ivec3(ivec2(gl_FragCoord.xy),0),0);}";
static void values(){
 for(const char* bad:{"0","5","1.25","1.50","2.0","1.5 ","","15","-1"}){setenv("ANYPS3_RENDER_SCALE",bad,1);bool threw=false;
  try{NativeVulkan vk;}catch(const std::runtime_error& e){threw=std::string(e.what()).find("ANYPS3_RENDER_SCALE")!=std::string::npos;}
  if(!threw)stop(std::string("accepted scale ")+bad);}
 setenv("ANYPS3_RENDER_SCALE","1.5",1);NativeVulkan vk;auto b=vk.graphics_batch();
 const unsigned sizes[][4]={{1280,720,1920,1080},{960,704,1440,1056},{480,352,720,528},{15,11,23,17},{1,1,2,2}};
 for(const auto& s:sizes){auto i=vk.graphics_image(*b,VK_FORMAT_R8G8B8A8_UNORM,s[0],s[1],1);assert(i->visual && i->visual->width==s[2] && i->visual->height==s[3]);}
 vk.graphics_finish(*b);std::puts("PASS fraction values and sizes");
}
// Texels uploaded by the guest come back unchanged from the companion alone.
static void restore(unsigned w,unsigned h,unsigned samples){
 NativeVulkan vk;auto batch=vk.graphics_batch(32*1024*1024);auto& b=*batch;std::uint32_t r=w*31+h;
 std::vector<std::uint32_t> color(w*h*samples),depth(w*h*samples);std::vector<std::uint8_t> stencil(w*h*samples);
 for(auto& v:color)v=lcg(r)|(lcg(r)<<16);
 for(auto& v:depth)v=(lcg(r)|(lcg(r)<<16))&0xffffff;
 for(auto& v:stencil)v=lcg(r);
 auto a=vk.graphics_image(b,VK_FORMAT_R8G8B8A8_UNORM,w,h,samples),c=vk.graphics_image(b,VK_FORMAT_R8G8B8A8_UNORM,w,h,samples);
 auto z=vk.graphics_image(b,VK_FORMAT_D24_UNORM_S8_UINT,w,h,samples,true),y=vk.graphics_image(b,VK_FORMAT_D24_UNORM_S8_UINT,w,h,samples,true);
 vk.graphics_transfer(b,a,VK_IMAGE_ASPECT_COLOR_BIT,4,color.data());vk.graphics_transfer(b,z,VK_IMAGE_ASPECT_DEPTH_BIT,4,depth.data());vk.graphics_transfer(b,z,VK_IMAGE_ASPECT_STENCIL_BIT,1,stencil.data());
 a->native_stale=z->native_stale=true;vk.graphics_copy(b,a,c);vk.graphics_copy(b,z,y);assert(c->native_stale && y->native_stale);   // the copies' native images were never written
 const auto pc=vk.graphics_transfer(b,c,VK_IMAGE_ASPECT_COLOR_BIT,4),pd=vk.graphics_transfer(b,y,VK_IMAGE_ASPECT_DEPTH_BIT,4),ps=vk.graphics_transfer(b,y,VK_IMAGE_ASPECT_STENCIL_BIT,1);
 vk.graphics_finish(b);const auto* m=static_cast<const std::uint8_t*>(b.map);
 for(std::size_t i=0;i<color.size();++i){std::uint32_t v,d;std::memcpy(&v,m+pc+i*4,4);std::memcpy(&d,m+pd+i*4,4);
  // lavapipe converts unorm24 depth through a rounded float in every blit (one unit each, at whole scales as well); NVIDIA is exact.
  const long off=std::labs(long(d&0xffffff)-long(depth[i]));if(v!=color[i] || off>(std::string(std::getenv("ANYPS3_VK_DEVICE"))=="lavapipe"?2:0) || m[ps+i]!=stencil[i]){std::fprintf(stderr,"color %08x want %08x depth %06x want %06x stencil %02x want %02x\n",v,color[i],d&0xffffff,depth[i],m[ps+i],stencil[i]);stop("restore "+std::to_string(w)+"x"+std::to_string(h)+" texel "+std::to_string(i));}}
 std::printf("PASS fraction restore %ux%u samples=%u\n",w,h,samples);
}
// Random draws, clears, copies and unscaled draws against a model of guest texels; occlusion counts from the covered companion pixels.
static void random_model(const char* recorder,unsigned w,unsigned h,unsigned samples){
 Gpu g(recorder,16*1024*1024);g.s.width=w;g.s.height=h;g.s.samples=samples;g.s.ms_ok=samples==2;const unsigned vw=size_of(w),vh=size_of(h);
 for(auto& i:g.image){i=g.vk.graphics_image(*g.b,g.s.color,w,h,samples);assert(i->visual->width==vw && i->visual->height==vh);}
 std::array<std::vector<std::uint32_t>,2> model{std::vector<std::uint32_t>(w*h),std::vector<std::uint32_t>(w*h)};
 // The values each companion pixel may have. More than one only where a rebuild from native texels (a nearest blit of the whole image) has
 // the pixel centre exactly on a texel boundary: which neighbour the blit takes there is the device's choice.
 std::array<std::vector<std::vector<std::uint32_t>>,2> fine;for(auto& f:fine)f.assign(std::size_t(vw)*vh,{0});
 auto fill=[&](unsigned t,unsigned x0,unsigned y0,unsigned x1,unsigned y1,std::uint32_t color){for(unsigned Y=0;Y<vh;++Y)for(unsigned X=0;X<vw;++X){const unsigned x=cell(X,vw,w),y=cell(Y,vh,h);if(x>=x0 && x<x1 && y>=y0 && y<y1)fine[t][Y*vw+X]={color};}};
 auto rebuild=[&](unsigned t){for(unsigned Y=0;Y<vh;++Y)for(unsigned X=0;X<vw;++X){const unsigned x=cell(X,vw,w),y=cell(Y,vh,h);auto& v=fine[t][Y*vw+X];v.clear();
  for(unsigned dy=0;dy<=unsigned(tie(Y,vh,h) && y);++dy)for(unsigned dx=0;dx<=unsigned(tie(X,vw,w) && x);++dx)v.push_back(model[t][(y-dy)*w+x-dx]);}};
 g.clear(0,0);g.clear(1,0);std::uint32_t r=w*7+samples;unsigned unscaled=0;std::uint64_t passed=0;
 for(unsigned round=0;round<10;++round){passed=0;
  for(unsigned n=0;n<40;++n){const unsigned kind=lcg(r)%100,t=lcg(r)%2;const std::uint32_t color=lcg(r)|(lcg(r)<<16);
   if(kind<70){unsigned x0=lcg(r)%w,x1=lcg(r)%w,y0=lcg(r)%h,y1=lcg(r)%h;if(x0>x1)std::swap(x0,x1);if(y0>y1)std::swap(y0,y1);++x1;++y1;
    g.s.visibility=kind<20;g.s.scale_visual=kind<62;if(!g.s.scale_visual)g.s.visibility=false;
    g.draw(t,x0,y0,x1,y1,color);unscaled+=!g.s.scale_visual;
    if(g.s.visibility){std::uint64_t across=0,down=0;for(unsigned X=0;X<vw;++X)across+=cell(X,vw,w)>=x0 && cell(X,vw,w)<x1;for(unsigned Y=0;Y<vh;++Y)down+=cell(Y,vh,h)>=y0 && cell(Y,vh,h)<y1;
     const auto pixels=across*down;assert(pixels);
     // One query per plane, or one for both samples of a 2x MSAA pass.
     const bool ms=std::getenv("ANYPS3_RENDER_SCALE_MSAA") && samples==2;passed+=ms?0:(pixels*4+8)/9*samples;}
    for(unsigned y=y0;y<y1;++y)for(unsigned x=x0;x<x1;++x)model[t][y*w+x]=color;
    if(g.s.scale_visual)fill(t,x0,y0,x1,y1,color);else rebuild(t);}
   else if(kind<82){g.clear(t,color);std::fill(model[t].begin(),model[t].end(),color);fill(t,0,0,w,h,color);}
   else{g.vk.graphics_copy(*g.b,g.image[t],g.image[1-t]);model[1-t]=model[t];fine[1-t]=fine[t];}}
  std::uint64_t at[2][2];
  for(unsigned t=0;t<2;++t){at[t][1]=g.vk.graphics_transfer(*g.b,g.image[t]->visual,VK_IMAGE_ASPECT_COLOR_BIT,4);at[t][0]=g.vk.graphics_transfer(*g.b,g.image[t],VK_IMAGE_ASPECT_COLOR_BIT,4);}
  g.vk.graphics_finish(*g.b);
  for(unsigned t=0;t<2;++t)for(unsigned p=0;p<samples;++p){const auto* low=reinterpret_cast<const std::uint32_t*>(static_cast<const char*>(g.b->map)+at[t][0]);const auto* high=reinterpret_cast<const std::uint32_t*>(static_cast<const char*>(g.b->map)+at[t][1]);
   for(unsigned y=0;y<h;++y)for(unsigned x=0;x<w;++x)if(low[(p*h+y)*w+x]!=model[t][y*w+x])stop("native texel "+std::to_string(x)+","+std::to_string(y)+" plane "+std::to_string(p));
   for(unsigned Y=0;Y<vh;++Y)for(unsigned X=0;X<vw;++X){const auto got=high[(p*vh+Y)*vw+X];const auto& want=fine[t][Y*vw+X];
    if(std::find(want.begin(),want.end(),got)==want.end())stop("companion pixel "+std::to_string(X)+","+std::to_string(Y)+" plane "+std::to_string(p)+" of "+std::to_string(w)+"x"+std::to_string(h));}}
  std::uint64_t total=0;for(auto v:g.b->visibility)total+=v;
  if(passed && total!=passed)stop("occlusion "+std::to_string(total)+" expected "+std::to_string(passed));
  g.vk.graphics_reset(*g.b);}
 assert(unscaled && g.vk.graphics_native_syncs);if(std::getenv("ANYPS3_RENDER_SCALE_MSAA") && samples==2)assert(g.vk.graphics_ms_draws.load()>100);
 std::printf("PASS fraction model recorder=%s %ux%u samples=%u\n",recorder,w,h,samples);
}
// The same at the largest error SPIR-V allows a division (2.5 ULP to either side), which the devices here do not show.
static void worst_division(){
 for(unsigned n:{8u,15u,16u,45u,352u,480u,703u,704u,720u,959u,960u,1280u})for(unsigned X=0;X<size_of(n);++X)for(double e:{-2.5,0.,2.5}){
  const double q=(X+.5)/double(NativeVulkan::graphics_raster_ratio(size_of(n),n))*(1+e*0x1p-23);if(unsigned(q)!=cell(X,size_of(n),n))stop("division error moves pixel "+std::to_string(X)+" of "+std::to_string(n));}
 for(unsigned k=1;k<5;++k)assert(NativeVulkan::graphics_raster_ratio(1280*k,1280)==float(k));
 std::puts("PASS fraction worst division");
}
// The guest pixel a shader derives from gl_FragCoord/raster_scale_ (window clips, stipple, WPOS) at every companion pixel.
static void guest_pixel(unsigned w,unsigned h){
 NativeVulkan vk;auto batch=vk.graphics_batch(64*1024*1024);auto& b=*batch;NativeVulkan::GraphicsState s{};s.width=w;s.height=h;s.colors=1;s.color=VK_FORMAT_R32G32B32A32_SFLOAT;s.scale_visual=true;s.scissor={{0,0},{w,h}};s.blend[0].colorWriteMask=15;
 auto image=vk.graphics_image(b,s.color,w,h,1);std::array<std::shared_ptr<NativeVulkan::GraphicsImage>,4> images{image};std::vector<unsigned> data(16,0);
 const std::array<std::array<float,2>,4> positions{{{.5f,.5f},{.5f,.5f},{.5f,.5f},{.5f,.5f}}};
 vk.graphics_draw(b,s,images,{},"#version 450\nvoid main(){vec2 p=vec2((gl_VertexIndex<<1)&2,gl_VertexIndex&2);gl_Position=vec4(p*2-1,0,1);}",
  "#version 450\nlayout(push_constant) uniform P{layout(offset=56) vec2 raster_scale_;};layout(location=0) out vec4 c;void main(){vec2 g=gl_FragCoord.xy/raster_scale_;c=vec4(vec2(uvec2(g)),g);}",data,3,positions);
 const auto at=vk.graphics_transfer(b,image->visual,VK_IMAGE_ASPECT_COLOR_BIT,16);vk.graphics_finish(b);const auto* f=reinterpret_cast<const float*>(static_cast<const char*>(b.map)+at);const unsigned vw=size_of(w),vh=size_of(h);
 for(unsigned Y=0;Y<vh;++Y)for(unsigned X=0;X<vw;++X){const auto* p=f+(Y*vw+X)*4;
  if(p[0]!=cell(X,vw,w) || p[1]!=cell(Y,vh,h) || std::abs(p[2]-(X+.5)*w/vw)>.004 || std::abs(p[3]-(Y+.5)*h/vh)>.004)stop("guest pixel of "+std::to_string(X)+","+std::to_string(Y)+" is "+std::to_string(p[0])+","+std::to_string(p[1]));}
 std::printf("PASS fraction guest pixel %ux%u\n",w,h);
}
struct Scene {PpuState s;rsxgraphics::Session* session=nullptr;std::unique_ptr<rsxgraphics::Session> own;
 Scene(){setup_draw(s,8,8,256,false);auto& tile=s.rsx.tiles[0];tile.bound=true;tile.location=0;tile.offset=0x100000;tile.size=0x10000;tile.pitch=256;
  s.rsx.renderer=std::make_unique<NativeVulkan>();own=std::make_unique<rsxgraphics::Session>(*s.rsx.renderer,s);session=own.get();session->observe();s.rsx.graphics_session=session;}
 ~Scene(){s.rsx.graphics_session=nullptr;}
 void texture(unsigned offset,unsigned width,unsigned height,unsigned pitch){auto& r=s.rsx.registers;r[0x1a00]=offset;r[0x1a04]=0x0001a529;r[0x1a08]=0x00030303;r[0x1a0c]=0x80000000;r[0x1a10]=0xaae4;r[0x1a14]=0x01010000;r[0x1a18]=(width<<16)|height;r[0x1840]=pitch;}};
// Every companion pixel carries its own position: red x, green y, blue plane.
static std::vector<std::uint8_t> positions_of(unsigned vw,unsigned vh,unsigned samples){std::vector<std::uint8_t> v(vw*vh*samples*4);
 for(unsigned p=0;p<samples;++p)for(unsigned y=0;y<vh;++y)for(unsigned x=0;x<vw;++x){auto* t=v.data()+((p*vh+y)*vw+x)*4;t[0]=x;t[1]=y;t[2]=80+p;t[3]=254;}
 return v;}
static void texture_views(){
 {Scene g;auto& vk=*g.s.rsx.renderer;auto& session=*g.session;   // 2-sample 8x8 surface read as 16x8, reduced to one sample and back
  auto wide=rsxdraw::bind_target(g.s,0xfeed0000,0x100000,256,16,8),narrow=rsxdraw::bind_target(g.s,0xfeed0000,0x100000,256,8,8);
  auto& src=session.bind(wide,8,8,2,8,false);auto original=src.image;const auto visual=positions_of(12,12,2);std::vector<std::uint8_t> native(8*8*2*4,7);
  vk.graphics_transfer(*session.batch,original,VK_IMAGE_ASPECT_COLOR_BIT,4,native.data());vk.graphics_transfer(*session.batch,original->visual,VK_IMAGE_ASPECT_COLOR_BIT,4,visual.data());session.dirty_surface(src);
  g.texture(0x100000,16,8,256);auto converted=session.texture_metadata(0).resident_image;assert(converted && converted->visual && converted->visual->width==24 && converted->visual->height==12);
  const bool fast=converted->visual->format==VK_FORMAT_R8G8B8A8_UNORM;const auto rtt=vk.graphics_transfer(*session.batch,converted->visual,VK_IMAGE_ASPECT_COLOR_BIT,fast?4:16);
  (void)session.bind(narrow,8,8,1,8,false);auto back=session.bind(wide,8,8,2,8,false).image;const auto high=vk.graphics_transfer(*session.batch,back->visual,VK_IMAGE_ASPECT_COLOR_BIT,4);
  vk.graphics_finish(*session.batch);const auto* m=static_cast<const std::uint8_t*>(session.batch->map);
  for(unsigned y=0;y<12;++y)for(unsigned x=0;x<24;++x){const auto* want=visual.data()+(((x%2)*12+y)*12+x/2)*4;
   for(unsigned c=0;c<4;++c){const int got=fast?m[rtt+(y*24+x)*4+c]:int(std::lround(reinterpret_cast<const float*>(m+rtt)[(y*24+x)*4+c]*255));if(got!=want[c])stop("sample view "+std::to_string(x)+","+std::to_string(y)+" channel "+std::to_string(c));}}
  for(std::size_t i=0;i<visual.size();++i)if(m[high+i]!=visual[i])stop("sample round trip byte "+std::to_string(i));}
 for(unsigned ox=0;ox<4;++ox)for(unsigned oy=0;oy<3;++oy){if(!ox && !oy)continue;   // a view inside a surface; odd origins start between two companion pixels
  Scene g;auto& vk=*g.s.rsx.renderer;auto& session=*g.session;auto target=rsxdraw::bind_target(g.s,0xfeed0000,0x100000,256,32,16);
  auto& src=session.bind(target,32,16,1,8,false);const auto visual=positions_of(48,24,1);vk.graphics_transfer(*session.batch,src.image->visual,VK_IMAGE_ASPECT_COLOR_BIT,4,visual.data());session.dirty_surface(src);
  g.texture(0x100000+oy*256+ox*4,16,8,256);auto view=session.texture_metadata(0).resident_image;assert(view && view->visual && view->visual->width==24 && view->visual->height==12);
  const bool fast=view->visual->format==VK_FORMAT_R8G8B8A8_UNORM;const auto at=vk.graphics_transfer(*session.batch,view->visual,VK_IMAGE_ASPECT_COLOR_BIT,fast?4:16);vk.graphics_finish(*session.batch);const auto* m=static_cast<const std::uint8_t*>(session.batch->map);
  for(unsigned y=0;y<12;++y)for(unsigned x=0;x<24;++x){const unsigned want[2]={(2*x+1+3*ox)/2,(2*y+1+3*oy)/2};   // floor(x+1/2+3/2*ox)
   for(unsigned c=0;c<2;++c){const int got=fast?m[at+(y*24+x)*4+c]:int(std::lround(reinterpret_cast<const float*>(m+at)[(y*24+x)*4+c]*255));if(got!=int(want[c]))stop("view origin "+std::to_string(ox)+","+std::to_string(oy)+" pixel "+std::to_string(x)+","+std::to_string(y)+" got "+std::to_string(got)+" want "+std::to_string(want[c]));}}}
 std::puts("PASS fraction texture views");
}
struct Layout {unsigned offset,pitch,width,height,samples;};
// An alias transition: every destination pixel over guest bytes of the old surface must show an old companion pixel of the same plane at most
// one pixel from the exact position (none if both start at an even texel), everything else the native reconstruction.
static void history(const char* name,Layout a,Layout c,double tolerance){
 PpuState s;setup_draw(s,8,8,64,false);auto& gpu=s.rsx;gpu.renderer=std::make_unique<NativeVulkan>();auto& vk=*gpu.renderer;rsxgraphics::Session session(vk,s);session.observe();gpu.graphics_session=&session;
 const unsigned nx=a.samples>1?2:1,ny=a.samples==4?2:1;assert(a.samples==c.samples);
 auto ta=rsxdraw::bind_target(s,0xfeed0000,a.offset,a.pitch,a.width*nx,a.height*ny),tc=rsxdraw::bind_target(s,0xfeed0000,c.offset,c.pitch,c.width*nx,c.height*ny);
 auto& src=session.bind(ta,a.width,a.height,a.samples,8,false);auto source=src.image;const unsigned aw=size_of(a.width),ah=size_of(a.height),cw=size_of(c.width),ch=size_of(c.height);
 std::vector<std::uint8_t> native(a.width*a.height*a.samples*4,9);const auto visual=positions_of(aw,ah,a.samples);
 vk.graphics_transfer(*session.batch,source,VK_IMAGE_ASPECT_COLOR_BIT,4,native.data());vk.graphics_transfer(*session.batch,source->visual,VK_IMAGE_ASPECT_COLOR_BIT,4,visual.data());session.dirty_surface(src);
 const auto copies=vk.graphics_visual_history_copies;auto bound=session.bind(tc,c.width,c.height,c.samples,8,false).image;assert(vk.graphics_visual_history_copies==copies+1);
 const auto high=vk.graphics_transfer(*session.batch,bound->visual,VK_IMAGE_ASPECT_COLOR_BIT,4);vk.graphics_finish(*session.batch);const auto* m=static_cast<const std::uint8_t*>(session.batch->map);unsigned covered=0;
 for(unsigned p=0;p<c.samples;++p)for(unsigned Y=0;Y<ch;++Y)for(unsigned X=0;X<cw;++X){
  // The copy works on whole pixels, so the pixel centre decides which guest sample a pixel belongs to: a column of the flattened grid.
  const double gx=(X+.5)*c.width*nx/cw,gy=(Y+.5)*c.height*ny/ch;const unsigned long at=c.offset+(unsigned long)gy*c.pitch+(unsigned long)gx*4;
  const auto* v=m+high+((p*ch+Y)*cw+X)*4;bool hit=at>=a.offset;const unsigned long rel=at-a.offset,row=rel/a.pitch,col=rel%a.pitch/4;hit=hit && row<a.height*ny && col<a.width*nx;
  if(!hit){if(v[3]==254)stop(std::string(name)+": companion pixel outside the old surface");continue;}
  ++covered;const double wx=(col+gx-std::floor(gx))*aw/(a.width*nx)-.5,wy=(row+gy-std::floor(gy))*ah/(a.height*ny)-.5;
  if(v[3]!=254 || v[2]!=80+p || std::abs(v[0]-wx)>tolerance+1e-9 || std::abs(v[1]-wy)>tolerance+1e-9){std::fprintf(stderr,"%s plane=%u pixel=%u,%u got=%u,%u,%u,%u want=%f,%f\n",name,p,X,Y,v[0],v[1],v[2],v[3],wx,wy);stop(std::string(name)+": history");}}
 assert(covered);session.flush(false);gpu.graphics_session=nullptr;std::printf("PASS fraction history %s covered=%u of %u\n",name,covered,cw*ch*c.samples);
}
// NV3089 copies: the source pixel follows from the rational position; the rectangle holds the pixels whose centres lie in it.
static void blit(unsigned sw,unsigned sh,unsigned rx,unsigned ry,unsigned rw,unsigned rh,unsigned dw,unsigned dh,unsigned xn,unsigned xd,unsigned yn,unsigned yd,bool depth,bool lazy){
 NativeVulkan vk;auto batch=vk.graphics_batch(128*1024*1024);auto& b=*batch;const auto f=depth?VK_FORMAT_D24_UNORM_S8_UINT:VK_FORMAT_R8G8B8A8_UNORM;const auto aspect=depth?VK_IMAGE_ASPECT_DEPTH_BIT:VK_IMAGE_ASPECT_COLOR_BIT;
 auto source=vk.graphics_image(b,f,sw,sh,1,depth),target=vk.graphics_image(b,f,dw,dh,1,depth);const unsigned vw=size_of(sw),vh=size_of(sh),tw=size_of(dw),th=size_of(dh);
 std::vector<std::uint32_t> low(sw*sh),high(vw*vh);for(unsigned i=0;i<low.size();++i)low[i]=(i*2654435761u)&0xffffff;for(unsigned y=0;y<vh;++y)for(unsigned x=0;x<vw;++x)high[y*vw+x]=x|(y<<12);
 vk.graphics_transfer(b,source,aspect,4,low.data());vk.graphics_transfer(b,source->visual,aspect,4,high.data());source->native_stale=lazy;
 const auto before=b.used;assert(vk.graphics_scaled_bytes(b,source,target,(1048576u/xd)*xn,(1048576u/yd)*yn,{rx,ry,rw,rh}));assert(target->native_stale==lazy);
 assert(b.used-before<=vk.graphics_scaled_depth_budget(rw,rh,dw,dh));target->native_stale=false;
 const auto pl=lazy?0:vk.graphics_transfer(b,target,aspect,4),ph=vk.graphics_transfer(b,target->visual,aspect,4);vk.graphics_finish(b);const auto* m=static_cast<const std::uint8_t*>(b.map);
 if(!lazy)for(unsigned y=0;y<dh;++y)for(unsigned x=0;x<dw;++x){std::uint32_t v;std::memcpy(&v,m+pl+(y*dw+x)*4,4);if((v&0xffffff)!=low[(ry+std::min(y*yn/yd,rh-1))*sw+rx+std::min(x*xn/xd,rw-1)])stop("blit native");}
 auto bounds=[](unsigned from,unsigned count,unsigned V,unsigned N){unsigned a=0;while(cell(a,V,N)<from)++a;unsigned e=a;while(e<V && cell(e,V,N)<from+count)++e;return std::array<unsigned,2>{a,e};};
 const auto bx=bounds(rx,rw,vw,sw),by=bounds(ry,rh,vh,sh);
 auto fits=[](unsigned got,unsigned X,double step,std::array<unsigned,2> r){for(double e:{-1e-4,1e-4})if(got==std::min(r[0]+unsigned(std::max(0.,X*step+e)),r[1]-1))return true;return false;};
 for(unsigned y=0;y<th;++y)for(unsigned x=0;x<tw;++x){std::uint32_t v;std::memcpy(&v,m+ph+(y*tw+x)*4,4);
  if(!fits(v&0xfff,x,double(xn)/xd*dw/tw*vw/sw,bx) || !fits((v>>12)&0xfff,y,double(yn)/yd*dh/th*vh/sh,by)){std::fprintf(stderr,"blit %ux%u -> %ux%u pixel %u,%u got %u,%u\n",sw,sh,dw,dh,x,y,v&0xfff,(v>>12)&0xfff);stop("blit companion");}}
 std::printf("PASS fraction blit %ux%u+%u,%u of %ux%u -> %ux%u depth=%d lazy=%d\n",rw,rh,rx,ry,sw,sh,dw,dh,int(depth),int(lazy));
}
int main(){try{setvbuf(stdout,nullptr,_IONBF,0);setenv("ANYPS3_RENDER_SCALE_LAZY_NATIVE","1",1);setenv("ANYPS3_RSX_FALLBACK_STATS","1",1);setenv("ANYPS3_RSX_RECORDER","0",1);
 values();
 for(auto [w,h]:{std::array<unsigned,2>{16,16},{15,11},{45,33},{1,1},{960,704}})for(unsigned samples:{1u,2u})restore(w,h,samples);
 worst_division();guest_pixel(1280,720);guest_pixel(960,704);guest_pixel(45,33);guest_pixel(15,11);
 texture_views();
 history("equal-footprint",{0x100000,64,16,4,1},{0x100000,32,8,8,1},1);
 history("equal-footprint-msaa2",{0x100000,64,8,4,2},{0x100000,32,4,8,2},1);
 history("rows-even",{0x100000,32,8,8,1},{0x100080,32,8,8,1},0);
 history("columns-even",{0x100000,64,8,8,1},{0x100010,64,8,8,1},0);
 history("rows-odd",{0x100000,32,8,8,1},{0x100060,32,8,8,1},1);
 history("columns-odd",{0x100000,64,8,8,1},{0x10000c,64,8,8,1},1);
 history("msaa2-pixel",{0x100000,64,8,8,2},{0x100008,64,8,8,2},1);
 history("msaa2-odd",{0x100000,64,8,8,2},{0x100004,64,8,8,2},1);
 history("msaa4",{0x100000,64,8,4,4},{0x100040,64,8,4,4},1);
 history("odd-size",{0x100000,64,15,7,1},{0x100040,64,15,5,1},1);
 for(bool depth:{false,true})for(bool lazy:{false,true}){
  blit(960,704,0,0,960,704,512,352,15,8,2,1,depth,lazy);blit(32,24,0,0,32,24,16,12,2,1,2,1,depth,lazy);blit(7,5,0,0,7,5,19,13,1,2,1,2,depth,lazy);blit(30,22,0,0,30,22,15,11,2,1,2,1,depth,lazy);}
 blit(40,30,5,3,33,25,17,13,2,1,2,1,false,false);blit(40,30,33,25,7,5,19,13,1,2,1,2,false,true);blit(41,31,40,30,1,1,3,3,1,2,1,2,false,false);
 for(const char* recorder:{"0","1"})for(auto [w,h]:{std::array<unsigned,2>{16,16},{15,11}})for(unsigned samples:{1u,2u})random_model(recorder,w,h,samples);
 std::puts("PASS fraction all");
 }catch(const std::exception& e){std::fprintf(stderr,"FRACTION TEST STOP %s\n",e.what());return 1;}}
'''
LAVAPIPE = '/usr/share/vulkan/icd.d/lvp_icd.json'
NVIDIA = '/usr/share/vulkan/icd.d/nvidia_icd.json'


class FractionalScaleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.directory = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.directory.cleanup)
        cpp = Path(cls.directory.name)/'fraction.cpp'
        cls.exe = cpp.with_suffix('')
        cpp.write_text(native_source().split('int main(int argc,char** argv)')[0] + RECORDER_MAIN.split('int main()')[0] + MAIN)
        result = subprocess.run(['c++', '-std=c++17', '-O1', '-Wall', '-Wextra', '-Werror', '-Wno-unused-function', '-pthread', '-DANYPS3_VULKAN',
                                 '-DANYPS3_RSX_VK', str(cpp), *LIBRARIES, '-o', str(cls.exe)], capture_output=True, text=True, timeout=900)
        assert result.returncode == 0, result.stderr[-12000:]

    def run_on(self, driver, device, **extra):
        env = dict(os.environ, VK_DRIVER_FILES=driver, ANYPS3_VK_DEVICE=device, SDL_AUDIODRIVER='dummy', ANYPS3_AUDIO_SINK='null', LP_NUM_THREADS='4',
                   VK_INSTANCE_LAYERS='VK_LAYER_KHRONOS_validation', VK_LAYER_VALIDATE_SYNC='1', **extra)
        env.pop('ANYPS3_AUDIO_AUDIBLE', None)
        result = subprocess.run([str(self.exe)], capture_output=True, text=True, env=env, timeout=600)
        output = result.stdout + result.stderr[-6000:]
        self.assertEqual(result.returncode, 0, output)
        self.assertNotIn('Validation Error', output)
        self.assertNotIn('Validation Warning', output)
        self.assertIn('PASS fraction all', result.stdout)

    def test_lavapipe(self):
        self.run_on(LAVAPIPE, 'lavapipe')

    def test_lavapipe_generic_decoder(self):
        self.run_on(LAVAPIPE, 'lavapipe', ANYPS3_RENDER_SCALE_RTT_FAST='0')

    @unittest.skipUnless(Path(NVIDIA).exists() and Path('/dev/nvidia0').exists(), 'Requires an NVIDIA GPU')
    def test_nvidia(self):
        for extra in ({}, dict(ANYPS3_RENDER_SCALE_RTT_FAST='0'), dict(ANYPS3_RENDER_SCALE_MSAA='1', ANYPS3_RENDER_SCALE_MSAA_LOAD='1')):
            with self.subTest(**extra):
                self.run_on(NVIDIA, 'gpu', **extra)


if __name__ == '__main__':
    unittest.main()
