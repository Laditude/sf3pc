"""The installer's banks step (P6, docs/INSTALL.md "The banks"): S1's and S2's scenario banks beside S3's, as files the
generic program runs, from SF3Sync's bank tools (the export SF3SYNC_ROOT names; read only).

The settled layout (SF3Sync docs/SCENARIO_BANKS.md 0, 4, 17; Work/sf3pc/reply_from_saturn_session.md, 27 Nov): bank 0 is
S3 (the root directory), 1 S1, 2 S2, 3 the PD, a directory per bank; the root holds S3's files, the layer _BANKL, the bank
files _BANK0-2, the Campaign select _CAMPSEL and the bank directories; each bank's directory lists S3's files again
(the same extents), the scenario's own files in the places of S3's own-row files and after S3's, by the ids its bank file
names. The bank tools make that layout as the builder's all-in-one Definitive (`definitive`, banks_build.py with
BANKS_ALL), so this step runs that recipe once, from the install's discs and pipeline folder, and lays the image's
directories out again as the install's files:

- every directory, name and id as the image has them (the bank files' rows, maps and swaps name those ids);
- each file once, under FOLDER/banks/files/<dir>/, or the S3 folder's own file where the bytes are S3's;
- the C the builder compiled for a Saturn layout (1ST and the engine modules relinked, the scenario's scene files
  relinked or packed, S3's scene files, EFFECT.BIN's blocks, the sound driver) is the program's own: those files are
  the ones the generic program's units stand for, in their original layout (the PC has no room limits). S3's engine
  modules and scene files, EFFECT.BIN and SOUND.ENV are the S3 folder's; S1's and S2's scene files are the pipeline's
  scene originals (the port's files the units were made from) with the data the bank tools change in them (the
  treasure rows' item ids, S1's ending clip table); a scenario's own build of a module (_S1X033.BIN ...) and the modules
  the bank step changes data in (X002's item rows ...) are the S3 module with the same bytes changed (the difference
  between the builder's build and its bank step's copy, at the same offsets: tables the C reads by address);
- the record names the unit each such file holds (`UNIT` lines: the program's rows, dispatch.cpp), the install's ids
  (`ID`: the bank files', the Campaign select's, the specials block's, the films'; the generic program's variables,
  m3/tools/pc_layer.py) and switches (`OPTS`: the template's), and the Campaign select's data block (`BLOCK`).

The directories' records are the image's with each extent's place and size written again; the system sectors hold
every directory and the path tables; the audio track is the S3 folder's.

How the builder runs (28 Nov 2026, SF3Sync request 37, `bdata`): a player's machine has no SH-2 compiler, and the install
throws the compiled code away anyway (the program's units are the code). So the step runs the builder's DATA-ONLY build
(`build.py definitive --data-only --layout RECORD`: every compile replaced by a stand-in, every data file byte for byte
a normal build's, except S1's VOICE.DAT, which stays whole: the pair S1's original scene files address) whenever a
LAYOUT RECORD for the build is at hand. A record is where a normal build laid the code out (the engine modules', the
layer's and the overlays' link maps: addresses and names of SF3Sync's own code, no game data), made by a normal build
with `--record-layout`; it holds for one template, one switch list and one decomp/ (named so:
`layout-<template>-<switches' SHA-1>-<decomp SHA-1>.json.gz`, both SHA-1s cut to 12; the decomp SHA-1 is the export's as
the installer works it out, `sf3install.decomp_sha1`: the record's own `decomp_sha1` is the builder's copy's, which also
holds the layer's generated banks_map.h, so bundle.py checks it against the export when it ships a record). The installer
bundle carries the records for its export in `sf3sync_src/layouts/` (bundle.py); `--layouts DIR` adds a folder. With no
matching record,
a PLAYER'S install stops with a plain message (this setup has no build plan for this code): the normal build compiles
everything with the SH-2 compiler and is known to drop bank bytes (Work/sf3pc/bdata_report.md), so it runs only on a
developer's explicit opt-in: `sf3install.py install --normal-build`, or SF3PC_ALLOW_NORMAL_BUILD=1 in the environment (set
ALLOW_NORMAL_BUILD). It then runs where the SH-2 compiler is (`toolchain` below: the export's tools/build_paths.py, or for an
export before 22 Dec 2026 SF3_SH2_TOOLCHAIN, else hybrid.py's fixed folder) and writes its own record beside the image; with
no compiler either, the step stops and says so.
bundle.py --record-layout runs the builder itself and is not affected.
"""
import os, re, sys, gzip, json, zlib, struct, hashlib, subprocess, time, threading

CODE_NAME = re.compile(r'^(?:_S[12]|_PD)?(1ST|X\d{3})\.BIN$')     # an engine module, or a scenario's own build of one
ITEM_REMAP = {**{0x1D0 + k: 0x12C + k for k in range(12)}, **{0x1E0 + k: 0x138 + k for k in range(6)}}   # banks_build.py
SCENE_BASE = 0x0605E000
MODULE_BASE = {'X007': 0x06054500, 'X013': 0x06080000}            # (the modules the bank step puts code in)
X022_ROWS_AT = 0x06075EE0 - 0x06070000    # X022.BIN's 60 field rows: 28 bytes, s16 character, s16 file, 3 tiers x 2 x {sector, size / 16}


def rows_only(orig, new, x022):
    """(26 Dec 2026, SF3 Decomp O208, 483f8d50) whether NEW, a Scenario 3 scene file, differs from S3's own ORIG (the same size)
    only in the sector halfwords of its own copy of X022's field rows (+4, +8, ... +24 of each row: the only words the pass
    changes): runs of five or more 28-byte rows whose (character, file) pairs are X022's (X022 the S3 module's bytes; five, as the
    pass's scene_copies counts a table). The headquarters scenes hold one (lib_town1.c sc_hq_sprites, read by sc_hq_members'
    HQ_SHEET_LOAD from the file in Saturn memory); the combined editions' space pass moves its sectors with the sheets, as it
    moves X022's own. Any other difference (a character, a file, a size, a byte outside the rows) is not one, so a later change of
    the pass shows at install"""
    if len(orig) != len(new) or orig == new or len(x022) < X022_ROWS_AT + 60 * 28: return False
    ok = bytearray(len(orig))
    for a, n in x022_tables(orig, x022):
        for k in range(n):
            for t in range(6): ok[a + 28 * k + 4 + 4 * t:a + 28 * k + 6 + 4 * t] = b'\x01\x01'
    return all(ok[i] for i in range(len(orig)) if orig[i] != new[i])


def x022_tables(b, x022):
    """(O208) the copies of X022's field rows in B: (start, rows) of each run of five or more 28-byte rows whose (character, file)
    pairs are X022's (X022 the S3 module's bytes; five, as the pass's scene_copies counts a table); none when X022 is too short"""
    if len(x022) < X022_ROWS_AT + 60 * 28: return []
    pairs = {bytes(x022[X022_ROWS_AT + 28 * i:X022_ROWS_AT + 28 * i + 4]) for i in range(60)}
    paired = lambda a: 0 <= a <= len(b) - 28 and bytes(b[a:a + 4]) in pairs
    out = []
    for a in range(0, len(b) - 27, 2):
        if not paired(a) or paired(a - 28): continue
        n = 1
        while paired(a + 28 * n): n += 1
        if n >= 5: out.append((a, n))
    return out


def x022_rows_bytes(b, x022):
    """(O208) the bytes of B's copies of X022's field rows, one after the other (x022_tables)"""
    return b''.join(bytes(b[a:a + 28 * n]) for a, n in x022_tables(b, x022))


def hq_rows_taken(orig, built, x022):
    """(26 Dec 2026, SF3 Decomp O208) S3's own file ORIG with the sectors of its copy of X022's field rows taken from BUILT, the
    image's file of the same name, which the builder compiled. For such a file the program keeps S3's own bytes and runs the
    scene's C (compose's 'S3 file the builder compiled'); the space pass moves the sectors in the image's file with the sheets,
    and the C reads them from the file in Saturn memory (lib_town1.c sc_hq_sprites). Only the sector halfwords (+4, +8, ... +24
    of each row) are taken, and only when each file holds one such table, of the same rows (their count and (character, file)
    pairs) and the same size halfwords; None otherwise, or when the sectors are the same. The result passes rows_only against
    ORIG, so s3_scene_unit gives the scene its unit"""
    ta, tb = x022_tables(orig, x022), x022_tables(built, x022)
    if len(ta) != 1 or len(tb) != 1 or ta[0][1] != tb[0][1]: return None
    (a, n), (b, _) = ta[0], tb[0]
    out = bytearray(orig)
    for k in range(n):
        ra, rb = bytes(orig[a + 28 * k:a + 28 * k + 28]), bytes(built[b + 28 * k:b + 28 * k + 28])
        if ra[:4] != rb[:4] or any(ra[6 + 4 * t:8 + 4 * t] != rb[6 + 4 * t:8 + 4 * t] for t in range(6)): return None
        for t in range(6): out[a + 28 * k + 4 + 4 * t:a + 28 * k + 6 + 4 * t] = rb[4 + 4 * t:6 + 4 * t]
    return bytes(out) if out != orig else None


def s3_scene_unit(name, data, orig, x022):
    """(O208) the scene unit of NAME, a root file of S3's names (an X1 file) laid out with DATA where S3's own is ORIG, when the
    two differ only as rows_only allows (the unit's C reads the rows from the file); else None: the file's own bytes run"""
    return 's3sc_' + name[:-4].lower() if name.upper().startswith('X1') and rows_only(orig, data, x022) else None


def no_c_line(names):
    """(O208) the setup log's line for the root X1 files of S3's names laid out with other bytes than S3's and no unit: those
    scenes run as their own SH-2 bytes, without their C; None when there are none"""
    return ('  Scenario 3 scenes that run without their C (the file is not S3\'s but for its field rows\' sectors, so its own '
            'bytes run): ' + ', '.join(sorted(names))) if names else None


def rows_kept_line(names):
    """(O208) the setup log's line for the Scenario 3 scene files the builder compiled whose copy of X022's field rows in the
    image differs from S3's in more than the sectors (hq_rows_taken took nothing): S3's own rows are kept for them; None when none"""
    return ('  Scenario 3 scenes the builder compiled whose field rows in the image differ from S3\'s in more than their sectors '
            '(S3\'s own rows kept): ' + ', '.join(sorted(names))) if names else None
# the modules whose relinked maps the bank step links S1's transplanted code through (banks_build.py RELINKED_BATTLE + 1ST,
# s1_transplant's remap): relink_back turns that code's words back with these maps only
TRANSPLANT_MAPS = ('X001', 'X002', 'X003', 'X005', 'X006', 'X007', 'X011', 'X012', 'X013', 'X014', '1ST')
PC_FIXED = {'CONFIG_PAGE'}         # compile-time in the generic program (m3/tools/rt_hand.json "fixed"; BANK_BATTLES runtime since bdata)
# Saturn-only by nature (m3/tools/rt_hand.json "fixed"): an item that turns one of these on is left out of a PC install.
# (8 Dec 2026) Until now every "4MB only" item (the catalog's cart_only) was left out, for RAMCART_CACHE's sake. But
# cart_only also marks items that only need the cartridge's memory (Extended Spells, Skill Tree, Spell Looks), and the PC
# always has that memory (the 4 MB cartridge is mapped; PC_NATIVE.md "Memory"), so those stay in.
# (16 Dec 2026, R7, the lead) FX_SHARED_HOOK (the shared effect colour hook, a developer item): its call in 1ST's s1st_cram_queue
# and X014's state word (FXH_SET) are compiled only off PLATFORM_PC, so on the PC a ticked item would change nothing.
SATURN_ONLY = {'RAMCART_CACHE', 'FX_SHARED_HOOK'}
# not on the PC yet (15 Dec 2026): a switch whose C reads tables the decomp's builder makes from the player's disc at build time
# (a *_gen.h, as weapon_colours_gen.h was before the install made its tables: PC_NATIVE.md 32), which the PC install doesn't
# make yet. An item that turns one on is unavailable on the PC, with the reason, and left out like SATURN_ONLY's; so its lines
# need not be in an install (TEXT_ALSO). BOOKCASE_SECTIONS (the Expanded Bookcase, SF3Sync r6 c9cbbbfb): x025.c's section rows
# (bookcase_sections_gen.h at 0x06078C24) and, with FIX_S2_BOOKCASE, Scenario 2's bookcase files in the new sections
# (tools/decomp/banks_build.py s2_book_sections and the 0x426 labels), made only with the switch on at build time.
# (16 Dec 2026, the lead) COMBAT_POLYS_552 (Combat Models up to 552 Polygons): the Saturn's only for now. combat_polys.h compiles
# it off under PLATFORM_PC, so the PC keeps 512 polygons a side (pc_model_polys 0, p0/src/sglbuf.cpp) until the colour ramps
# are moved off the far side's records (PC_NATIVE.md 24.2, 24.4); a ticked item would change nothing there. Its reason is its
# own (launcher.msg.pc_not_yet_polys, pcapp core.saturn_only_items)
# (17 Dec 2026, the lead; SF3Sync b30d8f1e, dfc1) DIFFICULTY_CONFIG (Difficulty Config) was here until the PC had its page: its
# settings are set on the options' Difficulty page, which the PC doesn't have (CONFIG_PAGE, PC_FIXED). (18 Dec 2026, the owner's
# DC-PC "A)") Now the PC's Escape menu has its own Difficulty page (Menu > Game > Difficulty, runtime/app/frontend.cpp) writing the
# same five flag bytes, and X012's x012_dcfg is compiled for the PC and called while the switch is on (the decomp's PLATFORM_PC arm):
# the item is available on the PC like any other
PC_NOT_YET = {'BOOKCASE_SECTIONS', 'COMBAT_POLYS_552'}
# runtime in the program but left out of an install's switches: none now. SPLIT_BATTLE (the builder's recipe turns it on for
# every engine stage) was left out from bdata (28 Nov 2026: p6b_s2_save's "write of 0x00000000" in su_cont at the Continue)
# to splitrec (29 Nov 2026): save_unified.h's SU_CONT_REC came out 0 in the transformed C, because the transform's macro
# merge kept the #else arm's `#define SU_CONT_REC 0` unconditional after the #if arm's nested `#ifdef SPLIT_REC_ADDR`
# definitions. The merge now renames an arm's definitions in a nested conditional on the builder's defines and picks them
# at run time (m3/tools/rt_transform.py nested_arms): SU_CONT_REC is SPLIT_REC_ADDR (0x1CF00000, m3/tools/pc_layer.py) with
# the switch on, 0 with it off, so the switch goes into switches.txt as on the builder's image (a program built before
# splitrec still has the 0: such a program and an install with SPLIT_BATTLE on don't go together)
PC_LEFT_OUT = set()
# the builder's own defines the generic program has as runtime switches (m3/tools/rt_model.py BUILDER_SWITCHES): taken from
# the engine stages' flags like the recipe's OPT_ switches (sync, 29 Nov 2026: -DBANK_SYNC=1, the Synchronology)
PC_BUILDER_SWITCHES = ('BANK_SYNC',)
ID_FLAGS = ('BANK_FILE_S3', 'BANK_FILE_S1', 'BANK_FILE_S2', 'BANK_FILE_PD', 'CAMPSEL_FILE', 'SPEC_BLOCK_FILE',
            'MON_BANK_FILE', 'FILM_OPEN_N', 'FILM_OPEN_ID0', 'FILM_OPEN_ID1', 'FILM_OPEN_ID2', 'FILM_LOGO_N',
            'FILM_LOGO_ID0', 'FILM_LOGO_ID1', 'FILM_LOGO_ID2', 'BPREP_FILE', 'EMBLEM_FILE')
BPREP_CODE = 0x4000                # the battle preparation screen's file: its code's part (battle_prep.h BPREP_CODE_BYTES), the pictures after it
# (13 Dec 2026) the Synchronology's switch emblem (SF3Sync decomp/include/sync_emblem.h): _EMBLEM.BIN's code part (EMBLEM_CODE_BYTES,
# what X002 loads), and the PC's large pictures (EM10 B: the film's still frames averaged and enlarged 4x, 1280 x 896), which the
# builder's emblem step writes beside the file with EMBLEM_PC=1 (never on the disc) and the install keeps beside layout.txt, where
# the window reads them (runtime/app/frontend.cpp emblem_overlay)
EMBLEM_CODE = 0x1000
EMBLEM_PC_FILE = 'emblem_4x.bin'


def sha1(b): return hashlib.sha1(b).hexdigest()


# ---- the builder's run ----
BUILD_STAGES = 16                  # the stages the builder's Definitive run says (measured 27 Nov: 16 lines); about, for the window's bar
NOT_STAGES = ('Disk space', 'Building SF3Sync', 'This compiles')      # (its opening lines: what it does, not a stage)-----------------------------------------------------------------------------------------
STAMP = 'sf3pc_banks_stamp.json'

def test_hook(step):
    """the install's test hook (never set in real use): SF3PC_TEST_STEPS is "step=what,..." (ports=stub, banks=fail or stub), or the
    path of a file holding that text, read each time (so a retry can change it). -> what, or None"""
    v = os.environ.get('SF3PC_TEST_STEPS', '')
    if v and os.path.isfile(v): v = open(v, encoding='utf-8').read()
    for part in re.split(r'[,\s]+', v.strip()):
        if part.startswith(step + '='): return part.split('=', 1)[1]
    return None


FAKE_BUILDER_FAIL = "\n".join([
    "import sys",
    "print('[ 1766.3]     1 files not built')",
    "print('[ 1840.0] STE Writing Scenario 1 bank file and its own builds of the battle engine parts.')",
    "print(\"[ 1847.2]     the items' text is 1600 bytes, X003's room 1568\")",
    "print('[ 1847.2] BAD The build stopped while writing Scenario 1 bank files. The lines above say where.')",
    "print('failed after 1847 s: ')",
    "sys.exit(1)"])



def built_image(out):
    cue = next((os.path.join(out, f) for f in os.listdir(out) if f.endswith('.cue')), None) if os.path.isdir(out) else None
    recp = cue and cue[:-4] + '.sf3sync.json'
    return (cue, recp) if cue and os.path.isfile(recp) else (None, None)


def drop_kept(folder):
    """(26 Dec 2026, from R10) the kept image is not to be kept: its stamp goes, so run_builder builds it again"""
    p = os.path.join(folder, 'pipeline', 'banks', STAMP)
    if os.path.isfile(p): os.remove(p)


def audio_entry(old_lba, old_size, t2, audio, data_end):
    """(26 Dec 2026, a player's R9 install) the new place of the image's audio track entry (CDDA2, at OLD_LBA past the data
    track): in S3's first audio track when the install has one (AUDIO: compose's list from S3's layout.txt; T2: the image's
    track 2, its INDEX 01); without one (S3 linked as its Track 1 .bin or a cooked .iso: S3's layout has no AUDIO line) an
    empty entry at the data track's end DATA_END, as the patcher's images have it (SF3Sync tools/disc/patch_view.py). S3's audio
    track with an image that has none is an image from before the .cue was linked: kept_audio_stale has it built again first.
    -> (lba, size)"""
    if audio and t2 is not None: return audio[0][2] + (old_lba - t2), old_size
    if not audio: return data_end, 0
    raise RuntimeError("S3's folder has an audio track, the builder's image has none (made from S3's data track alone): "
                       "run the install again")


def kept_audio_stale(folder, cue_tracks):
    """(26 Dec 2026) the kept builder's image has no audio track while S3's folder has one (the image made from S3's Track 1
    .bin, the .cue linked since): its stamp goes (drop_kept), so run_builder builds it again. -> True when dropped"""
    out = os.path.join(folder, 'pipeline', 'banks')
    cue, _ = built_image(out)
    lay = os.path.join(folder, 'S3', 'layout.txt')
    if not cue or not os.path.isfile(lay) or not os.path.isfile(os.path.join(out, STAMP)): return False
    with open(lay, encoding='ascii', errors='replace') as f:
        if not any(ln.startswith('AUDIO ') for ln in f): return False
    if len(cue_tracks(cue)) > 1: return False
    drop_kept(folder)
    return True


# ---- data-only or normal: the layout record, the SH-2 compiler ----
# the builder template the banks are built from: the Definitive, unless the install names another edition (sf3install install
# --template, kept in the record's `template`: the Base, ED1 10 Dec 2026). The functions below take the template; a layout
# record holds for one template (bundle.py --record-layout makes this one's)
TEMPLATE = 'definitive'
LAYOUTS = 'layouts'                # the bundle's folder of layout records: sf3sync_src/layouts/, beside the export's folder
LAYOUT_TMP = 'layout_record.json.gz'
# switches SF3Sync's data-only build can't make yet (its OPEN_ISSUES O160): a template with one of them needs the normal build
# (BATTLE_PREP was one until 12 Dec 2026)
DATA_ONLY_NOT = {'MENU_BATTLE_SKIP': "Battle Scene Skip (MENU_BATTLE_SKIP) has no stand-in in SF3Sync's data-only build yet"}


def pc_settings(root):
    """the item settings every builder run on the PC passes (`--setting ITEM.SETTING=VALUE`; the plan below takes the same):
    each film item with a `form` setting (the export's catalog/core/films/) at `original`. The builder compacts the largest
    films when the all-in-one is over an 80-minute CD (the owner's rule, SF3Sync round 35: "compact versions used only if no
    disc space"); the PC has no disc to fit, and the compactor (tools/video/cinepak.py) needs numpy and its own folder on the
    import path, which the setup's Python has neither of (9 Dec 2026: the install stopped at the banks step on decomp
    6697646e, FILM_END_S3=2). An export with no such items gets none (as before)."""
    d = os.path.join(root, 'tools', 'builder', 'catalog', 'core', 'films')
    out = []
    for n in sorted(os.listdir(d)) if os.path.isdir(d) else []:
        if not n.endswith('.json') or n == 'folder.json': continue
        try:
            with open(os.path.join(d, n), encoding='utf-8') as f: it = json.load(f)
        except (OSError, ValueError):
            continue
        st = next((x for x in it.get('settings') or [] if isinstance(x, dict) and x.get('id') == 'form'), None)
        if it.get('id') and st and 'original' in [c.get('value') for c in st.get('choices') or []]:
            out.append(f"{it['id']}.form=original")
    return out


def setting_args(root):
    return [x for st in pc_settings(root) for x in ('--setting', st)]


# the builder's plan as build.py makes it (template, its defaults, the --disc images over the settings' discs, the --setting
# values as build.py puts them in): its switches, which name the layout record. Run by the export's own Python modules, read
# only (-B: no bytecode written)
PLAN_PY = r'''
import os, sys, json
root, template, discs, saturn_only = sys.argv[1], sys.argv[2], json.loads(sys.argv[3]), set(json.loads(sys.argv[4]))
settings = json.loads(sys.argv[5]) if len(sys.argv) > 5 else []
sys.path.insert(0, os.path.join(root, 'tools', 'builder'))
import app_paths, server
s = app_paths.load_settings()
s['discs'] = dict(s.get('discs') or {})
s['discs'].update({k: os.path.abspath(v) for k, v in discs.items()})
cat = server.get_catalog()
tm = cat.items.get(template) or {}
# items that turn on a Saturn-only switch (SATURN_ONLY, e.g. RAMCART_CACHE) or one not on the PC yet (PC_NOT_YET) are never on PC;
# other "4MB only" items stay
sel = {'template': template, 'enabled': [i for i in dict.fromkeys(tm.get('defaults') or [])
                                         if not saturn_only & set((cat.items.get(i) or {}).get('switches') or [])], 'disabled': []}
for st in settings:
    k, _, v = st.partition('=')
    item, _, sid = k.partition('.')
    sel.setdefault('settings', {}).setdefault(item, {})[sid] = v
plan = server.make_plan(sel, s)
print('PLAN ' + json.dumps({'template': plan.get('template'), 'recipe': plan.get('recipe'), 'switches': list(plan.get('switches') or [])}))
'''


# the mods with lines of their own in SF3Sync's data/text/added_lines.csv and shared_lines.csv that a profile can tick after setup
# (16 Dec 2026: HQ_SELL, SF3Sync c6cb9b67's selling from HQ storage, lines 0x87F-0x881; without them its question and its
# "Items sold" window read "?" in an install whose plan has it off, such as a Base Edition's)
TEXT_ALSO = ('BLACKSMITH', 'RESTORED_FRIENDSHIPS', 'ROGAN_JOINS', 'HQ_SELL')


# (17 Dec 2026, SF3 Decomp 5c3a1cb8, the data editor's edit sets) the builder's steps take the ticked edit sets' shop files and
# tables folders from these variables (tools/builder/recipes.py shop_inventories and table_env; read by banks_build.py,
# tools/data/shop_inventory.py and table_pass.py). An install's build is its template's and takes no player's mods (edit sets
# are not applied on the PC), so one left in the owner's environment must not reach it: builder_env leaves them out
EDIT_SET_ENV = ('SF3_SHOP_SETS', 'SF3_TABLE_SETS')


def builder_env(data, tmp):
    """the builder's environment, one for all its runs: the install's banks step and check-only run, and a bundle's
    --record-layout (bundle.make_layout), so a record made at bundle time plans the switches the install that looks for it
    plans. SF3_NO_DEV_DISCS: the builder takes only the discs passed, never a developer's disc list it finds on the machine
    (SF3Sync request 41, 3fbbaeb3; an older export ignores it). Without it a bundle made on a machine whose list has the PD
    recorded PD_PORTRAITS on (132 switches) and no S1/S2/S3 install found its record (131), 9 Dec 2026. SF3_TEXT_ALSO (12 Dec 2026):
    the lines of the mods that start off (TEXT_ALSO) go into every install's text banks: the program runs them as switches, and
    without their lines the Blacksmith's menu read "?". SF3_ITEM_TEXT_ALT (12 Dec 2026): the items' texts in every form beside the
    banks' own (item_text_table), and the element icons in every install's banks. EMBLEM_PC (13 Dec 2026): the switch emblem's step also writes the PC's large pictures
    (EMBLEM_PC_FILE). EDIT_SET_ENV (17 Dec 2026): left out (EDIT_SET_ENV) """
    env = {k: v for k, v in os.environ.items() if k.upper() not in EDIT_SET_ENV}
    return dict(env, SF3SYNC_BUILDER_DATA=data, PYTHONDONTWRITEBYTECODE='1', TMP=tmp, TEMP=tmp, TMPDIR=tmp, SF3_NO_DEV_DISCS='1',
                SF3_TEXT_ALSO=','.join(TEXT_ALSO), SF3_ITEM_TEXT_ALT='1', EMBLEM_PC='1')


ITEM_TEXT, ITEM_TEXT_HEAD = 'itemtext.txt', 'sf3-itemtext 1'     # INSTALL/banks/itemtext.txt (p0/src/itemtext.cpp reads it)
# (18 Dec 2026, the owner's PSN1 A) the snow ground: the banks step's build with SNOW_PC=1 (SF3Sync banks_build.py snow_pc, every install with
# the banks, whatever the switches) puts the snow twins' containers in the image (laid out by compose as any file of the bank tools) and
# writes 1ST's table as BANKS/snow_ground/snow_table.bin, which compose copies to INSTALL/banks/snow_table.bin (p0/src/snowtab.cpp reads it)
SNOW_TABLE = 'snow_table.bin'


def item_text_table(work):
    """Item descriptions (WEAPON_TEXT) as a choice made in play: the banks hold the edition's form of the items' descriptions and names,
    and the program puts another in as it opens one, from this table of every form. The builder's item text step writes it for each
    scenario's banks (SF3Sync tools/text/item_text.py, SF3_ITEM_TEXT_ALT: WORK/itemtext_<scenario>_alt.txt) -> (the tables as one,
    {scenario: lines}); (None, {}) from a pipeline without them"""
    lines, parts = set(), {}
    for n in sorted(os.listdir(work)):
        m = re.fullmatch(r'itemtext_(s\d)_alt\.txt', n)
        if not m: continue
        ls = open(os.path.join(work, n), encoding='ascii').read().splitlines()
        if not ls or ls[0] != ITEM_TEXT_HEAD: raise RuntimeError(f'{n}: not an item text table this setup knows ({ls[:1]})')
        parts[m.group(1).upper()] = len(ls) - 1
        lines |= set(ls[1:])
    if not parts: return None, {}
    return ('\n'.join([ITEM_TEXT_HEAD] + sorted(lines, key=lambda x: (x[0], int(x.split()[1]), x))) + '\n').encode(), parts


def switch_sig(switches):
    return hashlib.sha1(','.join(sorted(switches)).encode()).hexdigest()[:12]


def layout_name(template, switches, decomp_sha1):
    """a layout record's file name: the template, its switch list's and the export's decomp/ SHA-1s (12 digits each; the
    decomp one as sf3install.decomp_sha1 has it)"""
    return f'layout-{template}-{switch_sig(switches)}-{(decomp_sha1 or "unknown")[:12]}.json.gz'


def layout_info(path):
    """a layout record's head (SF3Sync tools/decomp/dataonly.py): {format, switches, decomp_sha1 (the builder's copy's:
    the export's decomp/ with the layer's banks_map.h), files (count)}, or None"""
    try:
        with (gzip.open if path.endswith('.gz') else open)(path, 'rt', encoding='utf-8') as f: r = json.load(f)
    except (OSError, ValueError, EOFError):
        return None
    if not isinstance(r, dict) or 'switches' not in r or 'files' not in r: return None
    return dict(format=r.get('format'), switches=list(r['switches']), decomp_sha1=r.get('decomp_sha1'), files=len(r['files']))


def layout_dirs(root, extra=()):
    """where layout records are looked for: the bundle's sf3sync_src/layouts/ (beside the export's folder), then EXTRA"""
    out = [os.path.join(os.path.dirname(os.path.abspath(root)), LAYOUTS)] + [os.path.abspath(d) for d in extra if d]
    return list(dict.fromkeys(out))


def find_layout(dirs, template, switches, decomp_sha1):
    """the layout record for TEMPLATE, SWITCHES (None: not known, then the only record of the template and decomp/) and
    the export's DECOMP_SHA1 among DIRS' layout-*.json[.gz] files: the decomp by the name (the bundle's check, above), the
    switch list by the record's contents -> (path, info) or (None, why)"""
    cand, seen = [], 0
    for d in dirs:
        if not os.path.isdir(d): continue
        for n in sorted(os.listdir(d)):
            if not (n.startswith(f'layout-{template}-') and n.endswith(('.json.gz', '.json'))): continue
            seen += 1
            if not decomp_sha1 or not n.split('.')[0].endswith('-' + decomp_sha1[:12]): continue
            info = layout_info(os.path.join(d, n))
            if not info: continue
            if switches is not None and sorted(info['switches']) != sorted(switches): continue
            cand.append((os.path.join(d, n), info))
    if switches is None and len(cand) > 1:
        return None, f'{len(cand)} records for this decomp/ and the switch list unknown'
    if cand: return cand[0]
    return None, (f'none of the {seen} layout records there is for this template, switch list ({switch_sig(switches or [])}) '
                  f'and decomp/ ({(decomp_sha1 or "?")[:12]})' if seen else 'no layout record there')


def toolchain(root):
    """the SH-2 compiler's folder a normal build compiles with, or None when sh2eb-elf-gcc is not there. Since SF3 Decomp's
    fixed-paths-2 (22 Dec 2026) the export's tools/build_paths.py is the one place a build finds its compilers (hybrid.py's
    `TC = build_paths.folder('sh2')`): its answer is asked here (`--json`, this process's environment: SF3_SH2_TOOLCHAIN,
    then the setup's saturn_toolchain folder beside SF3PC_INSTALLER's, then the developer's folders unless
    SF3_NO_DEV_TOOLCHAIN=1). An older export has no build_paths.py: SF3_SH2_TOOLCHAIN, else the folder hybrid.py names
    (`TC = os.environ.get('SF3_SH2_TOOLCHAIN') or r'...'`)"""
    tc = build_paths_folder(root, 'sh2')
    if tc is False:                                  # (an export before build_paths.py)
        tc = os.environ.get('SF3_SH2_TOOLCHAIN')
        if not tc:
            try:
                m = re.search(r"^TC\s*=\s*os\.environ\.get\(\s*'SF3_SH2_TOOLCHAIN'\s*\)\s*or\s*r?'([^']+)'",
                              open(os.path.join(root, 'tools', 'decomp', 'hybrid.py'), encoding='utf-8', errors='replace').read(), re.M)
                tc = m and m.group(1)
            except OSError:
                tc = None
    if tc and any(os.path.isfile(os.path.join(tc, 'sh2eb-elf-gcc' + x)) for x in ('.exe', '')): return tc
    return None


def build_paths_folder(root, name):
    """the folder ROOT's tools/build_paths.py gives the set NAME (sh2, m68k, mingw) in this process's environment; None when it
    names none or can't be asked; False when ROOT has no build_paths.py (an export before 22 Dec 2026)"""
    bp = os.path.join(root, 'tools', 'build_paths.py')
    if not os.path.isfile(bp): return False
    try:
        r = subprocess.run([sys.executable, '-I', '-B', bp, '--json'], cwd=root, capture_output=True, text=True,
                           encoding='utf-8', errors='replace', timeout=120)
        j = json.loads(r.stdout) if r.returncode == 0 else {}
    except (OSError, subprocess.SubprocessError, ValueError):
        return None
    s = (j.get('sets') or j).get(name) if isinstance(j, dict) else None      # ({set: {folder, from}}; `sets` as the lead wrote it)
    if not isinstance(s, dict) or s.get('from') == 'missing': return None
    return s.get('folder') or None


def plan_switches(root, env, discs, template=TEMPLATE):
    """the builder's switch list for TEMPLATE with DISCS (PLAN_PY in the builder's environment ENV) -> (list, None) or (None, why)"""
    try:
        r = subprocess.run([sys.executable, '-I', '-B', '-c', PLAN_PY, root, template, json.dumps(discs), json.dumps(sorted(SATURN_ONLY | PC_NOT_YET)),
                            json.dumps(pc_settings(root))], cwd=root, env=env,
                           capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=300)
    except (OSError, subprocess.SubprocessError) as ex:
        return None, f'{type(ex).__name__}: {ex}'
    line = next((ln for ln in r.stdout.splitlines() if ln.startswith('PLAN ')), None)
    if r.returncode or not line:
        return None, (r.stderr.strip().splitlines() or [f'exit {r.returncode}'])[-1]
    p = json.loads(line[5:])
    if p.get('template') != template: return None, f'the builder has no template {template}'
    return p['switches'], None


ALLOW_NORMAL_BUILD = os.environ.get('SF3PC_ALLOW_NORMAL_BUILD', '') not in ('', '0')   # the developer's opt-in (install --normal-build)


def choose_build(root, env, discs, decomp_sha1, extra_dirs=(), say=print, template=TEMPLATE):
    """data-only or normal (the module's text) for TEMPLATE -> dict(mode 'data-only' | 'normal', layout (path), layout_sha1,
    switches, toolchain, why); raises RuntimeError with a plain message when neither can run here"""
    switches, why_plan = plan_switches(root, env, discs, template)
    if switches is None: say(f"  the builder's plan: not read ({why_plan}): the layout record is matched by template and decomp/ only")
    dirs = layout_dirs(root, extra_dirs)
    lay, info = find_layout(dirs, template, switches, decomp_sha1)
    tc = toolchain(root)
    blocked = sorted({s.split('=')[0] for s in switches or []} & set(DATA_ONLY_NOT))
    how = dict(switches=switches, switch_sig=switch_sig(switches) if switches is not None else None, toolchain=tc, looked_in=dirs)
    if lay and not blocked:
        return dict(how, mode='data-only', layout=lay, layout_sha1=sha1(open(lay, 'rb').read()),
                    why=f'layout record {os.path.basename(lay)} ({info["files"]} files)')
    no_lay = (f'the template turns on {", ".join(blocked)}: ' + '; '.join(DATA_ONLY_NOT[b] for b in blocked)) if blocked else \
        f'{info} (looked in {", ".join(dirs)})'
    if not ALLOW_NORMAL_BUILD:
        raise RuntimeError(
            "this setup has no build plan for this code, so the scenario banks can't be made here: "
            + (f"the build's switches include {', '.join(blocked)}, which the data-only build can't make yet. "
               if blocked else
               f"it carries no layout record for this SF3Sync version (decomp {(decomp_sha1 or '?')[:12]}). ")
            + "Get the setup that matches this version of the game, or install Scenario 3 alone. "
              "(Developers: install --normal-build or SF3PC_ALLOW_NORMAL_BUILD=1 compiles the banks the long way, "
              "which is known to drop bytes.)")
    if tc:
        return dict(how, mode='normal', layout=None, layout_sha1=None, why=f'no data-only build: {no_lay}; the SH-2 compiler is at {tc}')
    raise RuntimeError(
        "the scenario banks can't be made on this computer: "
        + (f"the build's switches include {', '.join(blocked)}, which the data-only build can't make yet, "
           if blocked else
           f"this installer has no layout record for the {template} template's switches and this SF3Sync version "
           f"(decomp {(decomp_sha1 or '?')[:12]}; looked in {', '.join(dirs)}), ")
        + "and the SH-2 compiler a full build needs is not here. Use the installer bundle made for this SF3Sync version (it "
          "carries the layout record), or install Scenario 3 alone")


def read_stamp(path):
    """the stamp, or None when there is none or it can't be read (empty or cut short by a full disk or a kill: no stamp)"""
    try:
        with open(path, encoding='utf-8') as f: return json.load(f)
    except (OSError, ValueError):
        return None


def write_stamp(path, stamp):
    """the stamp by a .part file renamed when whole (an interrupted write never leaves a short stamp under the name)"""
    with open(path + '.part', 'w', encoding='utf-8') as f:
        json.dump(stamp, f, indent=1)
        f.flush()
        os.fsync(f.fileno())
    os.replace(path + '.part', path)


PREFLIGHT_FAKE = ("import sys\nprint('[    0.0] STE Checking before a build (no image is made).')\n"
                  "print('[    0.0] BAD test hook: a disc the build cannot use.')\nprint('check FOUND PROBLEMS after 0 s')\nsys.exit(1)\n")


def preflight_available(root):
    """whether the pipeline at ROOT has the builder's check-only run (`build.py definitive --check`, SF3Sync 30 Nov 2026):
    its build.py names the switch and checkrun.py is there (a bundle made from a trace may lack the file)"""
    try:
        src = open(os.path.join(root, 'tools', 'builder', 'build.py'), encoding='utf-8', errors='replace').read()
    except OSError:
        return False
    return "'--check'" in src and os.path.isfile(os.path.join(root, 'tools', 'builder', 'checkrun.py'))


def run_preflight(folder, discs, root, say, log, tick=None, template=TEMPLATE):
    """the builder's check-only run with the arguments the banks step's build will use (same discs, same TEMPLATE), before
    anything is built: 8-10 s when the discs were seen before, about 100 s the first time. -> (ok, problems): the builder's own
    BAD / `problem:` lines in plain words; a line `still checking` every 15 s through SAY (and TICK(seconds)) while it runs"""
    out = os.path.join(folder, 'pipeline', 'banks')
    tmp = os.path.join(folder, 'pipeline', 'tmp')
    os.makedirs(out, exist_ok=True)
    os.makedirs(tmp, exist_ok=True)
    env = builder_env(os.path.join(folder, 'pipeline'), tmp)
    cmd = [sys.executable, '-I', '-B', '-X', 'utf8', os.path.join(root, 'tools', 'builder', 'build.py'), template, '--check', '--force',
           '--out', out] + [f'--disc={s}={discs[s]}' for s in ('S3', 'S1', 'S2', 'PD') if s in discs] + setting_args(root)
    if test_hook('preflight') == 'fail':
        cmd = [sys.executable, '-I', '-B', '-c', PREFLIGHT_FAKE]
    problems, t0 = [], time.time()
    stop = threading.Event()

    def beat():
        while not stop.wait(15):
            n = round(time.time() - t0)
            say(f'  still checking ({n} s)')
            if tick: tick(n)
    threading.Thread(target=beat, daemon=True).start()
    try:
        with subprocess.Popen(cmd, cwd=root, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                              encoding='utf-8', errors='replace') as p:
            for ln in p.stdout:
                log.write(ln); log.flush()
                m = re.match(r'\s*\[\s*[\d.]+\]\s+(STE|BAD|ERR) (.*)', ln)
                if m and m.group(1) == 'STE': say('   ', m.group(2).rstrip()[:200])
                elif m:                    # (the builder's own count line "The check found N problem(s)..." is not a problem)
                    problems += [x.strip() for x in m.group(2).splitlines() if x.strip() and not re.match(r'The check found \d+ problem', x.strip())]
                elif ln.lstrip().startswith('problem:'): problems.append(ln.strip()[len('problem:'):].strip())
    finally:
        stop.set()
    if p.returncode and not problems:
        problems.append(f"the builder's check stopped without a reason (exit {p.returncode}; logs/preflight.log)")
    return p.returncode == 0, problems


SHOP_ENV = 'SF3_SHOP_INVENTORIES'


def shop_sig(env):
    """the owner's shop inventories workbook the builder reads (SF3Sync's Extended shop lists, 14 Dec 2026: SF3_SHOP_INVENTORIES,
    passed on by builder_env) as a stamp entry, {} without one (so a stamp made before it still matches): a changed workbook is a
    new build, as a changed disc is"""
    p = env.get(SHOP_ENV) or ''
    if not p: return {}
    try:
        with open(p, 'rb') as f: return {'shop_inventories': sha1(f.read())}
    except OSError:
        return {'shop_inventories': 'missing ' + os.path.basename(p)}


def run_builder(folder, discs, root, say, log, stamp=None, progress=None, decomp_sha1=None, extra_layouts=(), template=TEMPLATE):
    """SF3Sync's builder, TEMPLATE (`definitive`, the all-in-one: S3, S1, S2 and the layer; or another edition of its recipe,
    the Base's `base-edition`), from the pipeline's discs (the
    linked translation images where given), its data folder FOLDER/pipeline (the from-disc preparation pipeline:ports
    made: the same key, so the builder takes it as it is), into FOLDER/pipeline/banks. Data-only with a layout record,
    else normal with the SH-2 compiler (choose_build; the module's text); a normal build also writes its layout record
    beside the image (`--record-layout`: a bundle can carry it). An image there built from the same inputs (STAMP: the
    discs' content hashes, the pipeline's tools and decomp, how it was built, and the owner's shop inventories workbook when
    SF3_SHOP_INVENTORIES names one: shop_sig) is kept. PROGRESS(step, done, total,
    text) (the window's stages) is told each of the builder's stages as it starts: its own plain-English line, counted
    against BUILD_STAGES (about; it grows past it, never shows more done than total). -> (the image's .cue, its record,
    how: choose_build's dict with the run's facts)"""
    progress = progress or (lambda *a: None)
    out = os.path.join(folder, 'pipeline', 'banks')
    os.makedirs(out, exist_ok=True)
    tmp = os.path.join(folder, 'pipeline', 'tmp')
    os.makedirs(tmp, exist_ok=True)
    env = builder_env(os.path.join(folder, 'pipeline'), tmp)
    env['SNOW_PC'] = '1'                      # (PSN1 A) the snow ground's containers and table: this build only (SNOW_TABLE; an image
                                              # made before needs no stamp entry: the export that has SNOW_PC is new, the stamp's tools differ)
    if test_hook('banks') == 'fail':          # (the test hook: no plan or compiler needed, the failure comes at once)
        how = dict(mode='normal', layout=None, layout_sha1=None, switches=None, why='test hook')
    else:
        how = choose_build(root, env, discs, decomp_sha1, extra_layouts, say, template)
    say(f"  the builder's run: {how['mode']}: {how['why']}")
    stamp = stamp and dict(stamp, build=how['mode'], layout_sha1=how['layout_sha1'], **shop_sig(env))
    cue, recp = built_image(out)
    sp = os.path.join(out, STAMP)
    if stamp and cue and read_stamp(sp) == stamp:
        say(f'  the builder: {os.path.basename(cue)} from the same discs and pipeline: kept')
        progress('banks:build', BUILD_STAGES, BUILD_STAGES, 'kept from the same discs')
        return cue, recp, dict(how, kept=True)
    if os.path.isfile(sp): os.remove(sp)
    for n in os.listdir(out):                 # (an earlier run's manifest or layout record: not this run's)
        if n.endswith('.dataonly.json') or n.startswith('layout-') or n == LAYOUT_TMP: os.remove(os.path.join(out, n))
    cmd = [sys.executable, '-I', '-B', '-X', 'utf8', os.path.join(root, 'tools', 'builder', 'build.py'), template, '--out', out,
           '--replace', '--force'] + [f'--disc={s}={discs[s]}' for s in ('S3', 'S1', 'S2', 'PD') if s in discs] + setting_args(root)
    cmd += ['--data-only', '--layout', how['layout']] if how['mode'] == 'data-only' else \
        ['--record-layout', os.path.join(out, LAYOUT_TMP)]
    say('  the builder: ' + ' '.join(os.path.basename(c) if k < 5 else c for k, c in enumerate(cmd)))
    t = time.time()
    stages = 0
    progress('banks:build', 0, BUILD_STAGES, 'starting')
    if test_hook('banks') == 'fail':          # (the test hook: the builder's real failure lines at once)
        cmd = [sys.executable, '-I', '-B', '-c', FAKE_BUILDER_FAIL]
    prev = ['']                               # (the last non-empty line before the one being read)
    with subprocess.Popen(cmd, cwd=root, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                          encoding='utf-8', errors='replace') as p:
        for ln in p.stdout:
            log.write(ln); log.flush()
            if ' STE ' in ln or ' ERR ' in ln or ln.startswith(('done', 'failed', 'template')): say('   ', ln.rstrip())
            if ' BAD ' in ln:                 # (the builder's cause, for the window: its BAD line and the line before it)
                if prev[0]: say('    builder said:', prev[0])
                say('    builder said:', ln.rstrip())
            if ln.strip(): prev[0] = ln.rstrip()
            m = re.match(r'\s*\[\s*[\d.]+\]\s+STE (.*)', ln)
            if m and not m.group(1).startswith(NOT_STAGES):
                stages += 1
                progress('banks:build', stages, max(BUILD_STAGES, stages + 1), m.group(1))
    if p.returncode:
        raise RuntimeError(f'the builder stopped (exit {p.returncode}; {how["mode"]} build; logs/banks.log)')
    cue, recp = built_image(out)
    if not cue: raise RuntimeError('the builder ended without an image and its record')
    how['seconds'] = round(time.time() - t)
    if how['mode'] == 'data-only':
        man = cue[:-4] + '.dataonly.json'
        if not os.path.isfile(man): raise RuntimeError('the data-only build ended without its manifest (NAME.dataonly.json)')
        m = json.load(open(man, encoding='utf-8'))
        how.update(manifest=os.path.relpath(man, folder).replace('\\', '/'), code_files=len(m.get('code_files', {})),
                   data_files=len(m.get('data_files', {})), known_differences=m.get('known_differences'))
    else:
        lt = os.path.join(out, LAYOUT_TMP)
        info = layout_info(lt) if os.path.isfile(lt) else None
        if info:                              # (the normal build's own layout record, named for what it holds)
            name = layout_name(template, info['switches'], decomp_sha1)
            os.replace(lt, os.path.join(out, name))
            how.update(recorded_layout=os.path.relpath(os.path.join(out, name), folder).replace('\\', '/'))
    if stamp: write_stamp(sp, stamp)
    say(f'  the builder: {os.path.basename(cue)} ({how["seconds"]} s, {how["mode"]})')
    return cue, recp, how


# ---- the image's directories -------------------------------------------------------------------------------------
class Image:
    """the data track of a MODE1/2352 (or 2048) image, sector by sector"""
    def __init__(self, path):
        self.f = open(path, 'rb')
        self.ss, self.off = (2352, 16) if self.f.read(12) == b'\x00' + b'\xff' * 10 + b'\x00' else (2048, 0)

    def read(self, lba, size):
        out = bytearray()
        for k in range((size + 2047) // 2048):
            self.f.seek((lba + k) * self.ss + self.off)
            out += self.f.read(2048)
        return bytes(out[:size])


def records(data):
    """[dict(off, len, name, lba, size, flags)] of a directory's bytes (ids as GFS counts them: "." 0, ".." 1)"""
    out, o = [], 0
    while o < len(data):
        n = data[o]
        if not n:
            o = (o // 2048 + 1) * 2048; continue
        nm = data[o + 33:o + 33 + data[o + 32]]
        name = '.' if nm == b'\x00' else '..' if nm == b'\x01' else nm.decode('ascii', 'replace').split(';')[0]
        out.append(dict(off=o, len=n, name=name, lba=struct.unpack_from('<I', data, o + 2)[0],
                        size=struct.unpack_from('<I', data, o + 10)[0], flags=data[o + 25]))
        o += n
    return out


def directories(img):
    """{path ('' the root, 'S1', ...): dict(lba, size, data, recs, parent)} by the directory records"""
    pvd = img.read(16, 2048)
    if pvd[1:6] != b'CD001': raise RuntimeError('the image has no ISO 9660 volume')
    rl, rs = struct.unpack_from('<I', pvd, 158)[0], struct.unpack_from('<I', pvd, 166)[0]
    out, todo = {}, [('', rl, rs, None)]
    while todo:
        path, lba, size, parent = todo.pop(0)
        data = img.read(lba, size)
        recs = records(data)
        out[path] = dict(lba=lba, size=size, data=bytearray(data), recs=recs, parent=parent)
        for r in recs[2:]:
            if r['flags'] & 2: todo.append(((path + '/' if path else '') + r['name'], r['lba'], r['size'], path))
    return out, pvd


def directory_room(dirs):
    """{path: dict(entries, sectors, free, bad)} the room of each directory's record area as the built image has it (a record
    never crosses a sector; the area's size is the image's): FREE is the bytes left after the last record of every sector (the
    install only repoints the extents, so it adds no entries: the room is the builder's). BAD is the first fault in words, or None:
    an area shorter than its size, or a record that runs past its sector or the area (the install would repoint the wrong bytes)"""
    out = {}
    for path, d in dirs.items():
        data, size = d['data'], d['size']
        name = path or 'the root directory'
        bad = f'{name}: the image holds {len(data)} of its {size} bytes' if len(data) < size else None
        ends = {}
        for r in d['recs']:
            sec = r['off'] // 2048
            if bad is None and (r['len'] < 34 or (r['off'] + r['len'] - 1) // 2048 != sec or r['off'] + r['len'] > size):
                bad = f'{name}: the entry "{r["name"]}" at byte {r["off"]} (length {r["len"]}) does not fit its record area of {size} bytes'
            ends[sec] = max(ends.get(sec, 0), r['off'] + r['len'] - sec * 2048)
        nsec = (size + 2047) // 2048
        free = sum((min(2048, size - k * 2048)) - ends.get(k, 0) for k in range(nsec))
        out[path] = dict(entries=len(d['recs']), sectors=nsec, free=free, bad=bad)
    return out


MIN_RECORD = 34 + 12 + 2           # a directory record with an 8.3 name and a version (and padding): the least room one more entry needs


def check_directories(dirs, say):
    """the built image's directories named with their room before the layout is written; a directory whose record area cannot hold
    its entries stops the step with its name and free bytes (RuntimeError) instead of a struct or index error further on"""
    room = directory_room(dirs)
    for path, r in sorted(room.items(), key=lambda kv: (kv[0].count('/'), kv[0])):
        say(f'  banks: directory {path or "root"}: {r["entries"]} entries in {r["sectors"]} sector(s), {r["free"]} bytes free'
            + (' (full: no room for another entry; the builder makes the room)' if r['free'] < MIN_RECORD else ''))
        if r['bad']: raise RuntimeError(f'directory {r["bad"]}; {r["free"]} bytes free in it (the builder gives a directory its room)')
    return room


# ---- the files' sources --------------------------------------------------------------------------------------------
GAP = 64                                                       # differing runs this close are one block of the bank's


def overlay(base, built, changed, whole=(), back=None, mbase=0):
    """BASE with what the bank step wrote (CHANGED against BUILT: the same layout) at the same offsets: each block of
    differing bytes whole (runs closer than GAP are one block: a table's equal bytes go with it), and the ranges WHOLE
    [(lo, hi)] whole (the S1 code the bank step transplanted, the battle block). In S1's transplanted code, a word naming
    a function of the relinked engine names it at its original address (BACK {relinked: original}): the install's engine
    is the original layout. MBASE: the module's load address"""
    out = bytearray(base)
    if len(changed) > len(out): out += changed[len(out):]
    runs, i, n = [], 0, len(changed)
    while i < n:
        if i < len(built) and built[i] == changed[i]: i += 1; continue
        j = i
        while j < n and (j >= len(built) or built[j] != changed[j] or
                         any(k >= len(built) or built[k] != changed[k] for k in range(j, min(n, j + GAP)))): j += 1
        runs.append((i, j)); i = j
    for lo, hi in runs: out[lo:hi] = changed[lo:hi]
    for lo, hi in whole:
        a, b = max(0, lo - mbase), min(n, hi - mbase)
        if a >= b: continue
        out[a:b] = changed[a:b]
        for o in range(a & ~3, b - 3, 4):
            v = struct.unpack_from('>I', out, o)[0]
            if back and v in back: struct.pack_into('>I', out, o, back[v])
    return bytes(out)


def relink_back(work):
    """{relinked address: original} of the functions the Saturn build moved in the modules S1's transplanted code is linked
    through (relink_modules.py maps: `OLD -> NEW`): TRANSPLANT_MAPS' maps in new_opt/relinked, as banks_build.py's
    s1_transplant reads them (relinked_maps, module_of). Only those: the engine modules share addresses (X012 with X022,
    X026, X027 and X044; X007 with X008; X003 with X009; X014 with X016 and X032), so one relinked address can be two
    modules' functions. 9 Dec 2026 (SF3Sync 6697646e): one map of every module turned X012's x012_field_u8 (0607AE64,
    relinked 0607ACE0) into X026's x026_ailing (0607B028, relinked 0607ACE0 too) in S1's terrain rules: the program ran
    X012's bytes at 0607B028 as SH-2 code and S1's battle 1 stopped at its first land-effect window. Two of these modules
    giving one relinked address two originals (a function kept at its address counts) stops the step (the transplanted
    code's word could be either)"""
    seen = {}                                                  # relinked -> (original, module), kept functions too
    p = os.path.join(work, 'new_opt', 'relinked')
    for mod in TRANSPLANT_MAPS:
        f = os.path.join(p, mod + '.BIN.map')
        if not os.path.isfile(f): continue
        for ln in open(f, encoding='utf-8', errors='replace'):
            m = re.match(r'^([0-9A-F]{8}) -> ([0-9A-F]{8})\s', ln)
            if not m: continue
            new, old = int(m.group(2), 16), int(m.group(1), 16)
            if seen.get(new, (old,))[0] != old:
                raise RuntimeError(f'the relinked address {new:08X} is {seen[new][1]}\'s {seen[new][0]:08X} and {mod}\'s '
                                   f'{old:08X}: S1\'s transplanted code cannot be turned back to the original layout')
            seen[new] = (old, mod)
    return {new: old for new, (old, _) in seen.items() if new != old}


def bank_code(work):
    """{(scenario, module): [(lo, hi)]} the bank step's own code and blocks in its module builds (bankfiles*/banks.txt:
    S1's battle functions and battle block in X007, its AI search in X013)"""
    out = {}
    for d in sorted(os.listdir(work)):
        p = os.path.join(work, d, 'banks.txt')
        if not d.startswith('bankfiles') or not os.path.isfile(p): continue
        t = open(p, encoding='utf-8', errors='replace').read()
        m = re.match(r'Complete (S\d|PD):', t)
        if not m: continue
        d = m.group(1)
        m = re.search(r'X007 .*?battle functions ([0-9A-F]{8})-([0-9A-F]{8})', t)
        if m: out.setdefault((d, 'X007'), []).append((int(m.group(1), 16), int(m.group(2), 16)))
        m = re.search(r'the battle block ([0-9A-F]{8}) \((\d+) bytes', t)
        if m: out.setdefault((d, 'X007'), []).append((int(m.group(1), 16), int(m.group(1), 16) + int(m.group(2))))
        m = re.search(r"X013 S\d's AI search at ([0-9A-F]{8}) \((\d+) bytes", t)
        if m: out.setdefault((d, 'X013'), []).append((int(m.group(1), 16), int(m.group(1), 16) + int(m.group(2))))
    return out


def scene_link(d, root):
    """the data banks_build.py's link step changes in a scenario's scene file (link_scenes, end_table_link), on the
    file's original layout: the treasure rows' scenario items to the registry's ids; S1's ending clip table (compose:
    without FILM_END_S1 its first pair -1, with it the built file's ids). SF3X's cartridge words stay: the program names the layer by them (pc_layer aliases)"""
    for p in (os.path.join(root, 'tools', 'port'), os.path.join(root, 'tools', 'disc'), os.path.join(root, 'tools', 'text')):
        if p not in sys.path: sys.path.insert(0, p)
    import items as port_items
    d = bytearray(d)
    port_items.remap_treasure(d, SCENE_BASE, dict(ITEM_REMAP))
    return d


# (12 Dec 2026, R3) the Scenario 1 Town Guide (S1_TOWN_GUIDE): the bank step appends the towns' places to its own scene files,
# but the install lays out the originals, so the places are appended here too (banks_build.py guide_rows / guide_append)
GUIDE_FILE_MAX = 25112


def guide_places(root):
    """{S1 scene file: [(message, x, z)]} from SF3Sync's data/s1_town_guide.csv"""
    import csv
    out = {}
    with open(os.path.join(root, 'data', 's1_town_guide.csv'), encoding='utf-8') as f:
        for r in csv.DictReader(f): out.setdefault(r['file'], []).append((int(r['message'], 16), int(r['x']), int(r['z'])))
    return out


def guide_append(d, rows, name):
    """the scene file with its places table (12-byte rows, -1 ends) appended and header word +0x60 pointed at it"""
    at = struct.unpack_from('>I', d, 0x60)[0] - SCENE_BASE
    if not 0 <= at < len(d) - 3 or struct.unpack_from('>i', d, at)[0] != -1:
        raise RuntimeError(f'the Scenario 1 Town Guide: {name} has no empty places table ({at + SCENE_BASE:08X})')
    d = bytearray(d) + bytes(-len(d) % 4)
    top = SCENE_BASE + len(d)
    for m, x, z in rows: d += struct.pack('>ihhhh', m, -1, -1, x, z)
    d += struct.pack('>i', -1)
    if len(d) > GUIDE_FILE_MAX: raise RuntimeError(f'the Scenario 1 Town Guide: {name} is {len(d)} bytes with its places, above {GUIDE_FILE_MAX}')
    struct.pack_into('>I', d, 0x60, top)
    return d


def end_table(d, root):
    if os.path.join(root, 'tools', 'disc') not in sys.path: sys.path.insert(0, os.path.join(root, 'tools', 'disc'))
    import films
    return films.end_table(bytes(d))


def end_table_link(d, table, built, recs):
    """(12 Dec 2026) S1's ending film (FILM_END_S1): the scene file's original has one placeholder file id in every pair of
    its clip table, and the builder wrote the clips' ids into the file it built (BUILT, the image's own). The same ids go
    into the install's: without them the ending went through the table and opened no file, so the credits ran with no film.
    RECS is the directory the ids count in: each must name a clip"""
    off, pairs = table
    want = [p for _, p in pairs]
    n = len(want)
    for o in range(0, len(built) - 8 * n - 3, 4):
        got = struct.unpack_from(f'>{2 * n}I', built, o)
        if list(got[1::2]) == want and struct.unpack_from('>i', built, o + 8 * n)[0] == -1: break
    else: raise RuntimeError("S1 X1ENDING: the built scene file's clip table was not found")
    for k, i in enumerate(got[::2]):
        name = recs[i]['name'] if i < len(recs) else None
        if not name or not name.startswith('_FEND'): raise RuntimeError(f'S1 X1ENDING: clip {k} names file {i} ({name}), not an ending clip')
        struct.pack_into('>I', d, off + 8 * k, i)


def stage_ids(r):
    """the install's ids from the builder record's stages' flags"""
    out = {}
    for st in r['build']['stages'].values():
        for f in st.get('flags', []):
            m = re.match(r'-D(\w+)=(\S+)$', f)
            if m and m.group(1) in ID_FLAGS:
                v = int(m.group(2), 0)
                if out.get(m.group(1), v) != v: raise RuntimeError(f'{m.group(1)}: the builder\'s stages give it {out[m.group(1)]} and {v}')
                out[m.group(1)] = v
    return out


# ---- the install's banks -------------------------------------------------------------------------------------------
# (2 Dec 2026, bankguard) SF3Sync 6543ea0e (1 Dec) bakes each bank file's directory table into it (BankFile grew from 76 to
# 84 bytes: dirtab_at at +76, dirtab_n at +80; banks_build.py bank_reserve / bake_dirs): 12-byte GFS entries {fad = extent +
# 150, size, unit, gap, file number, attributes}, one per record of the bank's directory ("." and ".." first), the last
# one's attribute bit 0 set, in whole sectors at the file's end. They hold the IMAGE's places; the install lays the files
# out at its own (compose), so the tables are written again with the install's (the program reads a bank's files through
# its table: p0/src/cdfile.cpp bank_guard refuses a table that names other places than the install's directory)
TAB_HEAD, TAB_AT = 84, 76


def dir_table(data):
    """(dirtab_at, dirtab_n) of a bank file of the 84-byte head whose table is baked in, else None (a file of the 76-byte
    head: its +76 bytes are its first block's, never a sector-aligned table with the end marker)"""
    if len(data) < TAB_HEAD or data[:4] != b'BANK': return None
    at, n = struct.unpack_from('>II', data, TAB_AT)
    if not (at and at % 2048 == 0 and at >= TAB_HEAD and n and at + 12 * n <= len(data) and data[at + 12 * n - 1] & 1):
        return None
    return at, n


def rebake_tables(out, ext, dirs, newpl, bdir, write_file):
    """the root's bank files (_BANKn.BIN) with a baked table: each entry's place and size the install's (NEWPL: each
    directory's records' new (lba, size) in order); the table must be one of the image's directories record for record
    (else RuntimeError: the step fails rather than lay out an install the program would read wrongly). -> lines for the report"""
    done = []
    for k, f in sorted(out.items(), key=lambda kv: kv[1]['src']):
        dpath, rr, key = ext[k]
        if dpath or not re.match(r'^_BANK\d\.BIN$', rr['name']) or f['src'].startswith('../'): continue
        p = os.path.join(bdir, *f['src'].split('/'))
        data = bytearray(open(p, 'rb').read())
        tab = dir_table(data)
        if not tab: continue
        at, n = tab
        ents = [struct.unpack_from('>II', data, at + 12 * i) for i in range(n)]
        path = next((q for q, d in dirs.items() if len(d['recs']) == n and
                     all(e == (r_['lba'] + 150, r_['size']) for e, r_ in zip(ents, d['recs']))), None)
        if path is None:
            raise RuntimeError(f'{rr["name"]}: its directory table ({n} entries at {at}) is none of the image\'s directories: '
                               'the install cannot write its own places into it')
        for i, (nl, ns) in enumerate(newpl[path]):
            struct.pack_into('>II', data, at + 12 * i, nl + 150, ns)
        write_file(p, bytes(data))
        done.append(f'{rr["name"]} ({path or "root"}, {n} entries)')
    return done


SNOW_CONTAINERS = ('_SNOW3.BIN', '_SMFFFF.BIN', '_2MFFFF.BIN')   # (SF3Sync banks_build.py snow_ground_files: the root's, S1's, S2's)


def drop_snow_work(folder, work):
    """(PSN1 A; the lead's decision 1, 18 Dec 2026: the copies held once, only what the game reads and what an Update or a rerun needs)
    the snow ground's files the install never reads again: the containers the builder made in its work folder WORK (BANKS:
    snow_ground/*.BIN, read only by its image step; the game reads banks/files/, laid out from the image, which run_builder keeps for a
    rerun's compose), the snow sets they were made from (WORK/../snow_sets) and the builder's cache of them (FOLDER/pipeline/
    banks_cache/snow_ground: a speed-up only; a build that needs the sets again, an Update with a new pipeline, makes them from the
    discs, about 10 minutes). The table (SNOW_TABLE) stays: compose reads it again on a kept image. -> the bytes dropped"""
    n = 0
    for dp, _, fs in os.walk(os.path.join(work, 'snow_ground')):
        for f in fs:
            if f.upper() in SNOW_CONTAINERS:          # by name: SNOW_TABLE's name ends in .bin too (R9 snow's first install lost it)
                p = os.path.join(dp, f); n += os.path.getsize(p); os.remove(p)
    import shutil
    for sets in (os.path.join(os.path.dirname(os.path.abspath(work)), 'snow_sets'), os.path.join(folder, 'pipeline', 'banks_cache', 'snow_ground')):
        if os.path.isdir(sets):
            for dp, _, fs in os.walk(sets): n += sum(os.path.getsize(os.path.join(dp, f)) for f in fs)
            shutil.rmtree(sets, ignore_errors=True)
    return n


def compose(folder, rec, cue, recp, root, cue_tracks, write_file, say, progress=None):
    """FOLDER/banks: layout.txt (SF3PC-DISC 2), _disc/system.bin, files/<dir>/... -> the record's `banks` entry"""
    progress = progress or (lambda *a: None)
    r = json.load(open(recp, encoding='utf-8'))
    b = r['build']
    work = os.path.join(os.path.dirname(recp), b['banks_rel']) if b.get('banks_rel') else b['banks']   # (beside the image)
    if not os.path.isdir(work): work = b['banks'] if os.path.isabs(b['banks']) else os.path.join(os.path.dirname(recp), b['banks'])
    files_rec = b['files']
    s3 = rec['scenarios']['S3']['build']['files']
    s3_dir = os.path.join(folder, 'S3')
    fd = os.path.join(folder, rec['pipeline_outputs']['from_disc']['folder'])
    tracks = cue_tracks(cue)
    img = Image(tracks[0]['file'])
    ndata = tracks[0]['end']
    dirs, pvd = directories(img)
    check_directories(dirs, say)
    film_end_s1 = 'FILM_END_S1' in r.get('switches', [])
    guide = guide_places(root) if 'S1_TOWN_GUIDE' in r.get('switches', []) else {}
    guided = set()
    # the scene originals by their port names (the units' files), per scenario
    orig = {}
    for scen in ('S1', 'S2'):
        idx = json.load(open(os.path.join(fd, 'decomp_build', scen, 'originals', 'index.json'), encoding='utf-8'))
        orig[scen] = {os.path.basename(v['file']): x1 for x1, v in idx.items()}
    bdir = os.path.join(folder, 'banks')
    # every file once: its source -> a listing (directory path, record, its path on the image). The image keeps files with
    # the same bytes once (build_disc --dedupe), which the install follows, but a scenario's scene files are the
    # originals, which may differ where the builds were the same: each scene listing is its own original's
    def scene_of(key, name):
        e = files_rec.get(key)
        sc_ = e and e['stage'].split('/')[-1]
        return (sc_, orig[sc_][name]) if sc_ in ('S1', 'S2') and name in orig.get(sc_, {}) else None
    ext, src_of = {}, {}
    for path, d in dirs.items():
        for rr in d['recs'][2:]:
            if rr['flags'] & 2 or rr['lba'] >= ndata: continue
            key = (path + '/' if path else '') + rr['name']
            sk = ('scene',) + scene_of(key, rr['name']) if scene_of(key, rr['name']) else ('img', rr['lba'])
            src_of[(path, rr['off'])] = sk
            # (the listing the record names, if any, says what a shared extent is)
            if sk not in ext or (key in files_rec and ext[sk][2] not in files_rec): ext[sk] = (path, rr, key)
    out, units, blocks, stats = {}, [], [], {}
    back, code = relink_back(work), bank_code(work)

    def put(dpath, name, data):
        rel = 'files/' + (dpath or 'root') + '/' + name
        p = os.path.join(bdir, *rel.split('/'))
        if not (os.path.isfile(p) and os.path.getsize(p) == len(data) and sha1(open(p, 'rb').read()) == sha1(data)):
            write_file(p, data)
        return rel

    def count(k): stats[k] = stats.get(k, 0) + 1
    x022, noc, hqx = [], [], []                 # (S3's X022.BIN, read at the first scene file that needs it: rows_only; no_c_line;
    #                                              rows_kept_line)

    def s3_x022():
        if not x022: x022.append(open(os.path.join(s3_dir, 'X022.BIN'), 'rb').read())
        return x022[0]
    for n_, lba in enumerate(sorted(ext, key=lambda k: (ext[k][1]['lba'], k))):
        if n_ % 100 == 0: progress('banks:files', n_, len(ext), 'laying the installed files out')
        dpath, rr, key = ext[lba]
        name = rr['name']
        e = files_rec.get(key)
        m = CODE_NAME.match(name)
        src = unit = None
        if not e and m and dpath and name == m.group(1) + '.BIN':
            # (3 Dec 2026, bankguard) a bank directory's own extent of an engine module with no builder record entry of its
            # own (SF3Sync e615186b's image: S1/X011.BIN and S1/X021.BIN, byte for byte the root's, kept as extents of
            # their own): the root's module (its entry, its bank-step data) in the program's layout, with its unit. Laid
            # out as the image's bytes they were the relinked Saturn build with no UNIT row: the program ran that SH-2 code
            # where the original's exports are, and S1 stopped at the first call into X021 (S1's opening 40.1 at frame
            # 29,147, S1's church at 3,299). One whose bytes are not the root's cannot be laid out: the step stops
            r0 = files_rec.get(name)
            rr0 = next((x for x in dirs['']['recs'][2:] if x['name'] == name and not x['flags'] & 2), None)
            if r0 and rr0 and r0.get('layout') in ('relinked', 'packed'):
                if img.read(rr['lba'], rr['size']) != img.read(rr0['lba'], rr0['size']):
                    raise RuntimeError(f'{key}: a bank directory\'s own build of {name} (no builder record entry; not the root\'s '
                                       'bytes): the install cannot lay it out in the program\'s layout')
                e = r0
        if e and m and e.get('layout') in ('relinked', 'packed'):
            mod = m.group(1)
            base = open(os.path.join(s3_dir, mod + '.BIN'), 'rb').read()
            data = base
            if e.get('changed_after'):
                data = overlay(base, open(os.path.join(work, e['build']), 'rb').read(),
                               open(os.path.join(work, e['changed_after']), 'rb').read(),
                               code.get((dpath, mod), ()) if name != mod + '.BIN' else (), back, MODULE_BASE.get(mod, 0))
            if data == base and name == mod + '.BIN' and not dpath:
                src = '../S3/' + name; count('S3 module (its own bytes)')
            else:
                src = put(dpath, name, data); count('module with the bank step\'s data' if data != base else 'S3 module')
            unit = 's3_' + mod.lower()
        elif e and e['stage'].split('/')[-1] in ('S1', 'S2') and name in orig.get(e['stage'].split('/')[-1], {}):
            scen = e['stage'].split('/')[-1]
            x1 = orig[scen][name]
            d = scene_link(open(os.path.join(fd, 'decomp_build', scen, 'originals', x1), 'rb').read(), root)
            if scen == 'S1' and x1 == 'X1ENDING.BIN':
                t = end_table(d, root)
                if not t: raise RuntimeError('S1 X1ENDING: no clip table')
                if film_end_s1: end_table_link(d, t, img.read(rr['lba'], rr['size']), dirs[dpath]['recs'])
                else: struct.pack_into('>I', d, t[0], 0xFFFFFFFF)
            if scen == 'S1' and x1 in guide:
                d = guide_append(d, guide[x1], x1); guided.add(x1)
            src = put(dpath, name, bytes(d))
            unit = scen.lower() + 'sc_' + x1[:-4].lower()
            count(f'{scen} scene file (its original, linked data)')
        elif e and (e['stage'].startswith(('new/S3', 'new_opt/S3sw')) or e['stage'].startswith('effect') or e['layout'] == 'driver'):
            if name not in s3: raise RuntimeError(f'{key}: the builder built it for S3, but S3 has no {name}')
            src = '../S3/' + name
            if not dpath and name.upper().startswith('X1'):
                # (26 Dec 2026, SF3 Decomp O208) a headquarters scene the builder compiled: the space pass moved its copy of
                # X022's field rows with the sheets in the image's file; S3's own bytes with those sectors (hq_rows_taken), and
                # the scene's unit, whose C reads the rows from the file: its UNIT row gets this file's CRC
                mine, built = open(os.path.join(s3_dir, name), 'rb').read(), img.read(rr['lba'], rr['size'])
                taken = hq_rows_taken(mine, built, s3_x022())
                if taken and (unit := s3_scene_unit(name, taken, mine, s3_x022())): src = put(dpath, name, taken)
                elif x022_rows_bytes(built, s3_x022()) != x022_rows_bytes(mine, s3_x022()): hqx.append(name)
            count("S3 scene file the builder compiled: its original with the image's field-row sectors (its unit)" if unit
                  else 'S3 file the builder compiled (its original)')
        else:
            data = img.read(rr['lba'], rr['size'])
            if not dpath and name in s3 and s3[name]['size'] == len(data) and s3[name]['sha1'] == sha1(data):
                src = '../S3/' + name; count('S3 file')
            elif (not dpath and name in s3 and name.upper().startswith('X1') and s3[name]['size'] == len(data)
                  and (unit := s3_scene_unit(name, data, open(os.path.join(s3_dir, name), 'rb').read(), s3_x022()))):
                # (26 Dec 2026, SF3 Decomp O208) a headquarters scene file whose copy of X022's field rows the space pass moved with
                # the sheets: this file's bytes with its scene unit, whose C reads the rows from the file (sc_hq_sprites). Without the
                # row the unit's CRC (S3's own bytes) would not fit and the scene would run as its SH-2 bytes, none of its C
                src = put(dpath, name, data)
                count("S3 scene file with the space pass's field rows (its unit)")
            else:
                if not dpath and name in s3 and name.upper().startswith('X1'): noc.append(name)    # (no_c_line)
                src = put(dpath, name, data); count('the bank tools\' file')
                if e and e.get('map') and (e['stage'] == 'campsel' or ('bestiary' in e['stage'] and name.upper().endswith('X004.BIN'))):
                    # (an overlay linked normally at 0x06078000: the Campaign select, a Bestiary) its data block, which the
                    # program's unit of the overlay names at a place of its own (units.py's block area). (R6, 14 Dec 2026)
                    # The Bestiary's stage also holds the HQ map built with it (_SM00AF.MPD, _2M0129.MPD): no code, no
                    # unit (docs/PC_NATIVE.md); only the overlay's own file (X004.BIN, _S1X004.BIN, _S2X004.BIN) is one
                    syms = {s: int(a, 16) for a, t_, s in (ln.split() for ln in open(os.path.join(work, e['map']), encoding='utf-8')
                                                           if len(ln.split()) == 3)}
                    for s_, at in syms.items():
                        if s_.startswith('_') and s_.endswith('_block'):
                            end = min(v for v in syms.values() if v > at)
                            blocks.append((s_[1:], src, at - 0x06078000, end - at))
                    unit = 'ov_campsel' if e['stage'] == 'campsel' else 'ov_bestiary'
                if name == '_BPREP.BIN': unit = 'ov_bprep'
                if name == '_EMBLEM.BIN': unit = 'ov_emblem'
        out[lba] = dict(src=src, unit=unit, key=key)
    if set(guide) - guided: raise RuntimeError(f'the Scenario 1 Town Guide: no scene file laid out for {sorted(set(guide) - guided)}')
    if guided: stats['S1 town file with the Town Guide\'s places'] = len(guided)
    if no_c_line(noc): say(no_c_line(noc))
    if rows_kept_line(hqx): say(rows_kept_line(hqx))
    # the new places: the system sectors (the image's before its first file, the directories, the path tables), then each
    # file once in the image's order
    first = min(min(v[1]['lba'] for v in ext.values()), min(d['lba'] for d in dirs.values()))
    sysb = bytearray(img.read(0, first * 2048))
    nsys = first
    dir_at = {}
    for path in sorted(dirs, key=lambda p: (p.count('/'), p)):
        dir_at[path] = nsys
        nsys += (dirs[path]['size'] + 2047) // 2048
    pt_at = nsys
    names = sorted(dirs, key=lambda p: (p.count('/'), p))
    num = {p: k + 1 for k, p in enumerate(names)}
    def pt(le):
        t = b''
        for p in names:
            nm = b'\x00' if not p else p.split('/')[-1].encode()
            par = num[dirs[p]['parent']] if dirs[p]['parent'] is not None else 1
            t += bytes([len(nm), 0]) + struct.pack('<IH' if le else '>IH', dir_at[p], par) + nm + (b'\x00' if len(nm) & 1 else b'')
        return t
    ptl, ptm = pt(True), pt(False)
    npt = (len(ptl) + 2047) // 2048
    nsys += 2 * npt
    sysb += bytes((nsys - first) * 2048)
    lba_new, pos = {}, nsys
    for lba in sorted(out, key=lambda k: (ext[k][1]['lba'], k)):
        src = out[lba]['src']
        size = os.path.getsize(os.path.join(bdir, *src.split('/')))
        lba_new[lba] = (pos, size)
        out[lba].update(lba=pos, size=size)
        pos += (size + 2047) // 2048
    data_end = pos
    lay3 = open(os.path.join(s3_dir, 'layout.txt'), encoding='ascii').read().split('\n')
    aud = [ln.split() for ln in lay3 if ln.startswith('AUDIO ')]
    audio, a_pos = [], data_end
    for w in aud:
        t, l0, l1, p = int(w[1]), int(w[2]), int(w[3]), w[4]
        n = os.path.getsize(os.path.join(s3_dir, p)) // 2352
        audio.append((t, a_pos, a_pos + (l1 - l0), '../S3/' + p, l0, l1))
        a_pos += n
    t2 = tracks[1]['index1'] if len(tracks) > 1 else None   # (the image's audio track: CDDA2, its own entry)

    if not audio:
        say("  the audio track: none (S3 installed from its data track alone: its Track 1 .bin or an .iso): the audio track's "
            "entry (CDDA2) empty at the data track's end")

    def new_place(sk, old_lba, old_size):
        if sk in lba_new: return lba_new[sk]
        if old_lba >= ndata: return audio_entry(old_lba, old_size, t2, audio, data_end)
        raise RuntimeError(f'an entry at {old_lba} names no file the install keeps')
    newpl = {}                                       # (each directory's records' new places, in order: the bank files' tables)
    for path, d in dirs.items():
        data = d['data']
        for k, rr in enumerate(d['recs']):
            if k == 0: nl, ns = dir_at[path], d['size']
            elif k == 1: nl, ns = (dir_at[d['parent']], dirs[d['parent']]['size']) if d['parent'] is not None else (dir_at[path], d['size'])
            elif rr['flags'] & 2:
                sub = (path + '/' if path else '') + rr['name']
                nl, ns = dir_at[sub], dirs[sub]['size']
            else:
                try: nl, ns = new_place(src_of.get((path, rr['off'])), rr['lba'], rr['size'])
                except RuntimeError as ex: raise RuntimeError(f'directory {path or "root"}, entry {rr["name"]}: {ex}')
            struct.pack_into('<I', data, rr['off'] + 2, nl); struct.pack_into('>I', data, rr['off'] + 6, nl)
            struct.pack_into('<I', data, rr['off'] + 10, ns); struct.pack_into('>I', data, rr['off'] + 14, ns)
            newpl.setdefault(path, []).append((nl, ns))
        o = dir_at[path] * 2048
        sysb[o:o + len(data)] = data
    rebaked = rebake_tables(out, ext, dirs, newpl, bdir, write_file)
    o = pt_at * 2048
    sysb[o:o + len(ptl)] = ptl
    sysb[o + npt * 2048:o + npt * 2048 + len(ptm)] = ptm
    pv = bytearray(sysb[16 * 2048:17 * 2048])
    struct.pack_into('<I', pv, 80, data_end); struct.pack_into('>I', pv, 84, data_end)
    struct.pack_into('<I', pv, 132, len(ptl)); struct.pack_into('>I', pv, 136, len(ptl))
    struct.pack_into('<I', pv, 140, pt_at); struct.pack_into('<I', pv, 144, 0)
    struct.pack_into('>I', pv, 148, pt_at + npt); struct.pack_into('>I', pv, 152, 0)
    struct.pack_into('<I', pv, 158, dir_at['']); struct.pack_into('>I', pv, 162, dir_at[''])
    struct.pack_into('<I', pv, 166, dirs['']['size']); struct.pack_into('>I', pv, 170, dirs['']['size'])
    sysb[16 * 2048:17 * 2048] = pv
    write_file(os.path.join(bdir, '_disc', 'system.bin'), bytes(sysb))
    # the record's ids and switches
    ids = stage_ids(r)
    out_ = PC_FIXED | PC_LEFT_OUT
    sw = [s for s in r.get('switches', []) if s.split('=')[0] not in out_]
    # (the switches the recipe itself turns on for every engine stage, beside the template's: SCENARIO_BANKS,
    # CAMPAIGN_SELECT, FILM_PICK; and the builder's own defines the program has as switches: BANK_SYNC)
    have = {s.split('=')[0] for s in r.get('switches', [])}
    all_ = list(r.get('switches', []))
    for st in ('new_opt/relinked', 'new_opt/modules_high'):
        for f in b['stages'].get(st, {}).get('flags', []):
            m = re.match(r'-D(OPT_)?(\w+)=(\S+)$', f)
            if m and (m.group(1) or m.group(2) in PC_BUILDER_SWITCHES) and m.group(2) not in have:
                have.add(m.group(2)); all_.append(m.group(2) if m.group(3) == '1' else f'{m.group(2)}={m.group(3)}')
                if m.group(2) not in out_: sw.append(all_[-1])
    left = [s for s in all_ if s.split('=')[0] in PC_FIXED]
    left_out = [s for s in all_ if s.split('=')[0] in PC_LEFT_OUT]
    write_file(os.path.join(bdir, 'switches.txt'), ('# the install\'s switches: the builder template\'s (' + r.get('template', '')
               + '), less those the generic program keeps compile-time: ' + (', '.join(left) or 'none')
               + ('; left out: ' + ', '.join(left_out) + ' (tools/installer/banks.py PC_LEFT_OUT)' if left_out else '') + '\n'
               + '\n'.join(sw) + '\n').encode())
    lines = ['SF3PC-DISC 2', '# An install\'s banks (SF3PC docs/INSTALL.md "The banks"): written by tools/installer/banks.py; '
             'the program reads it (p0/src/cdfile.cpp)',
             f'DATA 1 MODE1/2352 0 {data_end}', f'SYSTEM {nsys} _disc/system.bin']
    lines += [f'AUDIO {t} {n0} {n1} {p}' for t, n0, n1, p, l0, l1 in audio]
    lines.append(f'LEADOUT {a_pos}')
    lines += [f'ID {k} {v}' for k, v in sorted(ids.items())]
    lines.append('OPTS switches.txt')
    order = sorted(out, key=lambda k: out[k]['lba'])
    for lba in order:
        f = out[lba]
        lines.append(f'FILE {f["lba"]} {f["size"]} {f["src"]}')
    crc = {}
    for lba in order:
        f = out[lba]
        if not f['unit']: continue
        p = os.path.join(bdir, *f['src'].split('/'))
        n = BPREP_CODE if f['unit'] == 'ov_bprep' else EMBLEM_CODE if f['unit'] == 'ov_emblem' else f['size']
        if p not in crc: crc[p] = zlib.crc32(open(p, 'rb').read(n))
        lines.append(f'UNIT {f["unit"]} {f["lba"]} 0 {n} {crc[p]:08X}')
    for nm, src, off, size in blocks:
        lines.append(f'BLOCK {nm} {next(f["lba"] for f in out.values() if f["src"] == src)} {off} {size}')
    # S1's battle functions SF3X's port put in cartridge RAM, which S1's scene files name: where the bank step put them
    # (its X007 / X013 builds, which the install's modules carry at the same addresses: banks_build.py s1_functions.json)
    sf = os.path.join(work, 'bankfiles', 's1_functions.json')
    aliases = {int(k, 16): int(v) for k, v in json.load(open(sf, encoding='utf-8')).items()} if os.path.isfile(sf) else {}
    lines += [f'ALIAS {k:08X} {v:08X}' for k, v in sorted(aliases.items())]
    # the switch emblem's large pictures (EMBLEM_PC_FILE), from the root's emblem step (banks_build.py: BANKS/emblem_s3)
    emb = None
    if any(f['unit'] == 'ov_emblem' for f in out.values()):
        emb = os.path.join(work, 'emblem_s3', EMBLEM_PC_FILE)
        if not os.path.isfile(emb): emb = None
    emp = os.path.join(bdir, EMBLEM_PC_FILE)
    if emb: write_file(emp, open(emb, 'rb').read())
    elif os.path.isfile(emp): os.remove(emp)          # (an earlier run's: not these banks')
    snt, snp = os.path.join(work, 'snow_ground', SNOW_TABLE), os.path.join(bdir, SNOW_TABLE)   # (PSN1 A) the snow ground's table
    snow = open(snt, 'rb').read() if os.path.isfile(snt) else None
    if snow: write_file(snp, snow)
    elif os.path.isfile(snp): os.remove(snp)         # (an earlier run's: not these banks')
    snow_dropped = drop_snow_work(folder, work) if snow else 0
    table, parts = item_text_table(work)
    itp = os.path.join(bdir, ITEM_TEXT)
    if table: write_file(itp, table)
    elif os.path.isfile(itp): os.remove(itp)         # (an earlier run's: not these banks')
    write_file(os.path.join(bdir, 'layout.txt'), ('\n'.join(lines) + '\n').encode())
    progress('banks:files', len(ext), len(ext), 'done')
    say('  item descriptions: ' + (f'{table.count(chr(10).encode()) - 1} texts in every form ({", ".join(f"{k} {v}" for k, v in parts.items())}) '
                                   f'-> banks/{ITEM_TEXT}' if table else 'the banks\' own form only'))
    say(f'  banks: {len(dirs)} directories ({", ".join(p or "root" for p in names)}), {len(out)} files; '
        + ', '.join(f'{v} {k}' for k, v in sorted(stats.items())))
    snow_files = {f['src']: f['size'] for f in out.values() if os.path.basename(f['src']).upper() in SNOW_CONTAINERS}
    say('  snow ground: ' + (f'{sum(snow[12:16])} twins (S3 {snow[12]}, S1 {snow[13]}, S2 {snow[14]}), {sum(snow_files.values()):,} bytes in '
                             f'{len(snow_files)} containers ({", ".join(sorted(snow_files))}); the table -> banks/{SNOW_TABLE}; the builder\'s own '
                             f'copies and the snow sets dropped from its folders ({snow_dropped:,} bytes)' if snow else 'none (the build made no table)'))
    if any(f['unit'] == 'ov_emblem' for f in out.values()):
        say('  switch emblem: ' + (f'the large pictures -> banks/{EMBLEM_PC_FILE} ({os.path.getsize(emp):,} bytes)' if emb else
                                   'no large pictures from the builder (the window shows the 320 x 224 emblem)'))
    say(f'  ids: {", ".join(f"{k} {v}" for k, v in sorted(ids.items()))}; {len(sw)} switches ({", ".join(left) or "none"} '
        f'compile-time here)')
    say('  bank files\' directory tables: ' + ('; '.join(rebaked) + ' (the install\'s places written in)' if rebaked else
                                                 'none (bank files of the 76-byte head, before SF3Sync 6543ea0e)'))
    return dict(layout='banks/layout.txt', image=os.path.relpath(cue, folder).replace('\\', '/'),
                builder_record=os.path.relpath(recp, folder).replace('\\', '/'), template=r.get('template'),
                dirs={p or 'root': dict(entries=len(dirs[p]['recs']), lba=dir_at[p]) for p in names},
                banks={'0': 'root', '1': 'S1', '2': 'S2'}, ids=ids, switches=sw, switches_compile_time=left, switches_left_out=left_out,
                dir_tables=rebaked, item_text=dict(file='banks/' + ITEM_TEXT, texts=parts) if table else None,
                emblem_pc=('banks/' + EMBLEM_PC_FILE) if emb else None,
                snow=dict(table='banks/' + SNOW_TABLE, twins=list(snow[12:16]), containers=snow_files) if snow else None,
                files={f['key']: dict(src=f['src'], lba=f['lba'], size=f['size'], unit=f['unit']) for f in out.values()},
                stats=stats)
