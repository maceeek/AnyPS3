"""RSX Vulkan compiler counters and optional, exact-key persistent caches."""

from .rsx_vk_resources import MEMBERS as RESOURCE_MEMBERS

MEMBERS = RESOURCE_MEMBERS + r'''
#ifdef ANYPS3_RSX_VK
public:
    struct CompileStats {
        std::uint64_t shader_modules=0,shader_module_hits=0,graphics_pipelines=0,compute_pipelines=0,spirv_compiles=0;
        std::uint64_t spirv_disk_hits=0,spirv_disk_misses=0,cache_rejected=0,cache_io_errors=0;
        std::uint64_t graphics_hits=0,graphics_misses=0,compute_hits=0,compute_misses=0;
        std::uint64_t miss_cold=0,miss_shader=0,miss_fixed_state=0;
        std::uint64_t miss_vs=0,miss_fs=0,miss_targets=0,miss_blend=0,miss_depth_stencil=0,miss_raster=0;
        std::uint64_t pipeline_evictions=0,module_evictions=0,compute_evictions=0,pipeline_cache_rotations=0;
        std::uint64_t module_ns=0,pipeline_ns=0,spirv_ns=0,pipeline_cache_load_bytes=0,pipeline_cache_saves=0,cache_driver_size_fixups=0;
    } compile_stats;
private:
    VkPipelineCache pipeline_cache=VK_NULL_HANDLE;
    bool pipeline_cache_dirty=false,cache_io_warned=false;
    std::filesystem::path vk_cache_root,pipeline_cache_path;
    std::chrono::steady_clock::time_point cache_saved_at{};std::uint64_t compile_printed_coarse_ns=0;
    std::string last_pipeline_identity;
    std::array<std::string,6> last_pipeline_parts{};
    std::uint64_t cache_clock=0;
public:
    // Shader files (first) and bytes (second) the cache helper has read ahead so far.
    std::pair<std::uint64_t,std::uint64_t> shader_cache_preloaded()const{return cache_disk?std::make_pair(cache_disk->files.load(std::memory_order_acquire),cache_disk->bytes.load(std::memory_order_relaxed)):std::make_pair(std::uint64_t(0),std::uint64_t(0));}
    std::uint64_t shader_text_compares=0;   // full GLSL text comparisons on pipeline lookups (canonical owners avoid them)
private:
    // `canonical` is the first live owner seen with byte-identical text: different source owners of one text (distinct
    // source-cache keys that generate the same GLSL) then compare by pointer instead of by full text on every pipeline hit.
    struct ShaderIdentity {std::shared_ptr<const std::string> owner,canonical;std::uint64_t id,last_use;};
    std::unordered_map<const std::string*,ShaderIdentity> shader_owner_ids;
    std::unordered_multimap<std::uint64_t,std::shared_ptr<const std::string>> shader_canonical;   // text hash -> canonical owners
    static unsigned cache_limit(const char* name,unsigned fallback){
        const auto* text=std::getenv(name);if(!text || !*text)return fallback;
        char* end=nullptr;const auto n=std::strtoul(text,&end,10);
        if(*text=='-' || *end || !n || n>4096)throw std::runtime_error(std::string("invalid ")+name);
        return unsigned(n);
    }
    // A level's steady working set is ~190 pipelines / ~206 shader modules, but
    // transient effects add more: with a 256 bound the original level evicted
    // pipelines that came back seconds later (474hA: 24 re-creations at ~0.8 ms
    // each inside single FIFO runs -> 22 frames missed a vblank). 1024 retains
    // one boot + menu + level session (973 distinct pipelines) without LRU
    // recompilation; explicit budgets and caller overrides still bound every
    // cache. Source owners cover VS + FS.
    unsigned graphics_pipeline_limit=cache_limit("ANYPS3_RSX_PIPELINE_LIMIT",1024);
    unsigned compute_pipeline_limit=cache_limit("ANYPS3_RSX_COMPUTE_LIMIT",64);
    // Seconds between periodic saves of the pipeline cache. Each save writes the whole file (57 MB after a few sessions of ACIT); every
    // 2 s it made 99 % of the game's disk writes, 3-4 GB per level run. A killed process loses at most this much; a normal end saves.
    unsigned pipeline_cache_save_s=cache_limit("ANYPS3_RSX_PIPELINE_SAVE_S",30);
    unsigned shader_module_limit=cache_limit("ANYPS3_RSX_MODULE_LIMIT",1024);
    // One device-wide framebuffer cache of handles (weak image references) for all arenas.
    unsigned framebuffer_limit=cache_limit("ANYPS3_RSX_FRAMEBUFFER_LIMIT",256);
    unsigned identity_limit=cache_limit("ANYPS3_RSX_IDENTITY_LIMIT",2048);
    template<class Map> static auto lru_entry(Map& entries){
        return std::min_element(entries.begin(),entries.end(),[](const auto& a,const auto& b){return a.second->last_use<b.second->last_use;});
    }
    // Returns the text hash; *canonical (if given) receives a string with exactly this text that is stable across owners
    // (the owner itself when it has no live equal), or &source without an owner. Pointer comparison only: an evicted
    // canonical cannot equal any live pipeline's source address. shader_canonical_owner() yields the owning pointer.
    std::uint64_t shader_identity(const std::string& source,const std::shared_ptr<const std::string>& owner,const std::string** canonical=nullptr){
        if(owner){if(owner.get()!=&source)throw std::runtime_error("RSX shader owner mismatch");
            auto hit=shader_owner_ids.find(owner.get());if(hit!=shader_owner_ids.end()){hit->second.last_use=++cache_clock;if(canonical)*canonical=hit->second.canonical.get();return hit->second.id;}}
        const auto id=cache_hash(source.data(),source.size());
        if(canonical)*canonical=&source;
        if(owner){if(shader_owner_ids.size()>=identity_limit){auto old=std::min_element(shader_owner_ids.begin(),shader_owner_ids.end(),[](const auto& a,const auto& b){return a.second.last_use<b.second.last_use;});
                // Canonical strings only live while some identity entry names them.
                const auto text=old->second.canonical;shader_owner_ids.erase(old);
                if(text.use_count()==2){auto range=shader_canonical.equal_range(cache_hash(text->data(),text->size()));
                    for(auto it=range.first;it!=range.second;++it)if(it->second==text){shader_canonical.erase(it);break;}}}
            std::shared_ptr<const std::string> same;auto range=shader_canonical.equal_range(id);
            for(auto it=range.first;it!=range.second && !same;++it)if(*it->second==source)same=it->second;   // exact bytes; hashes only select candidates
            if(!same){same=owner;shader_canonical.emplace(id,owner);
                // Canonicals that only this index still holds (their pipelines and identities are gone) are dropped in bulk.
                if(shader_canonical.size()>2*std::size_t(identity_limit)){
                    for(auto it=shader_canonical.begin();it!=shader_canonical.end();){if(it->second.use_count()==1)it=shader_canonical.erase(it);else ++it;}}}
            auto& entry=shader_owner_ids.emplace(owner.get(),ShaderIdentity{owner,std::move(same),id,++cache_clock}).first->second;
            if(canonical)*canonical=entry.canonical.get();
        }
        return id;
    }
    std::shared_ptr<const std::string> shader_canonical_owner(const std::shared_ptr<const std::string>& owner)const{
        if(!owner)return {};
        const auto it=shader_owner_ids.find(owner.get());return it!=shader_owner_ids.end()?it->second.canonical:owner;}
    static std::uint64_t elapsed_ns(std::chrono::steady_clock::time_point start){
        return std::chrono::duration_cast<std::chrono::nanoseconds>(std::chrono::steady_clock::now()-start).count();
    }
    static std::uint64_t cache_hash(const void* bytes,std::size_t size){
        auto* p=static_cast<const unsigned char*>(bytes);std::uint64_t h=UINT64_C(14695981039346656037);
        for(std::size_t i=0;i<size;++i){h^=p[i];h*=UINT64_C(1099511628211);}return h;
    }
    static std::string cache_hex(std::uint64_t value){char b[17];std::snprintf(b,sizeof(b),"%016llx",static_cast<unsigned long long>(value));return b;}
    void cache_io_error()noexcept{
        ++compile_stats.cache_io_errors;
        if(!cache_io_warned){std::fprintf(stderr,"RSX VK cache I/O unavailable; using memory cache\n");cache_io_warned=true;}
    }
    // A checksum detects accidental damage; exact source comparison resolves
    // filename-hash collisions. These files are local compiler artifacts.
    // Host disk work that must not stall the RSX owner. A shader's first use read its file on the owner thread; outside the page
    // cache that is one disk access, 6.5 ms with an NVMe device in a power-saving state (HIRES10: single 7-9 ms FIFO runs with one
    // context switch, right before vkCreateGraphicsPipelines). The helper reads the cached shaders once into the page cache,
    // newest first (ANYPS3_RSX_DISK_CACHE_PRELOAD_MB, default 2048, 0 = off), and does the write-time refresh of a file that was used.
    struct CacheDisk {
        std::mutex mutex;std::condition_variable wake;std::deque<std::filesystem::path> used;bool stopping=false;
        std::filesystem::path root;std::uint64_t limit;std::atomic<std::uint64_t> files{0},bytes{0};std::thread thread;
        CacheDisk(std::filesystem::path r,std::uint64_t n):root(std::move(r)),limit(n){thread=std::thread([this]{
#if defined(__linux__)
            ::pthread_setname_np(::pthread_self(),"rsx-cache");
#endif
            try{anyps3_slice::compute_thread();run();}catch(...){}});}   // an optimization: the owner still reads what is missing
        ~CacheDisk(){{std::lock_guard<std::mutex> lock(mutex);stopping=true;}wake.notify_all();if(thread.joinable())thread.join();}
        void touch(std::filesystem::path path){{std::lock_guard<std::mutex> lock(mutex);used.push_back(std::move(path));}wake.notify_one();}
        bool refresh(){   // false: stopping and nothing left
            for(;;){std::filesystem::path path;
                {std::lock_guard<std::mutex> lock(mutex);if(used.empty())return !stopping;path=std::move(used.front());used.pop_front();}
                std::error_code ec;std::filesystem::last_write_time(path,std::filesystem::file_time_type::clock::now(),ec);}
        }
        void run(){
            struct Entry{std::filesystem::path path;std::filesystem::file_time_type time;std::uint64_t size;};std::vector<Entry> entries;std::error_code ec;
            if(limit)for(std::filesystem::directory_iterator it(root,ec),end;!ec && it!=end;it.increment(ec)){
                const auto name=it->path().filename().string();if(name.rfind("spv-",0)!=0 || name.size()<4 || name.substr(name.size()-4)!=".bin")continue;
                std::error_code gone;const auto size=it->file_size(gone);if(gone)continue;const auto time=it->last_write_time(gone);if(gone)continue;
                entries.push_back({it->path(),time,size});}
            std::sort(entries.begin(),entries.end(),[](const auto& a,const auto& b){return a.time>b.time;});
            std::vector<char> scratch(1<<18);
            for(const auto& entry:entries){
                if(bytes.load(std::memory_order_relaxed)+entry.size>limit || !refresh())break;
                std::ifstream in(entry.path,std::ios::binary);while(in.read(scratch.data(),std::streamsize(scratch.size()))){}
                bytes.fetch_add(entry.size,std::memory_order_relaxed);files.fetch_add(1,std::memory_order_release);}
            while(refresh()){std::unique_lock<std::mutex> lock(mutex);wake.wait(lock,[&]{return stopping || !used.empty();});}
        }
    };
    std::unique_ptr<CacheDisk> cache_disk;
    static std::uint64_t cache_preload_bytes(){
        const char* v=std::getenv("ANYPS3_RSX_DISK_CACHE_PRELOAD_MB");if(!v)return UINT64_C(2048)<<20;
        const std::string text=v;if(text.empty() || text.size()>7 || text.find_first_not_of("0123456789")!=std::string::npos)throw std::runtime_error("invalid ANYPS3_RSX_DISK_CACHE_PRELOAD_MB");
        return std::uint64_t(std::stoull(text))<<20;
    }
    std::vector<char> cache_read(const std::filesystem::path& path){
        std::ifstream in(path,std::ios::binary|std::ios::ate);if(!in)return {};
        const auto n=in.tellg();if(n<16 || std::uint64_t(n)>16+pipeline_cache_max_bytes){++compile_stats.cache_rejected;return {};}
        std::vector<char> blob(static_cast<std::size_t>(n));in.seekg(0);
        if(!in.read(blob.data(),blob.size())){cache_io_error();return {};}
        std::uint64_t sum=0;std::memcpy(&sum,blob.data()+8,8);
        if(std::memcmp(blob.data(),"ANYVK008",8) || sum!=cache_hash(blob.data()+16,blob.size()-16)){++compile_stats.cache_rejected;return {};}
        if(cache_disk)cache_disk->touch(path);
        else{std::error_code ec;std::filesystem::last_write_time(path,std::filesystem::file_time_type::clock::now(),ec);}
        return {blob.begin()+16,blob.end()};
    }
    // Persistent SPIR-V + pipeline-cache files are bounded by count and bytes (LRU by write time; a read refreshes it). The old
    // 1024-file / 256 MiB bound was below one session's shader set: boot + menu + a walk through the original level evicted every
    // file older than ~15 minutes (fix7-stutter, shared cache 2026-10-23: 1022 files all newer than the walk), so each later
    // session compiled the same GLSL again (~23 ms glslang each, 263 in one walk). A full-directory scan per write also cost
    // O(files). Now: limits from ANYPS3_RSX_DISK_CACHE_FILES (default 32768) / ANYPS3_RSX_DISK_CACHE_MB (default 4096); the
    // directory is scanned once, later writes only add to the running totals, and a write that would exceed a bound rescans
    // and evicts the oldest files (also correcting totals changed by other processes sharing the directory).
    std::uint64_t disk_cache_files=0,disk_cache_bytes=0;bool disk_cache_counted=false;
    static std::uint64_t disk_cache_limit(const char* name,std::uint64_t fallback,std::uint64_t scale){
        const auto* text=std::getenv(name);if(!text || !*text)return fallback*scale;
        char* end=nullptr;const auto n=std::strtoull(text,&end,10);
        if(*text=='-' || *end || !n || n>(UINT64_C(1)<<40)/scale)throw std::runtime_error(std::string("invalid ")+name);
        return n*scale;
    }
    const std::uint64_t disk_file_limit=disk_cache_limit("ANYPS3_RSX_DISK_CACHE_FILES",32768,1);
    const std::uint64_t disk_byte_limit=disk_cache_limit("ANYPS3_RSX_DISK_CACHE_MB",4096,UINT64_C(1)<<20);
    void trim_disk_cache(std::uint64_t incoming){
        // incoming == 0 (a replaced pipeline-cache file, at most 128 MiB): no rescan on the owner thread; the next write that
        // would exceed a bound rescans and corrects the totals.
        if(disk_cache_counted && !incoming)return;
        if(disk_cache_counted && disk_cache_files<disk_file_limit && disk_cache_bytes+incoming<=disk_byte_limit){
            ++disk_cache_files;disk_cache_bytes+=incoming;return;}
        struct Entry{std::filesystem::path path;std::filesystem::file_time_type time;std::uint64_t size;};std::vector<Entry> entries;std::uint64_t bytes=0;
        std::error_code ec;
        for(std::filesystem::directory_iterator it(vk_cache_root,ec),end;!ec && it!=end;it.increment(ec)){
            const auto name=it->path().filename().string();
            if(name.size()<4 || name.substr(name.size()-4)!=".bin" || (name.rfind("spv-",0)!=0 && name.rfind("pipeline-",0)!=0))continue;
            const auto size=it->file_size(ec);if(ec)break;const auto time=it->last_write_time(ec);if(ec)break;
            entries.push_back({it->path(),time,size});bytes+=size;
        }
        if(ec){cache_io_error();disk_cache_counted=false;return;}
        std::sort(entries.begin(),entries.end(),[](const auto& a,const auto& b){return a.time<b.time;});
        std::size_t left=entries.size();for(const auto& entry:entries){if(left<disk_file_limit && bytes+incoming<=disk_byte_limit)break;
            if(std::filesystem::remove(entry.path,ec)){bytes-=entry.size;--left;}if(ec){cache_io_error();break;}}
        disk_cache_files=left+(incoming?1:0);disk_cache_bytes=bytes+incoming;disk_cache_counted=!ec;
    }
    // One checksummed file, replaced atomically (temporary + rename). No member state: also runs on the pipeline-cache saver task.
    static bool cache_file_write(const std::filesystem::path& path,const std::vector<char>& payload)noexcept{
        try{
            std::vector<char> blob(16);std::memcpy(blob.data(),"ANYVK008",8);
            const auto sum=cache_hash(payload.data(),payload.size());std::memcpy(blob.data()+8,&sum,8);blob.insert(blob.end(),payload.begin(),payload.end());
            std::string name=path.string()+".tmp-XXXXXX";std::vector<char> temp(name.begin(),name.end());temp.push_back(0);
            const int fd=mkstemp(temp.data());if(fd<0)return false;
            std::size_t done=0;while(done<blob.size()){const auto n=::write(fd,blob.data()+done,blob.size()-done);if(n<=0)break;done+=n;}
            const bool closed=::close(fd)==0;
            if(done!=blob.size() || !closed || ::rename(temp.data(),path.c_str())!=0){::unlink(temp.data());return false;}
            return true;
        }catch(...){return false;}
    }
    void cache_write(const std::filesystem::path& path,const std::vector<char>& payload)noexcept{
        if(payload.size()>32*1024*1024)return;
        trim_disk_cache(payload.size()+16);
        if(!cache_file_write(path,payload))cache_io_error();
    }
    static std::string spirv_key(const std::string& source,glslang_stage_t stage,bool optimize){
        // Include compiler version/flavor, target environment, every option and
        // source bytes. Increment schema when compiler configuration changes.
        return "rsxvk9-spv2-auto-vulkan1.0-or1.1-spv1.0-or1.3-validate1-glsl450:"+std::to_string(GLSLANG_VERSION_MAJOR)+"."+
            std::to_string(GLSLANG_VERSION_MINOR)+"."+std::to_string(GLSLANG_VERSION_PATCH)+GLSLANG_VERSION_FLAVOR+":"+
            std::to_string(stage)+":"+std::to_string(optimize)+":"+source;
    }
    std::vector<unsigned> load_spirv(const std::string& key,unsigned expected_version){
        if(vk_cache_root.empty())return {};
        auto blob=cache_read(vk_cache_root/("spv-"+cache_hex(cache_hash(key.data(),key.size()))+".bin"));if(blob.empty())return {};
        const auto at=sizeof(std::uint64_t)+key.size();std::uint64_t key_size=0;
        if(blob.size()>=8)std::memcpy(&key_size,blob.data(),8);
        if(key_size!=key.size() || blob.size()<at+20 || (blob.size()-at)%4 || std::memcmp(blob.data()+8,key.data(),key.size())){++compile_stats.cache_rejected;return {};}
        std::vector<unsigned> code((blob.size()-at)/4);std::memcpy(code.data(),blob.data()+at,code.size()*4);
        if(code[0]!=0x07230203u || code[1]!=expected_version || !code[3] || code[4]){++compile_stats.cache_rejected;return {};}
        return code;
    }
    void save_spirv(const std::string& key,const std::vector<unsigned>& code){
        if(vk_cache_root.empty())return;
        if(key.size()>16*1024*1024 || code.size()>4*1024*1024)return;
        const std::uint64_t n=key.size();std::vector<char> blob(8+n+code.size()*4);
        std::memcpy(blob.data(),&n,8);std::memcpy(blob.data()+8,key.data(),n);std::memcpy(blob.data()+8+n,code.data(),code.size()*4);
        cache_write(vk_cache_root/("spv-"+cache_hex(cache_hash(key.data(),key.size()))+".bin"),blob);
    }
    void init_pipeline_cache(){
        if(const auto* root=std::getenv("ANYPS3_CACHE_ROOT");root && *root){
            std::error_code ec;vk_cache_root=std::filesystem::path(root)/"vk";std::filesystem::create_directories(vk_cache_root,ec);
            if(ec){cache_io_error();vk_cache_root.clear();}
            else cache_disk=std::make_unique<CacheDisk>(vk_cache_root,cache_preload_bytes());
        }
        VkPhysicalDeviceProperties p{};vkGetPhysicalDeviceProperties(physical,&p);
        std::string id=std::to_string(p.vendorID)+"-"+std::to_string(p.deviceID)+"-"+std::to_string(p.driverVersion)+"-";
        for(unsigned i=0;i<VK_UUID_SIZE;++i){char hex[3];std::snprintf(hex,sizeof(hex),"%02x",p.pipelineCacheUUID[i]);id+=hex;}
        std::vector<char> data;
        if(!vk_cache_root.empty()){
            pipeline_cache_path=vk_cache_root/("pipeline-"+id+".bin");data=cache_read(pipeline_cache_path);
            if(!data.empty()){
                VkPipelineCacheHeaderVersionOne h{};if(data.size()>=sizeof(h))std::memcpy(&h,data.data(),sizeof(h));
                if(data.size()<sizeof(h) || h.headerSize<sizeof(h) || h.headerSize>data.size() || h.headerVersion!=VK_PIPELINE_CACHE_HEADER_VERSION_ONE ||
                   h.vendorID!=p.vendorID || h.deviceID!=p.deviceID || std::memcmp(h.pipelineCacheUUID,p.pipelineCacheUUID,VK_UUID_SIZE)){
                    ++compile_stats.cache_rejected;data.clear();}
            }
        }
        VkPipelineCacheCreateInfo ci{};ci.sType=VK_STRUCTURE_TYPE_PIPELINE_CACHE_CREATE_INFO;ci.initialDataSize=data.size();ci.pInitialData=data.empty()?nullptr:data.data();
        const auto result=vkCreatePipelineCache(device,&ci,nullptr,&pipeline_cache);
        if(result!=VK_SUCCESS && !data.empty()){++compile_stats.cache_rejected;data.clear();ci.initialDataSize=0;ci.pInitialData=nullptr;
            check(vkCreatePipelineCache(device,&ci,nullptr,&pipeline_cache),"vkCreatePipelineCache empty");}
        else check(result,"vkCreatePipelineCache");
        compile_stats.pipeline_cache_load_bytes=data.size();cache_saved_at=std::chrono::steady_clock::now();
        pipeline_cache_file_bytes=data.size();
    }
    // The VkPipelineCache holds every pipeline of the session plus what earlier sessions persisted. It used to be replaced by an
    // empty cache after every 128 creations (and the file overwritten with only that segment), so the file kept <= 128 pipelines
    // and most first uses in a later session compiled cold (733h1: 13 new pipelines in one 2-s interval, 20.4 ms; hits 0.03 ms).
    // Memory stays bounded by a size rotation far above one game session's working set.
    static constexpr std::size_t pipeline_cache_max_bytes=std::size_t(128)<<20,pipeline_cache_rotate_bytes=std::size_t(96)<<20;
    unsigned pipeline_cache_creations=0;
    void pipeline_cache_created(){
        pipeline_cache_dirty=true;
        ++pipeline_cache_creations;std::size_t bytes=0;
        if(pipeline_cache_creations%64==0)check(vkGetPipelineCacheData(device,pipeline_cache,&bytes,nullptr),"pipeline cache size");
        if(bytes>pipeline_cache_rotate_bytes){
            save_pipeline_cache(true);vkDestroyPipelineCache(device,pipeline_cache,nullptr);pipeline_cache=VK_NULL_HANDLE;
            VkPipelineCacheCreateInfo ci{};ci.sType=VK_STRUCTURE_TYPE_PIPELINE_CACHE_CREATE_INFO;
            check(vkCreatePipelineCache(device,&ci,nullptr,&pipeline_cache),"rotate VkPipelineCache");
            pipeline_cache_creations=0;++compile_stats.pipeline_cache_rotations;
        }
    }
    // `known` is the payload size of the file on disk. A cache only gains entries, so the same size means that nothing was added (the
    // pipelines created since came out of it): the file is left alone. A wrong guess would cost a later session some compile time only.
    std::size_t pipeline_cache_file_bytes=0;
    struct PipelineCacheSave {int status=0;bool fixup=false;std::size_t bytes=0;};   // status 1 written, 2 unchanged, -1 driver/I/O failure
    static PipelineCacheSave write_pipeline_cache(VkDevice device,VkPhysicalDevice physical,VkPipelineCache cache,const std::filesystem::path& path,std::size_t known)noexcept{
        PipelineCacheSave out;
        try{
            std::size_t n=0;auto result=vkGetPipelineCacheData(device,cache,&n,nullptr);
            if(result!=VK_SUCCESS || n>pipeline_cache_max_bytes){out.status=-1;return out;}
            if(known && n==known){out.status=2;return out;}
            std::vector<char> data(n);result=vkGetPipelineCacheData(device,cache,&n,data.data());
            if(result!=VK_SUCCESS){out.status=-1;return out;}
            // Mesa 26.2 Lavapipe reports 20 after writing its complete 32-byte
            // empty header (the size-only query returns 32). Accept only that
            // verified header, never guess the length of opaque cache payload.
            if(n==20 && data.size()==sizeof(VkPipelineCacheHeaderVersionOne)){
                VkPhysicalDeviceProperties p{};vkGetPhysicalDeviceProperties(physical,&p);VkPipelineCacheHeaderVersionOne h{};std::memcpy(&h,data.data(),sizeof(h));
                if(p.vendorID==0x10005u && p.deviceType==VK_PHYSICAL_DEVICE_TYPE_CPU && h.headerSize==data.size() && h.headerVersion==VK_PIPELINE_CACHE_HEADER_VERSION_ONE &&
                   h.vendorID==p.vendorID && h.deviceID==p.deviceID && !std::memcmp(h.pipelineCacheUUID,p.pipelineCacheUUID,VK_UUID_SIZE)){n=data.size();out.fixup=true;}
            }
            data.resize(n);out.bytes=n;out.status=cache_file_write(path,data)?1:-1;
        }catch(...){out.status=-1;}
        return out;
    }
    // Periodic saves run on one background task (VkPipelineCache is internally synchronized; vkGetPipelineCacheData of a full
    // session cache and the file write take milliseconds that must not stall the RSX owner). A forced save (shutdown, rotation)
    // joins the task first and writes synchronously; the cache is never destroyed while the task may use it.
    std::future<PipelineCacheSave> pipeline_cache_saving;
    void pipeline_cache_saved(const PipelineCacheSave& r)noexcept{
        if(r.fixup)++compile_stats.cache_driver_size_fixups;
        if(r.status==1){pipeline_cache_file_bytes=r.bytes;++compile_stats.pipeline_cache_saves;try{trim_disk_cache(0);}catch(...){cache_io_error();}}
        // A failed snapshot (driver query, allocation, file write) leaves the cache unsaved: it stays dirty, so the next periodic
        // save (still throttled by cache_saved_at) or the forced save at shutdown retries. Creations during the save set dirty anyway.
        else if(r.status<0){pipeline_cache_dirty=true;cache_io_error();}
    }
    void collect_pipeline_cache_save(bool wait)noexcept{
        if(!pipeline_cache_saving.valid())return;
        if(!wait && pipeline_cache_saving.wait_for(std::chrono::seconds(0))!=std::future_status::ready)return;
        pipeline_cache_saved(pipeline_cache_saving.get());
    }
    void save_pipeline_cache(bool force=false)noexcept{
        collect_pipeline_cache_save(force);
        if(!pipeline_cache || !pipeline_cache_dirty || pipeline_cache_path.empty())return;
        if(!force && (elapsed_ns(cache_saved_at)<pipeline_cache_save_s*UINT64_C(1000000000) || pipeline_cache_saving.valid()))return;
        pipeline_cache_dirty=false;cache_saved_at=std::chrono::steady_clock::now();
        if(force){pipeline_cache_saved(write_pipeline_cache(device,physical,pipeline_cache,pipeline_cache_path,pipeline_cache_file_bytes));return;}
        try{pipeline_cache_saving=std::async(std::launch::async,[device=device,physical=physical,cache=pipeline_cache,path=pipeline_cache_path,known=pipeline_cache_file_bytes]{
                anyps3_slice::compute_thread();return write_pipeline_cache(device,physical,cache,path,known);});}
        catch(...){pipeline_cache_dirty=true;cache_io_error();}
    }
public:
    void compile_stats_print(bool force=false){
        // Called on every pipeline cache hit (every draw): read the switches once.
        static const bool enabled=[]{const auto* a=std::getenv("ANYPS3_RSX_FALLBACK_STATS"),*b=std::getenv("ANYPS3_RSX_HOST_PROFILE");
            return (a && !std::strcmp(a,"1")) || (b && !std::strcmp(b,"1"));}();
        if(!enabled)return;
        // Runs on every pipeline hit: the coarse clock (no TSC read) suffices for a 2-s period.
        timespec coarse{};clock_gettime(CLOCK_MONOTONIC_COARSE,&coarse);const auto coarse_ns=std::uint64_t(coarse.tv_sec)*1000000000u+std::uint64_t(coarse.tv_nsec);
        if(!force && coarse_ns-compile_printed_coarse_ns<UINT64_C(2000000000))return;
        compile_printed_coarse_ns=coarse_ns;save_pipeline_cache();const auto& c=compile_stats;
        print_resource_stats();vk_call_print();
        std::fprintf(stderr,"RSX VK COMPILE STATS phase=%s modules=%llu module_hits=%llu graphics_pipelines=%llu compute_pipelines=%llu spirv_compiles=%llu spirv_disk_hits=%llu spirv_disk_misses=%llu graphics_hits=%llu graphics_misses=%llu compute_hits=%llu compute_misses=%llu miss_cold=%llu miss_shader=%llu miss_fixed_state=%llu module_ms=%.3f pipeline_ms=%.3f glslang_ms=%.3f pipeline_cache_load_bytes=%llu pipeline_cache_saves=%llu cache_driver_size_fixups=%llu cache_rejected=%llu cache_io_errors=%llu miss_vs=%llu miss_fs=%llu miss_targets=%llu miss_blend=%llu miss_depth_stencil=%llu miss_raster=%llu pipeline_evictions=%llu module_evictions=%llu compute_evictions=%llu pipeline_cache_rotations=%llu live_pipeline_cache=%zu live_compute_cache=%zu live_module_cache=%zu live_identities=%zu spirv_cache_items=0 spirv_cache_bytes=0\n",
            force?"final":"periodic",(unsigned long long)c.shader_modules,(unsigned long long)c.shader_module_hits,(unsigned long long)c.graphics_pipelines,(unsigned long long)c.compute_pipelines,(unsigned long long)c.spirv_compiles,
            (unsigned long long)c.spirv_disk_hits,(unsigned long long)c.spirv_disk_misses,(unsigned long long)c.graphics_hits,(unsigned long long)c.graphics_misses,(unsigned long long)c.compute_hits,(unsigned long long)c.compute_misses,
            (unsigned long long)c.miss_cold,(unsigned long long)c.miss_shader,(unsigned long long)c.miss_fixed_state,c.module_ns/1.e6,c.pipeline_ns/1.e6,c.spirv_ns/1.e6,
            (unsigned long long)c.pipeline_cache_load_bytes,(unsigned long long)c.pipeline_cache_saves,(unsigned long long)c.cache_driver_size_fixups,(unsigned long long)c.cache_rejected,(unsigned long long)c.cache_io_errors,(unsigned long long)c.miss_vs,(unsigned long long)c.miss_fs,(unsigned long long)c.miss_targets,(unsigned long long)c.miss_blend,(unsigned long long)c.miss_depth_stencil,(unsigned long long)c.miss_raster,(unsigned long long)c.pipeline_evictions,(unsigned long long)c.module_evictions,(unsigned long long)c.compute_evictions,(unsigned long long)c.pipeline_cache_rotations,graphics_pipelines.size(),compute_pipelines.size(),graphics_shaders.size(),shader_owner_ids.size());
    }
private:
#endif
'''
