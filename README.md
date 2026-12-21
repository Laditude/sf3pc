# SF3PC

A native PC version of Shining Force III, built on the C decompilation of the SF3Sync project. It runs the game's own
logic as native code on a modern machine, with a GPU renderer (internal resolution up to 8x, output filters, a CRT
shader), a model of the Saturn's sound chip, controller and keyboard input, and a mod manager.

**You need your own discs.** SF3PC contains no game code from Sega, no game assets and no BIOS. It reads the player's
own disc images (Scenario 1, 2, 3 and the Premium Disc) and builds an installed data folder from them. Nothing from
the discs is ever stored in this repository.

## Status

Early. All of the game's C compiles into one 64-bit Windows program, which boots from the player's Scenario 3 disc
through the opening movie to the title screen and round its attract loop, with the slave CPU's code run from the disc,
a model of the CD block under the game's own file system, and its game logic equal to the reference emulator's from
the start-up's random rolls on ([docs/PC_NATIVE.md](docs/PC_NATIVE.md) section 11). Since M1 it runs in a window
through the GPU renderer at the game's own rate, with keyboard and gamepads: the title, the start menu and a new game
to its first scene ([runtime/app/README.md](runtime/app/README.md)), and with sound: the 68000 driver's own C runs
natively over the SCSP model, out through SDL3 or to a WAV file ([docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)
"Audio"). The game saves and loads through the BIOS's backup library over a save folder, and imports and
exports emulator backup images ([docs/SAVES.md](docs/SAVES.md)). See [docs/PLAN.md](docs/PLAN.md).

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
| [docs/SAVES.md](docs/SAVES.md) | The backup devices and library as measured, the save folder, the container, emulator images |
| [docs/INSTALL.md](docs/INSTALL.md) | The installer: disc identification by hash, the install folder and its record, the program on an installed folder |
| [docs/DISTRIBUTION.md](docs/DISTRIBUTION.md) | How a release can be shaped; the licence's reach |
| [docs/DECISIONS.md](docs/DECISIONS.md) | The project owner's decisions, by date |
| [docs/PC_NATIVE.md](docs/PC_NATIVE.md) | The P0 spike (22 Nov 2026), the 64-bit spike (25 Nov), P1's build of all the game C and its boot to the title's attract loop (26 Nov) |

## Building

The build needs a local checkout of the SF3Sync project (the game's C and its build tools stay there and are read at
build time; its Work folder's analysis caches and scene originals too), the pinned llvm-mingw toolchain (clang for i686
and x86-64) and Python 3.

```
set SF3SYNC_ROOT=P:\path\to\SF3Sync\sf3sync   (default: ..\SF3Sync\sf3sync next to this repository;
                                               releases: an export of the commit in decomp.lock)
set SF3PC_LLVM=P:\path\to\llvm-mingw\bin       (default: ..\Toolchain\llvm-mingw-20261117\...\bin)
python -I m3/build.py                          the 64-bit program, every unit of the game C (Work/pc_p1/build)
python -I m3/build.py --units boot             only 1ST, X001 and X002 (a quick boot check)
python -I p0/build.py --out build              the 32-bit cross-check (P0's three modules)
```

The output is `sf3pc64.exe` (`sf3pc.exe` for the 32-bit build). `python -I m3/build.py --relink` builds the platform
layer again over the last build's units. `docs/PC_NATIVE.md` section 10 describes the build. The 64-bit build also
needs SDL3 3.4.20 and DXC (`runtime/video/gpu/README.md`); `SDL3.dll` is copied next to the program.

## Running

```
sf3pc64.exe DISC.cue                                         the window (settings sf3pc.ini, pad input.ini, written
                                                             next to the program when missing; runtime/app/README.md)
sf3pc64.exe DISC.cue --headless --frames 20000               the boot, counted time, no window
    [--dump-at 6100,8000 --dump PREFIX]                      work RAM and a VDP snapshot (.vdps) at those frames
    [--logic-log FILE --logic ADDR:LEN,...]                  the game-logic ranges whenever they change
    [--input FILE]                                           scripted pad input (p0/src/pad.cpp)
    [--rng-seed SEED]                                        the emulator's random seed, for lockstep from power-on
    [--audio] [--wav FILE] [--vol master=N,music=N,...]      the sound to the audio device (paced by it) / a WAV
python -I p0/tools/lockstep_pc.py compare EMU.logic PC.logic   against the emulator's log (lockstep_pc.py beetle)
python -I p0/tests/rt_check.py DISC.cue                       the runtime helpers against the disc's own code
python -I tools/drv/build.py; python -I tools/drv/drv_bench.py state STATE   the native sound driver on the tick bench
sf3pc64.exe --import-saves FILE [--to internal|cartridge] [--replace]   an emulator backup image into the save folder
sf3pc64.exe --export-saves FILE --format bkr|bcr|...         the save folder's files as an emulator image
    [--saves DIR]                                            another save folder (default sf3pc.ini [saves], else
                                                             %APPDATA%\SF3Sync\SF3PC\saves)
python -I p0/tests/bup_check.py MEASURED_DIR                  the backup library against the BIOS's measured answers
```

A test output (`--dump-at`, `--logic-log`, `--stop`, `--trace`, `--vdp2`) without `--window` runs headless too.

A snapshot renders with the CPU reference renderer's replay tool (`runtime/video/ref`). See `docs/PC_NATIVE.md`
section 11.

## Licence

Apache-2.0 for the original parts of this repository (see [LICENSE](LICENSE)). The program, `sf3pc64.exe`, is built
from this repository's code and the SF3 Decomp project's, which is under the GNU GPL version 3, so the program as a
whole is released under the GPL-3.0 ([docs/release/COPYING.txt](docs/release/COPYING.txt)). Neither licence covers,
and this repository does not contain, Sega's code and assets, the decompiled game code, or the translation's text and
art. See [docs/DISTRIBUTION.md](docs/DISTRIBUTION.md).
