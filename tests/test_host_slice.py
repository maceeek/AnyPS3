"""Time slices and L3 placement of the latency-critical threads (host_slice.py), read back from the kernel with an independent definition of sched_attr."""
import os
from pathlib import Path
import platform
import shutil
import subprocess
import tempfile
import unittest

from anyps3.host_slice import CPP

MAIN = r'''
#include <cstdio>
#include <cstring>
#include <thread>
static unsigned long long slice(){unsigned char b[48]{};if(::syscall(SYS_sched_getattr,0,b,48,0))return ~0ull;unsigned long long v;std::memcpy(&v,b+24,8);return v;}
static int niceness(){unsigned char b[48]{};::syscall(SYS_sched_getattr,0,b,48,0);int v;std::memcpy(&v,b+16,4);return v;}
static void show(const cpu_set_t& set){bool any=false;for(int i=0;i<CPU_SETSIZE;++i)if(CPU_ISSET(i,&set)){std::printf(any?",%d":"%d",i);any=true;}std::puts(any?"":"-");}
static void now(){cpu_set_t set;sched_getaffinity(0,sizeof set,&set);show(set);}
int main(int argc,char** argv){try{
 if(argc==4){cpu_set_t allowed;CPU_ZERO(&allowed);const std::string text=argv[3];for(std::size_t at=0;at<text.size();){std::size_t used=0;CPU_SET(std::stoi(text.substr(at),&used),&allowed);at+=used+1;}
    const auto s=anyps3_slice::split_of(allowed,argv[1],std::atoi(argv[2]));if(!s.active){std::puts("none");return 0;}show(s.critical);show(s.compute);return 0;}
 if(argc==2){anyps3_slice::check_settings();now();std::thread([]{anyps3_slice::latency_thread();now();std::thread([]{anyps3_slice::compute_thread();now();}).join();}).join();now();return 0;}
 (void)anyps3_slice::configured_us();const auto system=slice();const int nice=niceness();unsigned long long latency=0,child=0,compute=0;
 std::thread([&]{anyps3_slice::latency_thread();latency=slice();if(niceness()!=nice)std::abort();
    std::thread([&]{child=slice();anyps3_slice::compute_thread();compute=slice();}).join();}).join();
 std::printf("%llu %llu %llu %llu %llu\n",system,latency,child,compute,slice());
}catch(const std::runtime_error& e){std::fprintf(stderr,"%s\n",e.what());return 3;}}
'''


@unittest.skipUnless(shutil.which('c++') and platform.system() == 'Linux', 'Requires Linux and a native C++ compiler')
class HostSliceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.directory = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.directory.cleanup)
        source = Path(cls.directory.name) / 'slice.cpp'
        cls.binary = source.with_suffix('')
        source.write_text(CPP + MAIN)
        built = subprocess.run(['c++', '-std=c++17', '-Wall', '-Wextra', '-Werror', '-pthread', str(source), '-o', str(cls.binary)], capture_output=True, text=True)
        assert built.returncode == 0, built.stderr

    def run_slice(self, value=None):
        env = {k: v for k, v in os.environ.items() if k != 'ANYPS3_SCHED_SLICE_US'}
        if value is not None:
            env['ANYPS3_SCHED_SLICE_US'] = value
        return subprocess.run([self.binary], env=env, capture_output=True, text=True)

    @unittest.skipUnless(tuple(int(x) for x in platform.release().split('-')[0].split('.')[:2]) >= (6, 12), 'Requires per-thread slices (Linux 6.12)')
    def test_only_the_asking_thread_and_its_children_change_and_compute_returns_to_the_system_slice(self):
        for value, expected in ((None, 100_000), ('250', 250_000)):
            system, latency, child, compute, main = map(int, self.run_slice(value).stdout.split())
            self.assertEqual((latency, child), (expected, expected))
            self.assertEqual((compute, main), (system, system))
            self.assertNotEqual(system, expected)

    def test_zero_changes_nothing_and_invalid_values_stop(self):
        self.assertEqual(len(set(self.run_slice('0').stdout.split())), 1)
        for bad in ('', '99', '100001', '-1', '1ms', '9999999'):
            run = self.run_slice(bad)
            self.assertEqual((run.returncode, 'invalid ANYPS3_SCHED_SLICE_US' in run.stderr), (3, True), bad)

    def split(self, domains, allowed, minimum=2, level='3\n'):
        """domains: CPU -> shared_cpu_list text (None: no cache directory)."""
        with tempfile.TemporaryDirectory() as root:
            for cpu, text in domains.items():
                if text is not None:
                    path = Path(root) / f'cpu{cpu}' / 'cache' / 'index3'
                    path.mkdir(parents=True)
                    (path / 'level').write_text(level)
                    (path / 'shared_cpu_list').write_text(text)
            run = subprocess.run([self.binary, root, str(minimum), ','.join(map(str, allowed))], capture_output=True, text=True)
            self.assertEqual(run.returncode, 0, run.stderr)
            return run.stdout.split()

    def test_critical_threads_get_the_largest_cache_domain_and_compute_threads_the_rest(self):
        two = {**{c: '0-2,6-8\n' for c in (0, 1, 2, 6, 7, 8)}, **{c: '3-5,9-11\n' for c in (3, 4, 5, 9, 10, 11)}}
        self.assertEqual(self.split(two, range(12)), ['0,1,2,6,7,8', '3,4,5,9,10,11'])
        self.assertEqual(self.split(two, range(6)), ['0,1,2', '3,4,5'])            # one hardware thread per core
        self.assertEqual(self.split(two, (0, 1, 3, 4, 5)), ['3,4,5', '0,1'])       # the larger usable domain
        three = {c: f'{c // 2 * 2}-{c // 2 * 2 + 1}\n' for c in range(6)}
        self.assertEqual(self.split(three, range(6)), ['0,1', '2,3,4,5'])

    def test_no_split_for_one_domain_too_few_cpus_or_an_unknown_topology(self):
        two = {c: '0-1\n' if c < 2 else '2-3\n' for c in range(4)}
        self.assertEqual(self.split(two, range(4)), ['0,1', '2,3'])
        self.assertEqual(self.split(two, range(4), minimum=3), ['none'])
        self.assertEqual(self.split(two, (0, 1)), ['none'])
        self.assertEqual(self.split({c: '0-3\n' for c in range(4)}, range(4)), ['none'])
        self.assertEqual(self.split(two, range(4), level='2\n'), ['none'])
        for bad in (None, '', '\n', 'x\n', '2-\n', '3-2\n', '2;3\n', '2-3', '0-1\n', '1-3\n', '2-99999\n'):
            self.assertEqual(self.split({**two, 2: bad}, range(4)), ['none'], repr(bad))

    def test_threads_are_placed_by_the_topology_of_this_host_and_the_switch_keeps_them(self):
        env = {k: v for k, v in os.environ.items() if k != 'ANYPS3_CACHE_SPLIT'}
        run = lambda **more: subprocess.run([self.binary, 'threads'], env={**env, **more}, capture_output=True, text=True)
        allowed, groups = os.sched_getaffinity(0), {}
        for cpu in allowed:
            path = Path(f'/sys/devices/system/cpu/cpu{cpu}/cache/index3/shared_cpu_list')
            if not path.exists():
                self.skipTest('no L3 topology')
            groups.setdefault(path.read_text(), set()).add(cpu)
        ranked = sorted(groups.values(), key=lambda g: (-len(g), min(g)))
        rest = set().union(*ranked[1:])
        split = len(ranked[0]) >= 4 and len(rest) >= 4
        cpus = lambda text: set(map(int, text.split(',')))
        main, latency, compute, after = map(cpus, run().stdout.split())
        self.assertEqual((main, after), (allowed, allowed))
        self.assertEqual((latency, compute), (ranked[0], rest) if split else (allowed, allowed))
        self.assertEqual(set(map(frozenset, map(cpus, run(ANYPS3_CACHE_SPLIT='0').stdout.split()))), {frozenset(allowed)})
        for bad in ('', '2', 'on'):
            stopped = run(ANYPS3_CACHE_SPLIT=bad)
            self.assertEqual((stopped.returncode, 'invalid ANYPS3_CACHE_SPLIT' in stopped.stderr), (3, True), bad)


if __name__ == '__main__':
    unittest.main()
