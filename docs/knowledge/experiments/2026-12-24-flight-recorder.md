# RSX stop 18688: late fetch of a jump, queue flight recorder — 2026-12-24

**Question:** one of about 25 game runs stopped with `unimplemented native RSX method 18688` ([level bot](2026-12-23-level-bot.md), run
u2). The log shows only the state at the stop, which does not tell how the reader got there. What must be kept to find such causes?

**Result:** the cause is found and fixed. The reader came too late to a jump that the game had already overwritten.

## Cause (verified in the game's code and in the game)

- `0x5f4478` moves blocks inside video memory at the end of a frame. It writes a short copy list into the per-frame scratch arena (io
  `0x3c780`), replaces the word at GET by a jump to it and ends it with a jump back. For one copy the jump back is at io `0x3c7e8`.
- It waits until GET == PUT, so the reader stands **on** the jump back without having fetched it. Then `0x5f4954` sets PUT = old GET,
  `0x5f4958` restores the replaced word and `0x5f4964` frees the arena, **without waiting**. The next frame reuses the arena from its base.
- The console fetches the jump at once. Our worker sees PUT later (coordinator slice, wake-up, end of the previous run), and if the arena is
  already reused it executes data.
- `0x5cb7f0`–`0x5cb90c` ends another list in a similar way (derived; not seen active).

## Fix

- The guest's store to PUT is watched (`GuestMemory::watch_store`, page flag `watched` of the inline store path). If the reader stands at the
  old PUT, the word there is taken **before** the store (`rsx_fifo_latch_jump`) and the reader uses it for its next fetch.
- Only jumps, calls and returns are taken: they are complete in one word. A method header is still read from memory together with its values.
- Not covered: PUT written by something else than translated PPU code (the game does not do it).
- A word that memory no longer held is reported: `RSX FIFO late fetch io=… word=… memory now=…` (first 16, total at a stop).

## Proof in the game (build 1090)

`ANYPS3_RSX_FIFO_LATE_US=2000` delays the reader at every such word; `ANYPS3_RSX_FIFO_LATCH=0` restores the old reading.

| latch | result |
| --- | --- |
| off | stop 18688 during loading, flip 2732: io `0003c7e8`, memory `40044900`, expected word `2161b8ec` — address and value as in u2 |
| on | level completed, 0 deaths, 762 s; at least 16 late fetches (the log line is limited to 16) |

Not proven: that the worker was late in run u2 itself (it had no recorder).

## The recorder (`RsxFlight` in `anyps3/rsx.py`)

- Two rings in memory (about 180 KiB): the last 8192 command headers with their position and the PUT known at that time, and the last 2048
  events that move or limit the reader (run start, PUT refresh, jump, call, return, semaphore wait). A command met again while the reader
  waits is recorded once, so a long wait does not push the history out.
- Nothing is written to disk before a stop. When a FIFO run ends with an exception, one block of `RSX FLIGHT` lines goes to stderr
  (once per process): the last 256 events and 256 headers, 256 words of the queue around the stop, and the same words read again 20 ms later.
- Reading the result:

| line | meaning |
| --- | --- |
| `header read=… now=… CHANGED` | the command was written after the reader had read it: the reader was too early |
| `late`, or the last event is `start` and the header is no command | the jump the reader stood on was overwritten (this record) |
| `late write` | somebody still writes this part of the queue |
| `same`, no late write, last event a jump or call | the reader followed a wrong or stale address |
| `same`, no late write, previous headers sensible | the queue itself holds a wrong command, or an earlier length was wrong |

- The dump reads memory as the queue window does: observed, guarded or claimed bytes are not touched and shown as `????????`. The first
  version read them normally and started a coherence service; `tests/test_rsx_fifo_plain.py` found it.
- Cost: about 0.8 ns per command in an isolated loop (derived: 0.016 ms per frame at 20 000 commands). The game's FPS was not compared.
- Test: `tests/test_rsx_fifo_contract.py`, `flight_recorder_` (stream and expected lines written by hand; 20 000 polls of a semaphore, a
  header overwritten after the read, a word that another thread keeps writing).

## Repeated play

`local/ratchet/work/bot/soak.sh NAME BUILD COUNT UNTIL` lets the bot play the level again and again without sound, sorts the endings, keeps
the logs of stops and unknown endings and deletes the rest. Pictures and the game's disk cache stay in memory.

Runs without an artificial delay (time limit of the bot 1800 s; seconds include the start of the game):

| build | runs | completed | game stops | deaths | seconds | written by the game per run |
| --- | --- | --- | --- | --- | --- | --- |
| 1088 | a1, a2 | 2 of 2 | 0 | 0, 1 | 714, 1664 | not measured |
| 1089 | b1–b3 | 3 of 3 | 0 | 1, 2, 1 | 1009, 1301, 938 | not measured |
| 1090 | d1–d3 | 2 of 3 | 0 | 1, 0, 0 | 1879, 1531, 1805 | 3840, 3433, 4181 MB |
| 1091 | e1–e3 | 3 of 3 | 0 | 4, 1, 2 | 1516, 1256, 1430 | **61, 76, 73 MB** |
| 1091 | f1–f3 (2026-12-25) | 3 of 3 | 0 | 0, 0, 0 | 821, 749, 989 | 44, 38, 51 MB |
| 1091 | g1–g14 (2026-12-25, two versions of the bot) | 14 of 14 | 0 | 17 in all | 743–1671 | 37–116 MB |

- **Sum: 27 of 28 runs completed, no game stop.** The runs of g are listed in the [level bot record](2026-12-23-level-bot.md).

- d1 is no game stop: the bot ran out of time. Its log was not kept (the script keeps such logs since then).
- Tests: the full suite on the source of 1091 failed to compile in 111 of 239 modules (`write_be64` unused there, `-Werror`). After marking it
  `[[maybe_unused]]` those 111 pass; the other 128 had passed. Build 1091 is from before this attribute, which changes no code.
- None of these runs reported a late fetch, so they do not show the fix at work; the proof is the section above.
- The runs of 1090 and e1–e3 are slower than most earlier ones; f and g with the same build 1091 are not. The time goes into the search at the
  flying debris, which the runs of 1086 already show (**derived** from the logs), so the runtime changes of this day are most probably not the cause.

## Pipeline cache rewritten all the time

- **Verified:** the file `cache/vk/pipeline-*.bin` (57 MB) was written completely up to every 2 s whenever a pipeline had been created, even if
  the cache already contained it. In the first 282 s of run d3 that was 28 saves = 1598 of the 1614 MB the game wrote.
- **Fix** (`anyps3/rsx_vk_cache.py`): a save is skipped when the cache has the size of the file (a cache only gains entries), and periodic
  saves are at least 30 s apart (`ANYPS3_RSX_PIPELINE_SAVE_S`). A normal end still saves; a killed process loses up to 30 s of new pipelines.
- Test: `tests/test_rsx_pipeline_cache.py` (file untouched by a session that adds nothing, file grows with new pipelines).

## Flip and report times

`write_be(…, 8, …)` takes a 32-bit value, so the high half of the 64-bit time in the flip record and in the reports was wrong. The sanitizer
pass found it (shift wider than the type). Fixed with `write_be64`; test in `tests/test_rsx_deferred_labels.py`.

## Game cache left on the disk

Every start made a new `cache/anyps3-XXXXXX` (300–500 MB) and nothing removed it, not even a normal exit; 57 of them (15 GB) had gathered in two
days. A session now locks its directory `anyps3-session-XXXXXX`, and the next mount removes those that no process holds
(`NativeFilesystem::remove_dead_caches`, test in `tests/test_native_fs.py`). Directories with the old name are not touched.

## Static scan of the game data

`bench/static_coverage/` (README there) puts the data of all levels through our own translators without running the game.

- 48 archives and the EBOOT: 510 fragment and 232 vertex programs and 893 texture headers, **all accepted**; the programs compile to SPIR-V.
  All 205 programs of the shader cache are among them.
- No unsupported PPU instruction in the translated code and no unsupported SPU instruction in 216 images and overlays.
- Found and fixed: the MFC commands `barrier` (0xC0), `mfceieio` (0xC8) and `mfcsync` (0xCC) stopped the run (`anyps3/spu.py`, test in
  `tests/test_spu_list_stall.py`). Whether the game reaches its one use is open.
- Open, not shown to be reached in play: switches with untranslated targets in libhttp (`0x200db2f8`, `0x200c9a28`), libsre (`0x20254224`,
  `0x2025801c`) and libnet (`0x200161a0`); imports `sys_prx_load_module`, `sys_prx_load_module_on_memcontainer`,
  `sys_prx_exitspawn_with_level`, `sys_prx_register_library`; syscall 253.
- The data cannot answer what is set at run time: draw state, attribute formats, render targets used as textures, program pairs.

## Sanitizer pass

`scripts/sanitize/` (README there) runs the native tests with AddressSanitizer + UBSan or ThreadSanitizer without editing them.

- **Verified:** 221 test modules ran in both modes on `fa7e90c`: no memory error and no data race on the runtime's own state. Three faults put in on
  purpose (recorder publish, owner queue, SPU lane wake) were all reported by ThreadSanitizer.
- Found: the flip and report times above, and a test that read an evicted surface (`tests/test_rsxvk20.py`).
- The changes of this record were checked separately (7 modules, both modes): no memory error. ThreadSanitizer reports one read in
  `rsx_flight_dump` against the test's own writer thread; it is intended, the dump looks for words that somebody still writes.
- `tests/test_par2.py` runs PPU code on two host threads and races on `inline_counters` (`ppu_memory.py`); it becomes real if PPU code ever
  runs on more than one host thread.
- **Not covered:** the whole game under load, tests on the NVIDIA driver with ThreadSanitizer (the tool crashes there), inline assembly, wrong
  addresses inside guest memory, memory leaks.
