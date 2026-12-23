"""ANYPS3_PPU_SLICE / ANYPS3_PPU_QUANTUM: accepted values, defaults, and an explicit stop for everything else."""
from pathlib import Path
import os
import shutil
import subprocess
import tempfile
import unittest

from anyps3.program import PPU_SLICES_CPP

PROBE = '#include <cstdio>\n#include <cstdlib>\n#include <stdexcept>\n#include <string>\n' + PPU_SLICES_CPP + r'''
int main() { try { PpuSlices s; std::printf("%u %u\n", 1u << s.slice, 1u << s.quantum); } catch (const std::exception& e) { std::puts(e.what()); return 1; } }
'''


@unittest.skipUnless(shutil.which('c++'), 'Requires native C++ compiler')
class PpuSlicesSwitch(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.directory = tempfile.TemporaryDirectory()
        root = Path(cls.directory.name)
        (root / 'probe.cpp').write_text(PROBE)
        subprocess.run(['c++', '-std=c++17', '-Wall', '-Wextra', '-Werror', str(root / 'probe.cpp'), '-o', str(root / 'probe')], check=True, timeout=300)
        cls.binary = str(root / 'probe')

    @classmethod
    def tearDownClass(cls):
        cls.directory.cleanup()

    def probe(self, **env):
        base = {k: v for k, v in os.environ.items() if not k.startswith('ANYPS3_PPU_')}
        run = subprocess.run([self.binary], env={**base, **env}, capture_output=True, text=True, timeout=60)
        return run.returncode, run.stdout.strip()

    def test_values(self):
        self.assertEqual(self.probe(), (0, '8192 65536'))
        self.assertEqual(self.probe(ANYPS3_PPU_SLICE='1024', ANYPS3_PPU_QUANTUM='16384'), (0, '1024 16384'))
        self.assertEqual(self.probe(ANYPS3_PPU_SLICE='65536', ANYPS3_PPU_QUANTUM='65536'), (0, '65536 65536'))
        self.assertEqual(self.probe(ANYPS3_PPU_SLICE='256', ANYPS3_PPU_QUANTUM='256'), (0, '256 256'))

    def test_invalid_values_stop(self):
        for name in ('ANYPS3_PPU_SLICE', 'ANYPS3_PPU_QUANTUM'):
            for bad in ('', '0', '128', '257', '131072', '1024 ', '+1024', '01024', 'on'):
                code, text = self.probe(**{name: bad})
                self.assertEqual((code, text), (1, f'invalid {name} (a power of two, 256..65536)'), repr(bad))
        self.assertEqual(self.probe(ANYPS3_PPU_QUANTUM='4096'), (1, 'ANYPS3_PPU_QUANTUM is smaller than ANYPS3_PPU_SLICE'))


if __name__ == '__main__':
    unittest.main()
