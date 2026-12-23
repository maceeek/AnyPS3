# Local data cleanups up to 2026-11-28 (superseded)

Moved from `docs/knowledge/CURRENT.md` on 2026-12-23. The present state of `local/ratchet` is described there.

- Builds cited as baselines: 706, 960, 1031, 1034, 1037 (1035 for MSAA), 1067, 1068. They must survive any `local/ratchet` cleanup.
- Cleanup of 2026-11-09 (≈ 137 GiB, [record](../experiments/2026-11-09-hires9-pc.md#disk-cleanup--applied-on-the-users-request-verified)):
  only baselines 706, 960, 1031, 1034, 1035 and builds ≥ 1036 remain runnable; per-run HDD copies of old runs are gone.
- Cleanup of 2026-11-28 (58 GiB, `local/ratchet/work/cleanup-2026-11-28/`: `cleanup.sh`, `apply.txt`): `disc.complete.iso`
  is a hardlink to the cmp-identical ISO in `~/Stažené`. `game-complete/` files > 1 MiB were hardlinked to the GUI library
  copy, which was then deleted on request (essentials: `archive/anyps3-library-essentials-2026-11-28.tar.zst`); they are
  plain files again but stay read-only (mode 444).
- Storage since 2026-11-28: `local/` is a bind mount of `/data/anyps3-local` (btrfs subvolume `@data` on the KC3000, zstd:1,
  reflinks work: `cp --reflink=always`). The read-only game data stays on the SN5000 in `~/AnyPS3-gamedata/ratchet/`
  (`game-complete/`, `disc.complete.iso`); `local/ratchet/` holds symlinks to them.
  Deleted: 13 per-run `cache/anyps3-*`, cmp-identical `program`/`program.elf` in the run dirs of 960/1034/1036/1037 and the 11
  per-run `walk-hdd-*` copies (written files in `archive/walk-hdd-deltas-2026-11-28.tar.zst`). `/home` free 309 → 370 GB.
  On request also gone: build 1036 binaries, C++ and bundle (superseded by 1037; logs/json and `source-snapshot-1036` kept,
  rebuild from `a114612`), and the old GUI release `~/.local/share/anyps3-app/releases/release.P95KR5fj`.
