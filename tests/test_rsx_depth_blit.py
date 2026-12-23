"""Packed D24S8 and 32-bit colour nearest copies: exact bytes and independent rational coordinates."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from tests.test_rsx_graphics import native_source
from tests.test_rsx_vk import LIBRARIES

MAIN = r'''
static void copy_case(unsigned scale,unsigned sw,unsigned sh,unsigned dw,unsigned dh,
                      unsigned xn,unsigned xd,unsigned yn,unsigned yd,bool depth){
 setenv("ANYPS3_RENDER_SCALE",std::to_string(scale).c_str(),1);
 NativeVulkan vk;auto batch=vk.graphics_batch();auto& b=*batch;
 auto source=vk.graphics_image(b,VK_FORMAT_D24_UNORM_S8_UINT,sw,sh,1,true);
 auto target=vk.graphics_image(b,depth?VK_FORMAT_D24_UNORM_S8_UINT:VK_FORMAT_R8G8B8A8_UNORM,dw,dh,1,depth);
 for(unsigned generation=0;generation<2;++generation){
  std::array<std::vector<std::uint32_t>,2> words;
  std::array<std::vector<std::uint8_t>,2> stencil;
  for(unsigned pass=0;pass<(scale>1?2u:1u);++pass){
   const unsigned k=pass?scale:1,w=sw*k,h=sh*k;
   words[pass].resize(w*h);stencil[pass].resize(w*h);
   for(unsigned y=0;y<h;++y)for(unsigned x=0;x<w;++x){const unsigned i=y*w+x;
    words[pass][i]=(i%17==0?0xffffffu:i%19==0?0u:(x*65539u+y*257u+generation*1234567u+pass*731u)&0xffffffu);
    stencil[pass][i]=(x*29u+y*43u+generation*71u+pass*97u)&255u;
   }
   auto image=pass?source->visual:source;
   vk.graphics_transfer(b,image,VK_IMAGE_ASPECT_DEPTH_BIT,4,words[pass].data());
   vk.graphics_transfer(b,image,VK_IMAGE_ASPECT_STENCIL_BIT,1,stencil[pass].data());
  }
  const auto downloads=b.download_bytes;
  assert(vk.graphics_scaled_depth_bytes(b,source,target,(1048576u/xd)*xn,(1048576u/yd)*yn));
  // Neither pixels nor draw status words are downloaded by this device-only primitive.
  assert(b.download_bytes==downloads);
  std::shared_ptr<NativeVulkan::GraphicsImage> chained;
  if(depth && sw<100){
   chained=vk.graphics_image(b,VK_FORMAT_R8G8B8A8_UNORM,dw,dh,1);
   // Consume the newly produced depth surface before any submission/readback.
   assert(vk.graphics_scaled_depth_bytes(b,target,chained,1048576,1048576));
   assert(b.download_bytes==downloads);
  }
  const auto aspect=depth?VK_IMAGE_ASPECT_DEPTH_BIT:VK_IMAGE_ASPECT_COLOR_BIT;
  const auto low=vk.graphics_transfer(b,target,aspect,4);
  const auto ls=depth?vk.graphics_transfer(b,target,VK_IMAGE_ASPECT_STENCIL_BIT,1):0;
  const auto high=scale>1?vk.graphics_transfer(b,target->visual,aspect,4):low;
  const auto hs=depth && scale>1?vk.graphics_transfer(b,target->visual,VK_IMAGE_ASPECT_STENCIL_BIT,1):ls;
  const auto chain_low=chained?vk.graphics_transfer(b,chained,VK_IMAGE_ASPECT_COLOR_BIT,4):0;
  const auto chain_high=chained && scale>1?vk.graphics_transfer(b,chained->visual,VK_IMAGE_ASPECT_COLOR_BIT,4):chain_low;
  vk.graphics_finish(b);
  for(unsigned pass=0;pass<(scale>1?2u:1u);++pass){
   const unsigned k=pass?scale:1,w=dw*k,h=dh*k;
   const auto* bytes=static_cast<const std::uint8_t*>(b.map)+(pass?high:low);
   for(unsigned y=0;y<h;++y)for(unsigned x=0;x<w;++x){
    // Rational arithmetic is independent of the emitted fixed-point GLSL.
    const unsigned sx=std::min(x*xn/xd,sw*k-1),sy=std::min(y*yn/yd,sh*k-1),i=sy*sw*k+sx;
    const auto d=words[pass][i];const std::uint8_t expected[]={std::uint8_t(d>>8),std::uint8_t(d),stencil[pass][i],std::uint8_t(d>>16)};
    const auto at=y*w+x;bool mismatch;
    if(depth){std::uint32_t actual=0;std::memcpy(&actual,bytes+at*4,4);
     const auto* st=static_cast<const std::uint8_t*>(b.map)+(pass?hs:ls);
     mismatch=(actual&0xffffffu)!=d || st[at]!=stencil[pass][i];
    }else mismatch=std::memcmp(bytes+at*4,expected,4)!=0;
    if(chained){const auto* c=static_cast<const std::uint8_t*>(b.map)+(pass?chain_high:chain_low);
     mismatch=mismatch || std::memcmp(c+at*4,expected,4)!=0;}
    if(mismatch){std::fprintf(stderr,"scale=%u pass=%u xy=%u,%u generation=%u\n",scale,pass,x,y,generation);throw std::runtime_error("depth scaled copy bytes differ");}
   }
  }
  vk.graphics_reset(b);
 }
 // Unsupported inputs must decline before touching batch counters.
 const auto uploads=b.upload_bytes,downloads=b.download_bytes,draws=b.draws;
 assert(!vk.graphics_scaled_depth_bytes(b,source,target,0,1048576));
 assert(!vk.graphics_scaled_depth_bytes(b,source,target,UINT32_MAX,1048576));
 if(!depth)assert(!vk.graphics_scaled_depth_bytes(b,target,source,1048576,1048576));
 assert(!vk.graphics_scaled_depth_bytes(b,source,source,1048576,1048576));
 assert(!vk.graphics_scaled_depth_bytes(b,source,target,INT32_MAX,1048576));
 const auto used=b.used;b.used=b.capacity;
 assert(!vk.graphics_scaled_depth_bytes(b,source,target,1048576,1048576));
 assert(b.used==b.capacity);b.used=used;
 assert(b.upload_bytes==uploads && b.download_bytes==downloads && b.draws==draws);
 std::printf("PASS depth-blit depth=%u scale=%u %ux%u -> %ux%u ratios=%u/%u,%u/%u\n",unsigned(depth),scale,sw,sh,dw,dh,xn,xd,yn,yd);
}
// A rectangle of a colour image: every stored byte (alpha included) is kept, for UNORM and SRGB images on either side.
static void colour_case(unsigned scale,unsigned sw,unsigned sh,unsigned rx,unsigned ry,unsigned rw,unsigned rh,unsigned dw,unsigned dh,
                        unsigned xn,unsigned xd,unsigned yn,unsigned yd,VkFormat from,VkFormat to,bool lazy){
 setenv("ANYPS3_RENDER_SCALE",std::to_string(scale).c_str(),1);
 NativeVulkan vk;auto batch=vk.graphics_batch();auto& b=*batch;
 auto source=vk.graphics_image(b,from,sw,sh,1),target=vk.graphics_image(b,to,dw,dh,1);
 std::array<std::vector<std::uint32_t>,2> words;
 for(unsigned pass=0;pass<(scale>1?2u:1u);++pass){const unsigned k=pass?scale:1,w=sw*k,h=sh*k;words[pass].resize(std::size_t(w)*h);
  for(unsigned y=0;y<h;++y)for(unsigned x=0;x<w;++x)words[pass][y*w+x]=(x*2654435761u)^(y*40503u*65537u)^(pass*0x5a5a5a5au)^(x*y);
  vk.graphics_transfer(b,pass?source->visual:source,VK_IMAGE_ASPECT_COLOR_BIT,4,words[pass].data());}
 // Lazy native images: only the companion is current, and the destination has to inherit exactly that state.
 if(lazy)source->native_stale=true;
 const auto downloads=b.download_bytes;
 assert(vk.graphics_scaled_bytes(b,source,target,(1048576u/xd)*xn,(1048576u/yd)*yn,{rx,ry,rw,rh}));
 assert(b.download_bytes==downloads && target->native_stale==lazy);
 if(lazy)target->native_stale=false;   // read the planes as they are
 const auto low=lazy?0:vk.graphics_transfer(b,target,VK_IMAGE_ASPECT_COLOR_BIT,4),high=scale>1?vk.graphics_transfer(b,target->visual,VK_IMAGE_ASPECT_COLOR_BIT,4):0;
 vk.graphics_finish(b);
 for(unsigned pass=lazy?1:0;pass<(scale>1?2u:1u);++pass){const unsigned k=pass?scale:1,w=dw*k,h=dh*k;const auto* bytes=static_cast<const std::uint8_t*>(b.map)+(pass?high:low);
  for(unsigned y=0;y<h;++y)for(unsigned x=0;x<w;++x){
   // Rational arithmetic, independent of the emitted fixed-point GLSL.
   const unsigned sx=rx*k+std::min(x*xn/xd,rw*k-1),sy=ry*k+std::min(y*yn/yd,rh*k-1);std::uint32_t actual;std::memcpy(&actual,bytes+(std::size_t(y)*w+x)*4,4);
   if(actual!=words[pass][std::size_t(sy)*sw*k+sx]){std::fprintf(stderr,"colour scale=%u pass=%u xy=%u,%u\n",scale,pass,x,y);throw std::runtime_error("colour scaled copy bytes differ");}}}
 vk.graphics_reset(b);
 // Rectangles outside the image, mixed classes and depth destinations decline before touching the batch.
 const auto used=b.used;const auto draws=b.draws;auto deep=vk.graphics_image(b,VK_FORMAT_D24_UNORM_S8_UINT,dw,dh,1,true);auto half=vk.graphics_image(b,VK_FORMAT_R5G6B5_UNORM_PACK16,dw,dh,1);
 assert(!vk.graphics_scaled_bytes(b,source,target,1048576,1048576,{sw-rw+1,0,rw,rh}));
 assert(!vk.graphics_scaled_bytes(b,source,target,1048576,1048576,{0,sh-rh+1,rw,rh}));
 assert(!vk.graphics_scaled_bytes(b,source,target,1048576,1048576,{0,0,0,rh}));
 assert(!vk.graphics_scaled_bytes(b,source,deep,1048576,1048576,{0,0,rw,rh}));
 assert(!vk.graphics_scaled_bytes(b,source,half,1048576,1048576,{0,0,rw,rh}));
 assert(!vk.graphics_scaled_depth_bytes(b,source,target,1048576,1048576));
 assert(b.used==used && b.draws==draws);
 std::printf("PASS colour-blit scale=%u lazy=%u %ux%u+%u,%u of %ux%u -> %ux%u formats=%u,%u\n",scale,unsigned(lazy),rw,rh,rx,ry,sw,sh,dw,dh,unsigned(from),unsigned(to));
}
// Bilinear copies against exact fractions (all four taps, clamped to the section, rounded half up), including extreme weights and bytes.
static void filter_case(unsigned scale,unsigned sw,unsigned sh,unsigned rx,unsigned ry,unsigned rw,unsigned rh,unsigned dw,unsigned dh,unsigned dx,unsigned dy,bool extreme){
 setenv("ANYPS3_RENDER_SCALE",std::to_string(scale).c_str(),1);
 NativeVulkan vk;auto batch=vk.graphics_batch();auto& b=*batch;const auto f=VK_FORMAT_R8G8B8A8_UNORM;
 auto source=vk.graphics_image(b,f,sw,sh,1),target=vk.graphics_image(b,f,dw,dh,1);std::array<std::vector<std::uint8_t>,2> texels;
 for(unsigned pass=0;pass<(scale>1?2u:1u);++pass){const unsigned k=pass?scale:1;std::uint32_t seed=77+pass;texels[pass].resize(std::size_t(sw)*sh*k*k*4);
  for(auto& v:texels[pass]){seed^=seed<<13;seed^=seed>>17;seed^=seed<<5;v=extreme?(seed&64?255:0):std::uint8_t(seed>>11);}
  vk.graphics_transfer(b,pass?source->visual:source,VK_IMAGE_ASPECT_COLOR_BIT,4,texels[pass].data());}
 assert(vk.graphics_scaled_bytes(b,source,target,dx,dy,{rx,ry,rw,rh},true));
 const auto low=vk.graphics_transfer(b,target,VK_IMAGE_ASPECT_COLOR_BIT,4),high=scale>1?vk.graphics_transfer(b,target->visual,VK_IMAGE_ASPECT_COLOR_BIT,4):0;
 vk.graphics_finish(b);const unsigned __int128 one=1u<<20;
 for(unsigned pass=0;pass<(scale>1?2u:1u);++pass){const unsigned k=pass?scale:1;const auto* bytes=static_cast<const std::uint8_t*>(b.map)+(pass?high:low);
  for(unsigned y=0;y<dh*k;++y)for(unsigned x=0;x<dw*k;++x)for(unsigned c=0;c<4;++c){unsigned __int128 sum=0;const unsigned __int128 px=static_cast<unsigned __int128>(x)*dx,py=static_cast<unsigned __int128>(y)*dy;
   for(unsigned t=0;t<4;++t){const unsigned ix=std::min<unsigned>(unsigned(px/one)+(t&1),rw*k-1)+rx*k,iy=std::min<unsigned>(unsigned(py/one)+(t>>1),rh*k-1)+ry*k;
    sum+=(t&1?px%one:one-px%one)*(t>>1?py%one:one-py%one)*texels[pass][(std::size_t(iy)*sw*k+ix)*4+c];}
   const unsigned want=unsigned((2*sum+one*one)/(2*one*one)),got=bytes[(std::size_t(y)*dw*k+x)*4+c];
   if(want!=got){std::fprintf(stderr,"filter scale=%u pass=%u xy=%u,%u c=%u want=%u got=%u\n",scale,pass,x,y,c,want,got);throw std::runtime_error("bilinear copy bytes differ");}}}
 vk.graphics_reset(b);auto deep=vk.graphics_image(b,VK_FORMAT_D24_UNORM_S8_UINT,sw,sh,1,true);const auto used=b.used;
 assert(!vk.graphics_scaled_bytes(b,deep,target,dx,dy,{rx,ry,rw,rh},true) && b.used==used);   // depth words are not interpolated
 std::printf("PASS filter-blit scale=%u %ux%u -> %ux%u step=%u,%u\n",scale,rw,rh,dw,dh,dx,dy);
}
int main(){try{setenv("ANYPS3_RENDER_SCALE_LAZY_NATIVE","1",1);   // read once per process; only the last case has a stale native image
 for(bool depth:{false,true}){
 for(unsigned scale=1;scale<=4;++scale){
  copy_case(scale,32,24,16,12,15,8,2,1,depth);
  copy_case(scale,7,5,19,13,1,2,1,2,depth); // enlargement and clamped last columns/rows
 }
 copy_case(2,960,704,512,352,15,8,2,1,depth); // measured game shape, no guest addresses
 }
 for(unsigned scale=1;scale<=3;++scale)for(bool extreme:{false,true}){
  filter_case(scale,40,30,5,3,33,25,16,12,2097151,2097151,extreme);
  filter_case(scale,40,30,33,25,7,5,19,13,524287,349525,extreme);   // enlargement, taps clamped at the last columns/rows
  filter_case(scale,40,30,0,0,40,30,40,30,1048576,1048575,extreme);}
 filter_case(2,960,704,448,0,512,704,256,352,2097151,2097151,false);   // the level's shape
 for(auto from:{VK_FORMAT_R8G8B8A8_UNORM,VK_FORMAT_R8G8B8A8_SRGB})for(auto to:{VK_FORMAT_R8G8B8A8_UNORM,VK_FORMAT_R8G8B8A8_SRGB}){
  for(unsigned scale=1;scale<=3;++scale)colour_case(scale,32,24,0,0,32,24,16,12,15,8,2,1,from,to,false);
  colour_case(2,40,30,5,3,33,25,17,13,2,1,2,1,from,to,false);     // odd rectangle inside the image
  colour_case(2,40,30,33,25,7,5,19,13,1,2,1,2,from,to,false);     // enlargement at the last columns/rows, clamped
 }
 colour_case(2,960,704,0,0,960,704,512,352,15,8,2,1,VK_FORMAT_R8G8B8A8_SRGB,VK_FORMAT_R8G8B8A8_UNORM,false);
 colour_case(2,960,704,0,0,960,704,512,352,15,8,2,1,VK_FORMAT_R8G8B8A8_SRGB,VK_FORMAT_R8G8B8A8_UNORM,true);
 }catch(const std::exception& e){std::fprintf(stderr,"DEPTH BLIT TEST STOP %s\n",e.what());return 1;}}
'''


class DepthBlitTests(unittest.TestCase):
    def test_exact_depth_bytes_and_scaled_detail(self):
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
            result = subprocess.run([str(root / 'test')], capture_output=True, text=True, env=env, timeout=300)
            output = result.stdout + result.stderr
            self.assertEqual(result.returncode, 0, output)
            self.assertNotIn('Validation Error', output)
            self.assertNotIn('Validation Warning', output)
            self.assertEqual(result.stdout.count('PASS depth-blit'), 18, output)
            self.assertEqual(result.stdout.count('PASS colour-blit'), 22, output)
            self.assertEqual(result.stdout.count('PASS filter-blit'), 19, output)
            print(result.stdout, flush=True)
