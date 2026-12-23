# Status

As of 2026-12-23. AnyPS3 is experimental and supports one game: Ratchet & Clank: A Crack in Time (BCES00511, version 01.00).

| Area | State |
| --- | --- |
| Boot, videos, main menu | Works |
| Loading a save, first level (`great_clock_a`) | Playable with a controller |
| Rest of the game | Not tested |
| Saving | Works |
| Controllers | Physical SDL controllers work. DualSense motion, rumble and the PS button are supported but not separately confirmed on a real DualSense |
| Audio | SDL output, on by default in the desktop app |
| Desktop app | Tested with synthetic data. A full import, build and play cycle through the app has not yet been verified with the real game |
| Host system | Linux x86-64 with a Vulkan GPU driver |

## Performance at 1440p

Test PC: Ryzen 9 9900X, GeForce RTX 4070 SUPER, Linux. Other hardware has not been measured.

Measured with build 1068 on 90-second scripted walks through the first level, at 2x internal resolution:

| Route | Average FPS | Frames shown on time |
| --- | --- | --- |
| Original test route, 5 deaths per walk | 59.4 / 59.5 | 99.5 % / 99.6 % |
| Platform route, 2 deaths per walk | 59.7 / 59.7 | 99.8 % / 99.8 % |

The remaining losses fall almost entirely into the reload after a death. The platform route stays in a less demanding part of the
level; one walk with the previous build in a demanding part ran without a single late frame. The project's own target of 59.7 FPS is
therefore missed on the original route.

"2x" renders the game's 960×704 scene at 1920×1408 and scales it to a 2560×1440 output, so horizontal detail is below full 1440p.
1080p (build 1070, original test route) walks at 59.4 / 59.5 FPS with 99.5 % / 99.6 % of the frames on time, the same as 1440p. It needs a
game build made with this version or later, see [Resolution](manager/README.md#resolution).
Standing still runs at 60 FPS at native 720p too; walking at 720p has not been measured again since the recent speedups.

## Known issues

- Each death causes a short hitch of about 7 frames while the game reloads.
- Small regular dots appear along some floor edges, at every resolution.

Details and evidence: [current state](knowledge/CURRENT.md) and [progress log](menu-progress.md).
