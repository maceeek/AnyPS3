"""Synchronous RSX transfers; guest storage is authoritative.

Layouts: RPCS3 ffba2bf0 gcm_enums.h, rsx_decode.h, NV47/HW/nv0039.cpp,
nv308a.cpp, nv3089.cpp; confirmed common fields in envytools f102b823
rnndb/graph/nv_m2mf.xml, nv1_ifm.xml, nv1_ifc.xml. Unsupported operations,
notifications and formats stop before publishing any destination bytes.
NV0039 reads physical bytes; image transfers address logical rows before tile
permutation. MSAA is explicit expanded input geometry (no stale draw-state guess).
"""

CPP = r'''
namespace rsxblit {
static std::uint32_t state(const NativeRsx& gpu,unsigned reg){
    // Unwritten registers hold their reset value 0 (RPCS3 rsx_methods.cpp:137).
    const auto it=gpu.registers.find(reg);
    return it==gpu.registers.end()?0u:it->second;
}
static unsigned get(const NativeRsx& gpu,unsigned reg,unsigned fallback){
    const auto it=gpu.registers.find(reg);return it==gpu.registers.end()?fallback:it->second;
}
static unsigned location(unsigned context){
    if(context==0xfeed0000)return 0;
    if(context==0xfeed0001)return 1;
    throw std::runtime_error("unsupported RSX transfer DMA context "+std::to_string(context));
}
static std::uint64_t address(const NativeRsx& gpu,unsigned context,std::int64_t offset,std::uint64_t size){
    if(offset<0 || size>UINT32_MAX || std::uint64_t(offset)+size>UINT64_C(0x100000000))
        throw std::runtime_error("RSX transfer offset overflow");
    if(location(context)==0){
        if(std::uint64_t(offset)>gpu.local_size || size>gpu.local_size-std::uint64_t(offset))
            throw std::runtime_error("RSX transfer outside VRAM");
        return UINT64_C(0xc0000000)+offset;
    }
    if(std::uint64_t(offset)+size>0x10000000)throw std::runtime_error("RSX transfer outside IO aperture");
    const auto first=rsx_address(gpu,offset);
    // Checking only the endpoints can miss a discontiguous middle IO page.
    for(std::uint64_t at=(std::uint64_t(offset)|0xfffff)+1;at<std::uint64_t(offset)+size;at+=0x100000)
        if(rsx_address(gpu,at)!=first+at-offset)throw std::runtime_error("RSX transfer spans discontiguous IO pages");
    if(size && rsx_address(gpu,offset+size-1)!=first+size-1)
        throw std::runtime_error("RSX transfer spans discontiguous IO pages");
    return first;
}
static GuestMemory::Range access(PpuState& s,unsigned context,std::int64_t offset,unsigned size,bool write){
    const auto addr=address(s.rsx,context,offset,size);
    (void)s.memory.range(addr,size,false);
    return s.memory.range(addr,size,write);
}
static void copy(PpuState& s,unsigned notify){
    auto& gpu=s.rsx;
    if(notify)throw std::runtime_error("unsupported NV0039 notification request");
    const auto cols=state(gpu,0x231c),rows=state(gpu,0x2320),format=state(gpu,0x2324);
    const auto in_step=format&255,out_step=(format>>8)&255;
    if(format>>16 || (in_step<1 || in_step>4) || (out_step<1 || out_step>4))
        throw std::runtime_error("unsupported NV0039 byte strides");
    if(!cols || !rows)return;
    const auto m2mf_start=std::chrono::steady_clock::now();
    struct M2mfAccount {std::chrono::steady_clock::time_point start;std::uint64_t bytes;~M2mfAccount(){
        if(std::uncaught_exceptions())return;
        ::RsxPerfCounters::add(::RsxPerfCounters::m2mf_calls);::RsxPerfCounters::add(::RsxPerfCounters::m2mf_bytes,bytes);
        ::RsxPerfCounters::add(::RsxPerfCounters::m2mf_ns,std::chrono::duration_cast<std::chrono::nanoseconds>(std::chrono::steady_clock::now()-start).count());}
    } m2mf_account{m2mf_start,std::uint64_t(cols)*rows};
    if(std::uint64_t(cols)*rows>0x10000000)throw std::runtime_error("NV0039 transfer exceeds native snapshot budget");
    const std::uint64_t in_span=std::uint64_t(cols-1)*in_step+1,out_span=std::uint64_t(cols-1)*out_step+1;
    if(in_span>UINT32_MAX || out_span>UINT32_MAX)throw std::runtime_error("NV0039 row span overflow");
    const auto in_context=state(gpu,0x2184),out_context=state(gpu,0x2188);
    const auto in_offset=state(gpu,0x230c),out_offset=state(gpu,0x2310);
    const auto in_pitch=std::int32_t(state(gpu,0x2314)),out_pitch=std::int32_t(state(gpu,0x2318));
#ifdef ANYPS3_RSX_VK
    if(gpu.graphics_session && in_step==1 && out_step==1 && in_pitch>0 && out_pitch>0){
        GuestMemory::ObserverPause acquire(s.memory);
        const auto from=access(s,in_context,in_offset,(rows-1)*std::uint64_t(in_pitch)+cols,false);
        const auto to=access(s,out_context,out_offset,(rows-1)*std::uint64_t(out_pitch)+cols,true);
        if(static_cast<rsxgraphics::Session*>(gpu.graphics_session)->copy(from,to,cols,rows,in_pitch,out_pitch))return;
    }
#endif
    std::vector<GuestMemory::Range> dst;std::vector<std::uint8_t> snapshot(std::size_t(cols)*rows);
    dst.reserve(rows);
    // Snapshot all input before any output, including host-aliased IO mappings
    // and negative row pitches. Validate every destination before committing.
    for(unsigned y=0;y<rows;++y){
        const auto src=access(s,in_context,std::int64_t(in_offset)+std::int64_t(y)*in_pitch,in_span,false);
        dst.push_back(access(s,out_context,std::int64_t(out_offset)+std::int64_t(y)*out_pitch,out_span,true));
        for(unsigned x=0;x<cols;++x)src.read(x*in_step,snapshot.data()+std::size_t(y)*cols+x,1);
    }
    for(unsigned y=0;y<rows;++y){
        for(unsigned x=0;x<cols;++x)dst[y].write(x*out_step,snapshot.data()+std::size_t(y)*cols+x,1);
    }
}
// Image::locate evaluations (test hook of the bounded-work test; counted inside locate itself, every caller included).
// Transfers run on one thread (the RSX command thread), so a plain counter suffices.
static std::uint64_t locate_calls=0;
struct Image {
    unsigned context=0,offset=0,pitch=0,bpp=0,width=0,height=0,log_w=0,log_h=0;
    bool swizzled=false;
    // Same-32-byte-group memo of the tile permutation (batch path only): every byte of an aligned 32-byte group shares
    // all address bits above bit 4 (rsx_tiled_offset keeps byte_address&31 and derives the rest from linear>>5).
    struct Memo {const NativeRsx::Tile* tile=nullptr;std::uint64_t group=UINT64_MAX,base=0;};
    GuestMemory::Range pixel(PpuState& s,unsigned x,unsigned y,bool write)const{return access(s,context,locate(s.rsx,x,y,nullptr),bpp,write);}
    // Physical byte offset inside the DMA context of pixel (x,y) after swizzle and tile permutation; the single place
    // that validates blit addressing (the per-pixel reference and the batch path both call it).
    // Logical (pre-tile) byte address of pixel (x,y) inside the DMA context.
    std::uint64_t logical(unsigned x,unsigned y)const{
        if(x>=width || y>=height)throw std::runtime_error("RSX blit coordinate outside image");
        std::uint64_t at=0;
        if(swizzled){
            unsigned bit=0;
            for(unsigned i=0;i<std::max(log_w,log_h);++i){
                if(i<log_w)at|=std::uint64_t((x>>i)&1)<<bit++;
                if(i<log_h)at|=std::uint64_t((y>>i)&1)<<bit++;
            }
            at=offset+at*bpp;
        }else at=std::uint64_t(offset)+std::uint64_t(y)*pitch+std::uint64_t(x)*bpp;
        if(at>UINT32_MAX)throw std::runtime_error("RSX blit image offset overflow");
        return at;
    }
    // How many pixels of row y starting at x (at most `max`, at least 1) are guaranteed to be physically consecutive bytes whose
    // addressing locate() validates identically for each of them: the rest of the row of a linear image no bound tile of this
    // location touches, the pixels of one aligned 32-byte logical group inside a single bound tile (RSX tiling keeps each 32-byte
    // group), 1 for a swizzled image or whenever tiles overlap or start inside the run. The first and last pixel of a run are still
    // locate()d by the caller (which raises every configuration/bounds error), so a run never hides a fault.
    unsigned run(const NativeRsx& gpu,unsigned x,unsigned y,unsigned max)const{
        if(swizzled || max<2)return 1;
        const auto at=logical(x,y),end=at+std::uint64_t(max)*bpp;const auto place=location(context);
        const NativeRsx::Tile* first=nullptr;unsigned hits=0;std::uint64_t next_start=UINT64_MAX;
        for(const auto& tile:gpu.tiles){
            if(!tile.bound || tile.location!=place)continue;
            const std::uint64_t begin=tile.offset,limit=begin+tile.size;
            if(at<limit && at+bpp>begin){++hits;first=&tile;}
            else if(begin>=at+bpp && begin<end)next_start=std::min(next_start,begin);
        }
        if(hits>1)return 1;
        std::uint64_t pixels=max;
        if(hits==1){
            pixels=std::min<std::uint64_t>(pixels,(32-(at&31))/bpp);
            pixels=std::min<std::uint64_t>(pixels,(std::uint64_t(first->offset)+first->size-at)/bpp);
        }else if(next_start!=UINT64_MAX)pixels=std::min<std::uint64_t>(pixels,(next_start-at)/bpp);
        return unsigned(std::max<std::uint64_t>(pixels,1));
    }
    std::uint64_t locate(const NativeRsx& gpu,unsigned x,unsigned y,Memo* memo)const{
        ++locate_calls;
        const auto at=logical(x,y);
        // Byte lanes inside a word are preserved by rsx_tiled_offset. Tile
        // pitch describes the memory permutation, not necessarily this subimage's
        // row stride. Apply it also to main-memory tiles before IO translation.
        const NativeRsx::Tile* selected=nullptr;
        for(const auto& tile:gpu.tiles)if(tile.bound && tile.location==location(context) &&
            at<std::uint64_t(tile.offset)+tile.size && at+bpp>tile.offset){
            if(selected)throw std::runtime_error("overlapping RSX blit tiles");
            selected=&tile;
        }
        if(selected){
            const auto& tile=*selected;
            if(at<tile.offset || at+bpp>std::uint64_t(tile.offset)+tile.size)
                throw std::runtime_error("RSX blit pixel crosses tile boundary");
            // The tile permutation is a function of the logical byte address
            // only (RPCS3 ffba2bf0 Common/tiled_dma_copy.hpp:36-118), so a
            // swizzled image is permuted at its Morton address (nv3089.cpp:
            // 634-685 tiles swizzle2d output the same way). Compression modes
            // the runtime stores expanded (rsx_surface.py clear, rsx_display.py
            // scanout: color 7, depth 9-12) read and write as uncompressed;
            // other tag layouts are unknown here.
            if(tile.compression!=0 && tile.compression!=7 && (tile.compression<9 || tile.compression>12))
                throw std::runtime_error("unsupported RSX blit tile compression mode "+std::to_string(tile.compression));
            const std::uint64_t linear=(at-tile.offset)&~3u;
            std::uint64_t word;   // rsx_tiled_offset of the 4-byte aligned logical address
            if(memo && memo->tile==&tile && memo->group==(linear>>5)){
                word=memo->base+(linear&31);
                if(word<tile.offset || word+4>std::uint64_t(tile.offset)+tile.size)
                    throw std::runtime_error("RSX tiled sample outside configured tile");
            }else{
                word=rsx_tiled_offset(tile,std::uint32_t(linear));
                if(memo){memo->tile=&tile;memo->group=linear>>5;memo->base=word-(linear&31);}
            }
            const auto physical=word+(at&3);
            if(physical+bpp>std::uint64_t(tile.offset)+tile.size)
                throw std::runtime_error("RSX blit tiled pixel outside tile");
            // Unaligned pixels must not span a permuted 32-byte block.
            if((at&31)+bpp>32)throw std::runtime_error("RSX blit pixel crosses tiled block");
            return physical;
        }
        return at;
    }
};
static unsigned dest_bpp(unsigned format){
    if(format==4)return 2;
    if(format==10 || format==11)return 4;
    throw std::runtime_error("unsupported RSX blit destination format "+std::to_string(format));
}
static Image destination(const NativeRsx& gpu,unsigned surface,unsigned width,unsigned height,unsigned& format){
    Image image;
    if(surface==0x313371c3){
        format=state(gpu,0x6300);image.context=state(gpu,0x6188);image.offset=state(gpu,0x630c);
        image.bpp=dest_bpp(format);image.pitch=state(gpu,0x6304)>>16;
        if(!image.pitch)image.pitch=width*image.bpp;
        if(std::uint64_t(width)*image.bpp>image.pitch)throw std::runtime_error("RSX blit output pitch too small");
        image.width=width;image.height=height;
    }else if(surface==0x31337a73){
        const auto layout=state(gpu,0x8300);format=layout&0xffff;
        image.log_w=(layout>>16)&255;image.log_h=layout>>24;
        if(image.log_w>12 || image.log_h>12)throw std::runtime_error("unsupported RSX blit swizzle dimensions");
        image.width=1u<<image.log_w;image.height=1u<<image.log_h;image.swizzled=true;
        image.context=state(gpu,0x8184);image.offset=state(gpu,0x8304);image.bpp=dest_bpp(format);
        if(width>image.width || height>image.height)throw std::runtime_error("RSX blit exceeds swizzled image");
    }else throw std::runtime_error("unsupported RSX blit surface object");
    return image;
}
using Color=std::array<unsigned,4>; // A R G B, each in [0,255].
static unsigned source_bpp(unsigned format){
    switch(format){
    case 1:case 2:case 7:case 9:return 2;
    case 3:case 4:case 12:case 13:return 4;
    case 8:return 1;
    default:throw std::runtime_error("unsupported NV3089 source color format "+std::to_string(format));
    }
}
// NV308A uses IFC formats, not NV3089 SIFM formats. In particular 4/5
// are ARGB8/XRGB8; 3 is packed X1R5G5B5 (envytools nv1_ifc.xml:21-29,
// RPCS3 rsx_methods.cpp:553 sets the PS3 IFC default to 4).
static unsigned cpu_source_format(unsigned format){
    if(format==4)return 3;
    if(format==5)return 4;
    if(format>=1 && format<=3)
        throw std::runtime_error("NV308A packed input requires verified FIFO streaming semantics");
    throw std::runtime_error("unsupported NV308A source color format "+std::to_string(format));
}
// SRCCOPY_AND is source copy with zero-alpha discard. Other operations
// require bound ROP/pattern/beta object state which NativeRsx does not retain.
static void validate_operation(const NativeRsx& gpu,unsigned operation,unsigned pattern){
    if(operation!=0 && operation!=3)
        throw std::runtime_error("RSX blit ROP/blend/premult requires verified context object state");
    if(operation==0 && state(gpu,pattern))
        throw std::runtime_error("RSX blit SRCCOPY_AND pattern context is unsupported");
}
static void validate_conversion(unsigned conversion,unsigned dst_format,unsigned src_format,bool filtered=false){
    if(conversion>2)throw std::runtime_error("unsupported RSX blit color conversion");
    // Dither/subtract-truncate tables are not present in the PS3 reference.
    // Without channel reduction these modes have no quantization to perform.
    // RGB565 -> RGB565 already has exactly the destination precision.
    if(dst_format==4 && conversion!=1 && (src_format!=7 || filtered))
        throw std::runtime_error("RSX blit reduced-precision dither/subtract table is undocumented");
}
static Color read(const std::uint8_t* p,unsigned format){
    if(format==3 || format==4 || format==12 || format==13){
        Color c{p[0],p[1],p[2],p[3]};
        if(format==4 || format==13)c[0]=255;
        if(format>=12)std::swap(c[1],c[3]);
        return c;
    }
    if(format==8)return {255,p[0],p[0],p[0]};
    if(format==9)return {p[0],p[1],p[1],p[1]};
    const unsigned raw=(unsigned(p[0])<<8)|p[1];
    if(format==7){const unsigned r=raw>>11,g=(raw>>5)&63,b=raw&31;return {255,(r<<3)|(r>>2),(g<<2)|(g>>4),(b<<3)|(b>>2)};}
    if(format==1 || format==2){const unsigned r=(raw>>10)&31,g=(raw>>5)&31,b=raw&31;return {format==2 || raw&0x8000?255u:0u,(r<<3)|(r>>2),(g<<3)|(g>>2),(b<<3)|(b>>2)};}
    throw std::runtime_error("unsupported RSX blit source format");
}
static Color read(const GuestMemory::Range& source,unsigned format){
    std::array<std::uint8_t,4> bytes{};source.read(0,bytes.data(),source.size);
    return read(bytes.data(),format);
}
static std::array<std::uint8_t,4> packed(unsigned format,const Color& c){
    std::array<std::uint8_t,4> bytes{};
    if(format==4){const unsigned v=((c[1]>>3)<<11)|((c[2]>>2)<<5)|(c[3]>>3);bytes[0]=v>>8;bytes[1]=v;}
    else for(unsigned i=0;i<4;++i)bytes[i]=c[i];
    return bytes;
}
static void write(PpuState&,const GuestMemory::Range& destination,unsigned format,const Color& c){
    const auto bytes=packed(format,c);destination.write(0,bytes.data(),dest_bpp(format));
}
static std::int64_t floor_fixed(std::int64_t value){return value>=0?value/1048576:-((-value+1048575)/1048576);}
// The per-pixel path in scaled() is the reference implementation (one Range per pixel, bytes snapshotted before
// any write). ANYPS3_RSX_BLIT_PIXEL_PATH=1 (or a test setting this flag) forces it; the differential test compares both.
static std::uint64_t rows_executed=0;   // transfers completed by the row-wise path (diagnostics / differential test)
static bool force_pixel_path=[]{const char* v=std::getenv("ANYPS3_RSX_BLIT_PIXEL_PATH");return v && std::string(v)=="1";}();
// ---------------------------------------------------------------------------------------------------------------------------
// Fast paths (row-wise and batch) versus the per-pixel reference (force_pixel_path; frozen copy in tests/rsx_blit_frozen.py).
// The reference interleaves, pixel by pixel in raster order, source reads and destination acquisitions (each a guest Range that
// may invoke the RSX coherence observer, raise a mapping/permission fault or touch a protected page) and writes all pixels
// afterwards. A fast path may change the order, multiplicity and granularity of those accesses, so it runs only when they can
// have no effect besides the bytes themselves:
//  * PLANNING and ADMISSION are side-effect free and come first: addressing through Image::locate (configuration errors
//    decline), budgets, then admit(): every source/destination interval (a superset of the bytes the reference touches) is
//    translated with the needed permission (GuestMemory::range(...,brokered=false) under ObserverPause: no page-broker cell,
//    coherence service, pump or callback), no observer is interested in any of its host bytes (HostObserver::interested,
//    raw_cpu_dirty_interested), no HostGuard covers it, no page-broker claim covers it (declined, never serviced), and no two
//    destination intervals share backing bytes (aliased mappings: raster order decides). In concurrent memory only the RSX
//    executor (the renderer thread when one is registered, otherwise the memory owner) runs a fast path; elsewhere it declines.
//  * STABILITY from admission through the last access (review-warmup-blit-4 finding 1): in concurrent memory every fast-path unit
//    (row-wise transfer, whole batch, batch segment admission + source read, deferred segment re-validation + writes) holds
//    GuestMemory::metadata_mutex (try-lock; busy = decline, so the renderer never waits for it). Every writer of the admitted
//    state takes that lock: HostObserver watches (MetadataPermit in the Session's watch/watch_poll/refresh_surface_watches),
//    raw CPU-dirty watches (watch_cpu_dirty/unwatch_cpu_dirty), and page-broker claim publication (GpuPages passes it to
//    PageBroker::acquire, held only while the claim bits are published, never across its wait). HostGuards belong to the
//    Session and change only on the RSX executor (faults are routed there by rsx_host_request), i.e. not during a fast path
//    except inside callbacks of reference rows, which the deferred re-validation covers. A publication therefore lands either
//    before admission (declined) or after the unit's last access.
//  * Execution uses the Ranges obtained by admission (review-warmup-blit-4 finding 2): no re-translation through gpu.io[] or
//    the map after admission, so an IO-map or permission change made by a callback of a later reference row leaves an earlier
//    segment writing where the reference's retained pixel Ranges write.
//  * Any decline happens before the first observable access, and the next path (finally the reference) starts from scratch with
//    its own callbacks and its own first fault.
//  * EXECUTION after admission is never caught or retried: a failure there (which admission rules out) propagates.
//  * A batch row segment committed after other accesses ran (reference rows, their callbacks and phase-B writes) re-validates
//    its destination first (Prepared::commit): callbacks may ADD interest, guards or claims. If anything changed, the segment's
//    pixels are written exactly like the reference's phase B (see Prepared); nothing is replayed.
// Under these conditions the reference's accesses of the same bytes invoke no callback either (whatever their order), the bytes
// read are the same (all source bytes are staged before the first write in both), and the written bytes land in distinct
// backing locations, so the final guest state is identical. Source bytes between taps may be read (never written) when they
// are mapped and unobserved; they influence nothing.
// LIMITATION (not proven): unsynchronized concurrent CPU writers. Another CPU thread storing into the transfer's source bytes
// while it runs is outside the equivalence above: a fast path reads each source byte once (one snapshot) where the reference may
// sample a byte for several taps at different times, and it writes in a different granularity. What is and is not established:
//  - Main-memory (XDR) sources: CBE Programming Handbook v1.1 (24 Apr 2007), sec. 7.7.2.2, PDF p. 191: "Inbound I/O accesses are
//    unordered relative to the PPE and SPEs". For a single byte, a racing store landing entirely before or after all of its
//    samples is plausibly a legal schedule. The Handbook does NOT establish that every deduplicated or reordered set of
//    accesses is equivalent to a permitted hardware execution: coherence and the listed ordering exceptions still constrain the
//    outcomes, and multi-byte/multi-tap results are not covered.
//  - RSX local-memory sources: sec. 7.7 (PDF p. 187) leaves ordering inside the I/O subsystem to that subsystem. No public
//    RSX/NV3089 per-sample ordering rule exists, so nothing positive is established for this domain.
// The fast paths therefore assume source stability during a transfer (games order such buffers with labels/semaphores, as the
// draw path's upload snapshots also assume, GuestMemory::snapshot). This is an assumption, not a hardware contract.
static std::uint64_t batch_executed=0;        // transfers completed by a batch path (diagnostics / differential test)
static std::uint64_t batch_copy_executed=0;   // ... of which by the run-wise identity copy
static std::uint64_t batch_tap_work=0;        // source taps / pixel runs enumerated by batch planning (bounded-work test)
static bool force_no_batch=[]{const char* v=std::getenv("ANYPS3_RSX_BLIT_BATCH");return v && std::string(v)=="0";}();
// Diagnostic (ANYPS3_RSX_BLIT_TRACE=3): the first 200 fast-path declines with their reason (and exception text).
static bool blit_decline(const char* why,const char* detail=""){
    static const bool trace=[]{const char* v=std::getenv("ANYPS3_RSX_BLIT_TRACE");return v && std::string(v)=="3";}();
    static unsigned printed=0;
    if(trace && printed<200){++printed;std::fprintf(stderr,"BLIT_DECLINE %s %s\n",why,detail);}
    return false;
}
struct Span {std::uint64_t at,end;};
// Appends [at,at+size) in planning order; joins the previous span when it starts inside it or at most `slack` bytes after it.
static void add_span(std::vector<Span>& spans,std::uint64_t at,std::uint64_t size,std::uint64_t slack){
    if(!spans.empty()){auto& last=spans.back();
        if(at>=last.at && at+size<=last.end)return;
        if(at>=last.end && at<=last.end+slack){last.end=at+size;return;}}
    spans.push_back({at,at+size});
}
// Sorted, merged intervals (gaps up to `slack` bytes joined) with the offset of each inside a packed snapshot.
struct Pieces {
    struct Item {std::uint64_t at,end;std::size_t offset;};
    std::vector<Item> items;std::size_t total=0;
    static constexpr std::size_t max_items=1u<<16,max_bytes=std::size_t(64)<<20;
    bool build(std::vector<Span>& spans,std::uint64_t slack){
        std::sort(spans.begin(),spans.end(),[](const Span& a,const Span& b){return a.at<b.at;});
        for(const auto& span:spans){
            if(!items.empty() && span.at<=items.back().end+slack){items.back().end=std::max(items.back().end,span.end);continue;}
            items.push_back({span.at,span.end,0});
            if(items.size()>max_items)return blit_decline("pieces items");}
        for(auto& item:items){item.offset=total;total+=item.end-item.at;if(total>max_bytes)return blit_decline("pieces bytes");}
        return true;
    }
    std::vector<Span> intervals()const{std::vector<Span> out;out.reserve(items.size());for(const auto& i:items)out.push_back({i.at,i.end});return out;}
    std::size_t find(std::uint64_t at)const{   // snapshot offset of byte `at`
        auto it=std::upper_bound(items.begin(),items.end(),at,[](std::uint64_t v,const Item& i){return v<i.at;});
        if(it==items.begin() || at>=(--it)->end)throw std::runtime_error("RSX blit batch byte outside its snapshot");
        return it->offset+(at-it->at);
    }
};
static bool admission_dynamic=false;   // the last decline came from observer interest or a guard (may vanish after an access)
static std::uint64_t prefix_escapes=0;   // transfers mixing reference rows and admitted batch row segments (test hook)
static constexpr std::uint64_t source_slack=256;   // unused source bytes a covering read may include (only when unobserved)
// Side-effect-free admission of `intervals` of one DMA context (see the contract above). `distinct`: destination intervals must
// not share backing bytes.
// Why touching host bytes [data,data+size) could have an effect besides the bytes themselves, or nullptr: observer interest
// (HostObserver, raw CPU-dirty watches), a HostGuard on the primary mapping (concurrent exact-byte accesses use the coherent alias
// on both paths and never fault), a page-broker claim (a brokered lease would run the coherence service, pump and wait). Pure.
static const char* observable(GuestMemory& m,const std::uint8_t* data,unsigned size,bool write){
    if(m.host_access_observer && (m.host_access_observer.interested(data,size) || m.raw_cpu_dirty_interested(data,size,write)))return "observed";
    const bool alias_access=m.concurrent() && m.host_access_observer.supports_exact_bytes.load(std::memory_order_acquire);
    if(!alias_access)for(const auto* guard=GuestMemory::HostGuard::head;guard;guard=guard->next)if(guard->touches_any(data,size))return "guarded";
    if(m.concurrent() && m.page_broker.enabled.load(std::memory_order_acquire) && !m.page_broker.owner_unclaimed(data,size))return "claimed";
    return nullptr;
}
// Side-effect-free admission of `intervals` of one DMA context (see the contract above): translation and permission only.
// GuestMemory::range(...,brokered=false) under ObserverPause enters the map reader gate and translates, but acquires no page-broker
// cell, runs no coherence service, pump or callback; a claimed page is declined (the reference then services it), never serviced
// here. Only failures of that pure translation (unmapped, permission, DMA addressing) are caught. `distinct`: destination
// intervals must not share backing bytes. `keep`: the admitted Ranges (what the reference's phase A would hold for these bytes).
static bool admit(PpuState& s,unsigned context,const std::vector<Span>& intervals,bool write,bool distinct,std::vector<GuestMemory::Range>* keep=nullptr){
    auto& m=s.memory;
    if(m.concurrent() && (m.renderer_enabled?!m.renderer_owner():!m.memory_owner()))return blit_decline("foreign observer owner");
    GuestMemory::ObserverPause pause(m);
    std::vector<std::pair<std::uintptr_t,std::uintptr_t>> hosts;
    for(const auto& interval:intervals){
        if(interval.end-interval.at>(UINT64_C(64)<<20))return blit_decline("interval size");
        const unsigned size=unsigned(interval.end-interval.at);
        GuestMemory::Range range;
        try{
            const auto addr=address(s.rsx,context,std::int64_t(interval.at),size);
            range=m.range(addr,size,false,false);              // access() acquires a read Range before a write Range
            if(write)range=m.range(addr,size,true,false);
        }catch(const std::exception& e){return blit_decline("admission fault",e.what());}
        for(const auto& part:range.parts){
            if(const char* why=observable(m,part.data,part.size,write)){admission_dynamic=true;return blit_decline(why);}
            if(distinct){const auto begin=reinterpret_cast<std::uintptr_t>(part.data);hosts.push_back({begin,begin+part.size});}
        }
        if(keep)keep->push_back(std::move(range));
    }
    if(distinct){
        std::sort(hosts.begin(),hosts.end());
        for(std::size_t i=1;i<hosts.size();++i)if(hosts[i].first<hosts[i-1].second)return blit_decline("host overlap");
    }
    return true;
}
// Stability scope of one fast-path unit (see the contract above): in concurrent memory the RSX executor try-locks the metadata
// lock that every publisher of watches and claims takes. Busy -> decline (the reference runs instead); the renderer never waits.
using StableScope=std::unique_lock<std::recursive_mutex>;
static bool stable_scope(GuestMemory& m,StableScope& scope){
    if(!m.concurrent())return true;
    if(m.renderer_enabled?!m.renderer_owner():!m.memory_owner())return blit_decline("foreign observer owner");
    scope=StableScope(m.metadata_mutex.value,std::try_to_lock);
    return scope.owns_lock() || blit_decline("metadata writer active");
}
// Test hook: called inside the stability scope at 0 = after a unit's admission (before its first access), 1 = after a deferred
// segment's re-validation (before its writes). A publication attempted from another thread here must wait for the scope.
static void (*stability_probe)(unsigned point)=nullptr;
// Row-wise SRCCOPY transfer: one Range per touched source row and per destination row instead of two per pixel (every pixel
// Range is a slow guest lease on the renderer thread). Linear images whose touched bytes overlap no bound tile of the same
// location; the colour arithmetic is the reference's. Rows are admitted whole (the covering span of the sampled columns).
static bool scaled_rows(PpuState& s,const Image& src,const Image& dst,unsigned src_format,unsigned dst_format,bool raw_copy,unsigned filter,
    std::int64_t dx,std::int64_t dy,std::int64_t u,std::int64_t v,unsigned ox,unsigned oy,unsigned x0,unsigned y0,unsigned x1,unsigned y1){
    if(src.swizzled || dst.swizzled || x0>=x1 || y0>=y1)return false;
    auto clamp_to=[](std::int64_t value,std::int64_t last){return std::clamp<std::int64_t>(value,0,last);};
    const std::int64_t xa=floor_fixed(u+std::int64_t(x0-ox)*dx),xb=floor_fixed(u+std::int64_t(x1-1-ox)*dx);
    const std::int64_t ya=floor_fixed(v+std::int64_t(y0-oy)*dy),yb=floor_fixed(v+std::int64_t(y1-1-oy)*dy);
    const std::int64_t extra=filter?1:0;
    const std::int64_t cx0=clamp_to(std::min(xa,xb),src.width-1),cx1=clamp_to(std::max(xa,xb)+extra,src.width-1);
    const std::int64_t cy0=clamp_to(std::min(ya,yb),src.height-1),cy1=clamp_to(std::max(ya,yb)+extra,src.height-1);
    const std::uint64_t rows=std::uint64_t(cy1-cy0+1),span=std::uint64_t(cx1-cx0+1)*src.bpp;
    const unsigned dst_span=(x1-x0)*dst.bpp,out_rows=y1-y0;
    if(rows*span>(UINT64_C(64)<<20) || std::uint64_t(out_rows)*dst_span>(UINT64_C(64)<<20) || dst.bpp!=dest_bpp(dst_format))return false;
    auto src_at=[&](std::int64_t row){return std::uint64_t(src.offset)+std::uint64_t(row)*src.pitch+std::uint64_t(cx0)*src.bpp;};
    auto dst_at=[&](unsigned y){return std::uint64_t(dst.offset)+std::uint64_t(y)*dst.pitch+std::uint64_t(x0)*dst.bpp;};
    const auto src_lo=src_at(cy0),src_hi=src_at(cy1)+span,dst_lo=dst_at(y0),dst_hi=dst_at(y1-1)+dst_span;
    if(src_hi>UINT32_MAX || dst_hi>UINT32_MAX)return false;
    for(const auto& tile:s.rsx.tiles){
        if(!tile.bound)continue;
        const std::uint64_t first=tile.offset,last=first+tile.size;
        if(tile.location==location(src.context) && src_lo<last && src_hi>first)return false;
        if(tile.location==location(dst.context) && dst_lo<last && dst_hi>first)return false;
    }
    std::vector<GuestMemory::Range> source_ranges,targets;
    {   // admission: the reference raises coordinate errors only for taps it computes; all of them lie in these rows.
        std::vector<Span> source_rows,dest_rows;
        for(std::int64_t row=cy0;row<=cy1;++row)source_rows.push_back({src_at(row),src_at(row)+span});
        for(unsigned y=y0;y<y1;++y)dest_rows.push_back({dst_at(y),dst_at(y)+dst_span});
        // Destination rows are written in raster order like the reference's pixels, so shared backing needs no check here.
        if(!admit(s,src.context,source_rows,false,false,&source_ranges) || !admit(s,dst.context,dest_rows,true,false,&targets))return false;
    }
    if(stability_probe)stability_probe(0);
    // Execution through the admitted Ranges: no catch from here on.
    std::vector<std::vector<std::uint8_t>> source(rows),output(out_rows);
    auto row_bytes=[&](std::int64_t row){auto& bytes=source[row-cy0];
        if(bytes.empty()){bytes.resize(span);source_ranges[std::size_t(row-cy0)].read(0,bytes.data(),unsigned(span));}
        return bytes.data();};
    auto sample=[&](std::int64_t x,std::int64_t y){x=clamp_to(x,src.width-1);y=clamp_to(y,src.height-1);
        const auto* p=row_bytes(y)+(x-cx0)*src.bpp;
        if(raw_copy)return Color{p[0],p[1],p[2],p[3]};
        return read(p,src_format);};
    for(unsigned y=y0;y<y1;++y){
        auto& row=output[y-y0];row.resize(dst_span);
        const auto fy=v+std::int64_t(y-oy)*dy,iy=floor_fixed(fy);
        for(unsigned x=x0;x<x1;++x){
            const auto fx=u+std::int64_t(x-ox)*dx,ix=floor_fixed(fx);
            Color c=sample(ix,iy);
            if(filter){
                const std::uint64_t a=fx-ix*1048576,b=fy-iy*1048576;
                const auto c10=sample(ix+1,iy),c01=sample(ix,iy+1),c11=sample(ix+1,iy+1);
                for(unsigned k=0;k<4;++k)c[k]=(std::uint64_t(c[k])*(1048576-a)*(1048576-b)+std::uint64_t(c10[k])*a*(1048576-b)+
                    std::uint64_t(c01[k])*(1048576-a)*b+std::uint64_t(c11[k])*a*b+(UINT64_C(1)<<39))>>40;
            }
            const auto bytes=packed(dst_format,c);std::copy_n(bytes.data(),dst.bpp,row.data()+std::size_t(x-x0)*dst.bpp);
        }
    }
    for(std::size_t i=0;i<targets.size();++i)targets[i].write(0,output[i].data(),dst_span);
    ++rows_executed;return true;
}
// Destination plan of a batch transfer: the byte offset and size of every pixel (or pixel run) the transfer may write, in raster
// order. Admission covers all of them (a superset when SRCCOPY_AND discards pixels later).
struct DestPlan {
    std::vector<Span> runs;   // sorted, adjacent ranges merged
    bool build(std::vector<Span> pieces){
        std::sort(pieces.begin(),pieces.end(),[](const Span& a,const Span& b){return a.at<b.at;});
        for(const auto& piece:pieces){
            if(!runs.empty()){
                if(piece.at<runs.back().end)return blit_decline("byte overlap");   // two output pixels on one byte: raster order decides
                if(piece.at==runs.back().end){runs.back().end=piece.end;continue;}
            }
            runs.push_back(piece);
            if(runs.size()>Pieces::max_items)return blit_decline("run count");
        }
        return true;
    }
};
struct Chunk {std::uint64_t at;const std::uint8_t* data;std::size_t size;};   // `size` bytes for destination byte offset `at`
// Reads the source pieces through the Ranges admission returned for them (one per piece, same order).
static void read_pieces(const Pieces& pieces,const std::vector<GuestMemory::Range>& ranges,std::vector<std::uint8_t>& snapshot){
    if(ranges.size()!=pieces.items.size())throw std::runtime_error("RSX blit batch source pieces without admitted Ranges");
    snapshot.resize(pieces.total);
    for(std::size_t i=0;i<ranges.size();++i){const auto& item=pieces.items[i];ranges[i].read(0,snapshot.data()+item.offset,unsigned(item.end-item.at));}
}
static std::uint64_t deferred_fallbacks=0;   // deferred batch segments written with the reference's phase-B writes (test hook)
// A sub-Range of an admitted Range: the Range the reference would have acquired for these bytes at the same point (same parts,
// owners, mapping ids and map epoch).
static GuestMemory::Range slice(const GuestMemory::Range& range,unsigned offset,unsigned count){
    GuestMemory::Range out;out.memory=range.memory;out.size=count;out.writable=range.writable;out.address=range.address+offset;
    out.epoch=std::uint64_t(range.epoch);
    for(const auto& part:range.parts){const auto begin=std::max(offset,part.offset),end=std::min(offset+count,part.offset+part.size);
        if(begin<end)out.parts.push_back({begin-offset,end-begin,part.data+(begin-part.offset),part.owner,part.mapping_id});}
    return out;
}
// The admitted destination Range covering [at,at+size): a slice of the admitted run that contains it.
static GuestMemory::Range admitted_slice(const std::vector<Span>& runs,const std::vector<GuestMemory::Range>& targets,std::uint64_t at,std::uint64_t size){
    auto it=std::upper_bound(runs.begin(),runs.end(),at,[](std::uint64_t v,const Span& r){return v<r.at;});
    if(it==runs.begin() || at+size>(--it)->end)throw std::runtime_error("RSX blit batch bytes outside their admitted destination");
    return slice(targets[std::size_t(it-runs.begin())],unsigned(at-it->at),unsigned(size));
}
// A batch transfer whose source has been read: its destination chunks (admitted, distinct bytes) wait for commit().
struct Prepared {
    std::vector<std::uint8_t> snapshot,bytes;std::vector<Chunk> chunks;bool copy=false;
    std::vector<Span> runs;std::vector<GuestMemory::Range> targets;   // admitted destination runs and their Ranges (sorted by offset)
    // Writes always go through the admitted destination Ranges (no re-translation). `deferred`: other accesses (reference rows,
    // their callbacks and writes) ran between admission and this commit. Callbacks can add observer interest, guards or claims,
    // so the commit takes a new stability scope and re-validates the retained Ranges inside it (pure, no translation); if the
    // scope is unavailable, any destination byte became observable or the map epoch moved, the chunks are written exactly as the
    // reference's phase B writes the same pixels from the Ranges its phase A acquired: pixel by pixel in raster order, a serial
    // single-mapping pixel through mark_write + direct copy, otherwise Range::write. Nothing is replayed or re-read.
    // A non-deferred commit runs inside the stability scope of its own admission (scaled()). Inside a scope no access can wait
    // for a claim (claimed bytes are declined and no claim can be published), so holding the lock never blocks a claim owner.
    void commit(PpuState& s,const Image& dst,bool deferred){
        if(deferred){
            bool written=false;
            {StableScope scope;   // released before the fallback: reference writes may wait for a claim (review-rsxw4-1 #1)
                if(stable_scope(s.memory,scope) && stable(s.memory)){if(stability_probe)stability_probe(1);write_runs();written=true;}}
            if(!written){reference_writes(s,dst.bpp);++deferred_fallbacks;}
        }else write_runs();
        ++batch_executed;if(copy)++batch_copy_executed;
    }
    bool stable(GuestMemory& m)const{
        for(const auto& target:targets){
            if(m.concurrent() && std::uint64_t(target.epoch)!=m.parallel->epoch)return false;
            for(const auto& part:target.parts)if(observable(m,part.data,part.size,true))return false;
        }
        return true;
    }
    // Admitted chunks (distinct, non-overlapping bytes): sorted, touching ones merged, one Range::write per merged run.
    void write_runs(){
        std::stable_sort(chunks.begin(),chunks.end(),[](const Chunk& a,const Chunk& b){return a.at<b.at;});
        struct Run {std::uint64_t at;std::size_t stage,size;};std::vector<Run> merged;std::vector<std::uint8_t> stage;
        for(const auto& chunk:chunks){
            if(!merged.empty() && chunk.at==merged.back().at+merged.back().size){merged.back().size+=chunk.size;stage.insert(stage.end(),chunk.data,chunk.data+chunk.size);continue;}
            if(!merged.empty() && chunk.at<merged.back().at+merged.back().size)throw std::runtime_error("RSX blit batch wrote one byte twice after admission");
            merged.push_back({chunk.at,stage.size(),chunk.size});stage.insert(stage.end(),chunk.data,chunk.data+chunk.size);
        }
        for(const auto& run:merged)admitted_slice(runs,targets,run.at,run.size).write(0,stage.data()+run.stage,unsigned(run.size));
    }
    void reference_writes(PpuState& s,unsigned bpp)const{
        auto& m=s.memory;
        for(const auto& chunk:chunks)for(std::size_t done=0;done<chunk.size;done+=bpp){   // chunks are in raster order
            const auto pixel=admitted_slice(runs,targets,chunk.at+done,bpp);
            if(!m.concurrent() && pixel.parts.size()==1){m.mark_write(pixel.parts[0].data,bpp);std::copy_n(chunk.data+done,bpp,pixel.parts[0].data);}
            else pixel.write(0,chunk.data+done,bpp);
        }
    }
};
// Pure byte copy: SRCCOPY, 1:1 unfiltered, identical byte layout on both sides (A8R8G8B8 -> A8R8G8B8, R5G6B5 -> R5G6B5, raw Y32),
// every source tap inside the image. Works on runs of consecutive pixels (Image::run) instead of single pixels.
static bool scaled_copy(PpuState& s,const Image& src,const Image& dst,unsigned src_format,unsigned dst_format,bool raw_copy,unsigned operation,unsigned filter,
    std::int64_t dx,std::int64_t dy,std::int64_t u,std::int64_t v,unsigned ox,unsigned oy,unsigned x0,unsigned y0,unsigned x1,unsigned y1,Prepared& out){
    if(operation!=3 || filter || dx!=1048576 || dy!=1048576 || (u&1048575) || (v&1048575) || src.bpp!=dst.bpp)return false;
    if(!raw_copy && !((src_format==3 && dst_format==10) || (src_format==7 && dst_format==4)))return false;
    struct Seg {std::uint64_t from,to;unsigned bytes;};std::vector<Seg> segments;std::vector<Span> spans,dest;
    Pieces pieces;DestPlan plan;
    try{   // planning: no guest access
        const std::int64_t sx=(u>>20)-ox,sy=(v>>20)-oy;   // source x = x + sx, source y = y + sy
        if(std::int64_t(x0)+sx<0 || std::int64_t(x1-1)+sx>=std::int64_t(src.width) || std::int64_t(y0)+sy<0 || std::int64_t(y1-1)+sy>=std::int64_t(src.height))return blit_decline("copy bounds");
        Image::Memo from_memo,to_memo;
        for(unsigned y=y0;y<y1;++y){
            for(unsigned x=x0;x<x1;){
                const unsigned left=x1-x,source_x=unsigned(std::int64_t(x)+sx),source_y=unsigned(std::int64_t(y)+sy);
                const unsigned n=std::min(src.run(s.rsx,source_x,source_y,left),dst.run(s.rsx,x,y,left));
                const auto from=src.locate(s.rsx,source_x,source_y,&from_memo),to=dst.locate(s.rsx,x,y,&to_memo);
                if(n>1){   // the last pixel of the run must validate too and sit exactly (n-1) pixels further on both sides
                    if(src.locate(s.rsx,source_x+n-1,source_y,&from_memo)!=from+std::uint64_t(n-1)*src.bpp ||
                       dst.locate(s.rsx,x+n-1,y,&to_memo)!=to+std::uint64_t(n-1)*dst.bpp)return blit_decline("copy run");
                }
                const unsigned bytes=n*src.bpp;
                if(from+bytes>UINT32_MAX || to+bytes>UINT32_MAX)return blit_decline("copy offset");
                segments.push_back({from,to,bytes});add_span(spans,from,bytes,0);dest.push_back({to,to+bytes});++batch_tap_work;
                if(segments.size()>(std::size_t(1)<<22))return blit_decline("copy segments");
                x+=n;
            }
        }
        if(segments.empty() || !pieces.build(spans,0) || !plan.build(dest))return false;
    }catch(const std::exception& e){return blit_decline("copy planning",e.what());}
    out=Prepared{};std::vector<GuestMemory::Range> sources;
    if(!admit(s,src.context,pieces.intervals(),false,false,&sources) || !admit(s,dst.context,plan.runs,true,true,&out.targets))return false;
    if(stability_probe)stability_probe(0);
    out.runs=plan.runs;out.copy=true;read_pieces(pieces,sources,out.snapshot);
    out.chunks.reserve(segments.size());
    for(const auto& segment:segments)out.chunks.push_back({segment.to,out.snapshot.data()+pieces.find(segment.from),segment.bytes});
    return true;
}
// Run-wise batch planning (fix7-stutter): the original level's 960x704 tiled colour buffer -> 512x352 nearest downscales cost
// ~15 ms each on the per-tap planner below (one Image::locate, span, snapshot lookup and destination chunk per tap/pixel).
// The tap set of a scaled transfer is a product: tapped source columns (clamped ix, and ix+1 when filtered) x tapped source rows,
// independent of each other. This planner addresses every tapped row once per Image::run (first and last pixel of the run
// locate()d, like scaled_copy) instead of once per tap, and the destination once per run, then computes the same colours in
// the same raster order with the same arithmetic. Spans and destination runs equal the per-tap planner's after its own merging
// (Pieces/DestPlan sort and join with the same slack), so admission, snapshot, commit and the deferred fallback are unchanged.
// unsupported: planning hit a case it does not prove (swizzled destination, a run whose last pixel is not where the run says, any
// addressing error, oversized tables) -> the per-tap planner below decides, including its declines and errors.
// ANYPS3_RSX_BLIT_RUNS=0 disables it (A/B).
enum class RunsResult {done,declined,unsupported};
static bool runs_enabled=[]{const char* v=std::getenv("ANYPS3_RSX_BLIT_RUNS");return !v || std::string(v)!="0";}();
static std::uint64_t runs_executed=0;   // transfers planned by scaled_runs (test hook)
// Geometry plans retain only DMA-relative offsets and interpolation weights. Never retain guest bytes, host pointers,
// Ranges, mapping/permission decisions or observer admission: every use below re-admits against live state and reads anew.
// The complete image/tile descriptors form the key; IO translations and local-memory bounds are checked by admit() each time.
struct RunsPlan {
    struct DestRun {std::uint64_t at;unsigned x,y,n;};
    std::vector<unsigned> kx,kx1,ky,ky1;
    std::vector<std::uint64_t> wa,wb;
    std::vector<std::uint32_t> tap_off;
    std::vector<DestRun> dest_runs;
    Pieces pieces;DestPlan destination;std::size_t columns=0;
    std::size_t bytes()const{
        return sizeof(*this)+(kx.capacity()+kx1.capacity()+ky.capacity()+ky1.capacity())*sizeof(unsigned)+
            (wa.capacity()+wb.capacity())*sizeof(std::uint64_t)+tap_off.capacity()*sizeof(std::uint32_t)+
            dest_runs.capacity()*sizeof(DestRun)+pieces.items.capacity()*sizeof(Pieces::Item)+destination.runs.capacity()*sizeof(Span);
    }
};
static bool runs_plan_cache_enabled=[]{const char* v=std::getenv("ANYPS3_RSX_BLIT_PLAN_CACHE");return !v || std::string(v)!="0";}();
static thread_local std::uint64_t runs_plan_hits=0,runs_plan_misses=0;
struct RunsPlanCache {
    struct Entry {std::vector<std::uint64_t> key;std::shared_ptr<RunsPlan> plan;std::size_t cost;std::uint64_t used;};
    static constexpr std::size_t max_bytes=32u<<20;
    static inline const std::size_t max_entries=[]{const char* v=std::getenv("ANYPS3_RSX_BLIT_PLAN_ENTRIES");if(!v)return std::size_t(64);const auto n=std::stoul(v);if(!n || n>256)throw std::runtime_error("invalid plan entry limit");return std::size_t(n);}();
    std::vector<Entry> entries;std::size_t bytes=0;std::uint64_t clock=0;
    std::shared_ptr<RunsPlan> find(const std::vector<std::uint64_t>& key){
        if(runs_plan_cache_enabled)for(auto& e:entries)if(e.key==key){e.used=++clock;++runs_plan_hits;return e.plan;}
        return {};
    }
    void insert(std::vector<std::uint64_t> key,const std::shared_ptr<RunsPlan>& plan){
        if(!runs_plan_cache_enabled)return;
        const auto cost=plan->bytes()+key.capacity()*sizeof(std::uint64_t)+sizeof(Entry);
        if(cost>max_bytes)return;
        while(!entries.empty() && (entries.size()>=max_entries || bytes+cost>max_bytes)){
            auto old=std::min_element(entries.begin(),entries.end(),[](const Entry& a,const Entry& b){return a.used<b.used;});
            bytes-=old->cost;entries.erase(old);
        }
        entries.push_back({std::move(key),plan,cost,++clock});bytes+=cost;
    }
};
static thread_local RunsPlanCache runs_plan_cache;
static std::vector<std::uint64_t> runs_plan_key(const NativeRsx& gpu,const Image& src,const Image& dst,unsigned filter,
    std::int64_t dx,std::int64_t dy,std::int64_t u,std::int64_t v,unsigned ox,unsigned oy,unsigned x0,unsigned y0,unsigned x1,unsigned y1){
    std::vector<std::uint64_t> key{filter,std::uint64_t(dx),std::uint64_t(dy),std::uint64_t(u),std::uint64_t(v),ox,oy,x0,y0,x1,y1};
    for(const auto* i:{&src,&dst})key.insert(key.end(),{i->context,i->offset,i->pitch,i->bpp,i->width,i->height,i->log_w,i->log_h,std::uint64_t(i->swizzled)});
    for(const auto& t:gpu.tiles)key.insert(key.end(),{std::uint64_t(t.bound),t.location,t.offset,t.size,t.pitch,t.compression,t.base,t.bank,t.range_word,t.format_word});
    return key;
}
static RunsResult scaled_runs(PpuState& s,const Image& src,const Image& dst,unsigned src_format,unsigned dst_format,bool raw_copy,unsigned operation,unsigned filter,
    std::int64_t dx,std::int64_t dy,std::int64_t u,std::int64_t v,unsigned ox,unsigned oy,unsigned x0,unsigned y0,unsigned x1,unsigned y1,Prepared& out){
    if(!runs_enabled || src.swizzled || dst.swizzled || x0>=x1 || y0>=y1)return RunsResult::unsupported;
    const unsigned per_pixel=filter?4:1;const std::uint64_t out_pixels=std::uint64_t(x1-x0)*(y1-y0);
    if(out_pixels*per_pixel>(UINT64_C(1)<<22))return RunsResult::unsupported;   // the per-tap planner declines ("tap budget")
    if(dst.bpp!=dest_bpp(dst_format))return RunsResult::unsupported;
    const unsigned W=x1-x0,H=y1-y0;
    auto key=runs_plan_key(s.rsx,src,dst,filter,dx,dy,u,v,ox,oy,x0,y0,x1,y1);
    auto data=runs_plan_cache.find(key);
    if(!data){
        ++runs_plan_misses;data=std::make_shared<RunsPlan>();
        auto clamp_to=[](std::int64_t value,std::int64_t last){return std::clamp<std::int64_t>(value,0,last);};
        // Per output column / row: tap indices into the tapped column / row lists and the filter weights.
        std::vector<unsigned> cols,rows;
        auto& kx=data->kx;auto& kx1=data->kx1;auto& ky=data->ky;auto& ky1=data->ky1;auto& wa=data->wa;auto& wb=data->wb;
        kx.resize(W);kx1.resize(W);ky.resize(H);ky1.resize(H);wa.resize(W);wb.resize(H);
        std::vector<std::uint32_t> col_value(W),col_value1(W),row_value(H),row_value1(H);
        for(unsigned i=0;i<W;++i){const auto fx=u+std::int64_t(x0+i-ox)*dx,ix=floor_fixed(fx);
            col_value[i]=unsigned(clamp_to(ix,src.width-1));col_value1[i]=unsigned(clamp_to(ix+1,src.width-1));wa[i]=std::uint64_t(fx-ix*1048576);
            cols.push_back(col_value[i]);if(filter)cols.push_back(col_value1[i]);}
        for(unsigned j=0;j<H;++j){const auto fy=v+std::int64_t(y0+j-oy)*dy,iy=floor_fixed(fy);
            row_value[j]=unsigned(clamp_to(iy,src.height-1));row_value1[j]=unsigned(clamp_to(iy+1,src.height-1));wb[j]=std::uint64_t(fy-iy*1048576);
            rows.push_back(row_value[j]);if(filter)rows.push_back(row_value1[j]);}
        for(auto* list:{&cols,&rows}){std::sort(list->begin(),list->end());list->erase(std::unique(list->begin(),list->end()),list->end());}
        const std::size_t C=cols.size(),R=rows.size();data->columns=C;
        if(C*R>(std::size_t(1)<<22))return RunsResult::unsupported;
        auto index=[](const std::vector<unsigned>& list,unsigned value){return unsigned(std::lower_bound(list.begin(),list.end(),value)-list.begin());};
        for(unsigned i=0;i<W;++i){kx[i]=index(cols,col_value[i]);kx1[i]=index(cols,col_value1[i]);}
        for(unsigned j=0;j<H;++j){ky[j]=index(rows,row_value[j]);ky1[j]=index(rows,row_value1[j]);}
        std::vector<std::uint32_t> tap_at(C*R);std::vector<Span> spans,dest;auto& pieces=data->pieces;auto& plan=data->destination;
        auto& dest_runs=data->dest_runs;
        try{   // planning: no guest access
            Image::Memo source_memo,dest_memo;
            for(std::size_t r=0;r<R;++r){const unsigned y=rows[r];
                for(std::size_t k=0;k<C;){const unsigned c=cols[k];
                    const unsigned n=src.run(s.rsx,c,y,cols.back()-c+1);
                    const auto base=src.locate(s.rsx,c,y,&source_memo);
                    if(n>1 && src.locate(s.rsx,c+n-1,y,&source_memo)!=base+std::uint64_t(n-1)*src.bpp)return RunsResult::unsupported;
                    for(;k<C && cols[k]<c+n;++k){const auto at=base+std::uint64_t(cols[k]-c)*src.bpp;
                        if(at>UINT32_MAX-4)return RunsResult::unsupported;
                        tap_at[r*C+k]=std::uint32_t(at);add_span(spans,at,src.bpp,source_slack);++batch_tap_work;}
                }
            }
            for(unsigned y=y0;y<y1;++y)for(unsigned x=x0;x<x1;){
                const unsigned n=dst.run(s.rsx,x,y,x1-x);const auto at=dst.locate(s.rsx,x,y,&dest_memo);
                if(n>1 && dst.locate(s.rsx,x+n-1,y,&dest_memo)!=at+std::uint64_t(n-1)*dst.bpp)return RunsResult::unsupported;
                if(at+std::uint64_t(n-1)*dst.bpp>UINT32_MAX-4)return RunsResult::unsupported;
                dest_runs.push_back({at,x,y,n});dest.push_back({at,at+std::uint64_t(n)*dst.bpp});x+=n;
            }
            if(!pieces.build(spans,source_slack) || !plan.build(std::move(dest)))return RunsResult::declined;
        }catch(const std::exception&){return RunsResult::unsupported;}
        // Snapshot offset of every tap (pieces.find, with the last piece as a cursor).
        auto& tap_off=data->tap_off;tap_off.resize(C*R);std::size_t item=0;
        for(std::size_t t=0;t<tap_off.size();++t){const auto at=tap_at[t];
            if(item<pieces.items.size() && at>=pieces.items[item].at && at+src.bpp<=pieces.items[item].end){tap_off[t]=std::uint32_t(pieces.items[item].offset+(at-pieces.items[item].at));continue;}
            tap_off[t]=std::uint32_t(pieces.find(at));
            item=std::size_t(std::upper_bound(pieces.items.begin(),pieces.items.end(),std::uint64_t(at),[](std::uint64_t value,const Pieces::Item& i){return value<i.at;})-pieces.items.begin())-1;
        }
        runs_plan_cache.insert(std::move(key),data);
    }
    const auto& pieces=data->pieces;const auto& plan=data->destination;
    const auto& kx=data->kx;const auto& kx1=data->kx1;const auto& ky=data->ky;const auto& ky1=data->ky1;
    const auto& wa=data->wa;const auto& wb=data->wb;const auto& tap_off=data->tap_off;const auto& dest_runs=data->dest_runs;
    const auto C=data->columns;
    out=Prepared{};std::vector<GuestMemory::Range> sources;
    if(!admit(s,src.context,pieces.intervals(),false,false,&sources) || !admit(s,dst.context,plan.runs,true,true,&out.targets))return RunsResult::declined;
    if(stability_probe)stability_probe(0);
    out.runs=plan.runs;auto& snapshot=out.snapshot;auto& bytes=out.bytes;read_pieces(pieces,sources,snapshot);
    bytes.resize(out_pixels*dst.bpp);std::size_t used=0;
    struct Pending {std::uint64_t at;std::size_t offset,size;};std::vector<Pending> pending;pending.reserve(dest_runs.size());
    {   // colours in raster order (the reference's order); zero-alpha pixels of SRCCOPY_AND are not written
        auto sample=[&](unsigned r,unsigned k){const auto* p=snapshot.data()+tap_off[std::size_t(r)*C+k];
            if(raw_copy)return Color{p[0],p[1],p[2],p[3]};
            return read(p,src_format);};
        for(const auto& run:dest_runs){const unsigned j=run.y-y0;bool open=false;
            for(unsigned i=0;i<run.n;++i){const unsigned col=run.x+i-x0;
                Color c=sample(ky[j],kx[col]);
                if(filter){
                    const std::uint64_t a=wa[col],b=wb[j];
                    const auto c10=sample(ky[j],kx1[col]),c01=sample(ky1[j],kx[col]),c11=sample(ky1[j],kx1[col]);
                    for(unsigned q=0;q<4;++q)c[q]=(std::uint64_t(c[q])*(1048576-a)*(1048576-b)+std::uint64_t(c10[q])*a*(1048576-b)+
                        std::uint64_t(c01[q])*(1048576-a)*b+std::uint64_t(c11[q])*a*b+(UINT64_C(1)<<39))>>40;
                }
                if(operation==0 && !c[0]){open=false;continue;}
                const auto packed_color=packed(dst_format,c);std::copy_n(packed_color.data(),dst.bpp,bytes.data()+used);
                if(open)pending.back().size+=dst.bpp;else{pending.push_back({run.at+std::uint64_t(i)*dst.bpp,used,dst.bpp});open=true;}
                used+=dst.bpp;
            }
        }
    }
    out.chunks.reserve(pending.size());
    for(const auto& p:pending)out.chunks.push_back({p.at,bytes.data()+p.offset,p.size});
    ++runs_executed;return RunsResult::done;
}
static bool scaled_batch(PpuState& s,const Image& src,const Image& dst,unsigned src_format,unsigned dst_format,bool raw_copy,unsigned operation,unsigned filter,
    std::int64_t dx,std::int64_t dy,std::int64_t u,std::int64_t v,unsigned ox,unsigned oy,unsigned x0,unsigned y0,unsigned x1,unsigned y1,Prepared& out){
    if(scaled_copy(s,src,dst,src_format,dst_format,raw_copy,operation,filter,dx,dy,u,v,ox,oy,x0,y0,x1,y1,out))return true;
    switch(scaled_runs(s,src,dst,src_format,dst_format,raw_copy,operation,filter,dx,dy,u,v,ox,oy,x0,y0,x1,y1,out)){
        case RunsResult::done:return true;
        case RunsResult::declined:return false;
        case RunsResult::unsupported:break;
    }
    if(x0>=x1 || y0>=y1)return false;
    const unsigned per_pixel=filter?4:1;const std::uint64_t out_pixels=std::uint64_t(x1-x0)*(y1-y0);
    if(out_pixels*per_pixel>(UINT64_C(1)<<22))return blit_decline("tap budget");   // planning tables are bounded by the taps used
    std::vector<std::uint32_t> tap_at,dst_at;std::vector<Span> spans,dest;Pieces pieces;DestPlan plan;
    auto clamp_to=[](std::int64_t value,std::int64_t last){return std::clamp<std::int64_t>(value,0,last);};
    try{   // planning: no guest access
        if(dst.bpp!=dest_bpp(dst_format))return blit_decline("dst bpp");
        tap_at.reserve(out_pixels*per_pixel);dst_at.reserve(out_pixels);dest.reserve(out_pixels);
        Image::Memo source_memo,dest_memo;
        auto tap=[&](std::int64_t x,std::int64_t y){
            const auto at=src.locate(s.rsx,unsigned(clamp_to(x,src.width-1)),unsigned(clamp_to(y,src.height-1)),&source_memo);
            if(at>UINT32_MAX-4)throw std::runtime_error("RSX blit batch source offset");
            tap_at.push_back(std::uint32_t(at));add_span(spans,at,src.bpp,source_slack);++batch_tap_work;};
        for(unsigned y=y0;y<y1;++y)for(unsigned x=x0;x<x1;++x){
            const auto fx=u+std::int64_t(x-ox)*dx,fy=v+std::int64_t(y-oy)*dy;
            const auto ix=floor_fixed(fx),iy=floor_fixed(fy);
            tap(ix,iy);
            if(filter){tap(ix+1,iy);tap(ix,iy+1);tap(ix+1,iy+1);}
            const auto at=dst.locate(s.rsx,x,y,&dest_memo);
            if(at>UINT32_MAX-4)return blit_decline("dst offset");
            dst_at.push_back(std::uint32_t(at));dest.push_back({at,at+dst.bpp});
        }
        if(!pieces.build(spans,source_slack) || !plan.build(std::move(dest)))return false;
    }catch(const std::exception& e){return blit_decline("planning",e.what());}
    out=Prepared{};std::vector<GuestMemory::Range> sources;
    if(!admit(s,src.context,pieces.intervals(),false,false,&sources) || !admit(s,dst.context,plan.runs,true,true,&out.targets))return false;
    if(stability_probe)stability_probe(0);
    out.runs=plan.runs;auto& snapshot=out.snapshot;auto& bytes=out.bytes;read_pieces(pieces,sources,snapshot);
    bytes.reserve(out_pixels*dst.bpp);std::vector<std::uint64_t> where;
    {   // colours in raster order (the reference's order); zero-alpha pixels of SRCCOPY_AND are not written
        std::size_t next_tap=0,pixel=0;
        auto sample=[&](){const auto* p=snapshot.data()+pieces.find(tap_at[next_tap++]);
            if(raw_copy)return Color{p[0],p[1],p[2],p[3]};
            return read(p,src_format);};
        for(unsigned y=y0;y<y1;++y)for(unsigned x=x0;x<x1;++x,++pixel){
            const auto fx=u+std::int64_t(x-ox)*dx,fy=v+std::int64_t(y-oy)*dy;
            const auto ix=floor_fixed(fx),iy=floor_fixed(fy);
            Color c=sample();
            if(filter){
                const std::uint64_t a=fx-ix*1048576,b=fy-iy*1048576;
                const auto c10=sample(),c01=sample(),c11=sample();
                for(unsigned k=0;k<4;++k)c[k]=(std::uint64_t(c[k])*(1048576-a)*(1048576-b)+std::uint64_t(c10[k])*a*(1048576-b)+
                    std::uint64_t(c01[k])*(1048576-a)*b+std::uint64_t(c11[k])*a*b+(UINT64_C(1)<<39))>>40;
            }
            if(operation==0 && !c[0])continue;
            const auto packed_color=packed(dst_format,c);
            where.push_back(dst_at[pixel]);bytes.insert(bytes.end(),packed_color.data(),packed_color.data()+dst.bpp);
        }
    }
    out.chunks.reserve(where.size());
    for(std::size_t i=0;i<where.size();++i)out.chunks.push_back({where[i],bytes.data()+i*dst.bpp,dst.bpp});
    return true;
}
#ifdef ANYPS3_RSX_VK
// Complete nearest copies whose source bytes already live in a D24S8 image, or in a 32-bit colour image (also a rectangle of it).
// No bind_target here: a source read must not request write permission or mark
// reservations. Pure fresh mappings and the current tile are checked each time.
static bool scaled_depth_gpu(PpuState& s,const Image& src,const Image& dst,unsigned dx,unsigned dy,bool filter){
    const char* setting=std::getenv("ANYPS3_RSX_GPU_SCALED_DEPTH");
    if(setting && std::strcmp(setting,"0") && std::strcmp(setting,"1"))throw std::runtime_error("invalid ANYPS3_RSX_GPU_SCALED_DEPTH");
    if(setting && !std::strcmp(setting,"0"))return false;
    if(!s.rsx.graphics_session || src.context!=0xfeed0000 || dst.context!=0xfeed0000 ||
       src.bpp!=4 || dst.bpp!=4 || src.swizzled || dst.swizzled || dst.pitch!=dst.width*4)return false;
    auto& session=*static_cast<rsxgraphics::Session*>(s.rsx.graphics_session);auto& m=s.memory;
    auto decline=[](const char* why){if(rsxgraphics::fallback_stats().enabled)++rsxgraphics::fallback_stats().paths[std::string("scaled_depth_decline_")+why];return false;};
    // Each retry follows one submission (capacity) or one release of older destination layouts.
    for(bool recycled=false,released=false;;){
        StableScope stability;if(!stable_scope(m,stability))return false;
        if(!session.observer_installed || session.previous_observer ||
           m.host_access_observer.lifetime.load(std::memory_order_acquire)!=session.observer_lifetime)return decline("observer");
        std::optional<GuestMemory::ObserverPause> pause;pause.emplace(m);
        auto target=[&](const Image& image,bool write,rsxdraw::Target& t){
            const auto span=std::uint64_t(image.height-1)*image.pitch+image.width*4ull;
            if(!image.width || !image.height || image.offset%4 || image.pitch%4 || image.pitch<image.width*4 || span>UINT32_MAX)return false;
            t.offset=t.base_offset=image.offset;t.pitch=image.pitch;t.bpp=4;
            std::uint64_t bytes=span;
            for(const auto& tile:s.rsx.tiles)if(tile.bound && tile.location==0 && image.offset<std::uint64_t(tile.offset)+tile.size && tile.offset<image.offset+span){
                if(write || t.tile || image.offset<tile.offset || image.offset+span>std::uint64_t(tile.offset)+tile.size || tile.pitch!=image.pitch)return false;
                if(tile.compression!=0 && tile.compression!=7 && (tile.compression<9 || tile.compression>12))return false;
                t.tile=&tile;t.base_offset=tile.offset;bytes=tile.size;
            }
            try{const auto ea=address(s.rsx,image.context,t.base_offset,bytes);
                auto range=m.range(ea,unsigned(bytes),false,false);
                if(write)range=m.range(ea,unsigned(bytes),true,false);
                if(range.parts.size()!=1)return false;
                t.mapping=std::make_shared<GuestMemory::Range>(std::move(range));t.base=t.mapping->parts[0].data;
            }catch(const std::runtime_error&){return false;} // pure admission only; no callbacks or GPU work
            const auto& part=t.mapping->parts[0];
            if(session.label_overlap(part.data,part.size) || m.raw_cpu_dirty_interested(part.data,part.size,write))return false;
            if(m.concurrent() && m.page_broker.enabled.load(std::memory_order_acquire) && !m.page_broker.owner_unclaimed(part.data,part.size))return false;
            for(const auto* guard=GuestMemory::HostGuard::head;guard;guard=guard->next)
                if(guard!=&session.guard && guard->touches_any(part.data,part.size))return false;
            if(write){
                if(m.concurrent()){
                    auto found=m.parallel->backings.find(part.owner.get());if(found==m.parallel->backings.end())return false;
                    auto backing=found->second.lock();if(!backing)return false;
                    const auto first=(part.data-part.owner->data())/128,last=(part.data-part.owner->data()+part.size-1)/128;
                    for(auto i=first;i<=last;++i)if(backing->tracked[i].load(std::memory_order_acquire))return false;
                }else{const auto first=reinterpret_cast<std::uintptr_t>(part.data)/128,last=(reinterpret_cast<std::uintptr_t>(part.data)+part.size-1)/128;
                    for(auto line=first;line<=last;++line)if(m.write_versions.find_line(line))return false;}
            }
            return true;
        };
        rsxdraw::Target from,to;if(!target(src,false,from) || !target(dst,true,to))return decline("mapping_interest");
        const auto a=reinterpret_cast<std::uintptr_t>(from.base),c=reinterpret_cast<std::uintptr_t>(to.base);
        if(a<c+to.mapping->size && c<a+from.mapping->size)return decline("alias");
        std::size_t source=SIZE_MAX,destination=SIZE_MAX;NativeVulkan::GraphicsRegion region{0,0,src.width,src.height};
        // The level copies its tiled 960x704 colour buffer in short effects; a readback for each one stalled this thread for 4-12 ms.
        // Rows and columns of one tile/pitch are linear in the logical offset, so a rectangle keeps its position in the image.
        auto colour=[&](const rsxgraphics::Surface& surface){const auto& t=surface.target;
            if(surface.depth || surface.partial || surface.samples!=1 || surface.format!=8 || !surface.image || !NativeVulkan::graphics_rgba8(*surface.image) ||
               !surface.protectable || !surface.exposed.empty() || t.swizzle_width || t.bpp!=4 || t.pitch!=from.pitch || (from.tile && t.base_offset!=from.base_offset) ||
               bool(t.tile)!=bool(from.tile) || t.offset>from.offset)return false;
            if(from.tile){const auto& old=*t.tile;const auto& tile=*from.tile;
                if(old.offset!=tile.offset || old.pitch!=tile.pitch || old.size!=tile.size || old.bank!=tile.bank || old.bound!=tile.bound || old.location!=tile.location ||
                   old.compression!=tile.compression || old.base!=tile.base || old.range_word!=tile.range_word || old.format_word!=tile.format_word)return false;}
            if(!t.mapping || t.mapping->parts.size()!=1 || t.mapping->parts[0].data-t.base_offset!=from.mapping->parts[0].data-from.base_offset)return false;
            const auto delta=from.offset-t.offset,y=delta/from.pitch,x=delta%from.pitch/4;
            if(x+std::uint64_t(src.width)>surface.width || y+std::uint64_t(src.height)>surface.height)return false;
            region.x=x;region.y=y;return true;};
        bool colour_source=false;
        for(std::size_t i=0;i<session.surfaces.size();++i)if(colour(session.surfaces[i])){if(source!=SIZE_MAX)return decline("source_layout");source=i;colour_source=true;}
        const unsigned format=colour_source?8:2;
        auto stored=[&](const rsxgraphics::Surface& surface){return colour_source?NativeVulkan::graphics_rgba8(*surface.image):surface.image->format==VK_FORMAT_D24_UNORM_S8_UINT;};
        for(std::size_t i=0;i<session.surfaces.size();++i){const auto& surface=session.surfaces[i];
            if(surface.same(from,src.width,src.height,1,2,true)){
                if(source!=SIZE_MAX || surface.partial || !surface.protectable || !surface.exposed.empty() || !surface.image || surface.image->format!=VK_FORMAT_D24_UNORM_S8_UINT)return decline("source_layout");
                if(from.tile){const auto& old=*surface.target.tile;const auto& tile=*from.tile;
                    if(old.bound!=tile.bound || old.location!=tile.location || old.compression!=tile.compression || old.base!=tile.base || old.range_word!=tile.range_word || old.format_word!=tile.format_word)return decline("tile_changed");}
                source=i;
            }
            if(surface.overlaps(to.base,to.mapping->size)){
                if(colour_source && !surface.same(to,dst.width,dst.height,1,format,false))continue;   // released below
                if(destination!=SIZE_MAX || !surface.same(to,dst.width,dst.height,1,format,!colour_source) || surface.partial ||
                   !surface.protectable || !surface.exposed.empty() || !surface.image || !stored(surface))return decline("destination_layout");
                destination=i;
            }
        }
        if(source==SIZE_MAX)return decline("source_missing");
        if(filter && !colour_source)return decline("filter");
        // Another owner of source bytes. A colour source may leave remainders of older layouts elsewhere in its tile, so only the
        // bytes the source itself holds are compared.
        for(std::size_t i=0;i<session.surfaces.size();++i)if(i!=source){
            if(!colour_source){if(session.surfaces[i].overlaps(from.base,from.mapping->size))return decline("source_alias");continue;}
            for(const auto& span:session.surfaces[source].physical)if(session.surfaces[i].overlaps(reinterpret_cast<const void*>(span.begin),span.end-span.begin))return decline("source_alias");}
        // The level reuses one buffer for sections of different widths. As in bind(), an older layout of these bytes is written
        // back once and dropped; the CPU path would read the source back for this and every later copy instead.
        if(colour_source){
            auto stale=[&](const rsxgraphics::Surface& surface){return surface.overlaps(to.base,to.mapping->size) && !surface.same(to,dst.width,dst.height,1,format,false);};
            std::vector<GuestMemory::HostGuard::Span> affected;bool any=false;
            for(const auto& surface:session.surfaces)if(stale(surface)){any=true;if(!surface.physical.empty())affected.push_back(surface.physical.front());}
            if(any){
                if(released)return decline("destination_layout");
                released=true;pause.reset();if(stability.owns_lock())stability.unlock();
                for(const auto& span:affected)session.flush(true,reinterpret_cast<const void*>(span.begin),span.end-span.begin,"surface_alias");
                session.surfaces.erase(std::remove_if(session.surfaces.begin(),session.surfaces.end(),stale),session.surfaces.end());session.refresh_surface_watches();continue;}
        }
        auto& vk=session.vk;const auto scale=vk.graphics_render_scale;
        const auto factor=scale>1?1+scale*scale:1;
        const auto required=vk.graphics_scaled_depth_budget(src.width,src.height,dst.width,dst.height);
        if(required>session.batch->capacity || (std::uint64_t(dst.width)*scale-1)*dx>UINT32_MAX ||
           (std::uint64_t(dst.height)*scale-1)*dy>UINT32_MAX)return decline("size");
        if(session.batch->used+required>session.batch->capacity){
            if(recycled)return decline("capacity");
            recycled=true;
            // Submission/recycling can wait. Drop metadata before it and redo
            // every admission/identity test afterwards; never reuse these pins.
            pause.reset();if(stability.owns_lock())stability.unlock();session.submit_async("scaled_depth_capacity");continue;
        }
        std::optional<rsxgraphics::Surface> created;
        if(destination==SIZE_MAX){
            if(session.surfaces.size()>=64)return decline("surface_budget");
            std::uint64_t resident=0;for(const auto& surface:session.surfaces)resident+=surface.image->memory_bytes;
            if(resident+std::uint64_t(dst.width)*dst.height*4*factor>256*1024*1024ull*factor)return decline("surface_budget");
            created.emplace(rsxgraphics::Surface{to,dst.width,dst.height,1,format,!colour_source,false,{},{}});
            session.prepare_protection(*created);
            if(!created->protectable || !created->exposed.empty())return decline("destination_protection");
            created->image=session.surface_image(colour_source?VK_FORMAT_R8G8B8A8_UNORM:VK_FORMAT_D24_UNORM_S8_UINT,dst.width,dst.height,1,!colour_source);
        }
        const auto input=session.surfaces[source].image;
        auto& output=created?*created:session.surfaces[destination];
        if(!vk.graphics_scaled_bytes(*session.batch,input,output.image,dx,dy,region,filter))return decline("device_bounds");
        // The destination now owns the copied bytes. CPU/texture consumers use
        // the same dirty-image watches and flush path as an ordinary RSX draw.
        output.target.mapping=to.mapping;output.target.base=to.base;output.last_use=++session.resource_clock;
        session.dirty_surface(output);
        if(created){session.surfaces.push_back(std::move(*created));session.refresh_surface_watches();}
        if(rsxgraphics::fallback_stats().enabled)++rsxgraphics::fallback_stats().paths[colour_source?"scaled_colour_gpu":"scaled_depth_gpu"];
        return true;
    }
}
#endif
static void scaled(PpuState& s,unsigned point){
    auto& gpu=s.rsx;
    const auto clip=state(gpu,0xc30c),out=state(gpu,0xc314);
    // Empty transfers are documented and need no surface or source mapping.
    if(!(clip&0xffff) || !(clip>>16) || !(out&0xffff) || !(out>>16))return;
    const auto operation=state(gpu,0xc304),conversion=get(gpu,0xc2fc,1);
    validate_operation(gpu,operation,0xc188);
    const auto src_format=state(gpu,0xc300),in_size=state(gpu,0xc400),in_format=state(gpu,0xc404);
    Image src;src.width=in_size&0xffff;src.height=in_size>>16;src.bpp=source_bpp(src_format);
    src.pitch=in_format&0xffff;if(!src.pitch)src.pitch=src.width*src.bpp;
    if(!src.width || !src.height || src.width>4096 || src.height>4096 || src.pitch<src.width*src.bpp)
        throw std::runtime_error("invalid NV3089 input image size/pitch");
    const auto origin=(in_format>>16)&255,filter=in_format>>24;
    if((origin!=1 && origin!=2) || filter>1)throw std::runtime_error("unsupported NV3089 origin/interpolation");
    const std::int64_t dx=std::int32_t(state(gpu,0xc318)),dy=std::int32_t(state(gpu,0xc31c));
    if(!dx || !dy)throw std::runtime_error("invalid NV3089 scale factor");
    src.context=state(gpu,0xc184);src.offset=state(gpu,0xc408);
    const auto out_point=state(gpu,0xc310),clip_point=state(gpu,0xc308);
    const unsigned ox=out_point&0xffff,oy=out_point>>16,ow=out&0xffff,oh=out>>16;
    if(std::uint64_t(ox)+ow>4096 || std::uint64_t(oy)+oh>4096)throw std::runtime_error("NV3089 output image too large");
    const unsigned x0=std::max(ox,clip_point&0xffff),y0=std::max(oy,clip_point>>16);
    const unsigned x1=std::min(ox+ow,(clip_point&0xffff)+(clip&0xffff)),y1=std::min(oy+oh,(clip_point>>16)+(clip>>16));
    if(x0>=x1 || y0>=y1)return;
    unsigned dst_format=0;const auto dst=destination(gpu,state(gpu,0xc198),ox+ow,oy+oh,dst_format);
    validate_conversion(conversion,dst_format,src_format,filter!=0);
    // Y32 is untyped data. The source-format override in the surface path
    // preserves all bits; do not invent luminance or interpolate opaque words.
    const bool raw_copy=dst_format==11;
    if(raw_copy && (src.bpp!=4 || filter || operation!=3))
        throw std::runtime_error("NV3089 Y32 requires unfiltered 32-bit SRCCOPY");
    const std::int64_t u=std::int64_t(point&0xffff)*65536-(origin==1?524288:0);
    const std::int64_t v=std::int64_t(point>>16)*65536-(origin==1?524288:0);
#ifdef ANYPS3_RSX_VK
    if(operation==3 && dx>0 && dy>0 && u==0 && v==0 && src_format==3 && dst_format==10 &&
       ox==0 && oy==0 && x0==0 && y0==0 && x1==ow && y1==oh && scaled_depth_gpu(s,src,dst,unsigned(dx),unsigned(dy),filter!=0)){
        ::RsxPerfCounters::add(::RsxPerfCounters::blit_calls);::RsxPerfCounters::add(::RsxPerfCounters::blit_gpu);
        ::RsxPerfCounters::add(::RsxPerfCounters::blit_pixels,std::uint64_t(ow)*oh);return;
    }
    // Bounded, opt-in metadata only. Identify the real resident layout before adding a GPU scaled-copy path.
    static const unsigned surface_trace_limit=[]{const char* v=std::getenv("ANYPS3_RSX_BLIT_SURFACE_TRACE");if(!v)return 0u;
        char* end=nullptr;const auto n=std::strtoul(v,&end,0);if(!*v || *end || n>128)throw std::runtime_error("invalid ANYPS3_RSX_BLIT_SURFACE_TRACE");return unsigned(n);}();
    static const std::uint64_t surface_trace_offset=[]{const char* v=std::getenv("ANYPS3_RSX_BLIT_SURFACE_OFFSET");if(!v)return UINT64_MAX;
        char* end=nullptr;const auto n=std::strtoull(v,&end,0);if(!*v || *end || n>UINT32_MAX)throw std::runtime_error("invalid ANYPS3_RSX_BLIT_SURFACE_OFFSET");return std::uint64_t(n);}();
    static unsigned surface_traces=0;
    if(surface_traces<surface_trace_limit && gpu.graphics_session && (surface_trace_offset==UINT64_MAX || src.offset==surface_trace_offset)){
        ++surface_traces;const auto& resident=static_cast<rsxgraphics::Session*>(gpu.graphics_session)->surfaces;
        std::fprintf(stderr,"BLIT_SURFACES event=%u src_ctx=%08x src_offset=%u src_pitch=%u src_width=%u src_height=%u dst_ctx=%08x dst_offset=%u dst_pitch=%u dst_width=%u dst_height=%u op=%u filter=%u dx=%lld dy=%lld count=%zu\n",
            surface_traces,src.context,src.offset,src.pitch,src.width,src.height,dst.context,dst.offset,dst.pitch,dst.width,dst.height,operation,filter,(long long)dx,(long long)dy,resident.size());
        unsigned shown=0;for(const auto& surface:resident){if(shown++==256){std::fprintf(stderr,"BLIT_SURFACES truncated\n");break;}const auto& t=surface.target;
            std::fprintf(stderr,"BLIT_SURFACE event=%u offset=%u base_offset=%u pitch=%u bpp=%u width=%u height=%u samples=%u format=%u depth=%d tiled=%d tile_offset=%u tile_pitch=%u tile_size=%u dirty=%d partial=%d image_format=%u visual=%d words=%zu runs=%zu\n",
                surface_traces,t.offset,t.base_offset,t.pitch,t.bpp,surface.width,surface.height,surface.samples,surface.format,int(surface.depth),int(bool(t.tile)),
                t.tile?t.tile->offset:0,t.tile?t.tile->pitch:0,t.tile?t.tile->size:0,int(surface.dirty),int(surface.partial),surface.image?unsigned(surface.image->format):0,
                int(surface.image && surface.image->visual),surface.readback?surface.readback->words.size():0,surface.readback?surface.readback->runs.size():0);}
    }
    if(gpu.graphics_session && operation==3 && !filter && dx==1048576 && dy==1048576 && u==0 && v==0 && !dst.swizzled &&
       ox==0 && oy==0 && x0==0 && y0==0 && x1==ow && y1==oh && ow==src.width && oh==src.height &&
       ((src_format==3 && dst_format==10) || (src_format==7 && dst_format==4))){
        GuestMemory::ObserverPause acquire(s.memory);
        const auto from=access(s,src.context,src.offset,(oh-1)*std::uint64_t(src.pitch)+ow*src.bpp,false);
        const auto to=access(s,dst.context,dst.offset,(oh-1)*std::uint64_t(dst.pitch)+ow*dst.bpp,true);
        if(static_cast<rsxgraphics::Session*>(gpu.graphics_session)->copy(from,to,ow*src.bpp,oh,src.pitch,dst.pitch,dst_format==4?3:8)){
            ::RsxPerfCounters::add(::RsxPerfCounters::blit_calls);::RsxPerfCounters::add(::RsxPerfCounters::blit_gpu);
            ::RsxPerfCounters::add(::RsxPerfCounters::blit_pixels,std::uint64_t(ow)*oh);return;}
    }
#endif
    {   // Diagnostic (ANYPS3_RSX_BLIT_TRACE=1): the first 300 scaled transfers, to size the per-pixel Range cost.
        static const bool trace=[]{const char* v=std::getenv("ANYPS3_RSX_BLIT_TRACE");return v && std::string(v)=="1";}();
        // ANYPS3_RSX_BLIT_TRACE=2: running totals every 120 transfers (steady-state mix: calls, pixels, row-wise share, tiled share).
        static const bool stats=[]{const char* v=std::getenv("ANYPS3_RSX_BLIT_TRACE");return v && std::string(v)=="2";}();
        static std::uint64_t calls=0,pixels=0,tiled_calls=0,tiled_pixels=0,filtered=0;
        if(stats){
            bool tiled=false;
            for(const auto& tile:gpu.tiles)if(tile.bound && (tile.location==location(src.context) || tile.location==location(dst.context)))tiled=true;
            ++calls;pixels+=std::uint64_t(x1-x0)*(y1-y0);filtered+=filter!=0;if(tiled){++tiled_calls;tiled_pixels+=std::uint64_t(x1-x0)*(y1-y0);}
            if(calls%120==0)std::fprintf(stderr,"BLIT_STATS calls=%llu pixels=%llu tile_location_calls=%llu tile_location_pixels=%llu filtered=%llu rows_path=%llu plan_hits=%llu plan_misses=%llu plan_entries=%zu plan_bytes=%zu\n",
                (unsigned long long)calls,(unsigned long long)pixels,(unsigned long long)tiled_calls,(unsigned long long)tiled_pixels,(unsigned long long)filtered,(unsigned long long)rows_executed,(unsigned long long)runs_plan_hits,(unsigned long long)runs_plan_misses,runs_plan_cache.entries.size(),runs_plan_cache.bytes);
        }
        static unsigned traced=0;
        if(trace && traced++<300){
            bool src_tile=false,dst_tile=false;
            for(const auto& tile:gpu.tiles){if(!tile.bound)continue;if(tile.location==location(src.context))src_tile=true;if(tile.location==location(dst.context))dst_tile=true;}
            std::fprintf(stderr,"BLIT_TRACE scaled op=%u filter=%u src{ctx=%08x off=%u pitch=%u %ux%u fmt=%u tilesloc=%d} dst{ctx=%08x off=%u pitch=%u %ux%u fmt=%u swz=%d tilesloc=%d} rect=%u,%u..%u,%u dx=%lld dy=%lld u=%lld v=%lld\n",
                operation,filter,src.context,src.offset,src.pitch,src.width,src.height,src_format,int(src_tile),dst.context,dst.offset,dst.pitch,dst.width,dst.height,dst_format,int(dst.swizzled),int(dst_tile),
                x0,y0,x1,y1,(long long)dx,(long long)dy,(long long)u,(long long)v);
        }
    }
    // Path accounting (always on, a few relaxed stores per transfer): PERF RSX_COUNTERS blit_*; the _ns counters are host wall time.
    const auto path_start=std::chrono::steady_clock::now();
    auto account=[&](::RsxPerfCounters::Id calls,::RsxPerfCounters::Id ns){
        ::RsxPerfCounters::add(::RsxPerfCounters::blit_calls);::RsxPerfCounters::add(calls);
        ::RsxPerfCounters::add(::RsxPerfCounters::blit_pixels,std::uint64_t(x1-x0)*(y1-y0));
        ::RsxPerfCounters::add(ns,std::chrono::duration_cast<std::chrono::nanoseconds>(std::chrono::steady_clock::now()-path_start).count());};
    // Each fast-path unit runs inside its own stability scope (released before any reference access).
    if(operation==3 && !force_pixel_path){StableScope scope;
        if(stable_scope(s.memory,scope) && scaled_rows(s,src,dst,src_format,dst_format,raw_copy,filter,dx,dy,u,v,ox,oy,x0,y0,x1,y1)){
            scope=StableScope();account(::RsxPerfCounters::blit_rows,::RsxPerfCounters::blit_rows_ns);return;}}
    Prepared whole;admission_dynamic=false;
    if(!force_pixel_path && !force_no_batch){StableScope scope;
        if(stable_scope(s.memory,scope) && scaled_batch(s,src,dst,src_format,dst_format,raw_copy,operation,filter,dx,dy,u,v,ox,oy,x0,y0,x1,y1,whole)){
            whole.commit(s,dst,false);scope=StableScope();account(::RsxPerfCounters::blit_batch,::RsxPerfCounters::blit_batch_ns);return;}}
    // Reference path with batch row segments. When the whole-transfer batch declined only because of observer interest or a guard
    // (admission_dynamic), each next group of rows is planned and admitted as a batch segment (1 row, doubling while admitted, back
    // to 1 after a decline); rows that are still observed run through the reference. The reference reads every source in raster
    // order in its phase A and writes every pixel in raster order afterwards. A batch segment's accesses have no observable effect
    // besides their bytes, so reading its source at its raster position equals the reference's reads of those rows (nothing
    // observable happens in between), and phase B below writes the segments in raster order: the reference's pixels of a segment
    // in pixel order, a batch segment's chunks (admitted: distinct backing bytes) in any order. Admission never runs a callback.
    struct Segment {bool batch;std::size_t first,last;Prepared prepared;};std::vector<Segment> segments;
    bool batching=!force_pixel_path && !force_no_batch && admission_dynamic;unsigned group=1;
    // Keep the ordinary pixel descriptor compact. Only a physical pixel that
    // straddles mappings needs a retained scatter range; mappings cannot change
    // during this synchronous command.
    struct Pixel {std::uint8_t* direct;std::shared_ptr<GuestMemory::Range> split;Color color;};
    std::vector<Pixel> pixels;pixels.reserve(std::size_t(x1-x0)*(y1-y0));
    auto sample=[&](std::int64_t x,std::int64_t y){return read(src.pixel(s,std::clamp<std::int64_t>(x,0,src.width-1),std::clamp<std::int64_t>(y,0,src.height-1),false),src_format);};
    for(unsigned y=y0;y<y1;++y){
      if(batching){
        const unsigned end=unsigned(std::min<std::uint64_t>(y1,std::uint64_t(y)+group));admission_dynamic=false;Prepared prepared;
        StableScope scope;   // admission + source read of this segment; its writes re-validate in commit()
        if(stable_scope(s.memory,scope) && scaled_batch(s,src,dst,src_format,dst_format,raw_copy,operation,filter,dx,dy,u,v,ox,oy,x0,y,x1,end,prepared)){
            segments.push_back({true,0,0,std::move(prepared)});y=end-1;group=std::min(group*2,4096u);continue;}
        batching=admission_dynamic;group=1;
      }
      if(segments.empty() || segments.back().batch)segments.push_back({false,pixels.size(),pixels.size(),{}});
      for(unsigned x=x0;x<x1;++x){
        const auto fx=u+std::int64_t(x-ox)*dx,fy=v+std::int64_t(y-oy)*dy;
        const auto ix=floor_fixed(fx),iy=floor_fixed(fy);
        Color c;
        if(raw_copy){
            const auto p=src.pixel(s,std::clamp<std::int64_t>(ix,0,src.width-1),std::clamp<std::int64_t>(iy,0,src.height-1),false);
            std::array<std::uint8_t,4> bytes{};p.read(0,bytes.data(),4);
            c={bytes[0],bytes[1],bytes[2],bytes[3]};
        }else c=sample(ix,iy);
        if(filter){
            const std::uint64_t a=fx-ix*1048576,b=fy-iy*1048576;
            const auto c10=sample(ix+1,iy),c01=sample(ix,iy+1),c11=sample(ix+1,iy+1);
            for(unsigned k=0;k<4;++k)c[k]=(std::uint64_t(c[k])*(1048576-a)*(1048576-b)+std::uint64_t(c10[k])*a*(1048576-b)+
                std::uint64_t(c01[k])*(1048576-a)*b+std::uint64_t(c11[k])*a*b+(UINT64_C(1)<<39))>>40;
        }
        if(operation==0 && !c[0])continue;
        auto range=dst.pixel(s,x,y,true);auto* direct=s.memory.concurrent()?nullptr:range.pointer(0,range.size);
        auto scatter=direct?nullptr:std::make_shared<GuestMemory::Range>(std::move(range));
        pixels.push_back({direct,std::move(scatter),c});
      }
      segments.back().last=pixels.size();
    }
    // Snapshot also makes in-place conversion/scaling and IO aliases safe.
    bool any_batch=false,any_reference=false;
    for(auto& segment:segments){
        if(segment.batch){segment.prepared.commit(s,dst,true);any_batch=true;continue;}
        any_reference=true;
        for(std::size_t i=segment.first;i<segment.last;++i){const auto& p=pixels[i];
            if(p.direct){const auto bytes=packed(dst_format,p.color);const auto n=dest_bpp(dst_format);
                s.memory.mark_write(p.direct,n);std::copy_n(bytes.data(),n,p.direct);
            }else write(s,*p.split,dst_format,p.color);
        }
    }
    if(any_batch){if(any_reference)++prefix_escapes;account(::RsxPerfCounters::blit_batch,::RsxPerfCounters::blit_batch_ns);return;}
    account(::RsxPerfCounters::blit_pixel,::RsxPerfCounters::blit_pixel_ns);
}
static void cpu(PpuState& s,unsigned reg,unsigned value){
    auto& gpu=s.rsx;const auto size=state(gpu,0xa308),input=state(gpu,0xa30c);
    const unsigned index=(reg-0xa400)/4,ow=size&0xffff,oh=size>>16;
    if(index>=ow || !oh)return;
    // RPCS3's verified COLOR path is a register-indexed scanline. Do not guess
    // multi-row streaming or packed halfword semantics from the NV40 class.
    if(oh!=1 || (input>>16)!=1 || (input&0xffff)<ow)
        throw std::runtime_error("unsupported NV308A multi-row/packed input");
    const auto operation=state(gpu,0xa2fc),conversion=get(gpu,0xa2f8,1);
    validate_operation(gpu,operation,0xa18c);
    if(get(gpu,0xa184,0) || get(gpu,0xa188,0))throw std::runtime_error("unsupported NV308A color key/clip object");
    const auto src_format=cpu_source_format(state(gpu,0xa300));
    const auto point=state(gpu,0xa304);const unsigned x=(point&0xffff)+index,y=point>>16;
    unsigned fmt=0;const auto dst=destination(gpu,state(gpu,0xa19c),(point&0xffff)+ow,y+1,fmt);
    // NV308A's context accepts SURFACE2D only (nv1_ifc.xml:99-102).
    if(dst.swizzled)throw std::runtime_error("NV308A context does not support swizzled surfaces");
    validate_conversion(conversion,fmt,src_format);
    Color c{value>>24,(value>>16)&255,(value>>8)&255,value&255};
    if(fmt!=11 && src_format==4)c[0]=255;
    if(fmt==11 && operation!=3)throw std::runtime_error("NV308A Y32 requires SRCCOPY");
    if(operation==0 && !c[0])return;
    write(s,dst.pixel(s,x,y,true),fmt,c);
}
} // namespace rsxblit
'''
