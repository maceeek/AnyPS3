"""Device-only nearest copies of packed D24S8 and nearest/bilinear copies of 32-bit colour images, with exact integer channel bytes."""
MEMBERS = r'''
    std::uint64_t graphics_scaled_depth_budget(unsigned sw,unsigned sh,unsigned dw,unsigned dh)const{
        // Native and companion texels. A rectangle inside an image can take one companion row/column more than its own size at 3/2.
        const auto& scale=graphics_render_scale;auto texels=std::uint64_t(sw)*sh+std::uint64_t(dw)*dh;const unsigned slack=scale.den>1;
        if(scale.on())texels+=(scale.extent(sw)+slack)*(scale.extent(sh)+slack)+scale.extent(dw)*scale.extent(dh);
        const auto alignment=std::max<std::uint64_t>(256,graphics_properties.limits.minStorageBufferOffsetAlignment);
        return texels*5+12*alignment+128;
    }
    // Guest mapping, tile identity, permissions and ownership are the caller's
    // responsibility. This primitive copies complete, single-sample images.
    // `region` (native pixels: x, y, width, height) limits the source; the default is the whole image. A colour source keeps its
    // stored bytes (UNORM and SRGB images hold the same ones), so its destination is a colour image as well.
    // `filter` (colour only) is NV3089's bilinear interpolation in the CPU path's integers: 20-bit weights, taps clamped to the
    // region, rounded to nearest per byte. The visual pair applies the same steps to its own (scale times larger) pixels; where 3/2 of an
    // odd size was rounded up, its step follows the real sizes.
    struct GraphicsRegion {unsigned x=0,y=0,width=0,height=0;};
    static bool graphics_rgba8(const GraphicsImage& image){return !image.depth && (image.format==VK_FORMAT_R8G8B8A8_UNORM || image.format==VK_FORMAT_R8G8B8A8_SRGB);}
    bool graphics_scaled_depth_bytes(GraphicsBatch& b,const std::shared_ptr<GraphicsImage>& source,
            const std::shared_ptr<GraphicsImage>& destination,unsigned dx,unsigned dy){
        if(!source || !source->depth)return false;
        return graphics_scaled_bytes(b,source,destination,dx,dy,{0,0,source->width,source->height});
    }
    bool graphics_scaled_bytes(GraphicsBatch& b,const std::shared_ptr<GraphicsImage>& source,
            const std::shared_ptr<GraphicsImage>& destination,unsigned dx,unsigned dy,GraphicsRegion region,bool filter=false){
        if(!source || !destination || source==destination || source->layers!=1 || destination->layers!=1 ||
           !dx || !dy || dx>INT32_MAX || dy>INT32_MAX)return false;
        const bool colour=!source->depth,depth=destination->depth;
        if(colour?!graphics_rgba8(*source):source->format!=VK_FORMAT_D24_UNORM_S8_UINT)return false;
        if(colour?!graphics_rgba8(*destination):destination->format!=(depth?VK_FORMAT_D24_UNORM_S8_UINT:VK_FORMAT_R8G8B8A8_UNORM))return false;
        if(filter && !colour)return false;
        if(!region.width || !region.height || std::uint64_t(region.x)+region.width>source->width || std::uint64_t(region.y)+region.height>source->height)return false;
        const bool scaled=graphics_render_scale.on();
        if(!source->width || !source->height || !destination->width || !destination->height)return false;
        if(scaled && (!graphics_visual_sized(*source) || !graphics_visual_sized(*destination)))return false;
        struct Half {unsigned x,y,sw,sh,dw,dh;std::uint64_t dx,dy;};
        std::array<Half,2> halves{{{region.x,region.y,region.width,region.height,destination->width,destination->height,dx,dy},{}}};
        if(scaled){const auto& v=*source->visual;const auto& w=*destination->visual;auto& h=halves[1];
            h.x=graphics_raster_edge(region.x,source->width,v.width);h.sw=graphics_raster_edge(std::uint64_t(region.x)+region.width,source->width,v.width)-h.x;
            h.y=graphics_raster_edge(region.y,source->height,v.height);h.sh=graphics_raster_edge(std::uint64_t(region.y)+region.height,source->height,v.height)-h.y;
            h.dw=w.width;h.dh=w.height;
            // Source pixels per destination pixel: the native step times the ratio of the two real scales (exactly the native step if equal).
            const auto step=[](std::uint64_t d,std::uint64_t dn,std::uint64_t dv,std::uint64_t sn,std::uint64_t sv){return (d*dn*sv+dv*sn/2)/(dv*sn);};
            h.dx=step(dx,destination->width,w.width,source->width,v.width);h.dy=step(dy,destination->height,w.height,source->height,v.height);}
        for(unsigned pass=0;pass<(scaled?2u:1u);++pass){const auto& h=halves[pass];
            if(!h.dx || !h.dy || h.dx>INT32_MAX || h.dy>INT32_MAX || (std::uint64_t(h.dw)-1)*h.dx>UINT32_MAX || (std::uint64_t(h.dh)-1)*h.dy>UINT32_MAX)return false;}
        // Admit the entire native/visual pair before recording either half.
        const auto alignment=std::max<std::uint64_t>(256,graphics_properties.limits.minStorageBufferOffsetAlignment);
        auto end=b.used;
        auto space=[&](std::uint64_t n){end=(end+alignment-1)&~(alignment-1);end+=n;};
        for(unsigned pass=0;pass<(scaled?2u:1u);++pass){const auto& h=halves[pass];
            const auto input=std::uint64_t(h.sw)*h.sh,output=std::uint64_t(h.dw)*h.dh;
            if(input>UINT32_MAX/4 || output>UINT32_MAX/4)return false;
            const auto groups=(output+255)/256,gx=std::min<std::uint64_t>(groups,graphics_properties.limits.maxComputeWorkGroupCount[0]);
            if(!gx || (groups+gx-1)/gx>graphics_properties.limits.maxComputeWorkGroupCount[1])return false;
            space(input*4);space((input+3)&~UINT64_C(3));space(output*4);space((output+3)&~UINT64_C(3));space(13*4);
        }
        if(end>b.capacity)return false;
        b.sync();graphics_begin(b);
        static const std::string code=R"BLIT(#version 450
layout(local_size_x=64) in;
layout(std430,binding=0) buffer Data{uint w[];};
layout(push_constant) uniform Base{uint base_;};
uint P(uint n){return w[base_+n];}
void main(){
 uint group=gl_GlobalInvocationID.x+gl_WorkGroupID.y*gl_NumWorkGroups.x*64u;
 uint first=group*4u,count=P(6u)*P(7u);if(first>=count)return;
 uint packed=0u;
 for(uint j=0u;j<4u && first+j<count;++j){uint i=first+j;
  uint fx=(i%P(6u))*P(8u),fy=(i/P(6u))*P(9u);
  uint x=min(fx>>20u,P(4u)-1u),y=min(fy>>20u,P(5u)-1u);
  uint q=y*P(4u)+x;
  if(P(12u)!=0u){
   uint x1=min((fx>>20u)+1u,P(4u)-1u),y1=min((fy>>20u)+1u,P(5u)-1u),a=fx&0xfffffu,b=fy&0xfffffu,v=0u;
   uint c00=w[P(0u)+q],c10=w[P(0u)+y*P(4u)+x1],c01=w[P(0u)+y1*P(4u)+x],c11=w[P(0u)+y1*P(4u)+x1];
   for(uint k=0u;k<32u;k+=8u){
    // Row sums stay below 2^28; their products with the vertical weights below 2^48. Adding 2^39 only changes the high word.
    uint top=((c00>>k)&255u)*(1048576u-a)+((c10>>k)&255u)*a,bottom=((c01>>k)&255u)*(1048576u-a)+((c11>>k)&255u)*a;
    uint h0,l0,h1,l1,carry;umulExtended(top,1048576u-b,h0,l0);umulExtended(bottom,b,h1,l1);uaddCarry(l0,l1,carry);
    v|=((h0+h1+carry+128u)>>8u)<<k;}
   w[P(2u)+i]=v;continue;}
  if(P(11u)!=0u){w[P(2u)+i]=w[P(0u)+q];continue;}
  uint d=w[P(0u)+q]&0xffffffu,at=P(1u)+q;
  uint s=(w[at/4u]>>(8u*(at%4u)))&255u;
  w[P(2u)+i]=P(10u)!=0u?d:((d>>8u)&255u)|((d&255u)<<8u)|(s<<16u)|((d>>16u)<<24u);
  packed|=s<<(8u*j);
 }
 if(P(10u)!=0u)w[P(3u)+group]=packed;
})BLIT";
        auto pipeline=compute_pipeline(code);b.compute_pins.push_back(pipeline);
        const auto set=graphics_descriptor_set(b,pipeline->descriptors,"depth scaled copy descriptor");
        VkDescriptorBufferInfo buffer{b.data_buffer,0,b.capacity};VkWriteDescriptorSet write{};
        write.sType=VK_STRUCTURE_TYPE_WRITE_DESCRIPTOR_SET;write.dstSet=set;write.descriptorCount=1;
        write.descriptorType=VK_DESCRIPTOR_TYPE_STORAGE_BUFFER;write.pBufferInfo=&buffer;
        vkUpdateDescriptorSets(device,1,&write,0,nullptr);
        // Lazy native images: a stale source has only its companion's half; the whole destination image is written.
        const bool skip_native=scaled && graphics_lazy_native() && source->native_stale;destination->native_stale=skip_native;
        for(unsigned pass=skip_native?1u:0u;pass<(scaled?2u:1u);++pass){
            const auto from=pass?source->visual:source,to=pass?destination->visual:destination;
            const auto& h=halves[pass];const unsigned sw=h.sw,sh=h.sh;
            const auto input=std::uint64_t(sw)*sh,output=std::uint64_t(to->width)*to->height;
            const auto src=graphics_space(b,input*4),ss=graphics_space(b,(input+3)&~UINT64_C(3));
            const auto dst=graphics_space(b,output*4),ds=graphics_space(b,(output+3)&~UINT64_C(3));
            graphics_barrier(b);
            VkBufferImageCopy copy{};copy.bufferOffset=src;copy.imageSubresource={VkImageAspectFlags(colour?VK_IMAGE_ASPECT_COLOR_BIT:VK_IMAGE_ASPECT_DEPTH_BIT),0,0,1};
            copy.imageOffset={int(h.x),int(h.y),0};copy.imageExtent={sw,sh,1};
            vkCmdCopyImageToBuffer(b.command,from->image,VK_IMAGE_LAYOUT_GENERAL,b.data_buffer,1,&copy);
            if(!colour){copy.bufferOffset=ss;copy.imageSubresource.aspectMask=VK_IMAGE_ASPECT_STENCIL_BIT;
                vkCmdCopyImageToBuffer(b.command,from->image,VK_IMAGE_LAYOUT_GENERAL,b.data_buffer,1,&copy);}
            const unsigned parameters[]={unsigned(src/4),unsigned(ss),unsigned(dst/4),unsigned(ds/4),sw,sh,to->width,to->height,unsigned(h.dx),unsigned(h.dy),unsigned(depth),unsigned(colour),unsigned(filter)};
            const auto params=graphics_upload(b,parameters,sizeof(parameters));b.uploads.push_back({params,params,sizeof(parameters)});
            graphics_barrier(b);vkCmdBindPipeline(b.command,VK_PIPELINE_BIND_POINT_COMPUTE,pipeline->pipeline);
            vkCmdBindDescriptorSets(b.command,VK_PIPELINE_BIND_POINT_COMPUTE,pipeline->layout,0,1,&set,0,nullptr);
            const unsigned base=params/4;vkCmdPushConstants(b.command,pipeline->layout,VK_SHADER_STAGE_COMPUTE_BIT,0,4,&base);
            const auto groups=(output+255)/256,gx=std::min<std::uint64_t>(groups,graphics_properties.limits.maxComputeWorkGroupCount[0]);
            vkCmdDispatch(b.command,gx,(groups+gx-1)/gx,1);graphics_barrier(b);
            copy.bufferOffset=dst;copy.imageSubresource.aspectMask=depth?VK_IMAGE_ASPECT_DEPTH_BIT:VK_IMAGE_ASPECT_COLOR_BIT;copy.imageOffset={0,0,0};copy.imageExtent={to->width,to->height,1};
            vkCmdCopyBufferToImage(b.command,b.data_buffer,to->image,VK_IMAGE_LAYOUT_GENERAL,1,&copy);
            if(depth){copy.bufferOffset=ds;copy.imageSubresource.aspectMask=VK_IMAGE_ASPECT_STENCIL_BIT;
                vkCmdCopyBufferToImage(b.command,b.data_buffer,to->image,VK_IMAGE_LAYOUT_GENERAL,1,&copy);}
            graphics_barrier(b);b.pins.push_back(from);b.pins.push_back(to);graphics_visual_taint(*to,from->visual_taint,false);
        }
        return true;
    }
'''
