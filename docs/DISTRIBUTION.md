# Distribution

Facts and trade-offs, **not legal advice**. Nothing here says what is or is not permitted.

## Decision (25 Nov 2026)

Models **A and C** are chosen; **B is dropped**. The owner's reasoning: B adds a new point of failure (a local
compile of about 456,000 lines on unusual machines) and a toolchain to the download, and distributes the same
derived material as C. A and C can both be offered: a binary release for players, and source for those who build.
The repository has been public since 8 Dec 2026.

## What a running SF3PC needs

| Part | Whose | Source |
|---|---|---|
| Runtime (platform layer, renderer, SCSP model, CD and file layer, BIOS replacement, SH-2 interpreter, launcher, mod manager) | The project's own code | This repository (GPL-3.0) |
| Build and install tools (IR pass, dispatch generator, switch transform, port and bank tools, data writers) | The project's own code | This repository; the port tools are in SF3Sync |
| **Game code** (S3's engine, 1ST, Sega's libraries, scenes, the 68000 driver) | Decompiled from Sega's program: the project wrote the C, but it is derived from Sega's code | Compiled (model A) or source (model C) |
| Assets (graphics, models, maps, music, voices, films, text) | Sega's | The player's own discs, read on the player's machine; never shipped |
| Project-made data | The project's own | Shipped |
| The translation's text and art | The translation project's | The player's linked patch folder; never shipped |
| Third-party libraries | Their authors' | Shipped under their licences and notices |

A runtime that only reads the discs contains no Sega assets. It still needs the compiled game code, and the discs
cannot supply it: SF3Sync's C is the project's decompilation with its fixes and switches and cannot be regenerated
from the discs' machine code.

## The chosen models

| | A. Binary release | C. Source |
|---|---|---|
| Download | The executable with the game C compiled in, launcher, tools, project data | Source of runtime and game C, build scripts |
| Player does | Install, point at discs, play | Install a toolchain, fetch sources, build, point at discs |
| Game C public? | No: it stays private, only binaries go out | Yes, as source |
| CI | Needs SF3Sync's C on the CI machine (private) | Builds from public sources |
| Support load | Low | High |
| Mods with code | SH-2 mods and native plugins | The same, and source mods |

The build pipeline is the same in both. Nothing has to be decided before the first public release; until then builds
stay on the owner's machine. The repository must never hold game C, generated game-C files, disc data, BIOS bytes or
any Sega asset, and has no submodule pointing at SF3Sync.

## The installer's Python (P7)

The installer runs SF3Sync's pipeline (the port and data tools, the builder's disc identification and preparation)
and its own tools (`tools/installer`), all Python. Measured 27 Nov 2026 ([INSTALL.md](INSTALL.md), the P7 report):
the standard library only (40 modules; no third-party package: the builder's wording reads its xlsx without openpyxl),
no compiler (the preparation never compiles; whether the scenario banks' step needs SF3Sync's SH-2 toolchain on PC is
open), and `python.exe` itself, since the pipeline runs its steps as `sys.executable -I script.py` (a frozen program,
PyInstaller's, has no interpreter to run them). The installer's own steps run on Python 3.13 and 3.14; the pipeline
was run on 3.14 (SF3Sync's own).

The fit is python.org's **Windows embeddable package** (64-bit, `python-3.14.2-embed-amd64.zip`, 12.0 MB, 21.8 MB
unpacked, measured): python.exe, the DLL, the standard library precompiled in a zip, the extension modules, the Visual C++
runtime DLLs, and a `._pth` file that fixes the search path and isolates it from any installed Python; no pip, no Tcl/Tk,
no tests. `tools/installer/bundle.py` builds the installer folder from it ([INSTALL.md](INSTALL.md), "The bundle"): the
files a full install opened, the unused extension modules left out; **37.3 MB unpacked, 14.2 MB zipped**, of which the
pipeline's `decomp/` (read only to hash it into the record) is 16.4 MB (3.5 MB zipped). The installer's own steps and the
pipeline then ran with the bundle's python.exe and nothing else installed, with the same result as with an installed Python.

Licence notes. What the release's **NOTICE** carries is the package's own `LICENSE.txt` as shipped (the bundle's
`NOTICE.txt` is that file with an index and the added sections of [LICENSES.md](LICENSES.md) after it; SHA-256 of the package zip `f05e28d161c6b15af64a7cb7f08b4a22b3a6b03eee71baee24ea557b3bdd5798`):

| Notice in the file | For |
|---|---|
| Python Software Foundation License 2 (with the CNRI, BeOpen and Stichting Mathematisch Centrum history) | CPython; a binary redistribution keeps the licence text and the copyright notice |
| Additional conditions for the Windows binary build | the Microsoft distributable code in every .exe, .dll and .pyd: `vcruntime140.dll` and `vcruntime140_1.dll` are the Visual C++ runtime, redistributable under those conditions (no changed notices, no Microsoft trademarks, only on Microsoft platforms, not in malicious or deceptive programs; a further distributor's end users agree to terms at least as protective as Microsoft's). The PSF ships them in the package; the program itself (clang for mingw) does not use them |
| bzip2 licence (Julian Seward) | `_bz2.pyd` |
| libffi (MIT-style) | `_ctypes` and libffi-8.dll: left out of the bundle, the notice stays |
| Zstandard (BSD) | `_zstd.pyd` |
| Apache License 2.0 | OpenSSL 3: `libcrypto-3.dll` (kept: `_hashlib` loads it; libssl and `_ssl` are left out) |
| Tcl/Tk (BSD-style) | not in the package's files (no Tcl/Tk), the text is in the file |

Not in that file, so not claimed to be: **zlib** (inside python314.dll; its licence needs no notice in a binary
distribution), **xz/liblzma** (`_lzma.pyd`; public domain), **SQLite** (public domain; `_sqlite3` and sqlite3.dll left out of
the bundle), the HACL*/mpdecimal notices (the `_decimal` module is left out). **Expat** (`pyexpat.pyd`, MIT) is not in the
package's file either, but its notice is now in the bundle's NOTICE.txt (CPython v3.14.2 `Modules/expat/COPYING`, appended
by `bundle.py build --expat`; source in docs/INSTALL.md). The pipeline's own Python is
SF3Sync's tools (the project's own code).

## The licence

One licence, since 24 Dec 2026: the GNU GPL version 3. The owner chose it for the SF3 Decomp project (decided 23 Nov 2026,
confirmed 21 Dec 2026) and changed this repository's `LICENSE` from the Apache-2.0 to it on 24 Dec 2026 (public commit
71f00de). From 21 to 24 Dec 2026 the Apache-2.0 covered the SF3PC project's own work. Two R9 packages differ here: the
owner's local R9 setup (SF3PC-setup-a899c294-97b2bc0) says Apache-2.0, as R8's texts do; the public R9 package
(SF3PC-R9.zip) says GPL-3.0 for SF3PC's own work, with a note in its SOURCE.txt.

- The GNU GPL version 3 covers the SF3PC project's own work (the runtime's own code, sf3pc-launcher.exe, the installer and
  the tools: this repository's `LICENSE`) and the SF3 Decomp project's own work (its tools, data and own C code: its
  repository's `LICENSE`; here `docs/release/COPYING.txt`, the same licence).
- `sf3pc64.exe`, built from both projects' code, is released as a whole under the GNU GPL version 3.

It does not cover the decompiled game code, Sega's assets, or the translation project's text and art: they belong to their
owners. So a package with `sf3pc64.exe` ships `COPYING.txt` (the GPL-3.0) and names the exact source commits of both
projects. `release.py` writes both into every setup (`SOURCE.txt` holds the commits
and which licence covers what). A public package's README says the same; the R8 package's README_R8.txt was the first
(branch `installer-r8`). A setup that builds Saturn images also has the folder `SF3PC-toolchain-source` beside it: the
complete source of its compilers (GCC, GNU binutils and the MSYS2 libraries), which must go wherever the setup goes; the
release check (`release.py --check SETUP`) fails without it (INSTALL.md, "Saturn images in the setup"). Third-party
libraries keep their own licences: SDL3
(zlib), Dear ImGui (MIT), dav1d and libchdr (BSD), Python (PSF, the installer's embedded Python above), LLVM (Apache-2.0 with LLVM exception) if a compiler
ships.

Publishers' responses to fan projects have varied between projects and over time. No outcome is predictable from
that, either way.
