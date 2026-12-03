# Graphics tour (tools/gfxtour)

A wide check for visual faults over many moments (S1, S2, S3, PD; battle maps, combat, towns, the S3 intro's ship,
menus): a reference program and the program under test are run over the same scene list and compared moment by moment,
as numbers (the VDP state, headless) and as window pictures. The fixed number checks (quick five, play three, GPU = CPU)
stay as they are; this set adds breadth.

## The key of a moment (gstate.py)
Two programs do not stay frame-aligned (load times, the CPU budget, the AI's waits, a changed game C), so a moment is not
a frame number. It is the game's own state:
- **segment** `SCENE#k/cN`: SCENE = game state +0x10/+0x12 (scene and entry); k = the how-many-th visit of that scene in
  the run; N = the combat scenes begun so far in this visit. A combat scene begins when X014's task 0x06089210 appears in
  1ST's frame-job table (0x06024340; `x014_scene` adds it first; it stays about 12 frames, so it marks the start only).
- **offset** = the program's frames since the segment began (1ST's game-frame counter reads 0 in these programs' control
  reports, so the frame clock is used).

The same segment and offset is the same moment on both programs while the game's course is the same (the scene list's
replays; AI-vs-AI runs with a fixed seed). Where the course parts, the new program never reaches some keys (listed as
UNREACHED) or a picture differs as a whole (WHOLE), and those are reported apart from the faults.

## Files
- `gen_scenes.py` writes `scenes.json`: runs and the frames of their pictures. Paths and frames only, no game data.
  Saves, pad scripts and replays are the owner's private files: `prep_saves.py` copies the save records and writes the
  pad scripts into the scratch folder; never commit them.
- `survey.py --exe P --label L --only ID [--align REF_LABEL] [--keep]`: one **headless** run (no window) through
  `--control` (tools/pc_host.py), one stop a frame. The reference side takes a VDP snapshot at each frame of the scene
  list and the two after it (`--burst 0,2,4`), and writes each one's key; the new side (`--align ref`) takes its
  snapshots where it reaches those keys. Each snapshot is summarised at once (vdpsum.py) and deleted (`--keep` keeps
  them). Out: `survey\L\ID\{timeline.csv, segments.json, keys.json, sums.json, shots.txt, missed.json, scene_rows.json}`.
  `shots.txt` = the frames where the program reached the moments (run.py takes its pictures there).
- `vdpsum.py`: a snapshot summarised: the VDP1 list (count by kind, kind/CMDPMOD groups, texture addresses) and per VDP2
  layer the set-up (on, shown (priority > 0), bitmap or cells, colour count, char and bitmap size, pattern name form,
  palette, colour RAM offset, map registers) with a hash of its picture data and of the colour RAM it reads.
- `structcmp.py REF_LABEL NEW_LABEL`: the structural check (below), from two surveys.
- `run.py --exe P --label L --set A|B|C|D [--only ID] [--burst 0,2,4] [--shots-from SURVEY_LABEL]`: window runs, pictures in
  `runs\L\SET\ID\shots\`, and the game-state log `logic.bin` of every run. Sets: A exact path, scale 2, filter off; B
  exact, scale 1; C enhanced 3D (`--sgl-enhanced 1 --sgl-persp 1 --scene-list 1`), scale 2; D C plus `--window-sync 1
  --frame-rate 60`. A program without a switch is not given it.
  `--install FOLDER` (run.py and survey.py): the install the S1/S2 runs start from (`{install}` in scenes.json; default
  `release_test\smoke_us`). Two programs of different versions need an install each (the bank guard refuses the other's).
- `compare.py REF_DIR NEW_DIR`: the pixel check (below), pictures paired by key.
- Timing on both kinds of run (`run.timing_args`), so a window run's frames are its survey's: the play defaults, as the
  owner sees the game: `--cpu-budget 4` (the window's default since 27 Nov; headless runs default to 1, where timing faults
  such as S1's speckled backdrop, a race, do not show: PC_NATIVE 29) on both sides; the RTC 2026-11-22 12:00 unless the
  run names one. One exception to the play defaults: `--quick-enemy-turns 0` where the program knows it (the window's
  default 1 skips the AI's own waits; a reference without the switch (the 26 Nov program) has none, and the AI's course
  would part from it; the switch draws nothing differently). A run may name `ref_cpu_budget` for the reference alone.
- Every run calls `bdata\gate.ps1` first; one game at a time.

## The structural check (structcmp.py, headless)
Per moment (a scene-list frame and its burst) the new program's snapshots against the reference's at the same keys:
- `V1COUNT` the VDP1 drawing commands changed by >= 40 and >= 15 %;
- `V1GROUP` a kind/CMDPMOD group with >= 16 commands lost (or gained) more than half;
- `V1TEX` textures used by >= 8 commands on one side and by fewer than 60 % of that on the other, together >= 16 commands
  (map blocks or a model's faces gone; a sprite's animation frame is one command);
- `V2SETUP` a layer's set-up changed (on, shown, bitmap/cells, colours, sizes, pattern name form, palette, colour RAM offset,
  colour RAM mode);
- `V2MAP` a shown layer's map registers changed;
- `V2COLOUR` a shown layer's colours changed while its picture data stayed the same (a palette fault, not another picture);
- `UNREACHED` the new program never reached the moment's keys.
A finding is flagged when it holds in at least 2 of the moment's 3 snapshots. `COURSE` (listed, not flagged): a combat
segment whose start has another battle action (X007's record 0x0605DC00) or turn index (game state +0x2A) on the new
program: the AI chose otherwise, so it is another combat and another picture.

## The pixel check (compare.py, window pictures)
Pictures paired by key (same segment, offsets within 3 frames). On a 320-wide copy in 8 x 8 blocks: a block differs when
its mean colour difference from the reference (each channel; the best of the 9 one-dot shifts) is >= 14 and >= 2 x the
reference's own change across its burst in that block (a film or a fast pan changes by itself). `REGION`: a connected
region of >= 6 such blocks that persists over at least 2 of the moment's pictures (blocks may move by one). Any colour
counts (the ship's missing deck shows the dark sea, not black; the deck against the sea is only 15-30 levels per block, so
28, the first value, missed it). `SPECKLE` (640-wide, 16 x 16 blocks): neighbouring-dot difference >= 22 and >= 2.5 x the
reference's neighbourhood, >= 12 blocks connected, persistent. `WHOLE`: more than half the blocks differ, listed apart.
With `--surveys REF_LABEL,NEW_LABEL` (the two programs' surveys) two more lists, not faults: `CONTENT` (a shown VDP2
bitmap layer holds other picture data at that key: another film frame or backdrop) and `COURSE` (as above).
`--pics DIR` writes one captioned picture per file (the new and its reference separately).
The window takes a picture at the first frame it presents at or after the asked one; in a still stretch (no new VDP1
list) that can be hundreds of frames later (the 26 Nov program: 21,004 asked, 23,788 taken), so such pictures stay
unpaired (24 of 145 in the S3 opening).

## The two known faults (2 Dec 2026, budget 4 on both sides)
| Fault | Programs | Structural check | Pixel check |
|---|---|---|---|
| S3 intro ship: the deck (X006 hook tables, export 7e59f50a) | ref Work\sf3pc\p7\build (26 Nov), new Work\sf3pc\v2\sg8clips\exe\base (3f69072) | flagged at all 27 moments of the ship scene 43.4 (11,250-29,000): V1TEX (textures 0x2B700 / 0x2B900, e.g. 49 -> 12 and 42 -> 12 commands at 11,750), V1COUNT where the drop is large (310 -> 230 at 11,750, 422 -> 341 at 28,000) | REGION at 19 of the ship's paired moments (11,500-29,000; 11 to 104 blocks, boxes on the dark sea where the deck is) |
| S1 battle 1: the speckled backdrop (CRAM palette 5 = X005's marker texture, a race at budget > 1) | ref Work\sf3pc\v2\speckle\build2 (3f69072 + the palette guard, as main 8a71524), new the same base | flagged at all 6 combat moments: V2COLOUR NBG0 (bitmap e7cf4c04 equal, palette 5 41bfc53d -> 01f2fe36) | REGION 197 blocks + SPECKLE 48 blocks at 32,900, the one combat moment with the backdrop on screen (the other five look at the ground) |

The 29 Nov program (Work\sf3pc\sync\build) cannot be the S1 reference at the play budget: it loses the same race
(palette 5 = 01f2fe36 in its combats at budget 4).

Other moments (false flags): S3 opening, structural: none (15 moments before the ship silent; battle 1's 11 moments
COURSE: SGL's random state already differs at battle 1's start, so every combat is another one). Pixel: none (the film's
3 moments CONTENT, battle 1's 8 COURSE). S1: none in either check (29 non-combat moments and the combats).
The deck-fixed build (`Work\sf3pc\v2\x006chk\build`, SF3PC main on export 431d4a4f + the X006 pointer fix) against the
same 26 Nov reference: 0 flagged moments in the S3 opening, the ship silent (structural; battle 1 COURSE as above).
SGL's random state of every later program parts from the 26 Nov program's at scene 1.1 (frame 6,405), so battle 1 is
another battle on them; a reference from 30 Nov (`Work\sf3pc\wide\crash512after\build`, the deck drawn: 375 VDP1
commands at 11,800) should keep battle 1 comparable, and is the wide-ids reference too.

## The first full sweep (3 Dec 2026, SF3PC main 10423d6 on export 431d4a4f + the X006 fix, budget 4)
References: S3 and S2 `Work\sf3pc\wide\crash512after\build` (30 Nov); S1 `Work\sf3pc\v2\speckle\build2` (guarded);
PD `Work\sf3pc\p6next\build_pd` (26 Nov, no enhanced switches). The 29 Nov program (`Work\sf3pc\sync\build`) cannot be
the S2 reference: on the current install its story takes another route (scenes 4.1, 39.1, 40.1, not 46, 47, 7), so all
41 moments came out UNREACHED.
- Both known faults gone: the S3 opening silent at 53 moments (pixels A and C: 0); S1 battle 1 silent at 35 moments.
- The palette-5 race (PC_NATIVE 29) was on S3 too: 189 V2COLOUR NBG0 + 4 RBG0 flags in 17 of the 18 S3 battle runs, every
  one the 30 Nov reference's palette 5 wrong (01f2fe36 or other values) and the new program's right; all 133 pixel flags
  of set A (REGION / SPECKLE / WHOLE) sit at those moments, and set C repeats them. The guard fixes it on S3 as on S1.
- PD set C only: REGION at 9 moments + SPECKLE at 6,300 (scene 4.4, the Dark Kraken map and combat, 5,700-15,000): the
  new program's enhanced path draws parts of the floor as a dithered checkerboard where the exact reference is solid;
  set A equal, no structural flag. Enhanced against exact (no enhanced PD reference exists); an enhanced-3D fault, open.
- Not run: the S1 and S2 window sets (their install was on P: during the 3 Dec P: hold).

## Size and time of the full sweep (measured 2 Dec, not run)
22 runs in scenes.json (S3: opening, town, 17 battles; S1, S2, PD). Frames per run (the last picture): opening 40,004,
town 11,504, battles 24,004 each, S1 35,004, S2 23,004, PD 15,004: 532,500 in all.
- Headless surveys (structural): a reference and a new survey per run, 44 runs. Measured: S3 opening 127-161 s (ref) and
  171-204 s (new: it runs on to 1.25 x the reference's last frame + 3,000 or the hang stop); S1 103-155 s (the 29 Nov
  program 490 s). About 250 frames a second: references ~36 min, new ~50 min, so ~1.5 h one at a time. Disk: sums.json
  only (the snapshots, 1.5 MB each, are deleted unless --keep; 159 kept = 240 MB). The reference surveys are made once
  per reference program and reused.
- Window runs (pixels): a reference run per run with the burst (once per reference program) and the new program per set
  (A, B, C, D) at the survey's frames: 22 x 5 = 110 runs. Measured at pacing 0: S3 opening 83-109 s, S1 85-90 s (about
  380 frames a second): ~23 min per program and set, ~2 h for ref A + new A, B, C, D (set D's --window-sync and 60
  frames a second not measured). Pictures: about 2,500 per program and set (3 per moment), ~0.2 MB each, ~0.5 GB per set.
- Comparing: structcmp under a second a run; compare.py about 1.2 s a picture (S1: 105 pictures in 2 min): ~50 min per set.
- So a quick sweep (surveys + window ref A and new A, C) is ~1.5 + 1.2 h of runs and ~1.7 h of comparing; the full one
  (sets A-D) ~1.5 + 2 h of runs and ~3.3 h of comparing, plus the gate's waits (one game at a time; on 2 Dec the waits
  were 0-15 min a run).

## Hook scenes (the wide-ids review, R3)
The 33 shipped scene files that draw X006's block window from their own hook (the review's A2; on the PC the window's
tables moved in export 7e59f50a and these hooks read the old places: the S3 ship's missing deck). For the wide-ids move
the reference is the build just before it, `Work\sf3pc\wide\crash512after\build\sf3pc64.exe` (export 78d7cdfc): at the
defaults (W 8, 80 objects, 512 polygons) the new program should draw exactly what it draws on the exact path, so the
structural check should be silent there (no V1 or V2 finding at any moment).
Rows and files: S3 from the S3 disc's scene table; S1 and S2 from the install's bank files (`_BANK1.BIN`, `_BANK2.BIN`:
BankFile rows, the file ids named through the bank's directory and layout.txt's UNIT lines). Frames are the m2 reference
recording's (431d4a4f, CPU budget 1); the tour runs at budget 4, so its frames differ (the survey's segments.json
names the frames on each program; scene_rows.json the scene table each run used).

| Scenario | File (scene row) | Tour run (scenes.json) | Route / note |
|---|---|---|---|
| S3 | X1HNSNOP (43) | s3_opening (the ship, 43.4); s3_s4_1 (43.5 after the win) | in the tour |
| S3 | X1BTL301 (4) | s3_opening (battle 1), s3_s4_1 | in the tour |
| S3 | X1BTL303 (6) | s3_s6_1 | in the tour |
| S3 | X1BTL313 (16) | s3_s16_1; s3_s15_1 (16.1 at 17,701) | in the tour |
| S3 | X1BTL319 (22) | s3_s22_1 | in the tour |
| S3 | X1BTL325 (28) | s3_s28_0 | in the tour |
| S3 | X1BORO (137) | s3_s15_1 (137.4 at 11,703; added); s3_s16_1 (137.5 at 23,268) | in the tour |
| S3 | X1BTLAHL (141) | s3_s23_1 (141.6 at 15,654; added) | in the tour |
| S3 | X1HNEND2 (47), X1D_SAN (50), X1IWAOKA (125) | none | only the story runs reach them (m2 story_ch1: 47.1 at 33,337, 50.4 at 38,085, 125.5 at 105,169; story_ch2: 50.2, 47.2), which p5_story drives by its rules, not a pad script: not runnable by run.py / survey.py |
| S3 | X1BTLA5 (148) | none | no existing route |
| S1 | X1BTL109 (14), X1BTL110 (15), X1BTL198 (36), X1GDI4-6 (109-111), X1HNSN00 (167) | none | not reached: the S1 routes (p6b_s1_battle1: 38-40, 6, 44; the battle saves 6, 12, 18, 26, 34; p6_s1_save: 44, 7, 54) pass none of them |
| S2 | X1BTL215 (21), 219 (25), 220 (26), 227 (33), 228 (34), X1MITI00 (123), X1HNSN00-02 (136, 139, 137), X1S_DECK (138), X1AT_BTL (185), X1TANK00 (186), X1CHIKA (188), X1HNEND (194) | none | not reached: the S2 routes (p6b_s2_battle1: 46, 47, 7 = X1BTL201, the ship battle; the battle saves 7, 17, 22, 28, 35; p6_s2_save: 8, 62) pass none of them |

S1 X1HRRAIL has the same code but no scene row uses it (A2). To cover the S1/S2 files, a save at or before one of them
is needed (S1: battles 9, 10 or the field scenes GDI4-6; S2: battles 15, 19, 20, 27, 28 or the ship scenes HNSN00-02) or a
story route; none exists in m2_runs.json today.

## Rerun on a new program
```
python gen_scenes.py > scenes.json                     (once)  ;  python prep_saves.py PROGRAM prep NAMES   (once)
python survey.py --exe REF.exe --label ref --only ID          (headless; the reference's keys)
python survey.py --exe NEW.exe --label new --align ref --only ID
python structcmp.py ref new
python run.py --exe REF.exe --label refb --set A --burst 0,2,4 --only ID
python run.py --exe NEW.exe --label newb --set A --shots-from new --only ID      (and C, B, D)
python compare.py runs\refb\A runs\newb\A --pics pics
```
