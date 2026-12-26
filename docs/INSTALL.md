# The installer

P7's groundwork (27 Nov 2026, branch `p7-groundwork`): the installer's prototype. Code: `tools/installer/` (Python, a
CLI; the window: "The window" below), the program's folder mode in `p0/src/cdfile.cpp`. Report:
`Work/sf3pc/p7_report.md`. Since P6 proper (27 Nov 2026, branch `p6-banks`, `Work/sf3pc/p6banks_report.md`) the
scenario banks too ("The banks" below): S1, S2 and S3 from one install folder through the Campaign select.

The installer and SF3Sync's builder stay separate front ends over one shared pipeline and catalog (DECISIONS.md, 26
Nov): the installer prepares the install folder once from the player's discs; the PC's mod manager turns mods on at
run time, and runs a pipeline step later when a mod needs data prepared. The pipeline is SF3Sync's own tools, read from
`SF3SYNC_ROOT` (a checkout or a read-only export) and never copied or edited here.

## Disc identification

Two layers (`tools/installer/discid.py`):

1. **The header**, by SF3Sync's own identification (`tools/builder/discs.py identify`, imported): the system area's
   product code, version and title give the slot (S1, S2, S3, PD), original or the SF3 Translation Project's image
   (product code SF3TRANS, the title naming the scenario, the translation's version), and the builder's verdict (ok,
   other-version, unknown). The installer takes a disc whose verdict is ok for the slot it is given for.
2. **The hashes:** the SHA-1 of every track file (track 1's is SF3Sync's `workdisc.disc_sha1`, the key the builder's
   from-disc folders are named by, so an install and a builder share it) and the **content SHA-1** (the system area
   and every file of the data track as `id name size sha1`: the same for a 2,352-byte image and a 2,048-byte one of the
   same disc). `tools/installer/known_discs.json` lists the dumps the project has seen; an image is recognised by its
   track 1 (the same dump) or by its content (another dump format of the same disc). The table holds hashes only.
   The **audio tracks** (26 Dec 2026): each AUDIO track of a `.cue` with the SHA-1 of its file (`discid.cue_audio`); a bare
   image (a Track 1 `.bin`, a cooked `.iso`) has none. The content SHA-1 is the data track's alone, so an original linked
   again with other audio tracks (its `.cue` after its Track 1 `.bin`) is the same disc with a change: its `files:<S>` step
   runs again, for S3 the banks with a new builder's image too (`sf3install.audio_changed`; a record from before has its
   audio tracks worked out from its path and tracks). The slot folder's own audio tracks count as well (the AUDIO lines of
   its `layout.txt`, `sf3install.folder_audio`): R9 run again with the `.cue` after the `.bin` redid nothing but recorded
   the `.cue` as the source, while the folder stayed the `.bin`'s.

The owner's discs (all recognised by the same dump):

| Id | Disc | Header | Files | Use |
|---|---|---|---|---|
| s1-us | Shining Force III (USA) | MK-81383 V1.001 | 1,192 | install (the project's S1) |
| s1-jp, s1-jp-reva | Scenario 1 (Japan), (Rev A) | GS-9175 V1.006, V2.005 | 1,332 | not used (the builder's rule: the US disc is the project's S1) |
| s2-jp | Scenario 2 (Japan) | GS-9188 V1.003 | 1,278 | not used (other version) |
| s2-jp-reva | Scenario 2 (Japan) (Rev A) | GS-9188 V2.000 | 1,278 | install |
| s3-jp | Scenario 3 (Japan) | GS-9203 V1.001 | 1,184 | install |
| pd-jp | Premium Disc (Japan) | 6106979 V1.000 | 818 | install |
| s1-t25.1 ... pd-t25.1 | the translation's images (V25.1), the four the builder links | SF3TRANS V25.1 | as the originals | translation |

The translation's images are one file holding both tracks (the data track, then a 300-sector audio track 2) and are laid
out afresh (other sectors than the originals). The
translation's patch folder (`--translation`, the Patches folder) is identified by SF3Sync's `discs.patch_folder` and
recorded by item (each item's files hashed).

**The Patches folder for the pipeline (9 Dec 2026, branch `patchenv`).** The owner's way to English text with original
discs: the shared pipeline applies the translation's own items (its text and artwork: whole files and DFR byte edits, old
bytes checked) to the original disc and uses the result where it takes a translated image today (SF3 Decomp phase tpf1,
branch translation-from-patches; not merged yet, so an export up to it ignores the folder). The installer passes the
install's identified folder (state ok) as SF3Sync's `SF3_PATCH_FOLDER` to the pipeline:ports step (in its own process) and
to the builder's runs (`banks.builder_env` copies the environment), and drops a variable already set when the install has
none (`patch_folder_env`). The ports and banks steps' inputs (`step_sig`) name the folder's items only when one is linked,
so an install without one redoes nothing.

**An original with the Patches folder (9 Dec 2026, branch `tpfhook`; SF3 Decomp 57a91905, its `docs/TRANSLATION_CHANGES.md`
section 6).** With a pipeline that has `tools/disc/patch_view.py`, the original discs and the Patches folder give an English
install; no translated image is needed.
- **Which scenarios.** After `identify` the installer plans (`plan_patch_text`): a scenario whose disc is an original (no
  translated image given or `--linked` for it) and that the folder has patches for (`patch_view.sig_for`, the fingerprint of
  the patch files that apply to that disc: '' for none, e.g. a disc of another version) takes its text from the folder
  (`rec["patch_text"]`, {slot: fingerprint}). A translated image, given or linked, always wins for its scenario.
- **The pipeline's steps** (ports, pd, banks, preflight) need nothing but the variables: SF3Sync's `x5lib` maps an original
  given in `SF3_DISCS` to its English files itself when `SF3_PATCH_FOLDER` is set. `patch_folder_env` also sets
  `SF3_VIEW_DIR` = `FOLDER/pipeline/views`, where the pipeline keeps those files (`patch_view.view_for`, 0.2-0.5 GB per disc;
  never the pipeline's own default), and `SF3_NO_DEV_DISCS=1` in the installer's process too, so an install with no folder
  takes none (not a settings' or developer's default folder the pipeline would find beside a checkout). The pd step sets them
  as well (it used to rely on the ports step having run in the same process).
- **S3 with no pipeline step** (the S3-alone install, `rec["take_folder"]`): the `files:S3` step makes the English files with
  `patch_view.make_folder(original, patches, 'S3', out)` into `FOLDER/pipeline/english/S3` (an installed disc folder: the files,
  `_disc/system.bin`, `layout.txt`, `patched.txt`) and reads it where `step_files_linked` reads a linked image: the text
  (X5*.BIN) and art (*.CHR) and the disc layout from the made folder, the boot code (IP.BIN), the code files a unit stands for
  and the audio track from the original. The made folder is made once: `pipeline/english/S3.json` records what it was made from
  (the original's content SHA-1, the fingerprint, the maker's SHA-1: `patch_view.py` and `iso.py`); it is made again only when
  one of those changes or a file of it is gone. A maker error (an edit whose old bytes are not the disc's: another disc version)
  stops the install naming the file. A pipeline from before `patch_view` stops the step with the reason (`NO_MAKER`: use a
  newer pipeline, or link the translated image) instead of installing the Japanese text unasked.
- **Record.** `scenarios.S3.folder_text` (as `linked_text`, with `made`, `patches`, `patches_sig`, `maker` in place of the image);
  each taken file `source: patches`. The `files:S3` step's inputs: the original's content SHA-1, `patches S3` (the fingerprint),
  `english maker`, the unit table's. `pipeline/english/` and `pipeline/views/` are work folders: not in the record's files
  (`WORK_DIRS`, as `pipeline/tmp/`); a made folder no longer planned is removed. `verify --deep` says there is no image to read
  such a scenario back against (each file is still checked by hash).
- **trv.** A scenario whose text comes from the folder takes the pipeline's own English layout values (sites.json `english`:
  `transl_values.extract({}, {}, patch=True)`, as SF3Sync's builder does for a folder-linked translation; no image is read);
  the step's inputs gain `patch folder <S>` only for such scenarios.
- **Text only.** The English Artwork items (loading, title and menu pictures) are not applied by the pipeline yet (the
  project's translated images hold the originals' artwork too; an open owner question on the decomp's side), so the folder
  gives the same files as the translated images, the art those images hold included.

## An original with the translation linked, no pipeline (27 Nov 2026, branch `s3text`)

`--disc S3=ORIGINAL --linked S3=TRANSLATION` without `--pipeline` installs the English game: for a scenario with a linked
translation image and no pipeline step for it (a pipeline run puts the text into the banks itself), the `files` step
(`step_files_linked`, `rec["take_linked"]`) takes the scenario's text and art from the linked image. The owner's rule:
the translation is a linked input (its text, and the engine changes the text needs, which come through the `trv` step),
never the patcher's code.

- **Which files, by content.** Each file is read from both images and compared. A differing file is classified:
  *code* (a file a unit of `units_table.json` stands for: X003, X011, X017, X032 in S3; for S1 and S2, whose folders the
  program never runs, the engine modules X0nn.BIN) stays the original's, so the program's own C runs it with no UNIT row;
  *text* (X5*.BIN, 75 in S3) and *art* (*.CHR, 110 in S3) are taken from the linked image; **any other differing file stops
  the install** with its name (not guessed). A file name in one image and not the other stops it too.
- **Layout.** The translation image lays its files out afresh (803 sectors fewer, other places and sizes), so the disc
  layout is the linked image's: the volume descriptor and directory (system sectors 16 on), the files' places, the data
  track's length (layout version 2: `FILE` rows, no `UNIT` rows). **Kept from the original:** the boot code (IP.BIN, system
  sectors 0-15: the translation's has its own region patch, code) and the audio track (the original's track 2 is audio, the
  translation's is a 300-sector filler), placed after the linked image's data track (`AUDIO`, `LEADOUT` lines).
- **Result.** Against an install from the translated image alone (S3, 1,187 files): the 185 text and art files, `trv_S3.json` and
  every other file have the same SHA-1; they differ in the four code files (the original's), `_disc/system.bin` (the original's
  16 boot sectors), `_disc/track02.bin` and the layout's four `UNIT` rows and LEADOUT. 9,000 frames of a new game: the logic log is
  byte-identical (sha1 062946bf...).
- **Record.** `take_linked`; `scenarios.S3.linked_text` (the linked image's path and content SHA-1, the original's, `files`: each taken
  file's kind, SHA-1 and size, `original_code`, `audio_from_original`, the unit table's hash); in `scenarios.S3.build.files` each taken
  file has `source: linked`, `source_image`, `source_image_sha1`, `kind`; each code file `source: original`.
- **verify / upgrade.** `verify` checks every file by hash as for any install; `verify --deep` reads the folder back against the
  linked image except the boot sectors and code files' sectors and the audio, which it reads against the original at the places the
  record names. The `files:S3` step's inputs are the original's and the linked image's content hashes and the unit table's: `upgrade`
  with another linked image (`--linked`) redoes `files:S3` (only the files that differ are written) and `trv`.

## Translated discs as install sources (27 Nov 2026, branch `translated-src`; DECISIONS.md "Translated discs as install sources", option b)

A player with only the translated discs can install. `--disc SLOT=IMAGE` takes a translation image (the header says
translated, or `known_discs.json` marks it) as the slot's file source when no original is given; an original stays
preferred (give it as `--disc` and the translation as `--linked`: nothing changes there). The translation image is then the
pipeline's text input as well: **`--linked` is implied** (`rec["linked"]`, `rec["translated_release"]`; an explicit
`--linked` for the slot, another translation image, wins). The installed files are the image's files; **no code of the
image runs**: every unit of the program's C (modules, scene files, effect blocks, 1ST) runs as C.

How a unit is kept off the image's bytes. The program runs a unit's C only while the file's bytes at the unit's place are
the CRC-32 the build recorded of the original's (p0/src/dispatch.cpp; PC_NATIVE.md 11). A translated S3 differs in four
modules (X003, X011, X017, X032: 2, 1, 20 and 2 bytes), so those would run as the patcher's SH-2 code. The installer reads
the unit table (`tools/installer/units_table.json`, 273 S3 units: name, file, offset, size, CRC of the original bytes;
`units.py export BUILD` writes it, `units.py check --build BUILD` compares it; `--units FILE` or `--build` replace it) and,
for a translated slot, writes a `UNIT name lba offset size crc` row for each unit whose bytes differ, with the CRC of the
**translated file's own bytes** (layout `SF3PC-DISC 2`: the layout then also lists every file's `FILE` extent, which version
2 needs; `folderdisc.py` reads both). The program takes the row as an eligible copy of the unit (the same rows the banks
use), so its C runs and the file's bytes are never executed. The record: `scenarios.S3.translated_release` (image, `units`
with `how: "C, translated release"`, the unit and file CRCs), the files' `unit_source`, and with the banks
`banks.translated_release` (the banks' layout holds a UNIT row for each of those units, made on the S3 folder's module as
installed; the step stops with a message if a patched unit had no row, so its C would not run). S1's and S2's disc folders
hold translated bytes the program never runs (their units stand for the pipeline's port outputs); the record says so.
The patched bytes' classification: "The translated S3's four patched units" below.

The switches: the builder sets none because a translation is linked (the template's switches are the same whichever
images are linked: `tools/builder` catalog, the 99 of the Definitive); the translation's engine changes are no switch of
SF3Sync's. A plain S3 install of a translated release gets no `OPTS` line; a banks install the template's `switches.txt`
as before.

The window: a translation image put in a slot's own disc box is the install source (badge "Translated release", with the sentence that the patcher's code isn't used); the page sends only `discs` for it and the installer implies the link. Page 1 as it is now: "The window" below.

**The translated S3's four patched units** (V25.1, against the original S3 disc; `Work/sf3pc/transl/unitdiff.json`,
`classify.py`): every differing byte lies inside a function the C replaces (X003 `x003_expand` 0x060398B4: two `mov #n`
immediates; X011 `x011_readout` 0x0606A29C: one; X017 `x017_list_draw`, `x017_page_part`, `x017_page_friends`,
`x017_page_desc`: 15 runs, immediates and word constants of the literal pools (columns and offsets: 0xA3 to 0x9C, 0xB7 to
0xC1 ...); X032 `x032_fm_detail` 0x0608B948: two immediates). No byte of a data table outside a function. S3's other 269
units hold the original's bytes; of its 189 differing files, 185 are the translation's text (X5*.BIN) and character art
(*.CHR), data the game reads and the translation's own (they are the install's English text). S1's and S2's translated modules
carry the same kind of changes (S2 X003/X011/X017/X032: 2, 1, 20, 6 bytes; S1 X003/X017/X032: 9, 1, 3), their scene files'
code is equal (the units stand for the port's files, equal in the earlier installs). The C reads those changed constants
as `TRV(SITE_ID)`; the installer's `trv` step takes their values from the translated modules ("The translation's engine
values" below), so the English menus have the translation's layout.

### Weapon colours' tables (4 Dec 2026, branch `wcpc`; docs/PC_NATIVE.md section 32)

The decomp's Weapon Colours option reads tables made from the player's disc. Nothing of them is in the program.
- **Step `wcdata`** (after `trv`; run when an S3 image is there): the decomp's generator, `tools/builder/weapon_colours.py --disc <the
  linked translation's S3 image, else the S3 disc> [<the Premium Disc>] --out <temp>/weapon_colours_gen.h`, from `SF3SYNC_ROOT` (about
  5 seconds, no builder work folder), then `tools/installer/wcdata.py` packs the header's seven tables, padded to the program's
  capacities, into `FOLDER/derived/weapon_colours.bin`. The record (`weapon_colours`) names the images, the table sizes (the translated
  S3 gives 176 models and Turk's anchor's two body model numbers, the Japanese original 170 and none) and the tools' SHA-1. A generator
  failure or tables over the capacities give no file and the reason in the record: the install does not fail, the option changes
  nothing. Redone when an image or the generator, its data or `wcdata.py` changes.
- **The program** reads it at the start (`--wc-file FILE` for a test) and says on stderr why it did not use it when the switch is on.

### The item texts (12 Dec 2026, branch `r4-itx`; the Config row Item descriptions, `WEAPON_TEXT`)

The text banks are made once, with the edition's form of the items' descriptions and names. The row's other forms come from a table.
- **The banks step** runs the builder with `SF3_ITEM_TEXT_ALT=1` (`banks.builder_env`): SF3Sync's item text step (`tools/text/item_text.py`)
  then writes `itemtext_<scenario>_alt.txt` beside each scenario's banks: every description and name some form changes, as translated, with
  the curse icon and with the purple name, with and without the element icons. It also puts the icons into every bank with the room, so
  an edition without them (the Base Edition) has them when a player turns the row or the resistance icons on.
  `banks.item_text_table` joins the tables into `FOLDER/banks/itemtext.txt` (about 280 KB, made from the player's own discs); the record's
  `banks.item_text` names it.
- **The program** (`p0/src/itemtext.cpp`; `--item-text FILE` for a test) is asked by X003 as it opens a message: an item's text is looked up
  by the bank's own codes, and the form `WEAPON_TEXT` asks for is shown. A change in the Escape menu shows from the next text opened; a
  description window already open keeps its width.
- **An install without the file** keeps its banks' form, drawn properly whatever the row says. The launcher's plan asks for setup when the
  profile wants another form, or the resistance icons where the banks have none (`core.setup_differs`).

### The switch emblem's large pictures (13 Dec 2026, branch `r4-emblem`; SF3Sync's `SYNC_EMBLEM`, catalog `sync-emblem`)

At each Synchronology switch the game's overlay (SF3Sync `decomp/s3/emblem.c`, the file `_EMBLEM.BIN`) shows the emblem of the force
switched to, 320 x 224. The PC draws a 1280 x 896 one over it (the owner's EM10 B: the film's still frames averaged, enlarged 4x with
Lanczos).
- **The banks step** runs the builder with `EMBLEM_PC=1` (`banks.builder_env`): SF3Sync's emblem step (`tools/decomp/emblem_build.py`)
  then also writes `emblem_4x.bin` beside the root's `_EMBLEM.BIN` (`BANKS/emblem_s3`, never on the disc), made from the player's
  Scenario 1 disc (or the Premium Disc), about 10 MB. `banks.compose` copies it to `FOLDER/banks/emblem_4x.bin`; the record's
  `banks.emblem_pc` names it. The file's unit is `ov_emblem` (its CRC over the first `EMBLEM_CODE` = 0x1000 bytes, what X002 loads).
- **The program**: the overlay sets `sf3_pc_emblem_show` (the picture + 1) while it shows one (`p0/src/game_abi.cpp`); the latch hands it
  to the window (`FrameOut::emblem`), which draws the large picture in the overlay's place, NBG0's colour offset added as VDP2 adds it
  (`runtime/app/frontend.cpp emblem_overlay`). The Escape menu goes first.
- **An install without the file** shows the game's own 320 x 224 emblem.
- **The dong** (14 Dec 2026, the owner's EM13 B) follows the Effects volume, not Music: the overlay sets `sf3_pc_emblem_tune` as it
  queues the tune's song start on song player 0, and the sound counts player 0 as effects from that start, as the driver takes it,
  to the next song start on player 0 (`runtime/audio/sound.cpp emblem_watch`; its head has the proof). After the picture the
  screen stays black until the tune nears its end (about 1.1 s, EM12 A). See [DECISIONS.md](DECISIONS.md) EM10-EM13.

### The translation's engine values (27 Nov 2026, branch `trv`; SF3Sync 22800530, `docs/TRANSLATION_CHANGES.md`)

The translation patcher changes 19 menu constants (columns and offsets, in X003, X011, X017 and X032) that the English text
needs. SF3Sync's C reads each as `TRV(ID)` (`decomp/include/transl_values.h`; under PLATFORM_PC `sf3_trv[TRVI_<ID>]`); nothing
of the translation is in a repository: the values come from the player's own translated discs.
- **Which scenarios** (since 9 Dec 2026, SF3 Decomp's answer): the values are the S3 engine's layout for the text it draws,
  and on the PC every scenario runs on S3's engine modules (all 19 sites are in them). So every scenario whose text is
  English gets the English table: one with a translated image (the `--linked` image, or the translated image given as
  `--disc`), one whose text comes from the Patches folder ("An original with the Patches folder" above), and an English
  release (the header's region USA: S1's US disc, whose own S1 engine is not used on the PC). A scenario whose text is
  Japanese (an original Japanese disc with neither) gets no file: the originals' values, which suit its text. Before
  9 Dec each scenario's file came from its own disc only, so S1 USA had none and an image-only S1 had only X017_TAB_ADV.
- **Step `trv`** (after `files`; run when any scenario's text is English): the pipeline's own reader,
  `tools/builder/transl_values.py` from `SF3SYNC_ROOT` (`extract`, sites in `data/translation/sites.json`: the module's file
  offset per disc), reads each translated image's X003/X011/X017/X032 sites, then makes the engine's English table as
  SF3Sync's builder does with the folder linked (`extract` over every translated image with `patch=True`: an image's own
  value wins, in the site list's source order S3, PD, S2, S1; every site no image gave takes sites.json `english`, the
  project's own description of the English layout, not content of the translation). Each English-text scenario's
  `FOLDER/translation/trv_<S>.json` (`{"format": 1, "values": {site id: value, ...}}`, every site) is that table with its
  own translated image's values first. A module of another size or another instruction at a site stops the step (recorded
  as failed with the reason; the install goes on). The record (`translation_values`, `rule`) names, per scenario, why its
  text is English, the file, its source (the image's path and content SHA-1, the Patches folder, or the release), how many
  sites came from its own image, the other images and the English list, and the values that differ.
- **upgrade**: `trv` is a step like the others. Its inputs are the translated images' content hashes, the Patches folder's
  fingerprint for its scenarios, the English releases' hashes, the reader and site list's SHA-1 (`translation_reader`) and
  the rule (`rule`, so installs made with the per-disc rule redo it once). When no scenario's text is English any more,
  the folder and the record's entry are removed.
- **The program** (`p0/src/transl_values.cpp`, `docs/PC_NATIVE.md` section 22) reads `FOLDER/translation/trv_<S>.json` at the start
  (found from the disc folder it opened: the folder beside `S3/` or `banks/`) and logs once, on stderr, per scenario:
  `sf3pc: translation values for S3: <file> (19 sites, 19 differ from the originals: X003_NAME_CAT_U20=2, ...)`. In a banks
  install each scenario's table is its own file (bank 0 S3, 1 S1, 2 S2, 3 PD), applied when that bank becomes active
  (looked up every frame in the scenario layer's campaign block), so a mixed install draws English and Japanese text each
  with its own layout; a scenario without a file has the originals' values. `--trv-dir DIR` reads the files from another folder, `--no-trv` leaves the originals' values (tests).
- **Left out** (SF3Sync's side, open issue O157): PD X1SEWIN's moved labels and PD X044's re-sorted id lists.

```
python -I tools/installer/discid.py IMAGE [IMAGE ...]
python -I tools/installer/discid.py --add IMAGE=ID [...]          (development: add to known_discs.json)
```

## The install folder

```
INSTALL/
  sf3pc_install.json        the install record
  S3/                       a disc folder per linked disc: its files in their original layout
    layout.txt              the disc as files (below)
    _disc/system.bin        the data track's sectors before its first file: IP.BIN, volume descriptors, path tables, directory
    _disc/track02.bin       each audio track as the image has it (2,352 bytes a sector)
    1ST.BIN  X001.BIN  ...  every file of the root directory, the disc's bytes, under its own name
  S1/  S2/  PD/             the same for the other discs (the pipeline's inputs; not run yet: the banks' layout)
  pipeline/                 the shared pipeline's outputs
    from_disc/<key>/        SF3Sync's builder preparation (workdisc.prepare): S3, S1, S2 extracted, the S1 and S2
                            ports to Scenario 3's layout (port/S1bank, port/S2bank), the scene originals, the tables (data/)
    pd/                     the PD's port (tools/port/port_pd.py)
  logs/                     the pipeline's output
```

### A disc folder

`layout.txt` (written by `tools/installer/folderdisc.py`, read by the program's disc layer):

```
SF3PC-DISC 1
DATA 1 MODE1/2352 0 216239                  the data track: number, mode, first LBA, sectors
SYSTEM 47 _disc/system.bin                  its first 47 sectors from this file (2,048 bytes each)
AUDIO 2 216239 216389 _disc/track02.bin     an audio track: number, its file's first LBA, INDEX 01's LBA, the file
LEADOUT 217012
```

Every other sector of the data track is the file whose directory entry (read from the system sectors) covers it,
padded with zeros past its end, else zeros. So the tracks, the LBAs, the directory and every file id (GFS's: the place
in the root directory) are the disc's. Entries outside the data track (CDDA2 on all four discs: the audio track's own
directory entry) are directory entries only. Without an audio track (S3 linked as its Track 1 `.bin` or a cooked
`.iso`: no AUDIO line in S3's layout) the banks have no AUDIO line either and CDDA2 is an empty entry at the data track's
end, as the patcher's images have it (`banks.audio_entry`; R9 stopped there: "an entry at 375713 names no file the install
keeps"); a kept builder's image without the audio track S3's folder has is built again (`banks.kept_audio_stale`). The installer reads the cue's tracks whether each has its own file (the originals) or one file
holds them all (the translation's images: the data track ends where track 2's INDEX 00 starts, and track 2's sectors are
cut out of the file into `_disc/track02.bin`). A raw sector (the CD block's drive reads them) is made up from its user
data: sync, header, EDC and ECC (ECMA-130 annexes A and B), checked equal to the images' own on 3,379 sectors of S3.
Measured on the four original discs: no subdirectories, no data in sectors no file covers, no bytes past a file's end
in its last sector, so the folder holds the whole disc. The installer stops on a disc where that isn't so.

### The install record

`sf3pc_install.json`, rewritten atomically after each step:

| Field | |
|---|---|
| `format` | `sf3pc-install 1` |
| `installer` | SF3PC's commit, the Python that ran it |
| `pipeline` | SF3Sync's tree (`sf3sync_root`), its commit (a checkout's HEAD) or `export` (an export's folder name), `decomp_sha1` (decomp/'s SHA-1 as the builder records it, `recipes._tree_sig`), `tools_sha1` (what the from-disc steps are made from, `workdisc._tools_sig`) |
| `discs`, `sources` | the linked images; each one's identity (the header, every track's size and SHA-1, the content SHA-1, the known entry and how it matched); `translation`: the patch folder, its state, each item's SHA-1 |
| `steps` | each step's state (`running`, `done`, `waiting` with the reason) and times |
| `scenarios.<S>` | per disc folder: `folder`, `layout`, `source` (the known disc), `state` (S3 `runs`; S1, S2, PD inputs waiting for the banks' layout), `build` (below), `switches`, `units` |
| `scenarios.<S>.build` | **the builder record's seam** (SF3Sync's `IMAGE.sf3sync.json` `build`): `commit`/`export`, `decomp_sha1`, `scenario`, `stages` (name -> `flags`), `files` (name -> `stage`, `layout`, `build`, `sha1`, and `size`, `crc32`, `lba`, `id`, `units`). A disc's own file is stage `orig` (no flags on top of the program's own), layout `orig` (the ORIG layout: every function where its ORIG() address says, nothing to remap) and build = its own name |
| `scenarios.<S>.units` | with `--build`: the program's units that stand for the folder's files and whether each file's bytes are the unit's (size and CRC-32 at its offset: the check the program makes at its start) |
| `pipeline_outputs` | the from-disc folder (key, the steps' time), the PD's port; which outputs depend on the banks' layout |
| `files` | every file of the folder (but the record and logs): size and SHA-1 |

The seam is the one `m3/tools/image_units.py` reads from an image's record (PC_NATIVE.md 18.1): per file its unit
by `build`, its flags by `stage`, its layout by `layout`. For a disc's own files in the ORIG layout the generic program
needs nothing from it (each unit is the program's as built, resident by its CRC); the scenario banks' files will be
rows of the same table (stage: the pipeline's, layout `orig` or `packed`), so `image_units`' per-file logic carries
over (`main_record`'s loop: a file's unit by its build, its flags by its stage; layout `orig` takes the `packed` way,
every ORIG address kept and no map). What differs from an image: the bytes come from the folder's files (not the
image's ISO through `x5lib.track1`), there is no build folder of maps, and a disc's own file takes the program's
DATA_AT patches over its load as on the disc (an image's files hold their patched bytes: `no_patches`).

## The installer

```
python -I tools/installer/sf3install.py install FOLDER [--per-user] [--program EXE] [--import-saves PATH ...] --disc S3=IMAGE [--disc S1=IMAGE ...] [--translation PATCHES]
                                        [--linked SLOT=IMAGE ...] [--pipeline] [--no-banks] [--build BUILD_DIR] [--template ID]
python -I tools/installer/sf3install.py verify FOLDER [--deep]
python -I tools/installer/sf3install.py upgrade FOLDER [--disc SLOT=IMAGE ...] [--translation PATCHES]
python -I tools/installer/sf3install.py saves import PATH... [--saves DIR] [--program EXE] [--to internal|cartridge] [--replace]
```

Steps: `identify`, `files:<S>` per disc, `trv` (any scenario's text English: a translated image linked or given, its text from the Patches folder, or S1's US disc: "The translation's engine values"), `pipeline:ports` (S3, S1, S2 linked) and `pipeline:pd` (S3, PD) with
`--pipeline`, `banks` (with `--pipeline`, S3, S1 and S2 given, unless `--no-banks`: "The banks" below), `record`. Each step is recorded when it ends; a step the record calls done is checked by
hash (every file it wrote, size and SHA-1) and kept, else run again; a step that fails is recorded as failed with the
reason, the install goes on with the rest (exit code 2) and a later run retries it. Inside `files:<S>` every file is
written to a `.part` file and renamed when whole, and a file already there with the disc's SHA-1 is kept: an install
stopped anywhere (closed, killed, a full disk) goes on where it stopped, and a damaged file is written again.
`pipeline:ports` is the builder's own preparation (`workdisc.prepare 'ALL'`, SF3Sync's builder data folder set to
`FOLDER/pipeline` before any SF3Sync import; its folder is named by the discs' and the tools' key, so a second run
finds it done); `pipeline:pd` runs `tools/port/port_pd.py`. A stopped pipeline step starts again from the beginning
(its temporary folder removed).

Shown once each (27 Nov, `Work/sf3pc/p7`): an install stopped by `--stop-after-files 300` and one killed mid-write
went on where they stopped (the written files kept by hash, the half-written `.part` replaced); a file overwritten
after the install is reported by `verify` and written again by the next `install`; the S3 install made under Python
3.13 has the same files and hashes as under 3.14.

The pipeline from the installer (27 Nov): with the builder's default discs (the translation's four images)
`pipeline:ports` took 391 s and `pipeline:pd` 66 s, and the from-disc folder is the builder's own file for file (its
p6next runs on the same images and tools: port/S1bank 582 files, port/S2bank 642, port/S1 477, port/S2 573, the
extracted S1 483, S2 347, S3 487, data/merged 75: all equal). With the original discs the S1 port stops in
`port_scenes.py` (`charmap.possessive`: a possessive code 0x1C after 0x10 in a US dialogue line), recorded as failed; the
PD's port from the original PD runs (48 s). The S1 stop is SF3Sync's, reported to the Saturn session.

`verify` checks every file of the record by size and SHA-1 and lists files the record doesn't name; `--deep` also
reads each disc folder back as the program does (`folderdisc.FolderDisc`) and compares every sector with the source
image (the user data; every 64th sector raw, with the EDC and ECC the program makes up), when the image is still there.

## Upgrade, saves, and the pointer (27 Nov 2026, branch `inst3`)

**`upgrade FOLDER`** re-runs only the steps whose inputs changed. Each step records its inputs as it ends (`steps.<name>.inputs`
in the record; a record from before has them worked out from its `sources` and `pipeline`): `files:<S>` the disc's content
hash; `pipeline:ports` the S3, S1 and S2 hashes; `pipeline:pd` the S3 and PD hashes; both pipeline steps also the pipeline's
tools SHA-1 and decomp SHA-1 (`workdisc._tools_sig`, `recipes._tree_sig`, from SF3SYNC_ROOT). The discs are identified again
(by their stamps, so a disc that hasn't changed costs nothing), the pipeline's identity is read from the SF3SYNC_ROOT of this
run, and the report says per step what changed (`pipeline:pd: again: the pipeline's tools changed (a6c1a6cd -> 02019d6c)`)
or that it is kept. A kept step's files are still checked by hash, as an install run again does; a pipeline commit that
changed neither the tools nor the decomp redoes nothing (the scenarios' build metadata in the record is refreshed). A disc
image that is no longer where the record says keeps its recorded hashes and its steps (said in the report). The record
step runs every time; from its first save until it ends it is not done (17 Dec 2026, R8's Update check): the steps it redoes are
gone from the record by then, so an upgrade stopped before its first redone step (the program already copied) read as a
complete install with its old data. A record an earlier installer left so (the record step done, a step ended after it) is
unfinished too (`pcapp/setup_core.unfinished_steps`): setup offers Carry on, and the app that has the install open offers Update
(`app.update_offer`'s `unfinished`), which finishes it. Not an input: the installer's own code (a new installer that writes files differently needs
`install` run again with the old record removed).

**`saves import PATH...`** copies the player's emulator or Saturn saves into the PC's save folder through the program's
own import (`sf3pc64 --import-saves`, `docs/SAVES.md`: the kind of an image is read from its content; Mednafen/Beetle
`.bkr`/`.bcr`, expanded images, byte-interleaved internal and cartridge images such as SSF's `ExternalBackupRAM.bin`).
PATH is files or folders (searched; `.txt`, `.md` and `.json` skipped); a file whose bytes an earlier one had is skipped.
Per file it prints what the program found (device, size, files, each record's name, size, blocks, date, comment, notes
such as a block list a converter wrote too short) and what it imported where; a record whose name is already in the folder
is kept unless `--replace`, a record that doesn't fit the device is named ("no room"). Exit code 2 when a file had such a
problem. `--saves DIR` names another save folder; without it the program's own is used (sf3pc.ini's `[saves] folder`, else
`%APPDATA%\SF3Sync\SF3PC\saves`). The program is `--program`, else `SF3PC_PROGRAM`, else `sf3pc64.exe` beside the
installer, else on PATH. The sources are only read.

**The install pointer** (per-user installs; a portable install has none: "Portable installs" below). A per-user install of an S3 disc writes `install.json` (`{"format": 1, "install": "FOLDER", "record": ...,
"scenarios": [...]}`) to `%APPDATA%\SF3Sync\SF3PC\` (the folder the program's saves and crash logs are beside), so
`sf3pc64` with no disc argument runs that install (its S3 for now; the campaign select will choose among the scenarios).
Tests and trial installs never touch the player's own: `install ... --pointer FILE|none` and, for the program,
`--install-pointer FILE` or the environment's `SF3PC_INSTALL_POINTER` (the same variable the installer honours when
`--pointer` isn't given) move it. A disc or folder argument is used as before and the pointer isn't read. With no
argument and no pointer (or one with no usable `"install"`) the program says so and stops. `upgrade` leaves the pointer
alone (the install stays where it was). Question for the owner: the pointer is written without asking at the end of an
S3 install; recommended, with `--pointer none` for the GUI's "don't make this the default" box.

## Portable installs (27 Nov 2026, branch `portable`; DECISIONS.md round 6)

The owner's decision: an install is **portable by default**, any folder can be chosen (also on another drive than C:), and a
per-user install under `%LOCALAPPDATA%\SF3PC` stays available as a choice.

**The layout.** A portable install is its folder and nothing else:

```
INSTALL/
  sf3pc64.exe  SDL3.dll     the program (copied in by the installer from beside it, as the bundle ships it)
  portable.txt              the marker (a short explanation; its existence is the switch)
  sf3pc.ini  input.ini      the program's settings and pad mapping (written beside the program at its first start, as always)
  saves/                    internal/ and cartridge/ (docs/SAVES.md): the imported saves and the game's own
  logs/                     crash logs (crash_YYYYMMDD-HHMMSS.log; also the pipeline's output of the install)
  screenshots/              F12 and --shot-at (the program's default, beside it)
  sf3pc_install.json  S3/  banks/  pipeline/ ...      the install folder as above
```

The program is **in the install's root**, so it finds its install from itself and needs no pointer: `portable_dir()`
(`p0/src/main.cpp`) asks Windows for the program's own path (`GetModuleFileNameW`) and looks for `portable.txt` in that
folder. With it: the save folder defaults to `INSTALL\saves\` (`saves_default`), the crash logs go to `INSTALL\logs\`
(`runtime/app/frontend.cpp`; the folder is made), sf3pc.ini and input.ini were always beside the program, the screenshots
default to `INSTALL\screenshots\` (always beside the program), and **with no disc argument the install is the program's own
folder** (`install_from_pointer`: no `install.json` is read). Nothing is read from or written to `%APPDATA%`.

Without `portable.txt` nothing changes (the per-user layout of "Upgrade, saves, and the pointer"). The overrides still win,
in a portable install too: `--saves DIR`, sf3pc.ini's `[saves] folder`, `--config`, `--input-map`, `--shots`; a named pointer
(`--install-pointer FILE`, `SF3PC_INSTALL_POINTER`) is read before the program's own folder; a disc or folder argument is
used as before (the marker beside the program still decides where the saves, settings and logs go).

**How a portable install is started:** run `sf3pc64.exe` in the folder (double click, or a shortcut the player makes: its
"Start in" folder does not matter). The window's last page has a Play button that starts that program, and "Show the install
folder". The folder can be moved or copied whole to another place or drive and runs there. (Not in the program's hands: the
graphics driver may keep its own shader cache in the user's data; the program does not write one.)

**Moving it (10 Dec 2026, branch `pmove`).** Nothing in the install names the install by its full path, so a moved or copied
folder runs from its new place:
- the launcher's records (`launcher\`, "The launcher" below) keep a saves folder that is the program's own default as `null`,
  "the default" (`INSTALL\saves`, wherever the install is), and any other folder or file inside the install relative to it:
  `launcher.json`'s `usual_saves`, a profile's `saves` (`profiles\<id>.json`), a profile's own data's stamp (`data`);
- `sf3pc.ini`'s `[run] opts` is relative to the ini's folder (`launcher\launch\<profile>.txt`) and `[run] banks` to the
  install (`banks-<profile>`), which is how the program reads them (`frontend_run_opts_ini`, `main.cpp`);
- the install record's `program_check.program` names the install's own program by its name (`sf3pc64.exe`).

One key stays in full: `[saves] folder` when it names a profile's own folder (not the default, which is written empty). The
program takes a relative folder there as the working folder's (`p0/src/saves.cpp` `set_folder`), and a portable program's
working folder is not always its own. So after a move with such a profile in use, that key names the old place until the
launcher starts (it writes the key again at its start: `launcher.py` `ini_saves`), and a direct start before then saves
there. Outside the install, two things name it in full: the shortcuts setup made (make them again with
`sf3install.py shortcut FOLDER desktop,startmenu`, or delete them) and setup's per-user pointer (per-user installs only;
they are not moved).

**An install moved with the earlier launcher's records** (the launcher of 9 and 10 Dec 2026 wrote full paths): the launcher
heals them at its start (`heal_records`). It finds the install's old place from a record that named one of the install's
own files in full and is no longer there: `[run] opts` (`OLD\launcher\launch\<profile>.txt`), a profile's own data's stamp
(`OLD\launcher`), or, when the ini has no `[run] opts`, `launcher.json`'s usual saves (`OLD\saves`). Then every launcher
record that names a path in the old place that is no longer there names the same place in the install, kept as above, and
the console says "This install was moved from OLD ...". Before that, a direct start reads a `[run] opts` that isn't there
("cannot be read: the install's own switches are used": the game runs without the profile's mods) and, with the default
saves folder, the install's own saves. Once the launcher has run, nothing names the old place. A copy whose original is
still there is not healed (its records' paths are still there).

**Opening a moved install's launcher.** Setup's window (`sf3pc-launcher.exe`, `sf3pc-setup.cmd`) finds a complete install
by itself only beside the setup (the default portable folder) or through the per-user pointer. For a moved one it opens
setup's wizard, whose first page has "Installed already, or moved your install folder? Open an install's launcher": a
folder dialog, then that install's launcher in its own window (`/api/launcher`; setup closes; a folder with no
`sf3pc_install.json` is refused, saying so). From a shortcut or a command line: `sf3pc-launcher.exe --install FOLDER` (or
`sf3pc-setup.cmd --install FOLDER`).

**The installer.** `sf3install.py install FOLDER ...` writes a portable install unless `--per-user` is given: the marker,
the program copied into the folder (`--program EXE`, else `SF3PC_PROGRAM`, else `sf3pc64.exe` beside the installer, with the
`SDL3.dll` beside it; when none is found it says so and the folder holds the marker only, the program can be copied in
later), and the saves given with `--import-saves PATH` (files or folders; repeatable) imported by the program's own import
into `FOLDER\saves` (`--saves DIR` for another folder). The kind is in the record (`"kind": "portable"` or `"per-user"`).
`--per-user` is today's layout: no marker, no program copied, the pointer in `%APPDATA%` as before (`--pointer FILE|none`)
and the saves in the program's own folder (or `--saves DIR`). The **"make this my default" pointer applies to per-user
installs only**: a portable install prints `pointer: none` and writes none. `upgrade` keeps the kind (the record's; a
record from before this change is per-user), copies the program again when it differs from the one beside the installer,
and leaves the pointer alone. `verify` leaves out the player's own and the program's files (the marker, the program, the
ini files, `saves/`, `logs/`, `screenshots/`), so playing does not make an install "changed". Choosing `--per-user` on a
portable folder removes the marker (and `--portable` on a per-user one writes it).

**The window.** The Location page starts with the kind: "Portable (everything in this folder)", on by default, and "Per
user", each with a line of help. The suggested folder for a portable install is `Shining Force III Definitive Edition` next to the folder the setup
is unpacked in (a sibling of the bundle's root); for a per-user one `%LOCALAPPDATA%\SF3PC`; a folder the player typed or
picked stays when the kind changes. Any folder can be chosen (Browse), and the free-space bar and sizes are as before. The
"Don't make this my default install" box is shown for per-user installs only. The Saves page's folder is the install's own
`saves` for a portable install (it follows the install folder until the player chooses another) and the user's folder for a
per-user one. The Done page says a portable install keeps everything in its folder, and Play starts the install's own
program (a per-user install: the program beside the setup, as before). Wording keys `ui.where.kind*`,
`ui.where.folder_note_*`, `ui.play.portable`, `ui.play.program_missing` in `wording.xlsx` and its mirror.

### Optional shortcuts (30 Nov 2026, branch `notice`; the owner's round 7 (a))

Off by default. `sf3install.py install FOLDER ... --shortcut desktop,startmenu` (either word, or both) makes a `.lnk`
named `Shining Force III (SF3PC).lnk` to `FOLDER\sf3pc64.exe`, its working directory `FOLDER`, through the Windows shell
(`WScript.Shell` from PowerShell; `make_shortcuts` in sf3install.py). It is for a portable install, which holds its own
program: with no `sf3pc64.exe` in the folder it says so and makes nothing. A problem making a `.lnk` is said, not raised
(the install is already done). `sf3install.py shortcut FOLDER desktop,startmenu` does the same for an install made earlier.
Where they go: the user's Desktop and Start menu Programs folder as the shell reports them, unless
`--shortcut-desktop-dir` / `--shortcut-startmenu-dir` (or the environment variables `SF3PC_SHORTCUT_DESKTOP` /
`SF3PC_SHORTCUT_STARTMENU`) name other folders; the tests always do (`Work/sf3pc/shortcut/`). Nothing is removed on an
upgrade or a move of the folder: a shortcut left behind is the player's to delete (the window says so).

The window: on the Location page of a portable install, a tick box "Add shortcuts to the Desktop and the Start menu",
unticked at the start (`ui.where.shortcut*` in wording.xlsx and its mirror); ticked, `/api/install` passes
`--shortcut desktop,startmenu`. A per-user install has no tick box.

## The program on an installed folder

`sf3pc64 FOLDER` (a disc folder, or an install folder: its `banks/` when the banks step made one, else its `S3/`)
instead of a cue. The disc layer
(`p0/src/cdfile.cpp`) reads `layout.txt`, makes each folder file an image file of 2,048-byte sectors at its LBA (opened
per read; the RAM copy thread as for an image), and the CD block, GFS, the residency checks and IP.BIN's and 1ST's loads
read it as they read a disc. A file whose size isn't its directory entry's stops the start ("the install is damaged"),
and so does a layout whose audio track starts inside the sectors before it. So do scenario bank files of another format
than the program's (2 Dec 2026: "this install's scenario files are from an older version: run the installer again", and the
reverse; PC_NATIVE.md 30): a play start shows the message in a box as well as on the console.

**S3 from the folder = S3 from the disc** (S3's original disc installed, 15,500 frames headless from power-on with the
nightly's seed, through the opening film, the title loaded at 6,173, the attract loop and the title again at 14,467): the
logic log, the function-entry trace (292 MB), work RAM and the VDP snapshot at 6,176 and 14,471 identical to the disc
run's, the same counted cycles (6,958,518,938) and CD-block commands (67,443); against Beetle's reference the
nightly's verdict (equal apart from the start-up reset's halfway states). The program before the folder mode on the
disc gives the same files again: the disc path is unchanged. The install folder's root (`sf3pc64 INSTALL`, the
four-disc install: its S3) gives the same logic log again. The nightly passes on the final build.

## The banks (27 Nov 2026, branch `p6-banks`)

The scenario banks' layout is settled (SF3Sync docs/SCENARIO_BANKS.md 0, 4, 17; the Saturn session's reply of 27 Nov):
bank 0 is S3 (the root directory), 1 S1, 2 S2, 3 the PD, a directory per bank; the root holds S3's files, the layer
`_BANKL`, the bank files `_BANK0`-`_BANK2`, the Campaign select `_CAMPSEL` and the bank directories `S1`, `S2`; each bank's
directory lists S3's files again (the same extents) and the scenario's own files in the places of S3's own-row files and
after S3's, by the ids its bank file's rows, map and swaps name. The bank tools make exactly that layout for the builder's
all-in-one Definitive (`definitive`, banks_build.py with BANKS_ALL), so the `banks` step (`tools/installer/banks.py`)
runs that recipe once and lays the image's directories out again as the install's files.

**The step.** With `--pipeline` (and without `--no-banks`), once `pipeline:ports` is done and S3, S1 and S2 are given:
1. SF3Sync's builder (`tools/builder/build.py definitive`, from SF3SYNC_ROOT, read only), the builder's data folder
   `FOLDER/pipeline` (so the from-disc preparation `pipeline:ports` made is reused: the same key, see below), its discs
   the pipeline's (the linked translation images where given, else the originals), into `FOLDER/pipeline/banks` (the
   image, its record `*.sf3sync.json`, the build's work folder). Its **data-only** build when a layout record matches,
   no SH-2 compiler needed (below, "Without the SH-2 compiler"); else the
   step stops with a plain message (a player's install never takes the normal build: it is known to drop bank bytes; a developer opts in with
   `install --normal-build` or `SF3PC_ALLOW_NORMAL_BUILD=1`). An image there made from the same inputs (`sf3pc_banks_stamp.json`: the discs'
   content hashes, the pipeline's tools and decomp SHA-1s, data-only or normal and the layout record's SHA-1) is kept.
2. `FOLDER/banks`: every directory, name and id as the image has them, each file once:

| A file of the image | In the install |
|---|---|
| 1ST and the engine modules (relinked for the Saturn, the C compiled with the switches) | the S3 folder's own file (`../S3/X002.BIN`): the bytes the generic program's units stand for, in their original layout; the switches are the program's runtime flags |
| a module the bank step changed data in (X002's rows of the scenarios' own items, X003's item text, X011 / X021 / X026's icon tables) and a scenario's own build of a module (`_S1X033.BIN`, `_S1X022.BIN`, `_S1X008.BIN`, the battle builds) | the S3 module with the bank step's bytes at the same offsets (the difference between the builder's build and its bank step's copy: tables the C reads by address), `files/<dir>/` |
| S3's scene files, EFFECT.BIN, SOUND.ENV (compiled by the builder) | the S3 folder's own |
| S1's and S2's scene files (compiled and relinked for the Saturn) | the pipeline's scene originals (`from_disc/<key>/decomp_build/<S>/originals`: the port's files the generic program's units were made from; 159 of 159 S1 and 197 of 197 S2 units equal) with the data the bank tools' link step changes in them: the treasure rows' scenario items to the registry's ids, S1's ending clip table. SF3X's cartridge words stay: the program names the layer by them |
| the layer, the Campaign select, the Bestiaries | the image's (the layer: for its magic; the program runs its own C of each); the overlay's data block noted (`BLOCK`) |
| everything else (the bank files, the ports' maps, models, text, films, the specials block) | the image's bytes (`../S3/<name>` when they are the S3 folder's) |

3. `banks/layout.txt` (`SF3PC-DISC 2`): the data track's system sectors (`_disc/system.bin`: the image's IP.BIN and volume
   descriptor, every directory's records with each extent's new place and size, the path tables), one `FILE lba size
   path` line per extent (a path from `banks/`: the S3 folder's files are `../S3/...`), S3's audio track, then what the
   program takes from the install:
   - `ID NAME VALUE`: the ids the builder passed its stages as -D flags (the bank files' 1187-1189, the Campaign select's
     1190, the specials block's 1200, the films' 200 / 1202 / 1203 and 429), which the generic program reads from its
     variables (`m3/tools/pc_layer.py`, PC_NATIVE.md 21);
   - `OPTS switches.txt`: the template's switches (the record's), the ones the recipe turns on for every engine stage
     (SCENARIO_BANKS, CAMPAIGN_SELECT, FILM_PICK, SPLIT_BATTLE: in since `splitrec`) and the builder's own defines the
     program has as switches (`banks.py` PC_BUILDER_SWITCHES: BANK_SYNC, the Synchronology, `-DBANK_SYNC=1` in the
     stages' flags; since `sync`), less those the generic program keeps compile-time (CONFIG_PAGE; BANK_BATTLES is
     runtime since `bdata`), listed in the file's head;
   - `UNIT unit lba offset size crc`: the unit each built file holds and the CRC-32 of its bytes there (the S1/S2 scene
     files by their port names, the modules with the bank step's data, the S3 modules);
   - `BLOCK name lba offset size`: an overlay's data block in its file (the Campaign select's `cs_block`, the
     Bestiaries' `bst_block`);
   - `ALIAS from to`: S1's battle functions SF3X's port put in cartridge RAM, which S1's scene files name, where the bank
     step put them (its X007 / X013 builds; banks_build.py `s1_functions.json`).
4. The record's `banks` entry: the layout, the image and its record, the directories, the ids, the switches, per file
   its source, place, size and unit, and `build`: how the builder ran (`mode` data-only or normal, the layout record and
   its SHA-1, the data-only manifest's counts and known differences, or the normal build's own record).

5. (2 Dec 2026, branch `bankguard`) **The bank files' directory tables.** Since SF3Sync 6543ea0e (1 Dec) each bank file
   `_BANK0`-`_BANK2` carries its directory's table (BankFile grew from 76 to 84 bytes: `dirtab_at` at +76, `dirtab_n` at +80;
   12-byte GFS entries {extent + 150, size, unit, gap, file number, attributes}, one per record of the bank's directory,
   "." and ".." first, the last one's bit 0 set; the builder's `bake_dirs`), which the layer reads instead of the directories.
   The builder writes the **image's** places into it; the install lays every file out at its own places (step 3), so
   `rebake_tables` writes each entry again with the install's place and size. A table must match one of the image's
   directories record for record (else the step stops: the install would send the program to other sectors). Bank files of
   the 76-byte head (exports before 6543ea0e) have no table and are left as they are. The report line: `bank files' directory
   tables: _BANK0.BIN (root, N entries); ...`; the record's `banks.dir_tables`.
   (3 Dec 2026) **A bank directory's own extents of engine modules.** SF3Sync e615186b's image lists X011, X012, X013, X015,
   X017, X021 and X045 again in S1's directory as extents of their own (placed beside S1's files), byte for byte the root's,
   with no entry of their own in the builder's record. The step took them as "the bank tools' files": the image's relinked
   Saturn bytes with no `UNIT` row, so the program ran that SH-2 code where the original's exports are (S1's opening 40.1
   stopped at frame 29,147 at the first call into X021, S1's church at 3,299: unmapped read 0x19670704, "kept SH-2 code at
   0x06068078 stopped"). `compose` now lays such a copy out as the root's module (its entry, its bank-step data, in the
   program's layout) with its `UNIT` row; a copy whose bytes are not the root's stops the step (no way to lay it out).
6. (2 Dec 2026) **The program check.** After the banks step the program that will run the install (the one placed in a
   portable install, else the one found as for the saves) opens `FOLDER/banks` as a start does (`sf3pc64 --check-install
   FOLDER/banks`: the layout, the files' sizes, the bank files' head and tables against the program's own; PC_NATIVE.md 30).
   A refusal is said (`warning: the program and this install's scenario files do not go together: ...`; the window shows
   it among the step's lines, no box of its own) and kept in the record (`program_check`); the install still ends normally.
   A program older than the check says "unknown option": `program check: not made`.
7. (18 Dec 2026, branch `r9-snow`; the owner's PSN1 A) **The snow ground.** On a snow day (Changing Weather) the PC reads the same
   snow copies of the outdoor maps as the Saturn, so the ground and Snow Freeze are as there (PC_NATIVE.md 36). The banks step's
   builder run sets `SNOW_PC=1` (`run_builder`; in this run only), and SF3 Decomp's `banks_build.py` then makes the copies in the
   data-only run as its Saturn build does with Changing Weather: three containers in the image, `_SNOW3.BIN` in the root (S3's 41
   maps), `S1/_SMFFFF.BIN` (S1's 50) and `S2/_2MFFFF.BIN` (S2's 55), and their table (920 bytes, `snow_ground/snow_table.bin` in its
   folder). It does so in every install with Scenarios 1, 2 and 3, whether or not Changing Weather is ticked (the switch can be
   turned on later); not for the Premium Disc (the owner's SN4 B), and not yet in an install of Scenario 3 alone, which has no banks
   step (the owner's SN3 A puts the snow ground in the Standalones in a later phase). `compose` lays the containers out as any file
   of the bank tools (`banks/files`), copies the table to `banks/snow_table.bin` (the program reads it at start) and deletes what the
   install never reads again (`drop_snow_work`): the builder's own copies of the containers, the snow sets they were made from
   and the builder's cache of the sets (about 25 MB; a build that needs them again makes them from the discs, about 10 minutes).
   The image keeps its copy of the containers and the builder's folder its copy of the table: an Update or a rerun that keeps the
   image (the same builder stamp) lays the banks out again from them. The report line: `snow ground: 146 twins (S3 41, S1 50, S2
   55), 40,278,016 bytes in 3 containers ...`; the record's `banks.snow` (the table, the twins per bank, the containers' sizes).
   Measured on a full install of the owner's discs: 40,278,016 bytes in `banks/files`, 46,256,784 in the image (19,667 sectors of
   2,352 bytes), 1,840 for the two tables: 86,536,640 bytes in all.

`sf3pc64 FOLDER` runs `FOLDER/banks` when it is there (the Campaign select), else `FOLDER/S3`; `FOLDER/S3` itself stays
S3's original disc as files. The step adds the image (about 640 MB), the builder's work folder and `banks/files`
(S1's and S2's own files and the root's new ones).

Measured (27 Nov, `Work/sf3pc/p6banks/inst2`: the owner's four original discs with `--disc`, the translation's four
images with `--linked`, the 2de16474 export): `pipeline:ports` from the linked images found the from-disc folder by its
key (the same images, the same tools: 14 s); the builder's run 2,747 s the first time (its caches and an image of the
same inputs are kept: a second run keeps the image by its stamp); the composition: 3 directories (the root 1,204
entries, S1 1,458, S2 1,521), 2,368 files: 159 S1 and 197 S2 scene originals, 169 S3 scene files and 27 modules from the
S3 folder, 24 module builds with the bank step's blocks, 673 S3 files the image holds unchanged, 1,119 of the bank
tools' own; 412 UNIT rows, 5 data blocks, 7 aliases, 13 ids, 101 switches. The install with its pipeline and banks:
17,419 files, 3.3 GB. The program on it: see PC_NATIVE.md 21.

### The preflight (30 Nov 2026, branch `preflight`; SF3Sync request 43, `build.py definitive --check`)

Right after `identify` (and before anything is written: the program is placed after it), an install with `--pipeline`, S3, S1 and S2
and the banks step to run asks the builder whether the build can work: `banks.run_preflight` runs
`build.py definitive --check --force --out FOLDER/pipeline/banks --disc=SLOT=IMAGE ...` with the **same discs the banks step's build
gets** (the pipeline's: the linked translation images where given), in the builder's data folder `FOLDER/pipeline`. The check makes
no image: it looks at the discs and the plan, the free room of the drives, X003's room for the scenarios' own items' text and the
Extended specials block made from the discs' tables (the stop of O179). It takes about 10 seconds; the first time the builder sees a
disc it reads the whole image (about 100 seconds for three), and the install says so up front and prints `still checking (N s)` every
15 s. What the player sees in the window: the first stage ("identify") stays active with the check's own lines in the details; on a
problem the red box lists the builder's lines under "builder said:" and the log file (`logs/preflight.log`); Try again repeats the
check. The command line prints the same: `failed: the builder cannot build this from these discs, so nothing was built`, then one
`builder said:` line per problem, exit 2, and the folder holds only `logs/`, `pipeline/` and the record.
- Not checked (it needs the port, about 10 minutes, `--with-port`): the ported banks' 64 KB, maps and sprites loading, the
  directory table's room. The install does not pass `--with-port`; the banks step's own build still finds those.
- Skipped, with one line (`preflight: ... skipped`): a pipeline whose `build.py` has no `--check` or whose `checkrun.py` is not in
  the bundle (a bundle made from a trace needs `--whole-export`, or the check's files are missing); an install that will not run the
  banks; a banks step already done for these discs (`preflight: ... not needed`); `--no-preflight` (tests).
- Tested on SF3Sync's branch `pcr40b-check` (735cbf07, exported read-only): the owner's set (US S1, translated S2 and S3) passes in
  8 s; the three original discs (US S1, JP S2 Rev A, JP S3) stop with "character 3: class 0x71 carries other specials than its other
  classes" (O179), and nothing was installed. Test hook: `SF3PC_TEST_STEPS=preflight=fail`. Not a step in the record (it makes nothing).

### Without the SH-2 compiler: the data-only build and the layout record (28 Nov 2026, branch `bdata`)

A player's machine has no SH-2 compiler (SF3Sync's `Toolchain/sh-gcc-14.2.0`), and the install throws the code the builder
compiles away anyway: the program's units are the code. Since SF3Sync's request 37 (`b54ed936`; in the export from
`c77cddca`) the builder has a **data-only** build of the all-in-one: `build.py definitive ... --data-only --layout RECORD`
replaces every compile with a stand-in (an engine module or scene file: the original's bytes; the layer `_BANKL`: its magic
and zeros; the Campaign select and the Bestiaries: zeros for the code, their data block where the record's link map puts
it) and makes every data file byte for byte as a normal build does, with one known difference: S1's VOICE.DAT
(`S1/_SF0145.DAT`) stays whole (4.6 MiB), because a normal build trims it by reading the compiled scene functions. The whole
file is the one S1's original scene files address, and those are the files the install runs, so the data-only pair is the
consistent one. It writes `NAME.dataonly.json` beside the image (the code stand-ins, the ids, every data file's size and
SHA-1).

**The layout record.** A compile-free build still needs to know where the code would have been: the bank step puts the
items' rows, the stage lists and S1's battle functions after the relinked code, and the composition's `relink_back` reads
each function's old and new address. The record holds the link maps of the 35 engine modules, the layer's `banks_map.h`,
the Campaign select's and the Bestiaries' maps and the layers' one-line size notes (`layer.txt`, `campsel.txt`: sizes,
addresses, which banner art went where): addresses and names of SF3Sync's own code, **no game data** (50 text files,
105 KB as .json.gz for c77cddca). It holds for one template, one switch list and one decomp/ (the builder refuses
another switch list: `dataonly.check`). A normal build makes it (`build.py ... --record-layout FILE`). Its name says
what it is for: `layout-definitive-<switches' SHA-1>-<decomp SHA-1>.json.gz` (both cut to 12 digits; the decomp SHA-1
is the export's as the installer works it out: the record's own `decomp_sha1` is the builder's copy's, the export's
decomp/ with the layer's generated `include/banks_map.h`, which `bundle.py` works out again with SF3Sync's own
`recipes._tree_sig` before it ships a record, and refuses a record of another decomp/).

**Which build the step runs** (`banks.py choose_build`):
1. the builder's plan for the template (its switch list, from the install's discs: the switches can follow the discs, see
   below), worked out by the export's own `server.make_plan` in a child process;
2. a layout record for that template, switch list and the pipeline's decomp/ SHA-1, looked for in the bundle's
   `sf3sync_src/layouts/` (beside the export's folder) and in every `--layouts DIR`: the decomp by the name, the switch
   list by the record's contents (the builder checks it again): found, the **data-only** build runs (no compiler
   looked for);
3. none found (or the template turns on a switch the data-only build can't make yet: BATTLE_PREP, SF3Sync's O160), the
   **normal** build runs where the compiler is (SF3Sync's `tools/decomp/hybrid.py`: `SF3_SH2_TOOLCHAIN`, else its fixed
   folder); it also writes its own layout record beside the image (`pipeline/banks/layout-*.json.gz`), which a bundle
   can carry (`bundle.py build --layout`);
4. neither: the step stops with a plain message ("the scenario banks can't be made on this computer: this installer has
   no layout record for the definitive template's switches and this SF3Sync version ..., and the SH-2 compiler a full
   build needs is not here. Use the installer bundle made for this SF3Sync version ..., or install Scenario 3 alone").

The record's `banks.build` says which ran, with the record's name and SHA-1 or the normal build's own record. The
composition is the same for both (the builder's record `.sf3sync.json` has the normal format; in a data-only build the
scenes' entries say `packed` with no map, which the composition does not read).

**One record for originals and translated discs.** The builder's plan for the Definitive template comes from the template and
its settings; for c77cddca it is the same 110 switches with the original discs, with the translation images linked (the
pipeline's discs are then the translated ones) and with no discs given (checked with `banks.plan_switches`). It can follow
the discs in principle: an image given for the wrong slot (the PD's translation as S1, found while testing) has no S1
opening film and turns FILM_OPEN_S1 off, which would need another record. (The record holds link maps; the translation's
19 engine values are compiled into the Saturn code as constants, so a record made from translated discs and one made from
originals could differ in a function's size without the data the bank step writes changing: not compared yet.)

**The ports step once.** The builder's from-disc key equals the installer's `pipeline:ports` key for the same S3, S1 and
S2 (SF3Sync's request 37: a folder made without the PD is reused with it too), so the builder's run says "The scenario's
files made from your discs are ready from an earlier build" and converts nothing again.

**Measured** (28 Nov 2026, `Work/sf3pc/bdata/`, the c77cddca export, the window driven through its API with 4 builder
workers; the owner's original S3, S1 (US) and S2 with the translation's images linked, so the builder's discs are the
translated ones):
- *the normal build* (the worktree's installer, the compiler there, no record): 3,076 s in all (`pipeline:ports` 342 s, the
  builder 2,540 s, the composition 11 s, the record about 2 minutes); 25,152 files, 3.4 GB. It left its layout record
  beside the image (105,223 bytes, 50 files);
- *the bundle* (`bundle.py build --whole-export --layout` that record): 1,826 files, 47.9 MB, 18.3 MB zipped; the record
  in `sf3sync_src/layouts/layout-definitive-d31b2c4b2008-e2190801b69e.json.gz`. `bundle.py build --record-layout` with the
  same three translated images (its own normal build in its own builder data folder, 2,185 s) made the same record, all
  50 files equal: the record is reproducible. From the three original discs alone it stopped in SF3Sync's S1 port
  ("X5ASPI_2.BIN: ported bank too big (65960)"): an S1 from the original disc needs the translation linked;
- *the data-only install from the bundle* with `SF3_SH2_TOOLCHAIN` (and `SF3_TOOLCHAIN`) naming a folder that does not
  exist: **1,223 s** in all (`pipeline:ports` 363 s, the builder 732 s data-only, the composition 6 s, the record under a
  minute); 19,405 files, 2.7 GB (no compiled work folder). The builder's run said "The scenario's files made from your
  discs are ready from an earlier build": the ports step's folder (key 8ee63cb5...) was taken, nothing converted again.

**Against the normal build.** The two images (SF3Sync's `dataonly_compare.py`): 3,494 data files equal, the one known
difference (VOICE.DAT), 680 code files (stand-ins) not compared. The two installs (every file under `banks/` and `S3/`
by SHA-1): 2,672 of 2,688 equal. The 16 others: S1's VOICE.DAT (the known difference); `_disc/system.bin` and
`layout.txt`, which follow from its size (every later extent moves; the UNIT lines' CRCs of the files below); and files
made from the builder's code files: the layer `_BANKL` (the stand-in: its magic, which is all the program checks), the
Campaign select and the two Bestiaries (zeros for the code; their five data blocks, the `BLOCK` bytes the program copies,
are equal), and nine modules with the bank step's data. In those nine the data-only install holds the bank step's bytes
and the normal one does not: the composition copies what the bank step changed against the build it started from, and
where the bank step wrote a byte the relinked build already had there (the first byte of X002's and X003's appended
tables, `00` as a relinked nop's high byte: X002 0x31DC, X003 0x3E04, X011, X021, X026, S1's X008, S2's X014; S2's X019
0x3F9E `1414`), the normal install keeps S3's original byte. The data-only stand-in is S3's original module, so the
comparison there is against the original and every byte the bank step wrote is taken. (The other eight bytes: alignment
padding inside S1's transplanted X007 code, never run.) So the data-only install is the right one in all nine; the
normal path's overlay is a known issue (`Work/sf3pc/bdata_report.md`).

## The bundle (embedded Python)

`tools/installer/bundle.py` assembles the installer as one folder that runs with no Python installed (prototype, 26 Nov
2026; report `Work/sf3pc/bundle_report.md`). The pipeline starts its steps as `sys.executable -I script.py`, so the
bundle needs a real `python.exe`: python.org's **Windows embeddable package** (3.14.2, 64-bit, SHA-256 checked, python.exe
Authenticode-signed by the Python Software Foundation), copied and never run from its download folder.

    python -I tools/installer/bundle.py tracer TRACE_DIR --embed UNPACKED
    (a full install with TRACE_DIR/python/python.exe: the same arguments the proof below uses)
    python -I tools/installer/bundle.py build OUT --embed UNPACKED --export SF3SYNC_ROOT --trace TRACE_DIR/log [--zip FILE]
                 [--whole-export] [--record-layout --disc S3=IMAGE --disc S1=IMAGE --disc S2=IMAGE [--layout-work DIR]]
                 [--edition ID ...] [--layout [TEMPLATE=]RECORD ...] [--art DIR | --public]
    python -I tools/installer/bundle.py exe OUT_EXE --export-name NAME [--icon ICO]

`--art DIR` (11 Dec 2026, art1) puts the owner's art into `OUT/art/` and makes its icon sf3pc-launcher.exe's; `--public` is a
bundle to publish and refuses `--art` ("The art", under "The front door").

Nothing is listed by hand: the tracer's `sitecustomize.py` records, for every process of the install (the pipeline's child
processes too), the files opened and the modules imported; `build` copies exactly those. A module the run imported from
its cached bytecode counts as its source (the bundle has no cache). The case of a file name is the disk's: the builder
hashes names as they are (`workdisc._tools_sig`), so a lower-cased copy gave another from-disc key (found by the first
proof run).

    OUT/python/       the package (python.exe, the DLL, the stdlib zip, the extension modules the run imported);
                      python314._pth: python314.zip, ., ..\installer (no `import site`: no user site, no
                      PYTHONPATH/PYTHONHOME, no registry; the installed Python is not looked at)
    OUT/installer/    sf3install.py, discid.py, folderdisc.py, known_discs.json
    OUT/sf3sync_src/<export>/   the pipeline's files (tools/, data/, decomp/, emu/): 925 files. In the folder name an
                      export has, where `pipeline_identity` reads its name from, so the record says `export: 06db4e78`
    sf3install.cmd    sets SF3SYNC_ROOT and runs `python\python.exe -I installer\sf3install.py %*`
    sf3pc-setup.cmd, sf3pc-launcher.exe   (later) the window: "The window", and "The launcher exe" (no console window);
                      since 11 Dec 2026 they start the one app instead: "The front door"
    OUT/art/          (with --art, 11 Dec 2026) the edition cards' pictures, the Link step's painting and the app icon:
                      "The art", under "The front door"
    NOTICE.txt        the package's LICENSE.txt (PSF licence, Microsoft distributable-code conditions, bzip2, libffi,
                      Zstandard, Apache-2.0 for OpenSSL, Tcl/Tk), MANIFEST.txt: size and SHA-1 of every file

What it holds: 949 files, 37.3 MB unpacked, 14.2 MB zipped (first prototype; with `--no-decomp`: 221 files, 21.0 MB, 10.6 MB zipped) (the package alone: 21.8 MB, 12.0 MB). Dropped as not imported
by any process of the full install (a measured fact of that run, not a proof for every use): the extension modules
_asyncio, _ctypes, _decimal, _multiprocessing, _overlapped, _queue, _remote_debugging, _socket, _sqlite3, _ssl, _uuid,
_zoneinfo, select, unicodedata, winsound, and the DLLs only they load (libssl, libffi, sqlite3). The stdlib zip stays whole.
Biggest parts: `decomp/` 16.4 MB (3.5 MB zipped), which the pipeline only *reads to hash* into the record's
`decomp_sha1` (`recipes._tree_sig`); python314.dll 6.8; libcrypto 5.2 (only `_hashlib` loads it); the stdlib zip 4.1.

**Proof (26 Nov 2026).** Install of the translation's four images with the translation's patch folder and `--pipeline`
(identify, files, `pipeline:ports`, `pipeline:pd`, record), `python.exe` of the bundle, environment with no PYTHONPATH,
PYTHONHOME or user site and neither Python on PATH: exit 0, 11,011 files, 1,678 MB, from-disc key
`2a6fb09c565ddef1f48e3735` as the installed-Python run's, every one of the 11,011 recorded SHA-1s the same (the
differences are the run's clocks, its install folder's name inside the xlate JSONs, the stamp files' times). `verify`
passes.
The pipeline's steps write `__pycache__` folders into their own tree (they run `python -I`, not `-B`): 10 appeared in the
bundle's `sf3sync_src` after the proof, outside the recorded files and the key. A read-only install location would
need `-B` on those steps (SF3Sync's `jobs`/launch code) or a cache folder: an open point for the install location.

**Follow-up (26 Nov 2026, `bundle2`; report `Work/sf3pc/bundle2_report.md`).**
- *No bytecode.* The installer sets `sys.dont_write_bytecode` and `PYTHONDONTWRITEBYTECODE` for itself and `sf3install.cmd`
  runs `python.exe -I -B`. The pipeline's steps run `python -I`, which ignores the environment, so the bundle's python has
  a `sitecustomize.pyc` (`sys.dont_write_bytecode = True`, shipped compiled so its own first start writes no cache) and its `python314._pth` now has `import site` (with `-I`: still
  no user site, no PYTHONPATH). No `__pycache__` appears in the bundle.
- *No decomp/.* `bundle.py build ... --no-decomp` leaves `decomp/` out (except `decomp/include/options.h`: SF3Sync's `app_paths` takes a
  tree for a repository only with it) and writes `sf3pc_bundle.json` into the export's
  folder with `decomp_sha1`, worked out from the whole export by `sf3install.decomp_sha1` (the same `recipes._tree_sig`).
  `pipeline_identity` hashes `decomp/` when the tree has it and reads that file when it does not; with neither it stops.
- *Expat notice.* `build --expat FILE` appends Expat's licence (MIT; pyexpat) to NOTICE.txt under its own heading. The file is
  CPython tag v3.14.2 `Modules/expat/COPYING` (1,144 bytes, SHA-256 122f2c27...9534), fetched once with the owner's approval
  to `Work/sf3pc/downloads/cpython-3.14.2-expat/COPYING`; it is not in the repository, `build` reads it.
- *Other notices* (30 Nov 2026, [LICENSES.md](LICENSES.md)). `build --notice TITLE=FILE` (repeatable) appends a licence text the same way, under an index at the top of NOTICE.txt. `release.py` passes four from the toolchain folders: SDL3's, the MinGW-w64 runtime's (statically linked; its notice is required in a binary), LLVM's `LICENSE.TXT` (libc++, libunwind, compiler-rt) and zlib's. A missing file stops the release. (Until 10 Dec 2026, branch `lexe`, release.py held the list but never passed it: the release bundles before then, up to `SF3PC-setup-7ef59ea8-353f088`, have Expat's notice only.)

### Saturn images in the setup (22 Dec 2026, branch `sat-images`; the owner's A2, SF3 Decomp's `fixed-paths-2`)

The one app builds Saturn images too, from the setup's own export. A setup then carries what that build runs:

- **The compilers: `saturn_toolchain\`** (`sh2eb-elf\`, `m68k-elf\`, `mingw64\bin\`). SF3 Decomp's `tools/build_paths.py`
  is the one place a build finds its compilers: a variable (`SF3_SH2_TOOLCHAIN`, `SF3_M68K_TOOLCHAIN`, `SF3_MINGW_BIN`), else
  `<the folder above SF3PC_INSTALLER>\saturn_toolchain`, else the developer's folders unless `SF3_NO_DEV_TOOLCHAIN=1`.
  `release.py`'s `step_toolchain` runs the export's `tools/build_paths.py copy SETUP\saturn_toolchain --from-this-pc` (the
  export's list `tools/saturn_toolchain.json`: every file's size and SHA-1 checked), then asks `build_paths.py --json` with the
  setup's environment that each set comes from the setup. An export before `fixed-paths-2` has no list: the release stops,
  unless `--no-saturn-toolchain` (a setup that builds no Saturn image).
- **The environment.** `front.py` sets `SF3PC_INSTALLER` (as before) and `SF3_NO_DEV_TOOLCHAIN=1`, so a setup takes only its
  own copy, also on the developer's computer. Nothing in a setup sets the toolchain variables (one would win over the
  setup's folder); the smoke test's app starts with them removed.
- **The compiler check for the banks step** (`banks.toolchain`, used by the layout records and `setup_core`): it asks the
  export's `build_paths.py --json` for the `sh2` folder. An export before `fixed-paths-2` is read as before (`SF3_SH2_TOOLCHAIN`,
  else the folder hybrid.py's `TC` line names).
- **numpy** (the Definitive's compact films, the export's `tools/video/cinepak.py`): `bundle.py build --site DIR` copies DIR's
  packages into `python\site-packages` (no `__pycache__`) and names that folder on `python314._pth`. `release.py --site`
  defaults to `Work/sf3pc/downloads/numpy-2.4.1-cp314-win_amd64/site` (numpy 2.4.1 for Python 3.14, 64-bit: `numpy`,
  `numpy.libs`, `numpy-2.4.1.dist-info`, copied from a Python 3.14 install on 22 Dec 2026, not downloaded); `site_check`
  checks the wheel tag and every file against the package's RECORD, and numpy's licence (its dist-info's
  `licenses\LICENSE.txt`, which also holds OpenBLAS's, LAPACK's and the GCC runtime's) goes into NOTICE.txt. 52.9 MB.
- **The whole Python.** `bundle.py build --whole-python` keeps every file of the embeddable package. The trace proves what an
  install imports, and an image build runs about a hundred processes of the builder that no install trace saw; the
  extension modules a trace drops are about 3 MB.
- **The compilers' source: `SF3PC-toolchain-source\`, beside the setup folder** (22 Dec 2026; the lead's choice A of PC
  Native's source offer plan). The GPL and the LGPL ask for the corresponding source with the programs, so the folder goes
  wherever the setup goes. `release.py`'s `step_toolchain_source` (`toolchain_source.py`) writes it after the toolchain step:
  - the GNU archives that SF3 Decomp's `tools/build_toolchain_sh2.sh` and `tools/drv68k/build_toolchain.sh` unpack (their
    SHA-256 equal to the SH-2 script's pins);
  - MSYS2's source package of every package a shipped DLL comes from, with its `.sig`. Which package: the one that owns this
    PC's MSYS2 file of the same name and SHA-1 (MSYS2's package records, `var\lib\pacman\local`). Each archive is checked
    against the `SHA256SUMS.txt` it was downloaded with, and each `.sig` with MSYS2's `gpgv` and keyring (the key not in
    `msys2-revoked`);
  - `BUILD_INFO.txt` (the SH-2 set's build record; this PC's folders become `<prefix>` and `<build>`), `README.txt` (which
    shipped file comes from which archive under which licence, and how the programs were built) and `SHA256SUMS.txt`.
  It also adds a section to `SOURCE.txt` (the archives and their SHA-256; `saturn_toolchain\SOURCE.txt` gets the same) and to
  `NOTICE.txt` (the same file table, and every licence text besides the GPL: what each package installs under
  `mingw64\share\licenses`, or for GMP, MPFR, MPC and isl the text read from the upstream archive in their source package: one
  member of a fixed name, with a byte cap, never unpacked). The archives are copied byte for byte; a shipped file with no
  known source stops the release. `--toolchain-src SRC` names where this PC keeps them (`SRC\m68k_src`, `SRC\msys2_src`; default
  the `downloads` folder beside the export's MSYS2).
- **The release check** (`toolchain_source.check`): `release.py --check SETUP` on its own, after the source step, and before
  every smoke. It fails when the folder is not beside the setup, when a file is not the one its `SHA256SUMS.txt` names or is
  not listed, when `SOURCE.txt` names an archive the folder doesn't hold, or when a text (`README.txt`, `BUILD_INFO.txt`,
  `SHA256SUMS.txt`, the `SOURCE.txt` sections) names a drive path, a Users folder, an e-mail address or this PC's user name.

Checks: finding 65 of the installer's suite (stand-ins for the export's `build_paths.py`, the package and the wheel), and
finding 66 (the source folder, its gaps and the release check, on a stand-in MSYS2 and archives). The
whole chain (a setup's one app building the owner's Definitive) is the release's acceptance check once the pin holds
`fixed-paths-2`; the decomp side proved the same build from the 37-file copy alone (its sat1 handover, 22 Dec 2026).

## The window (27 Nov 2026, branch `installer-gui`)

Since 11 Dec 2026 (branch `fd1`) the bundle's exe and .cmd no longer start this window. They open the one app instead:
"The front door" below, which also lists what still uses this window.

The owner's decision (DECISIONS.md, round 5): a short wizard in the SF3Sync builder's style. Since 27 Nov (branch `gui3`,
report `Work/sf3pc/gui3_report.md`) it installs S3 alone (quick) or S1, S2 and S3 together (the pipeline and the banks
step; "The banks" above); the PD is listed as recognised, not installable yet (it is not in the banks). Code:
`tools/installer/gui/` (`server.py`, `static/`, `text/`); first report `Work/sf3pc/gui_report.md`.

    python -I tools/installer/gui/server.py [--no-open] [--port N] [--program EXE] [--discs DIR] [--install DIR] [--saves DIR] [--pointer FILE|none]
    (the window installs portable by default: "Portable installs" below)
    sf3pc-setup.cmd      (the bundle's launcher: the same, with SF3SYNC_ROOT set)
    sf3pc-launcher.exe   (the same as the .cmd with no console window: "The launcher exe" below)
    python -I tools/installer/gui/server.py check        (the wording file against the code)

**Technology, as the builder's:** a local server (`http.server`, 127.0.0.1, a random port, a per-run token on every `/api` call (GET included, except the wording) and a
Host check) and a page of HTML, CSS and JS (ES modules). `server.py` opens it in an Edge or Chrome app-mode window
(`--app=URL`; found under `EdgeCore\<version>` or `Program Files`) else the default browser, and ends when the window has been
closed for 15 minutes with nothing running (or by "Close setup"; refused while a job runs). `--no-open` starts the server only (tests: the address is printed).

**Reused from the builder, read from SF3SYNC_ROOT and never copied into SF3PC** (`/static/...`, an allow-list of four files):
`tools/builder/static/css/builder.css` (the whole look: app bar, wizard header and footer, gold headings, panels, badges,
meters, callouts, light and dark themes), `img/icon.svg`, `js/dom.js` (`h`, `icon`, `toast`) and `js/wording.js` (the
wording loader, which asks `/api/wording`). The wizard's own script (`static/app.js`) and 60 lines of added styles
(`static/setup.css`) are SF3PC's. The bundle carries those four files because the trace run served them.

**Wording:** `gui/text/wording.xlsx`, the builder's format (sheet "Wording", Key | Where | Text | Notes), `wording.txt` its
sorted mirror for readable diffs. The server reads the xlsx with the standard library (the bundle has no openpyxl) and the page
fetches it through `/api/wording`; `server.py check` lists keys the code uses that the file lacks and the reverse. (Differences
from the builder: no `wording.py` import, so the window does not depend on the builder's private functions; the file is the
window's own.)

**Pages:** 1 *Your discs* (since 27 Nov, branch `discpage`, report `Work/sf3pc/discpage_report.md`: the SF3Sync builder's Discs tab, which the
owner asked for: "link discs individually with paths displayed"). **One card per slot** (Scenario 1, 2, 3, Premium Disc), each with
the slot's name and what it expects ("the US release, MK-81383 version 1.001", the builder's wording), a **badge** (Ready, Not
chosen, Not found, Not this disc, Another scenario, Other version, Translated release, Not a dump setup has seen, Recognised-not
installable yet for the PD, Needs Scenarios 1, 2 and 3 together), the **full path in a box with Browse** (typed or chosen; the
box is checked when it changes, `sf3install.py identify` on that one file: header and hash recognition) and, once identified, the
builder's details list: what it is, product code, version, which form (original or the English translation's image), language,
size. **Per slot either the original disc or the translation's image** is the install source (a translated image: badge
"Translated release", its code never run, "Translated discs as install sources"). *(9 Dec 2026, the owner: the card's second
path row for a translation image beside an original, "English translation (optional)", sent as `linked`, was "unnecessary
clutter" and is gone. `sf3install.py --linked` stays for the checks; "Carry on" still sends the links an existing install
was made with.)* A **Translation patch folder** card works the same way (the Patches folder or the one above it; `/api/patch`
counts the items with a `metadata.json`; sent as `translation` = `--translation`, recorded with the install). Its Browse is
Windows' own Explorer-style dialog in folder mode, like the disc boxes' (9 Dec 2026, the owner: the old folder tree was
"awkward"; `server.py` `PICK_CS`, the tree only if that dialog can't be made); every folder Browse of the window uses it.
**Find discs in a folder** is a helper below the cards: it looks through the folder (`/api/scan`, the `.cue` files two levels
down) and fills only the slots whose path is empty (the translation's image, else the original: with the link box gone the
image is the only way to English text until the shared pipeline builds an original disc with the Patches folder's text),
never one the player set, and lists each image with where it went. What the slots mean for the install: S3 alone is the quick
install; S1 and S2 install only together with S3 (the banks), so they show "Needs Scenarios 1, 2 and 3 together" until all three
are linked, and each ready card has "Install this scenario" (unticking S1 or S2 unticks both, unticking S3 leaves nothing
installable; so S3 alone with all three linked is one untick away). The PD is identified, never installed. A panel below the cards says
what the linked slots will do (size, time) before anything starts: all three about 3.3 GB when finished, up to 4.5 GB of free
space while the builder works, the first install about 20 to 35 minutes (measured, data-only: 20 to 32 minutes; 46 minutes before the data-only build); S3 alone
about 0.45 GB, under a minute. The chosen paths live in the page's state (`S.slot`, `S.patch`), so going back to the page shows
them as they were. Wording keys `ui.discs.*` and `ui.plan.*` (wording.xlsx and its mirror); `server.py check` is clean.

**A .cue or an .iso only** (26 Dec 2026, the owner's request; the R9 hotfix): the disc file window (`pcapp/dialogs.py`
`pick('disc')`, setup's page and the Builder's) lists `*.cue` and `*.iso`, with no all-files row. A typed or pasted path to
another type (a track's `.bin`, an `.img`, a `.chd`) is refused at once with a plain message (`setup_core.disc_refusal`:
`msg.disc_type`, or `msg.disc_type_cue` naming the `.cue` in the same folder whose FILE lines name that `.bin`; the card's
badge `ui.discs.wrong_type`): setup's `/api/scan` and pcapp's `/api/pc/identify` answer `refused`, pcapp's Install and Update
refuse one (`refuse_disc_types`), the Link step's PC detail says so (`disc_types`, `pcapp.disc.refused`) and no Update is
offered for one. A saved link to a `.bin` moves to that `.cue` (`setup_core.saved_disc`): setup's Carry on takes the record's
links that way (`existing`: `page_discs`, `page_linked`; one with no such `.cue` is left out, `dropped`: its slot asks for a
new file, `ui.discs.saved_dropped`, and the page opens on the discs step), and the Builder's saved links move once a start
(`pcapp.app.migrate_saved_discs` at attach, `pcapp.disc.moved`; one with no such `.cue` stays for the Saturn side and the PC's
detail refuses it). The install's record is not changed: an install made from a `.bin` goes on working, and its moved link is
the install's disc (`same_disc`: no Update). `sf3install.py`'s command line and the tests still take a `.bin`. The folder
search ("Look for discs in a folder") finds `.cue` files as before, not `.iso` files. Finding 71.

**Fixed cards (8 Dec 2026, the owner: "can it have fixed window sizes/positions for the discs as with the Saturn builder?
The windows per disc currently move around after adding a disc").**
- **Why the cards moved:**
  - they stood in one column;
  - a card grew when its disc was recognised (the details, the link part and the tick box appeared);
  - the plan panel appeared above the first card.
- **Now the cards keep their place and size:**
  - they sit in the builder's grid, two columns (Scenario 1 | 2, Scenario 3 | Premium Disc, the patch folder across both);
  - every card draws the same parts in every state;
  - the details are dashes until a disc is recognised;
  - the link part is greyed until it applies, with a line saying why: `ui.discs.link_wait`, `ui.discs.link_not_needed`;
  - the tick box is greyed when it does not apply;
  - messages sit in a box of fixed height that scrolls;
  - line counts are fixed: the heading's text 3 lines, "What it is" 2 lines, the other facts 1 line with "…" and the whole
    text as the tooltip;
  - the plan panel is below the cards.
- **Measured** at the window's size (1120 x 780): all four slots plus their links filled by the folder search, every card the
  same position and size as on the empty page.
- Below 720 dots of width the grid falls back to one column.
2 *Where to install* (the
folder, the size the plan needs (those estimates, not the discs' sizes) against the drive's free space, and the "Don't make this my default install" tick, which
passes `--pointer none`). 3 *Your saves* (optional: files or folders of emulator or Saturn saves, `saves import --plan` shows
each save as new, the same, or a clash; a clash asks, default keep, replace keeps the old as `NAME.<date>.sf3sav.bak`). 4 *Installing* (`install
--progress` (with `--pipeline` when S1 and S2 are ticked), then `saves import --replace-names ...`; stages and a bar from
`@progress` lines, the time the run has taken, the engine's own lines under
"Show the details", its last lines and a Try again button on a failure: the install resumes). 5 *Ready to play* (what was
done, Play: the program started with `--install-pointer FILE` when the pointer was written, else with the install folder).

**Progress of the long steps** (`gui3`). `install --progress` prints `@progress STEP DONE TOTAL [TEXT]` lines; without
`--progress` the output is the engine's plain lines, as before. The steps: `files:S3` (every 20 files); `pipeline:ports`
(each plain-English step of the builder's from-disc preparation, of 4: checking, S1's port, S2's port, the data tables;
`sf3install.EchoJob`); `banks:build` (each stage line the builder's Definitive run says, `STE` lines, TEXT its own words; the run
says 16, so "stage N of about 16", the total growing if it ever says more; `banks.run_builder`); `banks:files` (the
composition's files, every 100; `banks.compose`). The window shows one row per stage, the running row's bar with its text
under it, and the elapsed time (the server's job `elapsed`); the engine's own lines stay under "Show the details".

**A failed step (`failfix`, 27 Nov 2026; `Work/sf3pc/failfix_report.md`).** The owner's first full install failed in the banks step after
1847 s (the builder's own "the items' text is 1600 bytes, X003's room 1568") and the window then said "Failed to fetch": the
local server had ended. The old rule ended it 25 s after the page's last ping once no job was running; a hidden or minimised
window's timers run about once a minute, so the ping was stale at the moment the long job ended. Now: any request counts as the
page being there; the server ends after 15 min (`IDLE_S`; `SF3PC_IDLE_S` sets it for tests) with no request and nothing running,
and after 12 h when the last job failed or was stopped (the window is waiting for "Try again"). The page pings again the moment
it is shown. If the server is gone anyway, every page says so in one banner ("Setup's helper stopped. Close this window and start
sf3pc-setup.cmd again: it carries on where it stopped."), never the browser's "Failed to fetch".
*On a failure* the Install page shows the engine's own `failed:` lines, the builder's BAD line and the line before it (the engine
prints them as `builder said:` lines, `banks.run_builder`), the log file's full path (`log file:` line, printed by `sf3install.run`)
and an "Open the logs folder" button. *Try again* carries on in the same run: the engine resumes (steps done are kept), the stage list
shows progress again, the details keep every attempt (a "----- Attempt n -----" line), and the earlier attempt's cause stays
under "Attempt n (earlier)". *Restarting setup over a partly done folder:* `/api/existing` reads the folder's install record; when a
step failed or never ended, page 1 (the default folder) and page 2 (the folder as typed) offer "Carry on": it fills the discs, the
translation, the kind and the folder from the record and goes to the saves page, whose button then reads "Carry on" and resumes. A
finished install is not offered. Starting an install over a partly done folder without using the button resumes as well (the
engine's record). *Test hook* (never set in real use): `SF3PC_TEST_STEPS` is `ports=stub,banks=fail` (or `banks=stub`), or the path
of a file holding that text, read at each run: `banks=fail` runs a stand-in builder that prints the real failure lines and exits 1;
`stub` makes the step finish at once with a placeholder.

**Engine additions** (`sf3install.py`; nothing else of the engine changed): `identify IMAGE...` (one `@disc {json}` line
each); `install --progress` (`@progress STEP DONE TOTAL` every 20 files); `saves import --plan` (each save the files hold,
imported by the program into a scratch folder and compared with `--saves`: `@save {json}` lines with `state` new, same,
differs or also) and `saves import --replace-names DEVICE/NAME...` (the import goes into a scratch folder inside `--saves` first;
only a finished import is merged in: each save named is replaced and the old one kept as `NAME.<date>.sf3sav.bak`, never over an
earlier backup; the other clashes keep the old; a failed or killed import changes nothing). The window drives
only these and `install`; it holds no install logic.

**Folder and file dialogs without tkinter:** the embeddable Python has none (and `_ctypes` is not in the bundle). `server.py`
runs Windows PowerShell 5.1 (on every Windows 10 and 11) with an inline script (`-EncodedCommand`) that shows
`System.Windows.Forms.FolderBrowserDialog` or `OpenFileDialog` on top of a hidden topmost owner window and writes the chosen
paths to stdout. Every path box can also be typed or pasted into. (The folder dialog is Windows' older tree style; the modern
Explorer-style one needs a COM interface declaration through `Add-Type`, a later polish.)

**Bundle:** `bundle.py build` writes `sf3pc-setup.cmd` next to `sf3install.cmd` when the trace holds the window's server (and,
since 10 Dec 2026, compiles `sf3pc-launcher.exe` beside it: "The launcher exe" below). The
trace is a run of the window's server under the tracer's python (`bundle.py tracer`), so `_socket`, `select` and the other
modules `http.server` needs are in the bundle because they were imported. The game program (`sf3pc64.exe`, SDL3.dll) is not in
the bundle: `--program`, `SF3PC_PROGRAM`, or beside the installer folder, as for `saves import`.

**The banks step in the bundle (`gui3`).** A trace does not list what the builder needs: it takes a copy of the project's code
with `shutil.copy2` (no audit `open` event) and starts native tools (the compiler reads the C sources), so a bundle made from
a trace of a full banks run stopped in the builder at "Taking a copy of the project's code" (a `tools/decomp` file missing).
`bundle.py build --whole-export` takes every file of the export (1,766 files, 47 MB with the Python) instead of the traced
ones; the Python's extension modules still come from the trace, which was a full window install with the banks step
(`bundle.py tracer`, then the window's server under it driven through its API: 25,143 files). `--no-decomp` leaves the C
sources out, so it can't run the banks step; it stays for the S3-only install. Not in the bundle and not in the export: the
SH-2 compiler (`Toolchain/sh-gcc-14.2.0`, a fixed path in SF3Sync's `tools/decomp/hybrid.py`). Since `bdata` (28 Nov 2026)
it isn't needed: the bundle carries the banks step's **layout records** in `sf3sync_src/layouts/` and the step runs the
builder's data-only build ("The banks", "Without the SH-2 compiler"). `build --record-layout` makes the records on the build
machine: one normal build with the compiler per edition the PC offers (since 11 Dec 2026: each template of the export's
catalog whose base, `preset_of` or else its id, is `definitive` or `base-edition`, the page's `pcOffered`; Enhanced is a
preset of the Definitive and installs its banks; `--edition ID` names them instead), from the `--disc` images (the
pipeline's: the translation images when the install links them), in `--layout-work/<template>` (default `OUT.layout_work`,
each its own builder data folder); `--layout [TEMPLATE=]RECORD` ships one made before (a normal banks step leaves one in `FOLDER/pipeline/banks`). Each is
checked against the export's decomp/ SHA-1 (the installer's own `decomp_sha1`) and named for the template, its switch list
and that SHA-1; a record is a few dozen text files of link maps, no game data. A record is needed per switch list the
bundle is for (one covers the original and the translated discs alike: "The banks").

**Measured (27 Nov, `Work/sf3pc/gui3/`):** the window from the bundle on the owner's discs, S1+S2+S3 with the translation linked,
4 builder workers: 41 minutes (ports 8 min, the builder about 30, the composition 10 s, the record about 1 min), 25,127 files,
3.3 GB; Play starts the game: logos, title, then the Campaign select (Synchronology, Scenario 1, 2, 3 ...). The builder
converts S1 and S2 from the discs again inside its own run (its from-disc key differs from the `pipeline:ports` step's), so
the ports work is done twice on a fresh install (about 7 minutes).

**Later:** the pages are plain forms with big targets, a tick, a path, a button, so a controller-first launcher (P9, Steam
Deck) can follow: the same server and API, another front.

**Release script (29 Nov 2026):** `tools/installer/release.py EXPORT OUT [--layout RECORD | --disc S3=.. --disc S1=.. --disc S2=..] [--smoke --discs owner-us|owner-linked [--carry-on FOLDER]]`
builds the program, makes or takes the layout record, bundles `OUT/SF3PC-setup` (overlaying the current installer over the
bundled one, so the trace's installer paths don't matter) and, with `--smoke`, installs from a disc set and runs the play
checks. Run `release.py --help`; the time estimate in the window is 20 to 35 minutes (measured data-only: 20 to 32).

`--setup BUNDLE` reuses a bundle made before (no build, no bundling), to run the smoke again in a fresh OUT. Since 11 Dec
2026 the smoke installs through the one app's install call ("The front door"); `--no-play` stops after the install.

**Known issue (29 Nov 2026):** `--smoke --discs owner-us` on SF3Sync export 940e0803 stops in the banks step (`X1BTL107.BIN 0605E814: 0x22f, 1 mov.w: not the S1 item site expected`): the builder's data-only path does not accept the original US S1 there, while the same discs pass the normal build. It is the builder's to fix (reported to SF3Sync as request 44), not the installer's; `owner-linked` is the smoke that passes meanwhile.
SF3Sync's answer (30 Nov, branch pcr40b-check 3bd6f75c, not on main yet): it was not the data-only path. The S1 port took S1's
new items from a NAME comparison with S3, and the original US S1 names about 100 items differently from the translated S3, so
it made 102 new items instead of 12 (the ruin map 0xEA became 0x22F). The normal build did not stop only because X1BTL107 is
relinked; its other S1 item ids (treasure, drops, shops, gear) were very likely wrong for the original US S1 too, so installs
from an unlinked US S1 before that fix should be redone. Installs whose S1 is the translation image (`translated_release`
names S1) are not affected. The fix (`tools/port/item_remap.json`, ids only) needs nothing from the installer. Also on that
branch: `build.py definitive --check` (the installer's preflight, to be wired in when it reaches main), and a new open item
O179: the three ORIGINAL discs (US S1, JP S2 Rev A, JP S3) stop at the specials block (S2/S3 specials matched by name).

**Data-safety fixes (29 Nov 2026, `Work/sf3pc/installer_review.md` findings 1-7, 11, 13, 15, 16, 17; checks:
`tools/installer/tests/test_installer.py [--installer DIR]`, no disc data):**
- *The folder.* `install` (and the window's `/api/install`) refuses a drive root, and a folder that holds other files and has no
  install record (`shared.folder_problem`), before writing anything. It deletes only what its record lists: with no translated
  image linked it removes the `translation\trv_<slot>.json` files the record names, not the folder (it may hold the player's own
  patcher). Nothing is placed in the folder before the discs are identified.
- *The images* are identified on every `install` / Try again / Carry on (the stamp cache keeps it cheap), then each step's inputs
  are compared: a translation image patched again in place is a changed input.
- *A changed disc set* (other images, a slot dropped, the pipeline left out): the outputs and record entries of the steps no longer
  planned are removed first (`S1/`, `S2/`, `banks/`, `pipeline/banks`, `pipeline/from_disc`, `pipeline/pd`, the scenarios and
  files in the record), so the program does not start from an older, bigger install.
- *`upgrade` with an image away* passes the recorded images that are not there to `install` as unchanged (their sources, steps and
  scenarios stay); a step that has to run again and needs that image fails with "put it back and run again".
- *Sector sizes.* `cue_tracks` takes each data file's sector size from the file (sync pattern: 2,352, else 2,048) so a cooked `.iso`
  keeps all its sectors; a bare `.bin` with more sectors than its volume holds (data and audio together) stops with "choose the .cue".
- *Failures.* A step that raises an `OSError` (disk full, a drive taken away, a file in use) is recorded as failed with a sentence
  ("not enough space on X:", "can't read ...: was the drive removed?"); a `SystemExit` inside a step is recorded failed, not left
  `running`; any other unexpected error is a failed step too. A program that is running from the folder: "close SF3PC and try
  again" (the program is placed after identify). A translated Scenario 3 with no unit table stops, as the linked form does.
- *Text.* `sf3install.py` writes UTF-8 (`backslashreplace`) and the window starts it, and the PD port, and the builder, with `-X utf8`;
  the pointer and the log file reach the window as `@json {...}` lines (`job.facts`), not parsed from text.
- *The kind* of a record with none is `per-user`, read by `shared.record_kind` in both the CLI and the window.
- *The banks stamp* is written through `.part` and `os.replace`; one that cannot be read counts as none.

**Window, locking and path fixes (29 Nov 2026, review findings 8-10, 12, 14, 18-24; checks: the same `test_installer.py`):**
- *The window's local API* (`gui/server.py`). Only `/api/state`, `/api/wording`, `/api/job` and `/api/ping` answer a GET (a GET must change
  nothing: any page in the player's browser can make it send one); everything else is a POST. Every `/api` call carries the per-run
  token in `X-SF3-Token` (the page's `call()` sends it on a GET too), and a call without it is a 403 before anything else. The one
  exception is `/api/wording`: the builder's own `wording.js` asks for it before it can know the token, and it is only the page's text.
  Unknown POST paths are a 404. `/api/quit` refuses (409, `msg.quit_busy`) while a job runs: ending the server would break the job's
  output pipe. There is no `/api/cancel`: the page never had a button for it, and it ended only `sf3install.py`, not the builder it had
  started. `/app/` and `/static/` serve a file only after `safe_join`: no drive (`:`), no backslash, no `..`, and the real path stays under
  the folder.
- *One install at a time in a folder* (`shared.install_lock`). `install` and `upgrade` hold `sf3pc_install.lock` in the folder for the whole
  run: one byte far beyond the file's text is locked (`msvcrt.locking`, `fcntl` elsewhere), the text is the process number. The system
  lets the lock go when the process ends however it ends, so a lock file left by a killed run is stale and the next run takes it over.
  A second run says "An install is running in FOLDER (process N)" (exit, nothing written). The window's `/api/existing` reports
  `running` and the page shows "An install is running in this folder" instead of Carry on; `/api/install` refuses too. The lock file is
  not in the record's files and counts as ours for the folder check.
- *Cue files* are read as UTF-8 (with or without a byte order mark), else the system's code page, else Windows-1252
  (`discid.read_cue`). A `.cue` that names a file that is not there stops in one sentence naming it (`discid.missing_in_cue`), in
  `identify`, `cue_tracks` and so in the window's disc list.
- *Long folders (30 Nov 2026, branch `preflight`).* The install folder may be at most 150 characters (`shared.MAX_FOLDER`; it was 100).
  The builder's deepest file sits about 133 characters below the folder (the longest in an owner install: 131, under `pipeline/banks/
  build_work/...`) and a plain Windows path stops at 260. A folder over 100 characters (`shared.SHORT_FOLDER`) is therefore worked on
  in its extended-length form (`shared.work_folder` -> `\\?\P:\...`, in `install`, `upgrade` and `verify`): every path the installer
  makes below it carries the prefix, the pipeline's data folder (`SF3SYNC_BUILDER_DATA`) too, so the builder's Python reaches its deep
  files. The prefix switches Windows' path parsing off (`/` is not turned into `\`), so `shared.extended_join_on` makes
  `os.path.join` in the installer's own process turn `/` into `\` for a result with the prefix (names like `_disc/track02.bin`; any
  other path is joined as before). The pointer, the shortcuts and the messages for people use the plain path (`shared.plain_path`). Folders of 100 characters or less
  are worked on exactly as before. The CLI and `/api/install` refuse longer than 150, and the window says so while the folder is typed
  (`/api/space` with `check`).
  Tested (test 14, and a real install): a folder of 150 characters, the files of all three scenarios, `trv`, `verify` OK, the pointer plain;
  ports and banks stubbed (`SF3PC_TEST_STEPS`), and the 131-character-deep builder path made and read by a child Python through the
  prefix. NOT tested: the real ports and banks steps in such a folder (about an hour), whose child tools (the SH-2 compiler of a
  normal build) were not written for extended paths; the test machine has Windows' LongPathsEnabled on (registry value 1), so it never
  shows a plain path failing. The program: it finds its files by `fopen` on plain paths (no extended prefix, no `longPathAware`
  manifest); the longest path it opens below the folder is 29 characters (`banks/...`), so a 150-character folder (179 in all) is
  within 260 and `plat_win.cpp`'s wide buffers (`MAX_PATH * 4`) are enough; a folder over about 230 characters would need `\\?\` there.
- *The directories' room (30 Nov 2026).* `banks.check_directories` (the `banks` step, before the layout is written) names each
  directory of the built image with its entries, sectors and free bytes (`banks: directory S1: 1464 entries in 34 sector(s), 2708 bytes
  free`; "full" under 48 bytes) and stops with the directory, the entry and the free bytes when a record area cannot hold its entries (an
  entry crossing its sector or the area's end, an area shorter than its size) instead of a struct or index error further on. The same
  discs' image: root 2,094, S1 2,708, S2 2,138 bytes free. A full directory is the builder's to make room for; the installer only
  repoints extents. Test 28.
- *`upgrade`* leaves the banks out only when asked (`--no-banks`, or the install's own record: `no_banks`, which `install` writes). A banks
  step that failed is tried again and keeps its reason; it is no longer rewritten as "waiting (--no-banks)".
- *Window details.* The install folder, the images, the translation and the saves paths are made absolute by the server before the engine
  (which runs in the installer's folder) sees them. The folder dialogs have their own lock, so a dialog left open does not stall the job's
  output or the page's polls. Images are identified once per run, the linked ones too; the same disc (the same content) at another path
  (a new drive letter) keeps every step, only the recorded path changes; the same disc with other audio tracks (its `.cue`
  after its Track 1 `.bin`) runs its files step again, for S3 the banks too.
- *The pointer* is written by the install that made it; a run again (Try again) does not write it over a default the player chose since
  (`--set-default` asks for it).
- *Saves import.* A scratch folder a killed import left in the save folder is removed at the next import (each scratch folder holds a lock
  file its run keeps; one still in use stays).
- *Cleanups.* One `KNOWN_STEPS` and one program search (`shared.program_candidates`); the job's step follows `trv`; `scene_link` takes only what it
  uses; `step_files` and `step_files_linked` share `check_cover`, `write_unless_same` and `track_bytes`; the window's folder refusals are
  in `gui/text/wording.xlsx` (`msg.folder_*`).

## The launcher (9 Dec 2026, branch `launcher`; DECISIONS.md round 18, M1)

The owner: the setup window becomes the launcher (Play, Profiles, Mods) and its Mods page is the Saturn builder's mod page
exactly, with Launch in place of Build. Starting the game directly uses the last profile.

    python -I tools/installer/gui/server.py launcher --install DIR [--data DIR] [--no-open] [--port N] [--program EXE] [--export SF3SYNC_ROOT]
    sf3pc-setup.cmd [--install DIR]      (the bundle: the launcher when the install is complete, else setup; --setup: setup always)
    sf3pc-launcher.exe [--install DIR]   (the same with no console window: "The launcher exe" below)

**Setup opens it.** `server.py` with no command opens the launcher of a complete install (its record: nothing unfinished, no run
going on): `--install DIR`, else the default portable folder beside the setup, else the install pointer's folder; `--setup` opens
setup's wizard anyway. Setup's last page offers "Open the launcher" (`/api/launcher`: the launcher in its own process and
window, then setup closes) beside Play. Setup's first page offers it for any install folder the player chooses ("Open an
install's launcher", a folder dialog: a portable install moved away from beside the setup, which setup no longer finds by
itself; "Portable installs", "Opening a moved install's launcher"); `sf3pc-launcher.exe --install FOLDER` does the same.

`--data` is the launcher's own folder (default `INSTALL/launcher`): `profiles/<id>.json`, `launcher.json` (the last profile),
the builder's `settings.json`, `launch/<id>.txt` (what Launch gives the program) and `launch/<id>.last.txt` (what the profile's
last launch ran with: below, "The last launch").

**What is kept relative** (`pmove`, 10 Dec 2026; "Portable installs", "Moving it"): a saves folder that is the program's own
default is `null` in `launcher.json` (`usual_saves`) and in a profile's file (`saves`), "the default", so it follows the
install; another folder inside a portable install is kept relative to the install, one outside it in full (a per-user
install keeps every folder in full, as before). The page and the API always get full paths. `sf3pc.ini`'s `[run] opts` is
relative to the ini's folder when the switches file is in it (a portable install's), `[run] banks` relative to the install;
`[saves] folder` names a profile's own folder in full (a program before the soft reset merge of 10 Dec 2026 read a relative
one as the working folder's; since then as the ini's folder's). Records
an earlier launcher wrote in full into a moved install's old place heal at the launcher's start (`heal_records`, said in its
console), and `[saves] folder`, when the launcher wrote it for its profile in use and that folder is no longer there, names
that profile's folder again (`ini_saves`).

**Reuse, not copies.** The page is the builder's Build tab itself: `tools/builder/static/` from SF3SYNC_ROOT (`js/`, `css/`,
`img/`) is served at `/static/...` as it is, so its wizard, store, Mods step, bars, Review, Build step and log are the builder's
own code. What the PC overrides, and nothing else:
- one module, served at its own path from `gui/launcher/overrides/`: `js/build/confirm.js` (the confirmation before Launch:
  where it runs, the profile and its saves folder, and the builder's mods list; not the Saturn's cartridge, save size, RAM, disc
  and code space rows). `gui/launcher/pcstate.js` shares the server's `pc` block between `launcher.js` and the override;
- four of the builder's modules served with a few exact replacements (`launcher.py` `PATCHES`, the owner's answers of round
  19, and `js/build/pause.js` for L7: below, "The last launch"): `js/build/view.js` (four steps, Link, Mods, Review, Launch: no Test-play step; the Launch step's log shows how the game
  ended), `js/build/bars.js` (the Mods step's bar row shows the PC's own limits, characters in the force of 126, items and
  specials, as the Review's "Limits: This PC", in the builder's cells) and `js/build/link.js` (the discs and the translation
  folder read only, no Browse and no "Look for discs in a folder", and one "Change in setup" button: `/api/pc/setup` starts
  `server.py --setup --install INSTALL`, setup's own window, while no game runs). Each replacement's text must be in the
  builder's file exactly once; when it no longer is, that file is refused (500 and a console line), never served half changed.
  The builder's files are read as they are on every request; nothing is copied;
- some of the builder's words: `launcher.over.<builder key>` rows of `gui/text/wording.xlsx` replace that key's text in the
  launcher's process (`pc_wording`: the builder's `wording.load` wrapped, never its files), so the page's `/api/wording` and the
  builder's Python (the catalog's item summaries, the plan's messages) say the same. Only words untrue on the PC get one: Build
  reads Launch, the output folder is the profile's saves folder, Definitive's summary ("for a real Saturn too"), the planned
  changes' line (the game includes them), the change report's "beside the image", the films' Form help (the PC always plays the
  originals; No FMV still works) and Film disc space. `server.py check` refuses an override of a key the builder doesn't have;
- the Review's "Specials past 255": on an install whose banks hold the specials block (`ID SPEC_BLOCK_FILE`) it says the install
  has them, not "not known yet ... once the data tables have been made" (the builder counts them from its own work folder);
- the name of the plan's target on the page (`launcher.pc.target_name`, "This PC");
- rules of `gui/launcher/launcher.css` on the builder's view: the bars row is hidden when it is empty, the strip with
  "Built for" and "Saves to" (the Saturn's target and save device) is hidden, and the Link step's disc fields have no Browse.
Rename characters (`/api/rename`) is the builder's own window, its names the profile's (phase 4, below).
The launcher's own shell is `gui/launcher/` (`index.html`, `launcher.js`: the app bar, the Play and Profiles pages).

**The server** (`gui/launcher.py`) answers the builder page's calls with the builder's own Python from SF3SYNC_ROOT, in its
process and read only: the catalog, `catalog.plan`, the wording, the job runner. The plan's input is the install: its record's
disc headers and translation folder (not the images read again), the films' forms setup uses (`banks.pc_settings`), the target
that is the PC (the 4 MB cartridge's memory and both save places). Its answer gets a PC layer: the Saturn's budgets (RAM,
cartridge, save, disc, code space, the hardware verdict, the target's notes) are kept aside under `saturn`; a mod with a Saturn-only
switch (`banks.SATURN_ONLY`) is unavailable, and so is one whose switch the PC can't run yet (`banks.PC_NOT_YET`, 15 Dec 2026: a
switch whose C reads tables the builder makes from the disc at build time, which the PC install doesn't make yet; the Expanded
Bookcase, BOOKCASE_SECTIONS; 16 Dec 2026, Combat Models up to 552 Polygons, COMBAT_POLYS_552: the PC keeps 512 until its colour ramps are
moved; from 17 to 18 Dec 2026 Difficulty Config, DIFFICULTY_CONFIG, until the PC's Escape menu had its Difficulty page, DC-PC A), with
the reason (`launcher.msg.pc_not_yet_item`; the 552 polygons' own, `launcher.msg.pc_not_yet_polys`); `can_build` says whether the profile can be launched on this install (its banks'
template; Scenario 3's alone without banks), and a switch setup's banks step makes files for (`catalog.BUILD_STEP_SWITCHES`, and
from SF3 Decomp 3ef8f4eb its sibling `catalog.BUILD_DATA_SWITCHES`: POISON_ELEMENT, ROGAN_JOINS, SPECIALS_RAM, SPECIALS_CART, C-tested
switches whose data a build step makes too; `launcher.setup_step_switches`, either list absent in an older export) that differs from
the install's is a warning. The builder's calls that change the discs answer 409 ("setup changes them"), the ones
that make or test images 409 with what they are. `/api/build` is Launch. The page's token is a cookie the page gets with `/`
(HttpOnly, SameSite=Strict, named after the port), because the builder's `api.js` sends no header; a POST also needs a JSON body
and no other site's Origin.

**Launch** writes the profile's switches in the program's `--opts` preset format: the plan's switches, less the ones the program
keeps fixed (`PC_FIXED`, `SATURN_ONLY`, `PC_NOT_YET`, and the ones its own list says are fixed at another value) and the ones it doesn't know;
the install's switches the profile doesn't have, back to their default; the install's layout switches (its recipe's, e.g.
`SCENARIO_BANKS`) are left to the install's own file. It starts the install's program with the install folder, `--opts` that
file and `--saves` the profile's folder (when it isn't the install's usual one), as the builder's job, so the Build step's log
shows the game's output.

**The displays' refresh rates are the program's own too:** the Config tab's Frame Rate row offers only the rates a connected
display can show (the owner's F3 "A)"; a 60 Hz display: 30 and 60). The launcher asks `sf3pc64.exe --display-rates` (JSON, no disc,
no window) and keeps the answer 30 seconds; a program without the flag offers every rate. A saved rate stays listed (SGL_PATH.md,
the frame rate's "Switch").

**The switch names are the program's own:** `sf3pc64.exe --list-switches` prints every switch of its build as JSON
(`{"format": "sf3pc-switches", "version": 1, "program", "count", "switches": [{"name", "default", "fixed", "class"}]}`; the
class is `m3/tools/rt_classes.json`'s, New game when it isn't listed; no disc needed). The launcher reads it once per program
file. A program older than the flag: the names and defaults come from SF3SYNC_ROOT's `options.h`, said in the launcher's
console, the game log and the switches file.

**The direct start uses the last profile.** When a profile is used (Use, New, Delete of the one in use, its saves folder
changed) or launched, the launcher writes its switches file and two keys of `sf3pc.ini` beside the program: `[run] opts` (that
file) and `[saves] folder` (the profile's folder; empty when it is the program's own default, so the usual folder stays the
default). `[run] launcher_saves` marks the folder it wrote. A profile that can't be launched on the install leaves the ini as
it was. It also writes `[run] quick_enemy_turns`: `0` for a Base edition's profile, empty (on in play) for the others; a
value the player typed there is kept (PC_NATIVE.md, "Quick enemy turns"). The file is written by the program's own rules (`runtime/app/ini.cpp` `ini_update`, mirrored by `launcher.py`
`ini_update`): every other line, key and comment is kept, a missing key goes at the end of its section. The program's in-game
settings write only their own keys the same way, re-reading the file first, so neither loses the other's keys. The usual saves
folder (the ini's own, else the program's default) is recorded in `launcher.json` before the first write.

The program (`p0/src/main.cpp`): with no `--opts FILE` on the command line, the 64-bit program takes `[run] opts` as one,
after the install's own switches and before any `--opt` (a relative path is the ini's folder's). It says so on stdout
(`switches from sf3pc.ini's [run] opts (the last profile): FILE: N set`). A file it can't read: "cannot be read: the install's
own switches are used", and the start goes on; a file it can read with a name it doesn't know stops the start, as `--opts`
does. Headless runs read it too (`--config FILE` names another ini); `tools/m2_runs.py` runs a program from its build folder,
which has no ini. `[saves] folder` is read the same way: a relative folder is the ini's folder's (since 10 Dec 2026, branch
`sreset`; before, the working folder's), a full one is kept, `--saves DIR` wins (`frontend.cpp` `frontend_saves_ini`).

**Checks:** `test_installer.py` finding 37 (37 to 40 in its lines): a synthetic install (a record, banks with a switches file, a
`.cmd` standing in for the program), the server over HTTP: the cookie, the served files, the wording, the plan, the profiles and
the switches file. Finding 41 (41 to 45): the ini writer's rules, the PC's words in the builder's Python, the specials row, the
confirmation override, the direct-start keys and the usual folder, a program with and without `--list-switches`, setup's way
in. Finding 46: the replacements applied to SF3SYNC_ROOT's own files (each once), four steps, the bars, the read-only Link
step and "Change in setup", a stale replacement refused, Rename characters' call answered from the install's files (no room
text on that install: the PC's words). Finding 52 (`pmove`): a portable install's records made, the folder moved, the launcher
started on it (the direct start's keys, the folders, Launch's command line, nothing naming the old place, the old place not
made again); an earlier launcher's full-path records moved and healed at the start (the player's keys kept, an orphan
profile data folder whose stamp named the old place taken away); a per-user install's records as before; setup's "Open an
install's launcher" and `/api/launcher` on a moved install and on a folder with none. The program's side:
`p0/tests/runopts_check.py EXE INSTALL` (headless, its own `--config` and `--saves`): the list's format, `[run] opts` taken
(absolute and relative), a missing file, `--opts` winning, no key; `[saves] folder` relative (the ini's folder's, the
program started from another folder), full, and `--saves` winning (an empty image's `--import-saves`).

**The bundle** needs nothing more for the launcher: `release.py` lists every file of `tools/installer` in its trace (so
`gui/launcher.py` and `gui/launcher/` go in), the bundle carries the whole export (`--whole-export`: the builder's static files
and Python), and a traced launcher run (state, wording, plan, profiles, Launch, quit) imported no extension module the
recorded trace hasn't.

### A profile's own data, and the round 19 calls (9 Dec 2026, branch `launcher3`; DECISIONS.md round 19, L2 (b))

**What the build-step switches need on the PC.** Of `catalog.BUILD_STEP_SWITCHES` on a Definitive install:
- FIX_MAP_ANIMS, FIX_SPRITES, JANE_PD_DATA and PD_PORTRAITS belong to Core items (map-animations-fix,
  tp-dantares-paladin-sprite-fix, jane-pd-data, tp-pd-portraits). The builder's plan keeps a locked item on whatever the
  selection says, and PD_PORTRAITS needs the Premium Disc, so every profile of the install's template has them as the install
  has them: they never differ (`banks.plan_switches` with the profile's items turned off gives the same 131 switches).
- EFFECTS_FROM_C rebuilds EFFECT.BIN's code. The install's EFFECT.BIN is S3's own (`banks.compose`) and the program's units
  are the effects' code, so it has no files on the PC: no warning, nothing made.
- The Growth Randomizer (GROWTH_RANDOMIZER, GROWTH_METHOD, GROWTH_LEVEL_CAP, GROWTH_PROMO_CAP, GROWTH_SCOPE) rewrites the
  class rows of X033, X031 and X046 after the module is compiled (SF3Sync `hybrid.py` `growth_pass`). The data-only build
  skips that pass under SF3_DATA_ONLY and `compose` carries only the bank step's own changes onto S3's modules, so running the
  banks step again could never make it, for setup either. None of these switches is tested by any C (only `options.h` names
  them), so none changes the code layout or needs another layout record.

**The profile's own data** (`tools/installer/profdata.py`): a profile whose plan has a growth seed gets
`INSTALL/banks-<profile id>/`: the builder's own pass (`tools/builder/growth_randomizer.py` `apply_to_module`, read from
SF3SYNC_ROOT) applied to every file of the install's `banks/layout.txt` whose UNIT is `s3_x033`, `s3_x031` or `s3_x046`
(S3's three modules and S1's and S2's own X033, which run S3's rows), written as `files/...` there; its own `layout.txt` is the
install's with those FILE lines pointing at them, their UNIT CRCs recomputed, and every other file named where the install
has it (`../banks/files/...`, `../banks/_disc/system.bin`, `../banks/switches.txt`, `../S3/...`). On the release smoke
install: 5 files, 266 KB, half a second. It is written into `banks-<id>.part` and renamed when whole; its stamp
(`sf3pc_profile_data.json`: the values, the install layout's SHA-1, the tool's SHA-1, the DATA folder) makes it again when
any of them changes. The program opens the folder as it opens `banks/` (the translation and `derived/` are found in its
parent folder).

**The launcher:** the plan shows a warning with the time and room while the data is not made (shown on the Mods page; Launch
doesn't pause on it); Launch makes it in its job (its lines in the game log) and starts the program with that folder in place of the
install folder; Use makes it and writes `[run] banks`. A profile that no longer needs it, or is deleted, has its folder taken
away, and at the start a folder of this DATA folder whose profile is gone is taken away too. Only folders with the stamp are
ever removed. An install of Scenario 3 alone has no banks to hold it: the profile can't be launched, with the reason.

**The program:** `[run] banks` (`runtime/app/frontend.cpp` `frontend_run_banks_ini`, `p0/src/main.cpp`): started with no disc
or folder, the install's folder from the pointer or the portable folder is replaced by that folder (a relative path is the
install's). A folder with no `layout.txt` refuses the start, with the reason in a box (exit 1). `sf3pc.ini`'s defaults now list
`[run] opts` and `[run] banks`. `--update-ini` (with `--config FILE` or the file beside the program) and every windowed start
add the keys an existing file lacks with their defaults and comments, at the end of their sections, a missing section at the
end, every line it had kept (`runtime/app/ini.cpp` `ini_add_missing`; round 19 Q-D (b)).

**The round 19 calls:** the launcher writes the ini when it closes too (Quit, its window gone, setup opened: Q-A (c),
`launcher.closing`); the usual saves folder is recorded at its first start (Q-F (b)); a scenario the install hasn't shows
"Not installed." in its Link box, with no placeholder and none of the builder's help (Q-I (a), a `link.js` replacement); the
films' disc space item is unavailable on the PC, with the reason (Q-J (b)); "Change in setup" closes the launcher and its page
(Q-K (b)).

**Checks:** `test_installer.py` finding 47: `profdata` on a synthetic layout with a stand-in pass (the files, the layout lines
and CRCs, the install's files unchanged, the stamp, removal, a refused module), and the launcher over HTTP (Q-F, the leftover
folder, Q-J, EFFECTS_FROM_C, Q-I, Q-K, `[run] banks`). `p0/tests/runopts_check.py ... --banks banks-<id>` adds `--update-ini`
and `[run] banks` (missing, empty, a profile's folder) to the program's side.

### Rename characters per profile (10 Dec 2026, branch `launcher4`; DECISIONS.md round 18, L5 (a))

**The names are the profile's.** The builder keeps them in the selection's settings (`settings['rename-characters']['names']`,
`{character id: name}`), which its Export Selection and the launcher's Share carry and a profile file already holds: no key of
the launcher's own. The builder's `renames.plan_names` gives them only while the item is on.

**The window** is the builder's own (`js/build/names.js` and the item's Options, served as they are: no replacement). The
launcher replaces the two readers of the builder's `renames.py` in its process (`launcher.py` `pc_renames`): `info` (the font,
the names and the limits: `rename_names.Info` of the install's room text, `banks/files/root/X5DREAM.BIN` as its layout names
it, else `S3/X5DREAM.BIN`) and `casts` (the cast of each installed scenario: the export's `cast.Tables` on a stand-in for the
builder's `s3_swap.Disc` over the install's folder, `folderdisc.FolderDisc`). `/api/rename` is then the builder's
`renames.table`: the rows, the font's widths, the room left live in the window (characters and pixels), and the builder's own
checks of a name in the plan. Its words untrue on the PC are overrides (`launcher.over.ui.rename.*`, the item's summary,
description and changes, `msg.rename.no_disc` and `no_bank`).

**The profile's own data** (`profdata.py`): with names, the room text is the profile's own (`files/root/X5DREAM.BIN`), made by
the builder's `rename_names.apply` (`tools/text/rename_names.py` with `x5lib.py`, read from SF3SYNC_ROOT), with the growth
rows in the same folder when both are set. The bank is encoded again, so its size changes (three names on the release smoke
install: 42,568 to 42,552 bytes); the directory records at its place (the root's, S1's and S2's: both byte orders) and every
bank file's baked table entry for it (`_BANK0.BIN` to `_BANK2.BIN`: the program's `bank_guard` compares them with the
directories) get the new size, so the system sectors (`_disc/system.bin`) and those bank files are the profile's own too
(names that keep the bank's size: the room text alone). The stamp holds the names and the SHA-1 of the export's `rename_names.py` and `x5lib.py`: a changed name makes it again. On the
smoke install: 5 files, 529 KB, 0.1 s.

**In play:** the release smoke runs on a profile's own data with names of other lengths (0 Nick, 2 Irene, 20 Med) pass, at
other frames (S1 36,785, S2 3,300, S3 32,985): the names' lengths change the timing (most likely the dialogue, which prints a
name letter by letter), so the AI battles start on other frames. With the same names' letters reordered (Sinbyos, Musqarin, Midoen) they end on the
install's frames (36,985 and 37,107): names change no game logic. In that run's work RAM the force's records hold the new
names (0x06033BE0, records of 0xB0 bytes) and no old one is left.

**Its room** (10 Dec 2026, branch `launcher4b`; the owner's L5 (c): the PC no tighter than the builder): the file keeps its place
while it fits it (to the next file: 21 sectors, 43,008 bytes, on the release). Past it (60 long names can do it: 43,144 bytes
with one random set of the builder's longest names), the profile's own data moves it past the data track's end, since the
install's data track has no free sectors: its FILE line at the old end (after the last file's line), the DATA line's end that
many sectors later, the audio tracks (`AUDIO`, both LBAs) and the `LEADOUT` as much later, its place and size in every
directory record (both byte orders) and bank table entry, and the volume's size in the primary volume descriptor (+80, +84)
when it was the track's end. Its old place is left out, so it reads as zeros. The program needs no change: its layout reader
(`p0/src/cdfile.cpp` `open_folder`) takes a FILE below the DATA line's end, after the system sectors and the file before it, an
audio track at or past the data track's end, and the TOC and the CD block follow the tracks as the layout gives them;
`bank_guard` compares the tables with the directories, which agree. The only refusal left is the builder's own: the X5 area of
the game's memory, 64 KB (`rename_names.apply`, limit None as the builder's cartridge builds), with both sizes in the plan's
reason. A profile whose names fit is made as before, byte for byte. In play, on the release smoke install with all 60 names
long (the room text moved from LBA 151,002 to 325,468, the track 22 sectors longer): the program opens the folder, and the
smoke runs pass (S1 at frame 37,305, S2 3,300, S3 41,374: other frames, as names of other lengths give); at frame 30,000 of
the S3 run the force's records hold all 60 new names and no old one. A Premium Disc install's room text would be a second
file (PD's own X5DREAM) the same way; there is no PD install yet.

**Checks:** `test_installer.py` finding 48: `profdata` on a synthetic install (a made-up bank encoded by the export's `x5lib`,
system sectors with the root's and S1's directories, two bank files): the names as the builder's reader shows them, the sizes in
the records and tables, the layout, the install unchanged, the stamp, the room it takes, growth and names in one folder, a name
that changes nothing, a size kept, names past the place (the move: the layout's lines, the records in both byte orders, the
volume's size, the tables, the reader, the install unchanged), names past the X5 area's 64 KB refused (a bank made large with
blank glyphs); the launcher over HTTP: the window's files, `/api/rename`, the PC's words, the plan's warning, the item off, the
builder's font check, names past the place launchable, the profile's settings, Use, Launch, the folder taken away, the 64 KB
reason.

### The last launch and New game switches (10 Dec 2026, branch `launcher5`; the owner's L7 (a))

The owner: of the PC's 221 switches, 145 take full effect only from a new game (the rest at once or when a save is loaded), so
"the Mods page warns when such a switch differs from the profile's last launch, naming it."

**The record.** `launch/<id>.txt` is written at Use and on closing too, so it can't say what was launched. Launch writes
`launch/<id>.last.txt` just before it starts the program: every switch the program runs with (the install's own, then the
profile's file; the preset format, `NAME=value`). A new profile, an imported one and a deleted one have none. The program's
direct start (sf3pc.ini) is not seen by the launcher, so it doesn't count as a launch.

**The warning** (`launcher.py` `new_game_issue`, in `pc_layer`): the plan's switches as Launch would give them (`launch_switches`,
the same install switches first) are compared with the record, switch by switch, for the switches `--list-switches` classes
`New game` (not the fixed ones); a switch missing on one side is at the program's default. When any differs (on or off, or
another value), the plan gets one `warn` issue: the mods that set them (`item_of`) with their switches, that they changed since
the profile was last launched, that a save begun without the change may only partly follow it, and that a new game takes it in
full (`launcher.msg.new_game_one`, `_many`, `_mod`). Its `item` is the first of those mods that is on, so the Mods step marks
that mod and shows the warning in its panel; the Review lists it with the others; the technical line has each switch's value
then and now. Nothing for a profile never launched, for Live or On load switches, or with a program older than
`--list-switches` (no classes).

**Launch doesn't pause on it.** The builder's pause before a build has no "launch anyway": a warning about a mod that is on
can only be cleared by switching the mod off, which would stop a player who means the change from ever launching it from the
Mods page. So the issue carries `pause: false`, and `js/build/pause.js` is served with one replacement, its warnings filter
skipping that flag. Every other warning pauses as before. `base_switches` (the banks template's own plan, which
`launch_switches` needs) is kept per catalog and install record, so the warning adds no second plan to each plan.

**Checks:** `test_installer.py` finding 49: a synthetic install whose stand-in program lists one mod's switches New game and the
rest Live: no warning before any launch; Launch writes the record (the install's switches and the file's, with values); the
New game mod switched on: one warning naming the mod and its switch, `pause: false`, `pause.js` served with its filter; the Live
mod: none; a second Launch updates the record (no warning for it, the plan without the mod warns again); a new profile: none;
an older program: none and no error. On the release smoke install (a stand-in program giving the real program's list): Restored
Friendships switched on gives "Restored Friendships (RESTORED_FRIENDSHIPS) changed since this profile was last launched ...".

### The launcher exe (10 Dec 2026, branch `lexe`)

The owner: "launcher works from the cmd but I'll need an exe for the launcher as well." Every bundle with the window now has
`sf3pc-launcher.exe` beside `sf3pc-setup.cmd` (which stays as it is). It does what the .cmd does, as a Windows GUI program, so
no console window opens: setup, or the launcher of a complete install; its arguments go to server.py unchanged (`--setup`,
`--install DIR`, ...). Source: `tools/installer/exe/sf3pc-launcher.c` (one file of C, commented).

- **What it starts.** `SF3SYNC_ROOT` = its folder's `sf3sync_src\<export>`, the export's folder name built in when it is
  compiled (`-DSF3SYNC_EXPORT`, the name bundle.py writes into the .cmd), so another export's folder left beside it changes
  nothing. Then `python\python.exe -I -B installer\gui\server.py` and its own command line after its name, untouched (as
  `%*`), in the caller's folder. Since 11 Dec 2026 it starts `installer\front.py` instead ("The front door").
- **No console window anywhere.** It starts `python.exe` with `CREATE_NO_WINDOW`, not `pythonw.exe`: Python gets a console
  that has no window, and what server.py starts with no flags of its own shares it: the game from Play (`/api/play`;
  sf3pc64.exe is a console program), the launcher's server from setup's last page (`/api/launcher`) and setup from the
  launcher (`open_setup`). Under `pythonw.exe` (no console at all) each of those would get a new console window. The rest
  already ran with `CREATE_NO_WINDOW` (sf3install.py's jobs, the folder dialogs' PowerShell, Launch's run through the
  builder's runner) or is a window (Edge's app window). server.py's prints need no console: they go to the log.
- **The log.** Python's stdout and stderr, and what its children print to theirs, are appended to `logs\launcher.log` in the
  setup folder (`%TEMP%\sf3pc-launcher.log` when the folder can't be written; a log over 1 MiB is first renamed
  `launcher.old.log`). Each run starts with `--- sf3pc-launcher <date> <time>`, the `SF3SYNC_ROOT` line and the command line.
  The text is in the Windows ANSI code page, as Python 3.14 writes to a file.
- **Errors.** It waits for Python. A plain message box (title SF3PC) when python.exe, server.py or the export's folder is
  missing ("Unpack the setup again, whole, into an empty folder."), when Python can't be started, or when Python ends with an
  error (exit code other than 0; not when Windows ends it with the session): it names the log and shows the end of this
  run's output (up to 1,500 bytes, so a traceback's last lines). Its exit code is Python's (2 when Python didn't start).
  `SF3PC_LAUNCHER_QUIET` in the environment: no box, the message only in the log (tests).
- **No icon.** sf3pc64.exe has none (no resource section; no .rc or .ico in the repository), so the exe has none either; no
  manifest or version resource. Since 11 Dec 2026 (art1) a bundle made with `--art` gives the exe the art's `app-icon.ico`
  as its icon, compiled in at bundle time ("The art", under "The front door"); without `--art` it still has none.
- **Build.** `bundle.py build` compiles it whenever it writes sf3pc-setup.cmd, with llvm-mingw's x86_64 clang (p0/targets.py's
  compiler folder; `SF3PC_LLVM` overrides, `SF3_PROJECT` names the project): `-O2 -municode -mwindows -static -s
  -Wl,--no-insert-timestamp`, 15.9 KB, importing KERNEL32, USER32 and the UCRT forwarders only; the same source and export
  name give the same bytes. A failed compile stops the bundle. `bundle.py exe OUT --export-name NAME` builds it alone.
  MANIFEST.txt lists it like every file; NOTICE.txt's MinGW-w64 and LLVM titles name it (LICENSES.md); release.py checks the
  bundle has it and the .cmd.

**Checks:** `test_installer.py` finding 51: `bundle.py build` from a stand-in trace (the window's server) and export gives
the exe beside sf3pc-setup.cmd, a 64-bit Windows GUI program by its PE header (machine 0x8664, subsystem 2), in MANIFEST.txt;
run on that bundle with the test's own Python as its python and a stand-in server.py: the arguments arrive unchanged (a
quote, a trailing backslash, an empty one), `SF3SYNC_ROOT` is the bundle's export folder, the caller's folder is kept,
server.py's stdout and stderr and a child's (started as Play starts the game) are in the log, neither shows a console
window; server.py's exit code 3 is the exe's and the log says so; with no python.exe, exit 2 and the log names it.
By hand: the box itself (exit 3) is the exe's one window, titled SF3PC, naming the log with the stand-in's last lines; closing
it ends the exe with 3. The real server under the exe (10 Dec, a scratch setup folder whose `installer`, export and Python
were links to this branch's `tools/installer`, the 7ef59ea8 export and an installed Python 3.14.2: the drive was under its
free-space floor for a copied bundle), started as from a double click with `--no-open` only: setup's server came up (its
address in the log), its `python.exe` has a console with no window (attached to from outside: `GetConsoleWindow` NULL), Play
(`/api/play`) started a stand-in console program whose console had no window and whose output reached the log, no new window
of that process tree was shown, Close setup ended the server and the exe with 0. With `--install` naming a complete
(synthetic) install the same start opened that install's launcher; Launch ran the stand-in through the builder's runner
(`--list-switches`, then the game's command line), no console window, the job done; Quit ended both with 0. 14 of 14.
Not run yet: a whole bundle from `release.py` with the exe in it (waiting for room on the drive).

## The one app and pcapp (10 Dec 2026, branch `pcapp`; DECISIONS.md, the one integrated builder and PC app)

The owner: "For the builder/installer, we need this in one integrated package instead of hopping between two apps." The
Saturn builder's page and server become the one app for both platforms. When the player chooses PC, the builder's server
loads SF3PC's `pcapp` (`tools/installer/pcapp`) and the page shows the PC's own parts. The design is in the SF3PC working
files' `onescreen/PC_PARTS.md`. The contract both sides build to is `tools/installer/pcapp/CONTRACT.md` (version 1).

**How it attaches.**
- The builder's server reads `SF3PC_INSTALLER` (the bundle's `installer\`, or a checkout's `tools/installer`), imports
  `pcapp` from there and calls `pcapp.attach(ctx)` once at its start.
- `ctx` gives pcapp the builder's own parts: its catalog module and `get_catalog`, `make_plan`, the job runner, the wording,
  renames and app_paths modules, the run's token, and a shutdown function.
- pcapp refuses a `ctx.version` it doesn't know (`pcapp.Refused`, a sentence the page shows).
- What it gives back:
  - the `/api/pc/*` routes;
  - the hooks the builder calls when a call says `platform: 'pc'`: the plan, the state, names, the selection;
  - the PC's words (`over`: the builder keys whose text is untrue on the PC; `own`: the PC's own keys);
  - the folder dialog, used where the bundle's Python has no tkinter;
  - the PC panels' folder, served at `/pc/`.

**What it is made of.** The logic moved out of setup's window and the launcher, so all three run the same code:

| Module | What it holds | Moved from |
|---|---|---|
| `pcapp/words.py` | the installer's wording file (`gui/text/wording.xlsx`) | `gui/server.py` |
| `pcapp/dialogs.py` | Windows' folder and file dialogs through PowerShell | `gui/server.py` |
| `pcapp/setup_core.py` | default folders, the cue scan, the patch folder, free space, an existing install, sf3install's arguments, a run's @-lines | `gui/server.py` |
| `pcapp/core.py` | the install record, profiles, the plan's PC layer, switches, sf3pc.ini, Launch | `gui/launcher.py` |
| `pcapp/app.py` | attach: the routes and hooks over the four above | new |

`gui/server.py` (setup) and `gui/launcher.py` (the launcher) import these modules. Until the one app ships they work as before.

**In the builder's process.**
- The PC's words and the PC's Rename readers replace the builder's only inside pcapp's own calls (`core.pc_scope`, per
  thread). The builder's own calls, and the catalog it caches, keep the builder's words.
- One job runs at a time, on the builder's runner: an install, update, check, identify, saves import, Launch or a Saturn
  build. A second one is refused (409).
- Every POST needs the page's token, given to it in `index.html`.

**The data folders (D4).**
- Before the first install, the app keeps the PC's selection and its install's folder in the builder's data folder
  (`pcapp.json`).
- The install's job, when it ends well, makes that install the app's. Its first profile takes the selection.
- From then on the profiles live in `INSTALL\launcher`, as the launcher keeps them, so a portable install moves with them.

**What the page learns from it.**
- `installed`: the small Launch button beside Previous and Next shows once there is an install. (Install is the fifth step of the
  Build tab since 19 Dec 2026, the owner's wish; until then it was a tab, and Next went there while nothing was installed.)
- `install_time` (OS3): the mods whose switches setup's banks step makes files for. They must be chosen at install time.
- `update` (IA1, IA4): the page's disc fields and translation folder (the same fields as the Saturn's) compared with the
  install's. They differ when:
  - the page names another image or folder;
  - files in the install's translation folder changed after the install was made.

  The Install step then offers Update, and Launch reads "Update and Launch". A portable install whose own program differs
  from this setup's (R3) is offered Update too. `notes` (15 Dec 2026) are the wording keys of the note above Update, one for
  each reason there is: `pcapp.install.update_needed` for the discs or the translation, `pcapp.install.update_program` when
  only the program differs, and `pcapp.install.update_program_also` beside the first. Before this, a program-only update
  said the discs or the translation differ (R5's "found, not fixed").
- The plan with the Developer Template box off (D5 (b)):
  - The planned Core, locked and template items that the install's banks hold (setup built them) are present, so the
    default Definitive launches.
  - A planned mod ticked by hand is held back (`planned_held`). The box adds those.
  - A planned item the banks don't hold is refused, with the builder's reason.
- The plan's `classes` (IA2): the program's class of each switch and mod (`Live`, `On load`, `New game`, from
  `--list-switches`). A loaded profile changes `Live` and `On load` mods freely; the others keep the New game warning.

**A newer translation (IA4).**
- `sf3install.py upgrade` hashes the translation's Patches folder by its files' contents, as identify always has.
- Every step made from it takes that hash: the pipeline, the banks, and since this branch the S3 files made from the folder
  and the engine values.
- When the contents changed, the work folders made from the folder (`pipeline/views`, `pipeline/english`) are removed, so
  they are made again. Their own keys go by the patch files' names, sizes and times.
- A Patches folder that is away is not counted as changed.
- An install made with a Patches folder before this change runs files:S3 and trv once more at its next upgrade: their
  inputs gained the content hash.

**Checks:** `test_installer.py` findings 53 and 54.

Finding 53 runs pcapp in each builder export's own process: SF3SYNC_ROOT's, and the folders in `SF3PC_TEST_EXPORTS`. It
uses a stand-in sf3install.py. It covers:
- attach and its refusals;
- every route's answers and refusals, and the token;
- the hooks, including the words' thread scope;
- D4;
- install, check, update, identify and saves as jobs, and Launch;
- config against the program's own defaults;
- `update` and `classes`;
- the plan, which must equal today's launcher's for the same install and selection;
- D5 (b): the default Definitive with the box off, on an install whose banks hold its planned items, gets Launch, and a
  planned mod ticked by hand is held back. Banks without them are refused.

With `SF3PC_TEST_ONEAPP` set to an export whose server attaches pcapp, it also runs that server on a free port: attach,
`platforms.pc`, a route through the page's token, the PC plan, the wording's `over`, the selection, `/pc/` and quit.

Finding 54 changes a translation file in place (same size and time) and checks that every step made from it gets new
inputs and that the work folders go.

**Phase 3 (10 Dec 2026, branch `pcapp3`; DECISIONS.md, OS1R (a) and ED1 (a)).**
- **A Launch on every step (OS1R (a)).** Launch stays in place of Build on the last step. The page's `step.launch` point,
  beside Previous / Next (shown while PC is chosen and installed), gets a small Launch: an icon and a word. Both buttons run
  one function, `launch.js` `launchFlow`: the page's warnings pause, its confirm pop-up with the PC rows, the update first
  ("Update and Launch") and the New game warning.
- **Editions on PC (ED1 (a)).** The PC section has the Base, Definitive and Enhanced cards. A profile's edition is its
  template's base (Enhanced is a preset of the Definitive). An install is made for one edition: `sf3install install
  --template ID` builds the banks from that template (`banks.py`'s `TEMPLATE`, the Definitive, without it; the banks
  step's inputs name the template only when it is another, so earlier installs keep theirs). The Install step sends the
  cards' edition; `/api/pc/edition` says first why this setup can't make it.
  - A profile of the other edition can't launch: its reason says to install again for that edition in the Install step.
    The Install step says the install is another edition and offers Install again, over it or into another folder.
  - **What a Base install needs.** Today's setups can't make one: the SF3Sync version a setup installs from must have the
    `base-edition` template (pin 3, 3ef8f4eb, had none; pin 4, c4854df3, has it), and the banks' data-only build needs a
    layout record of its switch list: `bundle.py --record-layout` made one only for `banks.TEMPLATE` until 11 Dec 2026, and
    makes one per edition the export offers on the PC since ("The bundle"). The Install step says so before Install when
    the setup has no record of the edition.
- The PC plan also carries `switch_classes` (the same map as `classes.switches`): the name the page's Config reads for its
  in-game flag on PC.

**Check:** finding 57 (the page's `step.launch` point and `launchFlow`, each edition's profiles on each install, the Install
tab's `template`), against an export whose server attaches pcapp (`SF3PC_TEST_ONEAPP`), with headless Brave or Chrome for
the page's own parts when one is found.

## The front door (11 Dec 2026, branch `fd1`; DECISIONS.md rounds 18, 22, 28, 29 and the 11 Dec sections)

The owner opened the setup bundle `SF3PC-setup-3ef8f4eb-458b6fa` and got setup's own window (`gui/server.py`), where they
expected the builder's edition cards. What they asked for is one app that is the installer, the builder and the launcher
(the editors are a separate suite). Since this branch the bundle's `sf3pc-launcher.exe` and `sf3pc-setup.cmd` open that one
app: the builder's own server and page, with pcapp attached ("The one app and pcapp" above).

    sf3pc-launcher.exe [--port N] [--open ADDRESS] [--no-browser] [--data DIR] [--dry-run] [server.py's own options]
    sf3pc-setup.cmd    [the same]       (the same start, with a console window)
    python -I -B tools/installer/front.py [the same]      (a checkout: SF3SYNC_ROOT names the builder's tree)

**What starts.**
- The exe and the .cmd set `SF3SYNC_ROOT` to the bundle's `sf3sync_src\<export>`, as before. They run
  `python\python.exe -I -B installer\front.py`, with their own arguments after it.
- `front.py` (in `tools/installer`) sets the environment, then runs the export's `tools/builder/server.py` in its own process
  (Python's `runpy`), the same as `python server.py` would. The builder's server reads `SF3PC_INSTALLER` and attaches pcapp.
- The environment it sets:
  - `SF3PC_INSTALLER`: the bundle's `installer\` (front.py's own folder), always.
  - `SF3SYNC_BUILDER_DATA`: the builder's data folder (its settings, `pcapp.json`, mods). It is `--data`, else the variable
    when it is already set, else `%APPDATA%\SF3Sync\SF3PC\builder`, beside SF3PC's own user data (the saves, the install
    pointer). Without it the builder would use its own default, `%APPDATA%\SF3Sync Builder`.
  - `SF3_NO_DEV_DISCS=1`: the builder suggests no developer's disc paths.
  - `BROWSER`, when it is not set: the app window (below).
- `--dry-run` prints what would start (the lines that begin `front door:`) and starts nothing. The same lines begin every
  start in `logs\launcher.log`.

**The platform: preselected, never forced.** The owner's rule (11 Dec 2026): "The point of the presets is to preselect
for people and signpost them, not obligate or force them."
- The page opens on the platform saved in the builder's settings (`settings.json`, its `platform` key).
- No saved platform yet (a first start from the PC setup): front.py preselects PC.
  - A builder with `--platform` (the decomp's pgm5 and later) gets `--platform pc`, for that start only. Nothing is written;
    the page reads it as `/api/state`'s `start_platform`, and a platform the page saves later is saved as usual.
  - An older builder (c4854df3) has no such option. front.py then writes `platform: pc` with the builder's own
    `app_paths.save_settings`. Only that key changes. This is the only write the front door makes to the builder's settings.
- A saved platform is the player's choice and stays. A player who last chose Saturn lands on Saturn.

**The first page.**
- The start opens on PC (PC saved, or none saved and PC preselected) and an install the app can use exists:
  `#build/build`, the Build step. On PC that step is "Launch the Game", with pcapp's Launch in place of Build
  (`build.launch`). This is the launcher's role. With `--platform` nothing is saved, so an install made at the first start
  finds no saved platform at the next one; PC is preselected again, and the page opens ready to Launch.
- Otherwise (no install yet, or Saturn saved): `#build/link`, the builder's home. It is the Link step, with the edition
  cards in a Saturn section and a PC section.
- "An install the app can use" is pcapp's own rule (`pcapp.app.found_install`): `pcapp.json`'s install when its record is
  complete, else the portable folder beside the setup, else the install pointer's.
- `--open ADDRESS` opens another page (for example `#build/install`, `#profiles` or `#config`).

**The server's options.** front.py reads which of its options the export's `server.py` has (its source names each one) and
passes only those, so an older export's server still starts. `--dry-run` and the log say which it found.
- `--open`: since the decomp's c4854df3. Without it the page opens where that builder starts it.
- `--platform`: since pgm5 (above).
- `--idle-exit 15`: since pgm5. The server ends 15 minutes after its page went away, never during a job, as setup's own
  window did. A caller's own `--idle-exit` is passed instead.

**The window.** The builder's own start opens the page with Python's `webbrowser`, 0.8 s after the server starts. `BROWSER`
steers that to an app window of Edge or Chrome: `"msedge.exe" --app=%s --window-size=1280,860 &`. The browser is found
the way setup's window found it (under `EdgeCore\<version>`, Program Files or the user's local programs), by
`pcapp.dialogs.find_app_browser`, moved there from `gui/server.py`. With neither, the default browser opens. The address is
`http://localhost:8735#build/link` (or `#build/build`).

**The port** is fixed at 8735. The developer's `builder.bat` uses 8730 and the editors 8723, so neither is taken for the
setup's app.
- A second start finds the app running. The builder's own start then only opens its page, and the second Python ends.
- The app on the port may be another setup folder's: its `/api/pc/state` names another `data.installer`. front.py asks it
  to quit (`/api/pc/quit`), waits up to 20 s for the port, and starts in its place, so a newer setup never shows an older
  setup's app. While that app runs a job it refuses (409), and its page opens instead.
- Something else on the port: the builder's start says the port is taken.

**How it ends.** pcapp's `/api/pc/quit` ends the server, and the exe with it, with exit code 0 (it writes `sf3pc.ini`
first). With a pgm5 builder it asks through the attach ctx's `request_quit(force=False)`, which refuses while a job runs;
before pgm5, through the ctx's `shutdown`. With a pgm5 builder, `--idle-exit 15` also ends it 15 minutes after its window closed, as setup's own window ended.
With c4854df3 closing the window does not end the server: it stays, with no window, until a Quit or the end of the Windows
session, and the next start reuses it.

**The art (11 Dec 2026, branch `art1`).** The builder's page shows pictures on the edition cards, a painting behind the
Link step and the application icon (the page's icon and the app bar's) when those files are in its data folder's `art\`
(the builder's `server.py` serves `/art/<name>` from there only; without them the cards are plain and the icon is the page's
own `static/img/icon.svg`). The files are the owner's game art, kept in the owner's work folder (`Work/builder/art`).
They go only into local setup folders: never into git, a test fixture or anything published.
- **The bundle.** `bundle.py build --art DIR` copies exactly the files the page uses and the owner's icon set, `ART_FILES`
  in bundle.py, from DIR into the bundle's `art\`: the cards (`<key>_card.webp` for base, definitive, enhanced,
  definitive-s1/s2/s3/pd, link-bg and template-bg), `link-bg.webp` (the Link step's painting) and the icon in its sizes
  (`app-icon.png`, `app-icon-16/32/48/52.png`, `app-icon.ico`). The page (the decomp's 982dcdc8 and c4854df3) asks for no
  other full-size picture. The folder's other files (the pages as given, `*_src.*`, the scripts that make the crops and the
  icon, its README) stay out. A listed file missing from DIR stops the bundle. MANIFEST.txt lists the art like every file.
- **`--public`** is a bundle to publish: it refuses `--art` (no public bundle exists yet; this is its guard).
- **The launcher's icon.** With `--art`, sf3pc-launcher.exe is linked with a resource that holds `app-icon.ico` as icon 1:
  bundle.py writes `sf3pc-launcher.rc` (`1 ICON "app-icon.ico"`) and a copy of the icon into `OUT.work\` beside the
  bundle, compiles it with llvm-mingw's `x86_64-w64-mingw32-windres` (`--no-preprocess`, COFF; the same folder as the
  launcher's clang) and links the object in, then removes `OUT.work`. Without `--art` the exe has no icon, as before.
  `bundle.py exe OUT --export-name NAME --icon ICO` builds it alone with an icon. The .rc and the .ico are never in git:
  both are made at bundle time.
- **release.py** passes `--art`: its own `--art DIR`, else `<SF3_WORK>\builder\art` when that folder exists; `--no-art`
  makes a bundle with plain cards and no icon. Its log says which. With art, it checks the bundle has `art\app-icon.ico`.
- **At each start** front.py copies the setup's `art\` (beside `installer\`) into `SF3SYNC_BUILDER_DATA\art`: each file
  that is missing there or differs (another size; or the same size with another time and another SHA-1). The copy keeps
  the setup's time, so the next start sees it as the same without reading it. It goes to a temporary name first, then
  replaces the old file. The folder's other files are the player's and are never changed or deleted. A file that can't be
  written (locked, read-only) is named in the line and the start goes on. One line in the log, for example
  `front door: art: 16 files in ...\art: 16 copied into ...\builder\art, 0 already there`; `--dry-run` says what it would
  copy and writes nothing; a setup without art says `art: this setup has none`.
- **Not checked here:** whether Edge's app window and its taskbar button take the page's icon (the page sets it after
  `/api/state`); a web manifest on the builder's page would be the page's own route.

**Checks (art1):** test_installer.py finding 59, with stand-in files made by the test (an .ico of one 16x16 image; never the
owner's art): front.py's `sync_art` (a missing file copied, a differing one of the same size and one of another size
replaced with the setup's bytes and time, the same bytes with another time and an earlier copy left alone, the player's own
file kept, a locked target and a read-only one named in the line with the rest copied and nothing raised, no temporary file
left, the dry run writing nothing), and a start of a setup's front.py with finding 58's stand-in server (one `art:` line, the
art copied, the player's file kept, the server started); `bundle.py build --art` (exactly the 16 listed files, byte for byte,
in MANIFEST.txt; not the extra files of the folder; no `OUT.work` left), `--public --art` refused with nothing written,
`--public` alone with no art, a missing listed file named; the exe's PE resource tree with `--art` (RT_GROUP_ICON, and
RT_ICON holding the .ico's image byte for byte; still a 64-bit GUI program), without it no icon, and `bundle.py exe --icon`
giving the same bytes as the bundle's exe.

**What is retired.** `gui/server.py` (setup's own window) and `gui/launcher.py` (the launcher's) are no longer reached from
the exe or the .cmd. They stay in the repository and still work when started by hand. What still uses them:
- test_installer.py findings 8 (with 10 inside it), 23, 25, 26, 27, 37, 41, 47, 48, 49, 50, 52 and 53. Finding 53 compares
  pcapp's plan with the launcher's.
- `gui/server.py check`: the wording check of `gui/text/wording.xlsx` against the code. pcapp's words read that file too.
- The sections "The window" and "The launcher" of this file.
- release.py no longer uses them.

**The release smoke.** `release.py --smoke` installs through the one app, as the owner would.
- It starts the bundle's `sf3pc-launcher.exe --no-browser --port N` on a free port. The builder's data folder, APPDATA and
  LOCALAPPDATA are folders inside the smoke's own, so nothing of this machine's user data is read or written.
- It reads the page's token, checks that the PC is available, and posts `/api/pc/install`: the disc set, the translation
  folder, the template (`definitive`), portable, no shortcuts.
- It follows the job on `/api/job` into `smoke\install.log`. The install is good when the job is done, its `result.install`
  and `/api/pc/state`'s install are the smoke's folder, and Quit ends the exe with 0. `smoke\launcher.log` keeps the app's
  log.
- Then the play checks run on that install, as before. `--no-play` stops after the install.
- Until this branch the smoke ran `sf3install.cmd` with the arguments setup's window gave it.

**Checks:** test_installer.py finding 58, with `SF3PC_TEST_ONEAPP` naming an export whose server has `--open` (the
decomp's c4854df3 or newer). It reads that server's options and expects what front.py does with them: c4854df3 (`--open`
only) and the decomp's pgm5 commit 3fd72625 (`--platform`, `--idle-exit`) both pass. It makes a bundle of this installer and that export the way release.py does (`bundle.py build
--whole-export`, with the release's embeddable Python and trace when they are on this machine), in a scratch APPDATA, and
checks:
- (a) the .cmd's `--dry-run` lines (no saved platform: PC would be preselected, nothing written); the .cmd's first start:
  the builder's server with pcapp attached and the per-user data folder, PC preselected in its settings, Quit ending it
  with 0; the exe started as from a double click, whose builder start opened `http://localhost:PORT#build/link` (a
  stand-in `BROWSER` writes the address down);
- a stub `server.py` naming `--platform` and `--idle-exit`: the first start gets `--platform pc` and `--idle-exit 15` and
  nothing is written; with Saturn saved, no `--platform`, and a caller's own `--idle-exit 5` is the only one;
- (b) that page in headless Brave (or Chrome or Edge; `SF3PC_TEST_BROWSER`) over the DevTools protocol: the Link step, the
  Saturn cards and the PC card, pcapp attached, PC preselected;
- (c) the PC Definitive card's Next goes on to Config, and the wizard's fifth step, Install, is drawn; `/api/pc/install` runs the bundle's sf3install (finding 53's
  stand-in, which copies a synthetic install) with `--portable --template definitive` as the app's job, which ends done;
  Quit ends the exe with 0;
- (d) with an install and Saturn saved, the same exe opens the home on Saturn and keeps Saturn saved; with PC saved, it
  opens `#build/build`, and the page is on PC at the Build step, with pcapp's Launch; with an install and none saved, the
  .cmd's dry run says PC preselected and `#build/build`;
- another setup folder's front door on the same port: the bundle's app is asked to quit and the new one serves there;
- (e) release.py's `app_install` on that bundle (synthetic): the job done, the install, Quit with 0, both logs kept.

Finding 51 now builds its bundle with the front door and puts its stand-in in `installer\front.py`.

`SF3PC_T58_SHOTS` names a folder for the page's pictures at those four points.

**By hand (11 Dec 2026).** A bundle of this branch and the decomp's c4854df3 export, with the release's Python and trace:
2,277 files, 58.7 MB. The same nine extension modules were left out as in the 3ef8f4eb release bundle, and nothing in the
builder or pcapp imports them. A program was copied in but never started. Its exe was started as from a double click, with
a scratch APPDATA, and `logs\launcher.log` had no errors. The pictures (finding 58's, `SF3PC_T58_SHOTS`) are in the SF3PC
working files' `fd1` folder (`flip.html`).
