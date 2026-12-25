# Collision geometry in guest memory (ACIT, BCES00511, level great_clock_a)

Source: the dump `dump/` (hero in the orb room) and `EBOOT.analysis.elf`. Module: `collision.py`. The engine stores vectors as (z, y, x); the module returns (x, y, z). Addresses in 0x4....... are heap addresses of this
dump (development tool, not part of the package). Later check against the live game: 65 of 65 points of a walked track have a floor.

## Root

- **Verified** (dump and PPU code 0x553d3c..0x5644d0): the physics hub is in .bss at the fixed address `0xf3d0a0`.

| hub offset | content |
| --- | --- |
| +0x00 / +0x04 | number of static instances (0x5af) / pointer to them |
| +0x0c | static mesh data (in the section) |
| +0x20 | pool of dynamic bodies (this dump 0x4055f780) |
| +0x28 / +0x2c / +0x30 / +0x34 | pool capacity 0x80000 / stride 0x80 / high-water mark in bytes / live bodies (568) |
| +0x40.. | dynamic grid: 80 x 32 x 64, cell 12.0 (not needed by the module) |
| +0xb0, +0xc0 | ray/sweep **query** records (0xa0 each), not objects |

- **Verified**: the static data is section `0x2900` of an `IGHW` file (magic `IGHW 0001 0001`, 16-byte section entries id, offset,
  count, size). Header: +0 instance offset (0x600), +4 count, +8 mesh data offset, +0xc mesh data size, +0x40/+0x50 world bounds.
  The module uses the hub and falls back to the signature; in the dump both give 0x466e9f80.
- **Derived**: the hub address is constant between runs and levels (it is .bss of the EXE); not confirmed on a second run.

## Body record (0x80 bytes, the same for static and dynamic)

+0x00 AABB min, +0x10 AABB max, +0x20 shape pointer, +0x24 u16 shape size, +0x26 u16 flags, +0x28 handle/links, +0x2c joint matrices,
+0x30 4x4 matrix (row vectors, translation in the last row), +0x70 sphere.

Flags: 0x100 triangle mesh, 0x200 primitive list (dynamic), 0x400 primitive groups (static), 0x800 free slot, 0x1000 dynamic.
Bit `0x8`: the body is solid (**verified** on tile 309: `0x1268` intact, `0x1260` when the hero fell through it, `0x1268` after the respawn);
broken tiles, open doors and smashed crates keep their record without it. The other low bits: **unknown**. A body whose AABB is empty (min == max) is not in the world: **derived**.

## Shapes

**Triangle mesh (0x100), verified.** u16 vertex count, 0x10, kind (0x0100, skinned 0x01nn), triangle count, triangle offset, joint offset,
material offset, joint offset 2; +0x10 int32 base[3].
- Vertices from +0x20: u16, position = (base + v) / 1024. Blocks of 8 vertices (48 bytes): 8 z, 8 y, 8 x.
  **Vertex i of a block is in lane 0,2,4,6,1,3,5,7.** With it all 1011 static mesh AABBs match within 0.05; in plain order only 908.
- Triangle u32: three 9-bit indices from bit 0; bits 27-31 flags of unknown meaning. One material index byte per triangle, then
  (16-aligned) u32 count and u32 ids. Seen: 0x809, 0x1510, 0x1610, 0; meaning **unknown**.
- An instance matrix with a negative determinant mirrors the mesh: the winding must be flipped.
- Skinned (kind & 0xff != 0): plain x,y,z triplets; joints and vertex counts per joint at the joint offset; matrices at body +0x2c.
  **Derived** (11 bodies): the decoded vertices are exact boxes and the body sphere centre follows the joint; no ground-truth point.

**Static primitive groups (0x400), verified** by AABB. Header u16 offset, u16 count; +0x10 four u8 counts: box, sphere, (not seen), cylinder.
Groups of up to 4 of one type: 4 x 16 bytes tags, then rows of 4 floats (one column per primitive):
box 15 rows (centre, 3 axes, half sizes), sphere 4 (centre, r), cylinder 7 (end, end, r).
All 386 box-only and 10 sphere-only bodies match within 0.05; cylinder-only 29 of 31, the other two within 0.07.

**Dynamic primitive list (0x200), verified** by AABB for boxes and spheres. u16 offset, u16 count, entries of 0x50 bytes:
type byte (4 box, 5 sphere, 6 capsule, 8 cylinder), u16 joint at +2, mask byte at +0xa, then
box: 3 axes each with the half size in w, then the centre; others: end + r, end.
- **The entries are already in world space** (the body matrix is identity), updated by the engine: no matrix is needed.
- Entries with mask bits 0xc0 are in local space: pieces of a breakable object that is still whole. The module skips them. With this
  rule the AABBs of bodies made only of boxes and/or spheres (204) all match within 0.02.
- Type 6 as a capsule fits: 13 of the 20 bodies with one match within 0.02, 7 are up to 0.3 off. Type 8 in dynamic bodies has a looser AABB than a
  cylinder; it is a cylinder by analogy with the static data (**derived**).

## Objects of interest in this dump

- Orb room debris: **one** body, index 269 (shape 0x4830a180), 29 pieces, each following its own joint. 0x4830a5b0 is piece 13, a cylinder of
  radius 1.84 and height 0.58; at the time of the dump it stands on edge at (164.8, 23.5, 285.3).
- Under (172.61, 284.02) there is another body, 388: a panel with its top at 23.09.
- Glass platform between the halls: static body 1267 (box) plus six breakable tiles, dynamic bodies 304-309, top 22.84.

## Checks (all run)

- Ground truth: 25 of 26 floor points pass, 1 of 2 chasm points passes.
  - `(199.62, 253.75)`: the ray misses the platform corner; the floor (22.84) starts within 0.1.
  - chasm `(207.3, 257.6)`: the dump has the intact tile 309 there (22.84). `track-1082bot2.csv` shows the hero falling through that height at
    this place, and leaving the floor at x = 212.4, the border of tiles 306 and 307. 307 and 309 were already broken in that
    run; a broken tile stays in the pool with flag `0x8` cleared (verified later on the running game).
- All recorded tracks, places with a steady height (3520 distinct when run; the bot was still recording): 2413 have a floor within 0.3 below,
  median difference 0.0012. 1072 of the misses are at y = 1.00 exactly (see limits); of the rest most are falls that ended in the chasm or places on an edge.
- Reverse: 3523 falling segments cross an upward static surface once (a landing) and a dynamic one 15 times (moving/broken bodies 372,
  392, 309, 351, 344, 371).

## Limits

- The level start (x 357-430, z 277-351, hero at y = 1.00) has almost no matching floor in this dump. Cause unknown.
- Whether every surface is solid for the hero (and not only for the camera or enemies) is not proven; the falls above show no counter-example.
- Deadly or slippery surfaces are not recognised.
- A live read is not atomic: a body can move between the reads. Pieces are read in one block per body.

## Dead ends

- Sections 0x8200/0x8300 (static 0xf4f200, grid of 4.0 cells, stream of compressed blocks): visibility sets (2127 bits per cell, XOR
  deltas against a parent cell, decoder 0x5d63ac), not collision.
- Section family 0x250xx: gameplay instances (paths, volumes, named objects). Useful later: names and positions of level objects.
- Hub +0xb0 and +0xc0 look like objects with positions; they are ray queries (start, end).
- Vertices in plain lane order: heights look right on flat floors, but the surface has holes and wrong normals.
