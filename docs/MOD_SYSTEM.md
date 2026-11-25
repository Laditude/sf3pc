# Mod system

Condensed from the proposal of 25 Nov 2026. Where the owner has decided, it says so; the rest is the working design.
Design choices that change gameplay are the owner's (a mod's values, defaults and tweaks are asked, not assumed).

## Levels

1. **Switch mods.** Behaviour compiled into the shared C behind `OPT_*` switches (fixes, quality of life, rules).
   On PC all switch code is compiled in and the switches are runtime flags (decided, Q7). Classes:

   | Class | Takes effect | Saved with the game |
   |---|---|---|
   | Live | At once, also mid-game | No |
   | On load | At boot or the next scene load | No |
   | New game | Fixed for a save from its new game | Yes |

   The class table is generated from the switch index and reviewed once; a new switch is New game until reviewed.
   Capacity extensions are always on.
2. **Data mods.** Tables, text, art, models, maps, music, sounds, voices, and PC-only HD textures, music streams,
   voice clips and films. Applied at run time through the virtual file system: whole-file replacement (converted
   from editable forms such as PNG, CSV, glTF once at enable time and cached), row patches for tables inside code
   files (table, row, field, value), message patches (bank, message id). Two mods editing different rows merge.
3. **Content mods.** New scenes, battles, towns, maps, campaigns, characters, with new ids in the file system and
   new banks at the campaign select. The engine's id limits stay until raised in the shared C.
4. **Code mods.** SH-2 code (recommended; decided, Q16): C compiled with the project's SH-2 toolchain, hooked by
   function address (`replace`, `before`, `after`), run by the SH-2 interpreter, so one binary serves the Saturn and
   the PC and the code cannot reach the host. PC-native plugins (DLL or shared object) are a separate tier with full
   trust, off by default and enabled per plugin with a warning. Source mods compiled on the player's machine only if
   a release ships a compiler.

Saturn catalog items need no per-mod conversion: switches are the same C, data files go through the file system,
templates carry over. Patcher-style byte patches of a Saturn image do not carry over, and the catalog has none.

## Format

A mod is a folder with `mod.json`: format 3, a superset of the Saturn builder's format 2, readable by both. New
fields: `platforms`, `version`, `content`, `code`, `files[].target`, new file categories (`hd_textures`,
`music_stream`, `voice_stream`, `video`), and a `pc` block (`save_affecting`, `safe_to_add`, `class`). Display text
lives in the project's wording workbook, not in the manifests. Saturn-only items show as unavailable on PC with the
reason; `platforms: ["pc"]` items are hidden from the Saturn builder.

## Load order and conflicts

Template, then the sections in the builder's order (Core, Gaiden, Sync, Characters, Packages, Mods, Tweaks), then the
player's order within a section; later wins. Declared `requires` and `conflicts` are offered as "Turn on" and "Turn
off". Detected conflicts are shown before play: one file replaced whole by two mods, one table row and field with
different values, one message id, one function hooked `replace` twice (hard), two values for one switch (later wins,
warned). `before` and `after` hooks on one function run in order.

## Saves

Each save container records the mods that shape it: runtime version, SF3Sync commit, profile name, and for each
save-affecting mod its id, version, a hash of its save-affecting content, and its New-game switch values.

**The owner's rule (Q18, 25 Nov):** do not lock players out of a continuing game. Warn which mods the save needs,
offer to enable them once downloaded, and keep the save loadable. A missing mod removes what it added: its unit or
item is simply absent, never turned into something else, and nothing that would change game state in a way that
breaks it is allowed. Safeguards go where a missing mod would break the game, not where content merely disappears.
How each case resolves (a missing character mid-roster, an item in the inventory, a changed rule) is to be worked
out per mod kind with the owner; until then the working default is:

| Situation | Behaviour |
|---|---|
| Same set, compatible versions | Loads |
| Save-affecting mod missing | Warn with the list and offer the save's profile or enabling the mods; the save stays loadable; additions of the missing mod are absent |
| Save-affecting mod added | Allowed where the mod says `safe_to_add`, else warned with the reason |
| Version changed | Loads if the mod declares the old version compatible or ships a migration |
| New-game switches differ | Offered under the save's own values for that session |
| Live or On-load switches differ | Loads (they belong to the profile) |

Export to a Saturn backup image works when every save-affecting mod is Saturn-capable; import from Saturn always
works.

## Default profile (decided: Q15)

**Definitive + Sync + bug fixes, with every quality-of-life item that can sit in a config and be changed safely at
run time switched in.** Base is one click away. Unification-type mods are done by the installer, since the PC uses
unified asset and data banks. The configuration menu needs a redesign to hold all the items without endless pages;
mockups from the mod catalog's viable optional QoL items are requested.

## The mod manager (the launcher)

First run: identify discs by hash, optional translation link (its text and required engine changes only), extract and
port with the project's tools through an embedded Python (resumable), pick the first profile. Every launch: profiles
(own saves folder by default), browse the catalog and the player's `mods/` folder, plan view (problems, conflicts,
save impact, engine limits shown while choosing), settings (graphics, audio, controls), controller-first UI. The
installer's tools are as recommended (Q17).

## Trust

Mod data is untrusted input: sizes and offsets are checked; a bad mod fails to load with a message. SH-2 code is
confined to the emulated memory and the engine's functions. Native plugins are listed in every save's record.
