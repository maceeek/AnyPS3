# AnyPS3

AnyPS3 translates a PlayStation 3 game into a native Linux x86-64 program. The game's PPU and SPU code is converted to C++ ahead of
time and compiled together with AnyPS3's own system-library runtime and Vulkan renderer. No separate emulator is running.

**The project is experimental and supports one game so far:** Ratchet & Clank: A Crack in Time (BCES00511, version 01.00).
No game data, firmware or keys are included.

## Status

*As of 2026-12-23. Test PC: Ryzen 9 9900X, GeForce RTX 4070 SUPER, Linux.*

| Area | State |
| --- | --- |
| Boot, videos, main menu | Works |
| Loading a save, first level (`great_clock_a`) | Playable with a controller |
| Rest of the game | Not tested |
| Saving | Works |
| Controllers | Physical SDL controllers work. DualSense motion, rumble and the PS button are supported but not separately confirmed on a real DualSense |
| Audio | SDL output, on by default in the desktop app |
| Host system | Linux x86-64 with a Vulkan GPU driver |

### Performance at 1440p

Measured with build 1068 on 90-second scripted walks through the first level, at 2x internal resolution:

| Route | Average FPS | Frames shown on time |
| --- | --- | --- |
| Original test route, 5 deaths per walk | 59.4 / 59.5 | 99.5 % / 99.6 % |
| Platform route, 2 deaths per walk | 59.7 / 59.7 | 99.8 % / 99.8 % |

The remaining losses fall almost entirely into the reload after a death. The platform route stays in a less demanding part of the level; one walk
with the previous build in a demanding part ran without a single late frame. The project's own target of 59.7 FPS is therefore missed on the
original route. Other hardware has not been measured.

"2x" renders the game's 960×704 scene at 1920×1408 and scales it to a 2560×1440 output, so horizontal detail is below full 1440p.
Standing still runs at 60 FPS at native 720p too; walking at 720p has not been measured again since the recent speedups.

### Known issues

- Each death causes a short hitch of about 7 frames while the game reloads.
- Small regular dots appear along some floor edges, at every resolution.

Details and evidence: [current state](docs/knowledge/CURRENT.md) and [progress log](docs/menu-progress.md).

## Quickstart: install the desktop app

**1. Install AnyPS3.** Run this as your normal user:

```bash
curl -fsSL https://raw.githubusercontent.com/maceeek/AnyPS3/main/scripts/install.sh | bash
```

The script checks what your system is missing (Git, Python 3.11+, GCC, SDL2, Vulkan and glslang development files, Qt libraries).
It shows the command that installs it and **asks before running it with sudo**. This works on systems based on Arch, Debian, Ubuntu,
Fedora and openSUSE; elsewhere it lists what to install yourself. The app itself is installed for your user only, without sudo.

You also need the Vulkan driver of your graphics card, which the script does not choose for you, and a working systemd user session.

**2. Start it** from the application menu, or with `~/.local/bin/anyps3-gui`.

**3. Import, build and play:**

1. Choose **Import game…** and select your disc image. The wizard explains the [keys](docs/manager/README.md#key-setup) it needs.
2. Wait for the import and the build. The game page shows the progress, and they continue if you close the app.
3. Select the game and choose **Play**.

For 1440p, choose it under **Settings → Resolution**; the default is native 720p. 1080p is not available yet. Audio can be turned off in the audio settings. The game places its threads on the
processor by itself; leave processor use on **Automatic** unless you want to limit it.

**Update:** run the install command again, reopen the app and choose **Rebuild**. Your saves are kept.

A full import, build and play cycle through the app has not yet been verified with the real game; the app is tested with synthetic data.
If something is missing, `~/.local/bin/anyps3-manager doctor` lists it. More help: [manager guide](docs/manager/README.md).

### Where files are stored

| Content | Default location |
| --- | --- |
| Game library, builds and saves | `~/.local/share/anyps3-library/` |
| App versions and their Python environments | `~/.local/share/anyps3-app/` |
| App preferences | `~/.config/anyps3-app/` |
| Commands | `~/.local/bin/anyps3`, `anyps3-manager`, `anyps3-gui` |

`XDG_DATA_HOME` and `XDG_CONFIG_HOME` are respected. The installed app never touches a development checkout.

## How it works

1. **Translate:** AnyPS3 analyses the game's executable, the firmware modules and the SPU programs and writes them out as C++.
2. **Compile:** GCC builds that code together with the runtime: PS3 kernel services, system libraries, audio, input and an RSX renderer on Vulkan.
3. **Run:** the resulting program reads the original, unmodified game files.

PPU code has no interpreter fallback. SPU code that only appears at run time is interpreted until it reaches translated code.
Unknown instructions, system calls and states stop the program with an error; they are never skipped or faked.

More in [architecture](docs/architecture.md).

## Development

```bash
git clone https://github.com/maceeek/AnyPS3.git && cd AnyPS3
python3 -m venv .venv
.venv/bin/python -m pip install -e '.[gui,self]'
```

**Try the translator without a game.** The demo is a small PPU program written for this project
([source](examples/answer42.ppu.s)):

```bash
mkdir -p build
python3 -m anyps3 demo -o build/answer42.elf
python3 -m anyps3 recompile build/answer42.elf -o build/answer42.cpp
c++ -std=c++17 -O2 build/answer42.cpp -o build/answer42
./build/answer42        # prints r3=42
```

**Run the tests.** They need no game files, but a Vulkan driver (a GPU or Lavapipe):

```bash
ANYPS3_REQUIRE_VULKAN=1 python3 -m unittest discover -s tests -q
```

| Path | Content |
| --- | --- |
| `anyps3/` | Translator, runtime and Vulkan renderer |
| `anyps3_manager/`, `anyps3_gui/` | Command line manager and desktop app |
| `profiles/` | Per-game data for the translator |
| `tests/`, `bench/` | Tests and micro-benchmarks |
| `docs/` | [Knowledge base](docs/knowledge/INDEX.md), [manager guide](docs/manager/README.md), [architecture](docs/architecture.md) |

Contributors and coding agents follow [AGENTS.md](AGENTS.md).

## Prior art

[AnyPS5](https://github.com/boykopovar/AnyPS5) inspired how the tool is used, and public PS3 recompilation projects, notably
[ps3recomp](https://github.com/sp00nznet/ps3recomp) (MIT), inspired some runtime techniques.
[RPCS3](https://github.com/RPCS3/rpcs3) (GPL-2.0) is a reference for hardware and firmware behaviour and is cited in code comments
where it was used. No source files of these projects are included.

## Disclaimer

This project is intended for interoperability, research, preservation and compatibility purposes only. It does
not include, distribute or require any copyrighted software, firmware, game data, cryptographic keys or
proprietary libraries. Users are solely responsible for obtaining any games, system software and keys legally,
and for using them and this software in accordance with the laws of their jurisdiction and the applicable
license terms. Do not use this project to infringe copyright or to circumvent technical protection measures
where doing so is unlawful.

This software is experimental and is provided **"AS IS", WITHOUT WARRANTY OF ANY KIND**, express or implied,
including but not limited to the warranties of merchantability, fitness for a particular purpose, accuracy and
non-infringement. **To the maximum extent permitted by applicable law, the authors and contributors shall not be
liable for any claim, damages or other liability**, whether direct, indirect, incidental, special, consequential
or exemplary, including but not limited to loss of data, hardware damage, lost profits or legal consequences,
arising from or in connection with the software or its use, misuse or inability to use, even if advised of the
possibility of such damage. You use this software entirely at your own risk.

This project is not affiliated with, endorsed, sponsored or approved by Sony Interactive Entertainment,
Insomniac Games or any other rights holder. "PlayStation", "PS3", "Cell Broadband Engine", "Ratchet & Clank"
and all other trademarks are the property of their respective owners and are used here only to describe
compatibility.

## License

This project is licensed under the GNU General Public License version 2 only (GPL-2.0-only).
See [LICENSE](LICENSE).
