"""One hardware thread per core: the CPU set the process ends up with, against sets written by hand for given topologies.

The probe reads a made-up topology directory, so the expectations do not depend on this machine; only CPUs 0-3 must exist.
"""
from pathlib import Path
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

from anyps3.program import CORE_POLICY_CPP

PROBE = CORE_POLICY_CPP + r'''
#include <thread>
int main(int argc, char** argv) {
    cpu_set_t set; CPU_ZERO(&set);
    for (const char* p = argv[3]; *p; ++p) CPU_SET(*p - '0', &set);
    if (argc != 4 || sched_setaffinity(0, sizeof set, &set)) return 3;
    anyps3_core_policy(argv[1], std::atoi(argv[2]));
    auto show = [] { cpu_set_t now; sched_getaffinity(0, sizeof now, &now); for (int i = 0; i < 8; ++i) if (CPU_ISSET(i, &now)) std::printf("%d", i); std::puts(""); };
    show(); std::fflush(stdout); std::thread(show).join();   // threads created later inherit it
}
'''


@unittest.skipUnless(shutil.which('c++') and sys.platform == 'linux', 'Requires a native C++ compiler on Linux')
@unittest.skipUnless(hasattr(os, 'sched_getaffinity') and {0, 1, 2, 3} <= os.sched_getaffinity(0), 'Requires CPUs 0-3')
class CorePolicy(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.directory = tempfile.TemporaryDirectory()
        cls.root = Path(cls.directory.name)
        (cls.root / 'probe.cpp').write_text(PROBE)
        build = subprocess.run(['c++', '-std=c++17', '-O1', '-Wall', '-Wextra', '-Werror', '-pthread', str(cls.root / 'probe.cpp'),
                                '-o', str(cls.root / 'probe')], capture_output=True, text=True, timeout=300)
        assert build.returncode == 0, build.stderr[-4000:]

    @classmethod
    def tearDownClass(cls):
        cls.directory.cleanup()

    def cpus(self, siblings, allowed='0123', minimum=2, expect=0, **env):
        with tempfile.TemporaryDirectory(dir=self.root) as topology:
            for cpu, text in enumerate(siblings):
                if text is not None:
                    path = Path(topology) / f'cpu{cpu}' / 'topology'
                    path.mkdir(parents=True)
                    (path / 'thread_siblings_list').write_text(text)
            base = {k: v for k, v in os.environ.items() if k != 'ANYPS3_ONE_THREAD_PER_CORE'}
            run = subprocess.run([str(self.root / 'probe'), topology, str(minimum), allowed], env={**base, **env},
                                 capture_output=True, text=True, timeout=60)
            self.assertEqual(run.returncode, expect, run.stderr)
            if expect:
                return run.stderr
            process, thread = run.stdout.split()
            self.assertEqual(process, thread)
            return process

    SPLIT, ADJACENT = ['0,2\n', '1,3\n', '0,2\n', '1,3\n'], ['0-1\n', '0-1\n', '2-3\n', '2-3\n']

    def test_one_thread_of_each_core(self):
        self.assertEqual(self.cpus(self.SPLIT), '01')
        self.assertEqual(self.cpus(self.ADJACENT), '02')
        self.assertEqual(self.cpus(self.SPLIT, ANYPS3_ONE_THREAD_PER_CORE='1'), '01')
        self.assertEqual(self.cpus(['0\n', '1\n', '2\n', '3\n']), '0123')      # no SMT

    def test_stays_inside_the_inherited_set(self):
        self.assertEqual(self.cpus(self.SPLIT, allowed='123'), '12')           # core 0 is reachable only through CPU 2
        self.assertEqual(self.cpus(self.ADJACENT, allowed='13'), '13')

    def test_unchanged_when_too_few_cores_unknown_topology_or_switched_off(self):
        self.assertEqual(self.cpus(self.SPLIT, minimum=3), '0123')
        self.assertEqual(self.cpus(['0,2\n', None, '0,2\n', '1,3\n']), '0123')
        for bad in ('', 'x\n', '0,x\n', '2-0\n', '0;2\n', '1,3\n'):            # the last one does not list CPU 0 itself
            self.assertEqual(self.cpus([bad, '1,3\n', '0,2\n', '1,3\n']), '0123', repr(bad))
        self.assertEqual(self.cpus(self.SPLIT, ANYPS3_ONE_THREAD_PER_CORE='0'), '0123')

    def test_invalid_switch_stops(self):
        for bad in ('', '2', 'on'):
            self.assertIn('invalid ANYPS3_ONE_THREAD_PER_CORE', self.cpus(self.SPLIT, expect=2, ANYPS3_ONE_THREAD_PER_CORE=bad))


if __name__ == '__main__':
    unittest.main()
