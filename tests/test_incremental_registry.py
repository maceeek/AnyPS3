"""Incremental publication: the inline admission table after map changes and the CPU-dirty watch registry after watch changes.

Independent expectations: a model of maps, reservations and watches decides from scratch, after every random step, which pages the inline
table must block (never fewer; exactly those when nothing stale can remain) and which watches a write must mark (byte overlap, tested pairwise).
"""
import unittest
from tests import test_par11_memory


class IncrementalRegistry(unittest.TestCase):
    native = test_par11_memory.Parallel11Memory.native

    def test_table_and_registry_follow_model(self):
        self.native('incremental-registry', r'''
 using Flat=GuestMemory::InlineFlat;
 GuestMemory m;m.host_access_observer=[](const void*,std::uint64_t,bool){};m.host_access_observer.filtered=true;m.host_access_observer.supports_exact_bytes=true;
 m.map(0x10000,0x8000,6,nullptr,0);auto retained=m.regions[0].bytes;
 m.enable_concurrency();m.enable_page_broker();if(!m.inline_enabled.load(std::memory_order_acquire)){std::puts("no inline view");return 0;}
 unsigned seed=12345;auto lcg=[&]{seed=seed*1664525u+1013904223u;return seed>>16;};
 struct Watch {std::shared_ptr<GuestMemory::CpuDirtyWatch> token;std::vector<std::pair<std::uint8_t*,unsigned>> spans;};
 std::vector<Watch> watches;std::vector<std::pair<std::uint8_t*,unsigned>> observed;
 auto region=[&](std::uint64_t base){return std::find_if(m.regions.begin(),m.regions.end(),[&](const auto& r){return r.base==base;});};
 auto drop=[&](std::uint64_t base){{GuestMemory::RawPermit raw(m);m.regions.erase(region(base));}m.mapping_changed();};
 auto check=[&]{
  auto overlaps=[](const std::uint8_t* a,unsigned n,const std::uint8_t* b,unsigned k){return a<b+k && b<a+n;};
  for(std::uint64_t page=0;page<0x100;++page){unsigned want=Flat::no_load|Flat::no_store;
   for(const auto& r:m.regions)if(r.base<=page<<12 && (page<<12)+4096<=r.base+r.bytes->size()){
    const auto* p=r.bytes->data()+((page<<12)-r.base);want=((r.flags&4)?0:Flat::no_load)|(((r.flags&2) && !(r.flags&1))?0:Flat::no_store);
    for(const auto& o:observed)if(overlaps(p,4096,o.first,o.second))want|=Flat::observed;
    for(const auto& w:watches)for(const auto& s:w.spans)if(overlaps(p,4096,s.first,s.second))want|=Flat::dirty;}
   const unsigned got=m.inline_flat.table[page].load();
   if(got!=want){std::fprintf(stderr,"page %llx table %x want %x\n",(unsigned long long)page,got,want);std::abort();}}
 };
 check();
 for(unsigned step=0;step<1500;++step){
  const std::uint64_t base=0x20000+(lcg()%8)*0x10000;
  switch(lcg()%6){
  case 0:if(region(base)==m.regions.end())m.map(base,0x1000*(1+lcg()%8),lcg()%4?6:4,nullptr,0);break;
  case 1:if(const auto r=region(base);r!=m.regions.end()){const auto* p=r->bytes->data();const auto n=r->bytes->size();   // no live watch may name the backing
    bool used=false;for(const auto& w:watches)for(const auto& s:w.spans)used|=s.first>=p && s.first<p+n;for(const auto& o:observed)used|=o.first>=p && o.first<p+n;
    if(!used)drop(base);}break;
  case 2:{   // the retained backing gets, or loses, a second guest address while it is watched
    if(region(0xc0000)!=m.regions.end())drop(0xc0000);
    else {{GuestMemory::RawPermit raw(m);m.regions.push_back({0xc0000,6,retained});}m.mapping_changed();}}break;
  case 3:{Watch w;std::vector<GuestMemory::Range> ranges;for(unsigned i=0,n=1+lcg()%3;i<n;++i){const unsigned at=lcg()%0x7000,size=1+lcg()%0xf00;ranges.push_back(m.range(0x10000+at,size,false));w.spans.push_back({retained->data()+at,size});}
    w.token=m.watch_cpu_dirty(std::move(ranges));w.token->consume();watches.push_back(std::move(w));}break;
  case 4:if(!watches.empty()){const auto i=lcg()%watches.size();std::weak_ptr<GuestMemory::CpuDirtyWatch> gone=watches[i].token;m.unwatch_cpu_dirty(watches[i].token);watches.erase(watches.begin()+i);assert(gone.expired());}break;
  default:{const unsigned at=lcg()%0x7000,size=1+lcg()%0xf00;
    if(!observed.empty() && lcg()%2){GuestMemory::RawPermit raw(m);m.host_access_observer.watch(observed.back().first,observed.back().second,false);observed.pop_back();}
    else{GuestMemory::RawPermit raw(m);m.host_access_observer.watch(retained->data()+at,size);observed.push_back({retained->data()+at,size});}}
  }
  check();
  // A write marks exactly the overlapping watches, through both publication paths.
  auto* p=retained->data()+lcg()%0x7ff0;const unsigned size=1u<<(lcg()%4);const bool gpu=lcg()%2;
  if(gpu)m.publish_gpu_write(p,size);else m.publish_cpu_write(p,size);
  for(auto& w:watches){bool want=false;for(const auto& s:w.spans)want|=p<s.first+s.second && s.first<p+size;assert(w.token->consume()==want);}
  const auto& list=*m.cpu_dirty_registry->current;std::uintptr_t reach=0;std::size_t spans=0;for(const auto& w:watches)spans+=w.token->spans.size();assert(list.index.size()==spans);
  for(std::size_t i=0;i<spans;++i){reach=std::max(reach,list.index[i].last);assert(list.index[i].reach==reach && (!i || list.index[i-1].first<=list.index[i].first));}
 }
 // A map that is missing in the view for a while (its mremap failed) returns with its watches and observers, although it is not new.
 {Watch w;w.token=m.watch_cpu_dirty(m.range(0x12000,64,false));w.spans.push_back({retained->data()+0x2000,64});watches.push_back(std::move(w));}
 {GuestMemory::RawPermit raw(m);m.host_access_observer.watch(retained->data()+0x4000,64);observed.push_back({retained->data()+0x4000,64});}
 check();{auto& maps=m.inline_flat.maps;const auto gone=std::find_if(maps.begin(),maps.end(),[](const auto& map){return map.guest==0x10000;});assert(gone!=maps.end());maps.erase(gone);}
 for(unsigned page=0x10;page<0x18;++page)m.inline_flat.table[page].store(Flat::no_load|Flat::no_store);
 m.map(0xe0000,0x1000,6,nullptr,0);check();
 // A list held by a GPU writer keeps the removed watch alive until the holder is gone and the registry changes again.
 while(!watches.empty()){m.unwatch_cpu_dirty(watches.back().token);watches.pop_back();}
 auto token=m.watch_cpu_dirty(m.range(0x10000,64,false));std::weak_ptr<GuestMemory::CpuDirtyWatch> weak=token;
 auto held=std::atomic_load(&m.gpu_dirty_watches);m.unwatch_cpu_dirty(token);token.reset();assert(!weak.expired());held->mark(retained->data(),4);held.reset();
 auto other=m.watch_cpu_dirty(m.range(0x10000,64,false));assert(weak.expired());m.unwatch_cpu_dirty(other);
''')


if __name__ == '__main__':
    unittest.main()
