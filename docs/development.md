# Development

```bash
git clone https://github.com/maceeek/AnyPS3.git && cd AnyPS3
python3 -m venv .venv
.venv/bin/python -m pip install -e '.[gui,self]'
```

To run the app from the checkout with its own library, see
[Developing from a checkout](manager/README.md#developing-from-a-checkout).

## Try the translator without a game

The demo is a small PPU program written for this project ([source](../examples/answer42.ppu.s)):

```bash
mkdir -p build
python3 -m anyps3 demo -o build/answer42.elf
python3 -m anyps3 recompile build/answer42.elf -o build/answer42.cpp
c++ -std=c++17 -O2 build/answer42.cpp -o build/answer42
./build/answer42        # prints r3=42
```

## Tests

They need no game files, but a Vulkan driver (a GPU or Lavapipe):

```bash
ANYPS3_REQUIRE_VULKAN=1 python3 -m unittest discover -s tests -q
```

The manager and app have [their own notes](manager/README.md#verification).

## Repository layout

| Path | Content |
| --- | --- |
| `anyps3/` | Translator, runtime and Vulkan renderer ([architecture](architecture.md)) |
| `anyps3_manager/`, `anyps3_gui/` | Command line manager and desktop app ([guide](manager/README.md)) |
| `profiles/` | Per-game data for the translator |
| `scripts/` | [Install script](installation.md) |
| `tests/`, `bench/` | Tests and micro-benchmarks |
| `docs/` | Documentation and the [knowledge base](knowledge/INDEX.md) |

Contributors and coding agents follow [AGENTS.md](../AGENTS.md).
