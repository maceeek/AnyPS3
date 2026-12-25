# Current state — 2026-12-24

This page is the whole current state. It keeps the last game measurement on the PC (HIRES10, 2026-12-23) and what is needed to continue.
Older measurements are in the experiment records; everything before HIRES is in [../archive/](../archive/README.md).

## Goal and acceptance

- **Goal (user, since 2026-10-25):** the original ACIT level at true 1440p (`ANYPS3_RENDER_SCALE=2`) at a stable 60 FPS, without
  stutter, playable with a physical gamepad.
- **Acceptance (root `AGENTS.md`):** two alternating QUIET runs of the same build, each mean >= 59.7 FPS, >= 99 % of flips
  within one vblank, main thread and RSX worker each <= ~13 ms per frame, correct level image, no STOP.
- **Physical gamepad:** the user reports (2026-12-23) that they used one in the game earlier and it worked. No agent measured it.
- **The user ended the 1440p goal run on 2026-12-23** with build 1068.

## Where the game is (verified on the PC)

Boot, videos (START skips), `front_end` loading, title screen, the **original main menu** (~40 s with the fast menu), LOAD
with the virtual pad and the first level `great_clock_a`, all through static PPU/SPU translation and the own Vulkan RSX
(PC: Ryzen 9 9900X, RTX 4070 SUPER, Linux).
- **First level completed** (2026-12-24): the autonomous [level bot](../../anyps3_bot/README.md) plays `great_clock_a` from start to end, first version 3 of 3
  runs, second version 7 of 7 uninterrupted runs with 0–3 deaths instead of 5–7 (build 1086); the second level `zolar_forest` then runs. Third version: 7 of 7 ([record](experiments/2026-12-23-level-bot.md)).
- **Rare stop 18688** (`unimplemented native RSX method`): cause found and fixed in build 1090/1091 ([record](experiments/2026-12-24-flight-recorder.md)); older builds still have it.
  Since the fix 27 of 28 silent bot runs completed the level and the game never stopped (2026-12-25).
- **Step limit:** builds up to 1084, including those made by the GUI, stop after about 25 min in the level. Fixed in the source; **rebuild**.
- **1440p (scale 2) walking:** about 60 FPS, see the table below (1037: 43.1 / 43.2). The image is the game's 960×704 scene rendered at
  1920×1408 and resampled 4:3 horizontally. Full 2560-column detail would need a horizontal scale of 8/3, **a user decision, open**.
- **1080p (scale 1.5) walking:** 59.44 / 59.52 FPS, 99.5–99.6 % one-vblank (build 1070, [record](experiments/2026-12-23-render-scale-1080p.md)).
- **720p (scale 1):** standing still holds the 60 Hz cap (1067: 59.94). Walking was last measured with 1037 (52.3 / 53.2 FPS), **not since HIRES10**.

## Last PC measurement — HIRES10, 2026-12-23 (merged to `main`)

Scale 2, 90-second virtual-pad walks with the fast-scale switches. Two routes, reported separately: the **original route** (timed input,
4–5 deaths per walk) and the **platform route** (closed loop, meant to avoid deaths).

| build | route | runs | FPS | one-vblank % | lost vblanks (in respawns) | main / RSX worker ms | draws per frame |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 1068 | original | a1 / a2 | 59.43 / 59.54 | 99.53 / 99.59 | 46 (35) / 36 (31) | 9.2 / 8.1, 9.2 / 8.7 | 1233 / 1322 |
| 1068 | platform | b1 / b2 | 59.73 / 59.72 | 99.81 / 99.80 | 18 (16) / 19 (17) | 5.8 / 4.5, 5.7 / 4.5 | **390 / 387** |
| 1067 | original | a1 / a2 | 59.59 / 59.52 | 99.63 / 99.59 | 33 (28) / 39 (35) | 9.0 / 8.1, 8.9 / 8.0 | 1321 / 1218 |
| 1067 | platform | b1 / b2 | 59.41 / 59.94 | 99.51 / 100.00 | 48 (42) / 0 | 8.3 / 6.5, 9.0 / 11.1 | 869 / **2056** |

- **Acceptance:** the original route meets everything **except the mean of 59.7**. The platform route meets the numbers with 1068, but in a light
  view, so it is weak evidence. The only heavy platform walk without a death is 1067b2 (one run).
- The user started an IDE during the 1068 walks, so 1068 is not shown to be slower than 1067 (difference within the noise of ±1.5 FPS).

- **What is left (verified):** on the original route nearly all lost vblanks fall into respawns, about 7 per death. Outside them almost
  nothing is lost.
- **What brought it:** lazy native image, visual 2x MSAA, 8 frames in flight, held VSYNC flip, GPU copies and layouts, parked disk I/O, short host
  time slice, L3 split, shader read-ahead.
- **Open image issue:** regular dots along floor edges, at every scale and older than this work.

Record: [HIRES10](experiments/2026-12-23-hires10.md). Older ones, including HIRES9-PC and the cloud rounds H3–H9, are listed in the
[archive](../archive/README.md).

## A/B switches (defaults verified in the code, 2026-11-09; HIRES10 rows 2026-12-23)

Each switch is read once per process; any value other than `0`/`1` stops the run. The table lists those meant for the PC's A/B runs.

| switch | default | 0 / 1 means | round |
| --- | --- | --- | --- |
| `ANYPS3_RSX_MEMORY_POOL` | 1 | 0 = driver allocation per resource (old) | H3 |
| `ANYPS3_RSX_RTT_LITERALS` | 1 | 0 = typed-RTT addressing through constants | H3 |
| `ANYPS3_GUEST_PAGE_READ`, `ANYPS3_RSX_RENDER_BATCH`, `ANYPS3_GUEST_RANGE_ADMISSION` | 1 | 0 = old renderer-thread guest-memory admission | H4 |
| `ANYPS3_RSX_FIFO_PAIR` | 1 | 0 = no paired FIFO loads | H4 |
| `ANYPS3_RSX_GEOMETRY_REUSE` | **0** (since HIRES9-PC) | 1 = vertex/index reuse entries (thrashes in the game: 1036 walked at 11 FPS) | H5 |
| `ANYPS3_RSX_RTT_PREFILTER`, `ANYPS3_RSX_TEXTURE_IMAGE_MEMO` | 1 | 0 = old texture/RTT lookup | H5 |
| `ANYPS3_RSX_BARRIER_DEDUPE`, `ANYPS3_RSX_PAIR_BARRIERS`, `ANYPS3_RSX_PASS_BARRIER` | 1 | 0 = old barriers | H6 |
| `ANYPS3_RENDER_SCALE` | 1 | 1, 1.5, 2, 3 or 4; anything else stops at start-up. Builds before 2026-12-23 (≤ 1069) take whole numbers only | 1080p |
| `ANYPS3_RENDER_SCALE_MSAA` / `ANYPS3_RENDER_SCALE_MSAA_LOAD` | 0 / 0 (runtime); **manager: 1 / 1** through `video.fast_render_scale` | 1 = visual 2× MSAA working images / their plane→sample load path | HIRES2 / H6 / HIRES10 |
| `ANYPS3_RENDER_SCALE_LAZY_NATIVE`, `ANYPS3_RSX_FLIGHTS` | 0, 2 (runtime); **manager: 1, 8** | native image only when it is read; frames in flight | HIRES10 |
| `ANYPS3_CACHE_SPLIT` | 1 | 0 = threads are not placed by L3 domain | HIRES10 |
| `ANYPS3_SCHED_SLICE_US` | 100 | time slice of the critical threads; 0 = system default | HIRES10 |
| `ANYPS3_RSX_FLIP_ASYNC`, `ANYPS3_RSX_FRONT_LABELS` | 1 | 0 = old flip / label handling | HIRES10 |
| `ANYPS3_RSX_GPU_WARM` | 1 on discrete GPUs | 0 = no pipeline warm-up | HIRES10 |
| `ANYPS3_RSX_DISK_CACHE_PRELOAD_MB` | 2048 | shader cache read ahead by a helper; 0 = off | HIRES10 |
| `ANYPS3_PPU_SLICE`, `ANYPS3_PPU_QUANTUM` | 8192, 65536 | guest scheduling slices, powers of two | HIRES10 |
| `ANYPS3_RSX_RECORDER` | 0 (runtime); **GUI Play: 1** since HIRES9-PC | 1 = asynchronous draw recorder (walks set 1; the 624b teal frames do not reproduce on 1037) | older |
| `ANYPS3_RSX_RECORDER_SUBMIT` | 1 | 0 = inline submit (only matters with the recorder on) | H7 |
| `ANYPS3_SPU_CHAIN` / `ANYPS3_SPU_CHAIN_SHARED` | 1 / 1 | 0 = BRSL through the dispatcher / per-call scope | H7 / H9 |
| `ANYPS3_GUEST_WRITE_TRACKED_ONLY` | 1 | 0 = DMA writes bump/notify every line | H9 |
| `ANYPS3_PPU_RET_DEPTH` | 64 | 0 = old tail calls out of a page | H8 |
| `ANYPS3_GEN_SPU_SELF_LOOP` (generation time) | 1 | 0 = old self-loop form (needs its own build) | H8 |

The HIRES9 PPU memory and block-head cuts and the HIRES8 jump tables have no switch. For them the A/B is two builds.

## First next actions (after HIRES10)

1. ~~Full test suite~~ done on 2026-12-23 with the 1080p branch: 237 modules, 1195 tests; failures see item 5.
2. **720p walk** with the current build; the last figure is from 1037.
3. **Respawn hitch**, if it matters: guest loads checked by the MMU (estimated gain ≤ 15 %, see the record).
4. **Dots along floor edges** (older image issue): find the draw that produces them.
5. ~~Tests that fail on `main`~~ fixed on 2026-12-23. All three were outdated tests, not runtime faults: `test_ppu_block` assumed the
   old 4096-instruction quantum (now checked at 65536 and 4096), the `test_scheduler_idle_deadline` fixture lacked the disk
   operations of `native_fs.py` (added, with three disk cases), `test_services` hit its 30 s compile limit (now 300 s).
6. **Hybrid processors** (fast and slow cores behind one L3) are not told apart; needs such a machine.

## Refuted — do not repeat (with the round that showed it)

- **Measurement methodology:**
  - HOST_PROFILE distortion is only ~3 %; recorder spin is not a lever (HIRES2). "CPU placement is not a lever" was wrong: the L3 split helps (HIRES10).
  - `ANYPS3_SPU_PROFILE` distorts the SPU and the clocks; use only `ANYPS3_PERF_REPORT=1` (older).
  - valgrind rejects the flat view's `mremap` duplication. PPU callgrind figures before H8 measured the slow memory path, so
    `bench/ppu_bench.py` shims it (`-DBENCH_MREMAP_SHIM`) (H8).
- **Compiler:** Clang 23.1.7 instead of GCC 16.2.1 showed no gain in one walk each (inconclusive: the difference is within the noise). The
  user decided to stay with GCC ([record](experiments/2026-12-23-hires10.md#compiler-trial-clang-instead-of-gcc-one-walk-each)).
- **GPU:**
  - Pipeline compiles do not cause the 140–180 ms walking hitches (46 ms of creation in all of 1031a2) (HIRES2).
  - Multiview or layered visual planes do not help: 960sx1/sx2 GPU 20.8 / 19.4 ms (HIRES2).
  - Static discards blocking early-Z are not a big lever (HIRES2).
  - Locking GPU clocks is not a fix: the low P-state follows intermittent feeding (FAST, 10-19). PRESENT_EARLY was reverted;
    never merge `fast2/frametime-early-present` (FAST2, 10-21).
  - A boot-time pipeline prebuild saves only the warm cost (771 pipelines ≈ 42 ms) and cannot help unseen shaders; the
    real defect was the disk-cache cap (FIX7, 10-23).
  - Compiles are not the bulk of the post-load slow phase; it was CPU NV3089 scaled blits, since moved to the GPU (FAST2).
  - Hazard tracking would not help the native→visual→native pass case (H3).
  - No scale-2 copy is removable (H6).
- **RSX worker:**
  - Incremental HostObserver bitmaps (1001) are neutral at both scales (HIRES2).
  - At scale 1, barrier de-duplication and occlusion-query elision gave nothing (FAST2). The HIRES6 barrier cuts target
    scale 2 and are unmeasured.
  - The FIFO prefetch window is slower: `ANYPS3_RSX_FIFO_WINDOW=1` 66.1 vs 27.3 M Ir/frame (H3, H4).
  - Reading several pages one at a time under a moving hazard is not equivalent (H4).
  - The FIFO bench's setup borrows the register bank and constants (~6.9 k Ir/draw the game does not pay); use mode `tracked=1` (H5).
- **SPU and the main thread's SPU wait:**
  - The wait is an ig lane *running* the awaited job: 94 % lane compute; parked ~1 %, wake-to-run 1.8–4.6 µs. Parking and
    wake latency are not the lever (FAST2 wake trace).
  - Lane 0x100 (CellSpursKernel0, ~70 % of SPU instructions) is not critical: halving its rate changed neither FPS nor
    main_idle (FAST2).
  - SPU register residency across blocks/functions gave no gain; cross-function calls became 2.5× slower (FAST2). HIRES8's
    self-loop locals are a different scope.
  - A guest timer slack of 1 ns adds +1.3 ms main busy, so it stays opt-in (FAST2).
  - `[[gnu::cold]]` does not stop GCC homing live vectors around a call that returns into hot generated code (H8).
  - A 64-byte aligned SPU register file has no effect; it was reverted (H9).
- **RSX worker, geometry reuse (HIRES9-PC):** the H5 vertex/index reuse with a 512-entry LRU and per-entry CPU-dirty watches
  thrashes in the game (build 1036: 11 FPS, worker 75 ms/frame; every miss republishes the whole watch registry). Without
  reuse the two stages it replaces cost ~1 ms/frame, which bounds any reuse design.
- **Tests:** the "lavapipe cache asserts" of the cloud rounds (`test_rsx_fp_cache`, `test_rsx_sampler_identity`,
  `test_rsx_resident_sampler`) were stale oracles since 409f8bb, not lavapipe (fixed `1e45a72`); `test_rsx_pipeline_cache`
  failed on the pool's teardown accounting (fixed `a020c8d`).
- **PPU:**
  - A block-local copy of the inline view: −1 % Ir for +1.4 % text (H8).
  - Register locals across a self loop's back edge: text +5.7 % (H9).
  - Deferring register write-back to block end: GCC reloads at every head anyway (H9).
  - The one-compare range test for byte ranges: k_vmx +2.5 % (H9).

## Standing decisions

- **No patches to game bytes (user, 10-23), not even opt-in.** The only RPCS3 patch for 01.00 is "Unlock FPS" (frame-time
  constants at 0xca2500/0xca4170/0xc9438c); it and recomp-port hooks/limiters are excluded. Evidence:
  [FIX7 record](../archive/knowledge/experiments/2026-10-23-fix7.md#rpcs3-game-patches-for-acit--researched-not-adopted-user-decision).
- **No substitutes:** no substitute menu, no pre-unpacked assets, no other emulator.
- **Explicit stops:** unknown behaviour stops the run explicitly.
- **Recorder:** on for GUI Play launches since HIRES9-PC (624b teal frames do not reproduce on 1037); the runtime default
  (variable unset) stays off for tests and CLI runs; walks set it explicitly.
- **Fast scale switches** (lazy native, visual MSAA, 8 flights): on through the manager at scale > 1, off as runtime defaults.
- **GUI launches:**
  - always set `ANYPS3_RSX_WORKER=1 ANYPS3_SPU_THREADS=1`; the game is unplayable without them (`anyps3_manager/settings.py`);
  - skip intro (`input.skip_intro`, through `ANYPS3_PAD_INJECT`) is off by default;
  - the fast menu (early START on the title) is the default.
- **Exactness:** the GPU path need not be bit-exact with the CPU reference rasterizer (tests use documented tolerances). At
  render scale, native images stay authoritative beside the visual companions.
- **Shared guest memory:** no plain (non-atomic) AVX accesses without an exclusion protocol, since that is a C++ data race
  (sandbox analysis, 10-20).
- **Presentation:** guest VSYNC presents through MAILBOX with >= 3 images (FIFO plus the compositor gave 20 FPS).
- **Caches:** the shader disk cache is capped at 32768 files / 4096 MiB, the source cache at 1024 entries / 64 MiB (measured
  working sets).
- **Silence:** every agent-started process forces `SDL_AUDIODRIVER=dummy ANYPS3_AUDIO_SINK=null` (root `AGENTS.md`).

## Game runtime facts for performance work (verified on the PC, archived records 10-16 … 10-21)

- **Frame structure:**
  - The level runs in VSYNC mode with no interval (≤ 59.94 FPS; G=*(0xca3f84), mode word G+84 = 0, 2 while loading).
  - Flips are vblank-quantised, so every frame must stay under 16.7 ms.
  - At native 60 FPS the main thread is 8.9 ms of work + 3.4 ms SPU wait + 3.5 ms limiter slack. The pacing sleep is a
    usleep(50) loop at 0x5c56d4; the limiter 0x5c5228 binds at the vblank period.
- **Native headroom (706, `ANYPS3_VBLANK_HZ`):** 75 Hz gives 55.9 % one-vblank and 90 Hz half rate, i.e. a frame cost of
  ~12.3–13.5 ms.
- **Wait loops of the main thread:**
  - the job flag at 0x5564d4 spins until `(int16)*(r3+0x18) < 0` on `or r31,r31,r31` hints;
  - 0x666068 is the 16-hint delay block;
  - 0x696c10 spins ~1 ms, then calls `sys_timer_usleep(30)`.
- **SPU lanes:**
  - The critical lanes are the igCellSpursKernelGroup lanes 0x2000200/0x3000200/0x4000200.
  - They advance the completion frontiers 0xfc7d00/0xfc7e00 by MFC PUTLLUC (SPU pc 0x3f9e8). The awaited job seen was the
    FP-heavy microprogram 0x27.
  - Jobs load at variable LS bases, so interpreted SPU entries exist (SPUDYN).
- **Pad:** thread 1 reads `cellPadGetData` once per frame (0x65d92c). An edge lasts one frame, so a tap shorter than a frame
  hitch is lost; auto-repeat starts after > 30 held frames.
- **GPU clocks:** the RTX 4070 SUPER stays at P8/P5 when fed in bursts (one replay frame 103 ms at P8 vs 10.5 ms at P0).
  This confounds stutter class B.
- **Original behaviour, not bugs:** `lwmutex unlock by non-owner … lr=0x0099e23c`; a second START during title→menu selects
  NEW GAME.

## Known open problems (last known status)

- **Pause blur:** the GPU feedback snapshot is merged (main 124b7d4) but no in-game pause test is recorded. Depth feedback is
  still an explicit stop.
- **Savedata:** CIRCLE in the savedata LOAD list gives "Savedata error 0x8002b403 (callback 1)"; the cancel reply is suspect
  (FIX7).
- **Visual history:** CPU/SPU writes discard visual history, and clean-owner merges and unsupported RTT conversions rebuild
  from native pixels. The effect on the final image is not traced.
- **Worker bursts:** occasional RSX-worker bursts at native resolution (20–38 ms/frame for ~16 s, 706d/705b), cause unknown.
- **Never run:** the 883 texture-eviction diagnostic and a quiet `ANYPS3_RSX_RESIDENT_SAMPLER_DYNAMIC=0/1` A/B.
- **Estimate instructions:** PPU fres/frsqrte/vrefp/vrsqrtefp are exactly rounded, not the Cell estimate table; SPU
  frest/frsqest use RPCS3's table (derived). ZPASS/report semantics with statistics disabled copy an RPCS3 approximation
  (hypothesis).
- **Physical gamepad:** works according to the user (2026-12-23); DualSense extras unconfirmed. SDL needs window focus or
  `SDL_JOYSTICK_ALLOW_BACKGROUND_EVENTS=1`.
- **Wake trace:** `ANYPS3_WAKETRACE` is not in this branch (only the PC branch `fast2/spuwake`); use the sampler or merge
  that branch.

## Commands (PC)

```bash
# Source snapshot + build (always a new N). From a snapshot use PYTHONPATH=local/ratchet/source-snapshot-N python -P …
python -P -m anyps3.build_game local/ratchet/EBOOT.analysis.elf --firmware local/ratchet/firmware-verified/dev_flash/sys/external \
  --key-file local/ratchet/app-key.json --profile profiles/ratchet-acit.json --max-steps 1000000000000000000 -o local/ratchet/native-bundle-N
ANYPS3_EXTRA_CXXFLAGS='-march=native -ffp-contract=off' ANYPS3_RSX_VK_BUILD=1 PYTHONPATH=. \
  python local/ratchet/tools/virtual_pad.py build -j 16 local/ratchet/native-bundle-N local/ratchet/native-virtual-N
# Whole-commit snapshot + build (HIRES9-PC; snapshot = git archive of COMMIT, holds the compile lock via the caller):
bash local/ratchet/tools/snapshot_build_git.sh N COMMIT "README text"   # see work/hires9pc/build-1037.sh for the lock wrapper
# 1440p walk as in HIRES10 (silent, QUIET; the compile log of BUILD must end with rc=0 and the snapshot line, otherwise it exits without a message):
CPUS=0-23 bash local/ratchet/work/hires10/fullshm.sh BUILD RUN ANYPS3_RENDER_SCALE_LAZY_NATIVE=1 ANYPS3_RENDER_SCALE_MSAA=1 \
  ANYPS3_RENDER_SCALE_MSAA_LOAD=1 ANYPS3_RSX_FLIGHTS=8   # result: native-virtual-RUN/level-summary.json; low.sh fl.py RUN, low.sh lost.py RUN
# The older walk without these switches (append ANYPS3_RENDER_SCALE=1 for 720p) and its report (writes local/ratchet/walking-RUN.json):
QUIET=1 bash local/ratchet/work/hires9pc/measure-walk-b.sh BUILD RUN [ENV=VAL ...]   # RUN must start with BUILD
python local/ratchet/report-walking.py RUN
# Stutter / marks analysis: local/ratchet/work/hires2s/tools/{hitch_marks.py,marks_worst.py}; SPU-wait split:
# local/ratchet/work/hires2w/tools/wallsplit.py; call stacks: local/ratchet/tools/sample_callers.py
# Other PC tools: report-walk-hitches.py; tools/level_warmup.py RUN_DIR (level-summary.json skips the 40 s post-load
# phase); tools/nav_check.sh, tools/uinput_pad.py (PAD=uinput), tools/play_physical.sh N for pads;
# ANYPS3_CAPTURE_NATIVE_PAIR=1 + ANYPS3_FRAME_TRIGGER for same-flip native/visual captures (diagnostic, blocks on readback)
# Menu run + measurement (verification.json):
bash local/ratchet/tools/measure_menu.sh N 0-5,12-17 ANYPS3_RSX_WORKER=1 ANYPS3_SPU_THREADS=1
```

**Measurement rules:**
- Measure with `ANYPS3_PERF_REPORT=1` only.
- Since HIRES10 the game gets all CPUs (`CPUS=0-23`), because the L3 split needs both halves; keep the PC otherwise quiet. Every run under
  `systemd-run --user --scope -p MemoryMax=24G`.
- End a run with `kill -KILL` (SDL catches SIGINT/TERM), and kill by PID after a cmdline check (`pkill -f` also hits your own
  shell).
- Keep throughput and diagnostic runs apart: the wake trace costs 2–4 FPS and the sampler shifts FPS. Exclude the first run
  after a shader-identity change (it compiles cold).
- Walks use `measure-walk-N.sh`: QUIET, WARM20/WIN90, `walk-timed.py`, recorder=1. Each run gets a private CoW HDD from
  `walk-hdd-template-20261025/` (`ANYPS3_HDD_ROOT`); concurrent runs must never share an HDD.
- The PC agent shell is zsh, so an unquoted `$FILES` stays one word; use bash arrays.

## Local data (PC)

- **Runnable builds:** 706, 960, 1031, 1034, 1035 (MSAA), 1037, 1067, 1068, 1070 (1080p). They are cited as baselines and must survive any cleanup.
- **Cleanup of 2026-12-23** (user request; `local/ratchet/work/cleanup-2026-12-23/`: `cleanup.sh`, `archived.txt`, `deleted.txt`): builds and runs 1038–1066
  and 1069 were deleted with their HDD copies and frame rings, also the per-run cache scratch and object-cache entries older than 1068.
  - Kept from them: json, logs and text files in `archive/hires10-runs-2026-12-23.tar.zst` (1971 files). Frame rings and images are gone.
  - Every `source-snapshot-N` is kept, so a build can be made again under a new number.
  - 1067/1068 runs: the binaries identical to the build, the HDD copies and the frames were deleted (frame 65 of the railing comparison is kept as PNG);
    their frame rings are `.bin.zst`.
- **Storage:** `local/` is a bind mount of `/data/anyps3-local` (btrfs, zstd:1, reflinks work). The read-only game data is in
  `~/AnyPS3-gamedata/ratchet/` (`game-complete/`, `disc.complete.iso`); `local/ratchet/` holds symlinks to it.
- Earlier cleanups: [archived note](../archive/knowledge/history/local-cleanups-to-2026-12-23.md).
- Logs over 1 MiB are `.zst`. Old source snapshots are in `local/ratchet/archive/source-snapshots-*.tar.zst`, restored with
  `zstd -dc --long=27 … | tar -xf - source-snapshot-N` (cleanup of 2026-10-25:
  [archived note](../archive/knowledge/history/CURRENT-2026-10-21-to-10-25.md#local-data-cleanup--2026-10-25-user-request)).

Split compilation: `build_game` writes `units.json`, `anyps3.hpp`, `program.cpp` (runtime, main) and ~96 `ppu-*.cpp` +
~96 `spu-*.cpp`, compiled in parallel (1068: about 11 min with 18 jobs and GCC).
