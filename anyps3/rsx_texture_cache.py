"""Physical page indices and validated lazy texture plans for the graphics session."""
MEMBERS = r'''
    // One view of the measured level retains 307 raw images / 297 MiB and 319 plans, but a walk through it ends in other
    // views: with 512 entries / 512 MiB every scene change evicted textures of the next one and uploaded them again (60 ms
    // frames at each respawn). Entries of overwritten guest bytes leave by invalidation, so the bound is only a memory
    // budget: an eighth of the device-local memory, 512 MiB..1.5 GiB. Metadata keeps its independent 64-MiB budgets.
    static constexpr unsigned texture_cache_entries=2048;
    const std::uint64_t raw_cache_limit=std::max(UINT64_C(512)<<20,std::min(UINT64_C(1536)<<20,std::uint64_t(vk.device_local_bytes()/8)));
    // configured: texture after configure_texture_sampling for the sampling words (base+8/0xc/0x10/0x14/0x1c): that function
    // is a pure function of the entry's texture (format) and those five register values (absent reads 0). Stored only after it
    // succeeded, so a hit never skips one of its stops.
    struct MetadataEntry {Texture texture;std::uint64_t used;Texture configured{};std::array<unsigned,5> sampling{};bool sampled=false;};
    // Looked up once per sampled texture unit and draw: a hash lookup instead of a 9-level ordered-tree walk. Eviction scans
    // for the least recently used entry (unique clock values), so iteration order is irrelevant.
    struct PlanKeyHash {std::size_t operator()(const std::array<unsigned,4>& k)const{
        std::uint64_t h=UINT64_C(0xcbf29ce484222325);for(const auto w:k){h^=w;h*=UINT64_C(0x100000001b3);h^=h>>29;}return std::size_t(h);}};
    std::unordered_map<std::array<unsigned,4>,MetadataEntry,PlanKeyHash> texture_plans;
    // Direct-mapped by key: the entry of its last lookup, without the bucket and chain walk (three cache misses when a frame
    // samples hundreds of textures). Element references of an
    // unordered_map survive insertion/rehash; every erase/clear of texture_plans bumps the generation, which drops all memos.
    struct MetadataMemo {std::array<unsigned,4> key{};MetadataEntry* entry=nullptr;std::uint64_t generation=0;};
    std::array<MetadataMemo,512> metadata_memo{};std::uint64_t texture_plans_generation=1;
    struct PlanEntry {std::shared_ptr<TexturePlan> plan;std::uint64_t used;};
    std::unordered_map<std::array<unsigned,4>,PlanEntry,PlanKeyHash> layout_plans;
    std::uint64_t layout_plan_bytes=0,layout_clock=0;
    std::uint64_t texture_plan_bytes=0;
    std::vector<std::uint64_t> texture_context,context_scratch;
    TargetCache target_cache;
    bool fifo_context=false,context_validated=false;
    std::uint64_t texture_metadata_hits=0,texture_metadata_misses=0;
    void validate_texture_context(){
        if(fifo_context && context_validated)return;
        if(!state.memory.concurrent())target_cache.refresh_reservations(state.memory);
        if(state.coordinator_maps)state.maps=state.memory.regions;
        // Regions can be mutated directly. Compare exact mapping identities,
        // rights and lengths before reusing a validated plan, never just a hash.
        // The unchanged case (every FIFO turn) compares the word sequence in place; only a difference rebuilds the copy.
        // The fixed head (local size, 256 IO offsets, 256 IO flags: words 0..512 of the sequence) is compared branch-free in one
        // pass; the variable tail (tiles, maps) word by word. Same verdict as comparing the whole sequence.
        std::size_t at=0;bool same=texture_context.size()>=context_head_words;
        if(same){const auto* c=texture_context.data();const auto& g=state.rsx;std::uint64_t diff=c[0]^std::uint64_t(g.local_size);
            for(unsigned i=0;i<256;++i)diff|=c[1+i]^std::uint64_t(g.io[i]);
            for(unsigned i=0;i<256;++i)diff|=c[257+i]^std::uint64_t(g.io_flags[i]);
            same=!diff;at=context_head_words;}
        if(same)texture_context_tail([&](std::uint64_t v){if(same && (at>=texture_context.size() || texture_context[at]!=v))same=false;++at;});
        if(!same || at!=texture_context.size()){
            context_scratch.clear();texture_context_words([&](std::uint64_t v){context_scratch.push_back(v);});
            retain_plans();target_cache.entries.clear();texture_context=context_scratch;}
        context_validated=true;
    }
    // The context changed from texture_context to context_scratch. A plan is a function of its key, the local size, the tiles, the
    // IO windows its bytes are read through and the maps behind them. It stays if the first two groups are equal, no run lies in
    // an IO window that changed, and every run still names the same bytes of the same map; any other plan is decoded again.
    // (Every guest map change used to drop all plans: ~30 ms of decoding in the next frame.)
    std::uint64_t plans_retained=0,plans_dropped=0;
    void retain_plans(){
        ++texture_plans_generation;
        std::size_t tile_words=0;texture_context_tiles([&](std::uint64_t){++tile_words;});
        const auto& before=texture_context;const auto& now=context_scratch;
        bool comparable=before.size()>=context_head_words+tile_words && before[0]==now[0] &&
            std::equal(now.begin()+context_head_words,now.begin()+context_head_words+tile_words,before.begin()+context_head_words);
        std::vector<std::uint64_t> windows;
        if(comparable)for(unsigned i=0;i<256;++i)if(before[1+i]!=now[1+i] || before[257+i]!=now[257+i])windows.push_back(before[1+i]);
        // Maps sorted by address. Where maps overlap the first one in map order wins, which this lookup cannot tell: keep nothing.
        std::vector<const GuestMemory::Region*> maps;for(const auto& r:state.maps)if(r.bytes->size())maps.push_back(&r);
        std::sort(maps.begin(),maps.end(),[](const auto* a,const auto* b){return a->base<b->base;});
        for(std::size_t i=1;i<maps.size();++i)if(maps[i-1]->base+maps[i-1]->bytes->size()>maps[i]->base)comparable=false;
        const GuestMemory::Region* last=nullptr;
        auto keep=[&](const TexturePlan& plan){
            if(!comparable)return false;
            for(const auto& run:plan.runs){
                if(run.address==UINT64_MAX)return false;
                for(const auto window:windows){if(run.address<window+0x100000 && window<run.address+run.size)return false;}
                auto inside=[&](const GuestMemory::Region& r){return run.address>=r.base && run.address-r.base<=r.bytes->size() && run.size<=r.bytes->size()-(run.address-r.base);};
                if(!last || !inside(*last)){
                    last=nullptr;const auto after=std::upper_bound(maps.begin(),maps.end(),run.address,[](std::uint64_t at,const auto* r){return at<r->base;});
                    if(after==maps.begin() || !inside(**(after-1)))return false;
                    last=*(after-1);}
                if(!(last->flags&4) || last->identity!=run.mapping_id || last->bytes!=run.owner || last->bytes->data()+(run.address-last->base)!=run.data)return false;
            }
            return true;
        };
        for(auto it=texture_plans.begin();it!=texture_plans.end();){const auto& texture=it->second.texture;
            if(keep(*texture.plan)){++plans_retained;++it;continue;}
            texture_plan_bytes-=texture.plan->runs.size()*sizeof(TexturePlan::Run)+texture.levels.size()*sizeof(TextureLevel);it=texture_plans.erase(it);++plans_dropped;}
        for(auto it=layout_plans.begin();it!=layout_plans.end();){
            if(keep(*it->second.plan)){++it;continue;}
            layout_plan_bytes-=it->second.plan->runs.size()*sizeof(TexturePlan::Run);it=layout_plans.erase(it);}
    }
    // The validated texture context as one word sequence, in a fixed order.
    static constexpr std::size_t context_head_words=1+256+256;
    template<class F> void texture_context_words(F&& f)const{
        static_assert(std::tuple_size<decltype(state.rsx.io)>::value==256 && std::tuple_size<decltype(state.rsx.io_flags)>::value==256,"texture context head layout");
        f(state.rsx.local_size);
        for(auto v:state.rsx.io)f(v);
        for(auto v:state.rsx.io_flags)f(v);
        texture_context_tail(f);
    }
    template<class F> void texture_context_tiles(F&& f)const{
        for(const auto& t:state.rsx.tiles)for(std::uint64_t v:{std::uint64_t(t.bound),std::uint64_t(t.location),std::uint64_t(t.offset),std::uint64_t(t.size),std::uint64_t(t.pitch),std::uint64_t(t.compression),std::uint64_t(t.base),std::uint64_t(t.bank),std::uint64_t(t.range_word),std::uint64_t(t.format_word)})f(v);
    }
    template<class F> void texture_context_tail(F&& f)const{
        texture_context_tiles(f);
        for(const auto& r:state.maps)for(std::uint64_t v:{std::uint64_t(r.base),std::uint64_t(r.flags),std::uint64_t(r.identity),std::uint64_t(reinterpret_cast<std::uintptr_t>(r.bytes.get())),std::uint64_t(reinterpret_cast<std::uintptr_t>(r.bytes->data())),std::uint64_t(r.bytes->size())})f(v);
    }
    Texture texture_metadata(unsigned unit,bool context_validated=false){
        if(fallback_stats().enabled)++fallback_stats().paths["texture_metadata"];
        if(!context_validated)validate_texture_context();
        const Reg r{state.rsx};const unsigned base=0x1a00+32*unit;
        const std::array<unsigned,4> key{r(base),r(base+4),r(base+0x18),r(0x1840+4*unit)};
        auto& memo=metadata_memo[PlanKeyHash{}(key)%metadata_memo.size()];
        MetadataEntry* entry=memo.entry && memo.generation==texture_plans_generation && memo.key==key?memo.entry:nullptr;
        if(entry){++texture_metadata_hits;if(fallback_stats().enabled)++fallback_stats().paths["texture_metadata_hit"];if(host_stats().enabled)++host_stats().texture_plan_hit;}
        else{
        auto found=texture_plans.find(key);
        if(found==texture_plans.end()){
            // Address/format/dimensions/pitch determine the physical plan.
            // Remap/filter/LOD/alpha state affect sampling, never guest layout.
            const auto& layout_key=key;
            auto layout=layout_plans.find(layout_key);
            const auto reusable=layout==layout_plans.end()?std::shared_ptr<TexturePlan>{}:layout->second.plan;
            auto t=decode_texture(state,r,unit,false,true,reusable);
            if(layout==layout_plans.end()){
                const auto bytes=t.plan->runs.size()*sizeof(TexturePlan::Run);
                while(!layout_plans.empty() && (layout_plans.size()>=texture_cache_entries || layout_plan_bytes+bytes>64*1024*1024)){
                    auto old=std::min_element(layout_plans.begin(),layout_plans.end(),[](const auto& a,const auto& b){return a.second.used<b.second.used;});layout_plan_bytes-=old->second.plan->runs.size()*sizeof(TexturePlan::Run);layout_plans.erase(old);}
                layout_plan_bytes+=bytes;layout_plans.emplace(layout_key,PlanEntry{t.plan,++layout_clock});
                if(fallback_stats().enabled)++fallback_stats().paths["texture_layout_miss"];
            }else{layout->second.used=++layout_clock;if(fallback_stats().enabled)++fallback_stats().paths["texture_layout_hit"];}
            const auto cost=t.plan->runs.size()*sizeof(TexturePlan::Run)+t.levels.size()*sizeof(TextureLevel);
            while(!texture_plans.empty() && (texture_plans.size()>=texture_cache_entries || texture_plan_bytes+cost>64*1024*1024)){
                auto old=std::min_element(texture_plans.begin(),texture_plans.end(),[](const auto& a,const auto& b){return a.second.used<b.second.used;});
                const auto& texture=old->second.texture;texture_plan_bytes-=texture.plan->runs.size()*sizeof(TexturePlan::Run)+texture.levels.size()*sizeof(TextureLevel);texture_plans.erase(old);++texture_plans_generation;}
            // One oversized plan remains usable for this draw, but is not
            // retained in the metadata map after the next cache miss.
            texture_plan_bytes+=cost;
            found=texture_plans.emplace(key,MetadataEntry{std::move(t),++layout_clock}).first;++texture_metadata_misses;if(fallback_stats().enabled)++fallback_stats().paths["texture_metadata_miss"];
        }else{++texture_metadata_hits;if(fallback_stats().enabled)++fallback_stats().paths["texture_metadata_hit"];if(host_stats().enabled)++host_stats().texture_plan_hit;}
        entry=&found->second;memo={key,entry,texture_plans_generation};
        }
        entry->used=++layout_clock;
        const std::array<unsigned,5> sampling{r(base+8),r(base+0xc),r(base+0x10),r(base+0x14),r(base+0x1c)};
        if(!entry->sampled || entry->sampling!=sampling){auto configured=entry->texture;configure_texture_sampling(configured,r,unit);
            static std::atomic<std::uint64_t> contents{0};configured.content=contents.fetch_add(1,std::memory_order_relaxed)+1;
            entry->configured=std::move(configured);entry->sampling=sampling;entry->sampled=true;}
        auto t=entry->configured;
        const auto format=r(base+4),filter=r(base+0x14);
        const auto& level=static_cast<const Texture&>(t).levels[0];
        if(!t.cube && t.dimension==2 && t.mip_count==1 && !level.border && !(filter>>28))
            t.resident_image=rsx_graphics_texture(state,r(base),(format&3)-1,level.width,level.height,level.pitch,t.format,t.swizzled,true);
        if(!t.resident_image && !t.cube && t.dimension==2 && t.mip_count==1 && !level.border && !(filter>>28))
            t.resident_image=rtt_image(t,r(base),(format&3)-1);
        return t;
    }
    std::unordered_map<std::uintptr_t,std::vector<std::uint64_t>> raw_pages;
    std::vector<std::uint64_t> invalidation_candidates;
    std::unordered_map<std::uint64_t,std::size_t> raw_positions;
    std::unordered_multimap<std::size_t,std::uint64_t> sampled_entries;
    static std::size_t sampled_key(const std::vector<unsigned>& key,const void* origin,std::uint64_t size,std::uint64_t storage){
        return SourceKeyHash{}(key)^(reinterpret_cast<std::uintptr_t>(origin)*UINT64_C(0x9e3779b97f4a7c15))^(size*16777619u)^(storage<<1);
    }
    static std::size_t sampled_key(const RawTexture& e){return sampled_key(e.key,e.plan?static_cast<const void*>(e.plan.get()):e.origin,e.size,e.origin_size);}
    std::uint64_t raw_identity=0;
    std::uint64_t raw_revision=1;
    // Moves with every insertion, replacement and removal of a raw_textures entry (not with an invalidation, which keeps it).
    std::uint64_t raw_membership=1;
    struct WriteProof {std::weak_ptr<Surface::ReadbackPlan> layout;std::uint64_t revision;};
    std::unordered_map<const Surface::ReadbackPlan*,WriteProof> write_proofs;
    struct SurfaceWatch {const void* first;std::uint64_t second;std::shared_ptr<GuestMemory::Range> mapping;};
    std::vector<SurfaceWatch> surface_watches;
    std::vector<std::shared_ptr<GuestMemory::Range>> surface_watch_mappings;
    template<class F> void raw_spans(const RawTexture& e,F f)const{
        if(e.plan){for(const auto& run:e.plan->runs)f(run.data,run.size);}
        else{f(e.source,e.size);if(e.origin && e.origin!=e.source)f(e.origin,e.origin_size);}
    }
    void watch_span(const void* p,std::uint64_t n,bool add){
        if(!observer_installed || previous_observer || !n)return;
        GuestMemory::MetadataPermit metadata(state.memory);state.memory.host_access_observer.watch(p,n,add);
    }
    void watch_poll(const void* p,std::uint64_t n,bool add){
        if(!observer_installed || previous_observer || !n)return;
        GuestMemory::MetadataPermit metadata(state.memory);state.memory.host_access_observer.watch_poll(p,n,add);
    }
    std::shared_ptr<RawTexture::DirtyInputs> dirty_inputs(const Texture& t,const void* source,std::uint64_t size){
        if(!state.memory.concurrent() || (!t.plan && t.untiled))return {};
        auto input=std::make_shared<RawTexture::DirtyInputs>(state.memory);
        std::vector<GuestMemory::Range> mappings;
        if(t.plan){mappings.reserve(t.plan->runs.size());for(const auto& run:t.plan->runs){
            if(run.size>UINT_MAX)throw std::runtime_error("RSX dirty input exceeds guest range");
            if(run.address==UINT64_MAX){for(auto& mapping:pinned_host_ranges(state.memory,run.data,run.size,false))mappings.push_back(std::move(mapping));}
            else{auto mapping=state.memory.range(run.address,run.size,false);
                if(mapping.parts.size()!=1 || mapping.parts[0].data!=run.data || mapping.parts[0].owner!=run.owner || mapping.parts[0].mapping_id!=run.mapping_id)throw std::runtime_error("stale RSX dirty texture mapping");
                mappings.push_back(std::move(mapping));}
        }}else{if(size>UINT_MAX)throw std::runtime_error("RSX dirty input exceeds guest range");mappings=pinned_host_ranges(state.memory,source,size,false);}
        // PAR11 validates and indexes the exact physical union once, retaining
        // holes and all original map identities in one dirty token.
        input->watch=state.memory.watch_cpu_dirty(std::move(mappings));
        // Clear BEFORE snapshot. Any writer admitted during/after the copy
        // leaves a new bit; never acknowledge it at upload completion.
        input->consume();return input;
    }
    void dirty_raw(RawTexture& e,const char* reason){
        if(e.invalid)return;
        e.invalid=true;++raw_revision;
        ++raw_invalidations;if(fallback_stats().enabled)++fallback_stats().paths[std::string("texture_invalidate_")+reason];
    }
    bool raw_dirty(RawTexture& e){
        if(e.dirty_inputs && e.dirty_inputs->consume())dirty_raw(e,"cpu_dirty");
        return e.invalid;
    }
    void trim_raw(std::uint64_t reuse,std::uint64_t cost){
        while(!raw_textures.empty()){
            const auto found=raw_positions.find(reuse);const bool replacing=reuse && found!=raw_positions.end();
            const auto reclaimed=replacing?raw_textures[found->second].cost:0;
            if(raw_textures.size()+(replacing?0:1)<=texture_cache_entries && raw_bytes-reclaimed+cost<=raw_cache_limit)return;
            // A replacement adds no member and reclaims its old cost. Keep its
            // token/ID while evicting other LRU entries, unless it alone is huge.
            auto old=std::min_element(raw_textures.begin(),raw_textures.end(),[&](const auto& a,const auto& c){return std::make_pair(a.id==reuse,a.last_use)<std::make_pair(c.id==reuse,c.last_use);});
            erase_raw(old-raw_textures.begin(),nullptr);++raw_evictions;
        }
    }
    void store_raw(RawTexture entry,std::uint64_t reuse){
        // An individually larger upload can be used by its pinned draw, but
        // must not leave an oversized cache entry behind after retirement.
        if(entry.cost>raw_cache_limit)return;
        const auto found=raw_positions.find(reuse);
        if(reuse && found!=raw_positions.end()){
            auto& old=raw_textures[found->second];entry.id=old.id;raw_bytes-=old.cost;raw_bytes+=entry.cost;
            // A formerly untrusted entry can become protectable after late
            // observe(). Rebuild HostGuard before exposing retained pointers.
            old=std::move(entry);++raw_revision;++raw_membership;++ownership_revision;return;
        }
        raw_bytes+=entry.cost;raw_textures.push_back(std::move(entry));index_raw(raw_textures.back());
    }
    void index_raw(RawTexture& e){
        ++raw_revision;++raw_membership;
        ++ownership_revision;
        e.id=++raw_identity;raw_positions[e.id]=raw_textures.size()-1;
        if(e.image)sampled_entries.emplace(sampled_key(e),e.id);
        raw_spans(e,[&](const void* p,std::uint64_t n){if(!n)return;if(!e.dirty_inputs)watch_span(p,n,true);
            const auto first=reinterpret_cast<std::uintptr_t>(p)>>12,last=(reinterpret_cast<std::uintptr_t>(p)+n-1)>>12;
            for(auto page=first;page<=last;++page){auto& ids=raw_pages[page];if(std::find(ids.begin(),ids.end(),e.id)==ids.end())ids.push_back(e.id);}});
    }
    void erase_raw(std::size_t position,const char* reason){
        ++raw_revision;++raw_membership;
        ++ownership_revision;
        const auto& e=raw_textures[position];raw_bytes-=e.cost;
        if(e.image){const auto range=sampled_entries.equal_range(sampled_key(e));for(auto it=range.first;it!=range.second;++it)if(it->second==e.id){sampled_entries.erase(it);break;}}
        if(reason){++raw_invalidations;if(fallback_stats().enabled)++fallback_stats().paths[std::string("texture_invalidate_")+reason];}
        raw_spans(e,[&](const void* p,std::uint64_t n){if(!n)return;if(!e.dirty_inputs)watch_span(p,n,false);
            const auto first=reinterpret_cast<std::uintptr_t>(p)>>12,last=(reinterpret_cast<std::uintptr_t>(p)+n-1)>>12;
            for(auto page=first;page<=last;++page){auto it=raw_pages.find(page);if(it!=raw_pages.end()){auto& ids=it->second;ids.erase(std::remove(ids.begin(),ids.end(),e.id),ids.end());if(ids.empty())raw_pages.erase(it);}}});
        raw_positions.erase(e.id);if(position+1!=raw_textures.size()){raw_textures[position]=std::move(raw_textures.back());raw_positions[raw_textures[position].id]=position;}
        raw_textures.pop_back();
    }
    void clear_raw(const char* reason){while(!raw_textures.empty())erase_raw(raw_textures.size()-1,reason);}
    void invalidate_raw(const void* p,std::uint64_t n,const char* reason){
        if(!n || raw_pages.empty())return;
        auto& candidates=invalidation_candidates;candidates.clear();const auto first=reinterpret_cast<std::uintptr_t>(p)>>12,last=(reinterpret_cast<std::uintptr_t>(p)+n-1)>>12;
        if(last-first>raw_pages.size()){for(const auto& page:raw_pages)if(page.first>=first && page.first<=last)candidates.insert(candidates.end(),page.second.begin(),page.second.end());}
        else for(auto page=first;page<=last;++page){auto it=raw_pages.find(page);if(it!=raw_pages.end())candidates.insert(candidates.end(),it->second.begin(),it->second.end());}
        std::sort(candidates.begin(),candidates.end());candidates.erase(std::unique(candidates.begin(),candidates.end()),candidates.end());
        for(auto id:candidates){auto at=raw_positions.find(id);if(at==raw_positions.end())continue;
            bool overlap=false;raw_spans(raw_textures[at->second],[&](const void* a,std::uint64_t size){const auto x=reinterpret_cast<std::uintptr_t>(a),y=reinterpret_cast<std::uintptr_t>(p);if(x<y+n && y<x+size)overlap=true;});
            if(overlap){const auto& entry=raw_textures[at->second];
                access_trace().record(reason?reason:"invalidate",state,p,n,true,entry.key.empty()?0:entry.key[0],entry.key.size()>17?entry.key[17]:0,entry.key.size()>18?entry.key[18]:0);
                if(entry.dirty_inputs && (!reason || (std::strcmp(reason,"host_write") && std::strcmp(reason,"protected_read"))))dirty_raw(raw_textures[at->second],reason?reason:"invalidate");
                else erase_raw(at->second,reason);}}
    }
    void refresh_surface_watches(){
        ++ownership_revision;index_surfaces();
        std::vector<SurfaceWatch> next;std::vector<std::shared_ptr<GuestMemory::Range>> mappings;
        for(const auto& s:surfaces){mappings.push_back(s.target.mapping);for(const auto& span:s.physical)next.push_back({reinterpret_cast<const void*>(span.begin),span.end-span.begin,s.target.mapping});}
        auto less=[](const SurfaceWatch& a,const SurfaceWatch& b){const auto x=reinterpret_cast<std::uintptr_t>(a.first),y=reinterpret_cast<std::uintptr_t>(b.first);return x<y || (x==y && a.second<b.second);};
        std::sort(next.begin(),next.end(),less);
        // Watch the physical union, independent of surface/sample-grid splits.
        // Pin every original mapping, including aliases hidden by normalization.
        std::size_t count=0;
        for(const auto& span:next){const auto at=reinterpret_cast<std::uintptr_t>(span.first);
            if(count && at<=reinterpret_cast<std::uintptr_t>(next[count-1].first)+next[count-1].second){auto& back=next[count-1];back.second=std::max(reinterpret_cast<std::uintptr_t>(back.first)+back.second,at+span.second)-reinterpret_cast<std::uintptr_t>(back.first);}
            else next[count++]=span;}
        next.resize(count);
        bool equal=surface_watches.size()==next.size();
        if(equal)for(std::size_t i=0;i<next.size();++i)if(less(next[i],surface_watches[i]) || less(surface_watches[i],next[i])){equal=false;break;}
        // ANYPS3_RSX_WATCH_TRACE=1: how often the surface watch set really changes and how many bytes are (un)watched (diagnostic).
        static const bool trace=std::getenv("ANYPS3_RSX_WATCH_TRACE")!=nullptr;
        static std::uint64_t t_calls=0,t_same=0,t_added=0,t_removed=0,t_span_ops=0;
        if(trace){
            ++t_calls;if(equal)++t_same;
            else{std::size_t a=0,b=0;
                while(a<surface_watches.size() || b<next.size()){
                    if(b==next.size() || (a<surface_watches.size() && less(surface_watches[a],next[b]))){t_removed+=surface_watches[a++].second;++t_span_ops;}
                    else if(a==surface_watches.size() || less(next[b],surface_watches[a])){t_added+=next[b++].second;++t_span_ops;}
                    else{++a;++b;}}}
            if(t_calls%200==0)std::fprintf(stderr,"WATCH_STATS refreshes=%llu unchanged=%llu span_ops=%llu added_kb=%llu removed_kb=%llu\n",(unsigned long long)t_calls,(unsigned long long)t_same,(unsigned long long)t_span_ops,(unsigned long long)(t_added>>10),(unsigned long long)(t_removed>>10));
        }
        if(equal){surface_watch_mappings=std::move(mappings);return;}
        GuestMemory::MetadataPermit metadata(state.memory);
        std::size_t a=0,b=0;
        while(a<surface_watches.size() || b<next.size()){
            if(b==next.size() || (a<surface_watches.size() && less(surface_watches[a],next[b]))){const auto& span=surface_watches[a++];watch_span(span.first,span.second,false);}
            else if(a==surface_watches.size() || less(next[b],surface_watches[a])){const auto& span=next[b++];watch_span(span.first,span.second,true);}
            else{++a;++b;}
        }
        surface_watches=std::move(next);surface_watch_mappings=std::move(mappings);
    }
    void dirty_surface(Surface& surface){
        surface.dirty=true;++surface.generation;
        // All overlapping raw entries are absent or marked invalid. Repeating
        // the same immutable footprint needs no page lookup until membership
        // or uploaded contents change. Check its weak identity to defeat pointer
        // reuse without retaining evicted readback plans and guest backings.
        const auto proof=write_proofs.find(surface.readback.get());
        if(proof!=write_proofs.end() && proof->second.revision==raw_revision && proof->second.layout.lock()==surface.readback)return;
        for(const auto& span:surface.physical)invalidate_raw(reinterpret_cast<const void*>(span.begin),span.end-span.begin,"gpu_write");
        if(write_proofs.size()>=128)write_proofs.clear();
        write_proofs[surface.readback.get()]={surface.readback,raw_revision};
    }
    void clear_surfaces(){surfaces.clear();refresh_surface_watches();}
'''
