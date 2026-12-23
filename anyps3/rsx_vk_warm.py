"""Keeps a discrete GPU at its 3D clocks across short gaps in the guest's rendering.

Measured (RTX 4070 SUPER, driver 620.85, 2026-12-22): about 1.5 s after the game stops drawing (black screen, streaming) the GPU drops from
P0 (3000 MHz, memory 11001 MHz) to P5/P8 (memory 810/405 MHz), and after the first new draws it needs about 0.6 s to return: ~25 frames
of 40-90 ms per gap. 24 % compute load does not hold P0, 40 % (2 ms of every 5 ms) does, at 57 W.

A thread submits short dispatches to a compute-only queue of the lowest priority, only from 100 ms to 15 s after the last batch with
draws. The dispatches touch no guest or renderer resource. ANYPS3_RSX_GPU_WARM=0/1 overrides the default (discrete GPUs only).

SHADER is the SPIR-V of:
    #version 450
    layout(local_size_x=64) in;
    layout(push_constant) uniform P{uint n;};
    shared uint sink;
    void main(){uint v=gl_GlobalInvocationID.x;for(uint i=0u;i<n;++i)v=v*1664525u+1013904223u+(v>>7);if(v==0x12345678u)sink=v;}
"""

MEMBERS = r'''
#ifdef ANYPS3_RSX_VK
    // vkDeviceWaitIdle needs every queue of the device externally synchronized, including the warm thread's.
    static std::mutex& warm_mutex(){static std::mutex m;return m;}
    static VkResult (vkDeviceWaitIdle)(VkDevice d){std::lock_guard<std::mutex> lock(warm_mutex());return (::vkDeviceWaitIdle)(d);}
    std::uint32_t warm_family=UINT32_MAX;
    struct GpuWarm {
        static constexpr std::uint64_t start_ns=100000000,end_ns=15000000000,period_us=5000,busy_us=2200;
        VkDevice device;VkQueue queue=VK_NULL_HANDLE;VkShaderModule module=VK_NULL_HANDLE;VkPipelineLayout layout=VK_NULL_HANDLE;VkPipeline pipeline=VK_NULL_HANDLE;
        VkCommandPool pool=VK_NULL_HANDLE;VkCommandBuffer command=VK_NULL_HANDLE;VkFence fence=VK_NULL_HANDLE;
        std::atomic<std::uint64_t> last_draw{0},dispatches{0},busy_ns{0};
        std::mutex mutex;std::condition_variable wake;bool stopping=false;std::thread thread;
        static std::uint64_t now(){return std::uint64_t(std::chrono::duration_cast<std::chrono::nanoseconds>(std::chrono::steady_clock::now().time_since_epoch()).count());}
        GpuWarm(VkDevice d,std::uint32_t family):device(d){
            static const std::uint32_t code[]={
            0x07230203,0x00010500,0x0008000b,0x00000038,0x00000000,0x00020011,0x00000001,0x0006000b,0x00000001,0x4c534c47,0x6474732e,0x3035342e,
            0x00000000,0x0003000e,0x00000000,0x00000001,0x0008000f,0x00000005,0x00000004,0x6e69616d,0x00000000,0x0000000b,0x00000019,0x00000033,
            0x00060010,0x00000004,0x00000011,0x00000040,0x00000001,0x00000001,0x00030003,0x00000002,0x000001c2,0x00040005,0x00000004,0x6e69616d,
            0x00000000,0x00030005,0x00000008,0x00000076,0x00080005,0x0000000b,0x475f6c67,0x61626f6c,0x766e496c,0x7461636f,0x496e6f69,0x00000044,
            0x00030005,0x00000010,0x00000069,0x00030005,0x00000017,0x00000050,0x00040006,0x00000017,0x00000000,0x0000006e,0x00030005,0x00000019,
            0x00000000,0x00040005,0x00000033,0x6b6e6973,0x00000000,0x00040047,0x0000000b,0x0000000b,0x0000001c,0x00030047,0x00000017,0x00000002,
            0x00050048,0x00000017,0x00000000,0x00000023,0x00000000,0x00040047,0x00000037,0x0000000b,0x00000019,0x00020013,0x00000002,0x00030021,
            0x00000003,0x00000002,0x00040015,0x00000006,0x00000020,0x00000000,0x00040020,0x00000007,0x00000007,0x00000006,0x00040017,0x00000009,
            0x00000006,0x00000003,0x00040020,0x0000000a,0x00000001,0x00000009,0x0004003b,0x0000000a,0x0000000b,0x00000001,0x0004002b,0x00000006,
            0x0000000c,0x00000000,0x00040020,0x0000000d,0x00000001,0x00000006,0x0003001e,0x00000017,0x00000006,0x00040020,0x00000018,0x00000009,
            0x00000017,0x0004003b,0x00000018,0x00000019,0x00000009,0x00040015,0x0000001a,0x00000020,0x00000001,0x0004002b,0x0000001a,0x0000001b,
            0x00000000,0x00040020,0x0000001c,0x00000009,0x00000006,0x00020014,0x0000001f,0x0004002b,0x00000006,0x00000022,0x0019660d,0x0004002b,
            0x00000006,0x00000024,0x3c6ef35f,0x0004002b,0x0000001a,0x00000027,0x00000007,0x0004002b,0x0000001a,0x0000002b,0x00000001,0x0004002b,
            0x00000006,0x0000002e,0x12345678,0x00040020,0x00000032,0x00000004,0x00000006,0x0004003b,0x00000032,0x00000033,0x00000004,0x0004002b,
            0x00000006,0x00000035,0x00000040,0x0004002b,0x00000006,0x00000036,0x00000001,0x0006002c,0x00000009,0x00000037,0x00000035,0x00000036,
            0x00000036,0x00050036,0x00000002,0x00000004,0x00000000,0x00000003,0x000200f8,0x00000005,0x0004003b,0x00000007,0x00000008,0x00000007,
            0x0004003b,0x00000007,0x00000010,0x00000007,0x00050041,0x0000000d,0x0000000e,0x0000000b,0x0000000c,0x0004003d,0x00000006,0x0000000f,
            0x0000000e,0x0003003e,0x00000008,0x0000000f,0x0003003e,0x00000010,0x0000000c,0x000200f9,0x00000011,0x000200f8,0x00000011,0x000400f6,
            0x00000013,0x00000014,0x00000000,0x000200f9,0x00000015,0x000200f8,0x00000015,0x0004003d,0x00000006,0x00000016,0x00000010,0x00050041,
            0x0000001c,0x0000001d,0x00000019,0x0000001b,0x0004003d,0x00000006,0x0000001e,0x0000001d,0x000500b0,0x0000001f,0x00000020,0x00000016,
            0x0000001e,0x000400fa,0x00000020,0x00000012,0x00000013,0x000200f8,0x00000012,0x0004003d,0x00000006,0x00000021,0x00000008,0x00050084,
            0x00000006,0x00000023,0x00000021,0x00000022,0x00050080,0x00000006,0x00000025,0x00000023,0x00000024,0x0004003d,0x00000006,0x00000026,
            0x00000008,0x000500c2,0x00000006,0x00000028,0x00000026,0x00000027,0x00050080,0x00000006,0x00000029,0x00000025,0x00000028,0x0003003e,
            0x00000008,0x00000029,0x000200f9,0x00000014,0x000200f8,0x00000014,0x0004003d,0x00000006,0x0000002a,0x00000010,0x00050080,0x00000006,
            0x0000002c,0x0000002a,0x0000002b,0x0003003e,0x00000010,0x0000002c,0x000200f9,0x00000011,0x000200f8,0x00000013,0x0004003d,0x00000006,
            0x0000002d,0x00000008,0x000500aa,0x0000001f,0x0000002f,0x0000002d,0x0000002e,0x000300f7,0x00000031,0x00000000,0x000400fa,0x0000002f,
            0x00000030,0x00000031,0x000200f8,0x00000030,0x0004003d,0x00000006,0x00000034,0x00000008,0x0003003e,0x00000033,0x00000034,0x000200f9,
            0x00000031,0x000200f8,0x00000031,0x000100fd,0x00010038};
            try{
                vkGetDeviceQueue(device,family,0,&queue);
                VkShaderModuleCreateInfo mi{};mi.sType=VK_STRUCTURE_TYPE_SHADER_MODULE_CREATE_INFO;mi.codeSize=sizeof(code);mi.pCode=code;
                check(vkCreateShaderModule(device,&mi,nullptr,&module),"GPU warm shader");
                VkPushConstantRange range{VK_SHADER_STAGE_COMPUTE_BIT,0,4};VkPipelineLayoutCreateInfo li{};li.sType=VK_STRUCTURE_TYPE_PIPELINE_LAYOUT_CREATE_INFO;li.pushConstantRangeCount=1;li.pPushConstantRanges=&range;
                check(vkCreatePipelineLayout(device,&li,nullptr,&layout),"GPU warm layout");
                VkComputePipelineCreateInfo ci{};ci.sType=VK_STRUCTURE_TYPE_COMPUTE_PIPELINE_CREATE_INFO;ci.layout=layout;ci.stage.sType=VK_STRUCTURE_TYPE_PIPELINE_SHADER_STAGE_CREATE_INFO;
                ci.stage.stage=VK_SHADER_STAGE_COMPUTE_BIT;ci.stage.module=module;ci.stage.pName="main";
                check(::vkCreateComputePipelines(device,VK_NULL_HANDLE,1,&ci,nullptr,&pipeline),"GPU warm pipeline");
                VkCommandPoolCreateInfo pi{};pi.sType=VK_STRUCTURE_TYPE_COMMAND_POOL_CREATE_INFO;pi.queueFamilyIndex=family;pi.flags=VK_COMMAND_POOL_CREATE_RESET_COMMAND_BUFFER_BIT;
                check(vkCreateCommandPool(device,&pi,nullptr,&pool),"GPU warm pool");
                VkCommandBufferAllocateInfo ai{};ai.sType=VK_STRUCTURE_TYPE_COMMAND_BUFFER_ALLOCATE_INFO;ai.commandPool=pool;ai.commandBufferCount=1;
                check(vkAllocateCommandBuffers(device,&ai,&command),"GPU warm command buffer");
                VkFenceCreateInfo fi{};fi.sType=VK_STRUCTURE_TYPE_FENCE_CREATE_INFO;check(vkCreateFence(device,&fi,nullptr,&fence),"GPU warm fence");
                thread=std::thread([this]{run();});
            }catch(...){release();throw;}
        }
        ~GpuWarm(){{std::lock_guard<std::mutex> lock(mutex);stopping=true;}wake.notify_all();if(thread.joinable())thread.join();release();}
        void release()noexcept{
            if(fence)vkDestroyFence(device,fence,nullptr);
            if(pool)vkDestroyCommandPool(device,pool,nullptr);
            if(pipeline)vkDestroyPipeline(device,pipeline,nullptr);
            if(layout)vkDestroyPipelineLayout(device,layout,nullptr);
            if(module)vkDestroyShaderModule(device,module,nullptr);
        }
        static bool due(std::uint64_t now_ns,std::uint64_t last){return last && now_ns>=last+start_ns && now_ns<last+end_ns;}
        // The next iteration count for busy_us, from the measured time of the last dispatch; at most doubled or halved, so that neither
        // clock changes nor a busy GPU can turn into one long dispatch.
        static std::uint32_t next_iterations(std::uint32_t n,std::uint64_t measured_ns){
            const double scale=double(busy_us*1000)/double(std::max<std::uint64_t>(measured_ns,1));
            return std::uint32_t(std::min(4000000.0,std::max(1000.0,double(n)*std::min(2.0,std::max(0.5,scale)))));
        }
        void run(){
            ::pthread_setname_np(::pthread_self(),"rsx-warm");anyps3_slice::compute_thread();
            std::uint32_t iterations=20000;
            std::unique_lock<std::mutex> lock(mutex);
            while(!stopping){
                const auto start=now();
                if(!due(start,last_draw.load(std::memory_order_relaxed))){wake.wait_for(lock,std::chrono::milliseconds(50));continue;}
                lock.unlock();
                VkCommandBufferBeginInfo begin{};begin.sType=VK_STRUCTURE_TYPE_COMMAND_BUFFER_BEGIN_INFO;begin.flags=VK_COMMAND_BUFFER_USAGE_ONE_TIME_SUBMIT_BIT;
                bool ok=::vkBeginCommandBuffer(command,&begin)==VK_SUCCESS;
                if(ok){::vkCmdBindPipeline(command,VK_PIPELINE_BIND_POINT_COMPUTE,pipeline);::vkCmdPushConstants(command,layout,VK_SHADER_STAGE_COMPUTE_BIT,0,4,&iterations);::vkCmdDispatch(command,64,1,1);ok=::vkEndCommandBuffer(command)==VK_SUCCESS;}
                VkSubmitInfo si{};si.sType=VK_STRUCTURE_TYPE_SUBMIT_INFO;si.commandBufferCount=1;si.pCommandBuffers=&command;
                if(ok){std::lock_guard<std::mutex> queue_lock(warm_mutex());ok=::vkQueueSubmit(queue,1,&si,fence)==VK_SUCCESS;}
                ok=ok && (::vkWaitForFences)(device,1,&fence,VK_TRUE,UINT64_MAX)==VK_SUCCESS && ::vkResetFences(device,1,&fence)==VK_SUCCESS;
                const auto spent=now()-start;lock.lock();
                if(!ok){std::fprintf(stderr,"RSX GPU warm: Vulkan error, thread stopped\n");return;}   // a lost device stops the renderer itself
                dispatches.fetch_add(1,std::memory_order_relaxed);busy_ns.fetch_add(spent,std::memory_order_relaxed);
                iterations=next_iterations(iterations,spent);
                wake.wait_for(lock,std::chrono::microseconds(spent/1000<period_us?period_us-spent/1000:period_us/2),[&]{return stopping;});
            }
        }
    };
    std::unique_ptr<GpuWarm> gpu_warm;
    static bool gpu_warm_enabled(std::uint32_t type){
        const char* v=std::getenv("ANYPS3_RSX_GPU_WARM");if(!v)return type==VK_PHYSICAL_DEVICE_TYPE_DISCRETE_GPU;
        if((*v!='0' && *v!='1') || v[1])throw std::runtime_error("invalid ANYPS3_RSX_GPU_WARM");
        return *v=='1';
    }
    // The first family with compute but no graphics; UINT32_MAX = none (the feature stays off).
    std::uint32_t gpu_warm_family()const{
        std::uint32_t n=0;vkGetPhysicalDeviceQueueFamilyProperties(physical,&n,nullptr);std::vector<VkQueueFamilyProperties> families(n);vkGetPhysicalDeviceQueueFamilyProperties(physical,&n,families.data());
        for(std::uint32_t i=0;i<n;++i)if(families[i].queueCount && (families[i].queueFlags&VK_QUEUE_COMPUTE_BIT) && !(families[i].queueFlags&VK_QUEUE_GRAPHICS_BIT))return i;
        return UINT32_MAX;
    }
    void gpu_warm_start(){if(warm_family!=UINT32_MAX)gpu_warm=std::make_unique<GpuWarm>(device,warm_family);}
    void gpu_warm_stop()noexcept{gpu_warm.reset();}
    bool gpu_warm_drawn=false;   // owner thread: a draw was issued since the last submission
    void gpu_warm_note(){if(gpu_warm_drawn){gpu_warm_drawn=false;if(gpu_warm)gpu_warm->last_draw.store(GpuWarm::now(),std::memory_order_relaxed);}}
#endif
'''
