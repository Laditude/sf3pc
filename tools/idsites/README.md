# idsites: where each game id lives and is used in the shared C

A static checker over SF3Sync's decompiled C (the Saturn session's request 19). Given an id kind, it lists every site
that stores, reads, writes or uses that id, so that widening an id on PC (docs/DECISIONS.md "Wider ids on PC": a
PC-only Extension switch in the shared C, 16-bit ids where the layout allows) is mechanical and complete.

    python -I tools/idsites/idsites.py kinds
    python -I tools/idsites/idsites.py scan   [--root EXPORT] [--out DIR] [--kinds items,spells,...] [--configs orig,on]
    python -I tools/idsites/idsites.py recall [--root EXPORT] [--out DIR] [--docs SF3SYNC_DOCS]

- `EXPORT`: a read-only copy of SF3Sync's tree (the folder holding `decomp/` and `scenes/`); default
  `Work/sf3pc/sf3sync_src/50aff43b` (or `SF3SYNC_EXPORT`). Nothing is written there.
- `DIR`: default `Work/sf3pc/idsites`. **The outputs quote the decompiled C: never commit them.**
- `--units`: the PC build's `units.json` (module bases and sizes); the S3 bases are built in (`kinds.MODULE_BASES`).
- `--docs`: SF3Sync's `docs/` at the export's commit, for `recall`'s second check (e.g.
  `git -C <SF3Sync> show <commit>:docs/wide_monster_ids_sites.csv`, read-only).
- A full `scan` takes a few minutes (two configurations, up to four rounds each): run it in the background.

Kinds: items, spells, classes, characters (with the battle-unit numbering, 0x80 up the enemies), battles, faces,
shops, monsters, specials (`kinds` prints them), and the three **derived keys** (below): combat_models, sprite_sheets,
portrait_slots (`--kinds derived` stands for the three).

## Derived keys

A derived key is not an id: it is computed from an id, or indexes a table keyed by one, so it has to widen or be
remapped when its source id widens. Each is a kind of its own: its sites, storage map and summary are written like any
other kind's, and its summary opens with a "Derived key" section naming the id kinds it derives from (links to their
summaries), how it is made, what limits it, and how many of its lines are also sites of the source kind.
`derived_summary.md` lists the keys with their source kind and counts.

| Key | Derives from | Where it comes from in the code |
|---|---|---|
| `combat_models` | characters (unit), classes (tier), monsters (type) | `x014_model_of_unit` (0x06098AC8; X044 0x0607CB18): a character's `unit x 16 + tier x 4 + slot`, a monster's `0x2000 \| x014_monster_model(type)` (pairs 0x0609CED0, else the type); then `x014_pack_of` / `x014_pack` (model / 16: the 12 B pack records at 0x0609AA00), `x014_pack_entry`, `x014_model_file` (a model from 0x2000 is file model - 0x1CAD), `x014_weapon_pose`, `x014_preload`; tables 0x0609AEAC, 0x0609AEFC, 0x0609AF64 are keyed by the model or the unit |
| `sprite_sheets` | characters, monsters | a character's sprite id is its own id: X007 0x0605C650, X022 0x06075EE0 and X008 0x0605B0F4 rows are found by it and X007 0x0605D840 is indexed by it; a monster's is `x005_monster_alias(type)` (0x06041824) and its sprite id 200 + sheet (tables 0x0605CCE0 / 0x0605CFE0); X005's directory (`x005_dir_entry`, 0x06042AF0: sprite ids 0-1023) takes the id |
| `portrait_slots` | characters | `x002_portrait` (0x0602B918): the face id `c + 60 x tier` (X022's face table 0x060765B0); `x017_face_file` / `x008_face_file` / `x025_face_file`: the FACE64 file `c / 20`; the offset `FACE_OFF[c x 4 + file x 256 + tier]` (X017 0x0608D8C8, copies X008 0x0605B374, X025 0x06079894); the FACE32 entry `4 c + tier` (X026 0x0607EDC0, X032 0x06097844); `x008_portrait_of` |

Each is seeded in `kinds.py` (`DERIVED` names its source kinds, how it is made, what it limits and the docs it comes from;
`FUNCS` seeds the functions that make it (`derived_ret`) or take it (`params`); `DERIVED_TABLES` the tables keyed by
or holding it) with its source in SF3Sync's docs (ENGINE_NOTES, REGISTRY_SITES, WIDE_MONSTER_IDS, DATA_TABLES,
EXTENSION_LIMITS). The scan follows the value like an id's: a call of a function that makes it, a use of the result
(`pass`, `compare`, `range`, `arith`, `index`, `mask`, `store`), a parameter that takes it; the `return` that makes it is a
site of its own ("returns the derived key, computed here"); and every access to a table in `DERIVED_TABLES`, or a
pointer set to its address, is an `index` or `read` site. The derived keys ride along the values without changing what
the id kinds report: their outputs are identical with and without them (checked by diffing a run on the same export).

Not resolved (listed, not guessed):

- The combat unit's `+70` (the model, s16) and `+68` (its unit): X014's model records are reached through unknown
  pointers, so the stores and reads of those fields are found only where the value flows through a seeded function.
- The HQ library's sprite rows (`sc_hq_sprites` 0x0606255C, 60 x 28, in the scene files) and X1KANSHO's: scene library
  data inside the overlay window, not seeded; the map objects' sprite key (`*(s16 *)(+88 -> +34)`) holding a sprite id
  is followed only where it reaches X005's directory or `x002_portrait`.
- Whether a monster model past 0xD2 or a model value in the X045 tables (`0x2000 + monster id or combat model`) is a
  model or a unit: the tables are listed in `data_formats.csv`, not read by the scan.
- The sprite portrait numbers 0x4000 + sprite id (`OPT_SPRITE_PORTRAITS`) are a further key derived from a sprite id:
  seen as `0x4000` constants in `portrait_slots`, not a kind of their own.
- The face id `c + 60 x tier` is also reported by the `faces` kind (the same value: the dialogue face table index);
  `portrait_slots` adds the FACE64 / FACE32 slot numbers made from the character.

## Outputs (per kind)

- `<kind>_sites.csv`: one row per source line: file, line, function, Saturn address (the function's `ORIG`/`HELPER`
  address or its `f_XXXXXXXX` name), site kind, what it does, confidence, access width, the location, disc, module,
  area (engine, scene, scene library, effect, header, sdk), the `#if OPT_` block it sits in, the configurations it was
  seen in, and the source line.
- `<kind>_storage.csv`: the storage map: every location holding the id: seeded from the docs (named in `kinds.py`)
  or found in the code (an id written there; a value from there reaching an id use; compared with an id), with the
  lines that read and write it.
- `<kind>_summary.md`: counts by module and site kind, the storage map, the text bases and codes, the disc data
  formats, the risky spots (masks, narrowing casts, wide accesses covering an id, byte stores, shared and packed
  meanings) and the open questions.
- `derived_summary.md` (when a derived key is scanned): each derived key with the id kind it derives from and its counts.
- `data_formats.csv`: the disc files and offsets that hold each kind (from the docs, plus C tables and module
  addresses the checker found).

Site kinds: `read`, `write`, `write (immediate)`, `store` (an id stored to a place not yet in the storage map), `cover`
(a wider access spanning an id field: copies, word reads), `compare`, `range` (a relational compare: tiers, counts),
`switch`, `mask`, `cast` (cut to 8 or 16 bits), `arith`, `index` (a table indexed by the id), `pass` (into a call,
with the callee and argument), `immediate` (a constant id: scene C), `return`, `text` (a message base, a message
argument), `flag` (a flag number made from the id), `macro` (a script macro whose parameter reaches an id parameter),
`signature` (a function, or a `CALLF` alias, declaring an id parameter or result 8 bits wide), `data` (C data placed
with `DATA_AT` inside an id's row or table). `cover` also marks whole-structure loops and block copies (`x002_copy`
of a record): code that moves the id bytes without naming them.

Confidence: **high** = a location from the docs reached through a known accessor or address, or a seeded function's
parameter; **medium** = followed through variables, parameters, returns or a location found in the code; **low** = a
pointer not traced to a record (an offset like `+0x78` on an unknown pointer), or storage learnt from a comparison.

## How it works

1. **Preprocessing** (`cfront.py`): each file is preprocessed for a configuration: `orig` (every `OPT_` switch at its
   `options.h` default: the Saturn reference build, the original C) and `on` (every `OPT_` switch at 1: the
   Extensions' paths). Macros are expanded on their line (line numbers stay the file's); a macro that only names a
   function (`CALLF(addr, ...)` or a cast constant) stays a name and resolves to its address.
2. **Parsing**: functions (with their `ORIG`/`HELPER` address), C data tables and globals; statements; expressions
   (casts, Ghidra's `*(type *)(p + off)` and `p[i]`, `CALLF` calls, calls through constants).
3. **Values**: each value carries the id kinds it holds and where it came from; each pointer the structure it
   points into (unit record, item row, spell row, game state, class row, start row, monster stats row ...), found
   from the getters (`x002_record`, `x002_item_row`, `x002_spell_row`, `x033_class_row`, the export stubs at
   module base + 12 x export, scene aliases), the absolute arrays (character records at 0x06033BE0 + 0xB0 id, ...)
   and the pointer words (the game state at `*0x0602A054`, X019's rows at `*0x060A0000`). Accesses are matched
   against the fields (`kinds.FIELDS`) by offset, width and index stride.
4. **Rounds**: facts learnt in one round feed the next, until nothing new is learnt (at most four rounds): a
   parameter that reaches an id use is an id parameter (callers' arguments are then sites, constants `immediate`);
   a function returning an id; a place an id is stored to; a pointer parameter's structure; a local that indexes an
   id table (loop counters: the `< 60` bounds). Facts are learnt only from solid sources (no chains of learnt facts),
   so a generic helper does not spread a kind.
5. **Merging**: the two configurations' sites are merged per line.

The seeds (`kinds.py`) name their source in SF3Sync's docs (EXTENSION_LIMITS, EXTENSIONS Part 2, DATA_TABLES' column
reference, SAVE_FORMAT, REGISTRY_SITES, WIDE_MONSTER_IDS, EXTENDED_SPECIALS, ENGINE_NOTES): offsets, addresses,
counts and names only, no game data.

## Recall test

`recall` checks the checker against the two widenings done by hand. The ground truth is what each switch changed in
the C: the lines using its registry header's accessor macros (those whose switch-off expansion is an expression of
their arguments), its `#else` / `#if !OPT_` branches (the original code it replaced), and its pure additions inside
functions (`#if OPT_` without an else, runtime `if (OPT_...)` lines, accessors that are a constant with the switch
off: function level). The checker runs with that Extension's switches off and every other `OPT_` switch on (the
accessors expand to the original expressions; the other switches' code is read), and a change counts as found when
the checker reports the kind on its line (one line either side) or, for a replaced block, on any of its lines. With
`--docs`, the doc CSVs are checked too: their changed rows, and all their C rows that are sites (function level, as
the CSVs' lines may have moved).

Kinds with an accessor header of their own (`--kinds`, default all five: monsters, specials, shops, spells, classes; the last two
since wide ids phases 7 and 9, `wide_spells.h` / `wide_classes.h`) take their ground truth from the header: its accessor macros
(`SPELL_UGET*`, `SPELL_UPUT`, `SPELL_XGET/XPUT`, `SPELL_ITEM`, `SPELL_ICON_OFS`; `CLS_REC/PUT/NAME`, the tier tests, `CLS_PROMO1`,
`CLS_ROW_*`, `CLS_START`, `CLS_TRY/UNDO`), the `WIDE_SEL(KIND, ...)` lines, and (`EXT[kind]['extra']`) the `spell_t` / `class_t` locals
that are not plain declarations and the `pc_spell_*` / `pc_cls_*` calls. Lines in `#ifdef PLATFORM_PC` blocks are not compiled in the
checker's configuration and are listed as not counted. These two kinds also write the other direction: the checker's sites by file,
on a converted line or left narrow (`recall.md`, `leftover_<kind>.csv`), to be held against the docs' "stays narrow" tables.

## Limits

- Flow is textual within a function (an assignment replaces a variable's facts; branches are not joined), and the
  rounds are context-insensitive (a parameter's kinds are the union over its callers).
- Struct member accesses (`->`) are not resolved (the original C has none; some hand-written Extension code does).
- Calls through tables of function pointers and through overlay stubs that two modules share (X012/X022 at
  0x06070000, ...) resolve by the alias name's module prefix, else to the first candidate.
- The binary (functions still in SH-2 code) is not read: the C only.

**Message arguments and the not-an-id list.** `msg_arg_set(value, type)` (X003 export 23, stub 0x06036914 = base + 12 x 23,
body 0x060397F8, or by name `x003_msg_arg_set`) makes its value a site of the kind its constant type names: 1 characters
(also monsters when the constant is above 59), 2 items, 3 classes, 4 spells, 7 specials; types 5, 6, 8 are not ids.
`kinds.NOT_ID_ADDRS` lists addresses that hold no id of any kind (nothing is learnt and no store site listed):
0x06023B04, the message counter (a message number, not an item id).
