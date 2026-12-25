# Native tests under sanitizers

Runs the existing native tests with their real C++ compiled under AddressSanitizer + UndefinedBehaviorSanitizer, or under
ThreadSanitizer. No test is edited and nothing changes unless this tool is used: it puts `bin/c++` and `bin/g++` first on `PATH`,
and those wrappers add flags only while `ANYPS3_SANITIZE` is `asan` or `tsan`.

```bash
python scripts/sanitize/run.py tsan OUT -j 4 tests/test_par9_coordinator.py tests/test_rsx_recorder.py
python scripts/sanitize/run.py asan OUT -j 4                 # every tests/test_*.py
python scripts/sanitize/run.py asan OUT -j 1 -k test_name tests/test_services.py
python scripts/sanitize/run.py tsan OUT --collect            # analyse the logs of an existing OUT again
```

`OUT` must be new; use a directory on tmpfs together with `TMPDIR` (the whole suite writes a few hundred MB). Run it in a memory
scope like every heavy job (root `AGENTS.md`); four compiles need about 5 GB. The runner forces the silent audio settings. Select
lavapipe with `ANYPS3_VK_DEVICE=lavapipe VK_DRIVER_FILES=/usr/share/vulkan/icd.d/lvp_icd.json`.

- `OUT/findings.md` lists the distinct reports with the lines of `anyps3/*.py` they come from; `OUT/reports/MODULE/` has the
  complete ones, `OUT/MODULE.log` the test output, `OUT/results.json` the status of every module.
- Each finding is marked by who made the access: the runtime (no mark), `(test)` for the test's own code looking at a running
  thread, `(library)` for a library that is not instrumented, such as the Vulkan driver.
- Reports do not change the exit status of the tested program. A failed test is a separate result, often a time limit: programs run
  several times slower. Python-side time limits are multiplied by `ANYPS3_SANITIZE_TIMEOUT_SCALE` (default 10), those inside
  the C++ tests are not.

| variable | meaning |
| --- | --- |
| `ANYPS3_SANITIZE` | `asan` (with UBSan and `float-cast-overflow`, libstdc++ assertions and `std::vector` annotations) or `tsan`; set by `run.py` |
| `ANYPS3_SANITIZE_CXX` | compiler; default `clang++`, else the real `c++` |
| `ANYPS3_SANITIZE_OPT` | optimization level, default `-O1` |

## Limits

- **NVIDIA driver.** ThreadSanitizer itself crashes with it (`SEGV on unknown address 0x000000001048` in a driver thread), so the tests
  that select the NVIDIA driver give no result with `tsan`. The crash also ends with exit status 0; look for `SEGV` in the findings.
- **Not combinable:** tests with an address-space limit (`test_rsx_scalar_fp`) cannot start under `asan`; ThreadSanitizer delays
  asynchronous signals, so `test_sample_profile*` collects too few samples; `test_par8` replaces `operator delete`, which clashes with
  Clang's `tsan`; `test_ppu_compact` (GCC assembly) needs `ANYPS3_SANITIZE_CXX=/usr/bin/g++`.

- **Clang instead of GCC.** The builds of the game use GCC. Clang needs about a third of the time and memory here, but it does not
  compile the MOVBE assembly paths of `par_memory.py` / `ppu_compact.py`, which are for GCC only.
- **Inline assembly** and uninstrumented libraries are invisible to both tools. ThreadSanitizer does not model standalone
  `std::atomic_thread_fence`; code that relies on one is reported although it is correct.
- **Aliased guest memory.** The same guest byte is mapped at several host addresses. ThreadSanitizer sees them as different memory: it
  misses races across views, and an ordering made through one view does not count in another.
- AddressSanitizer knows heap, stack and globals. Guest memory is one large mapping, so a wrong guest address inside it is not found.

## Suppressions

`tsan.supp` and `ubsan.supp`. Every entry names one function and gives the reason. Do not add an entry that would hide the runtime's
own state (queues, caches, worker flags, page broker, command recorder, audio, file I/O).
