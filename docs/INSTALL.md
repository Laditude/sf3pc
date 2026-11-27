# The installer

P7's groundwork (27 Nov 2026, branch `p7-groundwork`): the parts of the installer that don't depend on the scenario
banks' layout, which the Saturn side hasn't settled (one bank or three). Code: `tools/installer/` (Python, a CLI; no
GUI yet), the program's folder mode in `p0/src/cdfile.cpp`. Report: `Work/sf3pc/p7_report.md`.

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
                                        [--pipeline] [--build BUILD_DIR]
python -I tools/installer/sf3install.py verify FOLDER [--deep]
python -I tools/installer/sf3install.py upgrade FOLDER [--disc SLOT=IMAGE ...] [--translation PATCHES]
python -I tools/installer/sf3install.py saves import PATH... [--saves DIR] [--program EXE] [--to internal|cartridge] [--replace]
```

Steps: `identify`, `files:<S>` per disc, `pipeline:ports` (S3, S1, S2 linked) and `pipeline:pd` (S3, PD) with
`--pipeline`, `banks` (waits), `record`. Each step is recorded when it ends; a step the record calls done is checked by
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

`sf3pc64 FOLDER` (a disc folder, or an install folder: its `S3/`) instead of a cue. The disc layer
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

## What waits on the banks' layout

- The scenario banks: S1, S2 and the PD as files the generic program runs (the bank files and their ids, the text
  placement, the scenario layer as a unit of the generic program at PC-given addresses with ids from the record, so
  SCENARIO_BANKS, BANK_BATTLES and SPLIT_BATTLE become runtime; the campaign select). The installer's `banks` step
  says so and stops.
- The ports' file ids: `port_scenes --base-count` numbers them after S3's files as today's merged directory does
  (S2's, the PD's, then S1's); one bank or three may change that, so the ports in `pipeline/` are provisional.
- How S1/S2/PD files reach the program: one disc folder per bank (the layer swapping folders) or one merged directory.
- Which bytes the program's S1/S2/PD scene units stand for in an install. The generic program's units were made from
  the developer's port outputs (SF3_WORK): against the discs' own files none match (S3's 273 units and the PD's own
  three modules do); on the PD, 18 of the 28 scene units match the installer's own port's scene originals and 5 its
  retargeted files. The banks' files decide what the record's `build` names for them.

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
