"""The launcher (docs/INSTALL.md "The launcher"; DECISIONS.md 9 Dec 2026, round 18): the setup window's pages for an
installed game, Play, Profiles and Mods. The Mods page is the SF3Sync builder's Build tab itself.

    python -I tools/installer/gui/server.py launcher --install DIR [--data DIR] [--no-open] [--port N] [--program EXE] [--export ROOT]

Reuse, not copies. The page's files are the builder's own (SF3SYNC_ROOT/tools/builder/static, read only, served as they are
at /static/...): its stylesheet, its store, its api.js, its wizard (js/build/view.js) and every step module. Where the PC must
differ, one module is served at that module's own path from gui/launcher/overrides/ (OVERRIDES: the confirmation before
Launch), four are served with a few exact replacements (PATCHES: four steps, the PC's bars, the install's discs read only
with "Change in setup", no pause on the New game warning), and some of the builder's words are replaced through the wording
(the installer's wording keys launcher.over.<builder key>: "Build" reads "Launch"). The Build button itself is the builder's: its call, /api/build, is
Launch here. The launcher's own shell (the app bar's Play, Profiles and Mods, the Play and Profiles pages) is gui/launcher/
(/launcher/...).

The server answers the builder page's calls (static/js/api.js) by calling the builder's own Python from SF3SYNC_ROOT, read
only and in this process: its catalog (server.get_catalog), its plan (catalog.plan), its wording (wording.load), its job
runner (jobs.Runner, for the game's run) and its settings file (app_paths, in this launcher's data folder). What differs is
the plan's input: the discs and the translation folder are the install's (its record), never images read again, and the
plan's answer gets a PC layer (pc_layer): the Saturn-only parts (the RAM, cartridge, save, disc and code space budgets, the
hardware verdict, the target's notes) are kept aside under `saturn`, and `can_build`/`reasons` say whether the profile can
be launched on this install. The calls that only make or test Saturn images answer 409 with the reason.

A profile is a file in DATA/profiles (DATA: INSTALL/launcher unless --data names another folder): its name, its saves folder
and the builder's own selection (the page's settings.selection: the template, the mods on per template, their settings) as
the builder keeps it. The last profile used is DATA/launcher.json's.

A portable install moves (pmove, 10 Dec 2026; docs/INSTALL.md "Portable installs"): the launcher's records name nothing
inside the install by its full path. A saves folder that is the program's own default is kept as null ("the default"), a
folder or file inside a portable install relative to it (kept/found), sf3pc.ini's [run] opts relative to the ini's folder
(ini_rel) and [run] banks to the install. Records an earlier launcher wrote in full heal at the start (heal_records): a
path that is no longer there, in the install's old place (old_place), is the install's own. Launch writes the profile's switches to
DATA/launch/<profile>.txt (the program's --opts preset format, switches.cpp) and starts the install's program with
--opts that file and --saves the profile's folder (when it is not the install's usual one). A profile used or launched is
also the direct start's: sf3pc.ini beside the program gets [run] opts (its switches file) and [saves] folder (remember),
every other line of the file kept. The switch names are checked against the program's own list (sf3pc64.exe
--list-switches), or options.h's for an older program.

The last launch (the owner's L7 (a)): Launch records the switches the program ran with in DATA/launch/<profile>.last.txt
(launch/<profile>.txt is written at Use and on closing too, so it is not that). The plan then has one warning when a switch
the program's list classes New game (it takes full effect only from a new game) differs from that launch, naming the mods
that set it: a save begun without the change may only partly follow it. Launch doesn't pause on that warning.

A profile's own data (phase 3; tools/installer/profdata.py): a profile whose build-step mods change the install's files
(today the Growth Randomizer's class rows) gets INSTALL/banks-<profile>/, made when it is used or launched (about a second),
and the program opens that folder in place of banks/ (Launch passes it; the direct start: sf3pc.ini's [run] banks). The
folder goes when the profile is deleted or no longer needs it.

Rename characters (phase 4, the owner's L5 (a): per profile): the builder's own window (js/build/names.js, served as it is)
opened from the item's Options; /api/rename answers it with the builder's renames.table, whose readers read the install's own
files in this process (pc_renames: the room text the program loads, each scenario's force from its installed folder), so the
limits and the live count and width are the builder's. The names are the item's setting in the profile's selection (the
builder's Export Selection keeps them the same way); the profile's own data holds the room text with them (profdata.py).
"""
import os, re, sys, json, time, hashlib, secrets, threading, subprocess, importlib.util

HERE = os.path.dirname(os.path.abspath(__file__))
STATIC = os.path.join(HERE, 'launcher')
OVER_DIR = os.path.join(STATIC, 'overrides')
# the builder modules the launcher serves its own version of (path under the builder's static/): the only whole-module
# override (confirm.js: the confirmation before Launch with the PC's rows)
OVERRIDES = ('js/build/confirm.js',)
# the builder modules served with a few exact replacements (the owner's answers L1, L3, L4 of 9 Dec 2026), each the smallest
# piece of the builder's file that has to differ; the builder's files are never changed or copied. A replacement whose
# text the builder's file no longer has stops the file being served (a 500 and a line in the console), so a changed
# builder is seen at once (test_installer.py finding 46 applies all of them to SF3SYNC_ROOT's files)
PATCHES = {
    # L4 (b): four steps, Link, Mods, Review, Launch: the builder's step 5 (Test-play in an emulator) is not on PC; the
    # Launch step's game log shows the game's messages and how it ended
    'js/build/view.js': [
        ("import { mountPlay } from './playstep.js';\n", ''),
        ("  { id: 'play', label: t('ui.common.test_play'), title: t('ui.common.test_play'), icon: 'route', mount: mountPlay },\n", ''),
    ],
    # L1 (a): the Mods step's bar row shows the PC's own limits (the plan's limits that are not the Saturn's: characters in
    # the force, items, specials, as the Review's "Limits: This PC"), as cells in the builder's own style (its cell and bar);
    # the builder's renderer draws only the Saturn's four (main memory, cartridge, save, disc), so it gets one loop more
    'js/build/bars.js': [
        ("    clear(root, cells);\n  }\n  ['plan', 'catalog'].forEach(ev => store.on(ev, render));\n",
         "    // (the SF3PC launcher, served with this loop: the PC's own limits, the ones the Saturn's cells above don't draw)\n"
         "    for (const l of plan.limits || []) {\n"
         "      if (['ram', 'cart', 'save', 'save_where', 'disc', 'files'].includes(l.id)) continue;\n"
         "      const num = typeof l.value === 'number' && typeof l.max === 'number' && l.max > 0;\n"
         "      cells.push(cell(l.label, [num ? { cap: t('ui.bars.used'), val: `${est(l)}${fmtNum(l.value)} / ${fmtNum(l.max)}`, bar: bar(l.value, l.max, l.label) }\n"
         "        : { cap: l.text !== undefined ? l.text : t('ui.summary.not_known_yet'), val: '' }],\n"
         "        [l.note || '', `limits.${l.id}: ${num ? `${l.value} of ${l.max}` : (l.text || '')}`], num ? worst(l.value / l.max) : 'fine'));\n"
         "    }\n"
         "    clear(root, cells);\n  }\n  ['plan', 'catalog'].forEach(ev => store.on(ev, render));\n"),
    ],
    # L3 (a): the discs and the translation folder are the install's: read only, no Browse, no "Look for discs in a folder",
    # and one "Change in setup" button (/api/pc/setup: setup's own window for this install; the launcher closes, Q-K (b)).
    # Q-I (a): a scenario the install has no files for shows the install's words ("Not installed.") in its box, with no
    # placeholder and none of the builder's help about which disc to choose
    'js/build/link.js': [
        ("      else { mark = 'bad'; detail = d.message || d.summary || t('ui.link.not_found'); }\n    }\n",
         "      else { mark = 'bad'; detail = d.message || d.summary || t('ui.link.not_found'); }\n    }\n"
         "    const absent = d && d.installed === false;     // (the SF3PC launcher: a scenario the install has no files for)\n"
         "    if (absent) { mark = 'none'; detail = ''; }\n"),
        ("      key: 'disc:' + slot, label: store.catalog.slots[slot], placeholder: t('ui.common.path_to_the_cue_bin_or'),",
         "      key: 'disc:' + slot, label: store.catalog.slots[slot], placeholder: absent ? '' : t('ui.common.path_to_the_cue_bin_or'),"),
        ("      value: d && d.path && d.path !== '.' ? d.path : '', mark, detail,",
         "      value: absent ? d.message : d && d.path && d.path !== '.' ? d.path : '', mark, detail,"),
        # (two short pieces, not the whole lines: the builder's indentation of this paragraph changes between versions;
        # h() skips a null child)
        ("(t('ui.link.the_builder_reads_the_game_from') + ' '),", "t('launcher.link.discs_are_setup'),"),
        ("h('a', { href: '#discs' }, t('ui.link.look_for_discs_in_a_folder'))", "null"),
        ("      browse: { kind: 'disc', title: t('ui.link.choose_your_slot_disc_image', { slot: store.catalog.slots[slot] }) },\n    });",
         "      browse: { kind: 'disc', title: t('ui.link.choose_your_slot_disc_image', { slot: store.catalog.slots[slot] }) },\n"
         "      readonly: true, button: h('span', { class: 'lf-nobrowse' }),\n    });"),
        ("      browse: { kind: 'folder', title: t('ui.common.choose_the_translation_s_patches_folder') },\n    });",
         "      browse: { kind: 'folder', title: t('ui.common.choose_the_translation_s_patches_folder') },\n"
         "      readonly: true, button: h('span', { class: 'lf-nobrowse' }),\n    });"),
        ("      patchField(),\n      h('hr', { class: 'wiz-rule' }),\n",
         "      patchField(),\n"
         "      h('div', { class: 'lf lf-setup' }, h('div', { class: 'lf-row' }, h('button', { class: 'btn', type: 'button', dataset: { k: 'setup' }, onclick: async () => {\n"
         "        try {\n"
         "          const r = await fetch('/api/pc/setup', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' });\n"
         "          const j = await r.json();\n"
         "          toast(r.ok ? t('launcher.link.setup_opened') : j.error);\n"
         "          if (r.ok) setTimeout(() => window.close(), 1500);\n"
         "        } catch (e) { toast(e.message); }\n"
         "      } }, icon('disc'), ' ', t('launcher.link.change_in_setup'))), h('div', { class: 'lf-detail' }, t('launcher.link.change_in_setup_help'))),\n"
         "      h('hr', { class: 'wiz-rule' }),\n"),
    ],
    # L7 (a): the warning about New game switches changed since the profile's last launch (new_game_issue, `pause: false`) is
    # the Mods page's, never Launch's pause: the builder's pause has no "launch anyway", and Launch is how a player who means
    # the change starts the new game that takes it in full. Every other warning pauses as before
    'js/build/pause.js': [
        ("const warnings = plan => plan.issues.filter(x => x.level === 'warn').map(",
         "const warnings = plan => plan.issues.filter(x => x.level === 'warn' && x.pause !== false).map("),
    ],
}
# what of the builder's static tree is served (its stylesheet, icon and modules; nothing else of SF3SYNC_ROOT)
BUILDER_DIRS = ('js/', 'css/', 'img/')
OVER_PREFIX = 'launcher.over.'     # a wording key launcher.over.<builder key>: the PC's text for that builder key
SLOTS = ('S1', 'S2', 'S3', 'PD')
# the plan's limits that are the Saturn's budgets (the RAM, the 4 MB cartridge, the save devices, the disc image, the disc's
# directory table); the others (characters, specials, spells, items) are the engine's own and stay
SATURN_LIMITS = ('ram', 'cart', 'save', 'save_where', 'disc', 'files')
# the plan's issues that are about a Saturn target, by their technical line (catalog.plan's own words)
SATURN_TECH = ('target_notes:', 'files:', 'japanese text + changed build + target', 'a cartridge-only mod + target none',
               'a 4MB-only mod + target none', 'an Extension step that needs the 4 MB cartridge')
# ... and those with no technical line, by their words (the builder's wording keys): the films' room on the disc, a budget over
SATURN_TEXT = ('msg.plan.films_compacted', 'msg.plan.films_still_over', 'msg.plan.this_build_needs_more_spare_memory',
               'msg.plan.the_save_v_bytes_doesn_t', 'msg.plan.the_save_v_bytes_doesn_t_2', 'msg.plan.the_save_v_bytes_doesn_t_3')
OVER_LIMIT = 'msg.plan.label_v_is_more_than_the'    # (a limit over its maximum: the Saturn's when its label is a Saturn limit's)
PC_TARGET = 'emulator'             # what the PC is to the plan: the 4 MB RAM cartridge and the backup cartridge at once
TEST_ARGS = 'SF3PC_LAUNCH_TEST_ARGS'   # (tests only, never set in real use) extra program arguments, e.g. "--headless --frames 300"
NEW_GAME = 'New game'              # --list-switches' class of a switch that takes full effect only from a new game
LAST = '.last.txt'                 # DATA/launch/<profile>.last.txt: the switches the profile's last launch ran with

L = {}                              # install, data, host (the server module), builder modules, record cache, token
B = {}                              # the builder's modules: server, catalog, recipes, discs, wording, app_paths, jobs
LOCK = threading.RLock()


# ------------------------------------------------------------------ the builder's own Python

def load_builder(root, data):
    """the builder's modules from ROOT/tools/builder, read only (no bytecode), with its data folder DATA (its settings.json,
    the player's mods/ and art/). Its server module is loaded under another name (this folder has a server.py too)"""
    os.environ['SF3SYNC_BUILDER_DATA'] = data              # (app_paths reads it once, at its import)
    os.environ['SF3_NO_DEV_DISCS'] = '1'                   # (no developer's disc list or Patches folder: only the install's)
    sys.dont_write_bytecode = True
    bdir = os.path.join(root, 'tools', 'builder')
    if bdir not in sys.path: sys.path.insert(0, bdir)
    import wording
    pc_wording(wording)                                    # (before anything of the builder reads a text: its catalog's too)
    spec = importlib.util.spec_from_file_location('sf3sync_builder_server', os.path.join(bdir, 'server.py'))
    srv = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(srv)
    import catalog, recipes, discs, wording, app_paths, jobs, renames
    pc_renames(renames)
    B.update(server=srv, catalog=catalog, recipes=recipes, discs=discs, wording=wording, app_paths=app_paths, jobs=jobs, renames=renames)
    return B


def pc_renames(rmod):
    """the builder's Rename characters (renames.py) reading the install's own files in this process, never a disc image (phase 4,
    L5 (a)): its two readers are replaced, info (the font, the 60 names and the limits: rename_names.Info of the room text the
    install's program loads, profdata.room_text) and casts (each scenario's force: the builder's cast.Tables on the install's
    scenario folder). The builder's window table (renames.table), the plan's check of the names (renames.problems, which
    catalog.plan calls) and the scenarios a plan holds then run as they are. The builder's files are never written"""
    memo = {}

    def info(discs=None):
        import profdata
        try:
            rt = profdata.room_text(L['install'])
            data = rt['data'] if rt else open(os.path.join(L['install'], 'S3', profdata.ROOM), 'rb').read()
        except FileNotFoundError:
            return None, 'msg.rename.no_disc'
        except (OSError, RuntimeError, ValueError):
            return None, 'msg.rename.no_bank'
        k = ('info', hashlib.sha1(data).hexdigest())
        with LOCK:
            if k not in memo:
                try: memo[k] = (profdata.rename_module(L['root']).Info(data), None)
                except Exception: memo[k] = (None, 'msg.rename.no_bank')
            return memo[k]

    def casts(discs, scenarios):
        rmod._tools()
        import s3_swap, cast
        out, have = {}, set(installed())
        for tag in scenarios:
            f = os.path.join(L['install'], tag)
            lay = os.path.join(f, 'layout.txt')
            if tag not in have or not os.path.isfile(lay): continue
            k = ('cast', tag, os.path.getmtime(lay), os.path.getsize(lay))
            with LOCK:
                if k not in memo:
                    try:
                        tb = cast.Tables(install_disc(f, s3_swap))
                        memo[k] = sorted({tb.canon(c) for c in tb.cast()})
                    except (Exception, SystemExit) as e:          # (cast.py stops on a disc it doesn't know)
                        log(f'{tag}: the force could not be read from the install\'s files: {e}')
                        memo[k] = []
                ids = memo[k]
            for c in ids: out.setdefault(c, []).append(tag)
        return out
    rmod.info, rmod.casts = info, casts


def install_disc(folder, s3_swap):
    """an installed scenario folder (folderdisc.py: its files under their own names, the directory in _disc/system.bin; layout
    SF3PC-DISC 1 or 2) as the builder's s3_swap.Disc reads a disc image: its files by name and GFS id, each file's bytes from
    the folder (the export's own folder reader takes only SF3PC-DISC 1)"""
    import folderdisc
    fd = folderdisc.FolderDisc(folder)
    d = s3_swap.Disc.__new__(s3_swap.Disc)
    d.iso = None
    d.files = {name: dict(name=name, lba=lba, size=size, dirindex=i) for i, name, lba, size, fl in fd.entries
               if i >= 2 and not fl & 2 and os.path.isfile(os.path.join(folder, name))}
    d.by_index = {e['dirindex']: e['name'] for e in d.files.values()}
    d._cache = {}

    def read(name):
        if name not in d._cache: d._cache[name] = open(os.path.join(folder, name), 'rb').read()
        return d._cache[name]
    d.read = read
    return d


def pc_wording(wmod):
    """the builder's words with the PC's in place of the ones untrue on the PC (the installer's launcher.over.<builder key>
    rows) and the launcher's own keys (launcher.*), in this process only: its Python's texts (the catalog's item summaries,
    the plan's messages) and the page's (/api/wording) are then the same. The builder's files are never written; its own
    load() still reads them (and is read again when they change)"""
    orig = wmod.load
    cache = {}

    def load():
        bm, hm = orig(), L['host'].wording()
        if cache.get('key') != (id(bm), id(hm)):
            m = dict(bm)
            for k, v in hm.items():
                if k.startswith(OVER_PREFIX): m[k[len(OVER_PREFIX):]] = v
                elif k.startswith('launcher.'): m[k] = v
            cache.update(key=(id(bm), id(hm)), map=m)
        return cache['map']
    load.builder_load = orig
    wmod.load = load


def t(key, **kw):
    return L['host'].t(key, **kw)


# ------------------------------------------------------------------ the install

def record():
    """the install record (sf3pc_install.json), read again when it changes"""
    p = os.path.join(L['install'], 'sf3pc_install.json')
    try: sig = (os.path.getmtime(p), os.path.getsize(p))
    except OSError: return {}
    if L.get('rsig') != sig:
        try: L['rec'] = json.load(open(p, encoding='utf-8'))
        except (OSError, ValueError): L['rec'] = {}
        L['rsig'] = sig
    return L['rec']


def installed():
    """the scenarios this install runs: S3 (its own folder), S1 and S2 (their banks)"""
    return [s for s, v in (record().get('scenarios') or {}).items() if str((v or {}).get('state', '')).startswith('runs')]


def banks_template():
    return (record().get('banks') or {}).get('template')


def portable():
    return record().get('kind', 'portable') != 'per-user'


def run_folder():
    """the folder the program opens: the install's banks/ when the banks step made one, else its S3/"""
    b = os.path.join(L['install'], 'banks')
    return b if os.path.isfile(os.path.join(b, 'layout.txt')) else os.path.join(L['install'], 'S3')


def install_switches():
    """the switches the program sets from the install before the command line's: the run folder's layout.txt OPTS file
    (switches.cpp's preset format). [] when there is none (an S3 install of a disc: options.h's defaults)"""
    d = run_folder()
    try:
        lines = open(os.path.join(d, 'layout.txt'), encoding='utf-8', errors='replace').read().splitlines()
    except OSError:
        return []
    f = next((ln[5:].strip() for ln in lines if ln.startswith('OPTS ')), None)
    if not f: return []
    out = []
    try:
        for ln in open(os.path.join(d, f), encoding='utf-8', errors='replace'):
            ln = ln.split('#', 1)[0].strip()
            if ln: out.append(ln[4:] if ln.startswith('OPT_') else ln)
    except OSError:
        return []
    return out


def program():
    """the program Launch starts: a portable install's own sf3pc64.exe, else the setup's"""
    own = os.path.join(L['install'], 'sf3pc64.exe')
    if portable() and os.path.isfile(own): return own
    return L['host'].program()


def usual_saves():
    """the usual saves folder: where the program kept saves before any profile set one (sf3pc.ini's [saves] folder, else its
    own default: a portable install's saves/, else the per-user folder). Recorded in DATA/launcher.json the first time the
    launcher writes sf3pc.ini (remember), which from then on names the profile's folder; null there: the program's default"""
    st = launcher_state()
    if 'usual_saves' in st: return found_saves(st['usual_saves'])
    ini = ini_path()
    got = ini_read(ini) if ini else {}
    f = got.get('saves.folder')
    if f and f == got.get('run.launcher_saves'): f = None        # (a launcher wrote it: a profile's, not the player's own)
    if f: return os.path.abspath(os.path.join(os.path.dirname(ini), f))
    return os.path.join(L['install'], 'saves') if portable() else L['host'].default_saves()


def disc_report():
    """{slot: the builder's disc identity} from the install record: each scenario's recorded header (the translation's
    image linked to it when that is where its English text came from), never the image read again. A scenario the install
    has no files for (the PD today) is not linked for the plan, so no mod that needs it is on"""
    rec, have = record(), set(installed())
    src = rec.get('sources') or {}
    out = {}
    for s in SLOTS:
        e = src.get('linked:' + s) if ((src.get('linked:' + s) or {}).get('header') or {}).get('translated') else src.get(s)
        if not e or s not in have:
            out[s] = {'path': (e or {}).get('path') or '', 'state': 'missing', 'slot': None,
                      'message': t('launcher.msg.not_installed') if not e else t('launcher.msg.recognised_not_installed'),
                      'installed': False}
            out[s]['summary'] = out[s]['message']
            continue
        r = dict(e.get('header') or {}, path=e.get('path') or '', installed=True)
        r['summary'] = B['discs'].summary(r) if r.get('state') else ''
        out[s] = r
    return out


def patch_report():
    """the translation's Patches folder as the install recorded it (its items' names), not read again"""
    tr = (record().get('sources') or {}).get('translation') or {}
    items = sorted(tr.get('items') or {})
    ok = tr.get('state') == 'ok' and bool(items)
    return {'path': tr.get('path') or '', 'state': 'ok' if ok else 'missing', 'items': items,
            'message': t('launcher.msg.patch_from_install', count=len(items)) if ok else (tr.get('message') or t('launcher.msg.no_patch_folder'))}


# ------------------------------------------------------------------ paths in the records: a portable install moves

def same_path(a, b):
    return os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))


def inside(path, folder):
    """PATH relative to FOLDER when it is FOLDER or inside it ('.' for FOLDER itself), else None (another drive too)"""
    try: r = os.path.relpath(os.path.abspath(path), os.path.abspath(folder))
    except ValueError: return None
    return None if os.path.isabs(r) or r == os.pardir or r.startswith(os.pardir + os.sep) else r


def kept(path):
    """a folder or file as the launcher's records keep it: relative to the install when it is inside a portable install (the
    folder can be moved or copied: portable.txt), else in full"""
    if portable():
        r = inside(path, L['install'])
        if r not in (None, '.'): return r
    return os.path.abspath(path)


def found(value):
    """a record's path in full: a relative one is the install's (kept); one in full that names the install's old place and is
    no longer there is the install's own (moved)"""
    if not value: return value
    if not os.path.isabs(value): return os.path.normpath(os.path.join(L['install'], value))
    return moved(value)


def kept_saves(path):
    """a saves folder as the records keep it (launcher.json's usual_saves, a profile's saves): null when it is the program's own
    default (program_default_saves: a portable install's saves/, which moves with it; else the per-user folder), else kept"""
    if not path or same_path(path, program_default_saves()): return None
    return kept(path)


def found_saves(value):
    return found(value) if value else program_default_saves()


def head_of(value, tail):
    """VALUE (a path in full) less its last parts TAIL (a relative path; Windows' case ignored), or None when it doesn't end so"""
    v, tl = os.path.normpath(value).split(os.sep), os.path.normpath(tail).split(os.sep)
    if len(v) <= len(tl) or [os.path.normcase(x) for x in v[-len(tl):]] != [os.path.normcase(x) for x in tl]: return None
    head = os.sep.join(v[:-len(tl)])
    return head + os.sep if head.endswith(':') else head


def old_place():
    """the folder a moved portable install was in, from the records an earlier launcher wrote with full paths: sf3pc.ini's
    [run] opts (DATA\\launch\\<profile>.txt), a profile's own data's stamp (DATA), else (no [run] opts yet) launcher.json's usual
    saves (saves\\, the program's default there). The first such path that is no longer there gives it: the path less what it
    names in the install. None: not moved, the records are this launcher's (relative), or a per-user install (its pointer
    names it: setup installs it again)"""
    if not portable(): return None
    rd = inside(L['data'], L['install'])
    ini = ini_path()
    got = ini_read(ini) if ini else {}
    opts = got.get('run.opts')
    cands = []
    if rd not in (None, '.'):
        if opts: cands.append((opts, os.path.join(rd, 'launch', os.path.basename(opts))))
        import profdata
        cands += [(st.get('data'), rd) for st in profdata.folders(L['install']).values()]
    if not opts: cands.append((launcher_state().get('usual_saves'), 'saves'))
    for v, tail in cands:
        if not isinstance(v, str) or not os.path.isabs(v) or os.path.exists(v): continue
        head = head_of(v, tail)
        if head and not same_path(head, L['install']): return head
    return None


def moved(value):
    """VALUE (a path in full) in the install's old place (old_place, found at the start) and no longer there: the same place
    in the install; else VALUE"""
    old = L.get('old')
    if not old or not value or not os.path.isabs(value) or os.path.exists(value): return value
    r = inside(value, old)
    if r is None: return value
    return L['install'] if r == '.' else os.path.join(L['install'], r)


def heal_records():
    """a moved portable install (pmove, 10 Dec 2026): the records an earlier launcher wrote with full paths into the old place
    (launcher.json's usual saves, each profile's saves folder, sf3pc.ini's [run] opts, [run] banks, [saves] folder and
    [run] launcher_saves) name the install's own files again, kept as this launcher keeps them (relative, or the default),
    so neither Launch nor a direct start goes back to the old place; then ini_saves. Said in the console. -> the old place,
    or None"""
    old = old_place()
    if old: heal_old(old)
    ini_saves()
    return old


def ini_saves():
    """sf3pc.ini's [saves] folder as the launcher wrote it ([run] launcher_saves; in full, as the program reads it: a relative
    one would be the working folder's), for a direct start of this launcher's profile in use ([run] opts its switches file),
    that is no longer there and is not that profile's folder (a portable install moved with a profile of its own folder in
    use): the profile's folder again, as remember writes it. Said in the console"""
    if not portable(): return
    ini, pid = ini_path(), launcher_state().get('profile')
    prof = get_profile(pid) if pid else None
    got = ini_read(ini) if prof and ini and os.path.isfile(ini) else {}
    f, opts = got.get('saves.folder'), got.get('run.opts')
    if not f or f != got.get('run.launcher_saves') or not opts or os.path.exists(f): return
    if not same_path(os.path.join(os.path.dirname(ini), opts), os.path.join(L['data'], 'launch', pid + '.txt')): return
    want = '' if same_path(prof['saves'], program_default_saves()) else prof['saves']
    if same_path(f, want or program_default_saves()) or '#' in want: return
    ini_update(ini, {'saves.folder': want, 'run.launcher_saves': want})
    log(t('launcher.log.ini_saves', old=f, folder=want or program_default_saves()))


def heal_old(old):
    """heal_records' records named in the install's old place OLD (moved: the paths there that are no longer there)"""
    L['old'] = old
    done = []
    u = launcher_state().get('usual_saves')
    if isinstance(u, str) and moved(u) != u:
        write_state(usual_saves=kept_saves(moved(u)))
        done.append('launcher.json')
    try: names = sorted(os.listdir(pdir()))
    except OSError: names = []
    for n in names:
        f = os.path.join(pdir(), n)
        try: p = json.load(open(f, encoding='utf-8')) if n.endswith('.json') else None
        except (OSError, ValueError): continue
        s = p.get('saves') if isinstance(p, dict) else None
        if isinstance(s, str) and moved(s) != s:
            write_json(f, dict(p, saves=kept_saves(moved(s))))
            done.append('profiles/' + n)
    import profdata
    for pid, st in profdata.folders(L['install']).items():           # (a profile's own data: the launcher's data folder it is of)
        d = st.get('data')
        if isinstance(d, str) and moved(d) != d:
            write_json(os.path.join(profdata.folder(L['install'], pid), profdata.STAMP), dict(st, data=profdata.data_name(L['install'], moved(d))))
            done.append(profdata.FOLDER + pid)
    ini = ini_path()
    got = ini_read(ini) if ini and os.path.isfile(ini) else {}
    vals = {}
    for k in ('run.opts', 'run.banks', 'saves.folder', 'run.launcher_saves'):
        v = got.get(k)
        if not v or moved(v) == v: continue
        new = moved(v)
        if k == 'run.opts': new = ini_rel(ini, new)
        elif k == 'run.banks': new = inside(new, L['install']) if inside(new, L['install']) not in (None, '.') else new
        elif same_path(new, program_default_saves()): new = ''
        if '#' not in new: vals[k] = new
    if vals:
        ini_update(ini, vals)
        done.append('sf3pc.ini')
    log(t('launcher.log.moved', old=old, folder=L['install'], records=', '.join(done) or '-'))
    return old


# ------------------------------------------------------------------ profiles

def pdir():
    return os.path.join(L['data'], 'profiles')


def slug(name):
    s = re.sub(r'[^a-z0-9]+', '-', (name or '').lower()).strip('-')[:40]
    return s or 'profile'


def write_json(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf-8', newline='\n') as f: json.dump(obj, f, indent=1)
    os.replace(tmp, path)


def profiles():
    out = []
    try: names = sorted(os.listdir(pdir()))
    except OSError: names = []
    for n in names:
        if not n.endswith('.json'): continue
        try: p = json.load(open(os.path.join(pdir(), n), encoding='utf-8'))
        except (OSError, ValueError): continue
        if isinstance(p, dict) and p.get('format') == 'sf3pc-profile':
            out.append(dict(p, id=n[:-5], saves=found_saves(p.get('saves'))))
    return out


def get_profile(pid):
    """the profile PID, its saves folder in full (its file keeps it as kept_saves does), or None"""
    # (an id names one file in the profiles folder and nothing beyond it: its own data folder is made and removed by it)
    import profdata
    if not profdata.safe_id(pid): return None
    try: p = json.load(open(os.path.join(pdir(), pid + '.json'), encoding='utf-8'))
    except (OSError, ValueError): return None
    return dict(p, id=pid, saves=found_saves(p.get('saves'))) if isinstance(p, dict) and p.get('format') == 'sf3pc-profile' else None


def save_profile(p):
    """the profile's file, its saves folder kept as kept_saves does (null: the program's default; inside a portable install:
    relative to it) -> the profile, its saves folder in full"""
    p = dict(p, format='sf3pc-profile', version=1, updated=time.strftime('%Y-%m-%dT%H:%M:%S'))
    pid = p.pop('id')
    k = kept_saves(p.get('saves'))
    write_json(os.path.join(pdir(), pid + '.json'), dict(p, saves=k))
    return dict(p, id=pid, saves=found_saves(k))


def new_id(name):
    base, have = slug(name), {p['id'] for p in profiles()}
    pid, n = base, 2
    while pid in have: pid, n = f'{base}-{n}', n + 1
    return pid


def new_saves(pid):
    """a new profile's own saves folder: beside the install's usual one, named after the profile"""
    u = usual_saves()
    return os.path.join(os.path.dirname(u), os.path.basename(u) + '-' + pid)


def current():
    """the last profile used; the first time, one made from the builder's saved selection (none: the default template),
    with the install's usual saves folder, so the saves the player has keep working"""
    with LOCK:
        last = launcher_state().get('profile')
        p = get_profile(last) if last else None
        if p: return p
        ps = profiles()
        if ps: p = ps[0]
        else:
            sel = B['app_paths'].load_settings().get('selection') or {}
            p = save_profile(dict(id=new_id(t('launcher.profile.default_name')), name=t('launcher.profile.default_name'),
                                  saves=usual_saves(), selection=sel))
            forget_launch(p['id'])
        use(p['id'])
        return p


def launcher_state():
    """DATA/launcher.json: {format, profile: the last profile used, usual_saves: the usual saves folder, once the launcher
    has written sf3pc.ini}"""
    try: st = json.load(open(os.path.join(L['data'], 'launcher.json'), encoding='utf-8'))
    except (OSError, ValueError): st = {}
    return st if isinstance(st, dict) else {}


def write_state(**kw):
    write_json(os.path.join(L['data'], 'launcher.json'), dict(launcher_state(), format=1, **kw))


def use(pid):
    write_state(profile=pid)


def share(p):
    """a profile as a file to share: the builder's selection file (its Export Selection: format sf3sync-selection, which
    the builder's Import Selection reads too) with the profile's name; never the saves folder (this machine's)"""
    sel = p.get('selection') or {}
    tpl = sel.get('template')
    by = lambda k: (sel.get(k) or {}).get(tpl)
    return {'format': 'sf3sync-selection', 'version': 1, 'template': tpl, 'enabled': list(by('enabled_by_template') or []),
            'disabled': list(by('disabled_by_template') or []), 'settings': sel.get('settings') or {},
            'target': by('target_by_template'), 'save_target': by('save_target_by_template'), 'profile': {'name': p.get('name')}}


def unshare(obj):
    """a shared file (the builder's selection file, with or without a profile name) as the builder keeps a selection"""
    if not isinstance(obj, dict) or obj.get('format') != 'sf3sync-selection' or not isinstance(obj.get('enabled'), list):
        raise RuntimeError(t('launcher.msg.not_a_profile_file'))
    tpl = obj.get('template')
    return {'template': tpl, 'enabled_by_template': {tpl: [x for x in obj['enabled'] if isinstance(x, str)]},
            'defaults_seen_by_template': {tpl: list((B['server'].get_catalog().items.get(tpl) or {}).get('defaults') or [])},
            'disabled_by_template': {tpl: [x for x in obj.get('disabled') or [] if isinstance(x, str)]},
            'settings': obj.get('settings') if isinstance(obj.get('settings'), dict) else {}}


def profile_api(body):
    """the Profiles page: use, new (a copy of one), rename, saves (its folder), delete (the file only, never its saves),
    import (a shared file as a new profile), share (the file to save)"""
    a, pid = body.get('action'), body.get('id')
    p = get_profile(pid) if pid else current()
    if a == 'new':
        name = (body.get('name') or '').strip() or t('launcher.profile.new_name')
        q = save_profile(dict(id=new_id(name), name=name, saves=None, selection=dict((p or current()).get('selection') or {})))
        q['saves'] = new_saves(q['id'])
        q = save_profile(q)
        forget_launch(q['id'])
        use_profile(q['id'])
        return q
    if a == 'import':
        name = (body.get('name') or (body.get('file') or {}).get('profile', {}).get('name') or t('launcher.profile.new_name')).strip()
        q = save_profile(dict(id=new_id(name), name=name, saves=None, selection=unshare(body.get('file'))))
        q['saves'] = new_saves(q['id'])
        forget_launch(q['id'])
        return save_profile(q)
    if not p: raise RuntimeError(t('launcher.msg.no_such_profile'))
    if a == 'use':
        return use_profile(p['id'])
    if a == 'rename':
        name = (body.get('name') or '').strip()
        if not name: raise RuntimeError(t('launcher.msg.name_empty'))
        return save_profile(dict(p, name=name))
    if a == 'saves':
        folder = L['host'].absdir(body.get('saves'))
        q = save_profile(dict(p, saves=folder))
        if launcher_state().get('profile') == q['id']: use_profile(q['id'])     # (the direct start's saves too)
        return q
    if a == 'share':
        return share(p)
    if a == 'delete':
        if len(profiles()) < 2: raise RuntimeError(t('launcher.msg.last_profile'))
        was = launcher_state().get('profile') == p['id']
        os.remove(os.path.join(pdir(), p['id'] + '.json'))
        forget_launch(p['id'])
        import profdata
        if profdata.remove(L['install'], p['id']): log(t('launcher.log.data_removed', folder=profdata.FOLDER + p['id']))
        if was: use_profile(profiles()[0]['id'])
        return {'deleted': p['id']}
    raise RuntimeError(t('launcher.msg.unknown_action'))


# ------------------------------------------------------------------ the builder's settings, with the profile's in them

def settings():
    """the builder's settings (its settings.json in the launcher's data folder) with the profile in them: the selection is
    the profile's, the output folder its saves folder, the discs and the translation folder the install's"""
    s = B['app_paths'].load_settings()
    p = current()
    s['selection'] = p.get('selection') or {}
    s['output_dir'] = p.get('saves') or usual_saves()
    s['discs'] = {k: v['path'] for k, v in disc_report().items() if v.get('installed')}
    s['patch_folder'] = patch_report()['path']
    return s


def save_settings(changes):
    """the page's changes: the selection and the output folder (the saves folder) go to the profile; the discs and the
    translation folder are the install's (refused: setup changes them); the rest is the builder's own settings file"""
    if 'discs' in changes or 'patch_folder' in changes: raise RuntimeError(t('launcher.msg.discs_are_setup'))
    p = current()
    if 'selection' in changes and isinstance(changes['selection'], dict): p = save_profile(dict(p, selection=changes['selection']))
    if 'output_dir' in changes:
        p = save_profile(dict(p, saves=L['host'].absdir(changes['output_dir'])))
        use_profile(p['id'])                   # (the direct start's saves folder too)
    rest = {k: v for k, v in changes.items() if k in B['app_paths'].DEFAULTS and k not in ('selection', 'output_dir')}
    if rest: B['app_paths'].save_settings(rest)
    return settings()


# ------------------------------------------------------------------ the plan, with its PC layer

def pc_settings():
    """the item settings every PC plan takes (banks.pc_settings: each film item's form at original; the PC has no disc to fit)"""
    import banks
    out = {}
    for st in banks.pc_settings(L['root']):
        k, _, v = st.partition('=')
        item, _, sid = k.partition('.')
        out.setdefault(item, {})[sid] = v
    return out


# items that change nothing on the PC (Q-J (b)): unavailable there, with the reason
PC_NOTHING = ('film-space',)            # (the films' disc space: the PC has no disc to fit)


def saturn_only_items(cat):
    """{item: reason} for the items that turn on a switch only the Saturn has (banks.SATURN_ONLY: the RAM cartridge's read
    cache), and those that change nothing on the PC (PC_NOTHING: the films' disc space)"""
    import banks
    out = {i: t('launcher.msg.saturn_only_item', switches=', '.join(sorted(banks.SATURN_ONLY & set(m.get('switches') or []))))
           for i, m in cat.items.items() if banks.SATURN_ONLY & set(m.get('switches') or [])}
    out.update({i: t('launcher.msg.film_space_pc') for i in PC_NOTHING if i in cat.items})
    return out


def plan_env(s=None):
    s = s or settings()
    rc = B['recipes']
    return {'discs': disc_report(), 'patch': patch_report(), 'output_dir': s.get('output_dir'),
            'recipes': {k: (lambda result: []) for k in rc.RECIPES},     # (the recipes' checks are the Saturn build's)
            'layouts': rc.layouts(), 'recipe_discs': rc.recipe_discs(),
            # (setup builds an install's banks with the builder's --force: its planned items are in the install, so a profile
            # may have them on; the plan lists them, as information on PC: pc_layer)
            'include_planned': True}


def plan(selection, s=None, since_launch=True):
    """the builder's plan of SELECTION for this install (catalog.plan, the install's discs), then the PC layer (SINCE_LAUNCH:
    with the warning about New game switches changed since the profile's last launch; base_switches' own plan has none)"""
    cat = B['server'].get_catalog()
    sel = dict(selection or {})
    away = saturn_only_items(cat)
    sel['enabled'] = [i for i in sel.get('enabled') or [] if i not in away]
    sets = {k: dict(v) for k, v in (sel.get('settings') or {}).items() if isinstance(v, dict)}
    for item, vals in pc_settings().items(): sets.setdefault(item, {}).update(vals)
    sel['settings'] = sets
    tpl = cat.items.get(sel.get('template')) or {}
    if PC_TARGET in (tpl.get('targets') or []): sel['target'] = PC_TARGET
    p = B['catalog'].plan(cat, sel, plan_env(s))
    return pc_layer(p, cat, away, since_launch)


def text_re(key, **fixed):
    """a regular expression for the builder's text of KEY with any {field} (the ones in FIXED filled in)"""
    raw = B['wording'].load().get(key) or ''
    for k, v in fixed.items(): raw = raw.replace('{' + k + '}', str(v))
    return re.compile('^' + '.*?'.join(re.escape(x) for x in re.split(r'\{\w+\}', raw)) + '$', re.S) if raw else None


def saturn_texts(p):
    labels = [x.get('label') for x in p.get('limits') or [] if x.get('id') in SATURN_LIMITS and x.get('label')]
    return [r for r in [text_re(k) for k in SATURN_TEXT] + [text_re(OVER_LIMIT, label=lab) for lab in labels] if r]


def saturn_issue(x, texts=()):
    f = x.get('fix') or {}
    return bool(x.get('codespace') or f.get('target') or f.get('save_target') or (x.get('tech') or '').startswith(SATURN_TECH)
                or any(r.match(x.get('text') or '') for r in texts))


def launch_reasons(p, cat):
    """why the profile can't be launched on this install (the PC's own check): the template's scenario files must be the
    install's (the banks' template on a banks install; Scenario 3's own on an S3 install)"""
    tpl = cat.items.get(p.get('template')) or {}
    name, have, bt = tpl.get('name') or p.get('template'), set(installed()), banks_template()
    if bt:
        if p.get('template') != bt:
            return [t('launcher.msg.template_not_installed', name=name, banks=(cat.items.get(bt) or {}).get('name') or bt)]
        return []
    need = set(tpl.get('scenarios') or tpl.get('discs') or ['S3'])
    if not need <= have:
        return [t('launcher.msg.needs_scenarios', name=name, slots=', '.join(B['catalog'].SLOT_NAMES[x] for x in sorted(need - have)))]
    return []


def item_of(sw, p, cat):
    """the item that sets switch SW: one the plan has on, else any (its switches or its settings' switches)"""
    def sets(m):     # (the setting's 'also' switches too: SPECIALS_RAM / SPECIALS_TABLE are Extended specials' step's; rev3 P9)
        ss = [v for v in (m.get('setting_switches') or {}).values() if isinstance(v, dict)]
        return (set(m.get('switches') or []) | {v.get('switch') for v in ss}
                | {x.get('switch') for v in ss for x in v.get('also') or [] if isinstance(x, dict)})
    return next((i for i in p.get('on') or [] if sw in sets(cat.items.get(i) or {})), None) \
        or next((i for i, m in cat.items.items() if sw in sets(m)), None)


def setup_step_switches(catalog):
    """the switches whose files setup's banks step makes: catalog.BUILD_STEP_SWITCHES (a build step's, no C tests them) and,
    from SF3 Decomp 3ef8f4eb (its review rev3 P3, docs/BUILDER_MODS.md), its sibling catalog.BUILD_DATA_SWITCHES (C-tested
    switches whose data a build step makes too: POISON_ELEMENT, ROGAN_JOINS, SPECIALS_RAM, SPECIALS_CART); a switch may be in
    both. An export without one of the two names gives none from it, so earlier pins' exports work as before"""
    return set(getattr(catalog, 'BUILD_STEP_SWITCHES', ())) | set(getattr(catalog, 'BUILD_DATA_SWITCHES', ()))


def size_text(n):
    return f'{n / 1048576:.1f} MB' if n >= 1048576 else f'{max(1, round(n / 1024))} KB'


def plan_need(p):
    """what of plan P needs the profile's own data (profdata.need): its growth switches and the names of Rename characters (the
    builder's renames.plan_names: none when the item is off)"""
    import profdata
    return profdata.need(p.get('switches'), B['renames'].plan_names(p))


def names_room(names):
    """None when the room text with NAMES fits the X5 area of the game's memory (64 KB: past its place in the install, the
    profile's data moves it, profdata.names_part), else (bytes with them, bytes of the area); the builder's own refusals (a name
    the font or the windows can't take) are its plan's issues, not this. Kept per names and install layout"""
    import profdata
    try: sig = os.path.getmtime(os.path.join(L['install'], 'banks', 'layout.txt'))
    except OSError: return None
    k = (json.dumps(names, sort_keys=True), sig)
    with LOCK:
        if L.get('room_key') != k:
            try:
                profdata.with_names(L['install'], names, L['root'])
                got = None
            except profdata.NoRoom as e:
                got = (e.size, e.room)
            except (OSError, RuntimeError, ValueError):
                got = None
            L['room_key'], L['room'] = k, got
        return L['room']


def profile_data(p, cat, prof=None):
    """the profile's own data its plan P needs (plan_need), and whether it is made: {need, made, folder, seconds, bytes}, or
    None. Not made yet: a warning for each mod that needs it (the Growth Randomizer, Rename characters), with its time and
    room (not a pause: Launch makes it first). An install without banks (Scenario 3 alone) can't hold it, nor the game's
    memory a room text past the X5 area's 64 KB: a reason"""
    import profdata
    nd = plan_need(p)
    if not nd: return None
    prof = prof or current()
    parts = []                                   # (part of the need, its mod, the mod's name)
    if nd.get('growth'):
        who = item_of('GROWTH_RANDOMIZER', p, cat)
        parts.append(('growth', who, (cat.items.get(who) or {}).get('name') or 'GROWTH_RANDOMIZER'))
    if nd.get('names'):
        who = B['renames'].ITEM
        parts.append(('names', who, (cat.items.get(who) or {}).get('name') or who))
    if not os.path.isfile(os.path.join(L['install'], 'banks', 'layout.txt')):
        for _part, _who, name in parts: p.setdefault('reasons', []).append(t('launcher.msg.profile_data_no_banks', name=name))
        return {'need': nd, 'made': False, 'folder': None}
    if nd.get('names') and not any(x.get('level') == 'bad' and x.get('item') == B['renames'].ITEM for x in p.get('issues') or []):
        room = names_room(nd['names'])
        if room:
            text = t('launcher.msg.rename_no_room', name=parts[-1][2], size=f'{room[0]:,}', room=f'{room[1]:,}')
            p['issues'].append({'level': 'bad', 'item': B['renames'].ITEM, 'tech': f'pc: room text {room[0]} > {room[1]}', 'text': text})
            p.setdefault('reasons', []).append(text)
    sec, size = profdata.estimate(L['install'], nd)
    ok = profdata.current(L['install'], prof['id'], nd, L['root'], L['data'])
    folder = profdata.FOLDER + prof['id']
    if not ok:
        for part, who, name in parts:
            psec, psize = profdata.estimate(L['install'], {part: nd[part]})
            # (shown on the Mods page, not a pause: the builder's pause offers only "Launch without" the mod or "Back to mods",
            # and Launch is what makes the data)
            p['issues'].append({'level': 'warn', 'item': who, 'pause': False, 'tech': f'pc: profile data {folder} ({part})',
                                'text': t('launcher.msg.profile_data', name=name, seconds=psec, size=size_text(psize), folder=folder)})
    return {'need': nd, 'made': ok, 'folder': folder, 'seconds': sec, 'bytes': size}


def pc_layer(p, cat, away, since_launch=True):
    """the builder's plan as the PC sees it: the Saturn's budgets and verdicts kept aside (p['saturn']); its reasons less the
    image's (the discs: the install has them; the output folder), plus the install's own check, and (SINCE_LAUNCH) the
    warning about New game switches changed since the profile's last launch (new_game_issue)"""
    texts = saturn_texts(p)
    sat_issues = [x for x in p.get('issues') or [] if saturn_issue(x, texts)]
    p['saturn'] = {'can_build': p.get('can_build'), 'reasons': p.get('reasons'), 'hardware': p.get('hardware'),
                   'code_space': p.get('code_space'), 'limits': [x for x in p.get('limits') or [] if x.get('id') in SATURN_LIMITS],
                   'issues': sat_issues, 'info': p.get('info'), 'target': p.get('target'), 'save_target': p.get('save_target')}
    drop = {x['text'] for x in sat_issues}
    drop |= {f'{d["name"]}: {d["why"]}' for d in p.get('discs') or [] if not d.get('ok')}
    drop.add(B['wording'].t('msg.plan.choose_a_folder_for_the_finished'))
    p['issues'] = [x for x in p.get('issues') or [] if not saturn_issue(x, texts)]
    p['limits'] = [x for x in p.get('limits') or [] if x.get('id') not in SATURN_LIMITS]
    # the specials past 255: the builder counts them from its data tables (its work folder's), which the launcher hasn't; an
    # install whose banks have the specials block (setup made it from the discs: banks ID SPEC_BLOCK_FILE) has them, so the
    # row says that in place of "not known yet ... once the data tables have been made"
    if 'SPEC_BLOCK_FILE' in ((record().get('banks') or {}).get('ids') or {}):
        for x in p['limits']:
            if x.get('id') == 'specials' and x.get('value') is None:
                x.pop('value', None)
                x.pop('max', None)
                x.update(text=t('launcher.plan.specials_in_install'), note=t('launcher.plan.specials_in_install_note'))
    p['hardware'] = None
    p['code_space'] = None
    p['info'] = []
    p['output_name'], p['output_exists'] = None, False      # (the image's name: none on PC)
    p['unavailable'] = dict(p.get('unavailable') or {}, **away)
    have = set(installed())
    for d in p.get('discs') or []:
        d['ok'] = d['slot'] in have
        if not d['ok']: d['why'] = t('launcher.msg.not_installed')
    for x in p['issues']:
        if (x.get('tech') or '').startswith('include_planned:'): x['level'] = 'info'
    # the switches setup's banks step makes files for (setup_step_switches: catalog.BUILD_STEP_SWITCHES and BUILD_DATA_SWITCHES):
    # a profile that differs from the install there would run without those files; the plan says so (a warning: Launch pauses
    # on it, as the builder's Build does).
    # Phase 3 (profdata.py): the Growth Randomizer's are the profile's own data, which the launcher makes (a warning with its
    # time and room, until it is made); EFFECTS_FROM_C has no files on the PC (profdata.NO_PC_DATA)
    import profdata
    want = {x.split('=')[0]: x for x in p.get('switches') or []}
    inst = {x.split('=')[0]: x for x in install_switches()}
    for sw in sorted(setup_step_switches(B['catalog'])):
        if sw in profdata.GROWTH or sw in profdata.NO_PC_DATA: continue
        if want.get(sw) != inst.get(sw):
            who = item_of(sw, p, cat)
            p['issues'].append({'level': 'warn', 'item': who, 'tech': f'pc: {sw} profile {want.get(sw) or "off"}, install {inst.get(sw) or "off"}',
                                'text': t('launcher.msg.needs_setup_step', name=(cat.items.get(who) or {}).get('name') or sw,
                                          state=t('launcher.msg.on') if sw in inst else t('launcher.msg.off'))})
    p['profile_data'] = profile_data(p, cat)
    if since_launch: new_game_issue(p, cat)
    reasons = [r for r in p.get('reasons') or [] if r not in drop] + launch_reasons(p, cat)
    p['reasons'] = list(dict.fromkeys(reasons))
    p['can_build'] = not p['reasons']
    p['launch'] = {'ok': p['can_build'], 'reasons': p['reasons']}
    return p


# ------------------------------------------------------------------ Launch

def log(line):
    """a line in the launcher's console (the server's output): what it did that the page doesn't show"""
    print('SF3PC launcher: ' + line, flush=True)


def program_switches(exe=None):
    """{name: {name, default, fixed, class}}: the switches the program itself lists (sf3pc64.exe --list-switches, JSON), read
    once per program file; None when it can't list them (a program older than the flag: the launcher then goes by
    SF3SYNC_ROOT's options.h, and says so in its console)"""
    exe = exe or program()
    try: sig = (os.path.abspath(exe), os.path.getmtime(exe), os.path.getsize(exe))
    except (OSError, TypeError): return None
    if L.get('lsig') == sig: return L['lsw']
    out = None
    try:
        r = subprocess.run([exe, '--list-switches'], capture_output=True, timeout=60, cwd=os.path.dirname(exe),
                           creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        if r.returncode == 0:
            d = json.loads(r.stdout.decode('utf-8', 'replace'))
            if isinstance(d, dict) and d.get('format') == 'sf3pc-switches':
                out = {x['name']: x for x in d['switches'] if isinstance(x, dict) and isinstance(x.get('name'), str)}
    except (OSError, ValueError, KeyError, TypeError, subprocess.TimeoutExpired):
        out = None
    if out is None: log(t('launcher.log.no_switch_list', program=exe))
    L['lsig'], L['lsw'] = sig, out
    return out


def option_defaults():
    """each switch's value when nothing sets it, the value a switch the profile turns off goes back to: the program's own
    (--list-switches), else options.h's (#ifndef OPT_X / #define OPT_X V)"""
    ps = program_switches()
    if ps: return {n: int(x.get('default') or 0) for n, x in ps.items()}
    out = {}
    try: txt = open(os.path.join(L['root'], 'decomp', 'include', 'options.h'), encoding='utf-8', errors='replace').read()
    except OSError: return out
    for name, v in re.findall(r'#ifndef\s+OPT_(\w+)[^\n]*\n(?:\s*(?:/?\*|//)[^\n]*\n)*\s*#define\s+OPT_\1\s+(\S+)', txt):
        try: out[name] = int(v, 0)
        except ValueError: out[name] = 0
    return out


def known_switches():
    """the switch names the program knows: its own list (--list-switches); for an older program options.h's and the builder
    defines it has as switches (banks.PC_BUILDER_SWITCHES). None when neither can say. A name it doesn't know stops its
    start (switches.cpp)"""
    import banks
    ps = program_switches()
    if ps: return set(ps)
    d = option_defaults()
    return (set(d) | set(banks.PC_BUILDER_SWITCHES)) if d else None


def program_fixed():
    """the switches the program keeps at one value (compile-time in its build: --list-switches' fixed), with that value"""
    ps = program_switches() or {}
    return {n: int(x.get('default') or 0) for n, x in ps.items() if x.get('fixed')}


def base_switches():
    """the switches of the install's banks template as setup planned it (its defaults, the films' original forms): with the
    install's own list they tell its layout's switches (the recipe's: SCENARIO_BANKS, CAMPAIGN_SELECT ...) from the template's.
    Kept per catalog and install record: the plan takes seconds, and the New game warning (new_game_issue) asks on every plan"""
    bt = banks_template()
    if not bt: return set()
    cat = B['server'].get_catalog()
    key = (bt, L.get('rsig'))
    with LOCK:
        got = L.get('base')
        if got and got[0] is cat and got[1] == key: return got[2]
    tm = cat.items.get(bt) or {}
    pb = plan({'template': bt, 'enabled': list(dict.fromkeys(tm.get('defaults') or [])), 'disabled': []}, since_launch=False)
    out = {x.split('=')[0] for x in pb.get('switches') or []}
    with LOCK: L['base'] = (cat, key, out)
    return out


def launch_switches(p):
    """(on, off, layout, fixed, unknown): the profile's switches the program takes; the install's switches this profile
    doesn't have (back to their default: the program's, else options.h's); the install's layout switches (kept as the
    install has them); the plan's switches left out because the program keeps them fixed (banks.PC_FIXED, banks.SATURN_ONLY,
    banks.PC_LEFT_OUT, and the ones its own list says are fixed at another value), and those it doesn't know (a build step's:
    catalog.BUILD_STEP_SWITCHES, which no C reads; the names are the program's own list, --list-switches)"""
    import banks
    fixed_names = banks.PC_FIXED | banks.SATURN_ONLY | banks.PC_LEFT_OUT
    known = known_switches()
    pfix = program_fixed()
    name = lambda x: x.split('=')[0]
    value = lambda x: int(x.split('=', 1)[1], 0) if '=' in x else 1
    want = list(p.get('switches') or [])
    fixed = [x for x in want if name(x) in fixed_names or (name(x) in pfix and value(x) != pfix[name(x)])]
    unknown = [x for x in want if known is not None and name(x) not in known and x not in fixed]
    on = [x for x in want if x not in fixed and x not in unknown]
    inst = install_switches()
    base = base_switches()
    layout = [x for x in inst if name(x) not in base]
    names_on = {name(x) for x in on}
    dflt = option_defaults()
    off = [f'{n}={dflt.get(n, 0)}' for n in dict.fromkeys(name(x) for x in inst)
           if n not in names_on and n in base and n not in fixed_names and n not in pfix and (known is None or n in known)]
    return on, off, layout, fixed, unknown


def write_switches(prof, p, on, off, layout, fixed, unknown):
    path = os.path.join(L['data'], 'launch', prof['id'] + '.txt')
    src = t('launcher.file.names_program') if program_switches() else t('launcher.file.names_options_h')
    lines = [f'# SF3PC launcher: profile "{prof.get("name")}", template {p.get("template")}, {time.strftime("%Y-%m-%d %H:%M:%S")}',
             "# the program sets the install's own switches first (its layout.txt OPTS file), then this file (--opts, or",
             "# sf3pc.ini's [run] opts when the program is started directly)",
             f'# the switch names checked against: {src}',
             f'# kept as the install has them (its layout): {", ".join(layout) or "none"}',
             f'# left out (the program keeps them fixed): {", ".join(fixed) or "none"}',
             f'# left out (the program does not know them: a build step\'s, setup\'s to make): {", ".join(unknown) or "none"}',
             '# on: the plan\'s switches'] + on + ["# off: the install's switches this profile doesn't have (their default)"] + off
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', encoding='utf-8', newline='\n') as f: f.write('\n'.join(lines) + '\n')
    return path


# ------------------------------------------------------------------ the last launch (the owner's L7 (a))

def switch_map(lines):
    """{name: value} of switches in the preset format (NAME, NAME=V; # comments), a later line winning, as switches.cpp reads them"""
    out = {}
    for x in lines:
        x = x.split('#', 1)[0].strip()
        if not x: continue
        n, eq, v = x.partition('=')
        try: out[n.strip()] = int(v, 0) if eq else 1
        except ValueError: out[n.strip()] = v.strip()
    return out


def ran_with(on, off):
    """{name: value}: the switches the program runs with for a switches file of ON and OFF (launch_switches): the install's own
    first, then the file's (the program then applies switches_imply, the same for both sides of a comparison)"""
    return switch_map(install_switches() + list(on) + list(off))


def last_path(pid):
    return os.path.join(L['data'], 'launch', pid + LAST)


def record_launch(prof, on, off):
    """Launch: the switches the program runs with (ran_with), each with its value, as the profile's last launch
    (DATA/launch/<id>.last.txt, the preset format). The profile's switches file (launch/<id>.txt) is also written at Use and on
    closing, so it can't say what was launched"""
    sw = ran_with(on, off)
    path = last_path(prof['id'])
    lines = [f'# SF3PC launcher: profile "{prof.get("name")}", launched {time.strftime("%Y-%m-%d %H:%M:%S")}',
             "# the switches the program ran with (the install's own, then the profile's file), each with its value"]
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf-8', newline='\n') as f: f.write('\n'.join(lines + [f'{n}={v}' for n, v in sorted(sw.items())]) + '\n')
    os.replace(tmp, path)
    return path


def last_launch(pid):
    """{name: value} of the profile's last launch, or None (never launched from this launcher)"""
    try: return switch_map(open(last_path(pid), encoding='utf-8', errors='replace').read().splitlines())
    except OSError: return None


def forget_launch(pid):
    """a new or deleted profile has no last launch (a file left by an earlier profile of that id is not its)"""
    try: os.remove(last_path(pid))
    except OSError: pass


def new_game_issue(p, cat, prof=None):
    """the owner's L7 (a): one warning in plan P when a switch the program classes New game (--list-switches: it takes full
    effect only from a new game) differs between the plan and the profile's last launch (on or off, or another value), naming
    the mods that set those switches (item_of). Nothing for a profile never launched, for an older program (no classes), or
    when only Live or On load switches differ. Launch doesn't pause on it (`pause: false`, PATCHES' pause.js)"""
    prof = prof or current()
    last = last_launch(prof['id'])
    if last is None: return None
    ng = {n: x for n, x in (program_switches() or {}).items() if x.get('class') == NEW_GAME and not x.get('fixed')}
    if not ng: return None
    on, off = launch_switches(p)[:2]
    now = ran_with(on, off)

    def dflt(n):
        try: return int(ng[n].get('default') or 0)
        except (TypeError, ValueError): return 0
    diff = [(n, last.get(n, dflt(n)), now.get(n, dflt(n))) for n in sorted(ng)]
    diff = [d for d in diff if d[1] != d[2]]
    if not diff: return None
    mods = {}                                    # (name, item) -> its switches that differ
    for n, _was, _is in diff:
        who = item_of(n, p, cat)
        mods.setdefault(((cat.items.get(who) or {}).get('name') or n, who), []).append(n)
    names = sorted(mods, key=lambda k: (k[0], k[1] or ''))
    on_now = set(p.get('on') or [])
    item = next((who for _n, who in names if who in on_now), names[0][1])
    named = ', '.join(t('launcher.msg.new_game_mod', name=n, switches=', '.join(mods[(n, who)])) for n, who in names)
    text = t('launcher.msg.new_game_one', mods=named) if len(names) == 1 else t('launcher.msg.new_game_many', mods=named)
    x = {'level': 'warn', 'item': item, 'pause': False, 'text': text,
         'tech': 'pc: new game switches since the last launch: ' + ', '.join(f'{n} {a} -> {b}' for n, a, b in diff)}
    p['issues'].append(x)
    return x


# ------------------------------------------------------------------ sf3pc.ini: the direct start uses the last profile

def ini_path():
    """the program's settings file: sf3pc.ini beside the program (runtime/app/frontend.cpp; a portable install's own)"""
    exe = program()
    return os.path.join(os.path.dirname(exe), 'sf3pc.ini') if exe else None


def ini_read(path):
    """{section.key: value} as the program reads the file (runtime/app/ini.cpp Ini::load: # starts a comment)"""
    out, sec = {}, ''
    try: lines = open(path, encoding='utf-8', errors='replace').read().splitlines()
    except OSError: return out
    for ln in lines:
        x = ln.split('#', 1)[0].strip()
        if not x: continue
        if x.startswith('['): sec = x[1:].split(']', 1)[0].strip(); continue
        if '=' in x:
            k, v = x.split('=', 1)
            out[sec + '.' + k.strip()] = v.strip()
    return out


def ini_update(path, values):
    """VALUES ({section.key: value}) into the file, every other line kept as it is: the same rules as the program's own
    writer (runtime/app/ini.cpp ini_update), so the in-game settings the program writes and the launcher's keys never lose
    each other: a key's line keeps its comment, a missing key goes at the end of its section, a missing section at the end"""
    try: lines = open(path, encoding='utf-8', errors='replace').read().splitlines()
    except OSError: lines = []
    done, sec_end, sec = set(), {}, ''
    for i, ln in enumerate(lines):
        body = ln.split('#', 1)[0]
        x = body.strip()
        if not x: continue
        if x.startswith('['):
            sec = x[1:].split(']', 1)[0].strip(); sec_end[sec] = i; continue
        sec_end[sec] = i
        if '=' not in body: continue
        k = sec + '.' + body.split('=', 1)[0].strip()
        if k not in values: continue
        head = body[:body.index('=') + 1] + ' ' + values[k]
        if '#' in ln:
            comment = ln[ln.index('#'):]
            head = head.ljust(len(body)) if len(head) + 1 < len(body) else head + '  '
            head += comment
        lines[i] = head
        done.add(k)
    for k, v in values.items():
        if k in done: continue
        s, key = k.split('.', 1)
        if s not in sec_end:
            lines.append(f'[{s}]')
            sec_end[s] = len(lines) - 1
        at = sec_end[s] + 1
        lines.insert(at, f'{key} = {v}')
        for o in sec_end:
            if o != s and sec_end[o] >= at: sec_end[o] += 1
        sec_end[s] = at
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf-8', newline='\n') as f: f.write('\n'.join(lines) + '\n')
    os.replace(tmp, path)


def program_default_saves():
    """the program's own save folder when nothing names one (p0/src/main.cpp saves_default): a portable program's saves/,
    else the per-user folder"""
    exe = program()
    d = os.path.dirname(exe) if exe else L['install']
    return os.path.join(d, 'saves') if os.path.isfile(os.path.join(d, 'portable.txt')) else L['host'].default_saves()


def own_data(prof, p, say=None):
    """the profile's own data (profdata.py) as its plan P needs it: made when it is missing or out of date (SAY: the lines as
    it goes; default the console); a profile that no longer needs it has its folder taken away. -> the folder the program
    opens in place of the install's banks/ (its name in the install), or None (the install's)"""
    import profdata
    say = say or (lambda line: log(line))
    nd = plan_need(p)
    if not nd:
        if profdata.remove(L['install'], prof['id']): say(t('launcher.log.data_removed', folder=profdata.FOLDER + prof['id']))
        return None
    folder = profdata.FOLDER + prof['id']
    if not profdata.current(L['install'], prof['id'], nd, L['root'], L['data']):
        sec, size = profdata.estimate(L['install'], nd)
        say(t('launcher.log.data_making', folder=folder, seconds=sec, size=size_text(size)))
        r = profdata.make(L['install'], prof['id'], nd, L['root'], L['data'], say=lambda *a: say(' '.join(str(x) for x in a).strip()))
        say(t('launcher.log.data_made', folder=folder, files=r['files'], size=size_text(r['bytes']), seconds=r['seconds']))
    return folder


def ini_rel(ini, path):
    """PATH as sf3pc.ini keeps it: relative to the ini's folder when it is inside it (the program reads a relative [run] opts
    so: runtime/app/frontend.cpp frontend_run_opts_ini), so a portable install can be moved; else in full"""
    r = inside(path, os.path.dirname(ini))
    return r if r not in (None, '.') else path


def remember(prof, path, banks=None):
    """the direct start (sf3pc64.exe with no --opts) runs this profile: sf3pc.ini's [run] opts names its switches file
    (relative to the ini's folder when inside it: ini_rel), [run] banks its own data's folder (BANKS, the install's
    banks-<profile>, relative to the install as the program reads it; none: empty, the install's banks/) and [saves] folder
    its saves (empty when that is the program's own default, so the usual folder stays the default; another folder in full:
    the program takes a relative one as the working folder's). Every other line of the file stays. A path the ini can't hold
    (a # starts a comment there) is left out, said in the console"""
    ini = ini_path()
    if not ini: return None
    st = launcher_state()
    if 'usual_saves' not in st:          # (the first write: the ini's own folder until now is the usual one from here on)
        write_state(usual_saves=kept_saves(usual_saves()))
    saves = prof.get('saves') or usual_saves()
    folder = '' if same_path(saves, program_default_saves()) else saves
    # ([run] launcher_saves: the folder the launcher wrote, so a launcher that has lost its own record (DATA/launcher.json)
    # never takes a profile's folder for the player's usual one; the program doesn't read it)
    vals = {'run.opts': ini_rel(ini, path), 'run.banks': banks or '', 'saves.folder': folder, 'run.launcher_saves': folder}
    bad = [k for k, v in vals.items() if '#' in v]
    for k in bad:
        log(t('launcher.log.ini_hash', key=k, path=vals.pop(k)))
    ini_update(ini, vals)
    return ini


def prepare(prof, sel=None):
    """the profile planned and its switches file written: (plan, switches file or None, (on, off, layout, fixed, unknown)).
    SEL: the page's selection; none: the profile's, as the page would make it"""
    if sel is None:
        s, cat = prof.get('selection') or {}, B['server'].get_catalog()
        tpl = s.get('template') if (cat.items.get(s.get('template')) or {}).get('kind') == 'template' else (cat.default_template() or {}).get('id')
        ebt = s.get('enabled_by_template') or {}
        sel = {'template': tpl, 'enabled': list(ebt[tpl] if tpl in ebt else (cat.items.get(tpl) or {}).get('defaults') or []),
               'disabled': list((s.get('disabled_by_template') or {}).get(tpl) or []), 'settings': s.get('settings') or {}}
    p = plan(sel)
    if not p['can_build']: return p, None, None
    parts = launch_switches(p)
    return p, write_switches(prof, p, *parts), parts


def use_profile(pid):
    """PID is the profile in use, and the direct start's (remember): its switches file is written when it can be launched;
    one that can't leaves sf3pc.ini as it was"""
    use(pid)
    prof = get_profile(pid)
    try:
        p, path, _ = prepare(prof)
        if path: remember(prof, path, own_data(prof, p))
    except Exception as e:                # (the profile is in use either way; the console says why the ini wasn't written)
        log(t('launcher.log.ini_not_written', error=str(e)))
    return prof


def launch(body):
    """plans the profile's selection, writes its switches file and sf3pc.ini's direct-start keys, and starts the program as
    the builder's job (its output in the log pane). {ok, job, command} or {ok: false, reasons}"""
    prof = current()
    sel = body.get('selection') if isinstance(body.get('selection'), dict) else None
    exe = program()
    if not exe or not os.path.isfile(exe): return {'ok': False, 'reasons': [t('msg.no_program')]}
    p, path, parts = prepare(prof, sel)
    if not path: return {'ok': False, 'reasons': p['reasons']}
    on, off = parts[0], parts[1]
    import profdata
    nd = plan_need(p)
    banks = profdata.FOLDER + prof['id'] if nd else None
    # (the install folder is named even to a portable install's own program, which would take its own folder without it:
    # an SF3PC_INSTALL_POINTER in the environment would win over that; main.cpp install_from_pointer. A profile with its own
    # data: that folder, whose layout names the install's files beside its own)
    args = [exe, os.path.join(L['install'], banks) if banks else L['install'], '--opts', path]
    saves = prof.get('saves') or usual_saves()
    if os.path.normcase(os.path.abspath(saves)) != os.path.normcase(os.path.abspath(usual_saves())): args += ['--saves', saves]
    args += [x for x in os.environ.get(TEST_ARGS, '').split() if x]
    cwd = os.path.dirname(exe)                     # (as setup's shortcut starts it: the program's folder)
    names = t('launcher.log.names_program') if program_switches() else t('launcher.log.names_options_h')

    def run(job):
        own_data(prof, p, say=lambda line: job.say(line, 'out'))       # (the profile's own data first, when it needs it)
        remember(prof, path, banks)
        job.say(t('launcher.log.starting', name=prof.get('name'), on=len(on), off=len(off)))
        job.say(names)
        job.say(' '.join(f'"{a}"' if ' ' in a else a for a in args), 'out')
        job.result = {'profile': prof['id'], 'switches': path, 'folder': saves}     # (folder: the log's Show button opens it)
        record_launch(prof, on, off)               # (the profile's last launch: the New game warning compares with it)
        rc = job.run(args, cwd=cwd)
        if rc: raise B['jobs'].Failed(t('launcher.log.ended_with', rc=rc))
        job.say(t('launcher.log.ended'), 'ok')
    job = B['server'].RUNNER.start(t('launcher.log.title', name=prof.get('name')), run)
    if job is None: return {'ok': False, 'reasons': [t('launcher.msg.running')]}
    return {'ok': True, 'job': job.snapshot(), 'command': args, 'switches': path}


# ------------------------------------------------------------------ the page's calls

def wording():
    """the builder's words, with the PC's for the builder keys the installer's file overrides (launcher.over.<key>), and the
    launcher's own (launcher.*)"""
    return dict(B['wording'].load())        # (pc_wording: the builder's, with the PC's overrides and the launcher's keys)


def overridden_keys():
    return sorted(k[len(OVER_PREFIX):] for k in L['host'].wording() if k.startswith(OVER_PREFIX))


def state():
    srv = B['server']
    s = settings()
    p = current()
    cat = srv.get_catalog().public()
    # the target the PC plans for (the plan's PC_TARGET) is named as the PC: the confirmation's "Runs on", the Review's "Limits"
    cat['targets'] = dict(cat['targets'], **{PC_TARGET: dict(cat['targets'][PC_TARGET], name=t('launcher.pc.target_name'),
                                                               text=t('launcher.pc.target_text'))})
    return {'version': B['app_paths'].VERSION, 'from_repo': bool(B['app_paths'].REPO), 'catalog': cat,
            'settings': s, 'defaults': {'discs': {}, 'patch_folder': ''}, 'data_dir': L['data'], 'user_mods': B['app_paths'].USER_MODS,
            'recipes': [], 'art': srv.art_names(), 'job': srv.RUNNER.snapshot(),
            'pc': {'install': L['install'], 'profile': p, 'profiles': profiles(), 'program': program(), 'portable': portable(),
                   'usual_saves': usual_saves(), 'installed': installed(), 'banks_template': banks_template(),
                   'overrides': list(OVERRIDES), 'overridden_wording': overridden_keys()}}


# the builder's calls that make or test Saturn images (the Build, Test-play, Discs, Patch, Settings tabs): not the launcher's
SATURN_ONLY_CALLS = {'/api/play': 'play', '/api/bootcheck': 'bootcheck', '/api/builds': 'builds',
                     '/api/emulator': 'emulator', '/api/emulator/detect': 'emulator', '/api/scenes': 'scenes',
                     '/api/tools': 'tools', '/api/launch': 'tools'}
# the builder's calls that change the discs or the translation folder: on PC they are the install's (setup changes them)
SETUP_CALLS = ('/api/disc', '/api/scan', '/api/patchfolder')
GET_API = ('/api/state', '/api/wording', '/api/discs', '/api/job', '/api/ping', '/api/pc/profiles',
           '/api/builds', '/api/emulator', '/api/scenes', '/api/tools')
NO_AUTH = ('/api/wording',)


def rename_table(selection):
    """the builder's Rename characters window's data for the page's SELECTION (renames.table: the limits, the characters of the
    scenarios the plan holds with their names now), read from the install's own files (pc_renames); the plan is the PC's"""
    return B['renames'].table(plan(selection or {}), None)


def api(path, body, query):
    if path == '/api/rename': return rename_table(body.get('selection'))     # (L5 (a), phase 4: the names are the profile's)
    if path == '/api/pc/setup': return open_setup()
    if path in SATURN_ONLY_CALLS:
        raise RuntimeError(t('launcher.msg.saturn_only_call', what=t('launcher.call.' + SATURN_ONLY_CALLS[path])))
    if path in SETUP_CALLS: raise RuntimeError(t('launcher.msg.discs_are_setup'))
    if path == '/api/wording': return wording()
    if path == '/api/ping': return {}
    if path == '/api/state': return state()
    if path == '/api/discs': return {'discs': disc_report(), 'patch': patch_report()}
    if path == '/api/plan': return plan(body.get('selection') or {})
    if path == '/api/settings': return save_settings(body)
    if path == '/api/job':
        return B['server'].RUNNER.snapshot(int(query.get('since', ['0'])[0])) or {'status': 'none'}
    if path == '/api/job/cancel':
        j = B['server'].RUNNER.job
        if j: j.cancel()
        return {'ok': True}
    if path == '/api/pick':
        paths = L['host'].pick(body.get('kind', 'folder'), body.get('start', ''), body.get('title', ''))
        return {'path': paths[0] if paths else ''}
    if path == '/api/reveal':
        p = L['host'].absdir(body.get('path') or '')
        folder = p if os.path.isdir(p) else os.path.dirname(p)
        if not os.path.isdir(folder): return {'ok': False, 'message': t('launcher.msg.folder_not_there')}
        if os.name == 'nt': os.startfile(folder)
        return {'ok': True}
    if path == '/api/pc/profiles': return {'profiles': profiles(), 'current': current()['id']}
    if path == '/api/pc/profile': return profile_api(body)
    if path in ('/api/build', '/api/pc/launch'): return launch(body)      # (the builder's Build button: Launch)
    if path == '/api/quit':
        if B['server'].RUNNER.busy(): raise RuntimeError(t('launcher.msg.running'))
        closing()
        threading.Timer(0.3, L['server'].shutdown).start()
        return {}
    raise KeyError(path)


def static_file(p):
    """(the file, its type) for a GET outside /api: / (the launcher's page), /launcher/... (its own files), /static/... (the
    builder's tree, or an override), /art/... (the data folder's art, as the builder serves it); None when there is none"""
    host = L['host']
    if p.startswith('/launcher/'):
        rel = p[len('/launcher/'):]
        f = host.safe_join(STATIC, rel) if not rel.startswith('overrides/') else None
    elif p.startswith('/static/'):
        rel = p[len('/static/'):]
        if rel in OVERRIDES: f = host.safe_join(OVER_DIR, rel)
        elif rel.startswith(BUILDER_DIRS): f = host.safe_join(os.path.join(L['root'], 'tools', 'builder', 'static'), rel)
        else: f = None
        if f and rel in PATCHES and rel not in OVERRIDES and os.path.isfile(f):
            return f, 'text/javascript', rel
    elif p.startswith('/art/'):
        n = p[len('/art/'):]
        f = os.path.join(B['app_paths'].DATA_DIR, 'art', n) if n in B['server'].art_names() else None
    else:
        return None
    if not f or not os.path.isfile(f): return None
    ct = {'.css': 'text/css', '.js': 'text/javascript', '.svg': 'image/svg+xml', '.html': 'text/html', '.webp': 'image/webp',
          '.png': 'image/png', '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg'}.get(os.path.splitext(f)[1].lower(), 'application/octet-stream')
    return f, ct


def patched(text, rel):
    """the builder's file REL's TEXT with the launcher's replacements (PATCHES); ValueError naming the first that no longer
    matches (each must match once)"""
    for old, new in PATCHES.get(rel, ()):
        if text.count(old) != 1:
            raise ValueError(t('launcher.msg.patch_stale', file=rel, text=old.strip().splitlines()[0][:60]))
        text = text.replace(old, new)
    return text


def static_body(f):
    """the bytes static_file's answer F serves: the file, or the builder's file with its replacements (F's third part)"""
    data = open(f[0], 'rb').read()
    if len(f) < 3: return data
    try:
        return patched(data.decode('utf-8'), f[2]).encode('utf-8')
    except ValueError as ex:
        log(str(ex))
        raise


def open_setup():
    """L3: setup's own window for this install (server.py --setup --install INSTALL, this server's Python and SF3SYNC_ROOT), in
    its own process; the launcher stays open. Not while the game runs (setup may change what it reads)"""
    if B['server'].RUNNER.busy(): raise RuntimeError(t('launcher.msg.running'))
    cfg = getattr(L['host'], 'CFG', {}) or {}
    args = [sys.executable, '-I', '-B', os.path.join(HERE, 'server.py'), '--setup', '--install', L['install'], '--export', L['root']]
    if cfg.get('program'): args += ['--program', cfg['program']]
    if cfg.get('pointer'): args += ['--pointer', cfg['pointer']]
    if cfg.get('no_open'): args.append('--no-open')        # (a launcher with no window: tests; setup's server then has none either)
    p = subprocess.Popen(args, cwd=os.path.dirname(HERE))
    # Q-K (b): one window at a time (setup may make the banks the launcher reads again): the launcher closes, its page with it
    closing()
    if L.get('server'): threading.Timer(1.0, L['server'].shutdown).start()
    return {'started': args, 'pid': p.pid}


def closing():
    """the launcher closes (its page's Quit, its window gone, setup opened): sf3pc.ini's direct start is the profile in use as
    it is now (Q-A (c): a player who changed mods and closed without launching starts those). Once"""
    if L.get('closed'): return
    L['closed'] = True
    try:
        if L.get('host') and launcher_state().get('profile'): use_profile(current()['id'])
    except Exception as e:                    # (the launcher is closing either way)
        log(t('launcher.log.ini_not_written', error=str(e)))


def init(host, install, data=None, root=None):
    L.update(host=host, install=os.path.abspath(install), root=os.path.abspath(root or os.environ['SF3SYNC_ROOT']),
             token=secrets.token_hex(16))
    L['data'] = os.path.abspath(data) if data else os.path.join(L['install'], 'launcher')
    if not os.path.isfile(os.path.join(L['install'], 'sf3pc_install.json')):
        raise SystemExit(t('launcher.msg.not_an_install', folder=L['install']))
    load_builder(L['root'], L['data'])
    # a moved portable install: an earlier launcher's records with full paths into the old place name the install's own
    # files again (pmove), before anything reads them
    heal_records()
    # Q-F (b): the usual saves folder is recorded at the launcher's first start (before it writes sf3pc.ini), so it is the
    # player's own in every case, also for one who edits the ini by hand later
    if 'usual_saves' not in launcher_state(): write_state(usual_saves=kept_saves(usual_saves()))
    # a profile's own data whose profile this launcher no longer has (deleted by hand): taken away. Only this DATA folder's
    # (another --data on the same install keeps its own; the stamp names it relative to the install, or in full)
    import profdata
    for pid, st in profdata.folders(L['install']).items():
        d = st.get('data')
        if isinstance(d, str) and d and same_path(found(d), L['data']) and not get_profile(pid):
            profdata.remove(L['install'], pid)
            log(t('launcher.log.data_removed', folder=profdata.FOLDER + pid))
    return L
