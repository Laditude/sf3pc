# Native PC version: plan

> Moved from the SF3Sync repository on 25 Nov 2026 (written there on 22 Nov). Code paths are as in this repository (`p0/`);
> `decomp/`, `docs/` and `tools/` named below are SF3Sync's. Current design: [ARCHITECTURE.md](ARCHITECTURE.md).

**Status (26 Nov 2026, later):** the 64-bit program boots headless from the player's disc through the opening movie to
the title screen and round the attract loop (logos, movie, title again), with the slave SH-2, the CD block and GFS's
own C; its game-logic memory is Beetle's from the start-up's random rolls on, section 11.

**Status (26 Nov 2026):** all 667 game C files compile with `PLATFORM_PC` and link into the 64-bit program, which still
boots to P0's first frame with the same checks, section 10.

**Status (25 Nov 2026):** the 64-bit spike (M3) reached the same first frame as P0, section 9.

**Status (22 Nov 2026):** phase P0 (the spike) done, section 8: the boot runs on PC to its first frame with its RAM
equal to the emulator's apart from the slave CPU's work (SGL's hand-written command dispatcher, no C yet); route A
holds. It follows the user's PC route of 12 Nov 2026 (`STRUCTURE.md` §9):

- **The faithful native version comes first.**
  - The decomp's C is compiled for PC. The Saturn's memory is modelled as it is, and a thin platform layer of our own
    sits underneath (SDL for the window, input and audio).
  - An OpenGL renderer draws what the game sends to VDP1/VDP2.
  - It is tested against the emulator with the same lockstep comparison.
- **Enhanced on PC comes later.** Godot is the presentation layer, with the C as a native module and the decoded glTF
  models. The game logic is never rewritten.

Open questions for the user are in section 7, and also in the open-questions sheet.

---

## 1. What we already have (the things that make this feasible)

| Piece | State | Why it matters for PC |
|---|---|---|
| Engine game code | All modules in C (X001-X049; `ORIG()` functions: 11,252 across the S3 modules and the per-disc C), complete since 2 Nov | It compiles for any CPU. The logic is already tested equal to the original's |
| Scene code | Every scene file of S1, S2, S3 and the PD in C (`scene_pipe`, S3 12,933 functions) | The same: the story runs from C |
| 1ST and its libraries | Game code (152) in C; Sega's libraries decompiled 9-10 Nov: SGL (234), the file system (about 280), CD/system (25), the SH-2 sound library (46); still to confirm: whether every SGL hand-written block has C | These are what the platform layer replaces or sits under |
| Movie and voice players | X009 / X049 (Cinepak) and X039 (PCM) in C | The Cinepak decoder runs natively as it is; only its output goes to the renderer |
| 68000 sound driver | `decomp/drv68k` in C; driver builds byte-identical | The music and effects logic runs natively; it needs an SCSP synthesiser under it |
| Effects | EFFECT.BIN: 5,587 of 5,710 functions in C (the other 123: GCC's soft float and a copy of SGL's Gouraud extension) | Host float replaces the soft float; the Gouraud copy maps to SGL's C |
| Test tooling | Beetle tracing core, sh2emu, funcdiff, lockstep, 1,700+ saved states, scripted play | The native build can be compared against the emulator frame by frame, as every module was |
| Data formats | Maps, models (glTF round trip), sprites, text banks, tables, TON/SEQ decoded (`DATA_FORMATS.md`) | Needed for Enhanced (Godot) and for tools; the faithful version can read the disc files as they are |
| Builder | Builds every edition from the player's discs with switches | It can gain a "PC" platform target that uses the same selections |

## 2. The hard problems, and the recommended answer to each

### 2.1 Memory and byte order (the core problem)

The C assumes the Saturn's memory map and byte order:
- 21,427 casts to fixed addresses (`*(u32 *)0x0606xxxx`);
- pointers stored in game data as 32-bit Saturn addresses;
- every table, map and text file read from the disc in big-endian.

The access macros (`MEM8/16/32`) cover only part of it, so modelling memory "behind the macros" alone would mean
rewriting tens of thousands of sites.

**Recommended route: (A) the Saturn's memory at its own addresses, kept big-endian.**
- **A 32-bit build.** Map the Saturn's address ranges at the same addresses in the process: work RAM-H at
  0x06000000, work RAM-L at 0x00200000, the cache-through mirrors at 0x2xxxxxxx as second views of the same pages,
  plus VRAM and the registers. Pointers in the game's data then point where they always did.
- **A compiler pass.** It byte-swaps every 16- and 32-bit load and store in game code (a small clang/LLVM pass), so
  memory holds exactly the Saturn's byte order and disc data loads unchanged.
- **The platform layer** reads that memory through explicit big-endian accessors.
- **Hardware registers:** written registers that must act at once (SCU DMA, the DSP start, SMPC commands) are caught
  by write traps on those pages. VDP state is read once per frame.
- **No game C changes.** One tool (the pass) and one memory map do the job.
- **Costs:**
  - A 32-bit Windows/Linux build: fine on Windows and Linux; macOS has no 32-bit.
  - The pass has to be maintained.
  - Unaligned or odd accesses need checking.

**Fallback: (B) our own SH-2 → C recompiler**, applied to our own SH-2 builds of the C. Each instruction becomes C
with the memory model built in (endianness per access); it is 64-bit-capable and works on any OS. sh2emu.py already
holds the instruction semantics. sfiii-native shows the method (methods only). The cost is that the shipped code is
generated, not the readable C, though the C stays the source.

**Prove the choice first** (phase P0) on 1ST plus two modules before committing.

### 2.2 Overlays and calls by address

Modules and scene files load over each other at fixed addresses. Code calls them by number:
- `CALLF` 3,690 sites;
- `FN1ST` 1,686;
- `FN` 1,483;
- function pointers held in data tables.

**Answer.** Link every module and scene file into the program, and keep loading each file's bytes into its memory
range as now, so its data tables are where the code expects them. A call by address goes through a dispatch table
generated from the `ORIG()`/`FN()` marks and `MODULES.md`'s load map, keyed by address and by which file is loaded
there now. The relink tools (`relink_modules.py`, `link_game.py`) already know every function's file and address.

### 2.3 The hardware layer

| Saturn part | What the game uses | PC replacement | Size |
|---|---|---|---|
| VDP1 | Command tables: sprites, distorted sprites, polygons, Gouraud, mesh, colour modes | OpenGL renderer drawing the command list each frame (first at the Saturn's resolution, then scaled) | Large |
| VDP2 | Scroll planes NBG0-3, the rotation plane (the battle floor), colour calculation, priorities, windows, line scroll | Part of the same renderer | Large |
| Slave SH-2 | SGL's per-frame draw jobs (`ENGINE_NOTES.md`: the master builds jobs, the slave runs them) | Run the jobs on the main thread (or a worker) at the same point in the frame | Small |
| SCU DSP | Three programs: WaveMania (17), TexMan (34), TransMix (51) | Rewrite each program's effect in C (their parameters are already decoded), or a small DSP interpreter | Medium |
| SCU DMA, interrupts | Transfers, V-blank / H-blank, timers | Memory copies, and a frame scheduler that runs the game's interrupt handlers at the right points | Medium |
| SCSP (sound) | The 68000 driver plays TON/SEQ, effects, voices; SCSP DSP effects | drv68k's C natively plus an SCSP synthesiser (slots, envelopes, LFO, PCM, the effect DSP) written from Sega's manuals | Large |
| CD block / GFS | File reads, streaming (movies, voices) | A file layer over the player's disc image or the extracted files, under GFS's C or replacing CDC | Small-medium |
| SMPC | Pad input, reset | SDL input (pads and keyboard, remappable) | Small |
| Backup RAM, BIOS calls | Saves; the BIOS's documented calls | Save files; the calls implemented (`STRUCTURE.md` §2 lists them) | Small |

## 3. Phases (each with a test that ends it)

| Phase | Work | Done when |
|---|---|---|
| **P0 Spike** | The memory route on 1ST + X001 + X002: the 32-bit build, the address map, the byte-order pass, the dispatch table for those files, the CD file layer; a minimal VDP2 view | The boot code runs to its first frame on PC, its RAM equal to the emulator's at the same point. **Decide route A or B here** |
| **P1 Title** | VDP1/VDP2 renderer basics, the frame loop and interrupts, the pad, the DSP programs as C, the slave jobs | Boot to the title screen and the file menu; frame-by-frame RAM matches the emulator's (lockstep's equivalence rule) |
| **P2 Field** | The field modules, map rendering (polygons, Gouraud), text windows and fonts, the sound driver plus the SCSP synthesiser | Walk an S3 town, talk to people, hear the music; lockstep on the town states (11, 13, 22) |
| **P3 Battle** | Battle modules, combat scenes (X014: 3D models, the rotation floor), the effect blocks | Play the test battles (`TEST_BATTLES.csv`) AI-led with the same results as the emulator |
| **P4 Movies, voices, saves** | Cinepak output, voice streaming, save files | The opening and ending play; a save made on PC loads, and the save format is interchangeable with the disc's |
| **P5 Whole game** | All four scenarios through the scenario layer; the long lockstep runs | The story run (`story_run.py`) and the full test sets pass on PC as on the emulator |
| **P6 Packaging** | The builder's "PC" target: the installer reads the player's discs (nothing from Sega ships), settings (resolution, scale, controls), Windows first | A player builds and runs it from their own discs |
| **P7 Enhanced on PC** | Godot presentation layer, glTF models, widescreen, higher resolution, modern controls (the user's 12 Nov plan) | Later; its own plan |

## 4. What would speed this up

- **Tools to build first:**
  - the dispatch-table generator (from the existing marks);
  - the byte-order pass;
  - a frame-diff tool that compares native RAM and VRAM with the emulator's every frame (lockstep's comparison,
    pointed at a PC process);
  - a renderer check against Beetle's framebuffer (pixel diff per frame).
- **References:** Sega's VDP1, VDP2, SCU and SCSP user manuals (the three verified sites; `external-sources`).
  Emulator behaviour (Mednafen/Beetle, Kronos) as references only, methods not code.
- **Libraries (if allowed, section 7):** SDL3 (window, input, audio, threads), OpenGL via a loader, clang/LLVM for
  the pass. These are standard platform libraries, not game code.
- **Reuse from the Saturn side:**
  - the builder's switches apply unchanged, so the PC build carries the same fixes, QoL and mods;
  - the decoded formats feed Enhanced.
- **Order of work:** finish the Saturn-side items that change the C's shape first (the Extensions' RAM blocks, the
  scenario layer), so the PC dispatch and memory maps are generated once from a settled layout.

## 5. Risks and unknowns

- **Route A:** the byte-order pass must catch every multi-byte access, including memcpy of mixed structures.
  Struct-level copies are byte copies and stay correct; only typed accesses swap. P0 shows how much breaks.
- **32-bit only for route A:** macOS would need route B.
- **The SCSP synthesiser** is the largest single piece of new code. A faithful sound needs its effect DSP too.
- **Timing:** the game counts frames and V-blanks. The native build must keep "equivalent, not frame-identical"
  behaviour, as the Saturn builds do (lockstep's rule), and avoid running faster.
- **Code we haven't confirmed in C:** any SGL hand-written block, the BIOS paths the game uses, and the two binary
  pieces in EFFECT.BIN. An inventory is P0's first job.
- **Legal:** as for the disc builds: only our code ships, and the player's discs supply every asset (`STRUCTURE.md` §7a).

## 6. Rough size

- **P0:** one focused job.
- **P1-P2:** the renderer basics, the synthesiser and the frame loop, several jobs each.
- **P3-P5:** mostly the renderer's remaining features and lockstep debugging.
- **P6:** builder work.

The renderer and the synthesiser are the two big blocks. The rest is mechanical, given the C and the test tooling.

## 7. Questions for the user

All answered (20 and 22 Nov 2026): `docs/DECISIONS.md`, "Platforms". In short: Windows first, macOS later by route B;
SDL3, a software renderer for the faithful build then SDL3's GPU API for the Graphics section's upscaling, clang/LLVM;
route A; the PC-only parts (platform layer, renderer, synthesiser, dispatch) in C++, the game's C stays C; the SCSP
synthesiser staged (slots, then the effect DSP); the spike after the 23 Nov budget reset.

1. **Platforms:** Windows first, then Linux? macOS too? macOS rules out route A's 32-bit build.
2. **Libraries:** may the PC version use SDL3, OpenGL and clang/LLVM (standard platform libraries, not game code)?
3. **Route:** A (the C compiled for PC, memory kept as the Saturn's, one compiler pass) as recommended, with B (our own
   SH-2 recompiler on our builds) only if P0 shows A doesn't hold?
4. **Faithful build's picture:** the Saturn's own resolution scaled up (pixel-exact) first, with higher internal
   resolution and widescreen left to Enhanced? Or internal upscaling in the faithful build too?
5. **Sound:** a faithful SCSP synthesiser (sounds like the Saturn, the larger job), or a higher-level SEQ/TON player
   first?
6. **When:** start P0 now alongside the Saturn work, or after the Synchronology / Standalone work settles? This also
   depends on the weekly budget.

---

## 8. P0: the spike (22 Nov 2026)

1ST, X001 and X002's C compiled for a 32-bit Windows program, on the Saturn's memory map, from the player's disc.
Code in `p0/` (the platform layer in C++, `p0/src`; the build and the tools in Python, `p0/build.py`, `p0/tools`);
build output in `Work/pc_build` (`sf3pc.exe`), test output in `Work/pc_p0`.

### 8.1 Where P0 stands

| Item | State |
|---|---|
| 32-bit build, address map | Done: `p0/src/memmap.cpp` (8.2) |
| Byte order | Done by (a), as a rewrite of clang's textual IR (`p0/tools/ir_be.py`); (b) measured (8.3) |
| Calls by address | Done: dispatch tables from the `ORIG()` marks, the modules' export entries followed (8.4) |
| CD file layer | Done for P0: GFS replaced at 1ST's calls (8.5) |
| Frame loop, VDP2 view | Done: the clock and interrupts (`p0/src/sched.cpp`); a VRAM / colour RAM picture and dump per frame (8.6) |
| Boot to the first frame, RAM against the emulator | Done: the same calls in the same order; RAM equal apart from the slave CPU's work and 11 bytes the BIOS left (8.7) |
| Inventory (what isn't C) | Done (8.8) |
| Route A or B | A (8.9) |
| Beyond the first frame | The boot runs on to frame 6-7 and stops in SGL's V-blank-out handler, waiting for an SCU DMA the slave's work sets up (8.10: next steps) |

Commands (from the repository; S3.cue is the original Scenario 3 disc's `.cue`):

```
python -I p0/build.py                                                  # Work/pc_build/sf3pc.exe
python -I p0/tools/boot_trace.py S3.cue Work/pc_p0/boot_trace_jp.json --frames 3000 --after 60
python -I p0/tools/beetle_point.py S3.cue Work/pc_p0/jp_entry --entry
python -I p0/tools/beetle_point.py S3.cue Work/pc_p0/jp_synch1 --at 0x0600E722 --nth 1 --who
Work/pc_build/sf3pc.exe S3.cue --stop 0600E722:1 --dump Work/pc_p0/pc_synch1 --trace Work/pc_p0/pc_trace.bin
python -I p0/tools/tracecmp.py Work/pc_p0/boot_trace_jp.json Work/pc_p0/pc_trace.bin
python -I p0/tools/ramcmp.py Work/pc_p0/jp_synch1 Work/pc_p0/pc_synch1 --who --entry Work/pc_p0/jp_entry
Work/pc_build/sf3pc.exe S3.cue --frames 6 --vdp2 Work/pc_p0/vdp2       # frame_NNNN.bmp / .vdp2 per frame
python -I p0/tools/be_rewrite.py Work/pc_p0/be_rewrite decomp/s3/1st.c decomp/s3/1st_*.c decomp/s3/x001.c decomp/s3/x002.c --check
```

### 8.2 The address map on Windows

- **The program.** i686 (clang 23 / lld from llvm-mingw), large-address-aware, its image at 0x10000000 with no
  relocation (`--image-base`, `--disable-dynamicbase`): outside every Saturn range. Stack and first-heap reserves are
  64 KB in the header (`--stack`, `--heap`), so the loader's early allocations stay low.
- **The RAMs.** Each is one page-file section (`CreateFileMappingW`) mapped twice with `MapViewOfFileEx` at fixed
  addresses: the cached address and the cache-through mirror (0x2xxxxxxx) are two views of the same pages. Work
  RAM-H 0x06000000 / 0x26000000, sound RAM 0x05A00000 / 0x25A00000, VDP1 VRAM and frame buffer 0x05C00000 /
  0x25C00000, VDP2 VRAM 0x05E00000 / 0x25E00000, 1 MB each.
- **Work RAM-L's cached address is the system's.** Under WOW64 the kernel reserves 1-2 MB from 0x00200000 when it
  makes the process (the size varies run to run), before any of the program's code runs. Measured: it is there in a
  process created suspended, and it can't be released from outside, so starting the program again with the range
  reserved first doesn't help. RAM-L is therefore mapped at 0x20200000 only and `pc_memmap` (below) sends 0x002xxxxx
  there: every access of the game's C goes through the accessors, which add the MB's offset, so the game sees one RAM
  at both addresses.
- **The PC stack, the overlay blocks and the split record (memguard).** The PC stack is 16 MB (0x0F000000-0x0FFFFFFF; was 1 MB). Its lowest 64 KB are an inaccessible guard page range (`VirtualProtect` PAGE_NOACCESS; `mprotect` off Windows), so an overflow faults at once with `PC STACK OVERFLOW` printed by a vectored handler, and nothing is checked per call. At exit the run prints `pc stack: N KB used of M KB` (the stack starts zeroed; the lowest touched word is found): measured 2-3 KB used of 16,320 KB in the three play checks. An overlay data block is mapped at its real size from the install's BLOCK line (rounded up to 64 KB; the address table works in 1 MB steps), and the loader stops if it outgrows its room before the next block or the split record at 0x1CF00000. `units.py` gives each block its room (`BLOCK_ROOM_MB`, 1 MB by default) and fails the build if the blocks would reach 0x1CF00000. The split record keeps 512 KB (`SPLIT_TMP_ADDR` is 0x1CF80000; the build checks the record's size against 0x80000).
- **The registers.** CD block, SCSP, VDP1, VDP2 with colour RAM and the SCU, and the SMPC / backup RAM (0x20100000)
  get a section too: their values live there in the Saturn's byte order (the VDP2 view reads them), but their MBs
  are marked in `pc_memmap`, so accesses go to `p0/src/io.cpp`. The signal areas (0x21000000 MINIT / SINIT), the
  cartridge (0x22000000-0x24FFFFFF) and the cache purge areas (0x40200000, 0x46000000, 0x60000000) are reserved only
  (nothing of the host can land there) and marked. The on-chip registers (0xFFFFFE00-) can't be mapped in a Windows
  process: marked, kept by io.cpp. `sf3pc --layout` prints the process's layout.
- **`pc_memmap`**: one word per MB of address: the offset to the host address (0 for everything at its own address),
  bit 0 set for registers. The accessors' check is a table load, an add and a branch.

### 8.3 Byte order: the two ways, measured

**(a) The byte-swapping pass, without the LLVM development libraries.** clang writes each module's unoptimised IR as
text (`-O2 -Xclang -disable-llvm-passes`, `-fno-strict-aliasing -fwrapv` as the Saturn build); `p0/tools/ir_be.py`
rewrites it; clang optimises and compiles the result (`clang -O2 -c FILE.ll`: clang takes IR directly). So no C++ pass
plugin and no download: **the LLVM development libraries are not needed.** The rewrite turns every i8/i16/i32/i64/ptr
load and store of the game's C into an inline helper (`pc_ld.T` / `pc_st.T`): the address's MB looked up in
`pc_memmap`, then a byte-swapped access (llvm.bswap: x86 `bswap`), or a call into io.cpp for a register. A stack slot
the function never lets out (used only as the address of its own loads and stores) stays native. The optimiser
folds the swaps of values that only pass through.

| Module | Accesses rewritten: loads / stores (of which volatile) | Native stack slots | Calls by address | Probes | Loop ticks |
|---|---|---|---|---|---|
| 1ST (with SGL, GFS, CDC, the sound and system libraries) | 2,888 / 2,788 (1,168 / 1,556): 5,676 | 2,937 | 813 | 748 | 313 |
| X001 | 20 / 13: 33 | 5 | 99 | 2 | 7 |
| X002 | 372 / 181: 553 | 368 | 183 | 88 | 45 |

Nothing in the game's C needed changing: one text change in the build's copy (the SH register name "pr" in the
clobber list of 1ST's DSP-interrupt wrapper, which clang refuses), and the platform's prelude (`p0/src/prelude.h`)
gives GBR (`__builtin_thread_pointer`) a platform variable. The rewrite also turns `stc sr` / `ldc sr` into the
platform's status register and the wrapper's `.long _name` call into the call (36 sites). These modules have no global
variables (their data is the disc file's, at its address), so no initialiser needed swapping.

**(b) Our own source rewrite** (`p0/tools/be_rewrite.py`, a pattern tool: MEM8/16/32, `*(T *)X`, `((T *)X)[i]` and
every macro whose body is one of them get accessor macros, `LD(T, a)` / `ST(T, a, v)`, which compile to the same C on
the Saturn), on 1ST (all 15 files), X001 and X002:
- **Converted:** 3,172 sites (1,673 loads, 1,493 stores, 6 updates), through 235 macros given an address form.
- **Not converted by rule:** 52 (34 stores inside a larger expression, 10 updates whose address has side effects,
  3 increments, 5 address-of left as they are).
- **Not seen at all:** every access through a typed pointer variable (`u16 *p; *p`, `p[i]`, `q->f`): about 3,000 of
  the 6,262 the IR counts, half. A source tool needs the C's types for those (clang's AST, `-ast-dump=json`, is there
  without a download), and would then rewrite the same set the IR pass does, but in the C itself: some 6,000 lines.
- **Saturn identity** (each file compiled for the Saturn with hybrid.py's flags, before and after, `objdump -d -r`
  compared): X001 byte-identical (once the MEM macros' `volatile` is kept in the accessor's type); 1ST and X002 don't
  compile after the rewrite: two constructs the pattern tool mis-parses (a cast with `->` in 1st_fs3.c, an indexed
  cast of a computed address in x002.c). A clang-AST tool would fix the parsing, not the typed-pointer gap.

**Recommendation: (a), as the IR rewrite.** It sees every access (the compiler's own types), changes no game C, keeps
the Saturn build untouched by construction (nothing in `decomp/` changes), needs no LLVM libraries, and is the one
that ran the boot. Its cost: a tool of about 250 lines that depends on clang's textual IR, which changes slowly between
LLVM versions (keep the toolchain pinned; the tool stops on anything it doesn't know: unknown inline assembly, other
load or store types). (b) would touch half the C's lines and still need a type-aware tool.

### 8.4 Calls by address

`ir_be.py` writes each module's table into its IR (`@pc_disp_1st`: 748 entries, X001 2, X002 88, from the `ORIG()`
sections) and turns every call through a pointer (CALLF, FN1ST, function words in tables, the BIOS's routine pointers:
1,095 sites) into `pc_fn(address)` and a call of what it returns. `p0/src/dispatch.cpp`: platform functions registered
by address come first (the BIOS, GFS, 1ST's hand-written helpers), then the modules whose file is resident at the
address (1ST always; X001 at 0x060F6000 and X002 at 0x0602A000 while the first 32 bytes there equal the disc file's,
the residency rule of the emulator tools), then a module's export entry (`mov.l @(4,pc),r0; jmp @r0; nop; nop;
.long target`) is followed. An unknown address stops the run with the calls that led there. FN() numbers stay Saturn
addresses in data, as on the Saturn.

### 8.5 The CD file layer

`p0/src/cdfile.cpp` reads the player's image as it is (a `.cue`'s first track, MODE1/2352 or /2048, or a `.bin` /
`.iso`); ISO 9660's root directory gives the files and their ids (the directory order with "." and ".." as 0 and 1:
1ST.BIN 2, X001.BIN 0x1C4, as GFS numbers them). The program does the BIOS's part (IP.BIN to 0x06002000, 1ST.BIN to
0x06004000) and 1ST's entry (SR 0xF0, GBR 0x060FFC00, the cache byte, 0x0600402C), then calls main 0x0601019C.

For P0, GFS is replaced at the 13 calls 1ST's loader makes (open, close, seek, sizes, read length, the read, its
state, stop, settings, the server calls): a read copies the bytes straight to their address. So GFS's and CDC's own C
don't run on PC, and their work areas differ from the emulator's after `s1st_cd_init` (frame 703 in the emulator,
after the first frame). The faithful alternative, if lockstep wants GFS's areas equal: an emulated CD block under
CDC's command words (`cd_command`: four command words, four response words, HIRQ; the data port), GFS's C running.

### 8.6 The frame loop and the VDP2 view

The game's C runs on the main thread; time is counted, not measured (`p0/src/sched.cpp`): each function entry 24
cycles, each memory access 4, each register access 8, each loop back edge 4 (`ir_be.py` puts a tick on every back
edge). The display's lines (263, V-blank from line 224), the SCU's V-blank-in/out, H-blank and timer bits, the
free-running timer and the DMA end interrupts follow from the count. An interrupt is delivered at the next function
entry, loop tick, register access or status-register write that the SCU mask and the CPU level allow, as a nested
call of the handler the vector table holds (1ST's hand-written interrupt stubs: the handler registered for the
vector, at level 15). So a loop waiting for an interrupt's work ends, and a run is deterministic.

`--vdp2 DIR` writes, at each V-blank-in, `frame_NNNN.bmp` (colour RAM's 2,048 entries as swatches, then VDP2 VRAM's
first 256 KB as 4-bit cells in palette 0) and `frame_NNNN.vdp2` (VRAM 512 KB, colour RAM 4 KB, the registers). An SDL
window was optional for P0 and isn't made.

### 8.7 The first frame against the emulator

**The point:** the boot's first frame synch (SGL 0x0600E722), the first time the boot waits for a frame. In the
emulator (`beetle_point.py`): from power-on, once 1ST's entry has run (frame 670), a trap is written over the synch's
first instructions (`stc sr,r0; or #0xF0,r0; ldc r0,sr; bra .; nop`): the master CPU masks its interrupts and stops
on entry (frame 686); work RAM is then still (checked over the next frame: 0 bytes moved). On PC, `--stop
0600E722:1` dumps work RAM at the probe of the same function's first entry.

**The calls** (`tracecmp.py`; the emulator's trace has every C function of 1ST watched with the tracing core's
capture): from main to the synch the emulator makes 88 calls and the PC the same 88, in the same order (main, the
clears, the hardware set-up, SGL's system set-up with its SMPC commands, the slave's start, VDP2's set-up and DMA,
fonts, colour RAM, sgl_init, the screen set-up, the level lowered, the V-blank-in handler and its port poll, the
V-blank synch, the frame synch). On PC the V-blank-out handler also comes before the synch (6 more calls): in the
emulator it doesn't, though the boot ran masked for 16 frames; what clears or holds it there isn't known yet. (Latching
it only with the display on matched this point but stopped every later frame synch, so it is latched always.) Its
work is in SGL's area, which the rule leaves out.

**The RAM** (`ramcmp.py`, lockstep's rule: the logic ranges identical; whole RAM apart from the stacks and SGL's area
above the master stack):

| | Bytes |
|---|---|
| Game-logic ranges (unit records, game state, event flags) | 0 differ |
| Outside the excluded areas, unexplained | **0** |
| Written by the emulator's slave CPU (the tracing core's write log, `--who`) | 9,963: 0x060CC000-0x060D0E97 and 0x060ED628-0x060EE227 (SGL's slave tables), the slave's mailbox 0x06010010 and words at 0x0601583C, 0x06015BB8 |
| The BIOS's and IP.BIN's leftovers (unchanged in the emulator since 1ST's entry) | 11 (0x06002D7C-0x06002D86) |
| Excluded by the rule | 2,336: the BIOS's work area and vector table (the platform's on PC), the master stack (the host's stack on PC), SGL's area (one free-running-timer stamp, +0xB6: timing) |

**Verdict: equal apart from the slave CPU's work and 11 bytes the BIOS left.** The slave's writes are SGL's command
dispatcher (8.8), which runs on the slave from the first screen set-up on and has no C yet.

### 8.8 Inventory: what isn't C (P0's first job, §5)

From `tools/decomp/classify_check.py`'s notes, 1ST's C and the boot's own calls:

| Range | What | For PC |
|---|---|---|
| 0x060157E4-0x06016E03 | SGL's command dispatcher and its handlers, hand-written (the argument in r0, the stream in r4): the slave's per-frame work (transforms, the polygon and sprite command lists) and the screen set-up's slave command 8 | **The main gap.** It writes 17,310 bytes before the first frame alone. P1: C for it, or a small SH-2 interpreter for kept code as a stopgap (sh2emu.py has the semantics) |
| 0x060153D8-0x060157E3, 0x06016E04-0x06016F6B | The rest of that block: the cache-on routine 0x06015B80, 0x06016F42 (the slave's start call: CCR 0x11, nothing else) and others | 0x06016F42 trivial; the rest with the dispatcher |
| 0x060170F0-0x06017277 | SGL's other assembly block | Not reached by the boot to frame 7 |
| 0x0600E984-0x0600EAC3 | The polygon-command handler, left original | P1 (VDP1) |
| 0x0600F5F4-0x0600FAB3 | The polygon clipper (runs, from 0x060057C0) | P1 |
| 0x0600FFC0-0x0600FFFF | The slave CPU's start: SR 0xF0, its stack from 0x06021484, IPRA/IPRB 0, FRT input capture on, calls 0x06016F42, then idles on the input-capture flag and runs the mailbox at 0x06010010 once | P1: the slave's jobs run on the main thread when the master signals (0x21000000) |
| 0x06004000-0x0600402F | 1ST's entry | Done by the platform (8.5); the game's soft reset calls it again (section 33) |
| 0x06020C6C-0x06020E0F, 0x06021024-0x060210AF | The compiler's helpers (shifts, divisions) | 0x06020D3C, 0x06020E14, 0x06021024 done; others when called |
| 0x0602137C-0x0602147F | 1ST's copy of the BIOS's SCU-mask routine (0x0602137C) and the interrupt entry stubs | Done (`p0/src/bios.cpp`) |
| 0x0600A738-0x0600A7A3 | sgl_atan2's octant routines | Their work is in C (sgl_atan2); tables only |
| EFFECT.BIN | 123 functions: GCC's soft float, a copy of SGL's Gouraud extension | Later phases (host float; SGL's C) |

**The BIOS the boot uses** (routine pointers in work RAM): 0x06000300 set an interrupt vector (SETSINT), 0x06000304
read one, 0x06000310 set a handler through the BIOS (SETUINT: the exception screens), 0x06000320 change the system
clock (the mode word at 0x06000324), 0x06000344 change the SCU mask (its copy at 0x06000348), 0x06000280 with
0x060224E8 (likely the interrupt priority table: the emulator's BIOS area changes at 0x06000A80-0x06000A9B then; P0
leaves it undone), 0x0600026C back to the system menu (GFS's error -23, A+B+C+Start; on PC, from the frame interrupt,
the game's soft reset to the title, section 33; at the boot a fatal stop), 0x06000250 the slave's start
address (SGL writes 0x0600FFC0). Data the game reads there: 0x06000CCC-0x06000CCF (GFS's directory load; not 1 in the
emulator, so not used) and the vector table. Later phases: the backup library (0x06000354 / 0x06000358, saves), the
semaphores (0x06000330 / 0x06000334). `p0/src/bios.cpp` has the platform's versions.

### 8.9 Route A or B: A

Route A holds on the evidence: the Saturn's memory at its own addresses works in a 32-bit Windows program (one range,
RAM-L's cached alias, through the accessors' offset); the byte-order pass is a small tool with no library to install
and no change to the game's C; the dispatch tables come straight from the marks; and the boot's first 88 calls and its
RAM at the first frame match the emulator's, apart from code that isn't C yet (the slave's dispatcher), which route B
wouldn't make faster to write. macOS stays route B's, later (DECISIONS "Platforms"). An option the IR rewrite opens,
not needed now: every access already goes through `pc_memmap`'s offset, so a 64-bit build could keep the Saturn's
32-bit address space at a base offset (host pointers stored in the game's data would then need care).

### 8.10 Next (P1's start)

1. **The slave CPU's work:** C for SGL's command dispatcher and handlers (0x060157E4-0x06016E03), run on the main
   thread when the master writes 0x21000000. Until then the boot stops at frame 6-7 in SGL's V-blank-out handler,
   which waits for the SCU level-1 DMA's end (+188 bit 2); the PC never starts that transfer (no SCU DMA runs: its
   start depends on state the slave's work sets up). `SF3PC_DEBUG=1` prints the DMA transfers.
2. **The V-blank-out question** (8.7): why the emulator has none pending at the first unmask.
3. **Past the boot:** the frame interrupt (0x06010EDC), the loader (X001, X002 and the resident modules through the
   GFS layer), the sound set-up's handshake with the 68000 driver (no 68000 on PC: the driver's C, `decomp/drv68k`),
   the SCU DSP programs (P0 sets their end flag at once), VDP1 drawing (P0 marks every frame drawn), the SMPC's pad
   data (P0 returns a pad with nothing pressed).
4. **Lockstep on PC:** per-frame RAM against the emulator's (beetle_point.py's trap at the frame synch's n-th entry
   gives the emulator's side for any frame of the boot).
5. **The C itself,** when the Saturn side allows (others share decomp/ tonight; P0 changed nothing there): the
   `stc sr` / `ldc sr` asm as two macros in sf3.h (the same code on the Saturn, checked with the identity checks), so
   the IR rewrite has less to know.

---

## 9. M3: the 64-bit spike (25 Nov 2026, branch `m3-spike`)

The same three modules as P0 (1ST, X001, X002) as a 64-bit Windows program, with the Saturn's memory at a base.
Code in `m3/` (`m3/build.py`, `m3/tools/ir_m3.py`, `m3/src/memmap.cpp`); the rest of the platform is `p0/src`,
shared by both builds. The full write-up is `Work/sf3pc/m3_spike_report.md`.

**Route (b) (wasm32 + wasm2c) is blocked on tools:** llvm-mingw's clang emits wasm32 IR but has no WebAssembly
back end (`clang --print-targets`), and there is no wasm-ld, wasm2c or w2c2 on the machine. Not downloaded.

**Route (a) works, as a textual IR rewrite** (no LLVM libraries, like P0's pass):
- The front end is P0's (i686: ILP32, so every structure, `sizeof` and pointer step is the Saturn's 32-bit one).
- `ir_m3.py` renames every game `ptr` to `ptr addrspace(271)`: x86's 32-bit pointer address space (MSVC's
  `__ptr32 __uptr`), which every x86-64 and AArch64 data layout already declares. Game pointers stay 32-bit Saturn
  addresses through GEPs, phis, compares and calls; only the helpers turn one into a host address.
- Loads and stores: P0's helpers, with a 64-bit table word per MB: `host = pc_memmap[a >> 20] + a` (bit 0: a
  register). x86-64 code for a 16-bit load: `shrl $20; movq (table,mb,8); testb $1; movl %eax,%eax;
  movzwl (base,addr); rolw $8`: P0's sequence plus one zero-extension.
- Stack slots that escape (arrays, structures, locals passed by pointer: 187 in the three modules) get a frame on a
  PC stack in Saturn address space (0x0F000000, outside the SH-2's external space); the others stay native.
- `atomicrmw xchg` (SGL's two test-and-set locks) becomes a load and a store. Calls by address, the `stc/ldc sr`
  asm, probes, ticks and the dispatch table are P0's. The module is retargeted to `x86_64-w64-windows-gnu`.
- The platform: `m3/src/memmap.cpp` puts each Saturn range in an ordinary host buffer (no fixed address; the program
  is relocatable with high-entropy ASLR). `p0/src` now never uses a Saturn address as a host pointer (8 places:
  `pc_fn`, GBR and GFS's arguments take `u32`); the M2 build is unchanged in behaviour.
- **The RAM cartridge and the extension region (L3 `ramcart`, 30 Nov 2026).** `REGIONS` gains four ranges that exist when
  `g_ramcart` is set (default; `--ram-cart 0` clears it, test only): the cartridge (4 MB, `0x02400000` cached and
  `0x22400000` cache-through, one buffer), and the PC extension region (spare 0x22000000, platform 0x22800000, game
  tables 0x23000000-0x24EFFFFF, each with its cached `0x0xxxxxxx` alias; all zeroed, address plan in `p0/src/addrplan.h`).
  The ID MB (0x04F00000 / 0x24F00000) stays on the register path: `io.cpp` answers 0x5C at 0x04FFFFFF / 0x24FFFFFF, 0 for
  the other bytes of that MB, and drops writes. STN-47's set-up: a word at 0x257EFFFE is accepted and read back (two
  kept bytes in `io.cpp`); ASR0 (0x25FE00B0) and AREF (0x25FE00B8) are plain SCU register words (`scu_wr` stores them,
  no stray-access report). The SCU's DMA, the CD block's transfers and the CPU reach the cartridge through the same
  accessors (`bus_rd32` / `bus_wr32`: the MB is plain memory), so `code_written` sees the slave's decoded code over
  them too. With `--ram-cart 0` the whole 0x02000000-0x04FFFFFF reads 0xFF and drops writes as before. `g_added` (the
  units' data, the split battles' record, overlay data blocks) is a vector: no cap of 8. `sf3pc64 --layout` lists the
  cartridge, the region and the ID MB. Unit check: `sf3pc64 --cart-check` (`io_cart_check` in `io.cpp`; with `--ram-cart 0` the off checks): 0x22410000 and 0x02410000 are one RAM, ID 0x5C, the set-up, the extension aliases, SCU DMA into and out of the cartridge (15 checks on, 4 off). M2 (`p0/src/memmap.cpp`) is not changed beyond defining `g_ramcart = false`: the nightly builds M3 only. Play checks equal with the cartridge on and off (p6b_s1_battle1 37,385, p6b_s2_save 2,655, p6b_s3_battle1 37,626); `tools/m2_runs.py --pc-arg ARG` passes program options to the runs.

| Check (first frame synch, as 8.7) | P0 (i686) | M3 (x86-64) |
|---|---|---|
| Calls from main to the synch | 94 (the emulator's 88 + the V-blank-out handler) | the same 94 (traces byte-identical) |
| RAM by lockstep's rule | equal apart from the slave's work and 11 BIOS bytes | the same |
| RAM against P0 | | 1 byte: 0x060FFCB7, SGL's timer stamp (the 2 test-and-sets now count 8 cycles each). With that undone: identical, and the same cycle count |
| VDP2 VRAM, colour RAM, registers, frames 1-7 | | identical |
| Where the boot stops | frame 129, SGL's V-blank-out handler | the same |
| 100 frames (interleaved runs, Ryzen 7 5700X) | min 117 ms, median 179 ms | min 119 ms, median 178 ms |

Debugging: `python -I m3/build.py -g` (game C at -O0) runs under llvm-mingw's lldb with line breakpoints in the
game's C, backtraces with argument values (`sgl_vdp2_init(mode=1)`, `fs_system_reinit(p1=1, ...)`), stepping and
integer locals. Pointer locals show the Saturn address in their low 32 bits (the debug info says 4 bytes).

The whole game C: `m3/tools/m3_census.py` (P0's front end on all 667 files, then ir_m3.py and an x86-64 compile):
519 files go through unchanged and compile for x86-64. The first stop in each of the other 148:
- symbols used as addresses (functions, the effects' and scenes' `LIBSYM` externs, C-defined tables): 91 files.
  The pass needs each one's Saturn address (the marks give them; M2 needs the same table at link time);
- SH-only inline assembly: 26 rewrite stops (23 empty or pass-through barriers, `trapa #9`, 2 `mov r13`) and 7
  front-end stops (register variables `r4`, the `pr` clobber P0's build already changes);
- `__builtin_stack_address` in one S2 scene;
- the census's own set-up, 23 files: effect blocks and scenes that SF3Sync's tools assemble from library pieces.

```
python -I m3/build.py [-g] [--out DIR]                                  # Work/pc_m3/build/sf3pc64.exe
Work/pc_m3/build/sf3pc64.exe S3.cue --stop 0600E722:1 --dump Work/pc_m3/m3_synch1 --trace Work/pc_m3/m3_trace.bin
python -I m3/tools/m3_census.py                                          # Work/pc_m3/census/census.json
```
(These commands are the spike's; since P1 the build and census are as in section 10.)

## 10. P1: every unit of the game C in one 64-bit program (26 Nov 2026, branch `p1-build`)

All 667 game C files (the 68000 driver aside) compile with `-DPLATFORM_PC` and link into one 64-bit program, built
from SF3Sync's pc-compat branch; the boot still reaches P0's first frame with the same checks. Report:
`Work/sf3pc/p1_build_report.md`.

**Units as the Saturn build makes them** (`m3/tools/units.py`). A C file isn't compiled alone: the Saturn build puts
it into a unit (1ST with its 14 parts, a module, a scene file's library blocks plus its own C, an effect block's
library plus its own C). The tool imports SF3Sync's own build tools read-only (`build_modules.MODULES`,
`pd_base.OWN`, `scenes.resolve()/source()` per disc, `effects.resolve()/source()`, the overlays' build tools), with
their analysis caches copied to `Work/pc_p1/units/cache` so nothing of the Saturn session's is written. 664 units: 35
S3 modules, 3 PD modules, 3 overlays (banks, bestiary, campsel, compiled with their own switch on: off they
are empty), 69 effect blocks, 553 scene files (S3 169, S1 159, S2 197, PD 28). The spike's 23 "census set-up" stops
are gone: those files are compiled as their units.

**The symbol-address table** (`Work/pc_p1/units/syms/<unit>.json`): what the Saturn link gets as `PROVIDE()` lines,
from the same tools: the scene files' and effect blocks' LIBSYM variables and the library copies a file keeps
original, at that file's addresses (42,276 entries: scenes 38,210, effects 4,064), hybrid.py's LIBGCC helpers, and
the overlays' data blocks (`.global _NAME` + `.incbin` in their build tools; a 1 MB place each at 0x1C000000 up) and
`.bss` bounds (their linker scripts). Every other address is in the C (ORIG(), CALLF, MEM). One JSON format for both
builds; M2 builds only P0's three modules, which need none of it.

**The rewrite's new rules** (`m3/tools/ir_m3.py`, with `m3/tools/ir_data.py`):
- every symbol the C names gets its Saturn address: a function its ORIG() address (none without one is used as an
  address today; such a one would get a PC function address at 0x10000000 + 0x10000 x the unit's index, always
  callable), a declared variable or function the table's (calls of declared functions go through pc_fn; 5,637 calls,
  134,208 references in all);
- data the C defines (74 items, 14 KB: the overlays' tables and state, X012's turn-strip table under its switch ...)
  goes to the PC data region (0x18000000 up, a block per unit, placed by the build), its bytes big-endian with every
  pointer a Saturn address; zero-initialised data last so an overlay's `.bss` bounds bracket it. `m3/tools/data_check.py`
  compares every unit's block with clang's own layout and encoding of the same IR (equal for every unit in the three
  configurations below);
- `DATA_AT()` data (bytes a switch writes over a module's own) has its own address as the symbol and becomes the
  unit's patch table, for the loader to write after the file loads (`unit_patches_apply`);
- every definition is internal (units sharing names link into one program); the platform's variables
  (`sf3_opt_<NAME>`, `sf3_pc_caller_r13`) are host memory;
- empty asm statements: barriers become nothing or (with a memory clobber) a compiler fence, pass-throughs the value
  itself; llvm.memcpy / memmove / memset become pc_memcpy / pc_memmove / pc_memset on Saturn addresses;
  `__builtin_stack_address()` is the PC stack's pointer; `__builtin_dwarf_cfa()` the top of the function's PC-stack
  frame (X012's wander and magic records then sit exactly in their `room` arrays, as on the Saturn: checked in the IR).

**The platform:** `p0/src/game_abi.cpp` (sf3_pc_sr_get/set over the scheduler's status register, sf3_pc_caller_r13 = 0,
the one-frame wait's value, sf3_pc_trap reports and stops, sf3_pc_wait_capped logs a graphical-only wait that gave
up after SF3Sync's PC_WAIT_CAP_FRAMES (600; SF3Sync request 39, the owner's round 3 answer; the sites in
Work/sf3pc/waits), the memory helpers); the build generates `sf3_opts.h` and
`opts.cpp` from options.h (109 switches, each an `int` with options.h's or the preset's value, and a name table);
`p0/src/dispatch.cpp` reads the build's unit registry (`units.h`, `units_reg.cpp`: dispatch table, PC functions,
data, patches, disc file and place) and looks addresses up by an index; units whose file isn't on the opened disc are
linked but not resident until residency by file id.

| Check | Result |
|---|---|
| C files compiling and linking (switches off; Definitive preset) | 667/667; 667/667 |
| Units (every switch on but SCENARIO_BANKS, a stress test) | 663/664: X007's OPT_SPLIT_BATTLE needs the bank build's three addresses |
| Boot to the first frame synch, full program | trace and both RAM dumps byte-identical to the spike's; lockstep's verdict unchanged; same stop at frame 129 |
| Build (all units, clean, 8 cores) | 107 s (+ about 80 s when the units are regenerated) |

```
python -I m3/build.py [--units all|boot|NAMES] [--preset definitive|FILE] [-g] [--keep-going]   # Work/pc_p1/build/sf3pc64.exe
python -I m3/tools/m3_census.py --build Work/pc_p1/build [--build ...]                         # Work/pc_p1/census.json
python -I m3/tools/data_check.py Work/pc_p1/build
```

## 11. P1: the boot to the title's attract loop (26 Nov 2026, branch `p1-boot`)

The 64-bit program boots headless from the player's S3 disc (the original V1.001; the translated test image too)
through SGL's start, the CD and file system's start, the sound start, the opening movie, to the title screen, and goes
round the attract loop as the emulator does: title, SEGA logo, "Sonic & Camelot present", the Shining Force III logo,
the movie, the title again. Report: `Work/sf3pc/p1_boot_report.md`.

**What was added (p0/src, shared by M3 and M2):**

| Piece | File | What |
|---|---|---|
| The slave SH-2 | `slave.cpp` | SGL's slave code from the player's 1ST.BIN in `runtime/sh2`'s interpreter. It starts at the BIOS slave vector (0x06000250, SGL's 0x0600FFC0) at the first signal after SMPC SSHON; a master write to MINIT is its FRT input capture (ICR, ICF). It runs at once, on the game thread, until it polls FTCSR with nothing pending (both idle loops, 0x0600FFDC and the dispatcher's 0x06015828, start with that read). Its accesses take no master time; the master's interrupts wait for its run's end. (The movie library's own slave runs, a mailbox write with MINIT at 0x0603B874, would go the same way; the opening movie decodes on the master and never makes one) |
| Kept code | `kept.cpp` | Any even work-RAM address with no C (or platform) function runs its original bytes as the master: R4-R7 in, R0 out, GBR and the interrupt level shared with the C, a stack on the PC stack below the C's slots. It runs in slices of 2,048 instructions with the master's interrupts delivered in between, so kept code may wait for a frame; platform functions it calls are hooks into the host. Each distinct address is counted in the run's summary |
| On-chip units | `onchip.cpp/.h` | One set per CPU: FRT (TEMP buffering, OCRA/OCRB, overflow and compare flags, input capture, its interrupts), division unit (sh2emu.py's overflow rule), DMA controller (and its end interrupt), the interrupt registers |
| The CD block | `cdblock.cpp`, `cdfile.cpp` | The command set GFS and the CDC library use (status, TOC, sessions, init, end of transfer, play, seek, the selectors: filters, partitions, the drive's connection, the buffer's sizes and sectors, get/delete sector data, the file system's directory, scope, file information and Read File, authentication), the 200-sector buffer, filters by FAD range and subheader, the data port. The drive reads at once; an audio range plays in time; SCDQ 75 times a second. The disc layer reads every track of a CUE (one file or a file per track, PREGAP, INDEX). GFS's and the CDC library's own C run (P0 replaced 13 GFS calls; the movie player calls others) |
| Residency by file id | `dispatch.cpp`, `m3/tools/units.py` | The build records each unit's original bytes (size, CRC-32); at the start every unit is checked against the opened disc, and only one whose bytes are the disc's can be resident (a translation's changed module runs from the disc's bytes). Loads are reported by the DMAs that read the data port and by GFS's CPU copy (0x0601D7D0, watched through GFS's method table): a load of the unit's file at its place makes it resident, any other load over its range ends that; a load over its base puts its C-defined data back and writes its DATA_AT bytes inside the load. A unit that lost its residency is resident again, data kept, when a call reaches one of its functions and its whole range holds its file bytes again (X007 copies X012 and X013 back from the frame buffers after each combat scene; M2) |
| Backup library | `bup.cpp` | BUP_Init (0x06000358) and the ten calls through the table it leaves at 0x06000354; the Saturn's 32 KB memory, no cartridge (the emulator's configuration), files in the run's memory (P4: the save folder) |
| Sound driver stand-in | `sound_standin.cpp` | Until the 68000 driver's C runs natively (P3): the queue's commands taken (cleared), the area select (0x08: the current map at 0x500 from the area lists, as drv68k's area_activate), the hardware check's result (0x89), and the PCM streams (0x85/0x86) kept in time: their play position (CA, 4,096-sample units) every 8 timer-B ticks at queue + 0xA0, which the movie library paces its pictures by |
| Runtime helpers | `rt_helpers.h`, `bios.cpp`, `p0/tests/rt_check.py` | 0x06020C6C, 0x06020D3C, 0x06020E14, 0x06021024, memset, memcpy (ranges that don't overlap) and the SCU-mask change 0x0602137C as host code, copied from the originals' instruction sequences and proven equal to the player's 1ST.BIN in the interpreter on 71,977 cases (counts 0-63 and past, negative values, zero divisors, 0x80000000 / -1, sizes -5 to 4,097 at every alignment). P0's 0x06020D3C (logical, count masked) and 0x06021024 (0 for a zero divisor) were wrong. When SF3Sync's `decomp/s3/1st_rt.c` (pc-ground-1) is merged these registrations go |
| Harness | `harness.cpp`, `main.cpp` | `--dump-at N[-M],...` (work RAM and a VDP snapshot, the renderers' `.vdps`, at the V-blank-in ending frame N), `--logic-log FILE --logic RANGES` (the game-logic ranges whenever they change), `--poke FRAME:ADDR:VALUE` (a test's own write). The game runs on a thread with a 32 MB stack (M3) |
| Lockstep | `p0/tools/lockstep_pc.py` | `beetle` (Beetle from power-on, the logic ranges per frame from 1ST's entry), `pc` (the program with `--logic-log`), `compare` (SF3Sync's LOGIC ranges and sequence rule; stretches where the runs part and meet again are listed with their frames) |
| Build | `m3/build.py --relink` | The platform layer again over the last build's units (2 s) |

**Checks:**

| Check | Result |
|---|---|
| The first frame synch (P0's point, `ramcmp.py --who --entry`) | trace as P1's; EQUAL apart from 1 slave-written byte (0x0601583F, the dispatcher's idle-poll count: timing) and the 11 BIOS bytes. P0 had 9,963 slave bytes apart: 17,309 of the emulator's 17,310 slave-written bytes now equal |
| Boot to the title | the opening movie from frame ~100, the title at ~6,100 (Beetle: ~6,680 frames after 1ST's entry, which it reaches at its frame 670); the attract loop's order as Beetle's; 20,000 frames in 26-32 s |
| Lockstep, logic ranges, 20,000 frames | 16 distinct states on PC, 22 in Beetle. They part at the start-up's character records (X002's game-state reset): the stats are rolled with SGL's random number, which `sgl_frame_synch` steps once a game frame, and Beetle's seed when the reset starts is the PC's after 102 more draws (its boot spends 302 frames to there against the PC's 44: the CD's time). With Beetle's seed written in at the end of frame 43 (`--poke 43:060FFF3C:1AD5FE49`): equal apart from the reset's halfway states (15 against 9: it spans 16 frames there, 10 here), every later state identical to the end |
| Definitive preset | X002's DATA_AT byte (0x0602F43E, the Acid Breath element) 6 after the load, 1 in the base build |
| Translated test image | 270 units eligible (29 with other bytes on that disc run from them); boots through the movie to the title |
| M2 | builds; at the first frame synch the trace equals M3's and RAM differs only in SGL's timer stamp (0x060FFCB7, as in 9); beyond, its 64 KB main stack stops it once kept code runs |

```
python -I m3/build.py [--relink]                                                    # Work/pc_p1/build/sf3pc64.exe
sf3pc64.exe S3.cue --frames 20000 [--dump-at 6100,8000 --dump PREFIX] [--logic-log F --logic RANGES] [--poke F:A:V]
python -I p0/tools/lockstep_pc.py beetle S3.cue emu.logic --frames 20000
python -I p0/tools/lockstep_pc.py pc sf3pc64.exe S3.cue pc.logic --frames 20000
python -I p0/tools/lockstep_pc.py compare emu.logic pc.logic
python -I p0/tests/rt_check.py S3.cue
vdpreplay PREFIX_f06100.vdps --out DIR                                               # runtime/video/ref: the frame as a PNG
```

Environment switches for debugging: `SF3PC_DEBUG` (loads, residency, DMAs, SMPC commands, kept addresses),
`SF3PC_CD=N` (the first N CD commands), `SF3PC_SLAVE=N` (the first N slave runs), `SF3PC_KEPT_TRACE` (the last 64
kept-code instructions when it stops).

**Open:** the boot's frame count before the start-up's random rolls (a CD timing mode, ARCHITECTURE's "2x CD timing",
would bring it nearer Beetle's; exact equality would mean matching the emulator's seek times); the V-blank-out handler
before the first synch (8.7); BIOS routine 0x06000280 (the interrupt priority table); a PC funcdiff; the 68000
driver (the stand-in makes no sound); VDP1 drawing (its end flag is always set; the renderers draw the snapshots); M2
past the first frame; loads a game's own code copies from a buffer into a unit's range are not followed (none seen).

## 12. P1: PC funcdiff and the nightly check (26 Nov 2026, branch `pc-tests`)

SF3Sync's captured calls (emu/capture.py's folders, `Work/runs/capture`) run on the 64-bit program: per call, the
original SH-2 code in `runtime/sh2` and the unit's C, both from the capture's state, compared by emu/funcdiff.py's
rules. Report: `Work/sf3pc/pc_tests_report.md`.

| Piece | Where | What |
|---|---|---|
| Test entry | `tests/pc_funcdiff/pc_funcdiff.cpp` (linked into the program by m3/build.py) | `sf3pc64.exe --funcdiff JOB OUT DISC.cue [--from N]`: per case the state (Beetle's raw format) into memory, the unit's original file at its base, the original run traced (calls out of the module, hardware writes), memory back, the C called through the unit's dispatch table with its calls by address wrapped (target and arguments recorded), the outcomes compared; a watchdog and an exception filter report a case the process dies on |
| Driver | `tools/pc_funcdiff.py` | capture folders per module (x0NN* for X0NN; st_, sgl_, lib1st_ for 1ST), functions from the build's IR (return and parameter widths), funcdiff's argument counts (imported read-only), `--states N` sampling (greedy: every function first), parallel processes, restarts after a death, `--self-test` (each function's cases on a neighbour's C: the comparison's sensitivity), known differences with their causes (`tools/pc_funcdiff_known.json`: a run fails on a new one only) |
| Nightly | `tools/nightly_pc.py` | an SF3Sync commit (git archive, read-only), the build, the headless boot to the attract loop with `--rng-seed`, lockstep against the stored Beetle log, the funcdiff quick set, a one-page summary |
| Test hooks | `io.cpp`, `sched.cpp`, `dispatch.cpp`, `main.cpp` (marked TEST HOOK) | registers to the test's model, the clock frozen, C entries and loop passes reported, one unit resident, calls by address and fatal stops seen by the test, a linked test entry |

**The runs are funcdiff's:** no time, no interrupts; registers as plain memory with the divider and DMA controller at
once (sh2emu.py's model); 1ST's waits, loads and sound command answer 0 except as the function under test; only the
unit under test is resident, so calls out of it run the original on both sides; the module's file written at its
base before each run; the per-module options the Saturn tests used (X005's stack fill and debug byte, its one-argument
callbacks; X006's, X012's; X032's backup-library argument counts). **PC rules:** VRAM and sound RAM compared by final bytes (memory on the PC); calls into
1ST's compiler helpers not compared (in line on the PC); 8/16-bit returns compared in their width and arguments
passed extended as the C declares them; with a stack fill the PC stack's top holds the word too; the original's own
frames, not funcdiff's whole 16 KB window, are left out (X005's objects lie in that window); 1ST's callbacks compared
by target (the C passes none); a hand-written ARGS_READ count for an export slot also holds for its code.

**Results** (every captured call of 1ST, X002, X005; 2,000 of X003's 10,696 states; 200 states of each other module):

| Module | Calls compared | Functions run (of those with C) | Equal | Differ: cause |
|---|---|---|---|---|
| 1ST | 24,182 | 306 (749) | 285 | 21: SGL_TAS (2, PC); the CD block never answering in funcdiff's model, error paths reading unset replies (17, capture; all equal with it answering); inner entries taking other registers (2, capture). 4 more only stopped (3 call a stubbed function directly, 1 a BIOS routine) |
| X001 | 0 | 0 (2) | - | no captures (the Saturn tested its two endless loops with scripted runs) |
| X002 | 20,352 | 37 (88) | 37 | - |
| X003 | 51,681 | 69 (83) | 69 | - |
| X005 | 22,734 | 79 (130) | 79 | - (with the module's stack fill on both stacks; without it 2 read unset locals: PC) |
| X006-X049, 22 modules | 37,039 | 1,257 | 1,245 | 12: X012 1 and X017 1 (junk frame-start state, capture); X014 2 (unset screen points, PC); X039 5 (2 a void callee's value used, PC; 2 the SR's T bit, PC rule; 1 CD, capture); X049 3 (2 CD, capture; 1 an unset local passed on, PC) |

**Found:**
- **SGL_TAS** (`1st_sgl.h`) is `__atomic_test_and_set`: x86 stores 1 where the SH-2's `tas.b` sets bit 7 (0x80). SGL's
  lock (0x060FFFB8) and the SMPC flag (0x060FFFB9) hold 1 on the PC. Their readers test zero or the sign of a non-zero
  value, so behaviour holds today, but memory differs; a PLATFORM_PC form (`old = byte; byte |= 0x80; old != 0`) fixes it.
- **Kept code with more than four arguments** (`kept.cpp`): its thunks pass R4-R7 only, so kept code called from the C
  with a 5th argument on reads an empty frame at the R15 `run_at` gives it. The test met it with 1ST made non-resident
  (X005's call of 0x06013A80, six arguments) and places the words there itself; whether play makes such a call into
  kept code isn't checked.
- **Unset locals the C reads as the original does:** X005's `x005_instance_draw` and `x005_ground_quad` and X014's
  `x014_horizon` copy screen points 1ST leaves unwritten behind the near plane; X049's `mv_gfs_new_impl` passes on a
  word it never sets (its comment says so). The Saturn build read the same stale stack slots as the original; on the
  PC they are the PC stack's bytes (X005: 747 of 1,000 and 61 of 600 captured calls differed without the test's fill;
  X014 is equal with one). Stand-ins in the C are needed for PC parity.
- **A void callee's value used:** X039's `pcm_stop` and `pcm_finish` return what 0x060C644C leaves, which x039_p2.c's
  CALLF declares `s32` but whose C is `void pcm_cd_wait_ready` (x039_p4.c): the original returns its last r0 (the
  status register), the PC garbage.
- **The status register's T bit** isn't live on the PC (`sf3_pc_sr_get`): X039's `pcm_tick` returns the SR, bit 0
  apart (a PC rule; its callers use the level bits).
- **1ST's CD error paths** read reply buffers never written (UB in C; the original reads its stale stack): harmless
  while the CD block answers, which the test's model never does (with it answering, all 18 such functions are equal).

```
python -I tools/pc_funcdiff.py [--modules p1|all|1ST,X002,...] [--quick | --states N --per-fn N] [--self-test]
python -I tools/nightly_pc.py OUT_DIR [--ref COMMIT]
```

## 13. P4 / M2: a battle, a town, AI-vs-AI runs, the crash and hang runner (26 Nov 2026, branch `m2-battle`)

Report: `Work/sf3pc/m2_report.md`. Platform changes: residency comes back when a unit's bytes are put back by a copy
(X007 parks X012/X013 in VDP1's frame buffers around every combat scene; `dispatch.cpp`); a 2,048-sector CD buffer
while the drive reads at once (1ST's loader stalled for good on a full 200-sector buffer in S3's first battle;
`cdblock.cpp`, `--cd-speed N` / `--cd-buffer N` for parity runs); unmapped accesses logged with the frame and the
last C calls. Test-only options (`harness.cpp`, `io.cpp`): `--ai-vs-ai FROM` (the force's units AI-controlled, as
SF3Sync's AI-vs-AI tests do in the emulator), `--hang-frames N`, `--low-read ADDR=BYTE`.

`tools/m2_runs.py` runs `tools/m2_runs.json` (power-on scripts in `tools/m2_inputs/`, the player's saves by path and
record, never in git) headless through `runtime/scu_dsp/tests/lockstep_input.py`'s `pc` and reports faults (stops,
crashes, unmapped accesses), hangs (`--hang-frames`, the wall-clock time-out) and each battle's end; `--beetle` gives
the marked runs to Beetle at the same game moments and classifies the first logic difference (drift: SGL's random
state already differed; split: it didn't). `selftest_cd_stall` checks the hang detector on the stall above.

```
python -I tools/m2_runs.py OUT_DIR --exe BUILD\sf3pc64.exe [--set quick|all] [--only NAME,...] [--beetle] [--jobs N]
python -I tools/m2_runs.py OUT_DIR --summarize [--set all]          (classify and sum up the runs already there)
```

## 14. P5: the story run, comparisons past the first talk, the nightly's runs (26 Nov 2026, branch `p5-story`)

Report: `Work/sf3pc/p5story_report.md`. S3 driven as a player would drive it, headless, from the player's chapter
saves (and a new game) through every chapter, every story battle, the chapter changes and their saves, to the ending's
staff roll and Gabriel's room.

| Piece | Where | What |
|---|---|---|
| Control channel | `harness.cpp` `--control LOG [--control-watch RANGES]` (test only) | another program drives the run frame by frame: a report at each stop (frame, 1ST's game-frame counter, the watched ranges), commands on stdin (go on N frames, read, write, the pad, a VDP snapshot, a RAM dump, quit); the program's own output goes to LOG. A stop costs no game time (the counted clock) |
| BIOS-area log | `io.cpp` `--low-log` (test only) | every access to 0x00000000-0x0007FFFF and to its bus mirrors that nothing on the PC answers (0x08000000, 0x10000000 up): the first of each (address, size, function entered last) with the frame and the last four functions entered, counts at the end |
| Host | `tools/pc_host.py` | the PC program (`PcHost`) and Beetle (`BeetleHost`, SF3Sync's libretro host) behind one interface: run, read, write, the pad |
| Story driver | `tools/p5_story.py` | SF3Sync's story-run method written again for the host: A taps through text, the force AI-controlled in battle with a forced win after `--ai` frames (logged), npc_visit's room visits (every talk target once: people, counters, altars, chests), exits taken through the field's region word (never into a battle but the next story one), a forced move to the next story battle when the field gives no way on (logged); `--until SCENE --until-after SCENE`, `--shots`, `--probe`. `--plan`: a walk steered by the leader's place (paths over npc_visit's raster, the D-pad heading nearest the next point), talks, menu presses, warps, placements. `--host beetle`: the same rules on Beetle; `--logic` both logs, `--compare` the M2 rule |
| Runner | `tools/m2_runs.py`, `tools/m2_runs.json` | runs with a `story` key go through `p5_story.py` (with `--beetle` also on Beetle and compared); 51 runs: M2's 34, the 9 story stretches, the walk, shop, church (promotion, save) and field-item checks, 3 story comparisons; `--slim` |
| Nightly | `tools/nightly_pc.py` step 6 | the runner's quick set (`--runs quick`, default; `all`; `none`) |

**The walk replay against Beetle.** M2's replay pressed the PC's route frame by frame; the game reads the pad once per
game frame and the two machines' phase differs, so steering taps landed a game frame apart and the walk ended
elsewhere. A walk is now steered by the leader's place on each machine (held routes with feedback): both arrive at the
same spot, and the same game state follows. From the Destonia church save, PC and Beetle are equal from power-on
through the continue, the walk and talk to the man at the pews, the priest's menu at the altar, and two more talks
(PC frame 3,375 / Beetle 3,795), apart from the boot's known stretch and the continue's split frame.

**S3 from start to finish** (the 814c4af5 export, headless, `tools/p5_story.py`; each stretch runs from the player's
chapter save to the next chapter's first scene; the same runs twice, frame for frame the same course):

| Stretch | From | To | Frames | Battles (scenes) | Rooms visited | The game's save on the way |
|---|---|---|---|---|---|---|
| chapter 1 | power-on, new game | 53.1 (chapter 2's start) | 133,858 | 4-7 | 12 | internal SFORCE33_01 at 53.1 |
| chapter 2 | Ch2 SFORCE33_14 (53.1) | 70.1 | 87,457 | 8-11 | 7 | the record rewritten at 70.1 |
| chapter 3 | Ch3 SFORCE33_15 (70.1) | 73.1 | 147,101 | 12-16 | 7 | at 73.1 |
| chapter 4 | Ch4 SFORCE33_12 (73.1) | 99.1 | 116,857 | 17-20 | 9 | at 99.1 |
| chapter 5 | Ch5 SFORCE33_13 (99.1) | 146.1 | 125,458 | 21-25 | 7 | at 146.1 |
| chapter 6 | Ch6 SFORCE33_15 (146.1) | hangs in 147.5 (X1SINKO) after battle 24 | 35,109 | 26, 27 | 2 | - |
| chapter 6, rest | Ch6 SFORCE33_08 (105.1, after 147.5) | 119.1 | 108,897 | 28-30 | 8 | - |
| final chapter | Ch7 SFORCE33_17 (119.1) | 2.10 (Gabriel's room after the staff roll) | 145,792 | 31 (28-30), 32 | 8 | - |
| the ending | Ch7 SFORCE33_12 (battle 31) | 2.10 | 113,272 | 32 | 11 | - |

Every story battle's scene (4-32, the 31 battles; 28-30 share scene 31) is fought (the force AI-controlled, a forced
win after 4,000 frames) on top of M2's 31 battles AI vs AI to their end or budget; the staff roll plays to its end (X1ENDING,
39,000 frames, "© SEGA ENTERPRISES" and Gabriel's room). Four battles were reached by a forced move (3, 7, 25, 26):
the field route to them is a step the driver doesn't find (their starts are covered by the player's saves in M2's
runs). Shop, church and field: the Destonia weapon shop sells (Battle Rapier, 1,125 gold) and buys (Steel Knife,
250); the Dormant church promotes Donhort (Paladin to Holy Knight) and saves (the record rewritten); an antidote herb
used from the field menu. No stop, crash or hang of the PC in any of it, apart from the one hang below.

**Found (game C, written up for the Saturn session):**
- X1SINKO 147.5 hangs (every run): the scene's particle spawner (0x060609F4, a Ghidra draft) computes its random
  places with the remainder terms swapped (`iVar5 + iVar3 * -0x80` for `r % 128`, likewise the `% 70`): the original
  divides through the shift helpers 0x06020DFE/0x06020E00, which shift R4 in place and keep R0. The PC's particles
  start at (2807, 28882, -15392) instead of Beetle's (1142, -10, 734), live long, fill X005's 80 objects (53 against
  Beetle's 5-10), and the scene's spawner of 31 objects (0x06060B98, the original's loop) waits for free objects for
  ever.
- The seven blacksmith scenes call X027's export 0 (`x027_blacksmith(msg)`) through X033's name without its argument
  (`x033_new_game()`; X1DLROOM's original passes 0x9F8 in R4): the smith's text is decoded from a garbage message,
  read through the BIOS's area.
- X1BTL308's gate (0x94) dying calls slot 0x060701A4 meaning X022's actor place while X012 sits there: X012's item
  strategy runs with its cost and attribute maps at 0x10000000 (on a Saturn the BIOS's mirror).
- X1BTL309's AI path (`GO_TO_CELL`) reaches export 28 with a null cost map (x012_cost_at reads 0x12C4).
- `x002_recompute` reads `x002_skill_entry(id)[1]` with no entry (address 1: the BIOS's 0x00, the PC's 0: no change).

**BIOS-area reads** (`--low-log` over every story stretch and M2's battle runs): X012's null slot reads 0x50 only (0x51
not met, no read in 0x23-0x4E from X012); the other reads are the cases above, plus the Proserpina summon's (0x4C, the last
function entered X014's `x014_ramp_of`; below), `sgl_gour_shade` (0x20021-0x6003E, battle 9) and `x022_set_color_base`
(0x0C-0x14), unexplained so far.

**The Proserpina summon (0x4C), fixed 13 Dec 2026.** EFFECT.BIN block 58 (`e58_grid_step`) sends its grid's colours to the near
side model's colour table (model +76), and there is no near side model while the grid rises. The Saturn reads its BIOS's word at
0x4C, 0x2000, and writes the colours to 0x25C10000. The PC read 0 and wrote them over the start of VDP1's drawing list: nothing
VDP1 draws (both fighters, the names and HP, the grid, the creature) showed until the scene was over. In R3 and R4 at every cast
(`tools/p5_media/effects.py` fires 120 and 121; seen in the recorded game story_ch7). On the PC the block now uses the near
side's own table, 0xFE00, until the creature is there. A read of the BIOS's area can matter even when the game goes on.

**Comparisons with Beetle** (the same rules on both, `--compare`; M2's rule): the town walk above (equal past every
talk); chapter 2's start to battle 5 (PC 17,922 / Beetle 19,641), chapter 4's Aspia story to battle 14 (40,407 /
42,770), the final chapter's opening through the three parties' parting to battle 28 (38,930 / 42,970), a Dormant
stretch to the smith (16,475 / 18,241): equal (the sequence of logic states), apart from stretches where a transient
event flag or game-state field parts while text waits and meets again; chapter 6's battle 24 end: drift (SGL's random
state already apart).

```
python -I tools/p5_story.py OUT --exe BUILD\sf3pc64.exe --save IMAGE --record SFORCE33_NN --next-battle K
                            --until SCENE --until-after SCENE [--frames N] [--shots] [--logic] [--host beetle]
python -I tools/p5_story.py OUT --save IMAGE --record R --plan "actor 43; cell 31; back; exit 1; ..."
python -I tools/p5_story.py OUT --compare                        (OUT's pc.logic against emu.logic)
python -I tools/m2_runs.py OUT --exe BUILD\sf3pc64.exe --only story_ch1,walk_destonia [--beetle]
python -I tools/nightly_pc.py OUT [--runs quick|all|none] [--runs-jobs N]
```

## 15. P5 media: films, voices, battle effects (26 Nov 2026, branch `p5-media`)

Report: `Work/sf3pc/p5media_report.md`. Work files: `Work/sf3pc/p5media/`.

**How the runs are made.** `--macro FILE` (test only, `p0/src/macro.cpp`): pad input that waits on the game's own
state (`until ADDR SIZE OP VALUE`, `untilcrc` / `whilecrc` on a RAM range's CRC, `tapuntil`, `press`, `adjust` a field
to a value read from RAM, `label` / `jump` / `jumpif`, `poke`, `ai` / `aimon`, `mark`, `dump` / `dumpv`), so the presses
come at the same game moments whatever the frame counts; `tools/p5_media/media.py` runs the same file on Beetle (its own
host loop, the same rules) and on the PC, with the same logged RAM ranges (`--logic`), per-frame CRCs (`--hash-log` /
`--hash`; Beetle's output picture with `--frame-hash`), WAVs, the PC's snapshots and Beetle's states at the macro's
dumps. Every write a macro makes is a test write and is named in the macro and the report.

**Films.** S3's disc has three (ISO directory): SEGALOGO.CPK (file 0x1AD, 623,320 bytes), F33OP.CPK (0xC8, 27.9 MB) and
F33ED.CPK (0xC7, 170.9 MB). X002's title routine (export 71) plays F33OP through X009 at power-on and on every pass of
the attract loop, with SEGALOGO before it from the second pass; SEGALOGO is not skippable, F33OP is (Start). X1ENDING
(scene 3) plays F33ED through X049 as seven clips with the credits (sector offsets 0, 0x2343, 0x5AA6, 0x7E00,
0xAFD8, 0xD16E, then 0x10962 or, with flag 0xCF1, 0x12912); X049 reads no button. No chapter films.

| Film check (PC against Beetle, the same macro from power-on) | Result |
|---|---|
| Decoded pictures (X009's picture buffer 0x0603D410, 320 x 224 x 4, CRC each frame; a frame's end can fall inside a decode, so the pictures both sides hold) | the same pictures in the same order: F33OP 1,445 (whole film), SEGALOGO 38, F33OP again 667 (to the skip) |
| Film sound | sample for sample: one offset over 96 s of F33OP and 46 s of the second pass, 0 stereo samples differing |
| Picture against sound | each of Beetle's displayed picture changes (its output, rows 20-100) put on the PC's timeline by the sound's offset, the PC's nearest change in VDP2 RAM: median 0.1 frame, 1,390 of 1,470 within a frame, all within 2.6 (F33OP); 597 of 690 within a frame (second pass) |
| Pictures (9 picked pictures, the VDP state just after each is copied) | PC = Beetle: 0 differing dots on all 9 (both machines' VDP state through the CPU reference); CPU reference = Beetle's own frame: 0 dots on 20 of 27 states, the rest a frame where the picture copy races the beam (26,880 dots = 84 lines; the next frame 0); GPU = CPU at 1x 27 of 27 |
| Skip | SEGALOGO: Start held 8 frames at 90 frames in: ignored on both (full length); F33OP: Start at 3,000 frames: the film ends within 16 frames on both, then the title (scene 0.1) on both |
| Film length | the PC's first picture comes at once (F33OP +0 frames from the player's start, Beetle +45; SEGALOGO +0 / +35: Beetle's drive fills its buffer first); F33OP 6,082 frames on the PC, 6,129 on Beetle |
| The ending (F33ED, X049, from the player's last battle save; debug mode's instant win (Z, TEST WRITE of the debug byte), the story to the hall, the debug menu's scene select to scene 3.1) | all seven clips on both; clip lengths PC / Beetle 4,748 / 4,755, 6,628 / 6,628, 4,514 / 4,519, 6,304 / 6,311, 4,324 / 4,324, 7,002 / 7,003, 4,488 / 4,489 frames; the sound (the credits' music with the films' streams) per clip within 0.11 dB in level and 0.5 dB in every octave band, all clips together within 0.18 dB; then X1DREAM 1.9, and with no button for 0x707 frames the epilogue (164.1) |
| The ending's pictures (three consecutive frames 600, 1,200 and 300 frames after the first picture of clips 1, 3 and 6, both sides) | the film's picture dot for dot Beetle's (the CPU reference on both machines' VDP state; 0 differing dots above the credits); the credits text below it 3,200-4,400 dots apart: the credits scroll on frames from the scene's start, each clip starts after its stream is buffered, which Beetle's drive takes 34 frames longer for (clip gaps 72 against 38 frames), so by the last clip the PC's film runs 223 frames ahead of Beetle's against the credits; CPU reference = Beetle's frame on all 9 of Beetle's states; GPU = CPU 9 of 9 |
| Window (the program's own window, 2x, locked to the 60 Hz display, sound on the device; power-on through the opening film, 3,700 frames) | at 56-58 % CPU: every one of the film's 3,613 frames presented, 0 repeats, the longest interval 22.7 ms, 0 audio underruns (queue 94-146 ms); the game thread's own work 3.4 ms a frame (99th percentile 7.7 ms). A first run at 88-100 % CPU from other sessions' runs missed 193 frames (window-thread stalls up to 178 ms), with 0 underruns |

**Voices.** PCM outside the films is X039's stream (Sega's PCM library with SF3's player; one slot, its ring at sound RAM
0x7C000): VOICE.DAT (547 clips in the sound test's table, 545 at 22,050 Hz, 2 at 22,254 Hz, mono 8-bit, 1,045 s) for the
combat voices (X014 with X045's pick), a key character's defeat (X007), X1DORA and the sound test; VOICEEG.DAT (7 clips)
for the epilogue (X1EPILOG). The effect blocks only wait on a clip (export 2).

| Voice check | Result |
|---|---|
| The sound test (the options' sound test, opened by the game itself once the file list found the player's completed save, SFORCE33_13 of the Ch7 image; the music faded with X): 11 clips, PC against Beetle | sample for sample on 5 (76, 100, 300, 400, 546), 2-7 samples apart in their first 40 ms on 4 (0, 200, 505, 506: SER 80-103 dB), the two 22,254 Hz clips (6, 55) apart at alternate output samples (SER 45 and 28 dB): their stream's pitch is set again by command 0x8A (X039 `pcm_cd_send_pos`), which the native driver takes at another sample than the 68000 (the driver timing the owner kept) |
| Combat voices in play (a battle with the PC's music, effects and films at 0: only the Voice group) | 7 clips sounded in 25 combat scenes, each found whole in VOICE.DAT from its first sample (correlation 0.976-0.999) |
| The epilogue (the ending route above, the Voice group alone) | all 7 VOICEEG.DAT clips in order (correlation 0.987-0.997); Beetle from the player's own epilogue state (state 24) plays the six after the first with the same spacing to 0.01 s |
| Mixer | `vol_voice` 0: the clips 62-67 dB down (what's left is other sound), the films' sound untouched; `vol_films` 0: the film silent, the clips untouched; 50 %: -12.04 dB (squared) |

**Battle effects in play** (`tools/p5_media/effects.py`). The battle's own debug action editor (X048: X013 loads it
before every action when debug mode and story flag 0x128 are on; TEST WRITES of both, as the patcher's debug mode and
the debug menu's Flg would make them) in a real battle from the player's Ch7 save (SFORCE33_03, scene 31.1, 36 of the
force against 47), every action AI-driven (the force and, TEST WRITE, its monster allies), each given the next of 276
fires: every spell at each of its levels (141, the summons, breaths, status and item spells among them), the attack's
five rolls (normal, critical, miss, counter, both) and one special per effect type and variant (130; specials above
the editor's 0xBB written into its critical word after it applies, TEST WRITE). Item use is left out (with the
editor's override X013 empties the inventory slot the typed number names: past the record).

| Effects check | Result |
|---|---|
| Faults (stops, crashes, hangs, unmapped accesses) | none in 757,000 frames of five parallel runs and the retries (the one unmapped read is M2's X012 null slot, 0x50) |
| Effects reached | every EFFECT.BIN block the game uses (66 of 69; 16, 40 and 52 are never used): 140 of the 141 spell fires played an effect (*Level, the Brave Apple's, has none), 227 fires their intended block (16 another: the game's own map from spell to effect, e.g. Dispel and Confuse on Sleep's block, Fake Charm a random summon); specials: all 34 effect types, 92 of the 130 type-variant pairs with their own effect id (a forced critical that did not bring the special on the 38 others, after a retry on attack actions only); the five attack rolls |
| GPU = CPU at 1x (two VDP snapshots in each combat scene, 250 and 400 frames after the editor) | 704 of 704, D3D12 and Vulkan |
| CPU reference = Beetle (the SF3Sync session's captures of X046's effect test: SYNTHETIC fires of every spell level and every special type and variant; per fire the state nearest 250 frames in, `vdpsnap --ref`, vdpreplay's oracles) | 280 fires (146 spell levels, 134 special variants): VDP2 alone equal on all 280; the full frame on 263; 17 differ in VDP1 alone: E21 and E22 (Tiamat, Hell Dragon, Thanatos: 33,000-36,000 dots), E61 (5,245), E16 and E40 (blocks the game never fires, remapped: 3,500-8,000), E06 (Blaze level 2: 1,030; 123-1,538 at the frames around it), E26 and E25 (821, 41), E57 (278), E58 (10). The renderer polish traced E21, E22, E26, E40, E57, E58 and E61 at its frames to snapshot timing (the command words change between the frame's VRAM copies); E06 and E25 are snapshot timing too (§16: a texture and Gouraud tables the game rewrote while VDP1 drew) |
| Effect sounds (the game's sound test, S.E. row: all 150 of bank 0, 0x200-0x295, in play on both) | 140 sound (10 are silent on both); all of them together within 0.18 dB of Beetle in every octave band; per effect the worst band (over 5 % of its energy) median 0.63 dB, 90th percentile 2.5 dB, level median 0.2 dB. The larger ones are envelopes that end or decay sooner on the PC (0x20A, 0x234 a window early; 0x288 decays slower): software envelopes on timer A, which runs about 1.35 times as often natively (the driver timing the owner kept, option (a)); the chip itself is within 0.21 dB per band on the original driver's writes (SCSP stage 3) |
| Other effect banks | none: S3's SOUND.DAT holds one effect bank (SEQ bank 0, 150 effects); its SEQ bank 1 holds the 10 jingles, which the driver plays as music (players 0-1) |

Beetle cannot take this route: with the editor loaded before an action, its first combat scene of this battle ended
in the game's address-error loop on Beetle, whether the editor's change was applied or not (debug mode alone, or
neither switch, plays the same action); the PC plays all 276 fires. Not traced (a debug-only path; the PC models no
SH-2 cache, one candidate).

**The film start delay (27 Nov 2026, branch `opts3`; the owner's answer: the Saturn's start delay for film streams, films
only).** Beetle's drive buffers a film stream before its first picture; the PC's drive reads at once. The CD model
(`cdblock.cpp`) now holds the first sector of a film stream back by 34 V-blanks (the 72 against 38 frames between the
ending's clips, 34 more than the PC's) when the drive reads at once. A film stream is a data play whose first sector
lies in a `.CPK` file; the game opens one with three plays in a row, each beginning where the one before ended (a header
sector, a second sector, the rest of the film or clip), and only the first is held (a play that begins within 2
V-blanks of the film's last sector at the sector the last play ended at is the same stream). No other load is slowed.
`SF3PC_CD=1` logs each film range and whether it opens a stream. Measured on the ending (`Work/sf3pc/opts3/endgap.py`,
the same macro, Beetle's run as before):

| Ending, the seven clips | before | now | Beetle |
|---|---|---|---|
| clip start to the next clip's start minus the clip's length | 38 frames each | 71 each | 72 each |
| clip start to the next start | 4,786 / 6,666 / 4,552 / 6,340 / 4,362 / 7,038 | 4,819 / 6,699 / 4,585 / 6,373 / 4,395 / 7,072 | 4,827 / 6,701 / 4,591 / 6,379 / 4,397 / 7,071 |
| clip start since the scene's start, Beetle later by (frames) | 142, 183, 218, 257, 296, 331, 364 | 109, 117, 119, 125, 131, 133, 132 | |
| the film against the credits, last clip against the first | 223 frames (3.7 s) | 23 frames (0.38 s) | |
| clip lengths | 4,748 / 6,628 / 4,514 / 6,304 / 4,324 / 7,002 / 4,488 | the same | 4,755 / 6,628 / 4,519 / 6,311 / 4,324 / 7,003 / 4,489 |

What is left: the first clip starts 109 frames after the PC's in the scene (Beetle's scene start-up, not a stream), and
Beetle's clips are 0-7 frames longer. **The title films against Beetle, as before:** F33OP 1,445 pictures in common in
the same order (the film now 6,117 frames long, Beetle 6,129; 6,082 before), SEGALOGO 38, the second pass 665 in the
same order (667 before: the macro's Start now cuts the film 34 frames earlier in it); the sound of F33OP sample for
sample with the earlier run's (0 differing over 96.2 s) and of the second pass (0 over its first 44.6 s; 1,533 samples
in its last 0.07 s, where Start ends the film). The first picture of F33OP and SEGALOGO now comes 34 frames after the
play (Beetle: 45 and 35).

**Mixer** (the owner's round 2): a Films group (`vol_films`, `--vol films=N`; a PCM stream's slot whose sample start is
one of the movie library's rings, 0x70000 and 0x78000) beside Voice (X039's ring 0x7C000), and every slider squared
(gain = (percent / 100)^2, 50 % = -12.04 dB). On the 60 s boot `films=0` silences only the film, `voice=0` leaves it
identical; on the sound test's clips `voice=0` takes them 62-67 dB down and `films=0` leaves them identical.

```
python -I tools/p5_media/media.py pc EXE S3 MACRO OUT [--save IMAGE[:RECORD]] [--logic R] [--hash R] [--wav] [--vol ...]
python -I tools/p5_media/media.py beetle S3 MACRO OUT [--save ...] [--logic R] [--hash R] [--frame-hash] [--wav]
                                  [--state PLAYER.state --cart 4mb]
python -I tools/p5_media/films.py OUT START END ; python tools/p5_media/sync.py OUT START END [--display 1]
python tools/p5_media/pictures.py OUT ; python tools/p5_media/ending.py OUT
python -I tools/p5_media/soundtest.py macro OUT.txt --effects all ; python tools/p5_media/soundtest.py compare OUT
python tools/p5_media/voices.py identify|search RUN.wav [--file VOICEEG.DAT] [--from S]
python -I tools/p5_media/effects.py plan|run|summary|refs ...  ; python tools/p5_media/mixcheck.py BASE.wav NAME=RUN.wav ...
```

## 16. P5 close: two effect captures, the S2 field's rotation frame, the window under load, the crash report (26 Nov 2026, branch `p5-close`)

Report: `Work/sf3pc/p5close_report.md`. Work files: `Work/sf3pc/p5close/`.

**E06 and E25 (§15's two untraced effect captures): the snapshot's timing.** Per differing command, the copy of what
it reads that reproduces Beetle's dots (`e06/percmd.py`, `e25`): in E06 (Blaze level 2) the flame streaks' texture is
being rewritten while VDP1 draws: drawn with its rows 39-43 from the frame after (cmd 401) and a later command with
all of its new texture (cmd 636), the buffer goes from 1,646 differing dots to 47 with no other oracle, the 47 all in
the one texture row being written as VDP1 read it; an earlier command on the same texture drew it before the rewrite.
In E25 three Gouraud-shaded sprites were drawn with their Gouraud tables of the frame before: 41 dots to 0. No
renderer change; both join E21, E22, E26, E40, E57, E58 and E61 on the known list. (The PC draws a list from one VRAM
copy taken where VDP1 starts, so a texture the game rewrites mid-draw shows its old content for the whole list.)

**The S2 JP field frame one texel off: a VDP2 rule.** When RAMCTL's RDBS gives no VRAM bank to coefficient data, RBG0
reads its coefficient once per line (KAst + dKAst x line) and dKAx is not applied. The S2 field keeps its perspective
coefficients in bank A1 given to pattern names; turning the camera gives dKAx = -1/1024 for a few frames, and Beetle
shows no step along the line: x13 (1,681 dots) and three frames from it with R held (1,718-2,113) are exact with the
rule; battles and effects that give A1 to coefficients need the step at the same dKAx (x19, E62). In the CPU reference
(`vdp2_ref.cpp` `coef_per_dot`, `--coef-every-dot` to compare) and the GPU (`vdp2_setup.cpp`); details in
`runtime/video/ref/README.md`. VDP2 alone: the 36 further states 36 of 36 (35 before), every other set and P5 media's
280 effect captures unchanged. GPU = CPU at 1x on every set, D3D12 and Vulkan (65, 23, 4, 69, 36, the 4 new frames;
fuzz 150 and 60).

**The window under load.** Where the time went at 100 % CPU (16 busy processes started and stopped by the test,
`window/load.py`, with and without a GPU job; the opening film from power-on, 3,600 frames, 60 Hz locked; the frame
log's new columns): scheduling, not work. At normal priority the game's thread waited up to 11.5 ms (99th percentile)
to run after the window's tick and its 3 ms of work stretched to 18-22 ms; the window's event pass and submit stalled
up to 100-180 ms and its fence wait reached 123-143 ms (99th percentile). Both threads now run at
`THREAD_PRIORITY_HIGHEST` (`thread_priority_raise`; `SF3PC_PRIORITY=normal|high|mmcss`, a test switch):

| Load | normal priority (as before): frames missed | raised: frames missed |
|---|---|---|
| CPU | 2; 1,637 (6 underruns) | 11; 1 |
| CPU and GPU | 103 (58,263 samples dropped); 636 (16,226 dropped, 1 underrun) | 0; 4 (MMCSS "Games": 1; 1) |

Raised, no run had an underrun or a dropped sample; the game's work stayed at 4.3 ms and the fence wait at 14-18 ms
(99th percentile). The presentation lock and the hand-over are as they were: the game never waits for the window.

**A fatal stop in the window** (the coordinator's request after a crash in the test build): `fatal()` with a window
writes the report a headless run prints (the message, the last calls, the run's report) to
`%APPDATA%\SF3Sync\SF3PC\crash_YYYYMMDD-HHMMSS.log` (SDL's per-user folder, the default save folder's parent; next to
the program without one), copies it to the console and shows a message box with the message and the path; the process
ends with exit code 2. Headless runs, M2 and the tests are as before. `SF3PC_TEST_FATAL=FRAME` forces one
(`fatal/forced.py`: the box read and closed, exit code 2, the log written).

## 17. The play-time CPU budget (26 Nov 2026, branch `cpu-budget`)

Report: `Work/sf3pc/cpubudget_report.md`. Work files: `Work/sf3pc/cpubudget/`. The owner's question (sheet row 4, after
Q5 "run the game at nominal frame rate"): count the game's work at a fraction in play, tests keeping 1x.

**The setting.** `--cpu-budget N` (1-16) or sf3pc.ini's `[run] cpu_budget = N`: the master's counted work goes onto
the clock at 1/N (`sched_cycles`, `p0/src/sched.cpp`; the remainder carried). Play (the window) takes the command line,
else the ini, else `CPU_BUDGET_PLAY` in `p0/src/main.cpp` (4 since 27 Nov 2026, the owner's answer; it was 1 until then;
the ini's key is written empty, so changing that one line changes the default for existing ini files too). Headless
runs (the tests, the nightly, M2's and P5's runs, parity) never read the ini: 1 unless `--cpu-budget` is given. The
program prints `CPU budget N` when N > 1.

| Part | At a budget of N |
|---|---|
| The game's C (function entries 24, memory accesses 4, register accesses 8, loop back edges 4), the runtime helpers' cycles | 1/N |
| Kept SH-2 code (one cycle an instruction, `kept.cpp`) | 1/N: it is the master's work (1ST's compiler helpers, SGL's hand-written entries) |
| The display's lines and blanks, the SCU's timers, the free-running timer | real time: they follow the clock, whose unit stays the Saturn's (a line is 1,707 cycles) |
| The sound (SCSP and the driver, `sound_line` per line), the CD drive (`cd_tick` per line) | real time |
| DMA (SCU and SH-2), the SCU DSP, the slave SH-2 | no master time at any budget (done at once, as before) |

**SGL's frame wait at N > 1.** 1ST's `sgl_frame_synch` (0x0600E722) calls the callback at GBR+972 until the V-blank-out
handler takes the frame countdown (GBR+19) below 0; the callback is SGL's empty function (0x0600443C). At 1/N a pass
costs a few counted cycles, so the wait spun N times as many passes for the same displayed time: S3's first battle took
27 ms of host time a V-blank at 16 (slower than the display). With a budget over 1, two entries of the empty function
in a row go to the next line's start (`idle_skip`): the interrupt the wait waits for is raised at a line start and
delivered at the next entry, so the wait ends at the same line (at most one pass's cycles sooner); any other caller of
the empty function loses at most a line. Budget 1 never skips. The film player's own wait (X009's pump, paced by the
free-running timer) is not skipped: films cost N times the passes (below).

**No "unlimited".** At a budget of 0 cost nothing moves the clock but the skip above: every other wait (SGL's
`sgl_vblank_synch` polling TVSTAT, the V-blank-in handler's timer wait, the film player's timer, the loaders' frame
waits) would spin with no time passing. 16 is the top.

**The AI's pause (the owner's report: units "thinking" at their turn).** S3's first battle (scene 4.1) from the
player's Ch1 save SFORCE33_01, AI vs AI with p5_story's rules, on the PC at each budget and on Beetle
(`Work/sf3pc/cpubudget/ai_pause.py`: the turn index GS +0x2A, flag 0x248 around `x012_ai_turn`, the entries of the
turn's functions: the PC's `--fn-log`, Beetle's trace core). V-blanks from a turn's start (the index changing) to
`x007_unit_walk_path`; the same six enemy turns (units 0x83, 0x85, 0x84, 0x80, 0x81, 0x82, the same order on every
run):

| | to `x007_ai_turn` | move range (`x012_unit_move_range_maps` + waits) | decision (`x012_ai_turn` + a wait) | start to the walk | per turn |
|---|---|---|---|---|---|
| Beetle | 30.7 | 7.8 | 25.3 | 63.8 (1.07 s) | 64, 63, 51, 58, 64, 83 |
| PC 1 | 26.0 | 6.0 | 22.3 | 54.3 (0.91 s) | 58, 52, 47, 54, 53, 62 |
| PC 2 | 26.0 | 6.0 | 16.8 | 48.8 | 54, 45, 46, 52, 46, 50 |
| PC 4 | 26.0 | 6.0 | 15.3 | 47.3 | 52, 42, 46, 52, 46, 46 |
| PC 8 | 26.0 | 6.0 | 14.7 | 46.7 | 52, 40, 46, 52, 46, 44 |
| PC 16 | 26.0 | 6.0 | 14.7 | 46.7 (0.78 s) | 52, 40, 46, 52, 46, 44 |

Most of the pause is the game's own pacing, which no budget shortens: `x007_battle`'s turn start (the camera's ground
object flown from the last unit to this one, `x005_obj_move_to` / `x005_obj_wait_move`, then `s1st_frame_wait(2)`,
`s1st_load_wait`, the sprite reload, the support markers, X011's status window and two more one-frame waits: 13 game
frames), `x007_ai_turn`'s waits around the move range (3 game frames), and the AI's own one-frame yields inside
`x012_ai_turn` (`x012_ai_set_points` waits a frame first, `x012_ai_choose` a frame before each strategy class it
tries, the target scans a frame every 4 candidates: 6-9 game frames). The counted work spanning V-blanks is 0-18 of
the 1x pause (7.6 on average): the decision's scans of the records (`x002_record`, `x002_flag`, `x002_nibble` from
X012), `x012_unblock_all`'s `x012_cell_unblock` over the map, the path costs (`x012_cost_fill`'s `x012_step_cost` /
`x012_step_cost_diag` / `x012_q_push`) and X012's field reads (`--profile` while flag 0x248 is set: 36 % of the
decision's cycles; the frame wait's empty function 38 %, SGL's drawing and 1ST's frame tasks 24 %). On the Saturn
(Beetle) the pause is longer still: its CD loads the unit's sheet (PC at once) and its CPU takes longer than the
counted model for the same work. A budget of 4 takes 7 of the 1x pause's V-blanks away (13 %), 8 and 16 one more.

**Heavy scenes: game frames over their period** (SGL's period, 0x060FFC12; one frame = `sgl_frame_synch` to the next):

| Budget | S3 battle 1, 7,000 frames AI vs AI | S3's crowded battle (31.1, 36 against 47) with Blaze 4, Freeze 4, Tiamat, Hell Dragon, Thanatos (P5's effect macro) |
|---|---|---|
| Beetle | 462 of 3,011 (15.3 %), 1,253 V-blanks lost, longest 60 | (Beetle can't take the editor route: §15) |
| 1 | 339 of 3,225 (10.5 %), 860 lost, longest 33 | 1,236 of 4,883 (25.3 %), 1,960 lost, longest 35 |
| 2 | 182 (5.4 %), 413 lost, longest 19 | 107 (2.2 %), 291 lost, longest 23 |
| 4 | 74 (2.2 %), 201 lost, longest 17 | 27 (0.5 %), 121 lost, longest 17 |
| 8 | 71 (2.1 %), 186 lost, longest 13 | 17 (0.3 %), 81 lost, longest 14 |
| 16 | 84 (2.4 %), 190 lost, longest 14 | 11 (0.2 %), 70 lost, longest 13 |

What stays at 8 and 16 is not CPU: multi-frame waits (`s1st_frame_wait(n)`, `s1st_load_wait`) between two synchs.

**Host cost** (headless, the game's thread alone, on a machine running other jobs): with the skip the battle's cost
is flat (S3 battle 1's run with its control channel: 44, 43, 45, 50, 62 s at 1, 2, 4, 8, 16; before the skip 43, 65,
93, 140, 236 s); the films are not (the title films, 12,300 frames: 4.5, 6.8 and 15.8 ms a V-blank at 1, 4 and 16,
against 16.7 ms of real time a V-blank).

**In the window** (the opening film from power-on, 3,000 frames, 60 Hz locked, `p5close/window/load.py` with the budget
in its sf3pc.ini, the machine at 98-100 % CPU from other jobs): 1: 1 frame missed of 2,900, the game's work 3.0 ms
(99th percentile 4.4); 4: 1 missed, 2.6 ms (7.7); 16: 20 missed and 43 shown twice, 12.9 ms (27.1, over the 16.7 ms a
V-blank lasts). No audio underrun in any.

**Films and music.** The film player paces its pictures by the free-running timer and the sound runs per line, so
both keep real time at any budget: the title films (`p5_media/macros/films_attract.txt`) at 4 and 16 decode the same
pictures in the same order as at 1 and on Beetle (F33OP 1,445 pictures in common with Beetle, its second pass 667,
SEGALOGO 38), each within 3 frames of 1x's timing; their sound is the same sample for sample as 1x's over both films
(96 s and 45 s), shifted by the earlier start (the boot's loads take fewer frames). The game's timed waits were read
for loops that would end sooner: the frame waits count frames (`s1st_frame_wait`, `s1st_sound_flush`, the jingle and
fade waits), the V-blank-in handler's waits use the free-running timer, the DMA end waits and CD commands end at once
at any budget; none counts passes against time.

**Nothing breaks at 4.** The runner's quick set at 4 (`Work/sf3pc/cpubudget/runs_b4.json`: `--cpu-budget 4` added to
each): all PASS, no fault (the opening's battle 1 AI vs AI lost at 38,316, the Destonia walk, battle 13.4 AI vs AI to
its budget, 10 against 21 standing, the hang detector's own check still a hang). Chapter 2's story stretch at 4 (Ch2
SFORCE33_14 to 70.1, battles 8-11): PASS, the same 20 steps as at 1 (the same forced move to battle 10), no fault. The
nightly's boot at 4: the title at frame 6,145 and the attract loop round at 14,434 (1x: 6,173 and 14,467), no stop.
Chapter 2's start to battle 8 against Beetle (`cmp_story_ch2`, story rules): equal to the end (PC 18,503 / Beetle
19,641) apart from two stretches that part and meet again, as at 1.

**Parity at 4.** Against Beetle with the same rules (p5_story from the player's Ch1 save SFORCE33_01, battle 1 AI vs
AI, 12,000 frames, `--logic`, `--compare`, M2's rule): 1 and 4 alike: equal (the start-up stretch parts and meets
again at the Continue) up to the same state, the first hit's damage (monster 0x85's HP: Beetle 0x11, PC 1x 0x13, PC 4x
0x14) with SGL's random state already apart: drift. From power-on the start-up's rolls (X002's new-game records,
rolled by `x002_new_game` over several frames) span 4 frames at 4 instead of 10 (16 on Beetle), and `sgl_frame_synch`
steps SGL's random state once a frame, so they draw other numbers: the records rolled at power-on differ while the
game state, event flags and monster records follow Beetle's (the nightly's boot log at 4 against its reference). A new
game's rolled stats come out otherwise than at 1x, by the same rules. For the same reason the anchored replay
(`lockstep_input.py`, whose anchors carry those records) can't follow a PC run at a budget over 1 from power-on:
Beetle waits at the title; compare such runs with the story rules.

**Test hooks** (test only, `sched.cpp`): `--fn-log FILE --fn ADDR[,...]` (each entry of the listed functions: the
frame, the line, the address) and `--profile FILE[@ADDR:MASK]` (the counted work in Saturn cycles by the function
entered last, while the byte at ADDR has a bit of MASK set; entries per function).

**The default is 4 in play (27 Nov 2026, branch `opts3`).** The owner answered the sheet's row 4 with 4 (DECISIONS.md,
26 Nov 2026 round 3): `CPU_BUDGET_PLAY` in `p0/src/main.cpp` is 4; the command line and the ini's key still win, and an
empty key follows the default. Headless runs stay at 1. The program prints its budget at the start: `CPU budget 4 (the
game's counted work at 1/4)` in the window, `CPU budget 1 (the Saturn's)` headless (checked: a window run of 300
frames printed 4, a headless one 1).

### Quick enemy turns (`--quick-enemy-turns 0|1`, `[run] quick_enemy_turns`; 27 Nov 2026)

The owner's answer (DECISIONS.md, round 3): an option dropping the AI's own one-frame pauses, on by default, not in the
later Base profile, with the timing parity rule that a change whose only effect is on the random draws is acceptable.
**Default:** on in play (`--quick-enemy-turns` over the ini's key over 1); off for every headless run, the tests and
the nightly (the command line only). The program prints `quick enemy turns on` when it is on.

**The Base editions (15 Dec 2026).** The launcher writes the key whenever a profile is used or launched
(`tools/installer/pcapp/core.py`, `quick_turns_value` and `remember_quick_turns`, called from `remember`): `0` when the
profile's edition is a Base one (the templates `base-edition` and `base`), empty for every other edition (Definitive,
the standalones and Enhanced: the program's default, on). Both start paths read it: the launcher's Launch and starting
`sf3pc64.exe` directly, which takes the last profile through `sf3pc.ini`. A value the player typed into the key is kept
(the launcher remembers its own last value in `launcher.json`'s `quick_written` and logs `launcher.log.quick_kept`).
The check: `sf3pc64.exe INSTALL --config INI --play-settings` prints what a play start resolves (`play settings: a play
start, quick enemy turns N, CPU budget N`) and stops before any window (a refused start goes to the console, not a
message box). On R6's test program: key `0` gives 0, empty 1, `1` 1, no key 1, and a `--headless` start 0. The
launcher side is test 53's two quick-turns checks.

**What is skipped.** `p0/src/quickturns.cpp`: the platform takes 1ST's frame wait (`s1st_frame_wait`, 0x060111C0) as
its own function (`disp_hle`, as the CD's GFS copy is) and asks who called it. Only a wait of 1 frame made from inside
`x012_ai_set_points` (0x06070688, its first act), `x012_ai_choose` (0x06077DA8, before each strategy class it tries)
or `x012_ai_wander` (0x060782DC, one every 4 candidates of the target scans) returns at once; every other call (the
camera's flight, the status window, `x007_ai_turn`'s waits around the move range, `x012_ai_random_strategy`'s and
`x012_ai_action_slots`' own waits, every wait outside X012) and every call with the option off goes on to the game's C.
The caller is found by the host return address: the program has no unwind tables, so `dispatch.cpp` gives each
function's end as the next higher start among the units' functions (`disp_fn_next`), and the wait's return address
lies between a caller's start and that end or it does not. The game's C is untouched. The addresses are S3's X012;
S1, S2 and the PD place X012 elsewhere and the option does nothing there until their addresses are added.

**What a skipped wait would have run:** the frame's own work (1ST's level 0x100 jobs, SGL's frame synch and drawing, the
pads' edges). The game's frame counter and SGL's random state (stepped once a frame) take fewer steps, so the battle's
later random draws come out otherwise: the drift the owner's rule allows, as the CPU budget's.

**Measured** (S3's first battle, scene 4.1, from the player's Ch1 save, AI vs AI, the same six enemy turns as the table
above, units 0x83, 0x85, 0x84, 0x80, 0x81, 0x82 in that order on every run; V-blanks from the turn's start to
`x007_unit_walk_path`; `Work/sf3pc/opts3/ai_pause.py`):

| | per turn | mean start to the walk | the decision (`x012_ai_turn` and a wait) |
|---|---|---|---|
| Beetle (earlier table) | 64, 63, 51, 58, 64, 83 | 63.8 | 25.3 |
| budget 1, option off | 58, 52, 47, 54, 53, 62 | 54.3 | 22.3 |
| budget 1, option on | 45, 46, 39, 43, 39, 47 | 43.2 (0.72 s) | 11.0 |
| budget 4, option off | 52, 42, 46, 52, 46, 46 | 47.3 | 15.3 |
| budget 4, option on (the play default) | 39, 36, 38, 38, 31, 30 | 35.3 (0.59 s) | 3.3 |

The turn start's 26 V-blanks to `x007_ai_turn` and the move range's 6 are unchanged (the camera's flight, the status
window and the waits around the move range stay). Skipped in the 8,591-frame runs: 151 of 2,679 frame waits at budget
1 (25 in set_points, 114 in choose, 12 in the scans) and 142 of 2,810 at budget 4 (24, 109, 9): about 12 a turn.

**Against Beetle** (`tools/p5_story.py --compare`, the story rules, the Ch1 save, 12,000 frames, option on): PASS, no
fault, at budget 1 and 4. Both first differ where they did without the option: the first hit's damage on monster
record 0x85 (Beetle 0x11; the PC 0x13 at budget 1 without the option, 0x0C with it, 0x14 at budget 4 with it), with the
random state already apart (M2's classification: drift). Before that hit the actors, targets and actions are Beetle's
(at budget 4 the first difference is at the frame it is on Beetle: 2,946). `m2_runs.classify` names the first
difference only; after a different damage roll the courses part, as they do at any budget.

### Film start delay (the CD model; 27 Nov 2026)

See §15 (films). The CD block holds a film stream's first sector back by the Saturn drive's buffering time, 34
V-blanks, when the drive reads at once (`FILM_DELAY_FRAMES` in `cdblock.cpp`; `--film-delay N` sets another, 0 none:
test only; `--cd-speed`, which models the time itself, adds none).

## 18. P6, early: SF3Sync's builder images as the PC's input (26 Nov 2026, branch `p6-early`)

Report: `Work/sf3pc/p6early_report.md`. P6 proper waits for the Saturn side's banks' layout (one bank or three); this is
the groundwork that doesn't: the Definitive Standalone S1 and S2 images SF3Sync's builder makes run on the PC, from the
same SF3Sync commit as the PC's build, and are compared with Beetle on the same image.

**What such an image is** (the builder's `definitive-s1` / `definitive-s2` recipes, `tools/builder/recipes.py`
banks_run, over `tools/decomp/banks_build.py`): the player's S3 disc with the scenario's files added. 1ST and all 34
engine modules are compiled with the image's switches (77 for the Definitive template) and **laid out afresh**
(`relink_modules.py`: functions one after another, 617 of 1ST's 762 at a new address, the pins kept or reached through a
jump left at the old address, the export stubs and the words in the files' own data rewritten); the scenario's scene
files are built from its own C and relinked as well (S1 159, S2 196 of 197); the scenario layer (`banks.c`) is linked
normally at 0x06024620; nine modules have a scenario build of their own (`_S1X007.BIN` ...: the same code with the
scenario's tables, S1's transplanted SH-2 battle code after X007's and X013's); EFFECT.BIN's blocks a switch touches
are rebuilt (packed, ORIG addresses kept); the sound driver is built from its C. Its build record
(`IMAGE.sf3sync.json`) names the template, the mods, the switches and the scene files rebuilt.

**Why not the switches alone.** The PC's 124 runtime switches (`sf3_opt_X`) cover the 32 `OPT(X)` sites; the game C
has 532 `#if OPT_X` lines, so a switch's code is still compiled in or out (the source transform is P8's). And a
relinked file's functions are not at their ORIG() addresses: a call through an export stub, a task or callback word
in the file's data, or a number in the image's own code names the new place, where the PC registered nothing or
another function (198 such collisions in the modules, 575 in S1's scene files). So the program is **built for the
image**, as the image itself was built:

| Step | Where | What |
|---|---|---|
| The image's units | `m3/tools/image_units.py IMAGE.cue --out DIR [--from-disc FOLDER]` | reads the build record, the builder's work folder beside the image (`build_work/<name>`: its copy of the code, every stage's flags, the relink manifest and maps, the layer's map, the bank report) and the folder the builder made from the player's discs; runs `m3/tools/units.py` over the image's copy (SF3SYNC_ROOT = the copy, SF3_WORK = that folder) and changes each unit to what the image has: its compile flags (the relink's flags.txt and BANK_TITLE_SCENE for the modules and 1ST, high1st's or cart1st's 1ST with its directory flag, the scenario's scene flags, none for S3's own scene files, the switches for the effect blocks, the layer's own ids), its layout (below), its file(s) on the image with their size and CRC-32. Checks: the record's switches give the build's flags; each relinked unit's function list equals the image's (only 1ST's PC-only runtime helpers and X018's config table, a HELPER data object, differ) |
| Layout | `m3/tools/ir_m3.py --layout` | a relinked unit's dispatch table and every value naming one of its functions take the image's address (the map), pinned ones keep the old address too; numbers in a module's C naming its own functions are written FN() as the relink does (`relink_modules.symbolise`, imported) and every FN() is a symbol at the function's new place (-DFN_LINKED); a grown scene file's variables move up as relink.py's GROW moves them; the layer's functions and data are where its map says (its state stays in Saturn memory, in the file's bytes). The entry probes keep the ORIG() address, so traces, `--stop` and the seed points name functions as before |
| Program | `m3/build.py --image DIR` (SF3SYNC_ROOT = the image's copy) | each unit with its own flags; the registry has a row per file holding the unit's code (X007.BIN and _S1X007.BIN), no DATA_AT bytes written over a load (the image's files hold theirs), the image's switch values as the runtime flags, `pc_image_remap` (1ST's moved functions) and `pc_image_alias` (S1's engine functions SF3X's port put in cartridge RAM, 0x02718xxx, which S1's scene files name, and where the image has them: the transplant in X007 / X013, the layer's stubs) |
| Platform | `dispatch.cpp`, `bios.cpp`, `cdblock.cpp`, `main.cpp` | `img_fn(ORIG)`: the 1ST functions the platform names by address where the image has them (main 0x0601019C, GFS's CPU copy 0x0601D7D0, the hooks of 0x0602137C and the runtime helpers); aliases applied in `pc_fn`; the start's message for an image whose 1ST isn't the build's names the image |
| Tools | `p0/tools/lockstep_pc.py` (emu_fn), `lockstep_input.py`, `tools/p5_story.py`, `tools/m2_runs.py` | `SF3PC_IMAGE=DIR`: Beetle's watches (the start-up's seed point X002 0x0602BBB4, `--seed-fn`) at the image's address; `p5_story.py --disc CUE --standalone` (the scenario's own title and new game; story battles from the scene table), Beetle's seeds at each entry of the seed point written (`emu_seeds.txt`), `--force-battle-at SCENE` / `--force-battle-after N` (the next story battle by P5's logged forced move); m2_runs: a run's own `exe`, `disc` and `image` |

The original discs' path is unchanged: without `--image` the registry has no remap or alias, `img_fn` is the address
itself, and the nightly passes as before.

**Found on the way** (PC side, fixed): a platform hook at 0x0602137C (the SCU mask's routine, C since pc-ground-1,
moved by the relink) stood over the function the image put there, and the SCU mask copy took an address as a mask:
V-blank-in masked, 1ST's load queue never ran. The layer's residency spanned its state, where the bank files load:
its own file's load ended it and its stubs ran as SH-2 code. The jumped pins (87 in 1ST) are in the manifest's `jumps`,
not `pinned`. The sound program's name check printed the image's raw bytes, which broke a tool's decoding.

**The installed folder (P7) takes the same seam.** The installer runs the port and bank tools once (ARCHITECTURE "CD
and files"); their output replaces the disc. The PC needs from it what image_units.py now gathers from an image: per
file, the unit whose code it holds, its flags and its layout, and the bytes' CRC; per install, the switches. Nothing on
the PC forces a relink (no room limits), so the tools can write those files in the ORIG layout (the packed builds: every
ORIG() entry callable) and the layouts are empty; the record the installer writes takes the place of `units.json` /
`image.json`, and until P8's runtime switches the program is built for the profile as here.

**Results** (images built by the builder from the 50aff43b export, the program from the same export):

| Check | S1 (Definitive Standalone, 77 switches) | S2 (the same template) |
|---|---|---|
| Images (the builder from the export, `definitive-s1` / `-s2`, its defaults; discs: the translation's S1, S2, S3) | 25 min; 50 S3 files replaced, 627 added | 23 min (the first's caches); 50 replaced, 652 added; 1ST with the directory table from 0x0020B800 (high1st) |
| The program for the image (image_units.py + `m3/build.py --image`) | 274 units (1ST, 34 modules, the layer, 69 effect blocks, 159 S1 and 10 S3 scene files), 20 aliases; 80-110 s | 312 units (196 S2 scene files relinked, 1 packed) |
| Boot, headless, no input | the film, S1's own title (2.1) at frame 58, the attract; the kept SH-2 code the original disc's (7 entries) | the same, S2's title |
| Lockstep from power-on, no input, 9,000 frames (`lockstep_pc.py`, SF3PC_IMAGE) | equal apart from the start-up reset's halfway states (11 Beetle states against 9), as S3's | the same |
| A new game to the first battle and its end, headless (`p5_story.py --standalone`) | 38.1, 39.1, 40.1 (the opening, English text from the translation's banks); battle 1 (scene 6) by the forced move once the player has control in 40 (the rules found no way to it: the town's exits always lead somewhere); AI vs AI to its end in 6,700 frames: lost (Synbios alone, the opening's joins not made), the church 44.1; no fault | 46.1, 47.1; battle 1 (scene 7, the ship) by the story at frame 14,105; AI vs AI to its end (back to 47); no fault |
| The same against Beetle (the same rules, Beetle's seeds, `--compare`) | equal through the boot, the new game, the opening, the forced move and 2,600 frames of the battle; first difference PC 32,255 / Beetle 34,527, character record 1 +0x7C, the random state parted before it: **drift** (M2's rule); both lose, both end in 44.1 | equal through the opening into the battle; first difference PC 14,237 / Beetle 15,871 (132 frames into it), record 0x14 +0x7C, random state parted: **drift**; both end the battle by the story (47.9 / 47.3) |

Where the random state parts: right after each seed point (the boot's and the new game's start-up rolls take
Beetle's seed), SGL's random number steps once a game frame and the two machines' loads take other frame counts, so it
differs from the next load on; the logic stays equal until the battle's AI draws from it. The AI's choices then follow
other numbers: the drift the rule allows.

Sound on these images (27 Nov 2026, branch `img-sound`; `Work/sf3pc/imgsound_report.md`): the sound program on an
image is the driver the builder built from its C with the image's `FIX_SND_*` switches (gcc, m68k), so its bytes are not
the original's: no 'Ver-2.2.0' at 0x1020, the tables (pitch, squares, curve, presets, fade tables, the 'SEGA' tag) at
the build's own addresses (`SOUND.ENV.syms.json`). The native driver is built to match, from the same C:
`image_units.py` records the image's driver in `image.json` (`sound`: the built SOUND.ENV, its symbol file, the
`FIX_SND_*` switches), `m3/build.py --image` hands it to `runtime/audio/drv/build_drv.py`, which compiles the driver C
with those switches on (the way each game unit gets the image's flags), takes the data items' addresses (the same
`drvdata.py` items) from the symbol file instead of the original's, and writes a `DrvProfile` into `drv_reg.cpp`:
`image = 1`, the CRC-32 of SOUND.ENV from 0x1000 to the first variable (`drv_midi_log`: the text and the read-only
tables) and the tag's address. `drv::image_ok` then recognises the image's driver by that CRC (and the 'SEGA' tag, the
reset vector 0x1000) instead of the version string, and the native driver runs; a SOUND.ENV that is not this image's
(another build, the original's) still gets the idle program or the silent stand-in. Without `--image` the profile is
`image = 0` and everything is as before (the nightly passes; the original discs' driver is recognised by the version
string, its tables at the original's addresses).

**Measured against Beetle on the same images** (`Work/sf3pc/imgsound_report.md`; `tools/drv/audio_bands.py` for the
octave bands, `tools/drv/audio_cmp.py` for sample comparison, `p5_story.py --wav` and `beetle_audio.py` for the WAVs):

| | S1 | S2 |
|---|---|---|
| The film's sound, 13 s | 19 of 19 windows (0.5 s) sample for sample | 23 of 24 (one at the cut) |
| The title's sounds, no input (S1 12.5 s, S2 29 s) | 19 of 19 windows identical, 0.00 dB in every octave band | 58 of 58 identical, 0.00 dB |
| The film going on, 60 s | 119 of 119 identical | 120 of 120 identical |
| The opening's music and effects (story run), per octave band | 0.68 dB worst band over 50 s | 0.86 dB over 60 s |
| Battle 1's music and effects | 1.09 dB worst band over 30 s | 2.23 dB over 30 s |
| The driver (the recorded command stream, the image's own 68000 driver in SF3Sync's m68kemu against the native build: every tick's chip writes, host interface, work area) | equal, 276,000 ticks (368 s, 695,395 chip writes, 8,051 key-ons) | equal, 225,000 ticks (300 s, through the battle: 665,984 chip writes, 11,063 key-ons) |

The idle stretches (both sides play the same events in order) are sample for sample, better than S3's sequenced music
(S3: spectrum within 0.1-0.5 dB, waveform not equal). The story runs part in time (the PC's CD reads at once, the
story's rules act on frame counts), so their stretches compare the spectrum with effects' timing shifted: the S2
battle's placement locks poorly (envelope correlation 0.31), its 2.2 dB is partly that; the driver and chip proofs
above are the exact ones. A macro-driven opening and battle on both sides (waits on game state, as P5's media macros)
would give sample-aligned stretches; not built. S1's battle is outside the bench's stream (368 s of 552).

### 18.1 P6 next: the build record, the PD, the player's S1/S2 saves (27 Nov 2026, branch `p6-next`)

Report: `Work/sf3pc/p6next_report.md`. Since SF3Sync's request 21 (26 Nov) a build record (`IMAGE.sf3sync.json`) has
`build`: the SF3Sync commit (none when the builder ran from an export, as ours do), the SHA-1 of the C the image was
compiled from (`decomp_sha1`: the build copy's decomp/, which is the commit's plus the layer's `banks_map.h`), the
work folder (`banks`, `banks_rel`), every stage's flags (`stages`: the -D flags on top of hybrid.py's own) and every
built file on the image (`files`: stage, layout relinked | packed | linked | driver | disc, the build it came from,
the bank step's copy when it changed words afterwards, its map, the SHA-1s).

**image_units.py reads the record** (`main_record`; the work folder only for a record without `build.files`, or with
`--work-folder`):
- the C: the read-only export of the record's commit (`--src`, default `Work/sf3pc/sf3sync_src/<commit>`), else the
  export whose decomp/ with the layer stage's `banks_map.h` has the record's `decomp_sha1` (checked either way; the
  map goes to the units' `include/`, so the export is never written to);
- per file: its unit by the build it came from (`1ST.BIN`, `X0nn.BIN`: the module; `pd_own`: the PD's own X026 /
  X032 / X044; `X1*.BIN`: the scene file of the stage's disc), its flags from its stage, its layout from its map (a
  relinked module's `<file>.map`: every function's old and new address, the pins = kept in place plus the `jump at`
  lines; a scene file's relink map; an overlay's nm map), several files of one unit as its rows (`_S1X007.BIN` after
  `X007.BIN`); the 1ST of `modules_high` / `modules_cart` is just its stage now, `BANK_TITLE_SCENE` its stage's flag;
- checks: each file's bytes against the record's SHA-1 (a mismatch is reported, not fatal unless a quarter of the
  files differ: see below), each map's SHA-1, the record's switches against the engine stage's `-DOPT_` flags, the
  driver stage's FIX_SND switches against the record's;
- **the HQ bestiary in C** (`ov_bestiary`, `_S1X004.BIN` / `_S2X004.BIN`): bestiary.c linked normally at 0x06078000,
  its stage's flags (the switches, OPT_HQ_BESTIARY, BST_X003_GLYPH / BST_X017_ICON: both pinned in the relinked X003 /
  X017), its 24 functions and 22 data where `bestiary.map` says (fn_at / data_at, as the layer), resident over its
  code, constants and data block (9,856 bytes on S1: up to its first .bss symbol; its state lies in the file's
  padding). The HQ map built with it (`_SM00AF.MPD`, `_2M0129.MPD`) has no code: no unit;
- layout `disc` (the PD's EFFECT.BIN: the PD disc's blocks with 1ST's addresses re-pointed, no C) and files whose unit
  has no C run as SH-2 code, listed.

The record path gives the same units as the work-folder path on the same S1 image (`--work-folder`: every unit's
file, size, CRC, base and layout equal; flags equal but the effect blocks', which now carry their stage's two
non-switch flags `BANK_OWN_TITLE` and `SPEC_BLOCK_FILE` as the build did), plus the bestiary.

Found on the way: the S1 record's SHA-1 of five HQ scene files (`_SS01CD`, `_SS01DC`, `_SS01E7`, `_SS01FB`,
`_SS01FD`: the voice file's only readers) is the file before the image's space step, which trims the voice file and
rewrites their voice table (18 bytes each) after `image_files.json` is written; data words, so the units take the
image's bytes (a request to the Saturn session). m3/tools/rt_model.py's switch list missed switches whose `#ifndef`
comment runs on over lines (06db4e78's MENU_DIFFICULTY, MENU_INSTANT_TEXT, MENU_SOUND_MUTE: the image build stopped,
"the preset names switches options.h does not define"); fixed there and in tools/idsites/cfront.py.

**Images and programs** (the builder from the 06db4e78 export, sf3sync main, its defaults, into `Work/sf3pc/p6next`):
S1 20 minutes, 88 switches, 275 units (+ the bestiary); S2 22 minutes, 313 units (1ST from modules_high); every unit
eligible on its image (S1 284 rows, S2 320). The PD: the Saturn's nightly image
(`Work/nightly/2026-11-26pcreq21/img_pd`, a builder-format record, commit a5cea6b3, the JP PD disc), the C exported
from that commit: 64 units (1ST and 31 modules relinked, the PD's X026 / X032 / X044 packed, 28 PD scene files: 26
relinked, 2 packed; the layer), all eligible.

**The PD on the PC.** Its boot: no title scene and no file menu: scene 0, 14.4 (X1HNSNOP), 27.1 (X1OPPREM: the
logos, the title page, Start, Mode Select). The Special Battles take an S3 save from the backup memory as the party
(the hub imports any SFORCE3 file but the PD's own and the backup data), so the run's "new game" is the player's S3
save (`InternalBackupRAM - Sc3 Complete.bin`, SFORCE33_01, the original disc's) through the hub.
`tools/p5_story.py --pd` (`Story.boot_pd`, every step on the game's state): at 27, Start on the title page, then the
top right panel (Right, Right, A); in the hub (23) A every 62 frames through its lines, the file list and X033's new
game (14) to "Select the members of your force" (message 0x9AF) and four A more; B, and A at "Are you prepared...?"
(0x9B0): Special Battle 1 (scene 4). The SF3Sync proof's pad names are libretro's (its "B" is the Saturn's A).

| Check | PD |
|---|---|
| Boot | Mode Select at frame 53 (the PC's CD at once; Beetle 377) |
| The Special Battles from the save | the hub (23.1) at 2,573, member selection, Special Battle 1 (4.4, X1BTLP01) at 4,053 |
| Battle 1 AI vs AI | to its end in 19,900 frames: the force fell (enemies left standing), back to the hub (23.4); no fault |
| Against Beetle (same image, same rules, Beetle's seeds) | equal from power-on through Mode Select, the hub, the save's import (the PD's X032 in C), X033's new game and the member selection (the PD's X026 in C) into the battle; first difference PC 4,255 / Beetle 5,290 (200 / 555 frames into it) in the turn order (GS +44: keys and the random draw), SGL's random state parted before: **drift**. Seeded, both win by the forced win (5 enemies) and go on to Special Battle 2 |

One warning: at frame 78 in Mode Select, `s1st_decompress` (0x06012FF8, entered after X006's x006_texanim_init and
x006_flag_groups_init) reads 0x00010000 and 0x00010004 (the BIOS area; the PC answers 0, a Saturn its BIOS's bytes):
X006's texture animation with a data base of 0 on X1OPPREM's map; the game C's, to the Saturn session.

**The player's S1 and S2 saves.** The unified save converts an original file (`su_load` -> `su_widen`) before X002
reads it; on the PC an original continues as on a Saturn. The player's cartridge dumps (`Work/saves`, SSF's
`ExternalBackupRAM`) imported into each run's own save folder (`--import-saves`, one record), the image's own title,
Start, the file menu's Continue, the file:

| | S1: SFORCE31_04 (12,904 bytes, word 0xF310, scene 44.1, after battle 1) | S2: SFORCE32_04 (16,248 bytes, 0xF321, 54.1, Saraband's church after battle 1) |
|---|---|---|
| Continue (PC) | the file's scene 44.1 at frame 1,710 | 54.1 at 1,670 |
| To the next battle | battle 2 (scene 7) by the logged forced move (the rules found no way from the church), AI vs AI, a forced win after 30,000 frames, on to 54.3; no fault | out to 52.8, battle 2 (scene 8, Balsamo) by the forced move, AI vs AI: the force fell, back to the church 54.1; no fault |
| Beetle loading the same save (`--force-battle-at` the save's scene, both machines) | equal from power-on through the title, Continue, the loaded (widened) file, the church and the forced move into battle 2; first difference PC 14,376 / Beetle 16,516 (11,300 / 12,250 frames into the battle), character record 2 +0x7E, random state parted: **drift**; both win by the forced win, 54.3 | (not a battle: the forced move at the church's first control set scene 8 while the priest's menu was open, and both machines stayed in that menu, equal; the test's move, not the game) |
| A battle save, S2 SFORCE32_05 (8.1, battle 2 in progress) | | Continue loads the battle (8.1 at 1,670), AI vs AI, the forced win (8 enemies), on to 62.1; no fault. Against Beetle: equal from power-on through the load of the battle; first difference PC 1,931 / Beetle 3,245 (261 / 730 frames into it), character record 0x16 +0x7C (a cell), random state parted: **drift**; both end the same way (62.1) |

Beetle continues the same files with the same rules (the save under the image's name, the backup memory cartridge):
our tools do load them (the Saturn session's own check started a new game: its harness). The equal stretch includes the
load, so the PC's widened records (`su_widen`: the 60 characters, the game state, the flags) are Beetle's.

```
python -I m3/tools/image_units.py IMAGE.cue --out UNITS [--src EXPORT] [--from-disc BUILDER_DATA/from_disc/KEY]
SF3SYNC_ROOT=<the C: the export> python -I m3/build.py --image UNITS --out BUILD
SF3PC_IMAGE=UNITS python -I p0/tools/lockstep_pc.py beetle IMAGE.cue EMU.logic --frames 9000   (then pc, compare)
SF3PC_IMAGE=UNITS python -I tools/p5_story.py OUT --exe BUILD/sf3pc64.exe --disc IMAGE.cue --standalone --new-game ...
SF3PC_IMAGE=UNITS python -I tools/p5_story.py OUT --exe BUILD/sf3pc64.exe --disc PD.cue --pd --save S3SAVE --record SFORCE33_01 ...
python -I tools/m2_runs.py OUT --only p6_s1_battle1,p6_s2_battle1,p6_pd_battle1,p6_s1_save,p6_s2_save [--beetle]
```

## 19. P8, first part: runtime switches at every switch site (26 Nov 2026, branch `rt-switches`)

Report: `Work/sf3pc/rtswitch_report.md`. Work files: `Work/sf3pc/rtswitch/`. One program now carries every switch the
original-layout C can take at run time: the PC's mod manager (later) sets the flags; `sf3pc64 --opt NAME[=N][,...]`
and `--opts FILE` (a preset, or an image's `.sf3sync.json`) set them for tests (`p0/src/switches.cpp`).

**The survey** (`python -I m3/tools/rt_switch.py survey`; `rt_model.py` finds the switches, 126 with the registry
headers' two, and the macros derived from them as each file sees them: 462 names, 597 definitions, 504 of them under a
switch). In decomp/ (the 68000 driver's C apart): 586 switch conditionals, 1,328 directive lines (options.h's 532
`#if OPT_X` lines plus the conditionals on derived macros, `#if CFG_HAS_CURSOR` ...): 126 are the switches' own
definitions; 310 sit inside functions (217 whole statements, 43 with declarations, 48 an expression's or a statement
head's part, 2 with case labels); 35 groups of macro definitions; 82 file-scope groups (25 definitions, 53 with ORIG()
functions, 4 includes); 28 DATA_AT() data; 3 inside a structure or a data initialiser; 2 `#error` value checks; 3
compare a value (`OPT_X < 0`, `== 5` through EMS_INSTANT and the like are the derived macros'). The driver's C: 9 more
(FIX_SND_*). Code lines naming a switch or a derived macro: 1,577, in 678 functions.

**The transform** (`m3/tools/rt_transform.py`, run by `m3/build.py` on its copy, DIR/rt; SF3Sync's decomp is never
edited; DIR/rt/rt_sites.json lists every site's disposition):

| Site | On PC |
|---|---|
| A switch's definition (options.h) | `#define OPT_X ((int)sf3_opt_X)`: every code use and every derived macro reads the flag; a switch left in a preprocessor condition would not compile, so none is left by mistake |
| Whole statements in a function | `if (C) { ... } else { ... }` (C the condition as C; builder names folded: an undefined name is 0, a default `#ifndef M / #define M 0` its number, any other defined name through a helper the preprocessor sets at the site) |
| Anything else in a function (an expression's part, a head, a declaration, a case label, a nested block's local) | the function written once per combination of its conditions the switches can produce (`NAME__rt<k>`, identical bodies shared), the function itself (its ORIG() address) picking one by the conditions' runtime values; macros merged in the same file whose conditions the key holds are pinned per combination |
| Macro definitions under a switch | one definition that picks at run time: `(C ? (a) : (b))`; a statement block `{ if (C) a else b }`; after `#undef`, the new body or the one before; a macro in one arm and a function of the name in another: the function `NAME__rtf`, the macro picks; a macro defined only under the switch is always defined and `defined(M)` is the condition |
| File-scope definitions | always compiled; an ORIG() function under a switch is **gated** (`ORIG_G(addr, gate)`, ir_m3's `@pc_gate_<unit>`, dispatch.cpp: used only while its gate holds, before the unit's own entry at that address, so off the address runs what it ran before); a function defined in several arms is each arm's behind one by its name; a header `#include`d inside an arm is gated at the include (below) |
| DATA_AT() under a switch | gated patches (PcPatch.gate): written over a load only while the condition holds (class On load) |
| `#error` on a switch's value (a range, a conflict) | the program **refuses to start** with its message while the condition holds (below) |
| `_Static_assert` on a switch's value | left out (the values are runtime flags; listed) |

Coverage in the program (decomp/ and the driver, 534 conditionals at the transform's level): 122 switch definitions,
94 sites as `if`, 155 sites in 66 functions written per combination, 87 file-scope groups compiled always (52 with
gated ORIG/DATA_AT, 17 with merged macros, 2 with a function per arm), 2 value checks and 8 static checks left out:
**470 runtime**; 60 decided by the compile-time switches below or by the builder's own defines alone (the same arm
for every runtime value, so the preprocessor keeps them); **6 compile-time**, each listed in rt_sites.json: three heads
whose arms differ only in Saturn placement or GCC attributes (x002 0x06038600's HELPER, x013's snow helpers: the same C
on PC), x014's PD battle-tint rows (a data initialiser), x014's `x014_model_scale_of` and `x014_monster_model` under
WIDE_MONSTER_IDS (an arm ends in a function's head, its body after the `#endif`). The units' generated sources (scene
files' and effect blocks' library copies) add 65 (41 runtime, 24 decided by compile-time switches). 26 gates.

**A header included inside a switch arm** (rtgate, 4 Dec 2026). The group stays "always compiled", but what the header
writes follows the switch too: before, only the lines of the .c file itself in the arm were gated, so x019.c's
`#include "x019_crit.h"` under OPT_ENEMY_CRITICALS wrote its 97 `DATA_AT` bytes (Critical Hit on 11 enemy records in
story_ch4) with the switch off. Now `rt_transform.py` (`gate_includes`) puts `#pragma push_macro` / `#undef` / `#define
DATA_AT(a) DATA_AT_G(a, gate)` (the same for `ORIG` and `ORIG_KEPT`) around the `#include` and `#pragma pop_macro` after it,
so every use the preprocessor reaches inside it (the headers it includes in turn too) is the gated form, with the gate of
the arm (nested arms' chain included). Stops the build (SystemExit, the file and the reason named) where gating cannot
be done: a header that writes a `.orig.`/`.data_at.` section name as a literal (the macros cannot redirect it), a header
with ORIG/DATA_AT under a switch of its own (the section would need both gates), a guarded header another file
includes too (the first inclusion decides for all), an include inside a function or structure with such a header, a
header that defines the macros and was not included before. A header that holds none is left alone; one the export
does not have (a builder-written `_gen.h`, `banks_map.h`) is listed as not seen. Every `#include` inside a switch arm
is a site of kind `include` in rt_sites.json (gated, none in it, today's arm only, not seen):
`python -I m3/tools/rt_switch.py transform --root EXPORT --out DIR --includes` prints them (decomp files only, no build).
`python -I m3/tools/rt_gate_check.py` is the unit check (a made-up tree; with clang the preprocessor's output).

**Start-up checks.** The game C's `#error` lines on a switch (options.h: HAGGLE_SIXTEENTHS 0 or 2-16, COMBAT_FADE_PCT
0 or 50-100, ENEMY_MOVE_SPEED 0-5, QUIET_WALCURAY 0-5, SELL_RETURN 0 or 75-100, ATTACK_AREA 0-2, SHOW_HIGH_HP with
HIDDEN_HP) were dropped by the rewrite and nothing replaced them. Now each is a C condition over the flags
(`rt_sites.json` `checks`; `m3/build.py` start_checks) in the build's opts.cpp `sf3_opt_conflict()`, and `p0/src/main.cpp`
calls it once every switch is set (the install's, then --opt/--opts): the program prints `refused: the options do not go
together: <message> [options: A, B]` (a box in the play start) and exits 1. The ranges are those options.h declares,
so a new value check in the decomp becomes a refusal by itself; a check under `#ifndef PLATFORM_PC` (the WIDE_* PC-only
one) holds on no PC build; one under another conditional stops the build.

**Implications** (optimp, 8 Dec 2026). options.h sets some switches from others after the defaults (`#if OPT_A && !OPT_B` /
`#undef OPT_B` / `#define OPT_B 1` / `#endif`): FIX_STATUS_CASTERS_ALL brings FIX_STATUS_CASTERS; CART_CODE_TEST,
EXTENDED_SPELLS and SKILL_TREE bring CART_CODE; TURN_STRIP_ANIM is off without TURN_ORDER_STRIP. The rewrite used to leave
these blocks compile-time at the defaults (never taken), so on the PC an implying switch alone left the implied one off.
Now `rt_model.implications` reads them from options.h, the transform drops the blocks (sites of kind `implication`), the
build writes them into opts.cpp as `sf3_opt_imply()` in options.h's order, and `p0/src/main.cpp` applies them once every
switch is set, before the start-up checks (`switches_imply` in switches.cpp names each switch they change on stderr:
`sf3pc: switch CART_CODE 0 -> 1 (options.h's implications)`). Every build has it (OPT(X) reads the flags in --preset and
--image builds too). Any other `#define`/`#undef` of a switch (outside its own `#ifndef` default and these top-level blocks:
in another file, under another conditional, with code or other directives in the block, a define without its #undef, a
name that is not a switch, a switch options.h defines only further down, an `#error` check above the block reading what
it sets) stops the build with the place named, so a form the flags cannot follow is never left at the defaults.

**Macro-only blocks** (optimp). A string per arm (FIX_LEVEL_LABEL's LV_LOW / LV_UP in bestiary.c and bprep.c: "L" or
"Lv") is merged as `(C ? "L" : "Lv")` when every use is a value inside a function (an argument, an assignment, a return);
next to another string, under sizeof or &, in an initialiser, a directive or at file scope it stays compile-time with
that reason. A helper an arm defines and #undefs inside itself (hp_display.h's HPD_C in the SHOW_HIGH_HP block) no longer
stops the merge of the group's other macros (HPD_CRAM and HPD_X011_TABLE followed the default arm before). A switch block
of macro definitions that still falls back to compile-time without a hand entry stops the build (since 9 Dec 2026,
`strict` in m3/build.py; the message names each block and the reason the merge refused it, as `rt_switch: compile-time
macro block ...`; rt_sites.json lists each site's `macros`): the game C is made mergeable, or the block is named in
rt_hand.json with the reason. Other callers of `transform_build` (the tests, rt_switch.py's own command line) only log it.

**The scene re-read skip stays off on the PC** (the owner, 9 Dec 2026, sheet S11: "just go with the most stable option
for PC"). 1ST's SCENE_REREAD_SKIP block (`s3/1st.c`, the RR_* macros and helpers in s1st_load_job and s1st_load_cb) is a
hand entry: the Saturn's drive is spared a 40-45 sector read of the leader's field sprite sheet, but the PC's reads
complete at once, so on the PC it would only add its checksum passes and a path no PC run has checked. The Definitive
preset still sets the flag; nothing on the PC reads it.

**Hand entries** (`compile_time` in the same file) name their `#if` block by its condition (`if`), with `next` (the start of the line after it) or `n` (which match) where the condition repeats in the file; `line` is only a hint, so lines added above a block do not break it. An entry matching no block, or several, stops the build with the entry named.

**Compile-time switches** (`m3/tools/rt_hand.json` "fixed", with the reasons): SCENARIO_BANKS (the layer's callers
name it by the image's link: banks_map.h's BANKSYM_*, SF3X's cartridge thunks with it off), BANK_BATTLES (the saved
campaign block's layout), SPLIT_BATTLE (its routines at addresses the builder passes), CONFIG_PAGE (the Saturn options
page's table and sizes are built from the switches it lists; the PC's own options replace it). `--opt` refuses them;
they need a program built with them (`--preset`, `--image`). (Since P6, §21, SCENARIO_BANKS and SPLIT_BATTLE are runtime,
and since `bdata`, §21.1, BANK_BATTLES: only CONFIG_PAGE is left.)

**Parity at the defaults.** A first build differed from today's by one frame at the new game (6,438 against 6,439):
1ST's Unbroken Music helpers name s1st_sound_pump's slot (`section(".orig.0x0601293C")`) and their always-true gate
put them before the pump in the dispatch; ir_m3 now gives a static function no gated entry where a non-static one has
the address (the table's own rule). With that, the function-entry trace to frame 6,450 is the same (21,387,702
entries) and the counted cycles are equal (2,895,602,882).

**The proofs.** (a) The nightly on the transformed build (`--skip-build`, `--runs quick`): PASS, boot (title 6,173,
loop 14,467), lockstep, funcdiff 0 new, the four runs as the last nightly's to the frame (battle 1 lost at 41,916; the
CD-stall self-test's hang at 39,279; battle 13.4 11 v 21). (b) `tools/rt_parity.py`: the Definitive template's
switches (the S1 image's record, 77, less CONFIG_PAGE: 76) compiled in (`--preset`) against the transformed program
with them set at run time (`--opts`), on the original S3 disc: power-on, new game, the opening and battle 1 AI vs AI
to its end (lost at 37,495 with these switches) **EQUAL**, 23,197 logic records; a story stretch from the owner's Ch2
save (Destonia HQ's talks, the port, the factory, battle 8 and on into scene 129) **EQUAL**, 15,485 records, the
unified save loading the original file in both. Not compared this way: CONFIG_PAGE (compile-time on PC); the six
FIX_SND_* (a `--preset` build's native driver is built without preset switches, build_drv takes them only for an
image's driver, so the compiled side lacks them; their sites read the flags in the transformed driver); the films
(FILM_*: their files are the ones the builder places); and every switch whose sites are only in S1, S2 or PD scene
files or the PD's modules (the S3 runs don't reach them: FIX_JULIAN_ITEMS, FIX_ELBESEM_ORB, FIX_STORICH_CHICKEN,
S1_HQ_BOOKCASE, PD_WATER_SHADOW ...): the same logic there is by construction, not by a run.

(c) The builder's S1 image doesn't run on the generic program (`--opts` with its record): it stops at the start, its
1ST.BIN is not the one the build's C stands for. What still needs a per-image layout: (1) the relink: 1ST, the engine
modules and the scenario's scene files are laid out afresh (617 of 1ST's 762 functions moved; export stubs, task and
callback words rewritten), so ORIG() addresses don't name the image's code and the residency check (the original
bytes' CRC) fails; (2) DATA_AT bytes the builder wrote into the files (the generic program writes gated patches over
original files instead); (3) the scenario layer, linked at the image's own addresses (banks_map.h) with ids passed as
-D flags (BANK_FILE_S1, BANK_BOOT, BANK_TITLE_SCENE), which is why SCENARIO_BANKS is compile-time here; (4) S1's
cartridge-address aliases and the scenario's own module builds (`_S1X007.BIN`); (5) the image's sound driver built
with its FIX_SND switches (its tables at that build's places). For the installed folder (the owner's plan: the original
layout): the installer keeps 1ST, the modules and the ported scene files in their ORIG layout (no relink: no room
limit on PC), writes no DATA_AT bytes into them, and the layer becomes a unit of the generic program with addresses the
PC build gives (a banks_map.h of its own) and its ids from the install's record; then SCENARIO_BANKS, BANK_BATTLES and
SPLIT_BATTLE can join the runtime switches. Not done here (P7's).

**Classes** (`m3/tools/rt_classes.json`, `rt_switch.py classes`): Live 63, On load 13, New game 50. From DECISIONS
(the capacity extensions: New game, always on) 7, from MOD_SYSTEM's own examples 9 (EXP tiers and boss rules New game;
the Friendship Counter and cursor speed Live; map-colour options On load; added characters New game), the other 110
derived from what the switch touches (saved state or battle rules: New game; data at a file's, a scene's or a model's
load, the gated DATA_AT patches: On load; display, text, sound, menus, code only: Live), marked "derived" for review.
A switch not in the table is New game. A function written per combination has its statics per variant: a Live switch
changed mid-game starts that function's statics afresh (noted for review).

**Capacity extensions.** On PC they are runtime flags like the rest, default off (options.h's values), so the
original disc runs as today; with them on, the original S3 disc runs too (the 76-switch runs have EXTENDED_SPECIALS and
SAVE_UNIFIED on). "Always on" is the installer's and profile's setting (question in the report), not a compile-time
fixing: fixed on, the original disc would change (the unified save's format, the wide id's record writes).

```
python -I m3/tools/rt_switch.py survey [--out FILE.json]          (the sites)
python -I m3/tools/rt_switch.py classes                           (the class table: m3/tools/rt_classes.json)
SF3SYNC_ROOT=... python -I m3/build.py [--no-rt]                  (the transform is on unless --no-rt/--preset/--image)
sf3pc64 DISC.cue --opts PRESET.txt | --opt FIX_EXP_TIERS,COLOUR_BLIND_PALETTE=2
python -I tools/rt_parity.py OUT --compiled A/sf3pc64.exe --runtime B/sf3pc64.exe --opts PRESET.txt
```

**widecheck (30 Nov 2026, branch `widecheck`): an id switch on against off.** `tools/rt_parity.py` compares a compiled
program with a runtime-switch program; the id-widening switches of the game side (`OPT_WIDE_ITEMS|SPELLS|CLASSES|CHARS|
BATTLES|FACES|SHOPS|MONSTER_IDS`) need the other check: the same generic program, the game data unchanged, a switch on
against off. `python -I tools/widecheck.py OUT --exe sf3pc64.exe --switch WIDE_MONSTER_IDS [--switch ...] [--base-opts FILE]
[--set quick|all] [--only A,B] [--jobs 2]` runs m2_runs' runs (default the quick set) once with the base options and once
with the switches added (`--opt NAME`), and compares the two logic logs record by record exactly as rt_parity does.
EQUAL = every logged byte of every frame the same; else the first difference (frame, address, both values) and exit 1.
`EXCLUDED` at the top of the tool lists, per switch, the logged ranges that differ by design (a moved or mapped id field),
each with its reason; those bytes are ignored and named in the summary. `--seed-on HEX` runs the "on" side with another
seed: a test of the tool itself. Result, `WIDE_MONSTER_IDS` on against off, the quick set on `combined5` (ce866b7 + game C 940e0803), original S3 disc:
all four runs DIFFERENT, and no `EXCLUDED` entry is declared for it, because none is by design. (1) A control (the switch
set to 0 on the "on" side, town_destonia) is EQUAL, 2,820 records, so the program is deterministic. (2) Every run
differs first in frames 46-52 (power-on scene 0.0): 27 bytes in 0x06034000-0x06036400 (inside the character table's
logged range, scratch at that time) and SGL's random state 0x060FFF3C, seven records, then equal again; the same
seven-record window repeats at each later scene start (frames 8260-8267, 16783 in battle_s13_4_ch3_02): a small timing
offset (the switch's code costs a few instructions at the start of a scene), not a logic difference, cause not
traced. (3) A real one: opening_battle1_ai (and selftest_cd_stall) never leaves scene 4.1 with the switch on (hang,
message 0x9B0, calls 06019BE8/0601ABAC repeating, from frame 29370); the original disc has no `_MBANK.BIN` (file 1186 =
beyond its 1,184 files), so `mon_bank_load`'s read of a file that is not there never completes. Request to the game side
in the handover. Negative test of the tool: a different seed on the "on" side is reported DIFFERENT (frame 43, 0x060FFF3F).

## 20. P7, groundwork: the installer's prototype and the program on an installed folder (27 Nov 2026, branch `p7-groundwork`)

Report: `Work/sf3pc/p7_report.md`; the design and formats: [INSTALL.md](INSTALL.md). Work files: `Work/sf3pc/p7/`.
The parts of the installer that don't depend on the scenario banks' layout.

| Piece | File | What |
|---|---|---|
| Disc identification | `tools/installer/discid.py`, `known_discs.json` | SF3Sync's builder identification (`discs.identify`: the header) and the hashes: every track's SHA-1 (track 1's = the builder's `workdisc.disc_sha1`) and the content SHA-1 (system area and every file: the same for any dump format); 11 of the owner's images in the table (the four originals the project uses, three other Japanese originals, the translation's four V25.1 images), each recognised by the same dump |
| A disc as files | `tools/installer/folderdisc.py` | `layout.txt` (the data track, its system sectors from `_disc/system.bin`, audio tracks as raw files, the lead-out), the folder read back as the program reads it, raw sectors made up (EDC/ECC: equal to the images' own on 3,379 sectors) |
| The installer | `tools/installer/sf3install.py` | `install` (identify, the discs' files per slot, the shared pipeline's preparation, the banks step that waits, the record) and `verify` (`--deep`: every sector against the image); steps recorded and kept by hash, re-entrant |
| The program | `p0/src/cdfile.cpp` (folder mode), `main.cpp` | `sf3pc64 FOLDER`: the tracks, LBAs, directory and file ids from the folder's layout and files; each file an image file of 2,048-byte sectors in the RAM copy, opened per read; raw sectors with EDC/ECC made up (a 2,048-byte image's too, where they were zeros); `file_at` by binary search; a layout whose audio track starts inside the sectors before it is refused |

**Proofs** (S3's original disc, the program from the 06db4e78 export):

| Check | Result |
|---|---|
| The folder read back against the image (`verify --deep`) | 216,239 sectors equal; 3,379 raw sectors (every 64th) equal with the made-up EDC/ECC |
| The program on the folder against the disc, 15,500 frames headless with the nightly's seed (the film, the title loaded at 6,173, the attract loop, the title again at 14,467; dumps at 6,176 and 14,471) | logic log, function-entry trace (292 MB), work RAM and VDP snapshot at 6,176 and 14,471: identical; counted cycles 6,958,518,938 and CD-block commands 67,443 on both; against Beetle's reference: the nightly's verdict |
| The program before the change (origin/main) on the disc | the same files again (the disc path unchanged) |
| Stop and resume | `--stop-after-files 300`, a kill mid-write: the next run kept the written files by hash and finished; an overwritten file: `verify` names it, the next `install` writes it again |
| All four discs (`verify --deep`) | the originals (each its own track files) and the translation's images (both tracks in one file: track 2 cut out from its INDEX 00) read back equal, every data sector and the audio tracks |
| An install folder's root (`sf3pc64 INSTALL`: its S3) | the same logic log again |
| The pipeline from the installer (the translation's images) | `workdisc.prepare 'ALL'` 391 s, `port_pd.py` 66 s; the from-disc folder equal file for file to the builder's own (p6next: port/S1bank 582, port/S2bank 642 files ...); from the original discs the S1 port stops (SF3Sync's `charmap.possessive`, reported) |
| The nightly (`--skip-build`, `--runs quick`) on the final build | PASS (boot 6,173 / 14,467, lockstep 1 stretch, funcdiff 0 new, runs 4 PASS) |

```
SF3SYNC_ROOT=<SF3Sync tree> python -I tools/installer/discid.py IMAGE ...
SF3SYNC_ROOT=... python -I tools/installer/sf3install.py install FOLDER --disc S3=S3.cue [--disc S1=... --disc S2=... --disc PD=...]
                 [--translation PATCHES] [--pipeline] [--build BUILD]
SF3SYNC_ROOT=... python -I tools/installer/sf3install.py verify FOLDER [--deep]
sf3pc64.exe FOLDER [the usual options]                                   (an install folder runs its S3)
```

## 21. P6 proper: S1, S2 and S3 from one install folder, the scenario layer a unit of the generic program (27 Nov 2026, branch `p6-banks`)

Report: `Work/sf3pc/p6banks_report.md`. Work files: `Work/sf3pc/p6banks/`. The scenario banks' layout is settled (the
Saturn session, 27 Nov: bank 0 S3, 1 S1, 2 S2, 3 the PD, a directory per bank, the unified save); the installer's
`banks` step lays the bank tools' output out as the install's files ([INSTALL.md](INSTALL.md) "The banks"), and the one
generic program runs it: no program per image any more for S1 and S2.

**The scenario layer as a unit of the generic program** (`m3/tools/pc_layer.py`, `m3/build.py`):
- *Addresses.* On a Saturn every other build names the layer's entry points and campaign block by the addresses of its
  own link (`banks_map.h`, BANKSYM_*). The generic program writes its own `banks_map.h` (DIR/gen_inc, first on every
  unit's include path) before the other units are compiled: the 43 entry points (banks_build.py's STUBS less RETIRED)
  at PC function addresses of the unit's range (its block + 0x8000: `ir_m3 --layout` `pcfn_at`, always callable,
  whatever is loaded), the campaign block where the unit's C-defined data puts it (the PC data region's first block:
  `ov_banks` is compiled first). SF3X's cartridge addresses the scenarios' original data still names (the loader thunks
  0x02431200 + 8 x (8 x source + routine), S1's field functions at 0x02718000+) are aliases of those functions
  (units_reg.cpp's `pc_image_alias`), as banks_build.py's link step rewrites them in a Saturn image.
- *Ids.* The builder's -D ids are the platform's variables (`sf3_pc_id_<NAME>`, the headers' defaults: the original
  discs' behaviour), set from the install's layout at the start (`ID` lines): BANK_FILE_S3/S1/S2/PD, CAMPSEL_FILE,
  SPEC_BLOCK_FILE, MON_BANK_FILE, FILM_OPEN_N/ID0-2, FILM_LOGO_N/ID0-2 (all in expressions only; banks.c's id array is a
  compound literal on PC, `pc_layer.PREP`). The build's own choices: BANK_ALL=1 (a directory per bank), BANK_DIR_ON_CART=1
  with BANK_DIR_HIGH=1 (GFS's table on the RAM cartridge at 0x22400000, 1,536 entries; R9.1: until R9 it was in work RAM-L
  from 0x0020B800, and the original Japanese S3's X5SAMPLE.BIN, loaded by 1ST at the boot to 0x0020FAEC, wrote over it:
  the game's CD error screen at frame 355; the build stops if the table's place is not on the cartridge,
  `pc_layer.check_dir_place`, and an install's banks are refused with `--ram-cart 0`), BANK_BUFFER_BYTES (banks_build's). None of
  them does anything while SCENARIO_BANKS is off. (BANK_SYNC was off here, compiled as 0; since `sync` it is a runtime
  switch that follows the install, §21.2.)
- *Switches.* SCENARIO_BANKS and SPLIT_BATTLE are runtime switches now (rt_hand.json "fixed" kept BANK_BATTLES and
  CONFIG_PAGE; BANK_BATTLES is runtime too since `bdata`, §21.1). The transform's macro merge can't take banks.h's address blocks (a macro of the `#else` arm defined again
  after the `#if` arm's nested `#else`, which put SF3X's thunks over the layer's functions and `BANKSYM_* 0` over the
  map): the hand list fixes those five blocks at SCENARIO_BANKS=1 (`compile_time` entries now take switch values),
  since the layer is always there and its callers test the runtime flag themselves. SPLIT_BATTLE (split.h version 2, the
  Synchronology's phase 3, SF3Sync fcee42a3): its three routines are X039's code now (`x039_split_begin / _resume / _cut`,
  called by address from X007), so no unit of their own and no hand entry (the transform gates them on the flag, `ORIG_G`);
  the record (`SPLIT_REC_ADDR`) and the second waiting place (`SPLIT_TMP_ADDR`) are PC ranges, 0x1CF00000 and 0x1CF01000,
  because the Saturn's homes (X039's reserved tail 0x060C6D4C, the slave stack's depth 0x06001000) belong to the relinked
  layout, while the PC runs X039 in the original layout whose code and data cover 0x060C6D4C. The save carries the record
  (su_cont, `SU_CONT_REC` = `SPLIT_REC_ADDR`; the transform left it 0 until `splitrec`, §21.1); the second place is not saved (as on the Saturn). (split2, 27 Nov 2026) X007's `x007_sheets_load` is written
  per combination (an `#if OPT_SCENARIO_BANKS / #else` that ends inside an if-else chain). BANK_BATTLES stayed
  compile-time here (the campaign block had the switch inside its structure) until SF3Sync's request 36 (§21.1).
- *The overlays at their bases.* The Campaign select's `cs_main` and the Bestiary's `bst_main` are in their units'
  dispatch tables at 0x06078000 (the file's first words are a jump to the Saturn link's entry, which the PC lacks); an
  overlay's data block (`cs_block`, `bst_block`, units.py's block area) is copied from the install's file at each load of
  the overlay (`BLOCK` lines).

**The platform.** `p0/src/cdfile.cpp`: layout `SF3PC-DISC 2` (explicit `FILE` extents, files outside the root numbered
0x10000 up for the residency checks, `ID`, `OPTS`, `UNIT`, `BLOCK`); an install folder with `banks/layout.txt` runs it
(else its `S3/`). `p0/src/cdblock.cpp`: the CD block's file system keeps a current directory (Change Directory into a
directory's id reads its records; 0xFFFFFF the root), so GFS's directory change (`fs_dir_change`, the layer's
`bank_directory`) works on an install's banks and on a built image with subdirectories. `p0/src/dispatch.cpp`: a row per
`UNIT` line (the unit's tables again, eligible by the record's CRC of the file's bytes, resident by that file's id: a
bank switch, another directory or a swapped entry loads the right unit as any load does). `p0/src/main.cpp`: an
install's switches before the command line's.

**What the install holds for the program** ([INSTALL.md](INSTALL.md) "The banks"): the bank tools' all-in-one laid out
as files, the code the builder compiled for a Saturn layout replaced by the files the units stand for (S3's own modules,
scene files, EFFECT.BIN and SOUND.ENV; S1's and S2's scene originals with the bank tools' data changes); a scenario's own
build of a module and the modules the bank step changes data in are the S3 module with the bank step's blocks at the
same offsets (a block of differing bytes whole; S1's transplanted battle functions, its AI search and the battle block
whole, a word in that code naming a function of the relinked engine turned back to its original address). Its switches
are the template's and the ones the recipe adds to every engine stage (SCENARIO_BANKS, CAMPAIGN_SELECT, FILM_PICK).
`ALIAS` lines name where S1's transplanted functions are (SF3X's cartridge addresses 0x02718xxx, which S1's scene
files' original data and code name): `pc_fn` takes them for the C, and the interpreter gets a hook at each (kept.cpp
`kept_alias`) so original code calling them reaches the same place; the program's own SF3X aliases (the loader thunks)
get the same hooks.

**Proofs** (the install `Work/sf3pc/p6banks/inst2`: the owner's original discs, the translation's four images linked as
the pipeline's text input; the program from the 2de16474 export; Beetle on the builder's all-in-one image made by the
banks step from the same export and discs, its watches at the image's addresses, `SF3PC_IMAGE`; the story rules of
`tools/p5_story.py --campsel`, the PC with Beetle's seeds):

| Run | PC (one install folder, the generic program) | Against Beetle (M2's rule) |
|---|---|---|
| Boot | the film, the title, Start, S3's Gabriel's room (1.1), the Campaign select up at frame 1,124 | equal (Beetle: the list at 1,437, its CD reads take longer) |
| Scenario 3 | S3's new game 0x2B.4 at 2,528, the opening, battle 1 (4.1) at 24,745, AI vs AI to its end, on to 43.5 | equal from power-on through the Campaign select, the new game and the opening into battle 1; first difference PC 24,817 / Beetle 25,867 in the turn order (GS +44), SGL's random state parted before: **drift**; both win and go on to 43.5 |
| Scenario 1 | 0x1E1, the S3 bank file's portal into bank 1 (the scene table the layer's, PC data region), S1's own Gabriel's room 4.1 at 1,230, Begin, 0x1F1, S1's new game 38.1 at 3,953, 39.1, 40.1; battle 1 (scene 6) by a forced move at 29,777, AI vs AI to its end (the church 44.1) | equal from power-on through the Campaign select, bank 1's room, the new game, the opening and the forced move into battle 1; first difference PC 32,415 / Beetle 34,955, character record 1 +0x7C, random state parted: **drift**; both end in 44.1 |
| Scenario 2 | bank 2's room, S2's new game 46.1 at 4,247, 47.1, battle 1 on the ship (7.1) at 14,546 by the story, AI vs AI to its end (47.9) | equal from power-on through the Campaign select, bank 2's room, the new game and the opening into battle 1; first difference PC 15,667 / Beetle 17,500, character record 0x15 +0x7C, random state parted: **drift**; both end in 47.9 |
| The owner's S1 save | SFORCE31_04 (the cartridge dump, imported into the run's own save folder): Scenario 1, bank 1's room, Continue, the file: scene 44.1 at 1,878 on bank 1's table (the unified save widens the original); battle 2 (scene 7) by the forced move at 3,218, AI vs AI to the budget, the forced win (10 enemies), on to 54.3: no fault (as p6next found it on the Standalone image) | |
| The owner's S2 save | SFORCE32_04: Scenario 2, Continue, the file: Saraband's church 54.1 at 2,055 on bank 2's table | |
| The owner's S3 save | SFORCE33_06 (the Sc3-Ch1 cartridge dump): Scenario 3, Continue, the file: Destonia's church 54.2 at 2,551 (S3's table) | |

The nightly (`--skip-build`, `--runs quick`) on this build: PASS, boot and the quick runs to the frame as main's last
nightly (title 6,208, loop 14,570; battle 1 lost at 41,895, 13.4 11 v 21): the original disc's path is unchanged with
SCENARIO_BANKS and SPLIT_BATTLE runtime.

Not done here (done in §21.1: BANK_BATTLES at run time, the banks step without the SH-2 compiler); the PD is not in the all-in-one (the Saturn needs the 80-minute
disc; the builder has no PD recipe) and the Campaign select offers no entry that starts it (Challenge Battles and
Extras are grey): its bank (3) waits for both; the Bestiaries are units with their blocks but not reached in play.

```
SF3SYNC_ROOT=<export> python -I tools/installer/sf3install.py install FOLDER --disc S3=... --disc S1=... --disc S2=...
                 [--disc PD=...] --linked S3=... --linked S1=... --linked S2=... [--linked PD=...] --pipeline   (+ banks)
sf3pc64.exe FOLDER                                                         (FOLDER/banks: the Campaign select)
python -I tools/p5_story.py OUT --exe sf3pc64.exe --disc FOLDER --campsel s1|s2|s3 [--save IMAGE --record NAME] ...
SF3PC_IMAGE=<layout of the image> python -I tools/p5_story.py OUT --host beetle --disc IMAGE.cue --campsel s1 --logic ...
```

### 21.1 BANK_BATTLES at run time; the banks without the SH-2 compiler (28 Nov 2026, branch `bdata`)

Report: `Work/sf3pc/bdata_report.md`. Work files: `Work/sf3pc/bdata/`. SF3Sync export `c77cddca` (requests 36 and 37 and
the S1 item-text room fix).

**BANK_BATTLES runtime.** SF3Sync's request 36 lays `BankCampaign` (banks.h) out the same in both modes under PLATFORM_PC
(`BANK_BB_SLOTS` and `BANK_BB_OLD` both 1: `game[]`, `owner[]`, `slot[][532]`, `cut`, `pad`, `story[][]`), `bank_enter`
tests `OPT(BANK_BATTLES)` (0: `story_switch_old`, the game bytes and flags 0x400-0xFFF; 1 and 2: `slot_switch`, flags
0x380-0xFFF and at 2 the rounds), `BANK_S3_RULES` / `BANK_S3_PD_RULES` read the flag, and `BANK_CAMPAIGN_VERSION` is
`1 + OPT(BANK_BATTLES)` (a save made in another mode is not read). So `m3/tools/rt_hand.json` "fixed" keeps only
CONFIG_PAGE, and `tools/installer/banks.py` no longer leaves BANK_BATTLES out of an install's `switches.txt`.
- *SPLIT_BATTLE stayed out of an install's switches until `splitrec`* (`banks.py` PC_LEFT_OUT, as before under PC_FIXED). The builder's recipe
  turns it on for every engine stage, so with only BANK_BATTLES taken off the list it came into `switches.txt` too, and
  `p6b_s2_save` logged "write of 0x00000000 (unmapped)" at the Continue (frame 2,053) in `su_cont` (X039 0x060C2DF4). The
  cause is the transform's macro merge: save_unified.h defines `SU_CONT_REC` in the `#if OPT_SPLIT_BATTLE` arm inside a
  nested `#ifdef SPLIT_REC_ADDR` and as `0` in the `#else` arm; the merge only takes a group's own definitions, so the
  `#else` arm's `#define SU_CONT_REC 0` stays unconditional after the nested one and wins (the pattern §21 notes for
  banks.h). With the switch on, a Continue writes the record's state byte to address 0 and a save copies 1,600 bytes from
  it. **Fixed** (branch `splitrec`, 29 Nov 2026): `FileT.nested_arms` in rt_transform.py takes an arm's definitions inside a
  nested conditional on the builder's defines when another arm defines the same macro: the nested group stays the
  preprocessor's, its definitions are renamed `NAME__rta<arm>` and the merge picks that name, so the transformed
  save_unified.h has `SU_CONT_REC__rta0` (SPLIT_REC_ADDR, else 0x060C6D4C) and
  `#define SU_CONT_REC ((OPT_SPLIT_BATTLE) ? (SU_CONT_REC__rta0) : (0))`: 0x1CF00000 on PC with the switch on, 0 with it
  off. Forms the rename can't take (a nested switch conditional, no `#else`, a definition at the arm's top level too, two
  levels down, an `#undef`) make the group compile-time instead of letting the last definition win. On export 940e0803
  the transformed copy differs from before only in save_unified.h (sites and gates the same). PC_LEFT_OUT is empty:
  SPLIT_BATTLE is in an install's `switches.txt`, as on the builder's image. Play checks on the rebuilt program (the three P6 runs, test install): with SPLIT_BATTLE on, p6b_s1_battle1 (until at frame 37,385), p6b_s2_save (2,655) and p6b_s3_battle1 (37,626) all pass with no UNMAPPED line (before the fix the old program with it on stopped p6b_s2_save at "UNMAPPED: write of 0x00000000", frame 2,053); with it off, the same three pass at the same frames.
- *The transform* (`m3/tools/rt_transform.py`). SF3Sync's PC arms come first in a chain (`#ifdef PLATFORM_PC` /
  `#elif OPT_BANK_BATTLES` / `#else`). `constant()` looked at every arm, so the chain counted as runtime: bank_enter was
  written per combination, and its dead variants (PLATFORM_PC "off") called the Saturn arm's `story_switch`, which the PC
  build doesn't define (ov_banks: "no address for the function story_switch"). Now the arms are read in order and an arm
  that holds whatever the switches are decides the group (the arms after it are never reached): the three chains (banks.h
  503 and 672, banks.c 638) are the preprocessor's, PLATFORM_PC's arm. `reachable()` (the variants' combinations) also
  takes `defined(PLATFORM_PC)` as 1, as `rtc()` and `constant()` do. The transformed copy differs from before only in
  banks.h and banks.c (`diff -r` of DIR/rt); the struct groups stay compile-time "inside a structure" with both field sets.
- *The build:* 663 units, 155 switches, `--opt BANK_BATTLES=1` accepted (`--opt CONFIG_PAGE=1` still refused). The nightly
  (`--skip-build`, `--runs quick`): PASS, the title at 6,208 and again at 14,570, lockstep equal apart from its known
  stretch, funcdiff 0 new, the quick runs as main's (battle 1 lost at 41,895; the CD-stall self-test at 39,279; 13.4 11 v 21).
- *BANK_BATTLES on, at run time, in a bank's battle* (`--opt BANK_BATTLES=1` on the install, whose template leaves it off:
  the Definitive's plan has no BANK_BATTLES at c77cddca, the battle-numbering extension being "auto", off while the content
  fits the shared numbering; on, the install's data is the same: the bank tools write no bank file differently, only the
  layer reads the flag, and the layer is the program's own unit). A logic log of the campaign block (0x18000014 in this
  build), the battle id (game state +24), the won flags 0x380-0x3FF and the game-state bytes +0x100..+0x103, from the
  data-only install (the same on the normal one):
  - S1's new game and battle 1 (`p6b_s1_battle1`'s route): the block's version 2 (1 + the flag; 1 with it off) from frame 59;
    at bank 1's entry (frame 1,230) `slot_switch` parks bank 0's tables: `owner[0]` = 1 (bank 0 + 1), the slot's game bytes
    07 03 03 00 (S3's leader, scenario, force, front), the live ones S1's 00 01 01 00; with the flag off no slot is used
    (`story_switch_old`). S1's new game (3,953) clears the campaign; battle 1 reads id 1 from bank 1's battle list (29,849);
  - the owner's S1 save (`p6b_s1_save`'s route: SFORCE31_04, Continue in bank 1, battle 2 by the forced move): the save's
    won flag of id 1 (0x381) in the live flags, battle 2 reads id 2, its win sets 0x382 (the won bytes 02, then 06), in bank
    1's own range, which `slot_switch` keeps per bank with the flag on;
  - both runs PASS with the same course and frames as with the flag off (battle 1 lost, the church 44.1 at 36,905; the save
    to 54.3 at 35,801): S3's rules the flag turns off outside S3's bank (X012's battles 90+, X019's 98 and 108, the won
    flags of S3's 95 and 107) are not reached by S1's battles 1 and 2. Not shown: a bank switch after a won battle (the
    single-scenario campaign the Campaign select starts has no transition back to S3), the rounds table (level 2).
- *The P6 runs* on the data-only install: `p6b_s3_battle1` (Campaign select at 1,124, S3's new game 43.4 at 2,528, battle 1
  to 44.2, until 37,626), `p6b_s1_battle1` (bank 1's room 4.1 at 1,230, S1's new game 38.1 at 3,953, battle 1, 44.1 at
  36,905), `p6b_s2_battle1` (47.9 at 29,850) and `p6b_s2_save` (54.1, until 2,655): PASS, every frame as on the normal-build
  install and as in §21's proofs.

**The banks step without the SH-2 compiler** ([INSTALL.md](INSTALL.md) "The banks", "Without the SH-2 compiler"):
`banks.py` runs the builder's data-only build (`--data-only --layout`, SF3Sync request 37) when a layout record for the
template's switch list and the export's decomp/ is at hand (the bundle's `sf3sync_src/layouts/`, `--layouts DIR`), else
the normal build where the compiler is (which then writes its own record), else stops with a plain message;
`bundle.py build --record-layout` makes the record on the build machine (one normal build), `--layout` ships one made
before.

Proofs (scratch: `Work/sf3pc/bdata`; INSTALL.md "Without the SH-2 compiler" has the numbers): a normal-build install with
the compiler (the window's server under the bundle tracer: 3,076 s), whose banks step left its layout record (50 files,
105 KB, link maps and the layers' size notes, no game data; `bundle.py build --record-layout` from the same discs made
the same 50 files); a bundle carrying it; an S1+S2+S3 install from the bundle with
the compiler hidden (`SF3_SH2_TOOLCHAIN` and `SF3_TOOLCHAIN` naming no folder; the owner's original S3, US S1 and S2 with
the translation linked): the banks step ran data-only, **1,223 s for the whole install** (the builder 732 s), the ports
step's folder taken by the builder as it was. The builder's images: 3,494 data files equal, VOICE.DAT the known difference.
The installs: 2,672 of 2,688 files equal; the rest follow from VOICE.DAT's size or come from the builder's code files (the
layer, the Campaign select and Bestiaries, whose data blocks are equal; nine modules where the data-only install has bytes
of the bank step's tables the normal composition misses: INSTALL.md).
- *The story runs' Campaign select check* (`tools/p5_story.py campsel_open`) waited for the overlay's entry stub
  (0xD001402B at 0x06078000); a data-only install's `_CAMPSEL.BIN` has zeros for the code (the program runs its own C), so
  every run hung at the list (frame 1,130) until the check also took 0. The program itself was at the list as on the
  normal install.

### 21.2 BANK_SYNC at run time: the Synchronology (29 Nov 2026, branch `sync`)

Work files: `Work/sf3pc/sync/` (handover `Work/runs/agents/2026-11-29_sync_handover.md`). SF3Sync export 940e0803. The
builder's Definitive template builds the Synchronology into an install's banks (banks.log: the Campaign select opens
`synchronology`; S3's bank file has the portal 0x1F4 -> bank 2 scene 46 entry 1, the cut's new game, 6 switches out of
S3, 35 shared flags), and its stages are compiled with `-DBANK_SYNC=1`. The generic program compiled BANK_SYNC as 0 (the
transform folds a builder default, banks.h's `#ifndef BANK_SYNC / #define BANK_SYNC 0`, to its number, §19), so after the Campaign select's Synchronology entry (`CAMPSEL_ACT_SYNC`)
X002's new game took S3's placeholder flow: a plain S3 game. Now BANK_SYNC follows the install like the other switches.

- *No layout changes with it* (the blocker to rule out first): `BankCampaign` has `cut` in both arms under PLATFORM_PC
  (request 36), `BankTransition`'s `after` and the bank file's fields are always there; no BANK_SYNC site is inside a
  structure or a data initialiser. With it on, every save of the program gets the campaign block after the others
  (save_unified.h `SU_CAMP_BLOCK`, 4 + sizeof(BankCampaign)), as SPLIT_BATTLE adds the continuation block: the file's
  size is a runtime value on PC, and the readers find blocks by the file's own size. No SF3Sync request was needed.
- *The model* (`m3/tools/rt_model.py` BUILDER_SWITCHES): the builder's own defines the PC takes as switches. The model
  reads BANK_SYNC as `OPT_BANK_SYNC` (the build's copy is renamed, whole words), `switch_defaults()` gives it with banks.h's
  default (0), so it is a switch like options.h's: `sf3_opt_BANK_SYNC`, `--opt BANK_SYNC=1`, its two `#ifndef` defaults
  (banks.h, x022.c) `#define OPT_BANK_SYNC ((int)sf3_opt_BANK_SYNC)`. Its sites: banks.c's transitions and portals (`if`),
  `bank_new_game` (written per combination: declarations under the switch), x002's new game (scene 0x1F4 for
  CAMPSEL_ACT_SYNC) and load (the layer handed its campaign), banks.h's line-cut macros and sync_fall.h (merged:
  `(C ? a : 0)`), save_unified.h's campaign block (`SU_CAMP_BYTES` merged, `SU_SYNC` always defined with
  `defined(SU_SYNC)` its condition), x032's SF3SYNC files, x005/x022's skip (`FF_ON`), the S1/S2 scenes' cuts. 156 switches.
- *Two transform fixes* the new sites needed (`m3/tools/rt_transform.py`): `gate_expr` reads `defined(M)` of a macro another
  file's merge made always defined, as `defined_rt` does, so x039.c's `su_camp` (0x060C15A8, `#ifdef SU_SYNC`) is gated on
  SAVE_UNIFIED && BANK_SYNC && SCENARIO_BANKS (without it the whole `#if OPT_SAVE_UNIFIED` block around it fell back to
  compile-time, off); `reachable()` gives such a `defined(M)` its value per combination: its placeholder had been expanded
  to 0 as a name no file defines, so `x032_list` (keyed on SAVE_UNIFIED and `defined(SU_SYNC)`) had no variant for
  BANK_SYNC on and every run with it stopped at frame 70 in `sf3_pc_rt_none`. On export 940e0803 that second fix changes
  x032.c alone (3 variants for 4 keys).
- *The installer*: `tools/installer/banks.py` takes `-DBANK_SYNC=N` from the engine stages' flags like the recipe's OPT_
  switches (`PC_BUILDER_SWITCHES`), so an install built with the Synchronology has `BANK_SYNC` in `switches.txt`.
- *The runs*: `tools/p5_story.py --campsel sync` (one UP from Scenario 1, where the cursor starts: the list's first entry;
  then the room again, Begin, the name entry, to 46 on bank 2's table).

Proofs (the program built from the worktree on export 940e0803: 663 units, 156 switches; the test install a copy of
`release_test/smoke_us`, whose `pipeline/banks` and `logs/banks.log` show the Synchronology built, its banks composed again
by this `banks.py` from smoke_us's builder output: `switches.txt` now has BANK_SYNC and SPLIT_BATTLE, smoke_us's had
neither (installed before `splitrec`); layout.txt and the files unchanged; the runs in `tools/m2_runs.json`'s form,
`Work/sf3pc/sync/runs_sync.json`):

| Run | BANK_SYNC on | BANK_SYNC off (the line taken out of switches.txt) |
|---|---|---|
| `p6b_sync_newgame` (`--campsel sync --until 46`) | **PASS**: the Campaign select at 1,124, the Synchronology chosen (choice byte 0x30), X002's new game at scene 500.4 (0x1F4, S3's table) at 2,592, the cut's new game **46.1 on bank 2's table (0x18001180) at 4,825**, on to 47.1 by itself; no fault. The layer's campaign block there (0x18000014 in this build): version 1, bank 2, **mode 1 (BANK_MODE_CUT)**, entered 0x04 | the same choice: X002's new game 43.4 (0x2B) on S3's table, S3's opening into battle 1 (4.1 at 24,809): the plain S3 game, as before; no fault |
| `p6b_s1_battle1` | PASS, until at 37,385 (44.1) | PASS, 37,385 |
| `p6b_s2_save` | PASS, until at 2,655 (54.1) | PASS, 2,655 |
| `p6b_s3_battle1` | PASS, until at 37,626 (44.2) | PASS, 37,626 |

The three P6 runs are at §21.1's frames either way, with no UNMAPPED line. Not run: a story through the cut (its content is
still changing on the Saturn side), a save and Continue of a Synchronology game (SF3SYNC_nn files, su_camp's block).

```
SF3SYNC_ROOT=<export> python -I m3/build.py ...                     (BANK_SYNC a runtime switch: sf3_opt_BANK_SYNC)
sf3pc64.exe INSTALL [--opt BANK_SYNC=0|1]                           (the install's switches.txt names it when built with it)
python -I tools/p5_story.py OUT --exe sf3pc64.exe --disc INSTALL --campsel sync --until 46
```

## 22. The translation's engine values (27 Nov 2026, branch `trv`)

The translation changes 19 menu constants SF3Sync's C reads as `TRV(ID)` (`decomp/include/transl_values.h`, generated from
`data/translation/sites.json`; Saturn builds define them from the player's discs, the PC reads an array). The install holds
them per scenario: since 9 Dec 2026 every scenario whose text is English (a translated image, the Patches folder, or S1's
US disc) has the engine's English table, a Japanese-text one none (INSTALL.md "The translation's engine values"). A Saturn
build compiles one table for every scenario; choosing by the active scenario lets a mixed install draw each text with its
own layout. This is the program's side.
- **The build** (`m3/build.py gen_trv`): `trv.cpp` defines `int sf3_trv[N]` in the site list's order (`TRVI_` order) with the
  originals' values (`TRV_DEFAULTS`), `sf3_trv_default[]`, the names, and `sf3_trv_campaign` (the scenario layer's campaign
  block). `sf3_trv` is a host variable of the IR rewrite (`m3/tools/ir_m3.py HOST_VAR`, like `sf3_opt_*`): the units read it
  natively. An export without the site list gets an empty table (no unit refers to it). `p0/build.py` (the module-only
  build) defines an empty one.
- **The program** (`p0/src/transl_values.cpp`): `trv_init` (after the disc is open, before the game starts) reads
  `<install>/translation/trv_<S3|S1|S2|PD>.json` (the layout folder's parent: `FOLDER/S3` or `FOLDER/banks`; `--trv-dir`,
  `--no-trv`), refuses a file that names a site the build doesn't have, and fills `sf3_trv[]` from the S3 table; `trv_frame`
  (called at each V-blank-in, `sched.cpp`) reads byte 1 of the campaign block (`BANK_ACTIVE`) and copies the table of the new
  bank when it changes (a scenario with no file: the originals' values). Nothing is read or changed when no file exists: the
  game's logic is the same as before (the nightly's quick runs pass).
- The values are not in the game's save or state; they are inputs, like the switches.

## 23. Limits: the census's class A items (30 Nov 2026, branch `rtcaps`)

What changed (none of it changes a run's result; the census is `Work/sf3pc/limits/runtime_census.md`):

- **Build guards** (Python only, no address moved). `m3/build.py`: the PC data region (from 0x18000000) must end at or below the
  overlay block area (`units.py` BLOCK_AREA, 0x1C000000), so an overlap is a build error that names the size in KB; before, only
  0x08000000 of region was allowed, which reaches past the block area. `m3/tools/ir_m3.py` (`--pcfn-end`, given by build.py): a
  unit's PC function addresses (4 bytes each, from `PCFN_REGION + PCFN_STEP * index`) may not pass its window (PCFN_STEP
  0x10000; the scenario layer `ov_banks` has the first 0x8000, its entry points are above, `pc_layer.STUB_OFFSET`); the layer's
  entry points are checked against the window's end too. `m3/tools/pc_layer.py`: the split battles' record (split.h
  SPLIT_REC_MAX + the arming byte) must be smaller than SPLIT_TMP_ADDR - SPLIT_REC_ADDR (0x80000: the second place sits 512 KB above the record).
- **`p0/src/kept.cpp`**: NTHUNK 512 -> 4096 kept SH-2 entry trampolines. The thunks come from `std::make_integer_sequence`
  (the old recursion would have passed the compiler's template depth at 4096). The report at the end of a run prints
  `kept SH-2 entry trampolines used: N of 4096`.
- **`p0/src/cdfile.cpp`**: `disc_file_at` answers from a table sorted by LBA (binary search), built when the layout loads
  (a sweep keeps, for each stretch of sectors, the entry the old scan found first, so overlapping entries answer the same).
  `SF3PC_DISC_AT_CHECK=1` runs the old scan beside it over every LBA at load and prints the result. layout.txt is read with
  `std::string` lines and path/name buffers of the line's own length (no 1,024 / 512 / 128 limit). `EXT_ID` is 0x1000000
  (every reader holds the id as an `int`; the game's own ids, BANK_FILE_* and the others, are root indexes and never EXT_IDs).
- **`m3/tools/rt_transform.py`**: MAX_KEYS 64 -> 256 and the switch-value stop 200,000 -> 2,000,000, only after a measurement:
  no function of the 940e0803 build (`rt/rt_sites.json`) was refused by either. A refusal by either cap now prints
  `rt_transform: CAP: <file>: <function> stays compile-time: <reason>` in the build log.

Checks (scratch `Work/sf3pc/limits/rtcaps/`): a full build of this branch and one of main 48a7cea on the same units and export:
every `.ll` and `.m3.ll` of the 663 units equal (path header lines excluded; `s3_x039` differs only in its inline-asm `srcloc`
numbers, which follow the output path's length), the `rt/` tree, `units_reg.cpp`, `opts.cpp`, `sf3_opts.h`, `trv.cpp` equal.
Forced failures: a data region ending 8 KB past the block area stops with the new message; a synthetic unit with three
address-taken functions fails in a 2-address window; a split.h with SPLIT_REC_MAX 5000 fails. The trampolines used by the three play
checks: 18, 10 and 11 of 4,096. `disc_file_at` on the smoke install (257,519 LBAs, 1,204 root entries, 1,226 extents,
2,374 table segments): equal to the scan at every LBA. The play checks PASS at 37,385 / 2,655 / 37,626 and the quick runs with
`--sgl-check` PASS (E0 equal).

Not changed (the census rows, for later): the CD block's 2,048-sector buffer (load timing), `transl_values.cpp`'s four banks and
the installer's four slots (the game needs its fifth bank first), the installer's 100-character folder cap (a guard for
Windows paths), original-disc subdirectories, the native sound driver's 1 MB data region (`DATA_BASE` map entry; build_drv.py
already stops at 1 MB).

## 24. Wide ids: the index windows and SGL's cap variables (30 Nov 2026, branch `wideids1`)

**The windows.** The game part of the PC extension region (0x23000000-0x24EFFFFF, 31 MB) is the game C's: the main session names the
addresses in `decomp/include/wide_ids.h` and `p0/src/addrplan.h` mirrors them (theirs win on a difference; all values equal at export
10b6a097). A window is 1 MB (`PC_IDX_WINDOW`) of eight 128 KB sub-blocks (`PC_IDX_SUB_SIZE`, one u16 plane of 65,535 entries):
items 0x23000000, spells 0x23100000, classes 0x23200000, characters 0x23300000 (its friend half at +0x80000, 523,776 bytes),
battles 0x23400000, faces 0x23500000, shops 0x23600000; nine windows from 0x23700000 are free for later kinds, and 0x24000000-0x24EFFFFF
holds request 46's PC-size tables (`PC_SZ_*`). `static_assert`s in addrplan.h keep the windows consecutive and inside the game part and
keep the spare, the platform's 8 MB (the SGL buffers), the cartridge and the ID MB (0x24FFFFFF) out of them. The platform allocates and
zeroes the region as before; nothing reads the windows yet (the switches `OPT_WIDE_*` are off).

**The cap variables.** `decomp/include/sf3.h` declares, under PLATFORM_PC, `extern u32 sgl_cap_points, sgl_cap_polys`: the points one
mesh may have (1ST's word 0x06010150, 512 on the Saturn) and the polygons one frame may hold (word 0x06010152, S3 1,500). They are
platform data the game C reads, the reverse of `pc_dsyms` (which hands the platform an address of C data): `m3/tools/ir_m3.py`'s
`HOST_VAR` names them with the `sf3_opt_*` and `sf3_pc_*` variables, so the lowering keeps a read as a host load and the name stays an
external symbol; `p0/src/game_abi.cpp` defines them. `sglbuf_apply` (SSHON, before the first `sgl_screen_init`) sets them from the two
words as 1ST holds them (`--sgl-limits 0`: the Saturn's caps, nothing hard-coded), and to 65,535 points and 32,767 polygons when `--sgl-limits 1` moved the
slave buffers (not 65,535 polygons: the slave's counter shares that halfword). See `docs/SGL_PATH.md` 9.10 for the checks.


**A save's PC-only unit state (30 Nov 2026, branch `savewide`).** The game C calls `pc_save_out(buf)` (X002's `x002_save`, once the
file's data is in buf) and `pc_save_in(buf)` (`x002_load`, after the 60 records are unpacked); both are `PLATFORM_FN`s (`pc_*`),
defined in `p0/src/savewide.cpp` as `extern "C" void (u32 buf)` on Saturn addresses. A generic table (kind name, base address, bytes
per unit; `spells_unit`: plane 0 of 0x23100000, 4 bytes a character, `classes_unit`: plane 0 of 0x23200000, 1 byte; the characters are the plane indices 188-247, (record - 0x0602BAA0) / 0xB0) says which planes are state; a new kind is one line. (The first version kept indices 0-59, the wide_ids.h comment's "units 0-59" read as indices; fixed the same day, the check redone with the characters' elements.)
The elements go in the container's mod record as `"wide"` (docs/SAVES.md "The wide key"; format stays 1). `bup.cpp` calls
`savewide_read` / `savewide_write`: a BUP_Read only remembers which file went where, the planes are written at `pc_save_in` alone.

Checks (`tools/saves/savewide_check.py`, the church's own Save by the pad, S2 save SFORCE32_04; the pokes are SYNTHETIC; export c2846288, program `Work/sf3pc/wide/savewide/build`): (a) spell hi bytes 1, 2, 3, 0x7F poked into units 0, 1, 5, 59: the Save stored them (`pc_save_out`, BUP_Write 18,876 bytes, `"wide": {"spells_unit": ...}`, the file list's reads left the planes as poked), a new run with that container alone and other bytes poked before the room's Load: after the Load the planes are exactly the file's (restored, not merged), and a second Save carries them again; (b) the player's original container (no key) with bytes poked before the Load: every element 0 after it, `pc_save_in` logs "no wide key: zeros"; (c) the in-game Save's file list (BUP_Read of the existing file, no `pc_save_in`) did not change the planes; (d) a Save with all-zero planes writes the default record, `{"format": 1, ..., "mods": []}` with no `wide`. The load buffer in every case was the start of the data area (SAVE_BUF 0x0609075C); the "buf inside the data area" case is by containment in the code and was not met in these runs. Quick runs with `--sgl-check`: opening_battle1_ai 21,302/21,303 at 41,895, town_destonia 2,652/2,653 at 11,499, selftest_cd_stall 16,284/16,285 at 39,279, battle_s13_4_ch3_02 15,352/15,353 at 40,000 (E0 equal, as before); play checks p6b_s1_battle1 36,345, p6b_s2_save 2,850, p6b_s3_battle1 40,137 (unchanged).

## 24.2 The combat model above 512 polygons: `pc_model_polys` and the after-runs (30 Nov 2026, branch `modelpolys`)

**What.** Since export 78d7cdfc (the game's wide ids phase 2, "47b") the combat code has a PC variable `pc_model_polys` (`decomp/include/sf3.h`):
the polygons a combat model may have, 0 meaning the Saturn's 512, clamped by the game to `PC_MODEL_POLYS_MAX` 640. The game then points the
gouraud records (`PC_SZ_GOU_RECS` 0x2478E000) and the shade table (`PC_SZ_GOU_SHADE` 0x24791000) into the PC size range instead of X014's part
pool (0x060B8000), and a polygon past the limit shares the side's last record. The platform's part (commit 09535c6): `pc_model_polys` is a host
variable (`HOST_VAR` in `m3/tools/ir_m3.py`, defined in `p0/src/game_abi.cpp`), set in `sglbuf_apply` at SSHON: `--sgl-limits 0` gives 0 (512),
`--sgl-limits 1` gives 0xFFFF (the game clamps it to 640). Not saved in any state.

**Before (the Saturn's crash, reproduced on the PC by the crash512 agent).** A defender with 513 or 516 polygons: first fault at frame 30,103,
the pools at 0x060B0000 and 0x060B8000-0x060B8CBF overwritten (first unexplained write 0x060B4A31, lowest hit 0x060B033A); the Monk and Pegasus at
704: faults at 30,103 and 38,756.

**After (SYNTHETIC models: crash512's `pad_model.py` copies polygons so they are drawn twice; battle 1 of S3, opening_battle1_ai, AI both sides, 45,000
frames; export 78d7cdfc; the program `Work/sf3pc/wide/crash512after/build`).** Every run below is SYNTHETIC except the control; both limits give the same
outcome in every run, so a polygon past the cap sharing the last record already stops the crash at `--sgl-limits 0`.

| Defender model(s) | `--sgl-limits 1` and `0` |
|---|---|
| none (control) | PASS, battle 4.1 lost at frame 41,895 |
| Masked Monk 513, 516, 600, 700 polygons | PASS, 41,895 (no fault, no unmapped read) |
| Pegasus 704 (over the 640 clamp) alone | PASS, 41,895 |
| Pegasus 704 + Monk 700 | PASS, 41,895 |
| Monk and Pegasus at 640 | PASS, 41,895 |
| every monster model padded to 640 | PASS, 41,895 |
| Monk 704 + Pegasus 704 (with or without padded points) | FAULT at 30,309-30,310: the Monk's mesh chunk is 32,820 bytes, past the game's 0x8000 byte limit for a mesh (`pad_model.py` warns); a model of 700 polygons (32,692 bytes, under it) passes. A fault of the file size, not of the polygon count |

**The write check.** Dumps of battle 1 (`--dump-at`, frames 30,000-30,125) of the control (512) against the Monk at 513, `--sgl-limits 1`: identical
to frame 30,090; from 30,100 only 29 bytes of the pool 0x060B0000-0x060BFFFF differ: pointer low bytes +0x20 (one polygon and its attribute, as before,
two of them carrying into the next byte), and 0x060B4A31 (0 -> 1). That byte, the one the crash512 agent could not explain, is the model's polygon
count as a halfword in a record (0x0200 -> 0x0201). Nothing in 0x060B8000-0x060B8CBF changes, 0x060B033A is equal. At `--sgl-limits 0` the same
(also 0x060B4A0F, 0x80 -> 0, one more byte of the shared last record) and the run passes.

**Above 1,500 polygons (SYNTHETIC, `--sgl-limits 1`).** The most polygons SGL queued in a frame (sglbuf's exit line): control 1,218; Monk 513 1,310;
Monk 600 1,397; Monk and Pegasus 640 1,437; Pegasus 704 1,468; Monk 700 1,497; every monster at 700 (or the biggest that keeps the mesh under 0x8000
bytes) and the force's character models padded as far as their files' rooms allow: **1,513**, PASS at 41,895, E0 equal (18,802 of 18,803 draw starts),
DMA drops 0 (most entries in one table 1,058); E1 (`--sgl-native-check`) 1,742,718 of 1,742,718 signals equal; at `--sgl-limits 0` the same image passes at 41,895 with E0 equal (SGL then holds the 1,500 cap). Padding the character files past their rooms (or to 560 / 640) faults at frame 30,085 whatever the
limit (character files hold several models in fixed strides; the script grows only the first); those images were not used.

**Controls (exe = this branch + 78d7cdfc).** Quick runs `--sgl-check`, `--sgl-limits 0` and `1`: E0 21,302/21,303 (41,895), 2,652/2,653 (11,499),
16,284/16,285 (39,279), 15,352/15,353 (40,000), as before. Play checks (`release_test/runs_us.json`, `--set all`): p6b_s1_battle1 36,345,
p6b_s2_save 2,850, p6b_s3_battle1 40,137, as before. See the handover `Work/runs/agents/2026-11-30_crash512after_handover.md` for every number.

## 24.3 Wide ids phase 4: the object pool, the view window, the effect slots (1 Dec 2026, branch `wide4`)

**What.** Export 7e59f50a (the game's phase 4, "46b, PC sizes"; `decomp/include/pc_sizes.h`, `docs/PC_SIZES.md`) reads three platform variables, all
`HOST_VAR`s in `m3/tools/ir_m3.py`, defined in `p0/src/game_abi.cpp`, set from the command line before the game starts (`main.cpp`):

| Variable | Meaning | 0 means | Switch (test; off by default) |
|---|---|---|---|
| `pc_objects` | the objects X005's pool holds (`PC_SZ_OBJECTS` 0x24000000, 116 bytes each) | 80 (at most 256) | `--pc-objects N` |
| `pc_view_blocks` | W: the blocks across X006's view window (each block 4 x 4 cells), W x W block places | 8 (1 to 16) | `--pc-view-blocks N` |
| `pc_fx_slots_own` | the effect slot tables `PC_SZ_FX_SPELL` (65,536 s16) and `PC_SZ_FX_SPECIAL` (1,024 s16) | 0 = the game fills them at each X014 / X044 `models_init` with the Saturn's wrap; 1 = the platform's data, the game leaves them | `--pc-fx-slots-own 0|1` |

`--pc-size NAME=V` (`objects`, `view_blocks`, `fx_slots_own`) is the generic form of the same three. **The defaults stay 0, the game's own values, as
PLACEHOLDERS:** what the PC ships (a wider pool, a window above 8 blocks, a platform effect table) is the owner's choice (the SF3PC question sheet,
rows S3 and P3, not answered). Nothing in the build sets them; a bad value is refused at the command line (`fx_slots_own` above 1).

**(15 Dec 2026, P29 A, DECISIONS.md round 33) A play start's view window is 16 blocks** (`PC_VIEW_BLOCKS_PLAY`, p0/src/main.cpp), which
switches on `--sgl-limits 1` (above); the command line's `--pc-view-blocks` / `--pc-size view_blocks` wins. Headless runs (tests, parity,
the nightly) keep the game's own 8 unless given. The cause it removes: X006's window of 8 x 8 blocks placed ahead of the camera leaves
ground the camera sees undrawn, so the sea under the map shows (the Synchronology's opening flyover at true frames 4460-4552 and
4815-4820; S3's ship scene 43.4). `--play-settings` (TEST) prints the window a play start takes.

**The view window's room (what the PC must give for W above 8).**
- *VDP1 texture room: nothing beyond the 512 KB.* The "atlas" (handle 0x100, `x006_map_load`'s `s1st_handle_layout(0x100, 4W, 32W, 2, ...)`) is not a
  texture: it is the cell Gouraud table. `x006_cell_textures` writes each polygon attribute's +8 word (SGL's `gstb`, the Gouraud table address in
  8-byte units) as `base + cell`, one 8-byte table (four 15-bit colours) a cell, 4W x 4W cells, so **128 W W bytes**: W 8 8,192 bytes (32 blocks of the
  heap), W 10 12,800 (50), W 12 18,432 (72), W 16 32,768 (128). The map is 16 x 16 blocks, so 16 is the most it can be. It is allocated from 1ST's
  texture heap (`s1st_tex_alloc`, 1,805 blocks of 256 bytes from 0x25C0C300, first fit) at each map load, after the map's own textures. The platform
  has nothing to add: the room is the heap's. What it must watch is that a run of 128 blocks is free at the load. `--pc-atlas-watch` (test) logs, each
  time the atlas's blocks change, its size and address and the heap's free blocks and longest free run. Measured at W 16 (below): 501 to 641 blocks free
  before the atlas, 128 needed. A load that found no room would leave `*0x060489CC` zero (`s1st_tex_set` answers 0); nothing has.
- *SGL's room: yes.* Every block in the window is drawn (16 polygons each): W 10 queues 1,600 polygons a frame, W 12 2,304, W 16 4,096, past SGL's 1,500
  (`sgl_cap_polys`) and the Saturn's slave buffers. So **a window above 8 blocks sets `--sgl-limits 1`** (the PC-sized buffers and caps, SGL_PATH.md 9.5)
  unless the command line gave `--sgl-limits` itself (`main.cpp`, after the arguments; a line says so). The commands then stay under VDP1's 16,381
  (W 16: the most in one SCU DMA table 4,098) and past that the host-array path of 9.1 would draw them. (Corrected in 24.4: VDP1's room for SGL's commands is
  1,506 records, not 16,381; past it the slots covered 1ST's data and the texture heap. Now cut there and drawn from the scene list.)
- Inert at W 8: nothing is read or written for it; the logic and the picture are the game's.

**Test switches for the checks** (`p0/src/harness.cpp`, all test only, off by default, SYNTHETIC where the line says): `--pc-obj-watch` (the pool's slots in use
and the highest, reported at the end), `--pc-obj-log` (each change), `--pc-obj-fill FRAME` (at the end of FRAME every free slot below 80 gets an idle
paused record, script word 0x0604156C: what the game then allocates lands past 80), `--pc-atlas-watch`, `--pc-fx-set FRAME:spell|special:ID:BLOCK[,...]`
(the platform writes one slot of the effect tables at the end of FRAME), `--pc-fx-probe FRAME:K[,...]` (calls X014's `x014_effect_slot` with K at the end of
FRAME and prints the block; K = ID | 0x4000000 sets X013's noted spell word 0x231E0000 to ID first and passes the low byte, the path of a spell
above the original's count with `--opt WIDE_SPELLS`).

**Checks** (export 7e59f50a; the program `Work/sf3pc/wide/wide4/build`; logs in `Work/sf3pc/wide/wide4/runs`; the opening battle 1 and battle 13.4 are the quick set's).
Logic = the sequence of game-logic states of the run (`--logic`, lockstep's ranges), compared state for state (`logiccmp.py`).
- *Gates at the defaults (all three variables 0).* Quick runs with `--sgl-check`: E0 equal 21,163/21,164, 2,652/2,653, 16,210/16,211, 15,245/15,246 (the one left in
  each has no scene list), 0 differ. The end frames moved from the previous export's (78d7cdfc, run on the same machine: 41,895 / 11,499 / 39,279 and E0 21,302 / 2,652 /
  16,284 / 15,352): 44,656 / 11,499 / 39,157. Play checks 35,825 / 2,850 / 34,065 (before: 36,345 / 2,850 / 40,137). **A timing shift, not logic:** with
  `--cpu-budget 16` (no counted work moves a frame boundary) the old and the new program give the same end frames (opening battle 39,716, battle 13.4 40,000, play checks
  34,665 / 2,831 / 32,505) and the same 22,721 and 19,216 logic states, state for state. At the Saturn's budget the new export counts more work per frame (loop bounds
  read through `pc_objects_now()`, the window arithmetic, and `x014_fx_fill`: 65,536 + 1,024 halfword writes at every combat's `models_init`), which moves the frames.
- *(a) objects.* Natural use: at most 27 of 256 slots (opening battle 1). SYNTHETIC (`--pc-obj-fill 30949`, one frame after X005 cleared the pool for a scene, every free
  slot below 80 given an idle paused record): with `--pc-objects 256` the scene's objects land in slots 80-96, the pool peaks at 97 in use, no fault, the logic equals the
  unfilled run's (14,526 states over 34,000 frames). With the Saturn's 80 the same scene finds no free object: `x005_obj_alloc` answers 0 and the game reads address 0xC
  (an unmapped read at frame 30,953, as on the Saturn), the logic parts at once (SGL's random state, state 12,859).
- *(b) the window.* W 16 and W 10, `--cpu-budget 16`, opening battle 1 and battle 13.4: no fault, no unmapped read, logic equal to W 8 state for state, the same end frames;
  SGL queued 4,096 polygons (W 16) and 1,600 (W 10) in a frame, most entries in one SCU DMA table 4,098, 0 dropped. The atlas: 128 (W 16) or 50 (W 10) blocks at
  0x25C55500 / 0x25C4C900, the heap 501 and 641 blocks free before it (1,805 in all). W 16 at the Saturn's budget also passes (opening battle 40,815). Quick runs at W 16 with `--sgl-check` (budget 1): E0 equal 21,351/21,352, 2,652/2,653, 18,592/18,593, 14,932/14,933; `selftest_cd_stall` reports FAULT only because its expected CD-stall hang did
  not happen at the moved timing (it played on to 44.2). *A glitch:* in a town view (S3 scene 5.1) W 10, 12 and 16 show coloured patches in the letterbox bars
  (read then as the extra blocks' polygons; **they are not**: 24.4, the backdrop sprite's texels overwritten by SGL's command slots), and the combat cut-ins' metal is
  darker (24.4: the far model's colour records over the colour ramps). Both are `--sgl-limits 1`'s, fixed in 24.4. Pictures: see
  the handover (`Work/sf3pc/wide/wide4/pictures`).
- *(c) effect slots.* SYNTHETIC platform data (`--pc-fx-set`, `--pc-fx-probe`; special descriptor word 0x821A reads `PC_SZ_FX_SPECIAL[0x21A]`, spell 300 with
  `--opt WIDE_SPELLS` reads `PC_SZ_FX_SPELL[300]`): with `--pc-fx-slots-own 1` and both slots set to block 41 at frame 5,000 (before the battle) every probe in the battle
  answers 41, and after writing 25 and 34 back at frame 33,500 the probe answers 25 and 34 (the game's own values). With `--pc-fx-slots-own 0` the game's fill
  at the combat's start replaced the frame-5,000 writes (probes 25 and 34, the Saturn's wrap), and a write after it (frame 33,500) shows (41, 41). The logic of all
  of these equals the control's (the blocks are only probed).
- *The effect-type key.* A special's slot is keyed by its effect descriptor's low byte, the type, and the PC table by `descriptor & 0x3FF`. X013's table E (216
  entries) holds 34 distinct types, all 0-36 (the Saturn's 37 slots), and variants (high byte) 0-10; the slot ignores the variant, so nothing runs out. 1,024 entries
  cover 256 types x 4 variants; a type above 36 needs a new EFFECT.BIN block (69 blocks, 0-68, now), not a wider key. Spells have 65,536 slots.

## 24.4 The two glitches of a view window above 8 blocks (2 Dec 2026, branch `wideview`)

**Finding.** Neither glitch comes from the view window itself: both are `--sgl-limits 1`'s, which a window above 8 blocks switches on (24.3). Window runs at 4x,
`--cpu-budget 16`, wide4's inputs (town: S3 scene 5.1 from the player's Sc3-Ch1 save SFORCE33_03, frames 10,000 and 13,000; open-field battle 6.1, SFORCE33_07,
AI vs AI, frames 14,750 / 15,250 / 15,500 / 17,250), on the r23 program (main bd45147, export 431d4a4f): W 16 with `--sgl-limits 0` is W 8 dot for dot at all six
frames; W 8 with `--sgl-limits 1` has the darker metal exactly as W 16 (0 dots differ between the two); the bars need both (more than 1,506 records in a frame and
the uncapped table).

**Glitch 1, the letterbox bars: SGL's command slots past VDP1's command area** (`p0/src/sglbuf.cpp`).
- The bars do not show map polygons. Every map polygon has CMDPMOD 0x1428 / 0x142C (bit 10: drawn inside the user clip), and SGL's user clip is lines 8-231 (the
  list's slot 1), so no map block reaches the bars at any W. What the bars show is 1ST's backdrop (slot 3): a scaled sprite over the whole screen (CMDPMOD 0x0868,
  RGB, transparent dots drawn) of an 8 x 1 RGB texture at VDP1 0x25C0BCF0; each texel covers 40 dots, hence the 40-dot strips, the same at the top and the bottom.
  At W 8 the eight texels are 0000.
- SGL's slave gives the SCU table's entry i the VDP1 slot 0x25C00060 + 32 i (`sgl_slv_screen`, 1ST 0x06015972). The Saturn's table has 1,506 entries, so the
  slots end at 0x25C0BCA0 (1,509 slots with the three head commands); right after them 1ST keeps its own VDP1 data (colours at 0x25C0BCC0, the backdrop's texels
  at 0x25C0BCF0, a table at 0x25C0BD00), and from 0x25C0C300 the texture heap. `--sgl-limits 1` gave the table 1 MB and the DMA clip stopped only at VRAM's end
  (0x25C80000), so a frame of more than 1,506 records wrote commands over all of that. Measured in the town at frame 10,000 (W 16, r23): the backdrop's texels
  read `0020 0014 001E 0012 0000 0012 6E5E 0220` (words +16..+30 of a stale distorted-sprite command), stale slots up to 0x25C0C2E0 and bytes of the texture heap
  at 0x25C18C00 and 0x25C1A400 changed; every quick run at W 16 has one frame of 4,098 entries (the map's 256 blocks x 16 polygons at its load), whose slots reach
  0x25C20060. The scene list's exact back end then also copied such a list over the renderer's copy of VRAM.
- **Fix.** `sglbuf_dma_clip` drops SGL's table entries at or past the command area's end (0x25C0BCA0) and counts them; a cut table gets the end command in the
  area's last slot (0x25C0BC80), so VDP1's own list stops there. `scene::SGL_CMD_AREA_SLOTS` (1,509, `runtime/video/scene/scene_exact.h`) is the same bound on
  the scene list's side: with the limits raised, `exact_prepare` sends a longer list to the host array (FROM_HOST) without comparing it whole or copying it
  over the latched VRAM; gate E0 (`--sgl-check`) compares such a frame over the slots VRAM holds plus the end command and counts it in its totals ("past VDP1's
  command area"). `--sgl-limits 1` turns the window's scene list on (a frame past the area is drawn from it; a line says so). `--sgl-tap-selftest` has the
  new cases (12 of 12). Inert at `--sgl-limits 0`: the clip runs only on the moved table.

**Glitch 2, the darker metal: the far model's colour records over the colour ramps** (the game C's layout; the platform's trigger `pc_model_polys`).
- `--sgl-limits 1` set `pc_model_polys` to 0xFFFF; the game clamps it to `PC_MODEL_POLYS_MAX` 640 (`decomp/include/sf3.h`). X014 numbers its colour records from
  VDP1 handle 0xFA00, 2 x 640 of them (`x014_models_init` 0x06094184), the far side's from 0xFA00 + 640 = 0xFC80 (`x014_model_load` 0x060948CC), so the far
  side's records 384-479 are handles 0xFE00-0xFE5F (VDP1 0x25C7F000-0x25C7F2FF). There X014 keeps three colour ramps, 32 x 4 colours each, written every frame:
  0xFE00 the near side's, 0xFE20 the far side's (m+76; `x014_model_render` 0x06095C40) and 0xFE40 the stage's (word 0x0609D2BA, `x014_vdp2_init` 0x0608FE10,
  `x014_stages_draw` 0x0608FBE4). X044 the same (`x044_model_load` 0x06078CA8, `x044_models_init` 0x0607BCB4).
- Measured (dumps at field frame 15,250, W 8 against W 8 with `--sgl-limits 1`): handles in use FA00-FBE4 / FC00-FDE4 / FE00-FE5F (ramps) / FF00-FF03 against
  FA00-FBE4 / FC80-FE64 / FF00-FF03; 13 drawn polygons of the far model (records 384 on) have CMDGRDA 0x7F000-0x7F090, inside the ramps, so they take a ramp's
  flat grey (e.g. B9CE four times) instead of their lit colours (e.g. B18C ..., EF7B EF7B A5..): the helmets', armour's and robe's darker, flatter look.
- **Guard (complete for the glitch).** `pc_model_polys` stays 0 (512, the Saturn's) with `--sgl-limits 1` too: 0xFA00-0xFDFF holds 2 x 512 records and no more
  while the ramps sit at 0xFE00. A model above 512 polygons shares its side's last record for the rest, as at `--sgl-limits 0` (no crash, 24.2). The 513-640 room
  needs the game C to move its ramps first (the request in the wideview handover: ramps first and records after, max 592; or 640 with three blocks taken from the
  texture heap's top); then the platform sets `pc_model_polys` again (one line in `sglbuf_apply`).

**Checks** (program `Work/sf3pc/v2/wideview/build`, full build on combined17's units, export 431d4a4f; logs and pictures in `Work/sf3pc/v2/wideview`).
- *W 16 fixed:* both town frames and all four field frames equal W 8 dot for dot (0 dots differ; before: 30,721 dots at town frame 10,000, all of them in the bars,
  and 1,585 / 1,109 / 2,197 / 2,228 at the field frames). VDP1 VRAM at town frame 10,000 against W 8: 1ST's data 0x25C0BCA0-0x25C0C2FF, the texture heap's textures and the
  colour-record area equal (before: 1ST's data, the heap at 0x25C18C00 and 0x25C1A400, and the records at 0x25C7E000 differed); what still differs is the atlas
  (24.3: larger, 0x25C33400-0x25C437FF), stale commands in unused slots inside the area, and the map polygons' CMDGRDA (the atlas's address). The W 16 window runs used the ini's default `scene_list = 0`: the switch turned it on. W 10 and W 12 (town, both frames): 0 dots differ from W 8.
- *W 8 unchanged:* the new program's W 8 pictures equal r23's at all six frames. Quick runs with `--sgl-check`: E0 equal 21,163/21,164 (end 44,656), 2,652/2,653
  (11,499), 16,210/16,211 (39,157), 15,245/15,246 (40,000), 3,914/3,915 (plan at 8,782). Play checks p6b_s1_battle1 35,825, p6b_s2_save 2,850, p6b_s3_battle1
  34,065. GPU = CPU at 1x on the 65 renderer snapshots: D3D12 65 of 65, Vulkan 65 of 65.
- *W 16, the quick runs with `--sgl-check` (budget 1):* E0 equal 21,351/21,352 (opening battle, 40,815), 2,652/2,653, 18,592/18,593, 14,932/14,933, 3,914/3,915, as
  wide4's; in the three runs with a battle map one drawing start each is past the command area (4,101 slots: 256 entries, 4,096 records), compared over the
  slots VRAM holds and equal; 2,592 entries dropped in that one table; every other frame at most 853 slots. `selftest_cd_stall` reports FAULT only for its
  expected hang not happening at the moved timing (24.3).
- Pictures for the owner (not committed; one per state, to flip): `Work/sf3pc/v2/wideview/pictures/` `town_f10000_*`, `field_f15250_*`, `field_f15250_zoom_*`,
  each `_W8`, `_W16_before`, `_W16_after`.

## 24.5 The ship's missing deck: scene hooks read X006's block window at the Saturn's addresses (2 Dec 2026, branch `shiptiles`)

**Seen.** S3's opening, the ship scene (X1HNSNOP), and S3 battle 1 on the same ship (X1BTL301): most of the deck is not drawn; the sea (VDP2, dark) shows through in
strips and blocks ("black tiles"). Seen with the enhanced path (perspective on), the exact path, and the scene list off, at 1x and 2x; no setting can change it, as the
headless runs' VDP1 lists already lack the polygons (opening run, frame 11,800: 283 commands against 375 in the 26 Nov program; the missing ones are the deck's 16 x 16 cells, CMDPMOD 0x142C,
textures at VDP1 0x2B700 / 0x2B900), so it is not the renderer.

**Cause (game C).** Since export 7e59f50a (SF3Sync b16c5eb4, wide ids phase 4, "46b": X006's block window in `PC_SZ_X006_*`) X006 keeps its window's block places and
models at `PC_SZ_X006_PLACES` 0x24008000 and `PC_SZ_X006_MODELS` 0x24009000 under PLATFORM_PC and reaches them through its pointers 0x06048960 and 0x060489B8. Scene
code that draws the window itself, as X006's hook 1, still reads the Saturn's tables at the fixed addresses 0x0604AD00 (places, 64 x 10 bytes) and 0x0604AF80 (models,
64 x 20). On PC those hold other data (measured at frame 11,800: the pointers hold 0x24008000 / 0x24009000, 0x0604AD00 holds colour-like words, 31 of the 64
"places" look set, the "models" point at 0x802F74A1), so the deck's blocks are never drawn (and junk entries that pass the on-screen test go to SGL). The 26 Nov program and the export before
(78d7cdfc) have the pointers at 0x0604AD00 / 0x0604AF80 and draw the deck, as Beetle does at the same moments. The functions: S3 `lib_scn02.c` `sc_quads_draw` (X1BTL301 / X1HNSNOP), `lib_scn06.c`
`QUADS_DRAW` (`sc_quads_draw_319`, `sc_quads_draw_325`), `lib_scnpipe.c` `sc_btl303_060603B0`, `sc_boro_0606037C`, `lib_xdisc.c` `sc_d_san_0605F0B4`,
`sc_hnend2_06060348`; S1 `lib_scnpipe_s1.c` `s1_btl109_0605FF08`; S2 `lib_scnpipe_s2.c` `s2_btl215_06062248`, `s2_btl227_0605F388`, `s2_btl219_060620A8`,
`x1hnsn01.c` `f_060606AC`, `x1tank00.c` `f_0605F528`. A search of the export for the window tables' Saturn ranges found no other reader (the overlays that share
0x06048D00-0x060530FF in combat and the ending, X014's effects, X031, X048, X049, use that memory for their own code and data).

**Since.** First PC program with it: wide4 (1 Dec, SF3PC 252e876, export 7e59f50a). Bisected on headless dumps at frame 11,800: the 26 Nov p7 program, bdata, sync,
combined4, pcbuffers, crash512after (export 78d7cdfc) all 375 commands; wide4 and main (431d4a4f) 283.

**Fix: game side** (request in `Work/runs/agents/2026-12-02_shiptiles_handover.md`): those functions take the tables from X006's pointers (`*(u8 **)0x06048960`,
`*(u8 **)0x060489B8`, the same addresses on the Saturn) and walk `X006_N` places (W x W) instead of 64. The platform has nothing to change; no SF3PC code changed.

## 24.6 Who still uses the moved tables' Saturn places: `--pc-vacated-watch` and the disc-bytes scan (2 Dec 2026, branch `vacated`)

(Review A of the wide ids work, `Work/runs/agents/2026-12-02_widerev_a.md`: R2, A3 and R3's list.) 24.5's fault was game C reading a table's
Saturn place after the table moved to `PC_SZ_*`. Two checks for the rest: a switch that watches those places at run time, and a scan of the
code the PC runs from a disc's own bytes.

**The switch** (`--pc-vacated-watch`, test only, off by default; `p0/src/vacated.cpp`). It watches the Saturn places of the tables the PC
moves, S3's (every scenario runs S3's engine C on the PC), each only while its table is moved (the owner's pointer holds the PC address):

| Row | Saturn place | Moved while |
|---|---|---|
| P1 X005's object pool | 0x060FA000-0x060FC43F | 0x0603CA44 (export 27) = 0x24000000 |
| P3 X006's window: cell colours, block places, models, points, shared polygons, attributes | 0x06048D00-0x0604ACFF, -0x0604AF7F, -0x0604B47F, -0x0604FF7F, -0x060500BF, -0x060530BF | each pointer (0x06048964, 0x06048960, 0x060489B8, 0x060489A4, 0x060489E0, 0x060489B4) = its `PC_SZ_X006_*` |
| P3 the per-block polygons | 0x060AB000-0x060AFFFF | 0x060489E0 = `PC_SZ_X006_POLYS` |
| P30 X014's shade table and colour records | 0x060B5C00-0x060B5FFF, 0x060B6000-0x060B7FFF | 0x0609A51C / 0x0609A520 (X044: 0x0607DE48 / 0x0607DE4C) = `PC_SZ_GOU_SHADE` / `PC_SZ_GOU_RECS` |

(P9's effect slot tables are not watched: below the original's count the game still reads them in X014's image; the PC tables only extend them.)

- *How it sees the accesses.* While on, work RAM-H's two MBs (0x060, mirror 0x260) carry `pc_memmap`'s register mark (bit 0), as
  `runtime/audio/sound.cpp` does for sound RAM. The game's C (the IR helpers) then reaches `pc_io_rd*/wr*` and the SH-2 interpreters (kept code,
  SGL's slave) reach their buses for every work RAM-H access; for the platform the MBs stay memory (`is_io` in sat.h leaves them out, so the SGL
  tap, the copies' fast paths and `bus_*` act as before). The access is made as before, with no register-path time (the helpers count their
  cycles before the test), so **a watched run keeps every frame** (checked below). The structure copies (`pc_memcpy/memmove/memset`) and 1ST's
  host memset/memcpy (bios.cpp) are noted for their caller; an SH-2 instruction fetch is not an access.
- *Who.* Game C: the unit function the host return address lies in (`disp_where`, dispatch.cpp: the nearest ORIG() start below it; the units'
  objects come first in the link). Kept code and the slave: the interpreter's PC and the file loaded there. For 1ST (SGL on its caller's behalf)
  and the platform (a DMA the C started) also the effective reader: the last function entered (sched.cpp's ring) that is not 1ST's.
- *Stale reader or reuse.* Every write and every file load (the file layer's report) to the watched places is remembered per word with its
  writer, and the file last loaded per 256 bytes. A read is OWN (counted, not logged) when the reader is the file loaded there or the file whose
  code wrote the word (an overlay's own data, SGL's matrix stack, a module's buffer). Other reads are logged at their first access, tagged VACANT
  (nothing wrote or loaded it since the start) or CROSS (another file's data, named), and "table user" when the reader is one of the moved
  table's Saturn users (P1: X005-X008, X022, scenes, 1ST; P3: X006, scenes, 1ST; P30: X014, X044, effects, 1ST): the stale-reader candidates.
  The slave reads only what the master hands it: only its VACANT reads are logged. At the run's end: per range the reads and writes while
  moved (own of them), every distinct (range, access, tag, reader) with its count, frames and addresses, and the disc's code files the PC
  runs from their own bytes (`disp_bytes_report`: no eligible unit). Lines start "vacated-watch:" (no "sf3pc:", which m2_runs reads as a stop).
- *Reading it.* "table user" is set when the reader or the one it acts for is a user, so SGL or GFS's copy (1ST) working for X014 or a
  load is flagged too: read the "for" part and "last written by" / "loaded there". A stale reader shows as a game unit reading words that
  nothing loaded there and another module wrote (or VACANT).

**Proof** (`Work/sf3pc/v2/vacated/proof.sh`: opening_battle1_ai's input and seed, `--cpu-budget 16`, 13,000 frames, headless):
- export 431d4a4f: `read 0x0604AD00 (2 bytes, 0x807D) of P3 X006 block places [CROSS, table user] by s3sc_x1hnsnop 0x06060AF0 (scene,
  X1HNSNOP.BIN); last written by s3_x009 0x0603CF44 (module, X009.BIN)`, first at frame 10,551, 230,300 reads over frames 10,551-12,999. The
  words are X009's (the opening movie player at 0x06037000, its decoder's buffers): 24.5's "colour-like words". The models (0x0604AF80) were
  read 0 times: no junk place passed the hook's x and on-screen tests, so no model there went to SGL in this stretch.
- export 431d4a4f+x006 (SF3Sync fa0abbd2, merged as 13e574c4): the read is gone (block places and models 0 reads); the rest is the same
  (below), and so is the end cycle count (5,836,166,427).

**The quick set with the watch** (export 431d4a4f, `m2_runs --sgl-check --pc-arg=--pc-vacated-watch`, `vacated/quick_watch`): every run's
numbers are the gate's (E0 21,163/21,164 at 44,656; 2,652/2,653 at 11,499; 16,210/16,211 at 39,157; 15,245/15,246 at 40,000; 3,914/3,915 at
8,782), so the watch moved nothing. Every reader of a watched place while its table was moved:
- *Stale (the game C fault of 24.5):* the X006 hook, in X1HNSNOP (0x06060AF0, frames 10,571-29,354) and in X1BTL301 (`sc_quads_draw`
  0x0605ED24, battle 1, from frame 29,395), reading X009's leftovers at 0x0604AD00. Nothing else reads a moved table's place.
- *An original out-of-range read, now with other bytes:* X012's `x012_map_terrain` (0x06074388) reads the attribute map at cells off the
  map (0x060B5F2E-0x060B5FB0, four reads in battle 13.4 at frame 13,319; once 0x060AF42A in the opening's battle 1 at 38,670). On the Saturn
  0x060B5C00-0x060B5FFF holds X014's last shade table after a combat, on the PC whatever else was last put there, so a terrain kind read off
  the map edge can differ (AI drift at the edge, not a moved-table reader). Low; noted for the game side.
- *Reuse (own data of whatever lives there now):* the opening map's file F33OP.CPK at 0x060AB000 (it uses the shared polygon set, so on
  both machines its data sits where per-block polygons would go): X006's `x006_cell_corners` / `x006_block_places` read it through X006's
  unmoved pointers 0x0604899C / 0x060489EC, X1BTL301's `sc_map_copy_heights` (0x06061B34) edits its heights, 1ST's `s1st_decompress`
  unpacks into it; in combat the EFFECT.BIN window and X031 / map-object files loaded over 0x06048D00-0x060530BF by GFS's CPU copy
  (`fs_cpu_copy` 0x0601D7D0), read by X014, SGL (for X014, X039, X002) and DMAs, the effects' own variables past their 32 KB, X014's colour
  ramps at 0x060AFC00; in a battle map the attribute map at 0x060B6000 (X005, X006, X007, X011, X012, X022, X1BTL301, X1BTL310, X006's
  BTLENKEI.DAT unpacked there), which P30's range covers only because X014's combat work area overlays it on the Saturn; SGL's matrix stack
  growing into the old pool at 0x060FA004-0x060FA014 (depth past 12, for X014's models: on the Saturn it overwrote objects there); 1ST's
  stack-mark check `s1st_stack_check` (0x06014720) scanning the old pool every frame for its own marks (review A5).
- The quick set's disc (the original S3 V1.001): no code file runs from its own bytes (206 code files, all with an eligible unit; X004.BIN,
  dead on S3, is matched by `ov_bestiary`, which carries no CRC).
- No VACANT read anywhere. The only VACANT writes are SGL's matrix stack (kept 1ST code 0x06015638-0x06015644, `s1st_1568A`) at depth 13-14
  for X014's model drawing (0x0609836C, 0x06098890, 0x06098AA8) and an X003 menu (0x06039F7C): 0x060FA004-0x060FA044. On the Saturn those
  words are X005's object 0 (+4..+0x44), so the overrun PC_SIZES.md section 5 calls "never reached" is reached in these runs; on the PC the
  pool is elsewhere and nothing is overwritten.

**The hook scenes after the fix** (export 431d4a4f+x006, watch on, `vacated/hooks_x006`): the five S3 battle saves that load hook files
(battle_s6_1_ch1_07: X1BTL303; battle_s15_1_ch3_09: X1BORO, X1BTL313; battle_s22_1_ch5_03: X1BTL319; battle_s23_1_ch5_05: X1BTLAHL;
battle_s28_0_ch6_09: X1BTL325), all PASS: no read of a moved table's place by a scene or module. Besides the reuse kinds above, two scene
library readers of the map data at 0x060AB000: `sc_scenery_tags` (lib_field1.c, X1BTL320 0x0605F8F8 and X1SNDN00 0x06060BE8) restyling the map
scenery models' attributes through the scenery records' pointers (the map's own data, put there by X006's DMA).

**Routes to the 33 hook files (R3).** From the units each recorded run loaded (`Work/sf3pc/v2/refset/rec_proof`, all of m2_runs.json on
431d4a4f, and the S1/S2 save runs): X1HNSNOP and X1BTL301 by the opening runs (quick set), p6b_s3_battle1, battle_s4_1_ch1_01, story_ch1;
X1BTL303 battle_s6_1_ch1_07, story_ch1; X1IWAOKA story_ch1; X1D_SAN and X1HNEND2 story_ch1, story_ch2; X1BORO and X1BTL313
battle_s15_1_ch3_09, battle_s16_1_ch3_12, story_ch3; X1BTL319 battle_s22_1_ch5_03, story_ch5; X1BTLAHL battle_s23_1_ch5_05, story_ch5;
X1BTL325 battle_s28_0_ch6_09, story_ch6(_dormant). No route: S3 X1BTLA5, all 14 S2 files and all 7 S1 files (the generic program's S1/S2
routes load X1BTL101 / X1BTL201 / X1OP201 / X1SNIOKI; the S1/S2 save runs, on their own `--image` programs from before the move, X1BTL101,
107, 113, 121, 129, 201, 211, 216, 222, 229). The owner's S1 and S2 cartridge dumps (`Work/saves`) may hold saves at those battles, but
`--list-saves` shows no scene; finding them is a next step.

**The disc-bytes scan (A3; `Work/sf3pc/v2/vacated/a3`: scan_a3.py with copies of review A's scripts and SF3Sync's iso.py; SF3Sync's
range_readers.py at 13e574c4, binary side, run read-only).** Every 4-byte word, in each code file the PC would run from its own bytes,
that points into a watched place outside the file's own span:
- *Original S3 disc:* nothing runs from its bytes. Inside the C units, the words in moved places are in C functions (review A2/A5;
  range_readers' two "kept original" S3 words are its own mislabels: 1ST 0x0601477C is in `s1st_stack_check`, ORIG 0x06014720, and X008
  0x0605AC38 in `x008_map_objects_create`, ORIG 0x0605AAB4, both C).
- *Translated S3 image (GS-9203_V1.001, SF3TRANS V25.1):* on this program 5 code files run from their bytes (X003, X004, X011, X017, X032:
  P1's 29 of 26 Nov are now C through the translation's engine values and the linked translation). One word: X011 0x0606B890 = 0x060B6000
  in `x011_land_task`, the battle map's attribute map (the terrain under a unit), still at 0x060B6000 on the PC: not stale.
- *The PD's EFFECT.BIN* (layout `disc` in builder images; the JP PD disc, the translated PD 6106979_V1.000 and the PD builder image of the
  nightly): every word is in its own 32 KB block window, or one of 415 words (27 blocks) at 0x06050D00-0x060530BF, the block's own variables
  past its 32 KB (in combat nothing else lives there on the PC), or block 57's two at +0x50F0 / +0x53A0 (0x060AEBE0, 0x060ACFCD; the same in
  S3's block 57), bytes of its packed 80 x 80 puff pictures (data from 0x0604D59C, e57.c:58), not addresses. Raw PD discs do not run on the
  generic program (62 / 64 of 65 code files have no unit: the PD runs from builder images with their own program, p6next's from before the move).
- *The install* (`release_test/smoke_us`: S1, S2, S3 banks with the linked translation; the play three with the watch): the folder's root
  code files all have an eligible unit (the banks' own files are directory extents the report does not list); p6b_s3_battle1 shows the same
  two hook readers as the original disc, p6b_s1_battle1 and p6b_s2_save no stale reader.

**For the game side** (none blocks the PC; the hook fix is merged in SF3Sync 13e574c4):
- X012's `x012_map_terrain` (x012.c:477) reads cells off the map, before the attribute map 0x060B6000, where the Saturn has X014's last
  shade table: a terrain kind at the map's edge can differ on the PC (drift, not a stale table). Whether the PC should give the Saturn's bytes
  there is the game side's call.
- PC_SIZES.md section 5 says SGL's matrix stack never reaches X005's pool; it does (depth 13-14, above).

**Checks** (branch `vacated`; programs relinked from the 431d4a4f units of sg8b's build and from x006chk's 431d4a4f+x006 build, `Work/sf3pc/v2/vacated`):
- Watch off, the gates: quick set E0 equal 21,163/21,164 (44,656), 2,652/2,653 (11,499), 16,210/16,211 (39,157), 15,245/15,246 (40,000),
  3,914/3,915 (plan at 8,782); play p6b_s1_battle1 35,825, p6b_s2_save 2,850, p6b_s3_battle1 34,065.
- Watch on: the same numbers in the quick set and the play three (it moves nothing); the runs take about twice as long (the opening 418 s
  against 212 s).

```
sf3pc64.exe DISC --headless ... --pc-vacated-watch                     # lines "vacated-watch: ..."; the summary at the end
python -I tools/m2_runs.py OUT --exe EXE --sgl-check --pc-arg=--pc-vacated-watch
```

**Not done:** S1 / S2 hook files and S3 X1BTLA5 (no route); story_ch1 and story_ch2 (X1D_SAN, X1HNEND2, X1IWAOKA) not run with the watch
(statically covered: their hook functions are among the 13 fixed). Not seen by the watch: the platform's own reads (sat_ptr) and M2 (not
built). A search of SF3PC for the watched addresses instead: `sglbuf.cpp`'s ORIG table holds 1ST's original SGL pointer words (0x060FA000
the DMA2 table word, 0x060F9DA8 the matrix stack) only to compare and restore them; `tools/p5_story.py --probe` read X005's pool at
0x060FA000 and now takes it from X005's export word 0x0603CA44 (the PC's pool since 431d4a4f), as npc_visit's `pc_pool` already did.

## 25. The story runs' boot in the one Gabriel's room (30 Nov 2026, branch `storyboot`)

Since SF3Sync 16c2678b (DECISIONS round 52) the boot is: power-on, the title, Start, S3's Gabriel's room (scene 1.1) where S1's five
wake-up lines (message ids 0x9CE-0x9D2, the menu's 0x9D3) play, the Begin / Load / Erase / Copy menu (cursor on Begin), Begin opening the
Campaign select, the chosen campaign's own lines and farewell, the fade into its first scene. `tools/p5_story.py --campsel` used to wait
for the Campaign select with nothing pressed in the room, so with the newer game C all three play checks hung at "message 0x9D3".

`Story.boot_campsel` now takes the one-room flow from the game's message word (`MSG`, 0x06023B04): a wake-up id in scene 1.1 before the
choice. Then: A (4 frames in 40) through the lines and the menu until the Campaign select is up; the list's own wait and presses as
before; A on through the campaign's lines; the yes / no prompt (0x99E for S3, 0x9F3 for S2, seen in `MSG`) answered No (RIGHT, A), so no
questionnaire and no name entry (the three "is this name okay?" lines are answered Yes). S3's room runs under S3's own first scene's
number (43.4), so S3's boot ends when the room's code at 0x0605E5D0 is gone after the farewell (0x9A9); S1 and S2 end as before (38.1,
46.1 on the bank's table). A save is Load in the menu: LEFT once, A (after the menu's 0x9D3 plus 40 and 80 frames). A build without
a wake-up id in the room keeps the old start (the old build's three play checks unchanged: 37,385 / 2,655 / 37,626).

**A transform fix found on the way.** The room's Load lists every scenario's games only through x032's `#if OPT_SAVE_UNIFIED &&
BANK_ALL` (its file-menu setup's n 4). The switch transform knew only the units' own -D names, so it folded the generic program's
`-DBANK_ALL=1` to 0 in that mixed condition and the S2 save said "No record to load" (a plain `#if BANK_ALL` stays the
preprocessor's and was right). `m3/build.py` now hands `pc_layer.generic_defines` to `rt_switch.transform_build` (`defines`), which
reads them as the builder's (RTV_ helpers), and they are part of the transform's stamp. An S3 save loaded once on a probe and then
looped on S1's closing pair 0x9E2/0x9E3 in scene 2.10 (before the fix; not followed up, not in the three runs).

Checks (the install `release_test/smoke_us`, export d9c877af, the program `limits/combined9/build` = wideids1 + this): p6b_s1_battle1
PASS at 36,345, p6b_s2_save PASS at 2,850 (the room's own Load, no write), p6b_s3_battle1 PASS at 40,137; the quick runs' E0 and end
frames unchanged (21,302/21,303 at 41,895; 2,652/2,653 at 11,499; 16,284/16,285 at 39,279; 15,352/15,353 at 40,000); the old
program (`v2/sg4c/build`, export 940e0803) PASS at 37,385 / 2,655 / 37,626. The runs file is unchanged.

## 26. Wide shop ids on PC (1 Dec 2026, branch `wide6`; SF3Sync e8ec782d, wide ids phase 6)

The game C of phase 6 widens the shop id (`OPT_WIDE_SHOPS`, X023: `WIDE_SEL` accessors and the `x023_wide_*` helpers; the
SHOPS window 0x23600000-0x236FFFFF, sub-blocks 0 and 1 u16, 2 and 3 u32, data the install fills). On PC the switch is a
runtime flag (`--opt WIDE_SHOPS`) and the window lies in the mapped, zero-filled game part of the extension region.

Checks (export e8ec782d, full build, `Work/sf3pc/wide/wide6`):
- widecheck WIDE_SHOPS on against off, data unchanged, over the quick set plus `shop_destonia` (the Destonia weapon shop:
  a weapon sold, one bought; now in the quick set): ALL EQUAL (opening 22,721, town 2,778, selftest 19,532, battle 13.4
  19,216, shop 4,044 logic records); the control (switch at 0 on both sides) ALL EQUAL.
- SYNTHETIC (`--test-shop-id NEW[@ORIG]`, p0/src/shoptest.cpp, a test-only option: the shop id a scene passes to
  `x023_weapon_shop` / `x023_item_shop` replaced, logged "SYNTHETIC shop id"; with p5_story's poke/peek plan steps for the
  sidecar planes and a list-table row): shop id 1000 (row 41+, town 3) and id 300 with an empty sidecar, switch on, and id
  300 switch off: all four plans run through (enter, buy, leave) without a fault.
- idsites recall for shops: 3 of 4 accessor lines found; the miss is x023.c:1425 x023_list's `WIDE_SEL(SHOPS,
  SHOP_LISTS[k], ...)`; additions at function level 2 of 3. (Monsters 62/62, specials 14/15 unchanged.)
- The data side's pitfalls (not triggered): a town above DEAL_LISTS / HAGGLE_LISTS's length reads past those tables; a row
  above 40 with a list entry of 0 reads past SHOP_LISTS, as the original does for ids over 140.


## 27. Wide spell and class ids on PC (1 Dec 2026, branch `wide79`; SF3Sync 4d864eeb, wide ids phases 7 and 9)

The game C of phases 7 and 9 widens the spell id (`OPT_WIDE_SPELLS`, `wide_spells.h`: SPELL_UGET*/UPUT, SPELL_XGET/XPUT,
SPELL_ITEM, SPELL_ICON_OFS, `spell_t`, `pc_spell_fx_id`; X007's sites added by phase 9) and the class id plus the tiers
(`OPT_WIDE_CLASSES`, `wide_classes.h`: CLS_REC/PUT/NAME, the tier tests, CLS_PROMO1, CLS_ROW_*, CLS_START, CLS_TRY/UNDO). On PC
both are runtime flags (`--opt WIDE_SPELLS,WIDE_CLASSES`); the planes are in the SPELLS window 0x23100000 and the CLASSES
window 0x23200000 (section 24); the tables for ids above the original's are `PC_SZ_SPELL_ROWS` 0x242E9000 (20 B a spell),
`PC_SZ_FX_SPELL` 0x24048000 (s16) and `PC_SZ_SPELL_ICONS` 0x24429000. Build: full, export 4d864eeb, units from 78d7cdfc
(`Work/sf3pc/wide/wide79`). **The planes are big-endian words, like all of the game's memory** (`PC_IDX_U16` is read by lowered
C): a test or a data file writes `012E`, not `2E01`. (A little-endian poke of CLASS_PL_PROMO was read as class 11,775 and the
promotion panel asked for message 0x19F + 11,775: a block past the message table, a wild read and a text loop that never ends;
the original's `x003_open` has no bound on `msg / 256`. The data side must write the planes big-endian.)

### 27.1 idsites recall (`tools/idsites/idsites.py recall`, now spells and classes too)

Ground truth added for the two kinds: the header's accessor macros with the switch off, the `WIDE_SEL(KIND, ...)` lines, `spell_t` /
`class_t` locals that are not plain declarations, and the `pc_spell_*` / `pc_cls_*` calls. Lines inside `#ifdef PLATFORM_PC` blocks are
"not compiled" in the checker's configuration and are not counted. A second table per kind: the checker's own sites by file, converted
(on or beside a converted line) or left narrow (`leftover_<kind>.csv`), to hold against the "stays narrow" columns of WIDE_IDS.md
sections 7 and 8. Export 4d864eeb (monsters, specials and shops: the earlier runs, rerun on this export):

| Kind | Line-level found | Notes |
|---|---|---|
| spells | **60 of 74 (81.1%)** | 11 lines not compiled (PLATFORM_PC blocks). Misses: pointer walks `SPELL_UGET(p)` in x012 `x012_unit_spells` and `x012_spells_type` (the checker does not follow `p = record + 0x24`), the HR_SP / HR_LV pair copies through `*(spell_t *)` in `x012_compact_lists` and `x012_ai_heal` (8 lines), `SPELL_UPUT(&r[36 + k * 2], sp)` in x031 and x033 `level_up`, and `x013_fx_code`'s `WIDE_SEL(SPELLS, pair[0], (u8)pair[0])` |
| classes | **59 of 59 (100%)** | 6 lines not compiled |
| monsters | 57 of 57 | 62 of 62 at e8ec782d: five `MON_ID` lines became `CLS_NAME`, which the classes row counts; additions 7 of 14 as before |
| specials | 14 of 15 | as before |
| shops | 3 of 4 | as before |

X007 is found: 21 spell lines converted (`x007_entry_reach`, `x007_target_pick`, `x007_player_turn`) and 1 left narrow (3152: `act[1]`
is already s16, the documented row); 14 class lines converted. The per-file split matches WIDE_IDS.md: every module with zero converted
spell lines is in the section 7 not-converted list (x018, x019, x026, x045, x046, splitbtl, bprep, banks, bestiary, the scenes, pd/x026,
pd/x032; x044 is converted by its PLATFORM_PC block, which is not counted), and the class modules with zero converted lines are in the
section 8 list. **Not in the section 8 list, but narrow readers of the class byte** (a class name or number shown from record +0x78; wrong
only for a class above 255): X022 `x022_join_force` and `x022_join_force2` (571, 586, 591: the class as a message argument), X025
`x025_page_draw` 327 and X035 `x035_panel` 249 (message 0x19F + class), `bank_s1_x022_join` in banks.c 420, and 1ST's
`s1st_debug_number` (debug text).

### 27.2 widecheck, data unchanged (`tools/widecheck.py`, WIDE_SPELLS + WIDE_CLASSES on against off, `--cpu-budget 16`)

ALL EQUAL. Logic records: the quick set opening 22,721, town 2,778, selftest 19,532, battle 13.4 19,216, shop 4,044; church_promote 3,434
(a second promotion; the character is level 1 after it) and item_field 1,101; and four new real-play runs: wide79_magic 1,416 (Gracia's
Aura from the battle menu), wide79_item 1,415 (an item with a use spell; TEST WRITE: item 84 poked into an empty slot), wide79_levelup
1,603 (the same battle played by A taps: Kate levels up 16 to 17, EXP 76 to 14) and wide79_field_magic 888 (the field menu's Magic: the
spell list, Aura "cannot use"). The control (both sides with the switches at 0) is ALL EQUAL on the same runs. Together they cover
promotions, level ups, EXP, a player turn that opens the spell menu (`x011_spell_pick`, `x007_entry_reach`, `x007_target_pick`) and the
item menu (`x011_item_menu`, `x011_item_pick`, `x007_target_pick` on an item), and the field magic menu.

The two battle menu runs (`tools/m2_inputs/wide79_magic.txt`, `wide79_item.txt`) are macros (`--macro`, p0/src/macro.cpp) from the
owner's Ch7 save SFORCE33_11 (the final battle, scene 32.1; the save stays in Work, never committed): A taps until the command menu is
open (the menu record 0x0606F440 holds icon handles instead of 0x80000000, so the press comes at the same game moment at any CPU budget;
a frame-counted schedule cast the spell at budget 1 and attacked at 16), then LEFT (Magic) or RIGHT (Item) and A presses.
`tools/m2_runs.py` now substitutes `{repo}` / `{work}` in a run's `pc_args`.

### 27.3 SYNTHETIC checks (labelled in the run names, the macros' headers and the logs; the pokes are test writes)

Switches on, `--cpu-budget 16`, logs in `Work/sf3pc/wide/wide79/syn3` (all seven PASS). The class rows of the battle module X033 are an
overlay that comes back from the disc at a level up, so the battle run changes only plane bytes (class 332 = byte 76 + hi 1); the church
runs poke the resident rows (class 300 = byte 44 + hi 1). Planes and tables are written as big-endian words.
- **class 332 clone** (`wide79_syn_class332`): Kate (character 40, class 76, tier 2) with her record hi byte 1 (CLASS_PL_UNIT[228]), her
  X033 row hi byte 1 (CLASS_PL_ROW[123]) and CLASS_PL_TIER[332] = 3: the logic log equals `wide79_levelup`'s record for record (1,603),
  so the level up (16 to 17, the same HP and stat gains), the EXP and `x033_class_row` took the class from the planes. (A first try with
  the row's class byte poked, which the disc's rows undo, gave a level up with no stat gains: `x033_class_row` found no row.)
- **class 300, second promotion** (`wide79_syn_class300_p2`, the Dormant church SFORCE33_08): Donhort (record 32, class 33, level 21) made
  class 300 (record byte 44 + CLASS_PL_UNIT[220] = 1, CLASS_PL_TIER[300] = 2), his X033 row (class byte 44, CLASS_PL_ROW[44] = 1) and
  second-promotion row 32 (class byte 44, CLASS_PL_P2[64] = 1; next class 301: byte 45, CLASS_PL_P2[65] = 1; the row of class 301: byte 45,
  CLASS_PL_ROW[115] = 1, CLASS_PL_TIER[301] = 3). The priest offered the promotion (`x024_can_promote` through P2_CLS and P2_NEXT), the
  panel showed both classes with the gains of the row, and the promotion made the record class 301 (byte 45, level 1). The class
  panel's text is message 0x19F + class: the game's own message 0x2CB reads "BTL321" and 0x2CC "BTL322" (debug labels, not class names:
  the data side's names for ids above 255; no fault).
- **first promotion to 301** (`wide79_syn_class301_p1`, the Destonia church SFORCE33_06): Kate made class 5, level 10 (tier 0),
  CLASS_PL_PROMO[5] = 301 + 1, her row of class 37 made class 301: the panel offered the first promotion (not class + 32) and the record
  became class 301.
- **spell 300, battle menu** (`wide79_syn_spell300`): Gracia's slot 0 = byte 44, level 1, SPELL_PL_UNIT[876] = 1; a row of my own at
  `PC_SZ_SPELL_ROWS + 300 * 20` (a heal of one unit, 6 MP) and `PC_SZ_FX_SPELL[300]` = block 3. The spell list shows it, the reach
  (`x007_entry_reach`) and the target pick (`x007_target_pick`, the size from the PC row) run, `x007_player_turn` takes `act[1]` = 300,
  and the cast costs the row's MP (83 to 77; the real Aura's 18 in the control).
- **spell 300, field menu** (`wide79_syn_spell300_field`): listed in the Magic menu with the PC row's MP (6; its name is message
  0x4D2 + 300, "the hold's key": the data side's); using it says "cannot use": `x008_field_effect` compares the original ids (a "stays
  narrow" row of section 7), the same answer the real Aura gives with nobody hurt.
- **spell 300, AI** (`wide79_syn_spell300_ai`): the only spell of an AI-controlled Gracia (an attack row of my own): the AI evaluates it
  (`x012_ai_magic` and `x012_castable` run) and does not pick it in 4,000 frames, as it picks none of her real spells in the control
  (it attacks). **An AI cast was not arranged.**
- **save and reload** (`tools/saves/savewide_check.py --steps SABRL`, the church's own Save by the pad, S2 save SFORCE32_04; steps R and L
  are new): character 5's record made class 300 and spell 300 (record bytes class 44, slot id 44 level 3, both hi bytes 1). The Save wrote
  `spells_unit` and `classes_unit` (plane offsets 20 and 245); a new run with that container alone and other bytes poked into the planes
  before the Load got exactly the file's planes back (restored, not merged) and the record bytes, so class 300 and spell 300 level 3 are
  there after the Load, and a second Save carries them again. Steps S, A and B pass as before.

### 27.4 Gates on the final exe

Quick set with `--sgl-check` (five runs, E0 equal): opening 21,302/21,303 at 41,895, town 2,652/2,653 at 11,499, selftest 16,284/16,285
at 39,279, battle 13.4 15,352/15,353 at 40,000, shop_destonia 3,914/3,915 (plan at 8,782). Play checks: p6b_s1_battle1 36,345,
p6b_s2_save 2,850, p6b_s3_battle1 40,137: exactly the expected numbers, no shift.

### 27.5 Not done, and pitfalls for the data side

- A spell's name and description (messages 0x4D2 + id, 0x35C + id) and a class's name (0x19F + id) above the original range read other
  messages of the game; a new id needs its own text. A new spell needs its `PC_SZ_FX_SPELL` block (an unfilled entry is block 0) and its
  row (an unfilled row is zeros); `x013_split_spell`, the healers' EXP and `x013_spell_heal`'s cap compare original ids.
- Unit records copied elsewhere (splitbtl, bprep) do not carry the hi bytes; the planes' unit index is the record's address.

## 28. The PC reference set (2 Dec 2026, branch `refset`)

The owner's decision (sheet row S2, 1 Dec): everything is replicated on the PC first as a proof; after that the PC is
checked against its own recordings and the PC and the Saturn can specialise. The reference set is those recordings:
`tools/m2_runs.py` runs the scripted runs of `tools/m2_runs.json` (S1, S2, S3, the Premium Disc, the Synchronology) and
writes, per run, the numbers and hashes a rerun with the same inputs must reproduce exactly.

**What a rerun must reproduce** (everything but the wall time; the inputs are fixed: the run's seed where it has one,
`--cpu-budget` 1 unless the run says otherwise, the SMPC clock at its fixed start 2026-11-22 12:00 unless `--rtc`):
- the verdict, the faults' kinds, the exit code;
- the course: the scenes with the frame of each, the end frame, the battle's end (frame, outcome, the scene it leads to),
  a story run's battles;
- gate E0's totals (drawing starts, equal, differing, without a scene list) with `--sgl-check`;
- the SHA-256 of the logic log (`pc.logic`: the logic ranges, a record when they change) and of the full log
  (`pc_full.logic`: every frame, with SGL's random state) of the runs that write one (the scripted runs; a story run does
  not: its log is about 22 KB a frame);
- the SHA-256 of every file in the run's save folder (the game's own saves on the way, the imported record included). A
  save container (docs/SAVES.md) is hashed without the program's version string: its mod record's `"runtime"` key is
  taken out, and with it the two header lengths that follow from the record's (`save_sha` in `tools/m2_runs.py`); every
  other byte counts, the save's own bytes, its date, name and blocks among them. So a rebuilt program gives the same hash
  for the same save (reference format 2, 3 Dec 2026; format 1 hashed the whole file, and every build changed every save
  hash: the version string is "sf3pc <git describe>" of the checkout the program was built in, and its length moves the
  header's 16-byte alignment, which is why S1's file 4 measured 13,160 bytes on one program and 13,144 on the next).
The file holds no game data, saves, states or pictures: numbers, scene ids and hashes only. The run's inputs sit in it
too, with the program's file name, SHA-256 and SF3PC commit and the decomp export's commit.

**Commands.**
```
python -I tools/m2_runs.py OUT --exe BUILD\sf3pc64.exe --set all --sgl-check --jobs 2 --record-ref REF.json --exe-commit SF3PC_COMMIT --export-commit EXPORT_COMMIT
python -I tools/m2_runs.py OUT --exe BUILD\sf3pc64.exe --set all --sgl-check --jobs 2 --check-ref REF.json
```
`--group proof|synthetic|all` splits the runs marked SYNTHETIC (their `what` begins SYNTHETIC: a test input the game could
not produce itself) from the rest; `--merge-ref` adds to / replaces runs in an existing REF.json; `--only A,B` runs a subset
(a check compares the runs it ran). `--runs FILE` takes another run list (`Work/sf3pc/release_test/runs_us.json`: the
install's three play checks). Do not add `--slim` or `--beetle` to a recording: the first removes the logic logs the
hashes come from, the second brings the Beetle comparison (a separate check, below). A check prints a line a run
(`EQUAL`, or the fields that differ with both values) and exits 1 on a difference; a different program (SHA-256) is a note,
not a difference: that is what a check is for. A format-1 reference is converted from its recording's kept run folders:
```
python -I tools/m2_runs.py RUN_FOLDER --rehash-saves REF.json [--rehash-from OTHER_RUN_FOLDER ...]
```
(every run's save hashes taken again from the first `<folder>/<run>/saves` whose files' plain SHA-256 are the recorded ones,
so they are the files the reference was made from; the old file stays as `REF.format1.json`; a run whose files are gone is
marked `saves_unverified` and its saves are not compared until it is recorded again). A check against a format-1 file
compares everything but the saves, with a note; `--merge-ref` into a file of another format is refused.

**The rule.** A difference is a finding, not noise: a timing difference (a frame count that moved, a scene entered later)
is acceptable when its cause is explained (a platform change that costs counted work, a changed wait); a difference in the
logic log, the saves or the course's scenes is a logic difference and a fault until explained. A change that is meant to
change the game (a PC specialisation) re-records the runs it touches in the same commit, and says why.

**Judged against the Saturn or not.** The reference is the PC's own measurement. Gate E0 compares the PC's exact SGL back
end with its own scene list, not with the Saturn. Runs marked `"beetle": true` also have a Saturn comparison (`--beetle`:
Beetle gets the same presses at the same game moments; the first difference is `equal`, `drift` (SGL's random state already
apart and the difference in the turn order or the units' records: allowed) or `split` (a fault)); the reference only
records `against_beetle` for them and the Beetle verdict when the run was made with `--beetle`.

**The official recording** waits for the PC's own copy of the game C (the private SF3PC-decomp repository): build the
program there, then record with the command above (about 82 minutes at `--jobs 2`, behind `gate.ps1 2`). The trial
recording (below) was made on SF3PC main bd45147 with the game C units of the decomp export 431d4a4f: scratch
`Work/sf3pc/v2/refset/` (`ref_431d4a4f.json`, `ref_431d4a4f_us.json`), numbers in the handover
`Work/runs/agents/2026-12-02_refset_handover.md`.

**Trial numbers (bd45147 + 431d4a4f, `--sgl-check`, `--jobs 2`).** 66 runs of the proof group: 4,914 s wall (82 min), the
runs' own times add up to 9,651 s; the six SYNTHETIC runs 143 s; the install's three play checks (`runs_us.json`) end at
35,825 / 2,850 / 34,065 as expected. 70 PASS (with the two added runs), 4 WARN (story_ch2, story_ch6, story_ch6_dormant, p6_pd_battle1: the known
BIOS-area and unmapped reads, unchanged). Rerun in check mode (six runs, three of them twice): all equal.

**Two runs added (2 Dec).** `p6_s1_battle18_save` (the owner's S1 file 2, SFORCE31_01, scene 18.1: battle 18 in progress) and
`p6_s2_battle22_save` (the S2 Ch4 file, SFORCE32_04, scene 22.1), both on the Definitive Standalone images and programs of
`p6_s1_save` / `p6_s2_save` (seeds are those of the same images' Beetle boots). PC: PASS at frames 5,658 and 32,931 (S2: a
forced win). Against Beetle (`--beetle`): S1 equal to the end (PC 5,667 / Beetle 7,468), S2 drift from PC 3,957 / Beetle 5,638
(a unit's record, the random state already apart). Without the Beetle boot seed the first difference is at boot (frame 48):
a Beetle comparison of a new image's run needs its seed from the first Beetle run (`emu_seeds.txt`).

**Eleven runs added for S1, S2 and the Premium Disc (2 Dec, branch `refruns`).** The set was thin outside Scenario 3, so
eleven runs were added in the pattern of `p6_s1_battle18_save` / `p6_s2_battle22_save`: the owner's own save (the file
stays in `Work/saves` or `Work/incoming`, the json refers to it by path), one battle continued AI vs AI on the Definitive
Standalone image and program of the same scenario (forced win after 30,000 frames), on to the next scene; each marked
`beetle` with the same Beetle seed as its image's other runs. All eleven are in `tools/m2_runs.json` and in the trial
reference (`Work/sf3pc/v2/refset/ref_431d4a4f.json`, 85 runs; the earlier file is kept as
`Work/sf3pc/v2/refruns/ref_431d4a4f.before.json`).

| run | save (record, scene) | PC end frame (reference) | against Beetle |
|---|---|---|---|
| p6_s1_battle6_save | S1 file 1, SFORCE31_02, 6.1 | 7,545 PASS, to 44.1 | drift (PC 2,327 / Beetle 3,749: character record 0x2) |
| p6_s1_battle12_save | S1 file 1, SFORCE31_20, 12.1 | 30,627 PASS, to 70.1 | drift (2,357 / 3,833: record 0x3) |
| p6_s1_battle26_save | S1 file 2, SFORCE31_30, 26.1 | 33,610 PASS, forced win, to 136.1 | drift (2,363 / 3,853: record 0x6) |
| p6_s1_battle34_save | S1 file 3, SFORCE31_25, 34.1 | 32,065 WARN, forced win, to 149.1 (an unmapped read of 0x012C0002, see below) | drift (2,793 / 4,433: record 0x9) |
| p6_s2_battle7_save | S2 Ch1, SFORCE32_01, 7.1 | 4,149 PASS, to 47.9 | drift (1,909 / 3,131: record 0x15, AI word) |
| p6_s2_battle17_save | S2 Ch3, SFORCE32_12, 17.1 | 32,515 PASS, forced win, to 111.11 | drift (1,931 / 3,242: record 0x14) |
| p6_s2_battle28_save | S2 Ch5, SFORCE32_07, 28.1 | 32,401 PASS, forced win, to 159.5 | drift (1,976 / 3,322: record 0x14) |
| p6_s2_battle35_save | S2 Ch6, SFORCE32_27, 35.1 | 6,457 PASS, to 191.1 | drift (1,996 / 3,427: record 0x1b) |
| p6_pd_battle1_class1 | PD: Sc3-class1 save, SFORCE33_02 as the party | 35,592 WARN (BIOS-area read, known), forced win of Special Battle 1, to 5.1 (Special Battle 2) | drift (4,096 / 5,130: turn order, random state apart) |
| p6_pd_battle1_class2 | PD: Sc3-class2 save | 35,591 WARN (same), to 5.1 | drift (4,096 / 5,131: turn order) |
| p6_pd_battle1_class3 | PD: Sc3-class3 save | 19,545 WARN (same), Special Battle 1 won, to 14.4 | drift (4,096 / 5,130: turn order) |

(End frames are the recorded, default-seed runs; the Beetle runs use the Beetle boot seed, so their PC frames differ:
S1 battle 6 ended at 10,905 there. Every drift is the random state already apart before the first differing record: the
allowed AI drift. No split in the eleven.) The PD runs use the PD's own class-variant S3 saves as the party for Special
Battle 1; the Special Battles past the first are reachable only as far as the PD program's boot goes (Special Battle 1,
then the hub or Special Battle 2), so two runs reach scene 5.

Checked: `--check-ref` on `p6_s1_battle6_save` and `p6_s2_battle7_save`: EQUAL (frames, scenes, saves).

Two attempted runs were left out, both findings and not faults of the PC. `p6_s1_battle24_save` (S1 file 2, SFORCE31_22,
scene 24.1): the forced win does not end the battle on either machine (PC 31,800: 7 enemies to 0 HP; Beetle 33,000: 10
enemies), and the run stays in 24.1 to its frame limit on both: the battle needs something other than the standing
enemies at 0 HP. `p6_s2_battle43_save` (S2 Ch6, SFORCE32_23, scene 43) is not a battle but the ending's field stretch
(from 182.1 the story rules walk the rooms), and the walk is random-driven: at the same talk the NPC stands at 126,1180
on the PC and 139,1183 on Beetle, the room has 13 targets against 9, and Beetle's game moves on by itself to 176.4
where the PC's does not; the first differing bytes (game state at 0x06030C6C, PC 13,625 / Beetle 15,907) follow the
random state parting, so it is the walk's NPC randomness, not a proven logic fault. They were replaced by battles 26 and 35.
(The decomp session's reading of battle 24, 2 Dec, still to be confirmed by a 46,000-frame Beetle run: after the forced
win a long scripted scene plays, the message word stepping 0x991 to 0x99c, so the run ended before it did. The provisional
rule: force the win, then wait for the scene; reinforcements arriving later must be at 0 HP too.)

**S1 battle 34's read of 0x012C0002 is the original game's (the decomp session, 2 Dec).** X012's spell-target list
(`x012_list_spell_targets`, S3 0x06072438, 0x06071EAC in the S1 image) rejects only spell areas above 4, so an area 0
indexes the 8 bytes before its area table (0x0607B9D0), which hold the pointer 0x012C0002 and the count 38. The original S3
X012 has the same guard and bytes, the decomp's C matches it, and Beetle logs the same 38 x 3 byte reads. On the Saturn
0x01000000-0x01FFFFFF is MINIT / SINIT (writes only); a read gets the open bus (the data-bus latch). The PC answered 0
there already; since this change (`p0/src/io.cpp`) such a read is noted once as `sf3pc: open-bus read of ...` and is no
longer an "(unmapped)" fault, so the run's WARN becomes PASS once the p6 programs are rebuilt (they are prebuilt, see
above). Whether the original guard is a bug to fix is the decomp's and the owner's question; a fix would remove the read.

`wide79_item` (an item poked into a slot) now begins `SYNTHETIC wide79:` and so belongs to the synthetic group
(`--group synthetic`); the reference entry was re-recorded with `"group": "synthetic"`.

**Counts per scenario now (the 85 runs of `m2_runs.json`):** S1 9, S2 9, Premium Disc 4, Synchronology 1, S3 62 (55 proof +
7 SYNTHETIC); plus the install's three play checks (`runs_us.json`: S1, S2, S3). Beetle-marked: 35 of 85.

**The x006 reference (3 Dec 2026).** The reference for the PC's game-C base 431d4a4f + the X006 ship-deck fix is
`Work/sf3pc/v2/refx006/ref_431d4a4f_x006.json` (85 runs, exe SF3PC 10423d6, export `431d4a4f+x006`, recorded 3 Dec 2026,
5,982 s at `--jobs 2`) and `ref_431d4a4f_x006_us.json` (35,825 / 2,850 / 33,346). It replaces `ref_431d4a4f.json`
(bd45147 + 431d4a4f), kept for comparison. Both pairs are format 2 (`--rehash-saves`: every run's saves were in its kept run
folder; the format-1 files stay as `*.format1.json`). Against the old reference: the saves are equal in 81 of 85 runs (the
other four are story runs whose course moved); the logic and full-log hashes differ in battle_s4, s6, s15, s16, s28 and
opening_battle1_ai, the full-log hash alone in opening_battle1_taps and selftest_cd_stall; the courses moved in those six and in
p6b_s3_battle1 (33,346, was 34,065), story_ch1, story_ch3, story_ch6 and story_ch6_dormant.

**Why they differ: the X006 fix, through counted time (explained; no fault).** Handover
`Work/runs/agents/2026-12-03_refdiff_handover.md`. Every changed run passes a scene whose X006 hook the fix corrected (24.5):
X1HNSNOP / X1BTL301 (the ship), X1BTL303, X1BORO and X1BTL313 (which share `sc_boro_0606037C`), X1BTL325. There the hook now
draws the window's real blocks instead of what lay at 0x0604AD00: in the drawing starts of gate E0 the same frame holds 64
entries / 1,024 records instead of 0 / 0 (battle_s4, frame 8,584), 186 / 1,100 instead of 122 / 76 (s16, 8,589), 74 / 1,034
instead of 10 / 10 (s28, 8,592). (Runs through X1BTL319, battle_s22 and story_ch5, have the same lists before and after and did
not change.) Bisected without a build on two programs that differ only in the export (`Work/sf3pc/v2/vacated/build_base` and
`build_x006`, both SF3PC a64f8cb with no palette guard): battle_s4, s6, s15, s16 and s28 each reproduce the old reference on the
first and the new one on the second (logic hashes, course, E0; the saves equal without the version string), so none of the
platform changes bd45147..10423d6 (bdpal, SG8, wideview, the open bus, the vacated watch) moves anything; the
opening agrees (`x006chk` = new, `speckle/build2` = old), and story_ch1 on `build_x006` equals the new reference. At `--cpu-budget 16` (no game frame spills past its V-blank) the unfixed and the fixed program write the
same logic log (the opening, x006chk's why runs) and, for battle_s16, the same full log, every frame's random state included (both
win at 22,007), so the fix acts through counted time only. The mechanism, from the full logs: the extra drawing is master work, some
game frames then end on the other side of a V-blank (battle_s4 frame 9,365: the same place words, x written before the V-blank on
one program and after it on the other); SGL's random state is stepped once a game frame (`sgl_frame_synch`) besides the frame's own
draws, so first the same draws come a frame later (opening_battle1_taps and selftest_cd_stall stop there: one to seven steps apart
for a frame or two, equal again, the logic equal in every frame), then, with the game frames falling otherwise against the
V-blanks, a wait or a loop that runs to a moment holds another number of game frames and so of draws, with the logic states still
the same (the opening's battle: one game frame and 24 draws fewer by frame 31,876; s16: 10 game frames of 7 draws fewer before
message 0x9C5, 9,641 against 9,661), and the next AI choice draws other numbers. The first differing logic state is a unit
record or the turn order each time, with the random state already apart: the drift the AI rule allows, and the outcomes follow
(s16 won -> lost, s28 lost -> won, s6's loss gone, story_ch1's battle 7 no longer lost at the first attempt). The opening and S3
battle 1 ended earlier (by 8,141 and 719 frames) because their AI battle is another battle, not because anything costs less: the ship scene and the battle start are at the same
frames (29,355; 24,706), and the force lost sooner (4 of 6 enemies still standing at the end instead of 2); E0's 416 extra
drawing starts are those 8,141 frames spent after the battle, where the scenes draw at 0.50 a frame against the battle's 0.45. The
trial reference's courses were the ones made with the fault (the hooks reading the film's leftovers); the x006 reference draws
the blocks the Saturn draws.

**The first pin's reference (4 Dec 2026).** The pin (`decomp.lock`) is SF3 Decomp 0cdec33c, tag pc-pin-1: ec706581 plus
one PC-only fix in X1BTLAHL, where `sc_whirl` now gets the original's 6 arguments instead of 4 (scene 141.6 after S3
battle 23 hung on the PC). The reference is `Work/sf3pc/v2/pin1/ref_pin1.json` (84 runs: 76 PASS, 8 WARN, the known
BIOS-area and 0x012C0002 reads) and `ref_pin1_us.json` (36,706 / 3,300 / 37,825). It was recorded on SF3PC eaa2809 at
`--jobs 1` with `--slim`.
- Main set: 70 runs.
- p6b set: 5 runs, re-recorded on the new install (`runs_p6b.json`) and merged.
- P6 runs: 14 runs with their own image-built programs, merged.
- p6b_sync_newgame is dropped, as in the ec706581 reference: no sync install of the new format exists.

Against the ec706581 reference (`Work/sf3pc/v2/fresh7/ref_ec706581.json`), 82 of 84 runs are identical: logic and
full-log hashes, saves, end frames. The other two are the runs that hung there and now end:
- battle_s23_1_ch5_05 ends at frame 39,999 (it had stopped at 23,503);
- story_ch5 ends at frame 121,898 (it had stopped at 86,035).

The US set is identical. So the fix changes nothing but the scene it fixes.

**The second pin (9 Dec 2026).** The owner moved the pin to SF3 Decomp 6697646e, tag pc-pin-2 (decomp main, 8 Dec), after its candidate
check and a test install of its setup ("Yes, move the pin to 6697646e"). The reference is `Work/sf3pc/v2/pin2/ref_pin2.json`
(84 runs: 76 PASS, 8 WARN, as pin 1's) and `ref_pin2_us.json` (37,066 / 3,300 / 35,945), recorded on SF3PC 301e25a's
candidate build (cand66) at `--jobs 1` with `--slim`. Against pin4c's (59179042) set, 82 of 84 runs are identical, and the
US set is too. The other two differ in timing only (cause B): battle_s16_1_ch3_12 is lost at 23,856, not 24,016, and
battle_s22_1_ch5_03's full-log hash differs. Their logic logs are byte-identical at `--cpu-budget 16`. The shift comes from
the Spell Looks hooks in effects 1, 27 and 46 (SF3 Decomp cdb061f6): a runtime switch read on the PC, an `#if` on the Saturn.
- The program needs one PC-side entry to build: rt_hand.json keeps 1ST's `#if CART_USERS` cartridge boot block
  compile-time (`optional`). The decomp fixed it on 3c8dc913, so the entry can go when the pin reaches that commit.
- The setup built from it (SF3PC 85be92b's installer) needed three installer fixes:
  the layout record made with the install's builder environment, the films kept in their original form, and S1's
  transplanted code turned back through the battle modules' relink maps only. With them, a fresh install of the owner's
  discs (S1 US with its translation linked, translated S2/S3) passed p6b_s1_battle1 (36,706), p6b_s2_save (3,340) and
  p6b_s3_battle1 (35,306).

**The third pin (10 Dec 2026).** The pin moves to SF3 Decomp 3ef8f4eb (decomp main, 10 Dec: the review rev3 fixes P1, P3,
P10, P11 and PD Confuse L3, the Saraband sea fix 222874d8, Rogan joins), the owner's call made beforehand ("New pin if it
passes"), after its candidate check (cand3e). The reference is `WorkingFiles/sf3pc/cand3e/ref_cand3e.json` (84 runs: 76 PASS,
8 WARN, as pin 2's) and `ref_cand3e_us.json` (36,706 / 3,340 / 35,306), recorded on SF3PC 1671339's candidate build
(program 747cc26c) at `--jobs 2` with `--slim`. Against pin 2's set, 79 of 84 runs are identical: the main set (61) and the
P6 runs (18). The five p6b runs and the three US runs differ because their inputs changed, not the program. Pin 2 ran them
on `p6banks/inst2` (an older bank format the program no longer opens) and on the release_test install. This set runs them
on a fresh install of the candidate's setup with the owner-us discs. The owner's 7ef59ea8 setup, installed with the same
discs and run with its own program, gives the same 8 results: logic and full-log hashes, saves and end frames.
- What 3ef8f4eb changes in the program: 115 of 731 objects. In 24 only the runtime-switch numbers in the gate and patch
  tables move: ROGAN_JOINS is a new switch (226). 66 S1/S2 scene units read the map header's light vector at
  +0x4C/+0x4E/+0x50 instead of +0x44/+0x46/+0x48 (`MAPHDR_S12`: converted maps have two more header words). The other
  ten have code under switches that are off by default: Rogan joins in 8 S2 scenes and X013, X012's luck clamp inside
  `FIX_STATUS_CASTERS`, and X013's Confuse L3 guard under `BANK_PD_COMBAT`. 1ST's P1 compiles to the same object on the
  PC. A build of 7ef59ea8 with the same SF3PC gives the owner's program but for the time stamp, PDB id and version string.
- The sea: the converted maps put two words before the light vector, so S2's scene code read one of them as the sea
  plane's height (X006's light vector, 0x060488B0). The flyover had the sea at +1459.6 and Saraband's docks at +684,
  so it looked far below the camera. With 3ef8f4eb they are at -194 and +64 (the original's values), in battle 1 and
  after it too. Only the drawing changes: the story runs through S2's start and S1's opening take the same steps at
  the same frames with both programs.
- PC side: the launcher warns for the decomp's new `catalog.BUILD_DATA_SWITCHES` too, beside `BUILD_STEP_SWITCHES`
  (1671339). rt_hand.json's first 1ST cartridge entry no longer matches (optional, kept for older exports); the cand80
  entry for 3c8dc913's condition is the one this export uses.
- The setup built from it has a new layout record (layout-definitive-3bcde8277ae5-c3f63a672688). Its installs of the
  owner's discs passed p6b_s1_battle1 (36,706), p6b_s2_save (3,340) and p6b_s3_battle1 (35,306). That holds for the
  owner-us discs and for the original discs with the translation's Patches folder.

**The pins of the releases (11-14 Dec 2026).** From release R1 on, each release's setup is built from an SF3 Decomp
commit the lead names (Work/runs/SHARED_PROCESS.md: the lead names the pin and runs the acceptance check). None of them
is tagged; `decomp.lock` lists them.

| Release | SF3 Decomp | SF3PC | Handed over | Reference replays |
|---|---|---|---|---|
| R1 | c4854df3 | 731970f | 11 Dec | `ref_cand4.json`, `ref_cand4_us.json` (WorkingFiles/sf3pc/cand3e) |
| R2 | 982dcdc8 | d3c2609 | 11 Dec | `ref_cand5.json` (86 runs: 78 PASS, 8 WARN, R1's WARNs) and `ref_cand5_us.json` (3 PASS): against R1's, 85 identical, 0 differ, soft_reset_held new; the US set 3 identical |
| R3 | 51b8d468 | 4f4a7b9 | 12 Dec | 63 recorded games replayed: 47 identical, 16 differ, and the 16 are identical at `--cpu-budget 16` (timing) |
| R4 | 2ec84d52 | 15191fb | 13 Dec | R4's TESTING.txt: "All 63 recorded games replayed on this program; one fault you can see, in R3 too: the Proserpina summon" (fixed in SF3 Decomp 394c3a79) |
| R5 | 40f8398d | 5b0206c | 14 Dec | `ref_r5.json` (68 runs: the main set's 63, 60 PASS and 3 WARN; p6b's 5 PASS) and `ref_r5_us.json` (3 PASS), on exe35 (SF3PC ffa3b1b, built on b146848f, whose game C 40f8398d keeps; 40f8398d changes tools/builder only); the P6 runs are not replayed (they run their own prebuilt programs). Against R4's 63: none worse, story_ch7's FAULT gone, story_ch6 WARN with story_ch6_dormant's known read; 26 identical, 37 differ: timing from intended changes (below). R5's program is exe36 (8432e98): from exe35 the program changes only in the Escape menu's quit row (the other commits between change the installer's page and wording, which are not in the program); on exe36 three of the runs replay the same (spell 300 and battle 4.1 equal; church_save's game save equal, its PC copy holds the build's hash and the program's stack, docs/SAVES.md) |

- *p6b_s3_battle1 from pin 3 to R1: timing, not logic.* On pin 3 the run lost battle 1 (44.2 at 34,706, end 35,306); on
  R1 it won it (43.5 at 38,014, end 38,614). Both reach the battle at the same frame (4.1 at 25,066). The cause is the
  Definitive's switch set, not the game C: R1's layout record (layout-definitive-0a727561dcab-e0886a9c6823, 135
  switches) adds FIRST_PERSON_VIEW, MENU_SMART_TARGET and SOFT_RESET_RELOAD to pin 3's 132 (the owner's 10 Dec
  decisions). FIRST_PERSON_VIEW adds calls to every frame that draws the field or the battle map (X005 `x005_fp_input`
  and `x005_fp_view`, X006's call of X003 `x003_fpv_sky`), while the view itself stays off. MENU_SMART_TARGET turns on
  `X007_TIGHT` (decomp/s3/x007.c), X007's room-saving rewrites: they visit the same units in the same order with the
  same tests, but their counted cycles differ. On the PC the switch's own X012 test is not compiled (CONFIG_PAGE is
  compile-time 0). With both on, battle 1's set-up ends one V-blank earlier (frame 25,462), the AI draws other random
  numbers, and the force wins. SOFT_RESET_RELOAD acts only after a soft reset, which the run never does. Under the
  owner's parity rule (different random outcomes from timing are fine) R1's result is the reference, and R2's run ends
  the same (38,614). Only runs that take an install's Definitive switches (the p6b and US sets, the setups' play
  checks) can move this way. The analysis: WorkingFiles/sf3pc/p6bdiff/HANDOVER.md.
- *R5 against R4: timing from intended changes, not logic* (14 Dec 2026, the lead's question). wide79_syn_spell300_ai
  on R4's program and R5's: the same 3,310 logic states in the same order (`p0/tools/lockstep_pc.py compare`); only at
  frames 2213-2214 R4 sets and clears event-flag byte 0x06030FE8 bit 0x40 once more, and the end state is equal.
  `--trace`: the first 23,079,962 calls agree; in X012's path search (`x012_step_cost`) R5's V-blank comes 9 calls
  earlier, and the calls meet again 23 later. `--profile`: the master's counted work (sched.cpp) is equal to within 8
  cycles in 995 million, but 13 functions entered as often count other cycles, in code edited between the pins: X012's
  `x012_ai_magic` / `x012_ai_wander` zero their frames on the PC (3df986d2), `x012_hurt_first`'s Heal-order check
  (d25e3660), `x002_main`'s Battle Prep and switch-emblem hooks (86382e45, d9518feb, 11b5ba4e, 36f22674). So the frame
  ends move. battle_s4_1_ch1_01 (won on R4, lost on R5) the same way: its states part only in how frames group them,
  until at R5's frame 18,062 the game frame counter (0x06029A18) is one ahead; from there the AI's course differs.

## 29. The speckled combat backdrop: X014's queued palette at a CPU budget above 1 (2 Dec 2026, branch `speckle`)

Handover: `Work/runs/agents/2026-12-02_speckle_handover.md`; scratch `Work/sf3pc/v2/speckle/` (pictures there, not committed).

**What was seen.** S1 battle 1's combat backdrop in the window as a dense speckle (the owner, 2 Dec): the buildings' outlines
kept, neighbouring dots orange, yellow, white and black, like a city at night. Beetle, on the install's own Saturn image,
shows S1's daytime town there: the night city was the fault.

**Where.** VDP2 NBG0, a 256-colour bitmap of 512 x 256 at VRAM 0x60000 (CHCTLA 0x1012, MPOFN 3) with bitmap palette 5
(BMPNA 5, CRAOFA 0, colour RAM mode 1): colours 0x500-0x5FF. The bitmap was right; colour RAM 0x500-0x5FF held the first 256
words of X005's 32 x 32 RGB map marker (texture handle 0x27E, VDP1 0x25C0C700: 8046, 80F2, 827D, 83BF, FFFF), so each dot took
the marker's word at its index. The renderers drew what colour RAM held: no renderer fault, and scale, texture filter, the
scene list and the Nx switches play no part.

**Why.** At every battle's start X007 calls X014's export 64, `x014_backdrop_load` (S3 0x06090550): the battle's BTLENKEI
entry (S1's bank: `_SK0000.DAT`) is read to 0x060B0000, its 256 colours are queued for colour RAM 0x500 (`s1st_cram_queue`:
1ST's transfer queue, which the next V-blank's interrupt copies), then the picture is decompressed and sent to VDP2 bank B1.
X005's start (`x005_init`, 0x0603D7CC) decompresses its marker to the same 0x060B0000 (2 KB). On the Saturn the V-blank
comes while the picture is decompressed and the CD reads after it take frames, so the colours are copied first. On the PC
the CD reads complete at once and a CPU budget above 1 counts the decompression at 1/N. At the play default of 4 the marker
came first: S1 battle 1, the entry and the marker both at frame 27,989, the queue's copy at 27,990 (the r23 program and the
viewchecks replay). X014 saves colour RAM 0x500 at each combat's start (`x014_scenery_init`, into *0x0609A24C) and puts it
back after every effect, so the whole battle keeps the wrong colours. At `--cpu-budget 1` the same replay is right by one
frame (copy at 27,978, marker at 27,979). A program of 26 Nov (`p6early/build_s1`, before the budget default and the SGL
work) at `--cpu-budget 4` gets the marker too (frame 30,175): the race is as old as the port, and it shows in the window since
27 Nov, when the play budget became 4 (section 17). Headless runs and the gates run at 1, so none saw it.

**The fix (`p0/src/bdpal.cpp`; the game's C untouched).** X014's export slot 64 (0x06088300) is a platform function: it calls
the function, then, when 1ST's queue (count 0x060224E4, sources 0x060238CC, destinations 0x0602391C, sizes 0x0602396C) still
holds the palette's transfer (to 0x25F00A00, 0x200 bytes, from 0x060B0000 or 0x060A0000) and X014 (`s3_x014`) is the overlay
there, it copies the 256 colours to a page of the platform's own (`PC_BDPAL_AT` 0x22FF0000, `addrplan.h`) and points that
entry there. The V-blank's copy then writes the colours the function read, at the moment it would have; the queue holds the
same entries and the copies are the same, so no counted cycle changes. When the V-blank came inside the function the entry is
gone and nothing is done. `--palette-guard 0` (test only) leaves the queue as the game made it. The report line:
`backdrop palette guard: N loads, K palettes kept for their V-blank, F already in`. S1, S2, S3 and the PD all use S3's X014.

**Checks.** On the branch's program (relinked, main 3f69072 + 093d2a8, the units of export 431d4a4f): the S1 replay in the
window at budget 4: 0x060B0000 still becomes the marker at 27,989, palette 5 gets `_SK0000` entry 1 at 27,990 (report: 1
load, 1 palette kept), the backdrop drawn as Beetle draws it. S3 battle 1 at `--cpu-budget 4` (headless story run): palette 5
= BTLENKEI entry 1 throughout (1 load, 1 kept; there the marker came after the V-blank, so it was not wrong before either).
At budget 1 the guard finds the V-blank already inside the function in every battle run (`1 loads, 0 kept, 1 already in`) and
does nothing. Play checks (`runs_us.json`): 35,825 / 2,850 / 34,065 PASS. Quick set `--sgl-check`: E0 equal 21,163/21,164
(44,656), 2,652/2,653 (11,499), 16,210/16,211 (39,157), 15,245/15,246 (40,000), 3,914/3,915 (plan 8,782). GPU = CPU was not
run: no renderer file changed. S2's and the PD's combats were not run (the same X014 function and guard).

**For the game C (optional).** `x014_backdrop_load` could copy the palette at once (as `x014_scenery_init` copies colour RAM)
instead of queueing it from a buffer X005 reuses; the guard would then find nothing to do.

## 30. The PC compile check (3 Dec 2026, branch `pccheck`)

`tools/pc_check.py` answers one question for the decomp session before a merge: does the SF3Sync checkout's game C still
compile for the PC? It is the PC's real compile, not a syntax check. `-DPLATFORM_PC -fsyntax-only` on the original C misses
what the switch rewrite (section 19) breaks: in x007.c (COMBAT_FADE_PCT, 2 Dec) a file-scope `#if COMBAT_FADE_ON` chose
`x007_map_return`'s signature while the body's `#if` became a runtime `if`, so `fade` was undeclared; with the switch off both
`#if`s read 0 and only the rewrite and the PC front end see it.

    python -I tools/pc_check.py --src {checkout} [--units X007 S3/X1BTL329 ...] [--changed-since REV] [--jobs 2] [--full]

Exit 0 all compile; 1 a short list (unit, step, file: first error); 2 a bad unit name (the valid ones are listed).
It runs m3/build.py (new `--stop-after front|objects`, no link and no run): the units (units.py), the rt rewrite (into
OUT/build/rt) and the i686 front end with `-DPLATFORM_PC`. `--full` adds the ir_m3 rewrite and the x86-64 objects.
The checkout is read only: everything goes to `{work}/pc_check/<leaf>_<hash of the path>` (SF3_WORK; `--out` to move it), which
also holds the cache: units and the rewrite are made again only when the content fingerprint of decomp/, tools/decomp and
data/translation changed (a git archive's mtimes cannot be trusted), so a rerun is the front end alone. `--units` takes the
decomp's names (X007, 1ST, PD/X026, E17, S3/X1BTL329, a bare X1BTL329 for every disc) or units.py's. `--changed-since REV` takes
the units whose covered C files changed (git diff, plus the working tree), or all when decomp/include or tools/decomp did.
Measured times and what each depth catches: the handover file of 3 Dec (Work/runs/agents).
`--gen-include DIR` (repeatable, 4 Dec 2026, branch `wcpc`; also a `m3/build.py` option) puts `-I DIR` before the other include
folders of the compiles of the game units (game C only, never the platform files), in the order given. A decomp check that
generates headers from the player's images (weapon_colours_gen.h, the friendship, restored_* and transl_values ones) into a temp
folder passes it this way instead of CPATH. Example: pc_check of one unit with and without a folder holding weapon_colours_gen.h:
WC_ON's code (`wc_apply`) is in the unit's .ll only with it.

**A contract with the decomp's checks.** The decomp session's fitcheck runs it once per branch
(`--changed-since <merge-base with main>`, a failure fails the fitcheck) and its nightly on all units; without an SF3PC checkout the
step says "skipped (no SF3PC)". So the command line (`--src`, `--units`, `--changed-since`, `--jobs`, `--full`, `--list-units`,
`--out`, `--gen-include`) and the exit codes (0 all compile, 1 a unit failed with one line each, 2 a bad unit name) stay stable: a change to either is
told to the decomp session before it lands on SF3PC main, and so is any need for a newer toolchain or a download (their step then
says "skipped (toolchain)" rather than fail).

## 31. Scenario bank files of another format refused before the game runs (2 Dec 2026, branch `bankguard`)

Handover: `Work/runs/agents/2026-12-02_bankguard_handover.md`; scratch `Work/sf3pc/v2/bankguard/`.

**What was seen.** wfixchk's program (SF3Sync e615186b) on the 28 Nov install `release_test/smoke_us` (export 940e0803): S1's
and S2's new games faulted in X005 right after Gabriel's farewell (frames 2,763-3,201, about 1,270 unmapped reads at
0x0603D194 / 0x0603D174), and the owner's S2 save loaded onto the game's "CD READ ERROR! PLEASE CHECK CD AND PICKUP LENS."
screen while p6b_s2_save still passed ("scene 54 reached").

**Why.** SF3Sync 6543ea0e (1 Dec) grew the bank file's head (banks.h `BankFile`) from 76 to 84 bytes: `dirtab_at` (+76) and
`dirtab_n` (+80), the bank's directory table baked into the file's end (12-byte GFS entries {extent + 150, size, unit, gap,
file number, attributes}, sector-aligned, the last entry's attribute bit 0 set; banks_build.py `bank_reserve` / `bake_dirs`).
Under BANK_ALL (the PC's fixed define) the layer reads a bank's files through that table (banks.c `bank_load_block`; a file
with `dirtab_n` 0 is no bank file). `BANK_MAGIC` and the version word stayed, so a 76-byte file is read with its first
block's bytes as the pair (S1's first scene row: 0x00010267 / 0x000005A5) and the table is garbage.

**The check (`p0/src/cdfile.cpp` `bank_guard`).** In `open_folder`, for an install's banks (layout 2), before the RAM copy
starts: each file the layout's `ID BANK_FILE_*` lines name (root ids) is read whole and must start with `BANK`. Then, by the
head this program was built for (`sf3_pc_bank_head` / `sf3_pc_bank_dirtab`: `m3/build.py` writes `bankfmt.cpp` at every link
from the export's banks.h, `m3/tools/pc_layer.py` `bank_head`, a small struct reader that stops the build on anything it
cannot size; a relink takes the last build's export; P0: 0, no check):
- *a program with the table* (84): `dirtab_at` a multiple of 2048 and at or past the head, `dirtab_n` not 0, the table inside
  the file (the decomp session's rule, with `dirtab_n` 0 refused too, as the layer refuses it), and every entry's {fad,
  size} equal to the install's own directory record (the "." entry names the directory: the root, or the bank's
  subdirectory read from the system sectors). Messages: "PATH: this install's scenario files are from an older version: run
  the installer again (the bank file's head has no directory table at +76, which this program reads: ...)", and "PATH: this
  install's scenario files were laid out by an older installer: run the installer again (the bank file's directory table
  names other places than the install's directory ...)";
- *a program without it* (76): a file that carries a table in the newer head's place (+76 a multiple of 2048 at or past 84,
  +80 not 0, inside the file, the last entry's end bit) is refused: "PATH: this install's scenario files are from a newer
  version than this program: start the program the installer put in the install, or run this program's own installer
  again ...". A newer file with no table (0 / 0) cannot be told from an older one by its head; every bank file of an
  all-in-one install made since 6543ea0e has one (bake_dirs bakes `_BANK0`-`_BANK2`). (A 76-byte program would read such a
  file's 76-byte part correctly, the blocks' offsets are absolute; it is refused because the rest of the install is of
  another version too.)

PATH is the file's place in the install (`FOLDER/banks/files/root/_BANK1.BIN`). The runtime has no wording file (its other
refusals are plain lines too: "the install is damaged: tools/installer verify"); the message goes to the console as
`sf3pc: ...`, exit code 1, and a play start (a window would open) also shows it in a message box ("The game cannot start:"
and the message; `frontend_start_refused`, runtime/app/frontend.cpp), since the console closes with the program. Headless
and test runs: the console only. `sf3pc64 --check-install FOLDER` opens a folder as a start does (no game, no RAM copy) and
exits 0 or 1 with the reason: the installer's check (INSTALL.md "The banks", 6).

**The installer writes the tables again** (`tools/installer/banks.py` `rebake_tables`, INSTALL.md "The banks", 5): the
builder bakes the image's places, the install lays the files out at its own, so an install made by the installer before
this branch from an export since 6543ea0e has tables that send the program to other sectors; the guard refuses such an
install ("laid out by an older installer").

**Checks** (the e615186b program: wfixchk's unit objects relinked with this platform; scratch `Work/sf3pc/v2/bankguard`):
- the 28 Nov install `release_test/smoke_us` (940e0803, 76-byte files): `--check-install` and a start both stop with
  "smoke_us/banks/files/root/_BANK1.BIN: this install's scenario files are from an older version: run the installer again
  (... 00010267 000005A5)", exit 1;
- a fresh install from the e615186b export with this branch's installer (the owner's US S1 and the translation's S2 and S3,
  normal build, about 100 minutes with P: busy): `bank files' directory tables: _BANK0.BIN (root, 1204 entries); _BANK1.BIN
  (S1, 1464 entries); _BANK2.BIN (S2, 1521 entries)`, every entry another place than the image's (the rest of each file
  equal); the installer's program check and `--check-install` pass;
- SYNTHETIC: that install's layout with the image's own `_BANK1.BIN` (what the installer before this branch writes): refused
  ("laid out by an older installer ... no directory at its first entry's place");
- on the fresh install (e615186b program): S1's new game to 40.1 (7,389), S2's to 46.1 / 47.1, the Synchronology's to 46.1 /
  47.1, p6b_s2_save to 54.1 at 2,700 (3,300) with S2's scene unit loaded: all past the old faults, no unmapped access;
- the 431d4a4f program (vacated's units relinked with this platform): smoke_us passes the check and p6b_s2_save at 2,850 (the
  expected number); the fresh install is refused ("... from a newer version than this program ...").
- e615186b with SF3Sync 767c8e55's X007 fix (export `e615186b+x007`, full build, 663 of 663 units): the quick set with gate E0
  equal (opening 21,579/21,580 to 36,515, the x006 fix's; town 2,652/2,653; selftest 16,210/16,211; battle 13.4
  15,245/15,246; shop 3,914/3,915) and on the fresh install (recomposed, below) p6b_s1_battle1 36,706 (battle 6 by the forced
  move at 29,747), p6b_s2_save 3,300, p6b_s3_battle1 37,825. Against 431d4a4f on smoke_us (35,825 / 2,850 / 34,065) the S1
  and S2 runs spend longer in Gabriel's room: the same lines (0x9D4-0x9E1 for S1) stay up longer on the fresh install (80-320
  frames each against 20-50; its 126 switches against smoke_us's 112, not narrowed further), and the bank loads take a
  little longer (S2's Load to 54.1: 158 frames against 70); no fault, no logic split looked for.

**A second installer finding: a bank directory's own module extents** (INSTALL.md "The banks", 5). The e615186b image lists
X011, X012, X013, X015, X017, X021 and X045 again in S1's directory as extents of their own (the root's bytes; no builder
record entry). The installer laid them out as the image's relinked Saturn bytes with no `UNIT` row, so the program ran that
SH-2 code where the original's exports are: S1's opening stopped at frame 29,147 in 40.1 (unmapped read 0x19670704, "kept
SH-2 code at 0x06068078 stopped (4) at 0x0603A9B6", X021's export slot) and S1's church at 3,299. `compose` now lays such a
copy out as the root's module with its unit (the fresh install recomposed: exactly 7 `UNIT` lines more, CRCs the root
units').

**The play check's rule** (`tools/p5_story.py`, `tools/m2_runs.py`): 1ST's `s1st_cd_error` (0x06011AF0) sets the byte
0x06021550 when it shows the CD error screen (a queued read not ended within 300 frames, a part read failed 999 times, a
file that would not open); the next read that ends clears it. Every story run watches the byte each frame (`CD_ERROR` in
`WATCH`); set at any frame, the run gets the fault `cd_error` ("the game's CD error screen ... from frame N, K frame(s) up"),
a FAULT in m2_runs' verdict. On the PC a read ends at once, so no healthy run shows it. Checked: wfixchk's program (no guard)
on smoke_us, the release_test p6b_s2_save: FAULT, "the game's CD error screen (1ST s1st_cd_error: 0x06021550 set) from frame
2236, 601 frame(s) up" (before: PASS at 2,836); every other story run above (the play checks, the new games, the quick set's
shop, the SYNTHETIC runs) had the byte clear throughout.

**Not done.** The box a refused play start shows was not opened in a test (it would appear on the owner's desktop). A newer
file without a table cannot be told by a 76-byte program (none is made since 6543ea0e's bake). The test install's record
keeps the earlier hashes of the seven recomposed files (`verify` names them).

## 32. Weapon colours on the PC: the tables come from the install, not the program (4 Dec 2026, branch `wcpc`)

Handover: `Work/runs/agents/2026-12-04_wcpc_handover.md`. The decomp's OPT_WEAPON_COLOURS (X014's `wc_apply`, `decomp/include/weapon_colours.h`)
reads seven arrays that `tools/builder/weapon_colours.py` writes from the player's disc into `weapon_colours_gen.h` (disc data: never in the
program or a repository). The PC program is one program for every disc, so the arrays are made at install time and loaded at start.

**What the PC did before.** Nothing, silently, for two reasons. (1) No generated header in a plain export. (2) Even with one: the switch rewrite
(section 19) read `defined(__has_include)` and `__has_include("x_gen.h")` as names no file defines (0), so `#if OPT_WEAPON_COLOURS &&
defined(__has_include)` was decided off for every run (`#if 0` in the build's copy), and likewise x013's friendship group and
`transl_values.h`'s gen include. `m3/tools/rt_model.py` `has_include_fold` now turns `defined(__has_include)` into 1 and each
`__has_include("f")` into 1 or 0 by whether f is in the file's folder, `decomp/include` or a `--gen-include` folder (the folders the compile
searches), in the model's text; `rt_transform.py` `nested_true` lets a macro defined under such a `#if 1` inside a switch group count as that
group's own (WC_ON: x014's `#ifdef WC_ON wc_apply(m)` becomes `if (OPT_WEAPON_COLOURS && 1) wc_apply(m)`, a runtime switch, not called
with the switch off). The transform's stamp holds the `--gen-include` folders' file lists.

**The design.**
- *Build* (`m3/build.py`, for the program, not `--stop-after`/`--preset`/`--image`): `tools/installer/wcdata.py` `stub_header()` writes a
  `weapon_colours_gen.h` of zeros at fixed capacities (320 models, 160 textured, 256 palette colours, 256 blobs, 2,400 item bytes,
  4,800 role bytes; the real tables are 170-176 / 67-71 / 102 / 87-88 / 1,193 / 2,045-2,157) into `OUT/gen_wc`, put last on the units'
  include path, so the hook is compiled in. Its arrays are `static const` with zero initialisers, yet **nothing folds**: the front end runs
  with `-disable-llvm-passes` and `ir_m3.py` takes C-defined data out of the IR into the PC data region, so every read is a `pc_ld` of
  the region's address (checked in the .ll). Turk's anchor's two model numbers (`WC_BODY_ID_A/B`, compile-time in the decomp's header)
  are `wc_body[2]` in the stub, so they are tables too. `m3/tools/ir_m3.py --dsyms` for `s3_x014` gives the arrays' region addresses to the
  program (`pc_dsyms`: `wc_hash ... wc_body`), `pc_wc_caps` the capacities.
- *Install* (`tools/installer/sf3install.py`, step `wcdata`, after `trv`): the decomp's generator runs on the S3 image (the linked
  translation image when there is one: its text names Turk, so the body weapon's parts are in; the original Japanese text finds no body
  weapon) and the Premium Disc, and `wcdata.pack` writes the arrays padded to the capacities as `FOLDER/derived/weapon_colours.bin`
  (magic, capacities, arrays big-endian, CRC-32). A disc whose tables do not fit, or a generator failure, leaves the step done with no
  file and the reason in the record (`weapon_colours`): the option then changes nothing; the install does not fail.
- *Start* (`p0/src/wcdata.cpp`): `wc_init` reads the file (`--wc-file` for tests), refuses another capacity set or a bad CRC (reason printed
  when the switch is on), and `wc_data_fill`, called from `dispatch.cpp unit_data_reset`, writes the arrays over X014's data every time
  the unit's data is put back (each load of X014's file). Without a file the arrays stay zero: `wc_apply` finds no item row and returns.
- Padding: the hash array's unused entries hold a halfword no real model has (`pad_hash`), so they are never found.

**What differs between discs** (the generator, S3 original Japan vs the translated V25.1 image, both without or with the Premium Disc,
which adds nothing): 170 models / 67 textured / 87 blobs / 2,157 role bytes / body ids none, against 176 / 71 / 88 / 2,045 / 916 and 920.
The two image's tables are equal for two runs on the same disc (sha1 equal). 5 seconds a run, no work folder.

**Proofs** (the program built on SF3Sync main d7365dd7 with the stub; the S3 Japan original; the player's Ch3 save 12.1, AI against AI,
`battle_s12_1_ch3_01`; VDP1 VRAM read from the run's `--dump-at` snapshots, switch on against switch off at the same frames):
- *Switch on* (`--opt WEAPON_COLOURS --wc-file <the Japanese disc's file>`): 10 to 22 polygon commands in the command table have another
  CMDCOLR from the first weapon on screen (frame 8,800) on, e.g. a blade 86F8 off, 9EBA on; no other command word differs (frames
  8,800-12,320); at frames 12,640-12,760 7,634 texel words in the textures area (0x243E0-0x2821A: 152 runs, every one a texel with bit
  15 set before and after) differ, a grey-brown steel texel 8863 becoming a blue one 8C42, and the polygons that use them change colour
  too. A frame later the two runs part (the on run is shorter, won at 20,032 against 21,473: `wc_apply` costs counted cycles, so the
  battle's random draws fall differently, which is fine).
- *Switch off*, the first pin's export 0cdec33c (no weapon colours in it), this branch's program: `battle_s12_1_ch3_01` with gate E0 against
  `ref_pin1.json` `--check-ref`: ALL EQUAL (end frame 40,000; E0 15,624 equal, 1 without a scene list). The rewrite's other change
  (`__has_include`) moves gate numbers in 9 units of that export (x013 friendship group, transl_values.h's include group, ...): their
  objects differ from the rtgate merge check's, their behaviour not (the run above).
- *Unit check*: `python -I m3/tools/rt_gate_check.py` (new case: a made-up header group under `OPT_X && defined(__has_include)`, with
  and without a `--gen-include` folder holding the header); `pc_check --units X014 --full` of the export with no folder: 0 `wc_` symbols
  in the unit's .ll; with a folder holding a weapon_colours_gen.h (stub or the real tool's): the hook and the seven arrays are there.
- Not proven: a second X014 load (its reset and the fill again), the DMAC wait spinning (the run passes it; whether it ever polled more
  than once was not counted), the installer step inside a whole install (`step_wcdata` was called alone on the Japanese S3 disc: 170 models, a file equal to the one the
  program ran with; a real install run adds only the record and `verify` around it).

`--gen-include DIR` (section 30) is how a check or this build gives the compile the generated headers.

**The decomp's second layout (weapon-colours-room, 5 Dec 2026).** A real Definitive build ran X014 out of room, so the decomp moved the
data to X039 (resident in every combat): `wc_items`, `wc_roles`, `wc_pal` and `wc_off` stay arrays of their own, and the rest is one
`struct wc_head` {items, roles, pal, off: pointers; hash[WC_MODELS] u16; idx[WC_MODELS] u8; t0[WC_TEXN] u8}. On the Saturn, x039.c
defines it (`WC_DEFINE_DATA`) and X014's `wc_apply` asks the pin `x039_wc_head` (0x060C0584) for it. On the PC the includer defines it in
its own file (`PLATFORM_PC`) and `WC_HEAD()` is `&wc_head`, so x014's own copy is what the hook reads (x039.c's static copy is unused).
The game C is ILP32 and its data pointers are Saturn addresses, so the member offsets are the decomp's own rule:
- hash at +16;
- idx at 16 + 2N;
- t0 at 16 + 3N (N = the wc_hash cap, 320).

What changes on the PC side:
- `m3/build.py` hands the program `wc_head` too.
- `wcdata.symbols_complete` accepts either layout.
- `p0/src/wcdata.cpp head_member` writes the file's wc_hash / wc_idx / wc_t0 into the members and never writes the four pointers. The
  file's format is unchanged.
- The decomp's x039.c has to include weapon_colours.h *outside* its `#if OPT_WEAPON_COLOURS` arm, as x014.c does: the header holds
  literal `.orig.` section strings, which the rewrite cannot gate inside an arm (rtgate's stop). The decomp was asked for this move
  on 4 Dec.

**Two smaller fixes with it.**
- *Padding.* The padded model entries (past the disc's real ones) name an empty blob: idx = the real blob count, and its wc_off
  entry points at a zero byte past the real roles, which reads as a polygon count of 0. So a model whose hash happened to equal the pad
  value still gets nothing, as when the Saturn finds no entry; before, it named blob 0.
- *A phantom gate.* `rt_transform.dead_line`: an ORIG/DATA_AT line inside a group whose only arm is `#if 0` gets no gate. That is what
  `has_include_fold` makes of a generated header the PC does not make (x013's `friendship_gen.h`). Before, it took a gate of its own
  that nothing read, and every later gate number moved by one in 23 units.

**Proofs, second layout** (4 Dec):
- *The decomp's branch.* weapon-colours-room 8fa38a34, with x039.c's include moved above the arm as the decomp then did in 2167418e.
  The program builds (663 units, 208 switches). `pc_dsyms` holds wc_head, wc_items, wc_roles, wc_pal, wc_off and wc_body, and the
  caps are all 8.
- *The tables.* That commit's generator finds Turk by character number now, so the Japanese S3 disc gives 176 models, 71 textured,
  91 blobs, 2,251 role bytes, and body ids 916 / 920.
- *The battle.* `battle_s12_1_ch3_01`, switch on against off, VDP1 dumps at the same frames, same as the first layout's proof:
  - frames 8,800-12,760: 9 to 22 polygon commands per frame get another CMDCOLR (e.g. 86F8 to 9EBA);
  - frames 12,640-12,760: 7,634 texel words in 0x243E0-0x2821A differ;
  - from 12,800 the runs part: on won at 20,032, off at 21,473, the pin's own end.
- *The pin.* This branch on the pin 0cdec33c: objects equal to main's except `plat_dispatch.o`, `plat_main.o`, `plat_units_reg.o`
  and the new `plat_wcdata.o`. The phantom gate's 23 units are equal again.
- *Unit checks.* `tools/installer/tests/test_wcdata.py` 14 PASS (new: the empty blob, the head offsets, either layout);
  `m3/tools/rt_gate_check.py` PASS (new: data under an absent generated header takes no gate; it fails without `dead_line`).

## 33. The game's soft reset: A+B+C, then Start (10 Dec 2026, branch `sreset`)

**On the Saturn.** 1ST's frame interrupt (`s1st_frame_irq`, 0x06010EDC) arms the reset when the pad holds exactly A+B+C
(0x0700) and fires it at A+B+C+Start (0x0F00), unless a voice file streams (0x06024600 = 1; a film's 2 does not stop it);
any other pad state in between disarms it, so Start alone or all four in the same frame do nothing. The sound channels
and the DSP are stopped, then the function at 0x060214C8 is called with the byte 0x060214D0 set: `s1st_restart`
(0x06011684), which Gabriel's room, S1/S2's sample rooms and X002's continue set. It clears VDP1's VRAM and calls 1ST's
entry 0x06004000 from inside the V-blank-in interrupt; the old stack is left behind and main starts over. X002's main loop
(`x002_main`) then sees 0x060214D0: with Start still held it continues the newest save (X032 exports 27, 17, 25), else the
films are skipped and the title comes up. The arm flag 0x0602152C and PAD_HOLD lie outside the BSS main clears (BSS
0x06022570-0x06029E2F), so A, B and C must be let go before the frame interrupt reads the pad again (Beetle: 95 frames
after the reset; the PC's boot is faster, 31): all four still held fire the reset once more, with nothing at 0x060214C8
by then. With nothing at 0x060214C8 (the title X1OPMOV clears it; the opening films) the frame interrupt calls the BIOS's
0x0600026C instead: the system menu. Early in a battle a voice file streams (X1BTL301 900 frames in: 0x06024600 = 1), so
the reset does nothing there; later in the same battle (3,500 frames in) it goes to the title 340 frames after it fires.

**Before.** No function was registered at 0x06004000 (main.cpp ran the entry's work itself), so `pc_fn` handed out the
interpreter (`kept_thunk`): the hand-written entry ran from the player's 1ST.BIN and jumped to the *original* main, and the
interpreter ran the whole game from then on, over memory the C had laid out. The original S3 disc happened to get through;
a Definitive install crashed ("a call to 0x01010101, which has no host function"). The BIOS's 0x0600026C was a fatal stop.

**Now** (`p0/src/main.cpp` `game_restart`, `p0/src/bios.cpp`):
- 0x06004000 is a platform function: `game_restart()` puts back what the frames it leaves would have put back (no
  interrupt in service, `sched_restart`; no kept code running, `kept_restart`; the PC stack's pointer as at the start) and
  makes a non-local jump (`__builtin_longjmp`) to `game_thread`, which runs the entry's work and main's C again. Nothing is
  unwound: no frame on the way from the frame interrupt to the entry holds a lock, and game C frames may have no unwind
  tables.
- 0x0600026C (`bios.cpp` `sys_reset`): the game's own soft reset to the Press Start title, since the PC has no system
  menu and the owner wants the title there, not a power-on (no Sega logo, no IP.BIN or 1ST.BIN read again). It sets
  0x060214D0 and calls 1ST's `s1st_restart` (0x06011684), as the frame interrupt does when 0x060214C8 holds it; X002
  then skips the films. On the PC the only caller is the frame interrupt's firing branch (the title, the films, a second
  fire while all four are held). The frame interrupt's other call (the CD's disc-changed bit, `s1st_19304() & 32`) never
  happens on the PC; a call outside an interrupt (GFS's error -23 at the boot) is a fatal stop that says so.
- What carries over is what the Saturn keeps: the switches (host values from the profile), the install's banks and
  saves. The game's own start clears its RAM, loads its resident units again (counted as loads), restarts the sound driver
  (SNDOFF/SNDON: "driver reset") and the CD; X002's main loop puts the scenario layer back to bank 0, so a Definitive
  install returns to its own title whatever campaign ran.
- The run report prints `sf3pc: soft resets: N to 1ST's entry, M through the BIOS (to the title)` when there were any.

**The arm word survives.** Nothing on either path writes 0x0602152C: `sys_reset` writes only 0x060214D0;
`game_restart` resets host state only (the interrupt depth, the kept depth, the PC stack pointer); `s1st_restart` and
main's BSS clear do not reach it; the decomp's only writer is `s1st_frame_irq` itself. The runs show it: armed (1) through
the reset until the frame interrupt reads the pad again and disarms it (PC 1,730 to 1,760; Beetle to 2,292). (The decomp's
RESET_LOAD_GUARD, a 300-frame guard in the same word's high half, was dropped by the owner on 10 Dec 2026: "we just need
soft reset to work". Holding the four buttons resets every 30 frames while held at `--cpu-budget 1` (the headless tests'
default), every 13 at the play budget 4 (the window's default; R1's acceptance check saw frames 17,028, 17,041, 17,054),
then the title; no fault. The restart's boot does more work per frame at budget 4, so the frame interrupt reads the pad
sooner. The Saturn's second fire comes 95 frames after the reset (Beetle, below) and goes to the system menu.)

**The held continue.** X002's continue (decomp `x002.c` line 1928) calls X032's export 25 without the file name; the
original passes it. With the C the continue finds no save and the title comes up; main's program ran the original code in
the interpreter and continued on the S3 disc by chance. A test program with only that line changed loads the church save
(scene 54.2 at frame 1,791, play time 381,120, the reset function set again): the fix is the decomp's. The garbage name
pointer (0x00001A9D) also showed a platform bug: `bup.cpp` `name_of` read the name with a raw host pointer (`rd8`), an
access violation below 1 MB; it reads over the bus now (`bus_rd8`), as the BIOS's library does.

**The read of address 0.** All four held through the reset fire it again before the sound driver is set up; the stop of
the 8 channels (0x06017CA8, `sl_slot_find`) then reads byte 0 sixteen times and writes words at 0 and 2 (SL_CUR/SL_QUEUE
are 0 after main's BSS clear). It is the game's own code (Beetle shows SL_QUEUE 0 until 149 frames after the reset); on
the Saturn those reads hit the BIOS ROM and the writes are ignored. 1ST's restart then sends the sound reset
(`s1st_restart` 0x06011684 calls `sl_cmd10_b` 0x06017AF8), which writes bytes 2-6 and the word at 0 the same way.

(r2pc, 11 Dec 2026, R1's acceptance check: "read of 0x00000000 (unmapped) at frame 17041", last calls 060041A6 ...
060191F8.) The PC can't give the Saturn's bytes there (it has no BIOS), and it doesn't need to: whatever the slot search
reads, the restart that follows clears SL_CUR and SL_QUEUE again (main's BSS) before anything reads them, and the writes
go nowhere on both machines. So the PC answers 0 (slot 0 is free; `--low-read` can still set bytes for a test), drops
the writes, and no longer reports the access as unmapped (`tools/m2_runs.py` counts those as faults): `p0/src/io.cpp`
`sound_slot_before_setup` takes an access of 0x00000000-0x0000007F made while `sl_slot_find` (0x060191F8) is the last
function entered and SL_QUEUE (0x060239C4) is still 0, and prints once `sf3pc: the sound library's slot search before
its set-up (a soft reset fired again while the four buttons were held): read of 0x00000000 at frame N, the Saturn's BIOS
ROM (reads answered 0, writes dropped; noted once)`. Every other access of the BIOS's area keeps the unmapped line: a
null pointer elsewhere can change what the game does (X012's AI, section 28). Measured (S3 disc, all four held 600
frames at budget 4, `--low-log`): on the title, resets at 341, 354, 367, ...; before, `read of 0x00000000 (unmapped) at
frame 354`, after, the note at frame 354 and no fault; the 7 distinct accesses `--low-log` lists (the read of byte 0,
the writes at 0, 2, 3-6, all in 060191F8) are the same before and after. In the Destonia church: the reset at 2,480
(1ST's entry), then through the BIOS every 13 frames (2,493, 2,506, ...); before, the unmapped read at 2,493, after,
the note and no fault. Test: `tools/m2_runs.json` `soft_reset_held`.

**A PC-only load guard** (not built, and not wanted: the owner dropped the guard on 10 Dec 2026) would be a host wrapper for
`s1st_frame_irq` 0x06010EDC registered with `disp_hle` in `bios.cpp`, as 0x06004000 is, keeping 0x0602152C clear for 300
frames after a load (`dispatch.cpp` `residency_load`).

**Measured** (S3 disc, the Destonia church save; Beetle as the Saturn): a released reset in the church comes to the title
54 frames after it fires on the PC (Beetle 341), in battle X1BTL301 3,500 frames in also 54 (Beetle 340); a reset on the
title or in the opening film comes to the title in 54 frames (Beetle: the system menu); all four held 600 frames: a reset
every 30 frames while held, then the title. With the decomp's x002 fix a Start-held reset in the church or the battle
loads the church save (54.2, the save's play time), as on Beetle.

**Test.** `tools/m2_runs.json` `soft_reset_town` (quick): the Destonia church save, `hold A+B+C 10; hold A+B+C+START 4`
(p5_story's new plan step `hold BUTTONS N`), then 1,500 frames; `expect_log` (new in m2_runs: lines the program must print,
else FAULT) wants the report line. Main's program before this branch fails it (no such line: the interpreter ran the game).

## 34. R7's small PC items: the Base editions' frame rate, the window icon, the outside review's memory items (15 Dec 2026, branch `r7`)

**The Base editions' frame rate (FR1 A, DECISIONS.md round 33).** The launcher writes `[video] frame_rate` the way it
writes quick enemy turns (section 17, "The Base editions"): `30`, the Saturn's own drawing, when the profile's edition is
a Base one; empty (60) for the others. A rate set by hand or on the Config page is kept (`launcher.json`'s
`fps_written`, `launcher.log.fps_kept`). Before the launcher's first write, the defaults file's own `60` counts as not
set by hand (`core.py` `remember_start`, its `untouched`). Base can still be set to 60, the owner's condition: the
Config row stays open. Test 53 checks this in seven steps.

**The game window's icon (IC1 A).** At every launch or profile use, the launcher copies the setup's
`art\app-icon.ico` (the builder's DATA folder) to `art\app-icon.ico` beside the program when it is missing or
different (`core.py` `place_icon`; `launcher.log.icon_not_placed` when the copy fails). The program sets that file on
its window before showing it (`frontend.cpp` `window_icon`; `plat_window_icon` in `plat_win.cpp` sends `WM_SETICON`,
big and small, at the `SM_CXICON` and `SM_CXSMICON` sizes), so starting `sf3pc64.exe` directly shows it too. Without
the file the window keeps the system's icon. Test 53 checks the copy: made when missing, skipped when the same, made
again when the source changed. The window itself is checked in R7's acceptance.

**The outside review's memory items (CR1 A, the review of 14 Dec 2026).**

- Comments only:
  - item 1, which slot the window owns (`video_latch.cpp` `take`);
  - item 2, `park` never returns;
  - 6d, `memmove_`'s overlap test (`game_abi.cpp`);
  - 6e, io.cpp's register mirrors;
  - 6f, the PC stack below the PC function addresses (`memmap.cpp`, `build.py`).
- 6c: `mem_add` (m3/src/memmap.cpp) refuses a range when one of its MBs is already mapped, and prints which MB. Every
  caller already stops on false.
- 6a and 6b: `m3/build.py --mem-checks` builds a TEST program whose platform accessors (`sat.h`: `sat_ptr`, `rd16`,
  `rd32`, `wr16`, `wr32`) stop on two kinds of access: one to an unmapped MB, or a 2- or 4-byte access that crosses a
  1 MB edge into another range. `mem_check_fail` prints the address, the size and the kind.
  - The flag compiles only the platform layer's files.
  - Build it in a folder of its own, with `--relink` over a normal build's unit objects (read only), so its objects
    never reach a release.
  - Check: R7's program built with the flag ran the Synchronology flyover (`--campsel sync --until 7`) to the end with
    no stop, and its in-between totals equal the game program's.

## 35. 99 of one item in the depot and the deals (15 Dec 2026, branch `r7`; SF3 Decomp branch `depot99-pc-r7`)

The owner's answers: P1 "B) 99, it doesn't affect game balancing in any way so it's fine" (round 9) and P1b "A)" (round 33):
every edition except Base keeps 99 of one item in the depot and the deals; Base keeps the original's 9. The game's side is
shared C under `PLATFORM_PC` (SF3 Decomp docs/PC_SIZES.md section 7): the 256-byte tables stay the Saturn's view (a nibble up
to 9, a rare item's byte up to 99), and a count of 10 or more of an item without a rare byte is in a count plane of the
extension region, with 9 in the table. The program's side:

- **The most.** `sf3_pc_depot_most` (`game_abi.cpp`; the game reads it through `pc_sizes.h` `PC_DEPOT_MOST`, 9 to 99): a play
  start takes sf3pc.ini's `[run] depot_most`, else 99 (`main.cpp` `PC_DEPOT_MOST_PLAY`); other starts keep the Saturn's 9, so
  the reference runs are the Saturn's; `--pc-size depot_most=N` sets it on the command line. `--play-settings` prints it. An
  ini value outside 9 to 99 is said on stderr and the default used (`frontend.cpp` `frontend_depot_most_ini`).
- **The Base editions.** The launcher writes `[run] depot_most` the way it writes quick enemy turns and the frame rate
  (section 34): `9` for a Base edition's profile, empty (99) for the others; a value set by hand stays (`core.py`
  `depot_most_value`, `remember_depot_most`; `launcher.json`'s `depot_written`, `launcher.log.depot_kept`). Test 53.
- **A count above the most is not cut.** A game saved with 50 of an item and played on with 9 keeps its 50: X002 refuses
  only a raise past both (as at the Saturn's cap), and the HQ's full test counts 50 as full.
- **The save.** The count planes are six more kinds of the save's wide key (SAVES.md "The wide key"; `savewide.cpp`), written
  only when a count is above 9 and zeros at a load without them, so a Saturn save, an import or an older PC save loads as
  before. A save with 12 of an item, read by a program from before, shows 9.
- **Checks** (`tools/saves/depot_check.py`, SYNTHETIC calls of the game's own X002 exports between frames by the harness's
  new control command `f`, `pc_host.call`; the player's S2 save at Saraband's church, the church's Save and Load): the
  depot to 99 and refused at 100, the rare byte to 99, the deals to 99; the container round trip (planes restored, not
  merged); with the most 9 a count of 96 is kept and the next raise refused; the player's container loads every plane as
  0; R7's program from before reads 9. `savewide_check.py` S A B for the unit kinds.

## 36. The snow ground on the PC (18 Dec 2026, branch `r9-snow`; the owner's PSN1 A; SF3 Decomp patch SNOW_decomp.diff)

The owner's answer PSN1 "A) The PC gets the snow ground too (recommended)": on a snow day the PC reads the same snow copies as the
Saturn, so the ground and Snow Freeze are as there. The lead's decisions (18 Dec): Scenarios 1-3 now (the owner's SN4 B leaves the
Premium Disc out on both platforms); the copies in every install with Scenarios 1, 2 and 3, whether or not Changing Weather is ticked;
the table at 0x22FF0C00; Scenario 3 installed alone has none yet (the owner's SN3 A puts the snow ground in the Standalones in a
later phase); the copies held once, only what the game reads and what an Update or a rerun needs.

**The game's side** (SF3 Decomp: a3a996d8 with the patch SNOW_decomp.diff, which the SF3 Decomp lead checks and merges): `snow_ground.h` makes
`SNOW_ON_GROUND` `OPT_CHANGING_WEATHER` on `PLATFORM_PC` (a runtime switch: 1ST's `s1st_snow_load` 0x060181C0, X002's map load
through it, X013's and the battle preparation's Snow Freeze list are compiled in, gated by `sf3_opt_CHANGING_WEATHER`), and
`SNOW_TAB_AT` takes a place the build passes (`#ifndef`). On the Saturn the table sits in the relinked 1ST's reserved room
(0x0602076C); the PC runs 1ST in the original's layout, whose code fills that room, so `m3/tools/pc_layer.py` passes
`-DSNOW_TAB_AT=0x22FF0C00` (`SNOW_TAB_PC`, only to a header with the `#ifndef`; `check_snow_table`: the table, 920 bytes, must fit
the page, and the two constants must be addrplan.h's). The decomp's tools: `banks_build.py` `snow_pc()` (SNOW_PC=1 with BANKS_ALL)
makes the containers and the table in the PC's data-only run, which never compiles 1ST: the table goes to
`BANKS/snow_ground/snow_table.bin`, 1ST is left as it is; `recipes.py` makes the snow sets for that run.

**The page.** `p0/src/addrplan.h` `PC_SNOWTAB_AT` 0x22FF0C00, `PC_SNOWTAB_SIZE` 0x400, in the platform's part of the extension
region after the item text's page. Checked, not assumed: the SGL buffers (`sglbuf.cpp`, `PC_SGLB_*`, only with `--sgl-limits 1`)
end at 0x22F8FFFF; the host-list staging the map comment plans for 0x22F90000 on has no code yet; the other users of the part are
the backdrop palette (0x22FF0000, 0x200), the item text (0x22FF0400, 0x800), `sgltap.cpp`'s self-test (0x22D80000-0x22EB4FFF) and
`io.cpp`'s border test (0x22FFFFFC). A static_assert keeps the SGL buffers below the three pages, the pages apart, inside the part.

**The program** (`p0/src/snowtab.cpp`): `snow_tab_init` at the start (after the disc is open, beside the item text's) reads the
install's `banks/snow_table.bin` when the folder in use is a banks folder (`INSTALL/banks`, or a profile's `INSTALL/banks-<id>`,
whose layout names the install's files, so the same ids), or `--snow-table FILE` (tests); it checks it (920 bytes, 'SNOW', no more
than 150 twins, a container for each bank with twins, a map id in each entry, the run-time word 0) and writes it at the page. One
line on stdout: `sf3pc: snow ground: PATH: N twins (S3 .., S1 .., S2 ..) at 0x22FF0C00`. A damaged file is said on stderr and not
used. No file (Scenario 3 alone, an install from before), or the region not mapped (`--ram-cart 0`): the page stays zero, 1ST finds
no 'SNOW' and reads every map from its own file, as before. `snow_tab_fill` again after a PC save is loaded (`snapshot.cpp`): a save
holds the whole extension region, so a save made on another install would bring its table back; the run-time word goes back to 0,
after which 1ST forgets the container's load slot before its next twin read.

**The install** (`tools/installer/banks.py`; docs/INSTALL.md "The banks", item 7): the banks step's builder run sets SNOW_PC=1 (that run
only; the layout record it uses comes from a normal build without it, and still holds: SNOW_PC adds data, no code), so the image
holds the three containers (`_SNOW3.BIN` at id 1210 in the root, `S1/_SMFFFF.BIN` and `S2/_2MFFFF.BIN` at their directories' next
free ids: 1492 and 1526 with the owner's discs), which `compose` lays out as any file of the bank tools. `compose` copies the table
to `banks/snow_table.bin` and deletes the builder's own copies of the containers, the snow sets and their cache
(`drop_snow_work`, by the containers' names: a first version matched `*.BIN` and took the builder's `snow_table.bin` too, which a
rerun on the kept image reads). The image keeps its containers and the builder's folder its table, so an Update or a rerun that
keeps the image lays the banks out again from them.

**The size** (a full install of the owner's discs, `r9\snow\grow.py`): 40,278,016 bytes of containers in `banks/files` (what the
game reads), 46,256,784 bytes of the same in the builder's image (19,667 sectors of 2,352 bytes; kept for an Update or a rerun: the
image's Track 1 is that much larger than R8's), 920 bytes of table twice: 86,536,640 bytes. The builder's copies of the containers and the
snow sets (65,209,146 bytes) are deleted in the step. The owner decides between this and dropping the image's copy (PSN1-2).

**Checks** (18 Dec 2026; the program and install of 917d812 (reworded as 49e312b, the same tree) on the patched a3a996d8; headless runs, `tools/pc_host.py`, the
SF3PC helper's `r9\snow\snowchk.py`; the pictures in the helper's `r9\snow\pics`, labelled; SYNTHETIC: the weather byte written
before every frame, the start the install's own new game, the scene entered by a rewritten exit, the Freeze choice):
- At start the program fills the page: 'SNOW', containers S3 1210, S1 1492, S2 1526, twins 41 / 50 / 55, the run-time word 0.
- Snow days read the twin: S1 BTL06 (field row 76: container 1492, sector 1169, the table's entry), S3 DESUTO (battle 84: 1210,
  2382) and S2 S_SOTO (field row 158: 1526, 6628). Map entry 31 is the twin's Snow Freeze list (0x00291FE0, 32 bytes: 44, 91 and 13
  textures); the map's first 0x2000 bytes in RAM are the twin's (BTL06 all 8,192; DESUTO all but 64 bytes, which the battle changes
  after the load on a clear day too; S_SOTO all but 1). Clear days read the map's own file (no run-time word, no list). The pictures
  match the Saturn's (`WorkingFiles\decomp\snow6\pics` 1a-2b): on BTL06 the forest and the peaks snowed, the grass not (SNW9 A).
- Snow Freeze (SN2 A), BARRIE (battle 88): Freeze level 1 on a Destonia Soldier at (30,34), texture 36 on the list: frozen feet
  set 464 frames after the choice ("feet are frozen in place"); on a Defenda at (31,39), texture 114 not on it: not frozen; on a
  clear day the same soldier: not frozen. DESUTO: a Goriate at (12,8), texture 45: frozen. The same cells and textures as the
  Saturn's pictures 5a-6.
- No table: `--snow-table` naming no file (as an install without the copies, or Scenario 3 alone) and the R9 program from before
  on the same install: the page stays zero, DESUTO on a snow day reads its own file, as before.
- The install's side: the test install, two Updates through the app (`POST /api/pc/update`): nothing changed, every step kept and
  the tables the same bytes; with `banks/snow_table.bin` deleted first, the banks step again on the kept image, the table back with
  the same bytes. The installer suite: 515 PASS, 0 FAIL. `pc_check --full` of 1ST, X002, X013 and the battle preparation: OK.

## 37. Difficulty Config on the PC: the Escape menu's Difficulty page (18 Dec 2026, branch `r9-dc`)

The owner's answer DC-PC "A)" (18 Dec 2026): "A Difficulty page in the PC's Escape menu (Menu > Game > Difficulty) with the
Saturn page's rows, names and steps. Its values are kept in the save as on the Saturn (the same five bytes), and they can be
changed during play. The page shows only in an install with the item on." Until then the item was not on the PC
(`banks.PC_NOT_YET`, 17 Dec): its settings are made on the options' Difficulty page, and the PC has no options pages
(`CONFIG_PAGE` is fixed off), so X012's `x012_dcfg` was not compiled there.

- **The game's side** (an SF3 Decomp patch, `decomp/s3/x012.c` only, `#ifdef PLATFORM_PC` additions): `x012_dcfg` is compiled
  when `CFG_HAS_DCFG` or on `PLATFORM_PC`, and `x012_deploy_monsters` calls it on the PC (an `#elif defined(PLATFORM_PC)` arm)
  while `OPT(DIFFICULTY_CONFIG)` is on, for the enemy side only, as on the Saturn. The Saturn's preprocessed C is unchanged.
  The other uses of the switch: banks.c's `BANK_KEEP_TAIL` follows the runtime switch already (rt_transform); the options
  page's code (x018.c, config_page.h `CFG_HAS_*`) stays the Saturn's only; New Game clears every flag (X002), the save keeps
  them whole, and the carry-overs don't copy flags 0xFD8-0xFFF, as on the Saturn.
- **The page** (`runtime/app/frontend.cpp` `difficulty_page`, `dc_get`, `dc_set`; `menu_build` adds it after the Game page's
  folders when the program's `DIFFICULTY_CONFIG` is on: the install's switches, the profile's, `--opt`). Its rows, notes and
  value names are the Saturn page's own words, generated from SF3 Decomp's `config_page_text.h` (`CFGT_DC_*`) by
  `m3/tools/menu_switches.py` into `gen/menu_switches_gen.h` (`DCFG_WORDS`; a program made from an export without them has
  no page). The values are the game's own bytes, read as the page draws and written at each change (big-endian work RAM,
  `rd8` / `wr8`), so the next save keeps them and the enemies set up afterwards get them:
  - AI: flag byte 0x23 bits 4-5 (flags 0x11C / 0x11D: Standard, Hard, Hardest, Insane; with `FIX_DIFFICULTY_ORDER` the two
    bits swapped, as the Saturn's options read them); Custom is Standard's flags with bit 3 of flag byte 0x1FF set, and reads
    as Custom while that bit is set.
  - HP, MP, Attack, Defence, Agility (-50 % to +100 % in 10 % steps), Luck and Move (-5 to +5): a nibble of flag bytes
    0x1FB-0x1FE holding the value XOR its default (5), so a save from before (zeros) reads as no change; HP Regen and MP
    Regen (0 to +5): bits 4-6 of 0x1FE and 0-2 of 0x1FF.
  - All Stats: Left / Right move HP, MP, Attack, Defence and Agility one step each (a row at its end stays); its own value
    always shows the middle, as the Saturn's knob goes back. Bits 4-7 of 0x1FF are never written (bit 7 is flag 0xFFF).
  - Left / Right step within the row's values without wrapping (the Saturn's); Enter steps right. A change waits until the
    game's thread is held under the menu ("One moment: the game is pausing. Press again"). Each change is logged on stdout
    (`sf3pc: menu: Difficulty ...` with the five bytes and flag byte 0x23).
  - Each row's note is the Saturn's help line and "Kept in the save" (two lines at most at 640 and 704 dots).
- **The installer** (`banks.PC_NOT_YET` without `DIFFICULTY_CONFIG`; its own reason `launcher.msg.pc_not_yet_dcfg` gone from
  `core.saturn_only_items` and the wording): the item is available on the PC like any other; a profile's switch goes to the
  program. Test 53 checks both.
- **Test only:** `--menu-at`'s key `menu` opens the menu again when it is closed (a PC save's Load closes it), for a page read
  after a load.
- **Checks** (SYNTHETIC where the test writes the five bytes in place of the page): the original S3 disc's opening to battle 1,
  AI-led, headless: with AI Custom, HP +100 % and Move +2 the six enemies' max HP doubles (42 to 84, 38 to 76) and their move
  goes up 2; the same bytes with AI Standard, and Custom's bytes with the switch off, leave every monster record byte for
  byte as without the item. The player's S2 save at Saraband's church: the church's Save writes the five bytes at save
  +0x3A7-+0x3AB, and the game's Load of that save brings them back after New Game's clear; the player's own save (made
  before) has zeros there. Window runs on an install with the item on (no test writes): the page over S1 battle 2 from the
  owner's save, every row's note, each change's bytes in the log; a PC save made after setting the page, loaded again, shows
  them; at Saraband's church the page's values (Custom, HP +100 %, MP -20 %, Defence +40 %, Luck -2, MP Regen +2) went into
  the church's Save made by the pad (save +0x3A7: 6A C0 60 00 0A), and the game's Load of that save shows them on the page.
