# Static coverage scan

Finds, without running the game, what in the original data would make the runtime stop. Read-only: archives are
inflated in memory, only `summary.json`, the harness and the result JSON are written. No game bytes may be committed.

```bash
# shaders and textures of every PSARC and the executable; --cache adds the recall against a shader cache (vk/)
python3 -m bench.static_coverage.scan USRDIR EBOOT.analysis.elf --output DIR --jobs 12 --cache SHADER_CACHE/vk
# PPU and SPU side of the program a build would translate
python3 -m bench.static_coverage.translators EBOOT.analysis.elf --firmware dev_flash/sys/external --key-file KEY.json \
  --profile profiles/ratchet-acit.json --opcodes local/reference/rpcs3/rpcs3/Emu/Cell/SPUOpcodes.h -o code.json
python3 -m unittest tests.test_static_coverage
```

| Module | Role |
|---|---|
| `containers.py` | PSARC 1.3, IGHW 1.1 sections, fragment/vertex program headers of the game's compiler |
| `extract.py` | unique programs and texture headers with every place they occur |
| `harness.py` | C++ harness around the runtime's own decoders and translators (`tests.test_rsx_graphics.native_source`), GLSL compiled by its own glslang path; seven variants of the sampler/target state |
| `fragments.py` | can an IF condition differ inside a pixel quad around a derivative (the run-time "divergent flow" stop) |
| `recall.py` | which program bodies of a real shader cache the extraction reproduces |
| `translators.py` | trapped imports, switches with untranslated targets, LV2 syscall numbers, SPU instructions, channels, MFC commands, STOP codes |

Limits:

- State set at run time is not in the data: attribute formats, blend/stencil/target combinations, which program pair is
  drawn, render targets used as textures, uploaded constants. An accepted program is not an accepted draw.
- Texture headers go through `decode_texture` for format, size and layout; texel data is not decoded.
- "Reachable from the game" follows direct branches and calls only. Not reached does not mean unreachable.
- SPU ranges mix code and data. A finding needs plausible neighbours, so it is a candidate until its code is read, and
  STOP codes at LS 0x110..0x11c of a job are its header. An MFC command counts only when its immediate is loaded up to
  eight instructions before the write; commands from further away or from memory are not checked.
- `WRITE`, `READ`, `COMMANDS`, `STOPS` in `translators.py` mirror `anyps3/spu.py` by hand: update them together.
