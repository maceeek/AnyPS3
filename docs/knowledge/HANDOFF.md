# Handoff to the next instance

## State — 2026-12-24 (PC)

- **Level bot:** goal reached; second version 7 of 7 uninterrupted runs, 0–3 deaths ([record](experiments/2026-12-23-level-bot.md)). Branch `claude/level-bot`, pushed, PR #24 to `main` open.
- **Stop 18688:** cause found and fixed, with a queue recorder, SPU barrier commands, 64-bit flip times, cache clean-up and far fewer disk writes
  ([record](experiments/2026-12-24-flight-recorder.md)). Build **1091**. On the same branch (PR #24).
- **2026-12-25:** 17 more silent runs of 1091, all completed, no game stop. Third bot version (branch `claude/bot-machines`) waits for machines that
  keep coming back: 1 of 7 runs instead of 5 of 7 searched the debris area again; a gain in time is likely but not proven.
- **Open:** the new rule may visit machines that lead nowhere first (run g1); `--memory` without a gain.
- **Rebuild GUI builds:** the step limit of 10^12 ended the game after about 25 min.

## State — 2026-12-23 (PC)

- **1440p walk:** build 1068 **59.43 / 59.54 FPS** (99.5–99.6 % one-vblank) on the original route, so the 59.7 mean is missed. Read
  [CURRENT.md](CURRENT.md) and the [HIRES10 record](experiments/2026-12-23-hires10.md).
- **The user ended the goal run** because they need the PC. Do not start builds or walks without asking.
- **Branches:** HIRES10, the manager UI rework and the installer that adds missing system packages are all in `main` (PR #17, #18, #19).
  `main` is protected: push only on request, to a `claude/*` branch.
- **Compiler:** stays GCC (user decision after one trial with Clang, see the record).
- **Runnable builds in `local/ratchet`:** 706, 960, 1031, 1034, 1035, 1037, 1067, 1068, 1070. Everything else from HIRES10 was deleted on request;
  [CURRENT](CURRENT.md#local-data-pc) says what is left and where the results are.
- **Live processes:** none.
- **1080p:** render scale 1.5 is done and verified in the game with build 1070 ([record](experiments/2026-12-23-render-scale-1080p.md)).
- **Full suite:** run on 2026-12-23; three modules failed, on `main` as well; fixed the same day (item 5 of the plan in CURRENT), full suite not repeated since.
- **Not done:** a 720p walk.
- **First next action:** follow the plan in CURRENT.

Earlier handoffs: [archive](../archive/knowledge/history/HANDOFF-2026-11-01-to-12-23.md).

## If another cloud round is started (what worked, what the container can do)

- **Container:** 4 vCPU, lavapipe only, GCC 13, valgrind; no game data, no `local/` tree, no NVIDIA. Deliver exact or gated
  source changes, each with a native test against an independent oracle plus mutation checks. The PC measures.
- **Benches (in `bench/`):**
  - `rsx_fifo_bench.py`: the real RSX worker on synthetic FIFO streams. Use mode `tracked=1`; it is game-shaped.
  - `rsx_draw_bench.py`, `rsx_fifo_actions_bench.py`.
  - `spu7_job_bench.py`: a synthetic SPU job through the production lifter and runtime. The metric is non-FP Ir = `spu_step`
    inclusive minus `spu_single_vector`, since valgrind has no AVX-512, plus native AVX-512 ns/iteration over three alternating
    rounds; also compare the output digest.
  - `ppu_bench.py`: run with `BENCH_CALLGRIND=20`, `-O2 -march=x86-64-v3 -ffp-contract=off -DBENCH_MREMAP_SHIM`; it reports host
    Ir per guest instruction per kernel and the page text.
  - Always run base vs merge alternating on snapshots of both trees.
- **Agents:**
  - Each agent works in its own worktree and branch from the coordinator's tip and writes a result file.
  - The coordinator reviews every exactness argument against the code, merges, and repeats the integration bench.
  - At most two agents in parallel on 4 vCPU.
- **Full suite:**
  - Run every `tests/test_*.py` module in its own process, 3 in parallel, `nice -n 5`, `ANYPS3_REQUIRE_VULKAN=1`, on a
    `git archive` snapshot. It takes ~4 h.
  - Compare the FAIL/ERROR lines mechanically with the previous suite.
  - Re-run alone the modules that fail only under load (`test_rsx_perf`, `test_spu_pool_poll`, `test_spuperf2_simd`, compile limits).
- **Modules that cannot pass in the container** (they fail on every base the same way):
  - `local/` tools missing: `test_sample_profile`, `test_sample_profile_integration`, `test_spudyn_profile`,
    `test_spuperf2_capture`;
  - SDL offscreen without Vulkan: `test_present_window`;
  - GCC 13 `-Werror`: `test_ppu_fp_lazy`, `test_ppuperf3`, `test_savedata_vsh`, `test_rsx_residency`;
  - lavapipe-sensitive cache asserts: `test_rsx_fp_cache`, `test_rsx_sampler_identity`, `test_rsx_resident_sampler`,
    `test_rsx_perf_decode`, `test_rsx_pipeline_cache` — **refuted on the PC (HIRES9-PC):** the first three were stale oracles
    since 409f8bb (fixed `1e45a72`), `test_rsx_pipeline_cache` a real pool accounting bug (fixed `a020c8d`),
    `test_rsx_perf_decode` passes on the PC;
  - compile limits too short for the container (vary with load): `test_program`, `test_services`, `test_native_audio*`,
    `test_spufast_blocks`, `test_vulkan`.
- **HIRES9 suite result** (merge e896fed, 204 modules): 188 OK, 16 failing, all 16 identical to HIRES7 and all in the list above;
  8 HIRES7 failures now pass. Details: [HIRES9 record](../archive/knowledge/experiments/2026-11-01-cloud-hires9.md#regression-tests).

## Template for an experiment or handoff

```text
Date and author/model:
Goal and completion criterion:
Source state: commit + uncommitted files/hashes
Input: profile, game identification, relevant configuration
Verified fact: what exactly was observed
Sources: file:line @ commit / PDF title-version page N + SHA256
Runtime: exact command, log, exit/timeout, artifacts and counters
Changes: what is done and where
Hypothesis: reason, alternative, distinguishing test
Refuted: attempt and reason
Open: what we do not know yet
Next step: concrete first action
Limitations: what the test does not cover
```

## Check before takeover

- The paths actually exist; the reference checkout has a recorded revision.
- A fact comes from a specific source or a runtime artifact.
- The result matches the goal's criterion (1440p, 60 FPS acceptance, gamepad); a diagnostic presentation is not mistaken for
  guest rendering.
- Failed attempts and hypotheses are visibly separated from confirmed behavior.
- The next step addresses the real last blocker, not a long-removed error.
