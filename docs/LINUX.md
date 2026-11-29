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

## Open questions (owner)
A Steam Deck or Linux PC to test on; permission to enable WSL2 and download SDL3 source and apt packages; whether the
Linux installer can wait past v1; release shape (tar.gz, Flatpak or AppImage).
