# Architecture

Condensed from the planning documents of 25 Nov 2026. "Decided" marks the project owner's decisions
([DECISIONS.md](DECISIONS.md)); the rest is the working design.

## Shape

The game's C (about 456,000 lines: S3's engine, 1ST, Sega's libraries, every scene of S1, S2, S3 and the PD, the
effect blocks, the 68000 sound driver) is compiled for the PC and runs against a platform layer that stands in for
the Saturn's hardware. **The game C stays in the SF3Sync repository** and is consumed at build time (`SF3SYNC_ROOT`,
pointing at an export of the pinned commit). No game C is copied into this repository. A nightly build from SF3Sync's
head shows breakage early; releases build from the pinned commit, named in [`decomp.lock`](../decomp.lock) (since
10 Dec 2026: SF3 Decomp 3ef8f4eb; before it 6697646e, tag pc-pin-2, and 0cdec33c, tag pc-pin-1). The pin moves only
after the checks on the new commit pass.

PC-only alternatives inside the game C (`PLATFORM_PC`, about a dozen header-level sites) are made in SF3Sync, in
windows agreed with the Saturn work. With the macro unset the Saturn build is unchanged. Decided (Q8).

## Memory

- **M3, 64-bit (v1, decided 25 Nov after the spike):** the Saturn address space at `base + address` in a 64-bit
  process, Saturn data in Saturn byte order. A textual IR rewrite (`m3/tools/ir_m3.py`, route (a); no LLVM libraries)
  lowers the game's pointers to 32-bit values in x86's 32-bit pointer address space (271) and turns every load and
  store big-endian. The spike (branch m3-spike, 01e30fd, `PC_NATIVE.md` §9) ran 1ST, X001, X002 to P0's first frame:
  the same calls, RAM equal to the emulator's by lockstep's rule, VDP2 state identical for frames 1-7, the same speed
  as P0, and the game C still steps in a debugger. Since P1 (26 Nov, `PC_NATIVE.md` §10) all 667 game C files compile
  with `PLATFORM_PC` and link into one program: 664 units as the Saturn build makes them (`m3/tools/units.py`, from
  SF3Sync's own build tools), each symbol at its Saturn address (the units' symbol-address table, shared with M2), the
  C's own data big-endian in a PC data region. Saturn-space ranges of the PC's own, all outside the SH-2's external
  space: the PC stack 0x0F000000, PC function addresses 0x10000000 (functions with no ORIG() address used as values),
  the units' data 0x18000000, the overlays' data blocks 0x1C000000. No fixed host mappings, so no WOW64 workaround and no i386 Linux
  build; the same code targets Windows, Linux, Steam Deck and macOS (x86-64 and ARM64). Route (b) (wasm32 + wasm2c)
  is not needed.
- **M2, the 32-bit build (kept as a cross-check through P1):** the same address space mapped at the Saturn's own
  addresses in a 32-bit process, P0's `p0/tools/ir_be.py`. Both builds run the same checks until P1 ends.
- **The platform layer is written for M3 from the start:** it never uses a Saturn address as a host pointer. It goes
  through `sat_ld16/32`, `sat_st...`, `sat_ptr(addr, len)` and `sat_be16/32`.
- **Beyond the Saturn's memory:** the 4 MB RAM cartridge is always present, and since 30 Nov 2026 the 64-bit build
  (M3) really maps it: one 4 MB buffer at 0x22400000-0x227FFFFF and its cached alias 0x02400000-0x027FFFFF (one RAM),
  with the ID byte 0x5C at 0x24FFFFFF (STN-47) and the set-up writes (a word 1 at 0x257EFFFE, ASR0, AREF) accepted. A
  PC extension region holds what the Saturn cannot (more banks resident, larger tables, more text, more characters),
  zeroed at start, in three parts outside the cartridge's 4 MB: 0x22000000-0x223FFFFF spare (4 MB),
  0x22800000-0x22FFFFFF the platform's (SF3PC: slave buffers, host-list staging; 8 MB), 0x23000000-0x24EFFFFF the game
  C's PLATFORM_PC tables (31 MB; the main session allocates). The constants are in `p0/src/addrplan.h`; nothing
  allocates from the region yet. The game's own 2 MB layout stays; new data goes to the extension region and new code
  is ordinary PC code. `--ram-cart 0` (test only; default 1) takes the cartridge away again (reads of the A-bus give
  0xFF, writes are dropped: the old behaviour). The 32-bit M2 build never has it. How far the region can grow, and
  whether the player sets it, is open (Q19).
- **Calls by address:** each game function is registered by its Saturn address (the build's unit registry: every
  unit's dispatch table, PC functions, data and DATA_AT patches); a call through an address resolves to a platform
  function, the module or scene resident there, a PC function, or an export stub; any other even work-RAM address
  runs its original bytes in the SH-2 interpreter. Residency is by file id (since 26 Nov, `PC_NATIVE.md` §11): the
  build records each unit's original bytes (size, CRC-32), the start checks them against the opened disc (a file
  that differs, a translation's changed module, runs from its own bytes), and the loads the CD block's transfers
  report (DMA from its port, GFS's CPU copy) make units resident, swap overlays sharing an address, put a reloaded
  unit's C-defined data back and write its DATA_AT bytes; so per-bank builds and the scenarios' scene files resolve
  right.
- **Kept SH-2 code** (the small entries with no C, and SGL's slave dispatcher with its polygon handlers) runs in the
  SH-2 interpreter (`runtime/sh2`) from the player's own disc: the slave CPU's code whenever the master signals it
  (MINIT, an infinitely fast slave), the master's kept pieces as calls by address (in slices, with the master's
  interrupts between them). The hot runtime helpers are host code proven equal to the originals. C for the
  dispatcher stays with the SF3Sync project (decided, Q3).

## Runtime

One game thread runs the game C; the slave's work runs synchronously where the master signals it, so Saturn memory
has no data races. Interrupts are nested calls delivered at function entries, loop back edges, register accesses and
status-register writes. The main thread owns window, input and GPU; at each V-blank-in the game thread hands over a
VDP snapshot through a triple buffer (VDP2's VRAM, CRAM and registers as they are; VDP1's VRAM and registers as
latched where VDP1 starts drawing, shown from the next frame-buffer change, as the hardware shows them), latches the
pad and calls the sound's per-frame hook. Neither thread waits for the other (since M1: `runtime/app/README.md`).

Two clocks: **deterministic** (counted cycles, headless, for tests) and **real time** (the thread sleeps to each
V-blank's wall-clock time; the counted clock is unchanged, so a window run takes the same steps as a headless one with
the same input). Decided (Q5): the game runs at its nominal frame rate, without the Saturn's slowdown; 30 fps by
default, with 60 and 120 optional, walk speeds and gameplay unchanged (after v1).

## Renderer

Decided: native SDL3 runtime, GPU first, CPU reference path; Godot not the base (a conversion or rework may follow
later, Q2, Q4).

- **CPU reference** (C++, from Sega's VDP1/VDP2/SCU manuals): the oracle, the headless path for CI, a fallback. Each
  feature is written here first and checked against Beetle.
- **GPU path** (SDL3 GPU API: Vulkan, D3D12, Metal): VDP1 command lists rasterised by compute shaders that follow
  VDP1's own edge and line stepping, exact at 1x; VDP2 composited per pixel (cells, bitmaps, rotation plane,
  priorities, colour calculation, windows). Then an output pass: scaling, filters, an optional CRT shader.
- **v1 enhancements (decided: the first four):** internal resolution 1x-8x; output scaling and filters with a CRT
  shader; mesh drawn as transparency; optional texture filtering. Later: higher-precision Gouraud, widescreen, 60 fps
  and perspective-correct 3D (needs the SGL-level path), HD texture packs.
- **The SGL-level 3D path** ([SGL_PATH.md](SGL_PATH.md); designed and its hand-over proven 27 Nov 2026): the game's
  3D is taken from the command stream 1ST's builders write for SGL's slave (GBR+72, read by the platform at each
  MINIT), before it becomes VDP1 commands, and handed to the renderer per frame as a scene list (objects with SGL's
  object data and their model-view matrix, sprites, the master's ready 2D commands, depth keys and submission order, the
  projection, light and backdrop), beside the VDP2 snapshot. The original slave keeps running (the game's logic sees
  what it sees today). Back ends: exact (the original slave's records for each entry, in type 4's order, into the
  existing VDP1 rasterisers: today's pixels) and enhanced (float transforms, perspective-correct, past 1,500
  polygons, 512 points an object and 512 KB of textures, widescreen, 60/120 fps by interpolation), both writing the
  sprite layer VDP2 composes as now. The spike: every VDP1 command of 17 field, battle and combat-with-effect frames
  traces to the stream but SGL's system clip and 1ST's backdrop; every polygon re-projects from the capture within one
  dot; the capture costs about 22 us a frame. Item 6 (the slave's C) gives the exact back end its own arithmetic
  (gate E1); the rest proceeds without it. **Built (SG1, SG2, 27 Nov):** the tap (`p0/src/sgltap.cpp`: watches on the
  dispatcher's loop, the records attributed per command, the mesh cache, the frame tied to SGL's list DMA) and the
  exact back end (`runtime/video/scene`), behind `[video] scene_list` (default off); gate E0 (the list from the scene
  list equal to VDP1's at every drawing start) runs in the nightly's quick runs; about 20-40 us a frame
  (SGL_PATH.md section 9). **SG5 (30 Nov):** item 6's C runs as the slave behind `[video] sgl_native` (default off); gate E1 (`--sgl-native-check`) 0 differences in 9.98 M slave signals; the slave's host cost about 5 times lower.
- **Framebuffer access by the CPU** is served from a 1x shadow at any internal resolution: the game always sees
  Saturn-sized data. The game's only reads (1ST's frame-buffer copy, which X007 uses to park 96 KB of work RAM across
  a combat scene, and the two buffers' tag words) are of dots VDP1 never draws or erases, so the shadow is VDP1's two
  buffers as the CPU wrote them, swapped at each frame change, with the erase the hardware makes
  (`p0/src/vdp1fb.cpp`); it needs no VDP1 drawing pass.
- **Verification:** snapshot replay of the project's Beetle states through both paths; GPU equal to CPU at 1x;
  feature tests; live pixel diffs in lockstep runs. Above 1x: same layers and primitives, then review by eye.

## Audio

The 68000 driver's C (SF3Sync `decomp/drv68k`) runs natively over an own SCSP model (C++, `runtime/audio/scsp`:
slots, envelope generator, LFO, FM, timers, DMA, the effect DSP). Since 26 Nov (P3, `runtime/audio`):

- **The driver natively** (`runtime/audio/drv`): its C goes through the game C's pipeline (`build_drv.py`: the i686
  front end, `m3/tools/ir_m3.py` unchanged, its platform names then renamed into the driver's space) over the 68000's
  own address space at a base (`drv_memmap`): sound RAM at 0, the chip's registers at 0x100000 (the model, or the tick
  bench's plain registers), the driver's C data and escaping stack slots in regions of their own; big-endian. The tables
  and cells the original keeps in its code range are at the original's addresses in sound RAM, where 1ST copies
  SOUND.ENV, so the work area and host interface are the original's byte for byte. Calls between its files go by
  address; its status register's two instructions are platform calls; its reset is top.c's start-up without the
  endless main loop.
- **Time** (`runtime/audio/sound.cpp`): on the game thread, on the scheduler's counted clock, so runs repeat exactly.
  Each display line renders its samples (44,100 a second); the model's timer B raises the sound CPU's level and
  `Scsp::render` stops at that sample for the driver's interrupt (level-sensitive, through the C's own vector table);
  then one main-loop pass (the 68000 makes one every 50-80 us), which takes the game's commands and polls timer A. The
  SH-2 reaches the chip's registers through io.cpp and sound RAM directly. SNDON resets the driver when sound RAM holds
  driver 2.2.0 (S2, S3, PD; its version string) or, in a program built for a SF3Sync builder image (`m3/build.py
  --image`), the image's own driver build (the builder compiles the same C with the image's FIX_SND switches for the
  68000; the program's driver is built with them too, its tables where that build put them, and recognises the build by a
  CRC of its bytes: `DrvProfile`, PC_NATIVE §18); 1ST's "nop; bra" program idles; anything else gets the silent
  stand-in (`p0/src/sound_standin.cpp`). The movie library paces its pictures by the stream position the driver reports.
- **Output**: `audio_frame` (the sound's one call per V-blank-in) hands the frame's samples to SDL3 (`audio_out.cpp`:
  the default device, a 512-sample device buffer, a queue kept near 80 ms) and to a WAV file (`--wav`: the game's own
  sound at game time, a frame's samples a frame, also while fast forward's copy feeds the device; the test switch
  `--wav-device` writes what the device is given). Headless with
  `--audio` the device's clock paces the game thread. The window paces the frames by its own clock and turns the device
  on (`sound_set_output`, `[audio]` in sf3pc.ini): the device's play rate then follows the queue within +-0.5 %, and
  frames faster than real time (pacing off, or fast forward with `fast_forward = drop`) are dropped beyond three
  times the latency.
- **Fast forward** (Tab held, `[audio] fast_forward = music`, the default): the driver the game talks to runs on, on
  the game's clock, and takes every command as without fast forward (the game waits on it; the movie library paces
  its pictures by it). The device gets a copy's sound instead: at the first fast V-blank sound RAM, the driver's data,
  stack and registers (`drv::State`) and the chip model are cloned into a second, output-only instance, stepped by
  the device's need in the same lines and passes; its slots other than song players 0 and 1's are silent, and the
  effects' players and streams the clone had are stopped in it. While held it takes none of the game's commands: the
  song heard plays on through the game's song changes (a battle's turn songs, a new scene's), and jingles (player 1,
  SEQ bank 1) are silent, with the music not paused or stopped for them; a jingle playing at the press fades out in
  10 ms like the effects. At the release it goes on in step with the game's lines beside the game's driver's effects
  (that driver's music slots at gain 0). If the game is on the song heard, the copy takes the music's commands (song
  players 0 and 1 and the global ones) as the game's driver takes them, with what the SH-2 has written to sound RAM
  since, until the next song start on player 0, where the music crosses back in 100 ms and the copy is dropped. If the
  game is on another song, the music crosses back to the game's driver at once in 100 ms. No copy is made while fast
  forward is never held.
- **Mixer** (the options menu's Master, Music, Effects, Voice and Films, 0-100 %; `vol_master`, `vol_music`,
  `vol_sfx`, `vol_voice`, `vol_films` in sf3pc.ini's `[audio]`, or `--vol`; decided, round 2: perceptual, the gain is
  (percent / 100) squared, so 50 % is -12 dB): each of the chip's 32 slots gets a gain where its output enters the
  direct send and the effect DSP, by its owner in the driver's slot records: a PCM stream's slots (+0x34 bit 7) are
  films when the slot's sample start lies in the movie library's rings (sound RAM 0x70000 left, 0x78000 right: X009's
  and X049's player give the library 0x25A70000), else voice (X039's ring, 0x7C000); otherwise the song player that
  keyed it: players 0 and 1 (music and jingles, 1ST's sound pump) music, 2-7 effects. Master scales the final mix. At
  100 % the chip's arithmetic is untouched (P5 media: `PC_NATIVE.md` §15).
- **Verified**: the native driver's chip writes, host interface and work area equal the original's on SF3Sync's tick
  bench (`tools/drv`), from game states and on command streams recorded from the PC's own boot (`--sound-record`); the
  films' PCM sound equals Beetle's sample for sample; sequenced music has Beetle's notes and spectrum but not its
  waveform (`Work/sf3pc/m1_audio_report.md`).

The effect DSP is in for v1 as recommended (Q14). Replacement music streams are a mod.

## CD and files

A CD-block command model (the subset the game's CDC library sends) sits over a virtual file system: the player's disc
images, the installed data folder, and mod overlays. GFS's and the CDC library's own C run over it (since 26 Nov: the
model and the disc layer for CUE/BIN images are in `p0/src/cdblock.cpp`, `cdfile.cpp`; since 27 Nov the installed
folder too, [INSTALL.md](INSTALL.md); the overlays are to come). Reads complete at once by default, into a CD buffer of 2,048 sectors (the Saturn's has 200:
GFS reads ahead for every open file and 1ST's loader stops for good when the buffer fills, which the Saturn's drive
speed prevents and a drive reading at once did not: S3's first battle hung in a combat scene's model load, M2).
`--cd-speed N` reads data at N x 75 sectors a second with the Saturn's 200 sectors (2 = the Saturn's drive) for
parity runs (the boot's frame count before the start-up's random rolls depends on it: `PC_NATIVE.md` §11; no seek
time is modelled). Since 26 Nov the data track is copied into RAM by a thread of its own in 1 MB chunks (from the
start, and ahead of wherever the game last read); the game's thread copies sectors out of RAM and reads a chunk itself,
whole, only if it needs one the copy hasn't reached. The counted time is unchanged, so runs stay deterministic; a busy
disk no longer stalls a frame for each sector (`--disc-cache 0` reads per sector as before). The installed folder replaces the Saturn's disc, RAM and cartridge
budgets for S1, S2 and the PD: the installer runs the project's port and bank tools once. Since 26 Nov (P6, early: `PC_NATIVE.md` §18) an image made by SF3Sync's builder runs too, with a program built
for it: its build record gives each built file's stage (compile flags), layout and map, and the SF3Sync commit and
decomp SHA-1 of the C (since 27 Nov; the builder's work folder only for older images): the image's modules, 1ST and
scene files are relinked (functions laid out afresh), the layer and the HQ bestiary linked normally, and the program's
registry checks each file by the image's bytes. The Definitive Standalone PD (the nightly's, a builder-format record)
runs the same way. The installed folder takes the same seam with the installer's own record, its files in the
ORIG layout (the PC has no room limits to relink for).

Since 27 Nov (P7's groundwork, [INSTALL.md](INSTALL.md)) the installer's prototype (`tools/installer`) identifies the
player's discs by header (SF3Sync's own identification) and hash, writes each disc's files into an install folder in
their original layout with a layout file (the system sectors, the audio tracks, the disc's LBAs), records every file's
hash, the sources, the pipeline's commit and, per scenario, the builder record's seam (each file's stage, layout and
build), stops and resumes by hash, and runs the shared pipeline's preparation (the builder's own `workdisc.prepare`,
the PD's port). The program takes a folder in place of a cue: the disc layer serves the same tracks, LBAs, directory and
file ids from the files, so S3 from the folder runs exactly as from the disc (the same function-entry trace, logic and
RAM to the attract loop). Since 27 Nov (P6 proper, `PC_NATIVE.md` §21) the scenario banks are there: the installer's
`banks` step runs SF3Sync's bank tools (the builder's all-in-one) once and lays their output out as a directory per bank
(the root S3's, `S1`, `S2`), each file in its original layout, with the units, ids and switches the program takes in the
layout file; the one generic program runs it (the scenario layer a unit of it at PC addresses, SCENARIO_BANKS and
SPLIT_BATTLE runtime switches, the CD block's file system with a current directory, residency by the file each load
reads), so S1, S2 and S3 start from the game's own Campaign select. Tables are not limited by
the Saturn's budgets; the engine's own id limits (for example 126 characters) stay until raised in the shared C.

## Saves

The ten backup-library calls are implemented over a save folder (sizes, block counts and dates follow the Saturn's
rules so the menus read the same). Each slot is a container: a small header with the mod record
([MOD_SYSTEM.md](MOD_SYSTEM.md)) and the save's bytes exactly as the Saturn holds them. Import and export of
emulator backup-RAM images. The unified save layout is always on.

Since 26 Nov ([SAVES.md](SAVES.md)): the internal memory (32 KB) and a 4 Mbit backup cartridge (beside the RAM
cartridge, which a Saturn's single slot couldn't hold together), each file a container in `internal/` or `cartridge/`
of the save folder (`sf3pc.ini [saves]`, else SDL's per-user preference path). Every answer of the library (results,
Stat's sizes, Dir's entries, the blocks a file takes and where, the packed dates with their two quirks) was measured by
running the BIOS's own library over images of our own and is checked by `p0/tests/bup_check.py`. Files keep their
blocks, so the directory's order and the free space are the Saturn's, and an imported image exports back block for
block. `--import-saves` and `--export-saves` read and write Mednafen/Beetle's .bkr and .bcr, the expanded internal
memory and the byte-interleaved dumps (SSF's). The SMPC's clock runs on the counted clock from a start time (play: the
local time), so save dates are real and headless runs repeat. The unified layout is the switch OPT_SAVE_UNIFIED, off in
the Base profile until P8's switches.

## Input

SDL3 gamepads and keyboard into SMPC's INTBACK pad data, remappable per profile; Steam Deck through SDL's gamepad
support. The launcher takes the same pad. Since M1: one mapping file (`input.ini`), every gamepad and the keyboard on
port 1, the pad latched once per V-blank (a press shorter than a frame is held for two latches), INTBACK's status and
peripheral parts with SGL's continue request between them; `--input FILE` scripts the pad for headless tests.

## FMV

The games' own players (X009, X049) run as C over the CD-block and slave models, so films play as on the Saturn
(decided: recommended, Q13). A PC decoder only for replacement videos, later. Since 26 Nov (P5 media, `PC_NATIVE.md`
§15): S3's title films decode the same pictures as Beetle, in the same order, with the same sound sample for sample
and the pictures shown at the same moments of the sound within a frame; the skip rules are the Saturn's.
Display option (27 Nov 2026, decided: "a better scaler is good for now"): `film_scaler = on` scales the film's picture
with a bicubic in the output pass while a film plays (the player's flag read with each frame), nothing else on screen;
default off. AI-upscaled films are for v3 (`runtime/app/README.md`).

## Switches as runtime flags

Decided (Q7). The game's `OPT_*` compile switches become runtime flags on PC through a source transform run on the
build's copy of the C. Each switch is classed Live, On load or New game; a new switch is New game until reviewed.
Capacity extensions (wide monster ids, extended specials, registry items, cartridge specials, unified save, scenario
banks) are always on.

Done (P8's first part, 26 Nov 2026; `PC_NATIVE.md` §19): `m3/build.py` runs the transform (`m3/tools/rt_switch.py`,
`rt_transform.py`) on its copy of decomp/, the units' generated sources and the sound driver's C; SF3Sync is never
edited. Every switch (126) is a runtime flag `sf3_opt_X` and options.h's `OPT_X` reads it. Inside a function, a
conditional of whole statements becomes `if`; any other (an expression's part, a declaration, a case label) makes the
function a set of variants, one per combination of its conditions, picked at each call. Macros defined under a switch
become one definition that picks at run time. File-scope definitions are always compiled; an ORIG() function under a
switch has a gated dispatch entry and DATA_AT() bytes are gated patches (On load), so with the switch off the address
and the file are what they were. 470 of the 534 conditionals follow the flags; 60 are decided by the compile-time
switches or the builder's own defines alone; 6 stay compile-time, listed with the reason. One switch stays
compile-time in the generic program (`m3/tools/rt_hand.json`): CONFIG_PAGE, the Saturn's own options page.
SCENARIO_BANKS and SPLIT_BATTLE became runtime with P6 (the layer a unit at PC addresses), BANK_BATTLES with `bdata`
(28 Nov 2026: SF3Sync's request 36 lays the campaign block out the same in both modes on PC). At their
defaults the flags give today's program (the same function-entry trace and counted cycles; the nightly passes);
with the Definitive template's switches set at run time the logic equals a program compiled with them (battle 1 AI
vs AI, a story stretch). The capacity extensions are runtime flags too, default off, so the original discs run as
today; "always on" is the install's setting. The class table: `m3/tools/rt_classes.json`.

## Parity testing

The C is already proven against the original on the Saturn side. The PC has to show that its compile behaves like
the Saturn compile:

1. **PC funcdiff** on the existing captures: each function's return, memory writes and hardware writes against the
   original's run (`tools/pc_funcdiff.py`, `sf3pc64 --funcdiff`: the original in the SH-2 interpreter and the unit's C
   from the same capture state, by funcdiff's rules; `PC_NATIVE.md` §12). Nightly: `tools/nightly_pc.py` (an SF3Sync
   commit built, booted to the attract loop, lockstep, the funcdiff quick set).
2. **Lockstep** from power-on or from a real save with the same scripted input, comparing game-logic ranges at each
   frame synch (`p0/tools/lockstep_pc.py`: Beetle's and the PC's logs of the logic ranges, SF3Sync's sequence rule).
   From power-on the first difference is the start-up's character records: their stats are rolled from SGL's random
   number, which steps once a game frame, so the boot's length to there (the CD's time) decides them; with the
   emulator's seed at that point every later state is the same (`PC_NATIVE.md` §11).
3. **AI drift is allowed (decided: Q6; faithfulness at no cost is fine, no labour spent emulating the Saturn).** A
   run passes while the logic sequences match; at the first difference the PC names the writing function. Drift is
   accepted only when it starts inside AI decision code or from the random number's frame timing, and every
   invariant holds after it: no crash or exception loop, no write outside known ranges, valid unit records, a legal
   battle outcome, story flags moving forward only, bounded frame times. Any other first difference fails.
4. Renderer and audio as above; nightly long runs with crash, hang and uninitialised-read reports.

## Platforms

| Platform | v1 | Notes |
|---|---|---|
| Windows 10/11 | 64-bit program, D3D12 or Vulkan | First target |
| Linux, Steam Deck | Native x86-64 build (M3 needs no fixed mappings); the Windows build under Proton as fallback | Decided (Q10); the i386 spike is no longer needed |
| macOS | After Windows and Linux; the same M3 code (x86-64 and ARM64) | Metal |
