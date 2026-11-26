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
shops, monsters, specials (`kinds` prints them).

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

## Limits

- Flow is textual within a function (an assignment replaces a variable's facts; branches are not joined), and the
  rounds are context-insensitive (a parameter's kinds are the union over its callers).
- Struct member accesses (`->`) are not resolved (the original C has none; some hand-written Extension code does).
- Calls through tables of function pointers and through overlay stubs that two modules share (X012/X022 at
  0x06070000, ...) resolve by the alias name's module prefix, else to the first candidate.
- The binary (functions still in SH-2 code) is not read: the C only.
