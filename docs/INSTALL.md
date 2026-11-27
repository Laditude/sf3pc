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

**A translation image is never an install source (27 Nov, the owner's rule: nothing from SF3X or the translation patcher goes
into a build).** Its game files carry the patcher's code (4 units with patched bytes in S3). `--disc SLOT=IMAGE` refuses a
translation image, or any image the header or `known_discs.json` marks as a patched release, with a message naming the rule
(exit 1, no file written); the original disc is the install source. The translation stays a linked input for its text:
`--linked SLOT=IMAGE` (also on `upgrade`) names its image, it must be the translation's image for that slot (an original is
refused there), and `--pipeline` reads it in place of the original for the ports (`pipeline:ports`, `pipeline:pd`; the linked
image's content hash is part of those steps' inputs and is recorded as `sources["linked:S3"]`, `rec["linked"]`), as the earlier
runs used the images; `--translation` (the patch folder) is as before. The window lists the translation's images under
"Linked for the English text", without a box to tick, each marked Linked or Not linked (the window runs no pipeline yet, so
they read Not linked; the server passes a `linked` map to `--linked` when the page sends one).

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
directory entry) are directory entries only. The installer reads the cue's tracks whether each has its own file (the originals) or one file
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
python -I tools/installer/sf3install.py install FOLDER --disc S3=IMAGE [--disc S1=IMAGE ...] [--translation PATCHES]
                                        [--linked SLOT=IMAGE ...] [--pipeline] [--no-banks] [--build BUILD_DIR]
python -I tools/installer/sf3install.py verify FOLDER [--deep]
python -I tools/installer/sf3install.py upgrade FOLDER [--disc SLOT=IMAGE ...] [--translation PATCHES]
python -I tools/installer/sf3install.py saves import PATH... [--saves DIR] [--program EXE] [--to internal|cartridge] [--replace]
```

Steps: `identify`, `files:<S>` per disc, `pipeline:ports` (S3, S1, S2 linked) and `pipeline:pd` (S3, PD) with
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
step runs every time. Not an input: the installer's own code (a new installer that writes files differently needs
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

**The install pointer.** An install of an S3 disc writes `install.json` (`{"format": 1, "install": "FOLDER", "record": ...,
"scenarios": [...]}`) to `%APPDATA%\SF3Sync\SF3PC\` (the folder the program's saves and crash logs are beside), so
`sf3pc64` with no disc argument runs that install (its S3 for now; the campaign select will choose among the scenarios).
Tests and trial installs never touch the player's own: `install ... --pointer FILE|none` and, for the program,
`--install-pointer FILE` or the environment's `SF3PC_INSTALL_POINTER` (the same variable the installer honours when
`--pointer` isn't given) move it. A disc or folder argument is used as before and the pointer isn't read. With no
argument and no pointer (or one with no usable `"install"`) the program says so and stops. `upgrade` leaves the pointer
alone (the install stays where it was). Question for the owner: the pointer is written without asking at the end of an
S3 install; recommended, with `--pointer none` for the GUI's "don't make this the default" box.

## The program on an installed folder

`sf3pc64 FOLDER` (a disc folder, or an install folder: its `banks/` when the banks step made one, else its `S3/`)
instead of a cue. The disc layer
(`p0/src/cdfile.cpp`) reads `layout.txt`, makes each folder file an image file of 2,048-byte sectors at its LBA (opened
per read; the RAM copy thread as for an image), and the CD block, GFS, the residency checks and IP.BIN's and 1ST's loads
read it as they read a disc. A file whose size isn't its directory entry's stops the start ("the install is damaged"),
and so does a layout whose audio track starts inside the sectors before it.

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
   `FOLDER/pipeline` (so the from-disc preparation `pipeline:ports` made is reused), its discs the pipeline's (the
   linked translation images where given, else the originals), into `FOLDER/pipeline/banks` (the image, its record
   `*.sf3sync.json`, the build's work folder). About an hour the first time (the builder's caches then help); an image
   there made from the same inputs (`sf3pc_banks_stamp.json`: the discs' content hashes, the pipeline's tools and decomp
   SHA-1s) is kept.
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
   - `OPTS switches.txt`: the template's switches (the record's), less those the generic program keeps compile-time
     (CONFIG_PAGE; listed in the file's head);
   - `UNIT unit lba offset size crc`: the unit each built file holds and the CRC-32 of its bytes there (the S1/S2 scene
     files by their port names, the modules with the bank step's data, the S3 modules);
   - `BLOCK name lba offset size`: an overlay's data block in its file (the Campaign select's `cs_block`, the
     Bestiaries' `bst_block`);
   - `ALIAS from to`: S1's battle functions SF3X's port put in cartridge RAM, which S1's scene files name, where the bank
     step put them (its X007 / X013 builds; banks_build.py `s1_functions.json`).
4. The record's `banks` entry: the layout, the image and its record, the directories, the ids, the switches, and per file
   its source, place, size and unit.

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

## The bundle (embedded Python)

`tools/installer/bundle.py` assembles the installer as one folder that runs with no Python installed (prototype, 26 Nov
2026; report `Work/sf3pc/bundle_report.md`). The pipeline starts its steps as `sys.executable -I script.py`, so the
bundle needs a real `python.exe`: python.org's **Windows embeddable package** (3.14.2, 64-bit, SHA-256 checked, python.exe
Authenticode-signed by the Python Software Foundation), copied and never run from its download folder.

    python -I tools/installer/bundle.py tracer TRACE_DIR --embed UNPACKED
    (a full install with TRACE_DIR/python/python.exe: the same arguments the proof below uses)
    python -I tools/installer/bundle.py build OUT --embed UNPACKED --export SF3SYNC_ROOT --trace TRACE_DIR/log [--zip FILE]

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

## The window (27 Nov 2026, branch `installer-gui`)

The owner's decision (DECISIONS.md, round 5): a short wizard in the SF3Sync builder's style. Since 27 Nov (branch `gui3`,
report `Work/sf3pc/gui3_report.md`) it installs S3 alone (quick) or S1, S2 and S3 together (the pipeline and the banks
step; "The banks" above); the PD is listed as recognised, not installable yet (it is not in the banks). Code:
`tools/installer/gui/` (`server.py`, `static/`, `text/`); first report `Work/sf3pc/gui_report.md`.

    python -I tools/installer/gui/server.py [--no-open] [--port N] [--program EXE] [--discs DIR] [--install DIR] [--saves DIR] [--pointer FILE|none]
    sf3pc-setup.cmd      (the bundle's launcher: the same, with SF3SYNC_ROOT set)
    python -I tools/installer/gui/server.py check        (the wording file against the code)

**Technology, as the builder's:** a local server (`http.server`, 127.0.0.1, a random port, a per-run token on every POST and a
Host check) and a page of HTML, CSS and JS (ES modules). `server.py` opens it in an Edge or Chrome app-mode window
(`--app=URL`; found under `EdgeCore\<version>` or `Program Files`) else the default browser, and ends when the window has been
closed for 25 s with nothing running (or by "Close setup"). `--no-open` starts the server only (tests: the address is printed).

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

**Pages:** 1 *Your discs* (a folder, or one image; `sf3install.py identify` per image: header and hash recognition, ticks
for what installs: `READY_SLOTS` in `server.py`: S1, S2, S3; `BANKS_SLOTS` the two that need the banks). The three originals
are ticked by themselves when all three are found; S1 and S2 tick together and need S3 (the banks are made from the three
discs at once), and unticking S1 or S2 leaves S3 alone, the quick install. A panel under the list says what the ticks
do before anything starts: all three, about 3.3 GB when finished, up to 4.5 GB of free space while the builder works, the
first install about 45 minutes to an hour (measured: 46 minutes with 4 workers); S3 alone about 0.45 GB, under a minute.
The translation images are never ticked and never installed: under "Linked for the English text" each shows **Linked**
when its scenario is ticked (the first image found for the slot), and the page sends them as `linked` (`--linked SLOT=IMAGE`).
2 *Where to install* (the
folder, the size the plan needs (those estimates, not the discs' sizes) against the drive's free space, and the "Don't make this my default install" tick, which
passes `--pointer none`). 3 *Your saves* (optional: files or folders of emulator or Saturn saves, `saves import --plan` shows
each save as new, the same, or a clash; a clash asks, default keep, replace keeps the old as `.bak`). 4 *Installing* (`install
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

**Engine additions** (`sf3install.py`; nothing else of the engine changed): `identify IMAGE...` (one `@disc {json}` line
each); `install --progress` (`@progress STEP DONE TOTAL` every 20 files); `saves import --plan` (each save the files hold,
imported by the program into a scratch folder and compared with `--saves`: `@save {json}` lines with `state` new, same,
differs or also) and `saves import --replace-names DEVICE/NAME...` (the named saves of the folder are renamed `.sf3sav.bak`, so
the program's own rule, a name already there is kept, imports the new ones; the other clashes keep the old). The window drives
only these and `install`; it holds no install logic.

**Folder and file dialogs without tkinter:** the embeddable Python has none (and `_ctypes` is not in the bundle). `server.py`
runs Windows PowerShell 5.1 (on every Windows 10 and 11) with an inline script (`-EncodedCommand`) that shows
`System.Windows.Forms.FolderBrowserDialog` or `OpenFileDialog` on top of a hidden topmost owner window and writes the chosen
paths to stdout. Every path box can also be typed or pasted into. (The folder dialog is Windows' older tree style; the modern
Explorer-style one needs a COM interface declaration through `Add-Type`, a later polish.)

**Bundle:** `bundle.py build` writes `sf3pc-setup.cmd` next to `sf3install.cmd` when the trace holds the window's server. The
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
SH-2 compiler (`Toolchain/sh-gcc-14.2.0`, a fixed path in SF3Sync's `tools/decomp/hybrid.py`), so the banks step runs only
where that folder is. How it is to reach a player's machine is a question for the owner (`Work/sf3pc/gui3_report.md`).

**Measured (27 Nov, `Work/sf3pc/gui3/`):** the window from the bundle on the owner's discs, S1+S2+S3 with the translation linked,
4 builder workers: 41 minutes (ports 8 min, the builder about 30, the composition 10 s, the record about 1 min), 25,127 files,
3.3 GB; Play starts the game: logos, title, then the Campaign select (Synchronology, Scenario 1, 2, 3 ...). The builder
converts S1 and S2 from the discs again inside its own run (its from-disc key differs from the `pipeline:ports` step's), so
the ports work is done twice on a fresh install (about 7 minutes).

**Later:** the pages are plain forms with big targets, a tick, a path, a button, so a controller-first launcher (P9, Steam
Deck) can follow: the same server and API, another front.
