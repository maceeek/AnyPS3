# AnyPS3

AnyPS3 turns a PlayStation 3 game into a native Linux program. Unlike an
emulator, it translates the game's code to C++ ahead of time and compiles it
together with its own system libraries and Vulkan renderer.

The project is experimental and supports one game so far: Ratchet & Clank:
A Crack in Time (BCES00511, version 01.00). It includes no game data, firmware
or keys; you need your own.

What works today:

- Starting the game, its videos and the main menu
- Playing the first level with a controller
- Sound, and loading and saving the game
- 1440p at about 60 FPS in the first level, measured on one PC
- A desktop app that imports, builds and starts the game

The rest of the game is not tested. The whole way through the app, from import
to playing, has so far been tested only with synthetic data, not with the real
game.

## Installation

On x86-64 Linux with a Vulkan driver for your graphics card and systemd:

```bash
curl -fsSL https://raw.githubusercontent.com/maceeek/AnyPS3/main/scripts/install.sh | bash
```

Run it again to update, then choose **Rebuild…** in the app; saves are kept. It
asks before it installs missing system packages with sudo.

Other ways to install: [docs/installation.md](docs/installation.md).

## Usage

1. Start AnyPS3 from the application menu, or run `~/.local/bin/anyps3-gui`.
2. Choose **Import game…** and select your disc image. The wizard asks for the
   [keys](docs/manager/README.md#key-setup) it needs.
3. Wait for the import and the build. The first build can take half an hour or
   more, and it continues if you close the app.
4. Choose **Play**.

The game runs at 720p by default. For 1080p or 1440p, change **Settings →
Picture → Resolution**. If something does not work, this lists what is missing:

```bash
~/.local/bin/anyps3-manager doctor
```

## Documentation

- [Installation](docs/installation.md): requirements, installer options, updating, where files are stored
- [Status](docs/status.md): what is tested, measured performance, known issues
- [App and command line](docs/manager/README.md): keys, builds, saves, settings
- [Controllers](docs/manager/DUALSENSE.md): DualSense, motion and rumble
- [Architecture](docs/architecture.md): how the translation and the runtime work
- [Development](docs/development.md): checkout, demo without a game, tests
- [Knowledge base](docs/knowledge/INDEX.md): research notes and measurements

## License

[GPL-2.0-only](LICENSE), without any warranty. AnyPS3 is not affiliated with or
endorsed by Sony Interactive Entertainment, Insomniac Games or any other rights
holder, and you are responsible for obtaining and using games, system software
and keys legally: see the full [disclaimer](docs/legal.md#disclaimer).

[AnyPS5, ps3recomp and RPCS3](docs/legal.md#prior-art) served as inspiration and
reference; none of their source files are included.
