# Linux and Steam Deck (spike result, 29 Nov 2026)

Decision Q10: prove in a short spike, go native, Proton as the fallback. Phase 1 (audit, compile proof, plan) is done;
the full table, commands and questions are in the project's Work folder (`Work/sf3pc/linux_spike_report.md`).

## What was proved
- The IR route reaches Linux. ir_m3.py's output (`.m3.ll`) compiles to ELF64 x86-64 objects with
  `clang --target=x86_64-unknown-linux-gnu -O2 -c` after changing only the module's `target datalayout`
  (`m:w` to `m:e`) and `target triple`. Six units (1ST, X001, X002, X012, X035, one effect file) built in 1-4 s each and
  linked with `ld.lld -shared` (the only undefined symbols are the platform's `pc_*`).
- addrspace(271) lowers as on Windows: the game address is a 32-bit zero-extended displacement off the `pc_memmap`
  word, big-endian by `bswap`/`rol`, host calls through `pc_fn` with SysV argument registers.
- The game C's front end can stay on `--target=i686-w64-mingw32 -nostdlibinc`: the IR is identical and needs no system
  headers. (The i686 Linux triple changes `i64` alignment; do not use it.)
- The renderer needs no port: SDL3 GPU with embedded SPIR-V (Vulkan, already matched to the CPU reference on
  Windows) and DXIL. Audio and input are SDL3.
- Not proved: the platform C++ (needs a Linux sysroot), the link, any run.

## What is Windows-only
- Platform: `main.cpp` (portable.txt lookup, `%APPDATA%`, the exception filter, `CreateThread`), `frontend.cpp`
  (`Sleep`, thread id, thread priority, thread wait), `dispatch.cpp` (the crash log is `#ifdef _WIN32`), `harness.cpp`,
  `cdblock.cpp` (`_stricmp`), `tests/pc_funcdiff`. The M3 memory map is plain `calloc` and portable.
- Build: llvm-mingw paths and `.exe`/`.dll` names in `m3/build.py`, `p0/build.py`, `runtime/video/gpu/build.py`,
  `runtime/audio/drv/build_drv.py`; the link line; `ir_m3.py`'s `DL`/`TRIPLE`.
- Installer: embedded `python.exe` and `.cmd` launchers, PowerShell file pickers, Edge/Chrome lookup, `os.startfile`,
  the SH-2 compiler's `.exe`.

## Route
1. A Linux userland (recommended: WSL2 with Ubuntu 24.04, or the owner's Deck), SDL3 3.4.20 built there, clang from apt.
2. Port the platform layer (SDL threads and delays, `sigaction` crash handler, XDG paths, `<unistd.h>` calls).
3. A platform table in the build scripts; `ir_m3.py --target-os linux`; keep the Windows path unchanged.
4. Build, then run the parity tests and the GPU-against-CPU gate under Linux; then a window; then the Deck.
5. Package a tar.gz with a launcher script for a non-Steam shortcut. Installer: install on Windows (or Proton) and copy
   the portable folder for v1; a Linux installer and SH-2 compiler later.

## Proton fallback
Run the portable Windows folder with `--driver vulkan`; saves stay in the folder (portable.txt). The installer's file
pickers do not work under Wine (no WinForms in its PowerShell): use a typed path, or install elsewhere and copy.


## Prepared for the Linux phase (29 Nov 2026, Windows-checked only)
Done now, with nothing installed or downloaded and the Windows program unchanged (same IR, same play-check frames):
- **Platform layer.** `p0/src/plat.h` is the one list of what the program asks of the operating system; `plat_win.cpp`
  is the Windows form (what the code called directly before), `plat_posix.cpp` a plain POSIX form. Behind it now: the
  program's folder and `portable.txt` check, the per-user data folder (`%APPDATA%\SF3Sync\SF3PC\` / XDG) for the saves
  default and `install.json`, the fault handler (`SetUnhandledExceptionFilter` / `sigaction`), the game's 32 MB thread
  (`CreateThread` / pthreads), thread ids, waiting for the game's thread, `Sleep`, the raised and lowered thread
  priorities (main.cpp, frontend.cpp, cdfile.cpp), the crash-log writer in dispatch.cpp (no longer Windows-only:
  `localtime_s`, `_dup` and `_dup2` are `plat_*` calls), `_stricmp`, and harness.cpp's `_dup`/`_setmode`.
- **Build table.** `p0/targets.py` holds, per target (`SF3PC_TARGET`, default `windows`), the compiler names, `.exe` and
  library suffixes, link flags, SDL3 files, DXC, and the IR back end's triple and data layout. `p0/build.py`,
  `m3/build.py`, `runtime/video/gpu/build.py`, `runtime/audio/drv/build_drv.py` and `m3/tools/ir_m3.py` read it. The
  `linux` row is filled in from the spike and marked untested.
- **Not compiled or run:** `plat_posix.cpp` and the `linux` row. Expect a few compile errors at the first Linux build.
Left for the Linux phase: a Linux userland and SDL3, the first real build and link (including the missing pieces the
spike listed: `tests/pc_funcdiff`'s `windows.h` use, `sgltap.cpp`'s `__rdtsc` on ARM), the POSIX fault report's
instruction address and read/write (siginfo does not say; a ucontext read), thread priority under rtkit, the other
build scripts (`runtime/sh2`, `runtime/scu_dsp`, `p0/tests`, which still name the mingw tools), `m3_census.py` and the
tools that name `sf3pc64.exe`, and everything in `tools/installer` (another agent's).

## The owner's answers (DECISIONS.md, 29-30 Nov 2026)
- Linux is held for now ("Hold Linux for now, prepare the portable parts"); WSL2 and the downloads are approved for when
  it resumes, at a time the owner picks (it needs an admin prompt and a reboot).
- No Steam Deck or Linux PC to test on: the owner will find testers; locally only WSL2.
- The Linux installer waits past v1: Linux / Deck players install on Windows (or the Windows installer under Proton with
  a typed path) and copy the portable folder.
- Release shape: a tar.gz with a launcher script (a portable folder, as on Windows).
