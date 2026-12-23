"""Program text in transparent huge pages: same bytes, same addresses, same behaviour; the switch and a refusing kernel keep the file mapping.

The oracle is the kernel's view (/proc/self/smaps) and the executable file itself, not the code under test: after the call the
bytes of the whole text segment equal the file, the moved range is r-x and anonymous, functions in it return the same values
from an old and a new thread, and a C++ exception thrown inside it still unwinds.
"""
from pathlib import Path
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

from anyps3.program import TEXT_HUGEPAGES_CPP

FUNCTIONS = 48
PROBE = r'''
#include <stdexcept>
#include <string>
#include <thread>
#include <fstream>
#include <vector>
#include <sys/mman.h>
#include <cstdarg>
#include <cerrno>
#include <cstdlib>
static void* fake_mremap(void* a, std::size_t b, std::size_t c, int flags, void* to) {
    if (std::getenv("FAKE_MREMAP_FAIL")) { errno = ENOMEM; return MAP_FAILED; }
    return mremap(a, b, c, flags, to);
}
#define mremap fake_mremap
''' + TEXT_HUGEPAGES_CPP + r'''
// 128 KiB of padding per function spreads the functions over several 2 MiB pages.
template<int N> [[gnu::noinline]] int body(int x) {
    asm volatile("jmp 1f\n.fill 131072,1,0xcc\n1:");
    if (x < 0) throw std::runtime_error("thrown " + std::to_string(N));
    return x * 3 + N;
}
template<int... N> static std::vector<int(*)(int)> table(std::integer_sequence<int, N...>) { return {&body<N>...}; }
static long run(const std::vector<int(*)(int)>& f) {
    long sum = 0;
    for (std::size_t i = 0; i < f.size(); ++i) { sum += f[i](int(i)); try { f[i](-1); } catch (const std::runtime_error& e) { sum += e.what() == "thrown " + std::to_string(i) ? 1000 : -1; } }
    return sum;
}
int main() {
    const auto f = table(std::make_integer_sequence<int, ''' + str(FUNCTIONS) + r'''>());
    const long before = run(f);
    anyps3_text_hugepages();
    long after = run(f), threaded = 0;
    std::thread([&] { threaded = run(f); }).join();
    std::ifstream maps("/proc/self/smaps"); std::string line; bool executable = false; long anonymous = 0, writable = 0;
    const auto probe = reinterpret_cast<std::uintptr_t>(f[f.size() / 2]);
    while (std::getline(maps, line)) {
        std::uintptr_t a, b; char mode[5];
        if (std::sscanf(line.c_str(), "%lx-%lx %4s", &a, &b, mode) == 3) { executable = probe >= a && probe < b; if (executable && mode[1] == 'w') writable = 1; }
        long kb; if (executable && std::sscanf(line.c_str(), "Anonymous: %ld kB", &kb) == 1) anonymous = kb;
    }
    // The whole text segment against the file.
    struct Seg { std::uintptr_t at; std::size_t offset, size; } seg{};
    dl_iterate_phdr([](dl_phdr_info* i, std::size_t, void* o) { for (int k = 0; k < i->dlpi_phnum; ++k) { const auto& p = i->dlpi_phdr[k];
        if (p.p_type == PT_LOAD && (p.p_flags & PF_X)) *static_cast<Seg*>(o) = {std::uintptr_t(i->dlpi_addr + p.p_vaddr), p.p_offset, p.p_filesz}; } return 1; }, &seg);
    std::ifstream exe("/proc/self/exe", std::ios::binary); std::vector<char> bytes(seg.size); exe.seekg(long(seg.offset)); exe.read(bytes.data(), long(bytes.size()));
    const bool same = exe.good() && !std::memcmp(bytes.data(), reinterpret_cast<const void*>(seg.at), seg.size);
    std::printf("%ld %ld %ld %ld %ld %d\n", before, after, threaded, anonymous, writable, int(same));
}
'''


@unittest.skipUnless(shutil.which('c++') and sys.platform == 'linux', 'Requires a native C++ compiler on Linux')
class TextHugepages(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.directory = tempfile.TemporaryDirectory()
        root = Path(cls.directory.name)
        (root / 'probe.cpp').write_text(PROBE)
        build = subprocess.run(['c++', '-std=c++17', '-O2', '-Wall', '-Wextra', '-Werror', '-pthread', str(root / 'probe.cpp'),
                                '-o', str(root / 'probe')], capture_output=True, text=True, timeout=300)
        assert build.returncode == 0, build.stderr[-4000:]
        cls.probe = str(root / 'probe')

    @classmethod
    def tearDownClass(cls):
        cls.directory.cleanup()

    def run_probe(self, expect=0, **env):
        base = {k: v for k, v in os.environ.items() if k not in ('ANYPS3_TEXT_HUGEPAGES', 'FAKE_MREMAP_FAIL')}
        result = subprocess.run([self.probe], env={**base, **env}, capture_output=True, text=True, timeout=60)
        self.assertEqual(result.returncode, expect, result.stderr)
        return [int(x) for x in result.stdout.split()], result.stderr

    # sum of 3i + i over the functions, plus 1000 per exception caught with the right text
    TOTAL = sum(4 * i + 1000 for i in range(FUNCTIONS))

    def check(self, values, moved):
        before, after, threaded, anonymous, writable, same = values
        self.assertEqual((before, after, threaded), (self.TOTAL,) * 3)
        self.assertEqual((writable, same), (0, 1))
        (self.assertGreaterEqual if moved else self.assertLess)(anonymous, 2048)

    def test_moves_whole_huge_pages(self):
        for env in ({}, {'ANYPS3_TEXT_HUGEPAGES': '1'}):
            values, stderr = self.run_probe(**env)
            self.check(values, True)
            self.assertEqual(stderr, '')

    def test_switch_and_refusal_keep_the_file_mapping(self):
        values, stderr = self.run_probe(ANYPS3_TEXT_HUGEPAGES='0')
        self.check(values, False)
        self.assertEqual(stderr, '')
        values, stderr = self.run_probe(FAKE_MREMAP_FAIL='1')
        self.check(values, False)
        self.assertIn('mremap failed: Cannot allocate memory', stderr)

    def test_invalid_switch_stops(self):
        for bad in ('', '2', 'yes'):
            _, stderr = self.run_probe(expect=2, ANYPS3_TEXT_HUGEPAGES=bad)
            self.assertIn('invalid ANYPS3_TEXT_HUGEPAGES', stderr)


if __name__ == '__main__':
    unittest.main()
