# Building and running from source

For developers. To play, download a release: see the [README](../README.md).

Building from source isn't ready for other people yet. The build reads the game's C from the SF3Sync project, whose public
copy is [sf3-decomp](https://github.com/Laditude/sf3-decomp), and also that project's Work folder, which is not published.
The commit ids in `decomp.lock` are the project's own; the public copy's commits have different ids.

Paths below are from the repository's root.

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
