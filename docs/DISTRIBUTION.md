# Distribution

Facts and trade-offs, **not legal advice**. Nothing here says what is or is not permitted.

## Decision (25 Nov 2026)

Models **A and C** are chosen; **B is dropped**. The owner's reasoning: B adds a new point of failure (a local
compile of about 456,000 lines on unusual machines) and a toolchain to the download, and distributes the same
derived material as C. A and C can both be offered: a binary release for players, and source for those who build.
The repository is private for now and may open near an open beta.

## What a running SF3PC needs

| Part | Whose | Source |
|---|---|---|
| Runtime (platform layer, renderer, SCSP model, CD and file layer, BIOS replacement, SH-2 interpreter, launcher, mod manager) | The project's own code | This repository (Apache-2.0) |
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

The fit is python.org's **Windows embeddable package** (64-bit, `python-3.x.y-embed-amd64.zip`): python.exe, the DLL,
the standard library precompiled in a zip, the extension modules, the Visual C++ runtime DLLs, and a `._pth` file that
fixes the search path and isolates it from any installed Python; no pip, no Tcl/Tk, no tests. Its size is about 11 MB
zipped and some 20-25 MB unpacked (python.org's figures for 3.12-3.14; to be measured: nothing was downloaded).
Shipped beside the installer with the pipeline's Python files (SF3Sync's tools, the project's own code) and the
builder's wording file.

Licence notes: CPython is under the PSF License Agreement (permissive; a binary redistribution keeps the licence text and
copyright notice: the package's LICENSE.txt). That file also carries the notices of the libraries the Windows build
bundles (OpenSSL: Apache-2.0; libffi, Expat, HACL*: MIT; zlib; bzip2; mpdecimal: BSD; xz and SQLite: public domain or
0BSD), which go into the release's NOTICE with it. `vcruntime140.dll` and `vcruntime140_1.dll` are Microsoft's Visual
C++ runtime, redistributable with an application under Visual Studio's redistribution terms (the PSF ships them in the
package; the program itself, built with clang for mingw, does not use them).

## The licence

The Apache-2.0 `LICENSE` covers only what the project's authors own: the runtime and tools, project-made data, and the
wholly original parts of SF3Sync. It cannot license the decompiled game code, Sega's assets, or the translation
project's text and art. A release containing the compiled game code (A) or its source (C) therefore mixes licensed
and unlicensed parts; the README and a NOTICE file should say plainly which folders and binaries the licence covers
and that the game's code and assets belong to their owners. Third-party libraries keep their own licences: SDL3
(zlib), Dear ImGui (MIT), dav1d and libchdr (BSD), Python (PSF, the installer's embedded Python above), LLVM (Apache-2.0 with LLVM exception) if a compiler
ships.

Publishers' responses to fan projects have varied between projects and over time. No outcome is predictable from
that, either way.
