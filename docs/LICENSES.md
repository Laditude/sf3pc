# Third-party licences in a release (audit of 30 Nov 2026)

Facts from local files only, **not legal advice**. Since 24 Dec 2026 SF3PC's own licence (`LICENSE`) is the GNU GPL
version 3, the SF3 Decomp project's licence too (the Apache-2.0 before; the owner's change, public commit 71f00de); since
21 Dec 2026 the program as a whole is under it: docs/DISTRIBUTION.md "The licence". The third-party parts below keep their
own licences.
Audited: the bundle `Work/sf3pc/fixB/rel/SF3PC-setup` (its `NOTICE.txt` and `MANIFEST.txt`) and the program build
`Work/sf3pc/fixB/rel/build` (`sf3pc64.exe`, `SDL3.dll`). Method: `llvm-objdump -p` (imports), string and version scans of the
binaries, the licence files in `Toolchain/` and the Python package's own `LICENSE.txt`. No downloads.

"In NOTICE" is what `NOTICE.txt` held **before** this change (Python's `LICENSE.txt` plus Expat). `bundle.py build --notice
TITLE=FILE` (new; `release.py` passes the four files marked *added*) now appends the rest.

## The program (`sf3pc64.exe`, `SDL3.dll`)

`sf3pc64.exe` imports only `SDL3.dll`, the Windows system DLLs (KERNEL32, USER32, ... ) and the Universal CRT forwarders
`api-ms-win-crt-*` (part of Windows 10+; not shipped). It imports no libc++, libunwind, winpthreads or VC runtime DLL: the link
is `-static` (p0/targets.py `link_flags`), so those are inside the exe.

`sf3pc-launcher.exe` (the bundle's window start with no console, since 10 Dec 2026; INSTALL.md "The launcher exe") is the
project's own C, built by `bundle.py` with the same llvm-mingw, `-static`: it imports only KERNEL32, USER32 and the
`api-ms-win-crt-*` forwarders, and holds the MinGW-w64 CRT's startup code and one compiler-rt builtin (`___chkstk_ms`), no
libc++ or libunwind. Both are covered by the MinGW-w64 and LLVM rows below, whose NOTICE titles name it. (The rows' texts
reach NOTICE.txt only since that day: release.py had the list but did not pass it to `bundle.py --notice`, so earlier release
bundles carry Python's file and Expat's only.)

| Component | Version | Licence | Notice needed in a binary? | In NOTICE |
|---|---|---|---|---|
| SDL3 (`SDL3.dll`, the project's mingw build) | 3.4.20 | zlib | No (the zlib licence asks only that source copies keep the notice); included as a courtesy | added |
| libgcc and the MinGW-w64 runtime inside `SDL3.dll` (strings: `GCC: (GNU) 13-win32`, `Mingw-w64 runtime failure`) | GCC 13 | GPLv3 with the Runtime Library Exception (libgcc); MinGW-w64 licence below | libgcc: no (exception). mingw-w64: yes, see next row | covered by the mingw-w64 row |
| MinGW-w64 CRT, statically linked into `sf3pc64.exe` (strings `mingw-w64-crt`, `Mingw-w64 runtime failure`) | llvm-mingw 20261117 | BSD-style overall licence, plus ISC/BSD parts (getopt, NetBSD), public-domain parts | **Yes**: the toolchain's `COPYING.MinGW-w64-runtime.txt` says its notices must be included when distributing the code in binary form | added (that file, whole) |
| libc++ and libc++abi (`libc++abi:` and `std::__1` strings), libunwind (`libunwind: _GCC_specific_handler`), compiler-rt builtins, all static in `sf3pc64.exe` | LLVM 23.1.6 (clang 23.1.6 stamp) | Apache-2.0 with LLVM exceptions | No for this use: the LLVM exception lets code embedded in object form be redistributed without Apache sections 4(a), 4(b), 4(d). Included as a courtesy and because the toolchain's own `LICENSE.TXT` also lists the legacy NCSA text | added (the toolchain's `LICENSE.TXT`, whole) |
| winpthreads | n/a | MIT-style | Not linked: no `pthread_`/`winpthread` string or import in the exe | not needed |
| DXC (DirectX Shader Compiler 1.9.2609) | 1.9.2609 | LLVM NCSA, MIT, Microsoft licence terms (files in `Toolchain/dxc-1.9.2609`) | Not shipped: only its output, DXIL bytecode of the project's own shaders (`sh_*_dxil` arrays), is in the exe; no `dxcompiler.dll`/`dxil.dll`. No DXC code is in the program | not needed |
| Dear ImGui, dav1d, libchdr (named in DISTRIBUTION.md as possible) | n/a | MIT, BSD | Not in the program today (no strings); add their notices when they are | not needed yet |
| Beetle / libretro cores | n/a | n/a | Reference only, not linked | not needed |

## The installer bundle (`SF3PC-setup`)

| Component (files) | Version (measured) | Licence | Notice needed? | In NOTICE |
|---|---|---|---|---|
| CPython (`python.exe`, `pythonw.exe`, `python314.dll`, `python3.dll`, `python314.zip`, the `.pyd` files) | 3.14.2 embeddable | PSF Licence 2 (with the CNRI, BeOpen, CWI history) | Yes: the licence text and copyright notice | yes (`LICENSE.txt`, the package's own) |
| Microsoft Visual C++ runtime (`vcruntime140.dll`, `vcruntime140_1.dll`, `python.cat`) | as in the package | Microsoft distributable code, with the package's "Additional Conditions" | Conditions apply (no changed notices, no Microsoft trademarks, Microsoft platforms only) | yes (same file) |
| OpenSSL (`libcrypto-3.dll`, `libssl-3.dll`, `_hashlib.pyd`, `_ssl.pyd`) | 3.0.18 | Apache-2.0 | Yes: the licence text | yes (Apache-2.0 section of the same file) |
| libffi (`libffi-8.dll`, `_ctypes.pyd`) | 3.4.x | MIT-style | Yes | yes |
| bzip2 (`_bz2.pyd`) | 1.0.8 | bzip2 licence | Yes | yes |
| Zstandard (`_zstd.pyd`) | 1.5.7 | BSD (it is dual BSD / GPLv2; BSD taken) | Yes | yes |
| Expat (`pyexpat.pyd`, used by `_elementtree`) | 2.7.3 | MIT | Yes | yes (appended by `--expat`, CPython's `Modules/expat/COPYING`) |
| zlib-ng in `python314.dll` (zlib-compatible 1.3.1 string) | 1.3.1-compatible | zlib licence | No for a binary (source copies keep the notice); courtesy copy | added (zlib's licence text from `Toolchain/sh-gcc-14.2.0/msys2/usr/share/licenses/zlib/LICENSE`) |
| liblzma/xz (`_lzma.pyd`) | not stamped | Public domain (0BSD for newer xz) | No | not needed |
| HACL* hash code in `python314.dll` (3.14's hashlib) | not stamped | Apache-2.0 / MIT | Yes if present: see open items | the Apache-2.0 text is in the file; HACL*'s own copyright line is not |
| Standard library inside `python314.zip` (xml, ssl, ...) | 3.14.2 | PSF | Covered by the Python row | yes |
| SQLite, `_decimal`/libmpdec, Tcl/Tk | n/a | public domain, BSD, BSD-style | Not in the bundle (the trace left them out; `MANIFEST.txt` has no such file) | their text is in the Python `LICENSE.txt` anyway |
| Installer web assets: `installer/gui/static` (index.html, app.js, setup.css) and the builder's `css/builder.css`, `img/icon.svg`, `js/dom.js`, `js/wording.js` (SF3Sync's tree, served as `/static/`) | n/a | The project's own code and art | No third-party font, script, image or `url(...)`/`@font-face`; the page makes no external request (checked in the files) | not needed |
| `sf3sync_src` (the shared pipeline and layout records), `installer/*.py`, `known_discs.json`, `units_table.json` | n/a | The project's own | No (the layout records and any game-derived data are the Sega-material question of DISTRIBUTION.md, not a third-party licence) | not needed |

### For Saturn images (22 Dec 2026, branch `sat-images`; INSTALL.md "Saturn images in the setup")

| Component (files) | Version | Licence | In NOTICE |
|---|---|---|---|
| numpy (`python\site-packages\numpy`, `numpy.libs`: OpenBLAS with LAPACK and the GCC runtime) | 2.4.1 | BSD-3-Clause and the licences its `LICENSE.txt` lists (0BSD, MIT, Zlib, CC0-1.0; OpenBLAS BSD-3-Clause, LAPACK BSD-3-Clause-Open-MPI, the GCC runtime GPL-3.0-or-later with the GCC Runtime Library Exception 3.1) | yes (`--notice`: the dist-info's `licenses\LICENSE.txt`; the other files of that folder ship with it) |
| `saturn_toolchain\` (GCC 14.2.0 and binutils 2.43 for SH-2 and 68000, the MinGW-w64 runtime DLLs) | as in SF3 Decomp's `tools/saturn_toolchain.json` | GPL-3.0 (the programs), LGPL (GMP, MPFR, MPC, libiconv), the GCC Runtime Library Exception, zlib, zstd, isl, winpthreads | yes (22 Dec 2026: a section with the file table and every text besides the GPL; the source: `SF3PC-toolchain-source` beside the setup) |

## Still open

1. **Licence texts not found locally** (none were downloaded):
   - **zlib-ng's own copyright lines.** The zlib text added is zlib's (Gailly and Adler, from the msys2 zlib package); zlib-ng
     adds holders and a changed licence file of the same terms. Not needed for a binary; to be exact, take the file from
     the CPython v3.14.2 source or zlib-ng.
   - **HACL\*'s licence text and copyright** (hashlib code in `python314.dll`). Python's `LICENSE.txt` does not list it and no copy
     is local. If a lawyer wants it: CPython `Modules/_hacl/` in the 3.14.2 source.
   - **SDL3.dll's HIDAPI code** (strings `hidapi device`): SDL's licence folder holds only SDL's text, so which of HIDAPI's
     licence options SDL used is not shown locally. SDL3.dll is the SDL project's own build; check upstream if needed.
   - **libgcc's Runtime Library Exception** is local (`Toolchain/sh-gcc-14.2.0/msys2/usr/share/licenses/gcc-libs/RUNTIME.LIBRARY.EXCEPTION`)
     but no notice is needed for it, so it is not appended.
2. `NOTICE.txt` is now Python's `LICENSE.txt` plus an index and the sections above; docs/DISTRIBUTION.md said "unchanged" (the
   Expat section already broke that).
3. A release's `NOTICE.txt` must be checked again when the program gains Dear ImGui, dav1d, libchdr, or any shipped DXC file.
4. **Closed (22 Dec 2026): the toolchain's corresponding source.** The owner allowed the nine MSYS2 source downloads; the lead
   chose to ship them in a folder beside the setup (`SF3PC-toolchain-source`, with the GNU archives, the build record,
   README.txt and SHA256SUMS.txt), and their notices in NOTICE.txt (INSTALL.md, "Saturn images in the setup").
4. The SF3PC licence itself: the GNU GPL version 3 since 24 Dec 2026 (the Apache-2.0 before). A setup carries COPYING.txt
   (the GPL-3.0: both projects' own work and sf3pc64.exe as a whole; since 21 Dec 2026) and SOURCE.txt (the source commits,
   and the notice that the game's code and assets are not covered): release.py licence_files. R8's setup and the owner's
   local R9 setup (SF3PC-setup-a899c294-97b2bc0) also had the Apache-2.0 LICENSE.txt; the public R9 package (SF3PC-R9.zip)
   has only COPYING.txt.
