# Architecture

Condensed from the planning documents of 25 Nov 2026. "Decided" marks the project owner's decisions
([DECISIONS.md](DECISIONS.md)); the rest is the working design.

## Shape

The game's C (about 456,000 lines: S3's engine, 1ST, Sega's libraries, every scene of S1, S2, S3 and the PD, the
effect blocks, the 68000 sound driver) is compiled for the PC and runs against a platform layer that stands in for
the Saturn's hardware. **The game C stays in the SF3Sync repository** and is consumed at build time (`SF3SYNC_ROOT`,
later a lock file naming a commit). No game C is copied into this repository. A nightly build from SF3Sync's head
shows breakage early; releases build from the pinned commit.

PC-only alternatives inside the game C (`PLATFORM_PC`, about a dozen header-level sites) are made in SF3Sync, in
windows agreed with the Saturn work. With the macro unset the Saturn build is unchanged. Decided (Q8).

## Memory

- **M2, now (decided: v1):** the Saturn address space emulated inside a 32-bit process. Saturn data sits at Saturn
  addresses in Saturn byte order; every load and store in the game C is turned big-endian by an IR rewrite pass
  (`p0/tools/ir_be.py`). Disc files load unchanged, VRAM is what the renderer decodes, saves export unchanged. Proven
  by P0. Windows runs it on every 64-bit system (WOW64); Linux needs fixed mappings with `MAP_FIXED_NOREPLACE`,
  proven in a spike.
- **M3, a 64-bit spike (decided: attempt it, time-boxed):** the same accessors at `base + address`, with the game's
  pointers lowered to 32-bit values. Route (b): compile the game C to wasm32, apply the byte-order pass, convert with
  wasm2c to portable C. The spike runs 1ST, X001, X002 to the first frame and gives a yes or no with its costs. It
  gauges where the 64-bit build falls in the plan; macOS and 64-bit-only Linux need it.
- **The platform layer is written for M3 from the start:** it never uses a Saturn address as a host pointer. It goes
  through `sat_ld16/32`, `sat_st...`, `sat_ptr(addr, len)` and `sat_be16/32`.
- **Beyond the Saturn's memory:** the 4 MB RAM cartridge is always present; a 48 MB PC extension region at
  0x22000000-0x24FFFFFF holds what the Saturn cannot (more banks resident, larger tables, more text, more
  characters). The game's own 2 MB layout stays; new data goes to the extension region and new code is ordinary PC
  code. How far the region can grow, and whether the player sets it, is open (Q19).
- **Calls by address:** each game function is registered by its Saturn address; a call through an address resolves to
  a platform function, the module or scene resident there, or an export stub. Residency is by file id, so per-bank
  builds and the scenarios' scene files resolve right.
- **Kept SH-2 code** (about 45 small entries, and SGL's slave dispatcher with its polygon handlers) runs in an
  SH-2 interpreter from the player's own 1ST.BIN. C for the dispatcher stays with the SF3Sync project (decided, Q3).

## Runtime

One game thread runs the game C; the slave's work runs synchronously where the master signals it, so Saturn memory
has no data races. Interrupts are nested calls delivered at function entries, loop back edges, register accesses and
status-register writes. The main thread owns window, input and GPU; at each frame change the game thread hands over a
VDP snapshot (VDP1 and VDP2 VRAM, CRAM, latched registers).

Two clocks: **deterministic** (counted cycles, headless, for tests) and **real time** (the thread sleeps to each
V-blank's wall-clock time). Decided (Q5): the game runs at its nominal frame rate, without the Saturn's slowdown;
30 fps by default, with 60 and 120 optional, walk speeds and gameplay unchanged (after v1).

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
- **Framebuffer access by the CPU** is served from a 1x shadow at higher internal resolutions: the game always sees
  Saturn-sized data.
- **Verification:** snapshot replay of the project's Beetle states through both paths; GPU equal to CPU at 1x;
  feature tests; live pixel diffs in lockstep runs. Above 1x: same layers and primitives, then review by eye.

## Audio

The 68000 driver's C compiles natively over an own SCSP model (C++). Stage 1: slots, envelope generator, LFO, FM,
timers, DMA. Stage 2: the effect DSP. Audio per V-blank interval is rendered on the game thread, so runs repeat
exactly, and drained through an SDL3 audio stream. Verified by the existing driver tick bench (equal SCSP register
writes), then per note and per song against Beetle. The effect DSP is staged for v1 as recommended (Q14).
Replacement music streams are a mod.

## CD and files

A CD-block command model (the subset the game's CDC library sends) sits over a virtual file system: the player's disc
images, the installed data folder, and mod overlays. Reads complete at once by default; a "2x CD timing" switch
reproduces the Saturn's delays for parity runs. The installed folder replaces the Saturn's disc, RAM and cartridge
budgets for S1, S2 and the PD: the installer runs the project's port and bank tools once. Tables are not limited by
the Saturn's budgets; the engine's own id limits (for example 126 characters) stay until raised in the shared C.

## Saves

The ten backup-library calls are implemented over a save folder (sizes, block counts and dates follow the Saturn's
rules so the menus read the same). Each slot is a container: a small header with the mod record
([MOD_SYSTEM.md](MOD_SYSTEM.md)) and the save's bytes exactly as the Saturn holds them. Import and export of
emulator backup-RAM images. The unified save layout is always on.

## Input

SDL3 gamepads and keyboard into SMPC's INTBACK pad data, remappable per profile; Steam Deck through SDL's gamepad
support. The launcher takes the same pad.

## FMV

The games' own players (X009, X049) run as C over the CD-block and slave models, so films play as on the Saturn
(decided: recommended, Q13). A PC decoder only for replacement videos, later.

## Switches as runtime flags

Decided (Q7). The game's `OPT_*` compile switches (109 today) become runtime flags on PC through a source transform
run on the build's copy of the C (`#if OPT_X` inside functions becomes `if (pc_opt(X))`; file-scope definitions are
always compiled; the rest is fixed by hand and listed). Each switch is classed Live, On load or New game; a new
switch is New game until reviewed. Capacity extensions (wide monster ids, extended specials, registry items,
cartridge specials, unified save, scenario banks) are always on.

## Parity testing

The C is already proven against the original on the Saturn side. The PC has to show that its compile behaves like
the Saturn compile:

1. **PC funcdiff** on the existing captures: each function's return, memory writes and hardware writes against the
   original's run.
2. **Lockstep** from power-on or from a real save with the same scripted input, comparing game-logic ranges at each
   frame synch.
3. **AI drift is allowed (decided: Q6; faithfulness at no cost is fine, no labour spent emulating the Saturn).** A
   run passes while the logic sequences match; at the first difference the PC names the writing function. Drift is
   accepted only when it starts inside AI decision code or from the random number's frame timing, and every
   invariant holds after it: no crash or exception loop, no write outside known ranges, valid unit records, a legal
   battle outcome, story flags moving forward only, bounded frame times. Any other first difference fails.
4. Renderer and audio as above; nightly long runs with crash, hang and uninitialised-read reports.

## Platforms

| Platform | v1 | Notes |
|---|---|---|
| Windows 10/11 | 32-bit program, D3D12 or Vulkan | First target |
| Linux, Steam Deck | Native i386 build if the spike proves it; the Windows build under Proton as fallback | Decided (Q10) |
| macOS | After the 64-bit build | Metal |
