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

(pcapp, phase 1, 10 Dec 2026: everything above but the page is in tools/installer/pcapp/core.py, which the one app's pcapp
runs too; this file keeps the page: PATCHES, OVERRIDES, the served files, its calls, Change in setup, and loads the builder.)
"""
import os, re, sys, json, time, hashlib, secrets, threading, subprocess, importlib.util

HERE = os.path.dirname(os.path.abspath(__file__))
if os.path.dirname(HERE) not in sys.path: sys.path.insert(0, os.path.dirname(HERE))
# the launcher's logic (the install, profiles, the plan's PC layer, the switches, sf3pc.ini, Launch) is pcapp's core
# (pcapp, phase 1: moved there so the one app runs the same code); this file keeps the launcher's page and its calls
from pcapp import core
from pcapp.core import *                # (L, B, t, plan, launch, profiles ... as before: the server and the tests read them here)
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
    # the builder's renderer draws only the Saturn's four (main memory, cartridge, save, disc), so it gets one loop more.
    # (11 Dec 2026, pin 4: the anchor is the one line both builders have: SF3 Decomp e4fe134d draws the PC's limits itself, but
    # only while the page's platform is the PC, which this page never sets, and changed the lines after it)
    'js/build/bars.js': [
        ("    clear(root, cells);\n",
         "    // (the SF3PC launcher, served with this loop: the PC's own limits, the ones the Saturn's cells above don't draw)\n"
         "    for (const l of plan.limits || []) {\n"
         "      if (['ram', 'cart', 'save', 'save_where', 'disc', 'files'].includes(l.id)) continue;\n"
         "      const num = typeof l.value === 'number' && typeof l.max === 'number' && l.max > 0;\n"
         "      cells.push(cell(l.label, [num ? { cap: t('ui.bars.used'), val: `${est(l)}${fmtNum(l.value)} / ${fmtNum(l.max)}`, bar: bar(l.value, l.max, l.label) }\n"
         "        : { cap: l.text !== undefined ? l.text : t('ui.summary.not_known_yet'), val: '' }],\n"
         "        [l.note || '', `limits.${l.id}: ${num ? `${l.value} of ${l.max}` : (l.text || '')}`], num ? worst(l.value / l.max) : 'fine'));\n"
         "    }\n"
         "    clear(root, cells);\n"),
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
        # h() skips a null child. Since SF3 Decomp 03a7b964 (R7, the owner's AC1 A) the builder picks the sentence by the PC
        # install's state; the launcher always runs on an install, so its own sentence stays)
        ("(t(isPC() && !store.pcInstalled() ? 'ui.link.discs_not_installed' : 'ui.link.the_builder_reads_the_game_from') + ' '),",
         "t('launcher.link.discs_are_setup'),"),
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
    # (L7 (a): the warning about New game switches changed since the profile's last launch, new_game_issue's `pause: false`, is
    # the Mods page's, never Launch's pause. Since R7 the builder's own pause.js leaves out a warning with pause false (SF3 Decomp
    # 53a58198), so the one app, which serves the builder's file as it is, has it too; this table's replacement of it is gone)
}
# what of the builder's static tree is served (its stylesheet, icon and modules; nothing else of SF3SYNC_ROOT)
BUILDER_DIRS = ('js/', 'css/', 'img/')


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
    B.update(server=srv, catalog=catalog, recipes=recipes, discs=discs, wording=wording, app_paths=app_paths, jobs=jobs, renames=renames,
             get_catalog=srv.get_catalog, RUNNER=srv.RUNNER, Failed=jobs.Failed)
    return B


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


def init(host, install, data=None, root=None):
    L.update(host=host, token=secrets.token_hex(16))
    set_install(install, data, root or os.environ['SF3SYNC_ROOT'])
    if not os.path.isfile(os.path.join(L['install'], 'sf3pc_install.json')):
        raise SystemExit(t('launcher.msg.not_an_install', folder=L['install']))
    load_builder(L['root'], L['data'])
    start_install()
    return L
