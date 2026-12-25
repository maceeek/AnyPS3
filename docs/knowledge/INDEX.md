# AnyPS3 project knowledge base

Entry point for the next model, a new run or a human. A record here does not, by itself, verify the emulator's function.

## Reading order

1. The root `AGENTS.md` (rules, acceptance, audio rule).
2. [CURRENT.md](CURRENT.md): the goal, the last PC measurement, the A/B switches, **the next actions**, refuted levers, standing
   decisions and what is left in the local data. It is the whole current state.
3. [HANDOFF.md](HANDOFF.md): branches, runnable builds, how a cloud round works and what the container cannot test.
4. A record below only when working on its area.

## Records (newest first; each describes its own snapshot)

- 2026-12-24 [Stop 18688 and the queue flight recorder](experiments/2026-12-24-flight-recorder.md): **cause found and fixed** (late fetch of an overwritten jump); disk writes per level run from about 4 GB to under 100 MB; static scan of the game data.
- 2026-12-24 [Level bot](experiments/2026-12-23-level-bot.md): **a program completes the first level by itself**, second version with 0–3 deaths per run (build 1086); step limit of 25 min removed.
- 2026-12-23 [Render scale 1.5 (1080p)](experiments/2026-12-23-render-scale-1080p.md): build 1070 walks at 59.4 / 59.5 FPS, 1440p unchanged.
- 2026-12-23 [HIRES10](experiments/2026-12-23-hires10.md): **the last game measurement on the PC** — 1440p walk from 43 to about 60 FPS; two routes,
  thread placement by L3 domain, shader read-ahead, coverage draws inside visual MSAA; what is left is the respawn.

Older records (HIRES, HIRES2, the cloud rounds HIRES3–HIRES9 and HIRES9-PC) are in the [archive](../archive/README.md).

## Topic pages (stable knowledge)

| Area | Page | What to look for |
| --- | --- | --- |
| CELL and MFC | [CELL.md](CELL.md) | local vs main memory, DMA, synchronization, public manuals |
| SPU | [SPU.md](SPU.md) | ISA, channels, mailbox, tag completion, instruction reference |
| PPU | [PPU.md](PPU.md) | registers, ABI/OPD, PowerPC reference, HLE boundaries |
| RSX | [RSX.md](RSX.md) | FIFO, methods, draw, shaders, surface/flip, NV40/RSX differences |
| Source provenance | [SOURCES.md](SOURCES.md) | actual paths, revisions, manual manifest, limitations |
| Writing rules | [WORKFLOW.md](WORKFLOW.md) | status labels, evidence, durable handoff |

User-facing summary of the state (tested areas, performance, known issues): [../status.md](../status.md).
Code-level overview: [../architecture.md](../architecture.md) (RSX/Vulkan structure in [RSX.md](RSX.md));
GUI/manager: [../manager/README.md](../manager/README.md), [../manager/DUALSENSE.md](../manager/DUALSENSE.md); brief history:
[../menu-progress.md](../menu-progress.md).

## Archive

[../archive/](../archive/README.md) holds everything superseded on 2026-11-01 and 2026-12-23:
- the full progress log;
- the CURRENT/HANDOFF history;
- the records of 2026-10-14 … 2026-10-25 (bring-up, menu, level, FAST/FAST2 waves, 60 FPS at native resolution, resolution
  scaling, the 2026-10-25 walking work);
- the records of 2026-10-25 … 2026-11-09 (HIRES waves, cloud rounds, HIRES9-PC);
- the old milestone pages;
- the manager's verification evidence.

Read it only for provenance of a specific older fact.

## Searching

From the project root: `rg -n 'tag|mailbox|DMA' docs/knowledge local/reference/cell-docs/md` (the archive is outside
`docs/knowledge`, so it is not searched by default). For an exact instruction: `rg -n 'Shuffle Bytes|Read Channel'
local/reference/cell-docs/md`. The manuals' MD has a `PDF page N` heading for each physical page; verify graphical tables and
bit diagrams in the PDF. PDFs and derived MD live in the PC's local library `local/reference/cell-docs/` (manifest with
SHA-256); local reference clones are not part of the version-controlled knowledge base.
