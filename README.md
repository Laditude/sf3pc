# SF3PC

A native PC version of Shining Force III, built on the C decompilation of the SF3Sync project. It runs the game's own
logic as native code on a modern machine, with a GPU renderer (internal resolution up to 8x, output filters, a CRT
shader), a model of the Saturn's sound chip, controller and keyboard input, and a mod manager.

**You need your own discs.** SF3PC contains no game code from Sega, no game assets and no BIOS. It reads the player's
own disc images (Scenario 1, 2, 3 and the Premium Disc) and builds an installed data folder from them. Nothing from
the discs is ever stored in this repository.

## Status

Early. The P0 spike (in `p0/`) compiled the first three modules of the game to a 32-bit Windows program and booted it
to the first frame with RAM equal to the reference emulator's, apart from the slave CPU's work. Everything else is
planned: see [docs/PLAN.md](docs/PLAN.md).

## v1 goals

- Windows first; Linux and Steam Deck next (a spike first, Proton as the fallback); macOS last.
- Scenarios 1, 2, 3 and the Premium Disc as content packs on Scenario 3's engine, Scenario 3 tested first.
- Faithful graphics by default, with enhancement options; sound through a model of the SCSP.
- A mod manager (profiles, switches, data mods, SH-2 code mods) and an installer.

## Documents

| | |
|---|---|
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | Memory model, renderer, audio, files, saves, input, testing |
| [docs/PLAN.md](docs/PLAN.md) | Phases, order, platforms, what comes after v1 |
| [docs/MOD_SYSTEM.md](docs/MOD_SYSTEM.md) | Mod levels, format, load order, saves, default profile |
| [docs/DISTRIBUTION.md](docs/DISTRIBUTION.md) | How a release can be shaped; the licence's reach |
| [docs/DECISIONS.md](docs/DECISIONS.md) | The project owner's decisions, by date |
| [docs/PC_NATIVE.md](docs/PC_NATIVE.md) | The P0 spike (22 Nov 2026), the 64-bit spike (25 Nov) and P1's build of all the game C (26 Nov) |

## Building

The build needs a local checkout of the SF3Sync project (the game's C and its build tools stay there and are read at
build time; its Work folder's analysis caches and scene originals too), the pinned llvm-mingw toolchain (clang for i686
and x86-64) and Python 3.

```
set SF3SYNC_ROOT=P:\path\to\SF3Sync\sf3sync   (default: ..\SF3Sync\sf3sync next to this repository)
set SF3PC_LLVM=P:\path\to\llvm-mingw\bin       (default: ..\Toolchain\llvm-mingw-20261117\...\bin)
python -I m3/build.py                          the 64-bit program, every unit of the game C (Work/pc_p1/build)
python -I m3/build.py --units boot             only 1ST, X001 and X002 (a quick boot check)
python -I p0/build.py --out build              the 32-bit cross-check (P0's three modules)
```

The output is `sf3pc64.exe` (`sf3pc.exe` for the 32-bit build). Running it needs a disc image (see `p0/src/main.cpp`).
`docs/PC_NATIVE.md` section 10 describes the build.

## Licence

Apache-2.0 for the original parts of this repository (see [LICENSE](LICENSE)). It does not cover, and this repository
does not contain, Sega's code and assets, the decompiled game code, or the translation's text and art. See
[docs/DISTRIBUTION.md](docs/DISTRIBUTION.md).
