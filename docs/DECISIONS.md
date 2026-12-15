# Decisions

The project owner's answers, verbatim, from the first question round (25 Nov 2026). "Recommended" refers to the
planning documents' recommendation for that question: M2 now with an early 64-bit spike; GPU-first renderer with a CPU
reference; nominal frame rate; PC-side runtime flags for switches; SH-2 code mods; and so on, as written up in
[ARCHITECTURE.md](ARCHITECTURE.md), [PLAN.md](PLAN.md) and [MOD_SYSTEM.md](MOD_SYSTEM.md).

## 25 Nov 2026

**Q1, memory and 64-bit.** "Is there any problem aiming for 64-bit first, beyond possibly taking a bit more time? It
would presumably be better for most windows 11 machines? Can this be attempted to gauge progress and determine where
v1 should fall in priority?"
Result: a time-boxed 64-bit spike (P1b) gauges it; v1 stays on the proven 32-bit route meanwhile.

**Q2, Godot.** "Yes, SDL3 runtime native, Godot coversion/rework later."

**Q3, SGL's slave dispatcher.** "Agreed with recommendation for now, that would be left with the main decomp project."

**Q4, renderer order.** "Go with recommended option."

**Q5, slowdown.** "Run the game at nominal frame rate. Default 30, 60 and 120 optional, assuming the walk speeds and
gameplay experience will be the same."

**Q6, AI reads of unwritten stack.** "Go with recommended option, one of the principles of the Saturn/emulator version
is faithfulness, but the PC version doesn't have that level of expectation. Faithfulness at no cost is fine for the
base version, but I don't want to add extra labour to basically emulate the Saturn when we can focus on designing for
PC."

**Q7, switches at run time.** "Agreed, runtime flags."

**Q8, edits in sf3sync for PC.** "Yes."

**Q9, the P0 code.** "Move the spike here."

**Q10, Linux and Steam Deck.** "Prove in a short spike first, go with recommended, Proton as fallback."

**Q11, scenario order.** "All four together - for this, I'm envisioning approaching all the main scenarios as data
and content mods for the engine framework, so we can presumably be testing the s3 content first while other content
is made ready, unless doing all at once is more efficient."

**Q12, enhancement options.** "All sound good, but focus on the first 4 for v1."

**Q13, films.** "Recommended for now"

**Q14, sound effects DSP.** "Recommended for v1"

**Q15, first template.** "Definitive + Sync + Bugfixes enabled by default, and all QoL items that can be added to a
config and changed safely during runtime added. Presumably Unification type mods would be rolled into the installer
itself since we're using unified asset and data banks for PC (I assume?) The config menu would need to go through an
overhaul/redesign to accommodate them all without endless pages, can you go through some mockups based on
incorporating all viable, optional QoL items found in the mod csv? Base being 1 click away is good."

**Q16, code mods.** "Recommendation sounds good"

**Q17, the installer's tools.** "Go with recommended option."

**Q18, saves.** "Yes recommendation sounds good. Are we able to be more flexible with missing mods, as we'd have a
library of characters and items etc, and if a mod is missing that unit/item simply wouldn't be there rather than
turning into something else or breaking the game? Or am I wrong? EIther way, I was hoping mod dependency for saves
would be more flexible on PC, but implement whatever safeguards we need to to prevent anything that alters game state
or breaks it, but not simply removing something. I don't want to lock players out of continuing experiences if
they're at least warned what mods are missing for the save they're trying to load and given the option to enable
them once downloaded."

**Q19, PC-only memory.** "Are we able to extend it further reliably/safely, or provide options for the user to
determine?" (Settled in round 2 below: no player setting.)

**Q20, pushing SF3PC.** "Sure, as they're written. I've made it private for now, I might open it when we approach
open beta"

**Q21, when to start.** "If any groundwork can be done before the current saturn foundations are done, focus on that.
If you need them, then wait for P1 start until they're ready."

**Q22, distribution.** "I assumed it would just be a binary installer that had all the necessary tooling to create an
installed version of SF3 based on the images provided, but it appears model B presents a new point of failure and
potential issues, so we would do A/C right?"

**Notes (no question).** "Are we not able to approach tables as unlimited from the start for PC? Or is this covered
in point 12 of the architecture proposal?" (Answer in ARCHITECTURE.md: tables are not bound by the Saturn's disc, RAM
or cartridge budgets on PC; the engine's own id limits remain until raised in the shared C.)
"Can we do both A and C? Note, I've made the SF3PC github private" (Yes: see [DISTRIBUTION.md](DISTRIBUTION.md).)

## Earlier scope (25 Nov 2026, from the planning documents)

Windows first, Linux and Steam Deck ideal, macOS last. v1 is S1, S2, S3 and the PD on S3's engine. Faithful graphics
by default with standard enhancement options; a modern renderer is high priority; upscaling is useful. No PC limits.
One source of truth: the game C stays in the SF3Sync repository. AI drift is acceptable; any other unexpected
behaviour is out of parity.

## 64-bit for v1 (25 Nov 2026, after the spike)

The owner asked: "Is there any problem aiming for 64-bit first, beyond possibly taking a bit more time? It would
presumably be better for most windows 11 machines? Can this be attempted to gauge progress and determine where v1 should
fall in priority?" The spike (route (a), branch m3-spike 01e30fd, merged to main) reached P0's first frame with the
same checks and speed, at about a day's extra cost for the whole game. So v1 is 64-bit (M3); the 32-bit build (M2)
stays as a cross-check through P1. The Linux i386 spike is dropped (M3 needs no fixed mappings).

## Development choices (26 Nov 2026)

Choices made in development under the owner's principle for the PC version (Q6: "Faithfulness at no cost is fine
for the base version, but I don't want to add extra labour to basically emulate the Saturn"). Recorded here so they
can be reviewed; not owner decisions.

**The boot's random seed.** X002's new-game data rolls the start-up's character stats with SGL's random number,
which the frame synch steps once a game frame, so the stats follow the boot's length. On the Saturn that length
depends on the CD drive (seeks, 2x reads, a drive's own timing); the PC's CD answers at once, so its rolls start from
another seed than the emulator's (P1: 102 draws apart; `PC_NATIVE.md` section 11).
- Play accepts it (P1 report, option (a)): the PC's boot is shorter and its seed differs, as boots on different
  Saturn drives do. No CD timing model is built to match an emulator's boot (option (b), not taken).
- Tests can take the emulator's seed (option (c)), for lockstep from power-on only: `sf3pc64 --rng-seed SEED[@ADDR]`
  writes SGL's random state at the first entry of the function that starts the rolls (default 0x0602BBB4, X002's
  new-game data), stepped by the draws the PC made since its own last frame end, so its rolls start from the
  emulator's numbers whatever the two boots' lengths. `p0/tools/lockstep_pc.py beetle` records the emulator's seed
  (OUT.logic.seed); `lockstep_pc.py pc ... --seed-from OUT.logic.seed` passes it.

**The CD buffer** (M2, `Work/sf3pc/m2_report.md`). 1ST's CD loader stalls for good when the CD block's 200-sector
buffer is full of read-ahead (the original game's own stall, the decomp's `OPT_FIX_CD_STALL`); the Saturn's slow drive
keeps read-ahead small, the PC's reads at once. The CD block takes 2,048 sectors while reads are instant: loads stay
instant and nothing on screen changes. Not taken: the Saturn's 2x drive with 200 sectors (Saturn load times), or
instant reads with 200 sectors and the stall fix on (a half-second pause whenever it triggers). `--cd-speed N` and
`--cd-buffer N` give Saturn-like timing for parity runs.

**Capacity extensions as flags** (P8 runtime switches, `Work/sf3pc/rtswitch_report.md`). "Always on" (Q7's
architecture) is kept for players by the install and its profiles turning them on; in the program they are runtime
flags that default off, so the original-disc path (tests, parity runs, the nightly) stays the original game's
(fixing them on at compile time would change it: the unified save format, the wide-id record writes).

**CONFIG_PAGE stays compile-time off on PC** (the Saturn's options page builds its table from the switch list at
compile time); the PC's own options menu sets the same flags.
(12 Dec 2026) Its settings the PC keeps (Text Pause, Instant text, Auto Zoom, Auto Orientate Angle, Smart Target, Sky Tint, Tint Strength)
act through `CFG_V_*` of config_page.h, which read the `CFG_START_*` switches as they stand: the Escape menu changes them in play. Before,
the readers were compiled out with CONFIG_PAGE and the Config page's choices did nothing.

## 26 Nov 2026, round 2

The owner's answers, verbatim (the questions in `Work/sf3pc/answers_2.md`; "recommended" is the sheet's first option).

**Options menu categories** (the mockups' eight). "These are all fine for a base, we're still adding items so don't
worry about finalising display/order yet"

**Options menu concept** (A game look, scrolling; B mouse-first with search; C game look, two columns, a Quick
page). "B or C are my preference, though I'm leaning more towards B as the first concept and we can maybe use C."

**The Difficulty row.** "5 value list - 'Custom' difficulty preset being the 5th, all others being default." (As the
Saturn side's Difficulty Config: four presets, then Custom, Standard as the base with the page's modifier rows.)

**Rule items in the menu** (Battle > Rules). "Yes, sounds good"

**Base and the PC rows** (display, mixer, controls). "Leave those alone, they can be edited by the user."

**PC rows** (mixer sliders, Window Mode, VSync, Mouse Control, Button Prompts). "Yes"

**Saves with missing mods** (Q18's rule: mod-qualified ids; missing mods listed with an offer to enable them; their
units and items dormant; a mod that changes story progress must be enabled before the save continues). "Agree"

**PC-only memory** (no player setting; each mod declares what it needs). "Agree, we only need the visual display for
the emulator/hardware mod manager"

**Sound driver timing** (timer A's rate, the key-on spacing; (a) keep the PC behaviour, (b) model the 68000's timing,
(c) a fixed timer A factor plus a small fixed gap between chip writes). "Let's stay with A for now, but plan for C in
V2"

**Volume sliders.** "Perceptual squared is good"

**Films' volume.** "Agree, FMV volume slider for films specifically"

**X012's null slot read** ((a) the Saturn's two values, 0x20 and 0x00; (b) a neutral value; (c) 0). "Go with A"

**Wider ids on PC** (26 Nov, in chat; recommended: each widening an Extension switch in the shared C, always on for
PC, 16-bit ids where the layout allows, a static checker listing every site touching an id; not a PC-only transform
of the C). "this is perfect, 10s of thousands is more than enough. If that can be done stably as a PC only extension,
that's ideal." So: the switches are PC-only (`PLATFORM_PC`), the Saturn builds unchanged; the C work is the main
session's.

**The caps** (26 Nov, in chat). The other ids at 16 bits: "Those limits for ID lengthening are all good, thanks -
the character limit is excessive though, I think we can tone that down, anywhere from 800 would be fine, 2000 would be
a ceiling, depends on breakpoints I guess". Offered 1,024 (10-bit ids, the friendship table stored sparsely on PC,
spare bits in the unit number) or 2,048: "Sounds good, 1024 is fine as character step limit for PC, go with your
recommendation."

**The builder and the PC installer** (26 Nov, in chat; recommended: one shared pipeline (disc identification, the
translation link, the port and bank tools) and one catalog, two front ends; the builder compiles mods into a Saturn or
emulator image, the PC installer prepares the install folder once and the PC's mod manager turns mods on at run time,
running any pipeline step a mod needs when it is turned on; presets carry over by catalog id; this needs P8's runtime
switches to cover every switch site). "Go with your recommendation, keep them separate"

## 26 Nov 2026, round 3

The owner's answers, verbatim (the questions in `Work/sf3pc/answers_3.md`).

**Endless waits: a PC fallback.** (Recommended: give-ups only where the code after the wait is shown safe, and a PC
escape hatch.) "If we know what causes the waits, for example it's only graphical and we know no flags can be
affected". So PC-only give-ups only for waits shown to be graphical only, with no flags or state affected; the escape
hatch (Return to Title, Load Last Save) goes to the options menu's review as a proposed PC row.

**The ending's film clips** ((a) the Saturn's start delay for film streams, films only). "Go with A)"

**CPU budget per frame** ((a) 4 in play, 1 in tests). "a)"

**The 3D path above the Saturn's video memory** ((a) design the SGL-level hand-over now; the main session's C for
SGL's slave dispatcher and polygon handlers). "I guess A for now, the quicker we can get to non-saturn restricted
architecture, the better. Taking incremental steps might be wasting time when that's the end goal, unless they're
necessary for learning."

**Quicker enemy turns** (an option dropping the AI's own one-frame pauses). "A) - should be default on. It shouldn't
be active in the Base version I guess, but the commitment to parity when it comes to frame timing should be
considered as it's acceptable to have deviations that would be explained by any pause in play/random inputs advancing
seed when it comes to the rng, just not actual issues that would affect the gameplay experience in any way that
wouldn't appear to be random chance to the player."

So, the parity rule for timing: a change in frame timing whose only effect is on the random draws (as a pause or a
different input would shift them) is acceptable; anything a player would notice as other than random chance is not.

**A disc the installer doesn't recognise.** "I'll supply any other discs I can find that are known, this isn't
priority for the moment as the commonly available ones are accounted for."

**All four discs in the install** ((a) keep them). "Make the install size as large as it needs to be for the best
performance and moddability, anything under 10GB should be trivial as long as it's within reason. A)"

## 27 Nov 2026, round 4 (the SGL-level path's enhanced mode)

The owner's answers, verbatim (`Work/sf3pc/answers_4.md`; the design in [SGL_PATH.md](SGL_PATH.md)).

**Draw order in enhanced 3D** ((a) the Saturn's painter's order by default, a depth buffer as an option). "a)"

**60 and 120 fps** ((a) interpolation, one game frame behind; extrapolation the alternative; the game's logic stays at
30). "I guess interpolation if it's the only viable way"

**Widescreen** ((a) true wide 3D (Hor+), the 2D centred at 4:3, per-scene rules for the VDP2 backgrounds). "A) sounds
good"

**HD texture packs** ((a) found by the texture's content: a hash of its pixels and palette). "A) sounds good"

Also: "don't worry about the graphics for now" (27 Nov): SG3 and later wait.

**The films' look** (27 Nov, in chat; offered: a better real-time scaler for the film picture now, or AI-upscaled
replacement films generated at install time from the player's disc). "Better scaler is good for now, we can leave any
upscaling to v3". So: a film scaler as a display option now; AI upscaling of the films in v3.

## 27 Nov 2026, round 5

**The installer window** ((a) a short wizard in the builder's style: the discs it recognised, the install location
with its size, optional save import, progress, play; for S3 now, extended when the banks are settled; installing makes
the install the default, with a "don't make this my default" tick; a save whose name clashes asks each time, default
keep; one install holds all scenarios). "Agreed with A, use the builder as a style/design guide."

**Translated discs as install sources** (27 Nov, in chat). Asked why the installer refused translated images ("this
seems unnecessary, what's the reasoning?"); offered (a) originals required with the translation linked, (b) translated
discs accepted on their own with every code unit running the program's own C (the patcher's code never runs; the text
from the translated files), (c) translated images as they are (the patcher's code running). "b)". So a player with only
the translated discs can install; the rule "nothing from the translation patcher beyond text and the required engine
changes" holds because no patched code runs.

## 27 Nov 2026, round 6

**The install folder** (offered %LOCALAPPDATA%\SF3PC, Program Files, or next to the installer). "Is there any issue with
it being portable? I don't to install it to my C drive for example, so having an install folder option would be
preferred." So: portable by default (the window suggests a folder next to the installer; any folder can be chosen),
and a portable install keeps everything in its folder (game data, settings, saves, crash logs, no pointer in
%APPDATA%); a per-user install under %LOCALAPPDATA% stays available as a choice.
*Done 27 Nov (branch `portable`): docs/INSTALL.md "Portable installs".*

**The folder picker.** The older Windows folder dialog is good enough for v1: "A)"

**The Premium Disc in the PC's Campaign select.** "Bearing in mind the PD is just bonus content, it's worked into the
Definitive Edition as Extras and Challenge Battles, but we still need a standalone...I guess it's still worth waiting
for the decomp to make the recipe while I finalise challenge battles. No point rushing the PD." So: the PC waits for
the main session's PD recipe; no PC-only entry.

## 28 Nov 2026, round 7

**The suggested install folder name** ((a) SF3PC-install, (b) SF3PC). "Default name "Shining Force III Definitive
Edition"" So the window suggests `Shining Force III Definitive Edition` next to the setup's folder.

**Shortcuts for a portable install** ((a) an optional desktop / Start menu shortcut tick box later, off by default).
"a)"

## 29 Nov 2026, scope (in chat)

**Priority.** "Avoiding redundant effort in regards to the decomp work is priority. I don't need any more builds at the
moment, I can test once more is developed on the main decomp, keep working towards v1 and confirm the scope/plan for
v2." So: no new installers for the owner until the decomp has moved on; the builder's checks are asked of the main
session (request 43), not re-implemented. "No worries about keeping saves from older PC versions."

**Scope.** "Wide ids in v1 if possible, scope otherwise confirmed."
- v1: S1, S2, S3 and the PD on S3's engine; Windows, then Linux and Steam Deck (spike, Proton as the fallback); the
  Definitive template with the Synchronology and bug fixes on by default (Q15); the installer; the mod manager, profiles
  and the options menu (concept B); wide ids if the main session's PLATFORM_PC switches land in time.
- v2: the SGL path's enhanced graphics (HD texture packs by content, enhanced 3D with painter's order by default,
  limits lifted, widescreen Hor+, 60/120 fps by interpolation); the sound driver's timing option (c); macOS;
  higher-precision Gouraud; options menu concept C if wanted; wide ids if they miss v1.
- v3: AI-upscaled films and replacement music; the Godot presentation or rework.

## 30 Nov 2026, round 8 (Linux / Steam Deck; Work/sf3pc/answers_8.md)

**Test hardware.** "I have nothing to test on, will ask for testers though". So the Linux and Steam Deck builds are
checked by testers the owner finds; locally only under WSL2, which is held for now (29 Nov: "Hold Linux for now, prepare
the portable parts").

**The Linux installer.** "a)": v1 on Linux / Steam Deck installs on Windows (or runs the Windows installer under Proton
with a typed folder path) and copies the portable folder; a native Linux installer comes after v1.

**The Linux release format.** "a)": a tar.gz with a launcher script, a portable folder as on Windows.

## 1 Dec 2026, round 9 (the sheet; archive sf3pc_questions_answers_9_archive.xlsx; Work/sf3pc/answers_9.md)

- **Where the PC's own game C lives (S1).** "Can you advise on what you think the best structure should be overall for our
  repo and various projects? I'll think over it." Advice was given and the row became round 10's S1 (below), which round
  13's S5 later replaced (three repositories, the PC building from a pinned commit of SF3 Decomp).
- **The PC's own data structures (S2).** The owner: "Ultimately we want everything replicated on PC only as a proof, once
  that proof is established we have freedom to test against the PC proof and allow the PC and Saturn both to specialise."
  Read as (a), in steps: the PC first replicates the Saturn as its proof; once that is proven, the PC's own recordings are
  the reference and both platforms specialise. No regular merging of the decomp's code until more mods are made and tested.
- **PC sizes (S3): "A) sounds good".** Fixed sizes in the PC build, at the largest useful size; no setting and nothing asked
  at install. A cap that changes what is seen or how the game plays is asked one by one.
- **The depot's and the deals' count of one item (P1): "B) 99, it doesn't affect game balancing in any way so it's
  fine."** On the PC the depot and the deals shop keep up to 99 of every item. (The question said the Saturn keeps at most
  15; the game's code keeps 9 of an ordinary item and 99 of an item with row flag 0x80: X026 `x026_depot_full`, X002
  `x002_count_set`.) Not built yet: it waited for where the PC's C lives (settled 3 Dec, round 13's S5). Planned as the
  first PC item after R6, under `PLATFORM_PC` in the shared C.
- **The polygon budget for new combat models (P2): "A) sounds good".** No fixed budget for PC-only models: any size the PC
  build holds, and the PC reports a model's polygon count when it loads it. A model meant for Saturn builds too is still
  checked against 512 by the Saturn builder.
- **How much of a field map the PC draws (P3): "A) but I can only see a tiny difference in lighting that is only
  noticable as a comparison imo. Any issues with 12 or even 16/any advantages, once the issue is fixed?"** 8 blocks for now,
  chosen again with widescreen. The lighting difference the owner saw is real: above 8 blocks the metal parts of battle
  models (helmets, armour) are drawn darker, a second fault beside the map patches drawn into the black bars.
- **Where a new class's data comes from (D1).** The owner asked whether this was a chance to restructure classes and
  promotions with conditional promotions; answered in round 10 (D1, D2).

## 1 Dec 2026, round 10 (the sheet; archive sf3pc_questions_answers_10_archive.xlsx; Work/sf3pc/answers_10.md)

- **The repositories overall (S1): "a), agreed - though use 'SF3PC-decomp' instead of '-game'."** Three repositories, the
  PC's game C in a new private SF3PC-decomp. Replaced on 3 Dec by round 13's S5 (no SF3PC-decomp; SF3 Decomp holds both
  platforms' C).
- **Where a new class's data comes from (D1): "A) sounds good", with the owner's sketch of a promotion schema.** Each mod
  that adds classes carries its own class data, loaded at start, so a mod can be switched on or off without installing
  again. The sketch: requirements of level and tier, of stats and of a held item (by parent mod and item id, in a given
  equipment slot, used up on promotion), the stat gains and the weapon types (a set or added), and a promotion screen that
  lists the paths when more than one is open. Refined in Work/sf3pc/promotions_proposal.md; its open choices were D3 and D4.
- **Promotions with conditions (D2): "I realise that you've anticipated here what I said in my previous answer. A) is
  good".** A table of promotion rules in the class data (PC only, after the proof): each rule names the class it starts
  from, the class it leads to and its conditions; when more than one fits, the church lists them and the player picks.
- **The enhanced 3D and HD packs (R1).** The owner saw only colour changes. They are the test packs' deliberate red and
  blue swap, and the enhanced 3D is all 3D, not combat scenes only; kept open (rounds 11-14).
- **Texture filtering and the 2D sprites (R2): "A)".** Texture filtering for 3D textures and backgrounds only; characters,
  text and windows stay sharp.
- **Textures on surfaces seen at a steep angle above 1x (R3): "A)".** Windows, the HUD and sprites pick the Saturn's
  texels; 3D surfaces (walls, floors) are sampled finely.
- **Mipmaps for HD packs at 1x (R4): "A)".** None for 1x packs: a same-size replacement draws exactly as the texture it
  replaces.

## 1 Dec 2026, round 11 (the sheet; archive sf3pc_questions_answers_11_archive.xlsx; Work/sf3pc/answers_11.md)

- **Promotions, where each fact lives (D3): "a) agreed, but I thought this was way already established? Can you check
  with the decomp agent on how data files overrides for modding were organised".** (a): three linked sheets, Classes,
  Character classes and Promotion rules, every reference a pair of parent and id; aligned with the mod data design the
  decomp had already set (overrides, the catalog, Template, Base, Reference tables, switches, Presets, Options).
- **The church list and paths not met yet (D4): "b)".** Only the paths whose conditions are met are listed: no greyed
  paths, no "shown before met" column.
- **The enhanced 3D and HD packs (R1).** "I can see differences but I don't understand which is which ... I need to be
  able to switch between individual images - side by sides aren't useful." Comparisons since are one labelled picture at
  a time, flipped between OFF and ON. Kept open (rounds 12-14).

## 2 Dec 2026, in chat (the PC's game-C base; the overnight graphics tour)

**The game C the PC builds from.** "b)": the PC keeps the 1 Dec export (SF3Sync 431d4a4f) plus only the ship-deck fix
(SF3Sync e1d069c0: the scene hooks read X006's moved block window; PC_NATIVE.md 24.5). A fresh copy of the decomp's code
comes later as its own step, once that code builds for the PC (the X007 signature, SF3Sync 767c8e55) and new test installs
exist (the scenario bank files' head grew from 76 to 84 bytes on 1 Dec, so installs made before must be rebuilt).

**The graphics tour's full run** (tools/gfxtour, GFXTOUR.md): "do it overnight, start after 2am".

## 3 Dec 2026, round 12 (the sheet; archive sf3pc_questions_answers_12_archive.xlsx)

**120 on a 60 Hz display (F3).** "A)": the options menu offers only the rates the display can show; a saved 120 runs as
60 on a 60 Hz display. 120 itself waits: "Just focus on 60FPS and if that's already done, we'll leave 120FPS for now."

**Widescreen (W1-W3), for when the game side supports a wide view.**
- W1 "A)": the corner boxes (HP boxes in combat, status boxes on the map) move out to the wide screen's corners; menus
  and text boxes stay centred at 4:3.
- W2 "A)": a scene whose background layer ends at the 4:3 edge shows at 4:3 with black side bars (nothing invented,
  nothing stretched).
- W3 "a) if that's the best and it's reliable": any width from 4:3 to 21:9, with 16:9 the shape reviewed scene by scene.
  The condition stands: a width that isn't reliable in review falls back to the nearest one that is.

**Data ids (D5).** "A)": a row that points at an entry its own mod adds names the mod's own name as the parent.

**How public SF3PC gets the private game code (S4).** "A), assuming this means people can still download and use the
installer with nothing but the discs on their PC." Owner builds take the game code through a private link; public
releases are the compiled program and the installer, and a player needs only their discs.

Still open: R1 (pictures as single files in one folder), F1 and F2 (the clips must be viewable without WebP), D6 (the
owner's question back), and the repository layout (being reviewed with the decomp session, 3 Dec).

## 3 Dec 2026, round 13 (the sheet; archive sf3pc_questions_answers_13_archive.xlsx)

**The enhanced 3D and the HD packs (R1)**, after the single-file pictures (Work/sf3pc/v2/r1_pictures): "1) whole - off
looks better, on looks worse 2) crop off looks better, on looks worse. All of these can be off, we don't need any of them
from what I can see. They don't need to be developed or included." So the HD packs, perspective-correct textures, 24-bit
colour and the enhanced look are neither developed further nor offered. Follow-up asked the same day (R1 follow-up 4): 60 fps
(SGL_PATH 9.18: needs `sgl_enhanced = 1`) and widescreen (3.6: an enhanced-mode feature) are built on the enhanced
drawing, so what they look like, or whether they stay, waits for that answer; nothing is removed until then.

**When a move is too big to smooth (F1).** "Let's go with A) for now": the limits stay (camera 500 units / 45 degrees,
sprite 64 dots, model 400 units / 150 degrees, zoom 1.25 times, background layer 128 dots).

**The game's own uneven pace (F2).** "A)": the game's own steps are kept at 60.

**Changing an entry another mod added (D6).** "A)": no parent column for a row's own id for now; mods' data files are
open and are edited in place. The column can be added later without breaking a mod.

**The repository layout (S5).** "A)": three repositories, agreed with the decomp session: SF3 Decomp (private; SF3Sync
renamed on GitHub only) with all the game C for both platforms (the PC's own C in its own files and behind PLATFORM_PC,
never built into the Saturn's images); SF3 Tools (public: the builder and the decomp tool); SF3PC (public: the engine and
the installer). The PC builds from a pinned commit of SF3 Decomp, moved only when the owner chooses, after the PC gates.
This replaces round 10's S1 (a) (a separate private SF3PC-decomp) and the Saturn sheet's SC6 (five repositories).

## 3 Dec 2026, round 14 (the sheet; archive sf3pc_questions_answers_14_archive.xlsx)

**What 60 fps and widescreen look like (R1 follow-up 4).** "I only saw the still comparison so I didn't know if there
were animation benefits - we might as well just include them then, especially if already built." Read as: round 13's drop
is undone. The enhanced drawing and the options built on it stay in as built, off by default as first offered (enhanced
3D, perspective-correct textures, 24-bit colour, the HD pack loader). 60 fps and widescreen use the enhanced drawing as it
is (follow-up 4's (b)), with no extra work to make it look like the Saturn's. Faults found in it are fixed, starting with
the PD Dark Kraken floor drawn as a checkerboard (GFXTOUR.md, the first full sweep). This reading was given to the owner
the same day.

**Pushing SF3PC after the combined checks (S6).** "A)": push as soon as every check passes, then remove the finished
worktrees; the owner gets the results afterwards.

**When to take a fresh copy of the game code (S7).** "A), assuming this approach isn't wasteful or unstable": right after
the S6 push, as its own step: a new copy (candidate SF3Sync ec706581), the full checks and the picture tour on it, new test
installs, then the owner is asked before the pin moves. Not wasteful: the checks are the ones every push runs, and the
copy's differences (the wide-ids fixes, the X007 fix) were already tested on the PC on 2 and 3 Dec. Not unstable: the
pinned copy only moves after the checks pass and the owner agrees, and the program refuses an install in the other bank
format instead of running it.

## 3 Dec 2026, round 15 (the sheet; archive sf3pc_questions_answers_15_archive.xlsx; answered in chat: "A) for both")

**Which copy of the game code the first pin takes (S8).** "A)": SF3 Decomp ec706581 plus only the fix for the scene
after S3 battle 23 (141.6, X1BTLAHL), which loops for ever on the PC since the wide-ids change: its class test reads the
PC's class tables, which never see the promotion (the Saturn is not affected). The fix comes as one commit on a branch
from ec706581. The two runs that hung and the quick checks run again on it, the reference runs are recorded, and then
the pin moves without another question (this answer is the OK). The decomp's later changes (faster combat loading,
Battle Skip, the S1-style Smart Target, Restored Friendships 3, the PD Special Battle backgrounds fix, battle-prep film
backgrounds, the PD's Cursed Siren and Dazzle Curse rules) come in the next move with their own checks.

*Correction (4 Dec 2026): the cause given above was wrong. X1BTLAHL's `f_0605F9E4` called `sc_whirl` with 4 arguments where
the original passes 6 (dy 0x140000, step 91). On the PC the last two came from leftover host stack, so the whirl's loops
never ended. The class tables were not involved. The fix (SF3 Decomp 0cdec33c, tag pc-pin-1) passes both under
`PLATFORM_PC`; Saturn builds are unchanged. The pin moved to it on 4 Dec 2026 (`decomp.lock`; checks in `PC_NATIVE.md`
§28).*

**Pushing SF3PC from now on (S9).** "A)": push after each merge once its checks pass; the owner gets the results
afterwards. This replaces asking before each push.

## 8 Dec 2026, in chat (the history's identity)

**Every commit under the project's identity.** The owner decided to rewrite the history to the Laditude identity while
the repository is private ("Rewrite it now"; confirmed for this repository: "Push, fix both"). The first commit
(22 Nov, the P0 spike) carried a personal identity, and GitHub's site was the committer of the "Initial commit"
(25 Nov). Both are now Laditude, and all 23 branches were force-pushed. Only the author and committer lines changed:
each commit keeps its files, dates, message and parents, but every hash is new. Hashes from before 8 Dec 2026 in these
docs and in reference files are the old ones; [HISTORY_MAP.txt](HISTORY_MAP.txt) gives each one's new hash.

**The languages stay as they are.** The owner asked whether the PC version should move away from C (Rust, for one) and
chose to keep what we have: "I'm happy to stick with what we have based on that reasoning". The game stays C: the same
source builds the Saturn patches (the SH-2 has no supported Rust compiler), every function's C is checked against the
original code, and the C works on Saturn memory by address, which Rust could only do in `unsafe` code. The platform
layer stays C++. Its language can be looked at again when the runtime becomes a library shared with Shining Wisdom.

## 9 Dec 2026, in chat (the second pin)

**The pin moves to SF3 Decomp 6697646e.** The owner chose decomp main 6697646e as the installer's base ("Decomp main
6697646e"), and after its candidate check and a test install of its setup moved the pin to it: "Yes, move the pin to
6697646e". The newer 3c8dc913 (1ST's cartridge boot call fixed in the game C) would have needed its own check first.
Checks and the reference: `PC_NATIVE.md` §28, "The second pin".

*Round 16 (the sheet; archive sf3pc_questions_answers_16_archive.xlsx).* Its one row, S10 (move the pin to 59179042),
had the answer "B),wait until some more items have been safely implemented by decomp" (5 Dec). The pin stayed until
the chat answer above, which replaces it.

## 9 Dec 2026, round 17 (the sheet's S11; archive sf3pc_questions_answers_17_archive.xlsx; answered in chat)

**The scene re-read skip on the PC (S11).** The owner: "A) I'm assuming is fine, but I don't actually recall adding a
re-read skip, since text can only be read in one direction (unless it's townsperson dialogue) in which case...I don't
know, just go with the most stable option for PC." The skip is not about text: it came from the 1 Dec load study ("load
times first", SF3 Decomp's SCENE_REREAD_SKIP, in the Definitive preset). On a field scene change the Saturn reads the
leader's field sprite sheet from the disc again (40-45 sectors, before the screen lights) though memory often still
holds it; the skip checks the memory and leaves the read out. The PC's reads complete at once, so there it saves
nothing. The most stable option is therefore (b): it stays off on the PC, with no change to the decomp's code (the
sheet's recommendation of (a) had missed that the PC's reads are instant). `m3/tools/rt_hand.json` names the block with
the reason, and with it every switch block the PC cannot follow is now either merged or hand-listed, so the build stops
on a new one instead of logging it (`PC_NATIVE.md` section 19).

## 9 Dec 2026, in development (the translation's layout values for every English-text scenario; for review)

**Every scenario whose text is English gets the English layout values.** The 19 menu constants the translation changes
(X003, X011, X017, X032) are the S3 engine's layout for the text it draws, and on the PC every scenario runs on S3's
engine modules. Until now each scenario's values came from its own disc only, so S1's US disc had none (its English text
was drawn with the Japanese layout values) and a translated S1 image gave only one. SF3 Decomp confirmed the rule: an
English-text scenario (a translated image, the Patches folder, or S1's US disc) takes the engine's English table (its own
image's values first, then the other translated images', then sites.json `english`, the project's own description of the
English layout); a Japanese-text scenario keeps the originals' values. The Saturn compiles one table per build; the PC's
choice by the active scenario keeps a mixed install right for both languages. Recorded as a fix, not asked: it changes no
gameplay, only where English text is placed in four menus (status pages, the unit info window, names, the save slot's
level). `INSTALL.md` "The translation's engine values".

## 9 Dec 2026, round 18 (the sheet; archive sf3pc_questions_answers_18_archive.xlsx; answered in chat)

The owner: "Agreed, with both, we can sort out what's in the menu later. Copy the builder mod page format exactly, just
instead of the option to Build we'd presumably have Launch."

**Where mods and profiles are chosen (M1).** "(a)": the setup window becomes the launcher. After the install it opens on
Play, with Profiles and Mods pages; starting the game directly uses the last profile, so the launcher is only needed to
change mods or profiles; a profile can be saved as a file to share. A profile is a named set (the template, the mods on,
their settings) with its own saves folder (round 1, Q18). The Mods page is the Saturn builder's mod page exactly, with
Launch in place of Build (one catalog, two front ends: 26 Nov, round 2).

**What the in-game options menu holds (M2).** "(a)" for now: only the items of 26 Nov (display, sound, controls,
Difficulty, Battle > Rules); every other mod is set per profile in the launcher. The menu's contents are to be settled
later.

## 9 Dec 2026, round 19: the launcher (the sheet; archive sf3pc_questions_answers_19_archive.xlsx)

The first launcher prototype is the builder's own Build tab with Launch in place of Build. These rows were about the parts
of the builder that mean nothing on the PC.

- **The Mods step's bars (L1): "A)".** The same bar row shows the PC's own limits: characters in the force (of 126),
  items, specials. The Code space row and the "Built for / Saves to" row are left out: the PC has no Saturn memory,
  disc or code-space limits and one target.
- **Mods whose data setup makes (L2): "B)".** Map animations, sprite fixes, Jane's Premium Disc data, the growth
  randomizer, effects from C: the launcher makes that data again for a profile that differs (some minutes, and disk
  space per such profile, shown before it starts). A later phase.
- **Discs on the Link step (L3): "a)".** Read-only, with one "Change in setup" button.
- **Step 5 (L4): "This seems redundant? Why not b)".** (b): no step 5; the wizard is Link, Mods, Review, Launch. The
  Launch step's game log already shows the game's messages and how it ended.
- **Rename characters (L5): "A)".** A later phase, renames per profile.
- **The Play and Profiles pages (L6): "A)".** As in the prototype's pictures, apart from layout fixes.

Development calls made with these (phase 1's own list): the Launch confirmation shows PC rows only; a new profile gets
its own saves folder; builder text is changed only where it is untrue on the PC; the films are always the original on the
PC (a note says so; "none" still works); the builder's other items stay as they are (Add Custom Mod, templates the
install lacks shown with the reason, the Developer Template tick, the voice language per profile, Stop in the game log);
starting sf3pc64.exe directly uses the last profile through sf3pc.ini (`[run] opts`, `[saves] folder`).

## 9 Dec 2026, round 20: the launcher (the sheet; archive sf3pc_questions_answers_20_archive.xlsx; Work/sf3pc/answers_20.md)

- **Switches that need a new game (L7): "A)".** The Mods page warns when a switch that takes full effect only from a new
  game (the program's "New game" class, 145 of the 221 switches then) differs from the profile's last launch, and names
  it. Built in launcher phase 5.

## 10 Dec 2026, round 22: the owner's notes after play (the sheet; archive sf3pc_questions_answers_22_archive.xlsx)

The owner's notes from a few minutes of play and the builder page (a list of 47 rows) were split between this project
and the decomp: the builder page, the catalog and the game C mods are the decomp's; the launcher's PC parts and the PC
program are this project's. The owner asked for every question from the notes on this sheet.

- **One app (A1): "A) - but Build and Install could just be rolled into one screen can't they? The Builder has the
  superior disc selection and interface, the installer just needs the discs and we can add a new preset toggle for
  PC/Saturn that (when PC is active) greys out the standalones and just shows the Defintiive and Enhanced presets, which
  would then serve as the Mod page + Config page presets."** The builder and the PC setup/launcher become one app, with
  install and build as one screen and a PC/Saturn toggle on the presets. This replaces the 1 Dec line that the builder
  and the PC installer stay apart. The shared page lives with the builder; this project keeps the PC parts. A mockup of
  the one screen comes before it is built.
- **Saturn images from the PC setup (A2): "B)".** The PC setup can build Saturn images too (a larger download: the
  Saturn compiler and its tools).
- **Items not built yet (U1): "A)".** Deprecated entries leave the catalog; items not built yet stay visible, greyed,
  tagged "In development", and can't be ticked.
- **The cut-off notes (N1).** Row 18 (enemy level-ups): "and they receive a sound effect 0x104/Jingle 05 - but a version
  with slightly more spacing between notes? Can you give me some samples with different instruments on the bank?" And:
  "Just on the Jingles - the 'Skip Combat Scene' mod shouldn't try to play the default level up sound if a level up
  occurs, it should just play 0x101/Jingle 02 at the same time the combat window display advances to the level up
  notification line." Row 35 (Enemy Movement Range): "Shouldn't be coloured blue/orange by default if the Colour Blind
  setting is turned off." All three are the decomp's.
- **Text font (T1): "B), are we able to make better use of texels for this?"** A smoother, higher-resolution SF3 font on
  the PC, and a restyled font on the Saturn at its own pixel size (the decomp's); drafts first.
- **Save and Load in the Esc menu (E1): "A), but can they be on the same list so players can't misplace a save (can
  distinguish them with icons as with the default behaviour, internal and cartridge (will come up with a new icon)".**
  The PC's whole-state saves (any moment, mid-battle too) and the game's own saves in one list, told apart by icons:
  internal, cartridge, and a new one for the PC's saves (the owner draws it).

## 10 Dec 2026, in chat with the decomp session (relayed whole; ~16:05)

- **One integrated package.** "For the builder/installer, we need this in one integrated package instead of hopping
  between two apps. They're basically displaying the same things (except the PC exclusive stuff), just in different
  orders/areas." The builder's own steps and tabs serve both platforms; choosing PC adds the PC's own parts on those
  pages (install, PC settings, Launch), instead of a separate set of PC screens after the first step. This refines round
  22's A1. The first step itself is the owner's spec of the same day: 'Select Template' in two headed sections, Saturn
  and PC (PC: Definitive and Enhanced), Next following the platform chosen.
- **The text font.** "For the font (PC) - b,c,d and f are all fine - b and d are preferences, any of them would be
  absolutely fine on Saturn. Traced and Penstrokes are a bit too soft for my liking but still perfectly acceptable. For
  the Saturn font, C looks good, we'll go with that." The PC's smooth font is (b) corner rules or (d) traced and
  grid-snapped (which one is on the sheet as FT1); the Saturn's is (c), traced (the decomp's). The drafts are made from
  the player's own discs, never shipped.

## 10 Dec 2026, rounds 23-25 (the sheet saved 16:31; archive sf3pc_questions_answers_26_archive.xlsx)

The rows D2-D18 were the decomp's (on this sheet at the owner's request) and went to the decomp whole; D1 is open.

- **The music when Tab is let go (F1): "A)".** The music carries on from where it was heard; at the game's next song
  change a 0.1 s crossfade hands back to the game's own sound (as built on branch ffaudio).
- **Jingles while Tab is held (F2): "A)".** Jingles are silent while Tab is held, like the effects, and the background
  music keeps going with no pause (to be built).
- **Reset on the title and the films (SR1): "Going to BIOS screen isn't default behaviour, it should go to the 'Press
  Start' menu."** There the reset goes to the Press Start title, as a released reset does, not a power-on restart.
- **Holding all four buttons (SR2): "Can we just have a block that the reset input doesn't work within 5 seconds of a
  load? Players usually tap the ABC buttons and hold down Start so this shouldn't present a problem, but a failsafe
  would be nice."** The reset input is ignored for 5 seconds after a load (proposed to the decomp for the shared game C,
  so both platforms have it).
- **Where Launch sits (OS1): "A), though Characters should not be a step, it should be a tab, neither should
  Randomizer be a step, again it should be a tab. These tabs should both be linked at the final stage as options before
  the build."** Read as: Launch only on the last step, in place of Build; Characters and Randomizer are tabs, linked
  from the last step. **Being checked (10 Dec, OS1R):** the options were listed with the recommended one first but
  lettered (b), so "A)" may have meant it (Launch on the last step and also beside Previous / Next on every step).
- **Enhanced (OS2): "A)". Misread, corrected 10 Dec.** The options were listed with the recommended one first but
  lettered (b), and "A)" was taken as (a) "Drop Enhanced". The owner, 10 Dec: "The enhanced edition card has
  disappeared, I don't recall asking for this." Enhanced stays: a mods preset on top of Definitive, the same in the
  Saturn and PC sections (the recommended option). From now on the sheet letters options A, B, C in the order shown,
  the recommended one first as A.
- **One Config page (OS3): "A), the only difference is where it occurs during the process - it's part of the builder
  for Saturn, and part of the Launcher for PC, so it wouldn't appear as part of the PC installer flow (unless we still
  have some mods that must be set at intstall time, in which case the step is required and they're to be shown)."**
- **The PC font (FT1): "Can we have default D) then".** Style (d), traced and grid-snapped, is the PC's default text
  font; the original stays a choice (whether (b) is offered too is FT2).

## 10 Dec 2026, rounds 26-28 (the sheet saved 16:50; archive sf3pc_questions_answers_28_archive.xlsx)

- **Battle music while Tab is held (F3): "A), as long as the transitions aren't jarring then players should be happy,
  as they would usually expect frameskip to corrupt sound."** While Tab is held the song heard keeps playing through the
  game's song switches; at the release, if the game has moved to another song, a smooth crossfade to it.
- **The discs on PC (IA1): "Why would they need to be read only if PC? I'm confused. The disc selection should work the
  same way regardless of PC or Saturn shouldn't it?"** The disc fields work the same on both; on PC, discs that differ
  from the install's make the Install tab offer Update and Launch read "Update and Launch".
- **Profiles (IA2): "A), we also need to be able to adjust profiles once loaded for non-required mods, ie mods that can
  be turned on/off without any issue in saves or gameplay."** A Profiles tab (and the profile's name in the header); a
  loaded profile's mods that are safe to switch change freely, the others keep the round 19 L7 warning.
- **A PC profile's mod choices (IA3): "A), the profiles for Saturn and PC should be handled differently (also you
  wouldn't be loading either of them at the same time, would you? Saturn profiles load in the build stage, PC profiles
  load in the launch stage?"** Each PC profile keeps its own choices, picked at Launch; the Saturn keeps the builder's
  one selection, set when building.
- **Update and Check (IA4): "A), will this also work as a fallback for if the translation is updated? They do that
  every few months."** The Install tab gets Update and Check files; Update also notices a newer translation and makes
  again what depends on it.
- **Next with a PC card (IA5): "A), and this would be with the updated, SF3 themed menu style from the mockup? Not seen
  an updated version yet. This should also use our upscaled font."** Next goes to the Install tab while nothing is
  installed, otherwise to Mods. The SF3-styled menu (the 25 Nov mockup) is being updated with font (d) for the owner.
- **The font list (FT2): "A)".** Text Font: Original, Smooth (style (d), the default) and Smooth pixel (style (b)); both
  smooth fonts are made at install from the player's discs.

## 10 Dec 2026, in chat (the third pin)

**The pin moves to SF3 Decomp 3ef8f4eb.** The owner, asked about the sea far from the camera in S2's flyover and inside
Saraband (the decomp's fix 2ea66ea8 is in 3ef8f4eb): "New pin if it passes". Its candidate check passed (cand3e): the
installer tests on both exports, three test installs, 61 of 61 main reference runs and 18 of 18 P6 runs identical to the
second pin's, the sea plane at the map's own height (S2 flyover -194 for +1459; the Saraband docks +64 for +684). The
setup-step switches take the decomp's new BUILD_DATA_SWITCHES beside BUILD_STEP_SWITCHES. Checks and the reference:
`PC_NATIVE.md` §28, "The third pin".

## 10 Dec 2026, round 29 and a correction (the sheet saved 21:59; archive sf3pc_questions_answers_29_archive.xlsx)

- **Where Launch sits, checked (OS1R): "A)".** Launch in place of Build on the last step, and also a small Launch button
  beside Previous / Next on every step (with PC chosen and the game installed). This replaces the reading of OS1 above.
- **Base on PC (ED1): "A)".** The PC section has the same three editions as the Saturn's: Base, Definitive, Enhanced.
  Until profiles make their own data (round 19, L2 (b)), playing Base and Definitive on one PC means installing again
  when switching, or two installs.
- **The in-game options menu (correcting M2, round 18).** The owner, on the decomp's sheet (RP1b): "what appears on the
  ingame menu should be limited for the Saturn and unlimited for the PC, and I thoguht this was established." It was:
  Q15 (25 Nov): "all QoL items that can be added to a config and changed safely during runtime added ... The config menu
  would need to go through an overhaul/redesign to accommodate them all", and A1 (round 22): "Ideally, a version of this
  menu should be usable during game." M2's "(a) for now" (only display, sound, controls, Difficulty, Battle > Rules) was
  read from "Agreed, with both, we can sort out what's in the menu later" and is withdrawn: **the PC's in-game options
  menu holds every option the program can change safely during play** (its switch classes Live and On load), in the
  Config page's concept B look; the Saturn's holds the options of the mods its build has.

## 10 Dec 2026, round 30 (the sheet saved 22:37; archive sf3pc_questions_answers_30_archive.xlsx)

- **The Japanese English font on the PC (FT3): "A)".** Two entries in the PC's Text Font list: Japanese English (its own
  pixels) and Japanese English Smooth (drawn smoothly at the screen's size, as Smooth is). Made at install from a linked
  Japanese disc, like the other fonts; without one it is not offered. Its look is the decomp's JF1 (below); the pictures
  were approved later on the lead's sheet (12 Dec, FT4).

## 10 Dec 2026, the decomp's sheet (relayed by the decomp session)

- **The reset guard is dropped (SR2 / SR2S).** The owner: "we don't need it on Saturn ... It would result in timing
  differences on the PC but tbh we don't even need it, we just need soft reset to work." RESET_LOAD_GUARD never reaches a
  pin (the decomp archived reset-guard-1); the PC does not turn it on and builds no guard of its own. SR2's earlier
  reading (the PC turns it on) is withdrawn.
- **The Menu section is retired as a pick section (RP1b "A", "it's redundant right?").** In-game rows follow the build: on
  the Saturn the original options always, plus each mod's row with its mod; on the PC every row safe during play (the
  classes rule of the round 29 correction). The feature-like Menu items (colour-blind colours, friendship counter, faster
  auto cursor, Walcuray be quiet, PD battle tints) move to QoL.
- **The Japanese English font (JF1 "A", JF2 "A").** Picture (c): the Japanese discs' Latin shapes on the English widths,
  the missing marks from the English font; on the Saturn a build-time choice too. The PC's entries are FT3 (this sheet).
- **Window colours per scenario (WC1 "A", WC2 "A").** Each scenario keeps its own window colour "for good unless changed
  in the standard config"; the owner: "each config for each scenario perspective will need to be specific to that
  scenario". In the Synchronology the colour follows the scenario. The PC keeps one value per scenario in its config.
- **Base's contents (BE3).** The Synchronology is in Base; Unification features are out of Base except what the Premium
  Disc needs; Elbesem's light is in Base.

## 11 Dec 2026, in chat (00:14)

- **Presets preselect, never force.** On the pcapp3 pictures: "The mockups look fine, but 'Mods' shouldn't disappear if
  Base is chosen, the page should still be there. The point of the presets is to preselect for people and signpost them,
  not obligate or force them." Base starts with no mods chosen and keeps its Mods step (the decomp's base-edition
  `skip_steps` goes); on the PC a Base profile may turn on any mod the program can set at launch.
- **P: quiet hours.** "The overnight limit doesn't start until 2am, I'm fine with lots of activity until then": disk-heavy
  P: work stops from 02:00 to 08:00.
- **The one app was not delivered (the owner, 00:3x).** The setup of 11 Dec (3ef8f4eb-458b6fa) opened SF3PC's own old
  setup window: "It's not showing the cards or anything I expect it to show, it should be displaying builder edition/disc
  selection. ... one unified installer/builder, one launcher, a separate editor suite (not yet developed), and I just
  have a PC setup exe and not what has apparently been being worked on all this time." Cause: the bundle's exe still
  starts installer/gui/server.py; nothing in the bundle starts the builder's server with pcapp attached; changing the
  front door was never planned (only the pin was).
- **The next pin: merge-r9 (approved).** "A) Yes, pin merge-r9": once the decomp's checks of merge-r9 pass, the PC's
  pin moves to it, and the setup built on it opens the unified app.
- **The launcher.** "Launcher can be part of the installer? ... Follow the original instruction." The original is
  round 18 M1 (a), "the setup window you install with becomes the launcher", and round 22 A1, one app: the unified
  builder/installer is also the launcher (after the install it opens ready to Launch the profile in use). The old SF3PC
  setup and launcher windows are retired. The editors stay a separate suite.

## 13 Dec 2026, the lead's sheet (SL1-SL7, Save and Load in the Escape menu)
- **SL1-SL4** (built in 7c1dba8): the answers of the lead's sheet, archived in Work\incoming\lead_questions_2026-12-12\answers_5.
- **SL5 / SL6: one save bank.** SL6 "A) - the goal is to have a unified save bank that's easily accessible to the player whichever
  menu they're loading from, regardless of how it's achieved." Built (merge of r4-sl6): each game save made on the PC gets a PC
  copy tied to that exact file and loads at once from the Load page; a game save without a usable copy (made elsewhere, before this
  version, after an update, or with another setup) loads by a restart the program drives itself (docs/SAVES.md).
- **SL7: the game's own lists stay as they are** (A): the Escape menu's Load page is the one full list; Continue on the title
  screen and the file menu show only the game's saves.

## 13-14 Dec 2026, the decomp's question sheet: the Synchronology's switch emblem (relayed by the lead)

- **EM10 (13 Dec, ~22:50).** "B), frames averaged lanczos 4x": the PC shows a 1280 x 896 emblem made at install from the
  player's film (each emblem's still frames averaged, enlarged 4x with Lanczos, no other filter); the Saturn keeps its
  320 x 224 picture. Built: [INSTALL.md](INSTALL.md) "The switch emblem's large pictures".
- **EM11 A (14 Dec).** The waterfall's retry switch (battle 10 lost, back to Scenario 1) shows the emblem too.
- **EM12 A (14 Dec).** The PC keeps its black wait after the emblem (about 1.1 s), so the next scene's song, which the PC's
  instant loads would start at once, doesn't cut the dong.
- **EM13 B (14 Dec).** On the PC the dong follows the Effects volume, not the Music slider (runtime/audio/sound.cpp
  emblem_watch). On the Saturn only Mute silences it (EM6 A); on the PC Master and Mute act on it as on every sound.

## 14 Dec 2026, in chat (relayed by the lead): the Premium Disc's other content after R5

- **The owner:** "Schedule the non-video, non-combat content of the PD for after R5". This refines 27 Nov 2026, round 6
  ("the PC waits for the main session's PD recipe; no PC-only entry"): the PD's content that is neither film nor combat
  (its menus, galleries, text, music and data) is scheduled for after release R5, as the first R6 item on the lead's
  NEXT_SETUP.md. Nothing of it is built before R5 is handed over.
- **The first step after R5 is read-only:** an inventory of that content, giving for each piece whether the Saturn's
  Definitive already carries it and what the PC install would need to take it. The lead splits the work after it.

## 15 Dec 2026, round 32 (relayed by the lead; Work/sf3pc/answers_32.md)

- **AC1, the Link step's sentence about the discs:** "A)": two sentences by the install's state. Before an install: "No game
  is installed yet. Setup installs it from your own discs; this list then shows them." After an install: the sentence as today.
- **AC2, the Escape menu's foot line:** "C)": two lines; for the rows whose name needs them, the whole name only, the sentence
  left out.

## 15 Dec 2026, round 33, the last on the PC sheet (the sheet; archive sf3pc_questions_answers_33_archive.xlsx; Work/sf3pc/answers_33.md)

- **One question file:** the owner: "A, one file for all questions between all agents, different sheets". PC questions go on
  the PC tab of the owner's one question file from now on.
- **CR1, the outside review's items:** "A), B as well if that's simply a cost of token usage." All the agreed items:
  - the comments (1, 2, 6d, 6e, 6f);
  - mem_add refusing an address range already in use (6c);
  - the test-only memory checks (6a, 6b);
  - the test-only --window-sync wait without a busy loop (3);
  - frontend.cpp split into smaller files with no behaviour difference (4), done when no release branch has open
    frontend.cpp changes.
- **P29, the flyover's missing grass:** "A)". The PC's map window is 16 x 16 blocks (pc_view_blocks 16) from the next setup.
- **W0, PC widescreen:** "A)". Next for the PC after R6. The view window (P29) goes with it.
- **P1b, the depot's 99:** "A)". Every edition except Base. Base keeps the original 9.
- **FR1, Frame Rate in Base:** "A), provided that Base can be changed with no issue to the 60fps."
  - Base starts at Frame Rate 30 with the Saturn's drawing. The other editions start at 60 with the enhanced 3D. The enhanced
    3D row says it is on while Frame Rate is above 30.
  - The condition: the launcher writes Base's starting value only while the key holds what the launcher wrote last (as quick
    enemy turns), and the Frame Rate row stays open in every edition. So a player who sets 60 in Base keeps it, drawn as in
    the other editions.
- **PD1:** "A)". The Special Battles come with the combat item.
- **PD2:** "A)". The movie select comes with the films item. Until then, its Mode Select panel is grey.
- **PD3:** "A), I thought PD was decompiled? I don't want to create extra work when we only really need the assets/scenes/
  battles and menu interactions as far as I'm aware". The PD reaches the PC through the Definitive's own Premium Disc recipe,
  and the Extras entry opens the PD's Mode Select. The PD's code is already C. The recipe that builds it from the owner's disc
  (assets, scenes, battles, menu interactions) is the main project's work.
- **IC1, the game window's icon:** "A)". The game window gets the app icon, the same picture as the launcher's, from the same
  files.
