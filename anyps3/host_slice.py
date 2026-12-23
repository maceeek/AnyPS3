"""Scheduler time slices and cache placement of the latency-critical host threads.

The guest coordinator, the RSX owner and the draw recorder sleep and wake thousands of times per frame while the SPU lanes and the
pipeline warmer compute for milliseconds.  Under EEVDF a woken thread may have to wait for the end of the running thread's slice
(1.6-2.8 ms).  HIRES10 measured it from outside (schedstat, 90 s walks): the RSX owner was runnable but queued for more than 1 ms
800-1160 times per walk; with a 100 us slice for these three threads 100-150 times, and fewer late frames in both pairs of runs.
A shorter slice is a request for latency, not for more CPU time: the share stays that of the nice value.  Raising the nice
value itself did not help.

sched_attr.sched_runtime of a SCHED_OTHER thread is its slice since Linux 6.12 (0 = the system's default); an older kernel ignores
it.  It needs no privilege.  Threads inherit it, so compute threads ask for the default.  ANYPS3_SCHED_SLICE_US sets the length of
the short slice in microseconds (100..100000, default 100; 0 leaves every thread as the system made it).

Placement: on a processor with several L3 caches the kernel packs these cooperating threads onto the cores of one cache (HIRES10:
~200k run samples on one half of a 2 x 6 core CPU, ~20k on the other, with up to 9 runnable threads), so the three critical threads
queue behind SPU lanes while other cores idle.  The critical threads keep one L3 domain (the largest; equal sizes: the lowest CPU) and
the compute threads get the others.  Two alternating pairs of 90 s walks at render scale 2: late frames outside the game's own reload
bursts 12/6 with the split, 17/16 without; reserving three cores of a shared domain instead was clearly worse (106/64).  Nothing is
placed when the process may use only one L3 domain, when either side would have fewer than four CPUs, or when the topology cannot be
read.  ANYPS3_CACHE_SPLIT=0 switches the placement off.
"""

CPP = r'''
#ifndef ANYPS3_HOST_SLICE
#define ANYPS3_HOST_SLICE
#if defined(__linux__)
#include <sched.h>
#include <sys/syscall.h>
#include <unistd.h>
#endif
#include <algorithm>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <vector>
#include <stdexcept>
#include <string>
namespace anyps3_slice {
struct Attributes {std::uint32_t size=0,policy=0;std::uint64_t flags=0;std::int32_t nice=0;std::uint32_t priority=0;std::uint64_t runtime=0,deadline=0,period=0;};
static_assert(sizeof(Attributes)==48,"sched_attr version 0");
inline std::uint64_t configured_us(){
    static const std::uint64_t value=[]()->std::uint64_t{const char* v=std::getenv("ANYPS3_SCHED_SLICE_US");if(!v)return 100;
        const std::string text=v;
        if(text.empty() || text.size()>6 || text.find_first_not_of("0123456789")!=std::string::npos)throw std::runtime_error("invalid ANYPS3_SCHED_SLICE_US");
        const auto n=std::stoul(text);if(n && (n<100 || n>100000))throw std::runtime_error("invalid ANYPS3_SCHED_SLICE_US (0 or 100..100000)");
        return n;}();
    return value;
}
// Best effort: a host that refuses keeps its scheduling. Only an ordinary time-shared thread is touched.
inline void request(std::uint64_t us){
#if defined(__linux__) && defined(SYS_sched_setattr) && defined(SYS_sched_getattr)
    Attributes a;
    if(syscall(SYS_sched_getattr,0,&a,sizeof a,0) || a.policy!=0 || a.runtime==us*1000)return;
    a.size=sizeof a;a.flags=0;a.runtime=us*1000;(void)syscall(SYS_sched_setattr,0,&a,0);
#else
    (void)us;
#endif
}
inline bool split_enabled(){
    static const bool value=[]{const char* v=std::getenv("ANYPS3_CACHE_SPLIT");if(!v)return true;
        const std::string text=v;if(text!="0" && text!="1")throw std::runtime_error("invalid ANYPS3_CACHE_SPLIT: expected 0 or 1");
        return text=="1";}();
    return value;
}
// An invalid setting stops here, before a thread that could not report it exists.
inline void check_settings(){(void)configured_us();(void)split_enabled();}
#if defined(__linux__)
struct Split {bool active=false;cpu_set_t critical,compute;};
// The L3 domains among the CPUs of `allowed`. Any unreadable or contradictory entry: no split.
inline Split split_of(const cpu_set_t& allowed,const char* root,int minimum){
    Split out;CPU_ZERO(&out.critical);CPU_ZERO(&out.compute);std::vector<cpu_set_t> domains;cpu_set_t covered;CPU_ZERO(&covered);
    for(int cpu=0;cpu<CPU_SETSIZE;++cpu){
        if(!CPU_ISSET(cpu,&allowed) || CPU_ISSET(cpu,&covered))continue;
        const auto dir=std::string(root)+"/cpu"+std::to_string(cpu)+"/cache/index3/";
        auto line=[&](const char* name){std::string text;if(std::FILE* f=std::fopen((dir+name).c_str(),"r")){char b[1024];if(std::fgets(b,sizeof b,f))text=b;std::fclose(f);}return text;};
        const auto level=line("level"),list=line("shared_cpu_list");
        if(level!="3\n" || list.empty() || list.back()!='\n')return out;
        cpu_set_t domain;CPU_ZERO(&domain);
        for(const char* p=list.c_str();*p!='\n';){
            char* end=nullptr;const long first=std::strtol(p,&end,10);long last=first;if(end==p)return out;
            if(*end=='-'){p=end+1;last=std::strtol(p,&end,10);if(end==p)return out;}
            if(first<0 || last<first || last>=CPU_SETSIZE || (*end!=',' && *end!='\n'))return out;
            for(long i=first;i<=last;++i){if(CPU_ISSET(int(i),&covered))return out;if(CPU_ISSET(int(i),&allowed))CPU_SET(int(i),&domain);}
            p=*end==','?end+1:end;}
        if(!CPU_ISSET(cpu,&domain))return out;
        CPU_OR(&covered,&covered,&domain);domains.push_back(domain);
    }
    if(domains.size()<2)return out;
    const auto largest=std::max_element(domains.begin(),domains.end(),[](const cpu_set_t& a,const cpu_set_t& b){return CPU_COUNT(&a)<CPU_COUNT(&b);});
    out.critical=*largest;CPU_XOR(&out.compute,&covered,&out.critical);
    out.active=CPU_COUNT(&out.critical)>=minimum && CPU_COUNT(&out.compute)>=minimum;return out;
}
// Decided once, from the CPU set of the first thread that asks: it still has the set of the process.
inline const Split& process_split(){
    static const Split value=[]{Split none;cpu_set_t allowed;CPU_ZERO(&allowed);
        if(!split_enabled() || sched_getaffinity(0,sizeof allowed,&allowed))return none;
        return split_of(allowed,"/sys/devices/system/cpu",4);}();
    return value;
}
// Best effort like the slice: a refused set (a cpuset changed meanwhile) leaves the thread where it was.
inline void place(bool critical){if(const auto& s=process_split();s.active)(void)sched_setaffinity(0,sizeof(cpu_set_t),critical?&s.critical:&s.compute);}
#else
inline void place(bool){}
#endif
// The calling thread waits often and must continue at once / computes for long stretches.
inline void latency_thread(){if(const auto us=configured_us())request(us);place(true);}
inline void compute_thread(){if(configured_us())request(0);place(false);}
}
#endif
'''
