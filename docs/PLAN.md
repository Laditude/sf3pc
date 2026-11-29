# Plan

Effort in "sessions" (one focused working session); the ranges are rough, about 60-100 sessions to v1, 3-5 months at
4-6 PC sessions a week beside the Saturn work. An order of magnitude, not a date.

## Choices (the owner's)

- Windows first; Linux and Steam Deck through a short spike, Proton as the fallback; macOS last.
- v1: S1, S2, S3 and the PD as content packs on S3's engine, all four in the plan, S3 tested first while the others'
  content is made ready.
- v1 enhancements: internal resolution 1-8x, output scaling and filters with a CRT shader, mesh as transparency,
  optional texture filtering. The rest after v1.
- Frame rate: 30 default; 60 and 120 optional, walk speed and gameplay unchanged; v2.
- Versions (the owner, 29 Nov; DECISIONS.md): v1 as above plus wide ids if the main session's switches land in time;
  v2 the SGL path's enhanced graphics (SG3-SG8), the sound driver's timing option (c), macOS, higher-precision Gouraud,
  options menu concept C; v3 AI-upscaled films and replacement music, the Godot presentation or rework.
- Start: any groundwork that does not need the Saturn foundations starts now; the rest waits for them.
- The Definitive template with the Synchronology and the bug fixes on by default is v1's first template (Q15). (Earlier
  "after v1"; moved into v1 on 29 Nov: the builder already puts the Synchronology into the banks and the Campaign
  select shows it, while the PC program left its code out.)
- Work that duplicates the decomp or would be redone after it waits (the owner, 29 Nov): no new installers for the owner
  until the decomp has moved on; the builder's own checks are asked of the main session, not re-implemented here.

## Phases

| Phase | Work | Ends with | Sessions |
|---|---|---|---|
| P0 spike | Address map, byte-order pass, dispatch, CD file layer, counted-time scheduler | Done 22 Nov: first frame, RAM equal to Beetle's apart from the slave's work | done |
| P1 Foundations | Repository and CMake; P0 code moved (`p0/`); build of all game C with the `PLATFORM_PC` alternatives; dispatch by file id; shims for the small kept-code entries; SH-2 interpreter; SCU DMA, DMAC, divider, FRT, SMPC, interrupts; CD-block model and VFS; PC funcdiff | Logic boot to the title, headless; funcdiff clean on 1ST, X001, X002, X003, X005; lockstep equal to Beetle to the title's attract loop | 8-12 |
| P1b 64-bit spike | M3 on 1ST, X001, X002 (route (a), the IR rewrite into the 32-bit pointer address space) | Done 25 Nov: yes, same first frame and speed as P0; v1 is 64-bit (ARCHITECTURE.md) | done |
| P2 Renderer core | CPU VDP1 and VDP2; snapshot replay against Beetle; SDL3 window and input; GPU path at 1x, then the internal-resolution multiplier; output scaling and filters | Title screen navigable on Windows with a pad; CPU equals Beetle on title and menu snapshots; GPU equals CPU at 1x | 10-15 |
| P3 Sound | Driver built natively; SCSP model stage 1, then the effect DSP | Title music and menu sounds; driver register writes equal the tick bench's | 6-10 |
| P4 Field and battle | SCU DSP interpreter; renderer completeness (rotation plane, Gouraud, transparency, mesh, windows, scroll tables); backup-library calls over files; real-time pacing; the AI-drift lockstep rule | A battle played; a town walked; test battles AI-vs-AI to the end with logic equal to Beetle's or drift inside AI code only; a save written and read back | 10-15 |
| P5 S3 complete | Films, voices, effects, save import and export, the story run, nightly crash and hang detection | S3 playable start to finish | 6-10 |
| P6 S1, S2, PD | Scenario banks on PC through the port and bank tools; campaign select; per-bank residency | Each playable from the campaign select | 5-8 |
| P7 Installer | Disc identification by hash, translation link, port tools through an embedded Python, data folder with recorded hashes, resume | A clean Windows machine goes from discs to title | 4-6 |
| P8 Mod manager | Runtime switches and the class table; profiles; catalog export; format 3 reader; plan view; data mods through the VFS; save mod record; SH-2 code mods | A profile with Definitive's switches plays; a data mod and a code mod load; a save refuses to load under a profile missing its save-affecting mod (see MOD_SYSTEM.md for the owner's softer rule) | 6-10 |
| P9 Linux, Steam Deck, release | Native x86-64 Linux build (M3) or Proton, Steam Deck test, controller-first launcher, packaging, NOTICE files | v1 candidate on Windows and Steam Deck | 3-5 |
| SGL path | The SGL-level 3D path ([SGL_PATH.md](SGL_PATH.md) section 8): SG1 stream tap and scene list, SG2 exact back end, SG3 textures and HD keys, SG4 enhanced 3D (perspective-correct, float, past VDP1's limits), SG5 exact consumer (item 6), SG6 limits lifted, SG7 widescreen, SG8 60/120 fps | SG1-SG4 need nothing from the Saturn side or from P6-P9 and can run beside them (recommended now, the owner's call); SG5 waits for item 6, SG6-SG8 for game C (PLATFORM_PC) and the owner's rules | 21-31 |
| After v1 | macOS (the same M3 code); the SGL path's remaining phases if not done by then; replacement films and music (AI-upscaled films: v3, DECISIONS.md 27 Nov); the sound driver's timing, option (c) (DECISIONS.md, round 2); Godot presentation or rework | | |

P1's status (26 Nov 2026, `PC_NATIVE.md` §11): the logic boot to the title's attract loop runs headless (the slave
SH-2, the CD block under GFS, residency by file id, the hardware the boot uses); lockstep from power-on parts only at
the start-up's random rolls, which follow the boot's frame count (the CD's time). PC funcdiff (`PC_NATIVE.md` §12):
X002, X003 and X005 equal on every captured function; 1ST equal apart from SGL's test-and-set (a PC difference to
fix) and capture limitations; X001 has no captures; a nightly check (`tools/nightly_pc.py`).

M1, video (26 Nov 2026, `runtime/app/README.md`): P2's "title screen navigable on Windows with a pad" is met: the
SDL3 window draws each V-blank's snapshot through the GPU renderer at the game's rate, with the v1 display options
(1x-8x, scaling, filters, CRT, mesh as transparency, texture filtering) from `sf3pc.ini` and hotkeys, window /
borderless / fullscreen; keyboard and SDL3 gamepads through `input.ini` and the SMPC; a new game started from the
title reaches its first scene. Play accepts the boot's random seed; tests take the emulator's (`--rng-seed`,
DECISIONS.md), and lockstep from power-on is equal apart from the start-up reset's halfway states.

P3's status (26 Nov 2026, ARCHITECTURE "Audio", `Work/sf3pc/m1_audio_report.md`): the 68000 driver's C runs natively
over the SCSP model in the program, on the counted clock; its chip writes, host interface and work area equal the
original's on SF3Sync's tick bench (game states, and command streams recorded from the PC's boot); SDL3 output, a WAV
writer and the PC mixer are in. The films' sound equals Beetle's sample for sample; sequenced music has Beetle's notes
and spectrum, not its waveform (the 68000's own timing; open: timer A's rate, report section 7).

Saves (26 Nov 2026, [SAVES.md](SAVES.md); P4's "backup-library calls over files" and P5's "save import and
export"): the ten calls over a save folder, measured against the BIOS's own library; the save container (format 1,
the mod record's first fields); import and export of Mednafen/Beetle, expanded and SSF-style images; the disc's data
track read through a RAM copy (no stalls under disk load). A new game headless saved at the flagship's church,
continued after a restart with the logic state of the save; a player's own S3 save imported and continued to the
Destonia church; a PC save exported and continued in Beetle with the same logic state.

Renderer polish (26 Nov 2026, `Work/sf3pc/rpolish_report.md`; P2 and P4's renderer completeness): a survey of 5,335
states finds no frame using mosaic, RBG1, vertical cell scroll, hi-res, interlace or 8-bit frame buffers; S3's 69
spell effects added two VDP2 rules (the rotation screen's VRAM banks, sprite colour code 0), VDP2 exact on all 69; the
1x frame-buffer shadow (VDP1's two buffers as the CPU sees them: 1ST's frame-buffer copy works); 8x about 40% faster
with the 1x gate exact on both backends; presentation locked to the display (no repeated refreshes at 60 Hz), the
pipelines ready before the window shows, compressed screenshots.

M2 (26 Nov 2026, `Work/sf3pc/m2_report.md`, `PC_NATIVE.md` §13; P4's exit): S3's first battle plays to its end from
power-on, headless and in the window (lost to A taps, won AI vs AI); 31 battles AI vs AI (the opening's and 30 from
the player's S3 chapter saves) run to their end or 40,000 frames with no stop, crash or hang; a town walked from the
player's Destonia church save (a talk, the priest's menu, out into the port); a save written at a church after a
battle and continued with the saved logic, PC and Beetle equal into the church. Fixed on the way: residency after X007's
frame-buffer copy back, a 2,048-sector CD buffer (1ST's loader stalled on a full buffer). `tools/m2_runs.py` runs the
scripted runs for faults, hangs and logic splits against Beetle (its hang check self-tested); DSP-written textures
reach the GPU (GPU = CPU on 40 consecutive battle frames).

P5, the story run (26 Nov 2026, `Work/sf3pc/p5story_report.md`, `PC_NATIVE.md` §14): S3 plays on the PC from a new
game through every chapter, every story battle, the chapter changes (the game's own saves written at each) and the
ending's staff roll to Gabriel's room, headless, driven from the player's chapter saves by `tools/p5_story.py` (story
rules, room visits, AI battles with forced wins after 4,000 frames; `sf3pc64 --control`), with no stop or crash and
one hang: X1SINKO 147.5 after battle 24, a decompilation slip in the scene's particle spawner (game C; the stretch
after it ran from the player's next save). So P5's exit waits for that fix in SF3Sync (and the blacksmith's below);
the films, voices and effects are p5-media's part. A shop's sale and purchase, a church's promotion and save and a field
item use work. Walks are steered by the leader's place on both machines, so a town walk stays equal to Beetle past
every talk; three story stretches (chapters 2, 4 and 7 to their first battles) are equal to Beetle apart from
transient part-and-rejoin stretches. Found for the Saturn session: X1SINKO's spawner, X027's blacksmith called
without its message (seven scenes), X1BTL308's slot call into X012, X1BTL309's path with no cost map; BIOS-area reads
logged (`--low-log`). The nightly runs the runner's quick set (`--runs`, about 4 more minutes); the full set (51 runs)
is `--runs all`.

P5 media (26 Nov 2026, `Work/sf3pc/p5media_report.md`, `PC_NATIVE.md` §15; P5's films, voices and effects): S3's three
films (SEGALOGO, F33OP through X009; F33ED's seven clips through X049) play through the game's own players: the title
films decode the same pictures as Beetle in the same order, their sound sample for sample, each picture shown at the
same moment of the sound within a frame (95 %; at most 2.6 frames), picked pictures dot for dot equal to Beetle's, the
skip rules the Saturn's (the logo ignores Start, the opening ends on it), and in the window every frame of the opening
presented at 60 Hz with no underrun; the ending, reached in play from the player's last save (debug mode's instant
win, the debug menu's scene select for the last step), plays all seven clips with Beetle's lengths (within 7 frames)
and sound (0.18 dB per octave), then the epilogue. Voices (X039's stream): the sound test's clips sample for sample or
within a few samples of Beetle (the two 22,254 Hz clips 28-45 dB SER: the driver timing the owner kept), combat voices
and all seven epilogue clips found whole in play in the Voice group. Battle effects in play: 276 fires through the
battle's own debug action editor (every spell at each level, the attack's rolls, every special type) in a real
battle with no fault, every EFFECT.BIN block the game uses (66 of 69) shown, GPU = CPU at 1x on 704 combat-scene
snapshots; CPU = Beetle's VDP2 on all 280 of SF3Sync's effect captures (VDP1 on 263, the rest the known snapshot
timing plus two not traced); all 150 effect sounds in play within 0.18 dB of Beetle together (single effects within
the timer A difference). Mixer: a Films group (the movie library's sound RAM rings) and squared sliders, as decided.

Round 3 options (27 Nov 2026, `Work/sf3pc/opts3_report.md`, `PC_NATIVE.md` §15 and §17): the play default CPU budget is 4
(headless 1); a film stream's start is held 34 V-blanks in the CD model (the ending's clip gaps 71 against Beetle's 72
frames, the film against the credits 23 frames apart from first clip to last, 223 before; the title films as before);
quick enemy turns (`--quick-enemy-turns`, on in play, off headless and in the Base profile): an enemy's turn 54 to 43
V-blanks at budget 1, 47 to 35 at 4, AI vs AI against Beetle still the random drift only.
Tools: `--macro` (pad input waiting on the game's state, the same file on Beetle), `tools/p5_media`.

P5 close (26 Nov 2026, `Work/sf3pc/p5close_report.md`, `PC_NATIVE.md` §16): the two untraced effect captures (E06,
E25) are the snapshot's timing (a texture and Gouraud tables the game rewrote while VDP1 drew); the S2 JP field frame
one texel off was a VDP2 rule (no bank given to coefficients: one coefficient per line), now in the CPU reference and
the GPU, with GPU = CPU at 1x on every set on both backends; the window's two threads run raised, so a machine at
100 % CPU no longer costs it frames (normal priority: 2-1,637 missed per 3,600, with audio dropouts; raised: 0-11, no
dropouts); a fatal stop in the window writes a crash log and tells the player where it is.

P5's exit met (26 Nov 2026): with SF3Sync main 783032ea (the story run's slips fixed there: X1SINKO's particle
spawner, the blacksmith's message in 7 scenes, X026's deposit label in 15 HQs, X1BTL309, X1BTL328) the program builds
(664 units), the nightly passes, and chapter 6's stretch (`story_ch6`) plays through X1SINKO to its end (scene
119.13, battles 26-30) with no stop or hang; its only BIOS-area reads are X1BTL326's own (0x0C, 0x14, after a forced
win). So S3 plays from a new game to the staff roll's end on the PC. Still on a branch in SF3Sync: EFFECT block 66's
missing argument (request 20, O106; harmless on the PC).

P6, early (26 Nov 2026, `Work/sf3pc/p6early_report.md`, `PC_NATIVE.md` §18; P6 proper waits for the banks' layout):
the Definitive Standalone S1 and S2 images SF3Sync's builder makes run on the PC, built from the same SF3Sync commit
as the program. Such an image's 1ST and modules are compiled with its switches and laid out afresh, so the program is
built for the image (`m3/tools/image_units.py`, `m3/build.py --image`: each unit with the image's flags, at the image's
addresses, resident from the image's files). Both boot to their own title, start a new game and play their first
battle AI vs AI to its end with no fault; against Beetle on the same image they are equal from power-on through the
new game and the opening into the battle, where the AI's draws drift (the random state parted before: the M2 rule's
drift). S1's battle 1 is reached by a forced move (the story rules found no way to it). The images' sound: the native
driver built with their FIX_SND switches (27 Nov, `img-sound`). The installed folder (P7) takes the same seam: the
files' units, flags and layouts from the installer's record instead of an image's build.

P6, next (27 Nov 2026, `Work/sf3pc/p6next_report.md`, `PC_NATIVE.md` §18.1): the program is built from the image's
build record (SF3Sync's request 21: each file's stage flags, layout and map, the C's commit and SHA-1; the builder's
work folder only for older images), the HQ bestiary is a C unit (not reached in play yet), and the C comes from a
read-only export identified by
the record's decomp SHA-1. Rebuilt S1 and S2 images (06db4e78) reach their first battle and its end with no fault. The
Definitive Standalone PD (the Saturn nightly's image, a builder-format record) boots to Mode Select, takes an S3 save
into the Special Battles and plays Special Battle 1 AI vs AI to its end with no fault; against Beetle it is equal from
power-on into the battle, where the AI's draws drift. The player's original S1 and S2 saves continue on the images (the
unified save widens them) and play on to their next battle (S2 also from a battle save); against Beetle equal through
the load into the battle, then drift. Open: P6 proper (the banks' layout, the campaign select) waits on the Saturn
side; the PD has no builder template yet (the owner's call).

P6 proper (27 Nov 2026, `Work/sf3pc/p6banks_report.md`, `PC_NATIVE.md` §21, [INSTALL.md](INSTALL.md) "The banks"): with
the banks' layout settled (bank 0 S3, 1 S1, 2 S2, 3 the PD, a directory per bank), the installer's `banks` step runs the
bank tools (the builder's all-in-one, from the install's discs and the linked translation) and lays them out as the
install's files in their original layout, and the generic program runs them: the scenario layer is a unit of it (its
entry points and campaign block at PC addresses, the install's ids as variables), SCENARIO_BANKS and SPLIT_BATTLE are
runtime switches (BANK_BATTLES too since `bdata`, 28 Nov: SF3Sync's request 36), and residency follows the file each
load reads. From one install folder the program boots to the Campaign select; Scenario 3 plays its opening and battle
1, Scenario 1 its opening and battle 1 (by a forced move), Scenario 2 its opening and battle 1, each to the battle's
end with no fault; against Beetle on the builder's image of the same export, all three are equal from power-on through
the Campaign select into the battle, then the AI's draws drift. The owner's original S1, S2 and S3 saves continue from
their scenario's Continue. Open: the PD (not on the all-in-one, no Campaign select entry starts it: the owner's question),
the S1/S2 Bestiaries in play. (Done since: BANK_BATTLES at run time, and the banks step without the SH-2 compiler, the
builder's data-only build with the bundle's layout record: `bdata`, 28 Nov 2026, PC_NATIVE.md §21.)

P7, groundwork (27 Nov 2026, `Work/sf3pc/p7_report.md`, [INSTALL.md](INSTALL.md), `PC_NATIVE.md` §20; P7 proper
waits for the banks' layout): the installer's prototype (`tools/installer`, a CLI) identifies the player's discs by
SF3Sync's own header identification and by hash (`known_discs.json`: the owner's 11 images, each recognised as the same
dump), writes each linked disc's files into an install folder in their original layout with a layout file (system
sectors, audio tracks, the disc's LBAs), records every file's hash, the sources, the pipeline's commit and decomp SHA-1
and, per scenario, the builder record's seam (stage, layout, build per file; the program's units each file holds),
stops and resumes by hash, re-checks a folder (`verify --deep`: every sector against the image), and runs the shared
pipeline's preparation (the builder's own `workdisc.prepare`, the PD's port) into the folder. The program takes the
folder in place of a cue (`p0/src/cdfile.cpp`'s folder mode): S3 from the folder runs exactly as from the disc to the
attract loop (the same function-entry trace, logic, RAM and VDP state, counted cycles). Found: the S1 port stops on the
original US disc (SF3Sync's `charmap.possessive`; the translation's image ports), a request to the Saturn session.
Waiting on the banks' layout: the bank files and ids, the scenario layer as a unit of the generic program, the
campaign select. The embedded Python (python.org's embeddable package) is the owner's download to approve.

The SGL path, designed (27 Nov 2026, [SGL_PATH.md](SGL_PATH.md), `Work/sf3pc/sgl_report.md`): the hand-over is the
command stream 1ST's builders write for SGL's slave, read by the platform at each MINIT; a test capture
(`--sgl-capture`) traced every VDP1 command of 17 frames (a town, a battle map, two combat scenes with EFFECT blocks 48
and 32: 10,103 commands) to a stream entry except SGL's system clip and 1ST's backdrop, re-projected every polygon from
the capture within one dot (8,937 of 8,968 exactly), found type 4's order rule without exception, and costs about 22 us
a frame. Item 6 (request 30) gives the exact back end its own arithmetic; SG1-SG4 go ahead without it. SG1 and SG2
built (27 Nov, `Work/sf3pc/sg12_report.md`, SGL_PATH.md section 9): the stream tap and scene list, the exact back end
behind `[video] scene_list` (default off until the owner's answers); gate E0 equal on every drawing start of the quick
runs and of S1 and S2 image battles, the window's frames equal to the VDP1 path and GPU = CPU; 20-40 us a frame.

## Order

P1 first; P2, P3 and P1b alongside once the build and scheduler exist. P4 needs P2 and P3. P5 after P4, P6 after P5
and after the Saturn side settles the banks' layout (one bank or three). P8's runtime flags can start after P1; its
interface waits for P5 (foundations first). P7 after P6; P9 last.

The installer (P7) and the mod manager (P8) stay separate from the Saturn builder (DECISIONS.md, 26 Nov): one shared
pipeline and catalog; P8's runtime switches must cover every `#if OPT_X` site so one PC program carries every mod.

P8's status (26 Nov 2026, `PC_NATIVE.md` §19): the runtime switches are in. The build's transform makes 470 of the
534 switch conditionals follow the runtime flags (ifs, per-combination variants, merged macros, gated ORIG functions
and DATA_AT patches); 60 more are decided by compile-time switches or the builder's defines; 6 stay compile-time
(listed); SCENARIO_BANKS, BANK_BATTLES, SPLIT_BATTLE and CONFIG_PAGE stayed compile-time in the generic program then
(an image's link, or the Saturn's options page); since P6 and `bdata` only CONFIG_PAGE does. Defaults = today's program (the nightly passes, the same
trace and counted cycles); the Definitive template's switches at run time = compiled in (battle 1 AI vs AI and a
story stretch, logic equal). The class table (Live 63, On load 13, New game 50; 110 derived, for review). Not yet:
profiles, the catalog export, data and code mods, the save's mod record; a builder image needs its own program until
the installed folder keeps the original layout and the scenario layer is a unit of the generic program (P7).

## Risks and answers

- **SGL's slave dispatcher** (hand-written SH-2): runs from the player's 1ST.BIN in the interpreter; C for it stays
  with the Saturn project. The SGL path does not wait for it (SGL_PATH.md section 7): its scene list is built from
  the master's command stream, and the exact back end uses the interpreter's records until item 6's C replaces them.
- **VDP fidelity:** CPU reference first, snapshot replay on 1,700+ states, GPU equals CPU at 1x as a gate; if the
  exact GPU rasteriser runs long, CPU VDP1 with GPU composition ships first.
- **SCSP fidelity:** staged, checked per note and per song.
- **The IR pass reads clang's textual IR:** pinned toolchain; the 64-bit spike decides whether a real LLVM pass or
  wasm2c replaces it.
- **32-bit platforms narrowing on Linux:** Steam's runtime, Proton, and the 64-bit route.
- **A moving source:** nightly PC build from SF3Sync head, releases from the pinned commit.
- **Coordination:** PC changes in SF3Sync only as `PLATFORM_PC` lines in agreed windows; everything else here.
- **Distribution:** see [DISTRIBUTION.md](DISTRIBUTION.md); nothing is decided publicly before a release, and no
  assets ship.

## Parallel with the Saturn work

Independent: platform layer, scheduler, BIOS replacement, CD model and VFS, SH-2 interpreter, renderers and replay
tool (reading existing Beetle states), SCSP model, native driver build, PC funcdiff, the 64-bit spike, launcher shell.
Needs a coordinated slot in SF3Sync: the `PLATFORM_PC` sites. Waits on the Saturn side: banks' layout (P6), unified
save layout settling, newly added switches (picked up automatically). The PC uses its own scratch folders and runs,
not the Saturn queue.
