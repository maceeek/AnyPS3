# Installation

## With the install script

Run this as your normal user:

```bash
curl -fsSL https://raw.githubusercontent.com/maceeek/AnyPS3/main/scripts/install.sh | bash
```

The app is installed for your user only, without sudo. Start it from the application menu, or with `~/.local/bin/anyps3-gui`.

To read the installer before running it, download [scripts/install.sh](../scripts/install.sh).

## Requirements

- Linux on x86-64.
- The Vulkan driver of your graphics card. The installer warns if there is none, but does not choose or install one.
- A working systemd user session. Builds and games run in systemd user scopes with a memory limit.
- Git, `flock`, Python 3.11+ with `venv`, a C++ compiler (GCC), SDL2, the Vulkan and glslang development files, and Qt's system
  libraries.

The installer tests for each item of the last group. If something is missing, it prints the command for `pacman`, `apt-get`, `dnf`
or `zypper` and **asks in the terminal before running it with sudo**. This works on systems based on Arch, Debian, Ubuntu, Fedora and
openSUSE. Unknown and image-based (ostree) distributions get the list without an installation.

If the app cannot load its X11/Wayland plugin, install the distribution's native Qt dependencies (including `xcb-cursor` for X11);
see [Qt's Linux requirements](https://doc.qt.io/qt-6/linux-requirements.html). To list what is missing for building and playing:

```bash
~/.local/bin/anyps3-manager doctor
```

The doctor reports missing dependencies; it does not install them.

## Updating

Run the install command again, reopen the app and choose **Rebuild…** to use the newer runtime for a game. Game builds and saves are
kept. The installer checks Python, Qt and the game profiles before it switches the app to the new version. Old versions stay available
to running jobs and are not deleted automatically.

## From a checkout and other options

```bash
git clone https://github.com/maceeek/AnyPS3.git && cd AnyPS3
bash scripts/install.sh
```

| Option | Effect |
| --- | --- |
| `--yes` | Installs missing system packages without asking |
| `--no-system-packages` | Only prints the command for them |
| `--ref BRANCH_OR_TAG` | Installs a branch or tag instead of `main` |
| `--repo URL_OR_PATH` | Installs from another repository. A path installs a separate clone of its committed branch; uncommitted changes are excluded |
| `--python PYTHON` | Uses another Python |
| `--wheelhouse DIRECTORY` | Uses predownloaded dependency and build-backend wheels instead of PyPI |

Even from a checkout, the script installs `main` from GitHub unless you use `--repo` or `--ref`. It never modifies the original checkout.
Use the same options on later updates.

Pip's inherited environment and configuration are ignored, so they cannot redirect the installation into a development environment.
If an installation path contains `$`, choose an `XDG_DATA_HOME` without it; setuptools treats dollar signs as variable references
during editable installation. The installer refuses to replace an unrelated command or desktop entry with the same name.

To run AnyPS3 directly from a checkout, without installing it, see [Development](development.md).

## Where files are stored

| Content | Default location |
| --- | --- |
| Game library, builds and saves | `~/.local/share/anyps3-library/` |
| App versions and their Python environments | `~/.local/share/anyps3-app/` |
| App preferences | `~/.config/anyps3-app/` |
| Commands | `~/.local/bin/anyps3`, `anyps3-manager`, `anyps3-gui` |

`XDG_DATA_HOME` and `XDG_CONFIG_HOME` are respected. The installed app never touches a development checkout: its launchers use their
recorded installation paths, clear development Python and Qt paths, and never import packages from the directory you start them in.
