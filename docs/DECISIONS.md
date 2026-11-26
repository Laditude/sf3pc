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
determine?" (Open: the extension region's growth and a player setting are to be worked out.)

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
