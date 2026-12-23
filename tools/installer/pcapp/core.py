"""The launcher's logic, without its page (pcapp, phase 1: moved here from gui/launcher.py, whose docstring and docs/INSTALL.md
"The launcher" describe it): an install's record and its paths (a portable install moves), the profiles, the builder's
settings with the profile's in them, the plan's PC layer (pc_layer), the switches a profile launches with, the last launch
and the New game warning, sf3pc.ini (the direct start) and Launch.

Two callers share it, one at a time in a process:
- the launcher (gui/launcher.py): its process is the PC's alone, so the builder's wording and Rename characters' readers are
  replaced for the whole process (pc_wording, pc_renames);
- pcapp (pcapp/app.py), in the builder's own server, which also serves the Saturn: there those replacements apply only inside
  pc_scope() (a thread's PC calls: the plan hook, the names hook, Launch), so the Saturn's plans and names are the builder's.

State: L (the install, its data folder, SF3SYNC_ROOT, caches) and B (the builder's modules and functions: catalog, recipes,
discs, wording, app_paths, renames, get_catalog, RUNNER, Failed). The caller fills B and calls set_install.
"""
import os, re, sys, json, time, shutil, filecmp, hashlib, threading, subprocess, contextlib
from . import words
from .setup_core import shared          # (the installer's shared.py: setup_core puts the installer's folder on the path)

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
# (r2pc O1, 11 Dec 2026) Launch's program brings its window to the front when it first shows (runtime/app/frontend.cpp
# window_to_front): this process starts it after a click that went to the app's page, so Windows' foreground lock would
# leave it behind the page. An environment variable, not an option: a portable install's own older program ignores it
FRONT = 'SF3PC_FRONT'
NEW_GAME = 'New game'              # --list-switches' class of a switch that takes full effect only from a new game
LAST = '.last.txt'                 # DATA/launch/<profile>.last.txt: the switches the profile's last launch ran with

L = {}                              # install, data, root, host (program, default_saves, absdir), caches; the launcher's token
# the builder's: modules catalog, recipes, discs, wording, app_paths, renames (the launcher's also server, jobs); functions
# get_catalog, RUNNER (its jobs.Runner), Failed (jobs.Failed)
B = {}
LOCK = threading.RLock()


# ------------------------------------------------------------------ the callers' set-up

SCOPE = threading.local()           # SCOPE.on: this thread's calls are the PC's (pcapp: the builder's own server serves both)


@contextlib.contextmanager
def pc_scope(on=True):
    """this thread's calls into the builder's Python are the PC's (ON) or the Saturn's (not ON) while the block runs"""
    was = getattr(SCOPE, 'on', False)
    SCOPE.on = on
    try: yield
    finally: SCOPE.on = was


def in_scope(scoped):
    """the PC's replacements apply: always for the launcher (SCOPED false), inside pc_scope for pcapp"""
    return not scoped or getattr(SCOPE, 'on', False)


def get_catalog():
    """the builder's catalog (read again when a manifest or its wording changes), loaded outside pc_scope: its item texts are
    the builder's own, so a catalog the PC's call loads is the Saturn's too"""
    with pc_scope(False):
        return B['get_catalog']()


def include_planned():
    """the plan's include_planned: the launcher's True (setup builds an install's banks with --force, so its planned items are
    in the install); pcapp's follows the page's Developer Template box (D5, the owner's U1: planned items can't be ticked)"""
    if L.get('planned') == 'developer': return bool(B['app_paths'].load_settings().get('show_developer'))
    return True


def first_selection():
    """the selection the first profile of an install is made from: the caller's (pcapp: the PC's choices before the install,
    D4), else the builder's saved one"""
    f = L.get('first_selection')
    sel = f() if f else None
    return sel if isinstance(sel, dict) else (B['app_paths'].load_settings().get('selection') or {})


# the per-install caches (set_install clears them: pcapp opens another install in the same process)
PER_INSTALL = ('rsig', 'rec', 'old', 'base', 'room_key', 'room', 'closed')


def set_install(install, data=None, root=None):
    """INSTALL (its sf3pc_install.json) is the one the calls below read; its data folder DATA (profiles, launcher.json,
    launch/) defaults to INSTALL/launcher. None: no install (pcapp before the first install)"""
    with LOCK:
        for k in PER_INSTALL: L.pop(k, None)
        if root: L['root'] = os.path.abspath(root)
        L['install'] = os.path.abspath(install) if install else None
        L['data'] = os.path.abspath(data) if data else (os.path.join(L['install'], 'launcher') if install else None)
    return L


def start_install():
    """the install's records at the start (the launcher's start; pcapp's attach, open-install, a finished install)"""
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


def pc_renames(rmod, scoped=False):
    """the builder's Rename characters (renames.py) reading the install's own files in this process (SCOPED: inside pc_scope
    only), never a disc image (phase 4, L5 (a)): its two readers are replaced, info (the font, the 60 names and the limits:
    rename_names.Info of the room text the install's program loads, profdata.room_text) and casts (each scenario's force: the
    builder's cast.Tables on the install's scenario folder). The builder's window table (renames.table), the plan's check of
    the names (renames.problems, which catalog.plan calls) and the scenarios a plan holds then run as they are. The builder's
    files are never written"""
    memo = {}
    own_info = getattr(rmod.info, 'builder_reader', rmod.info)
    own_casts = getattr(rmod.casts, 'builder_reader', rmod.casts)

    def info(discs=None):
        if not in_scope(scoped): return own_info(discs)
        import profdata
        if not L.get('install'): return None, 'msg.rename.no_disc'           # (pcapp before the first install)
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
        if not in_scope(scoped): return own_casts(discs, scenarios)
        if not L.get('install'): return {}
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
    info.builder_reader, casts.builder_reader = own_info, own_casts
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


def pc_wording(wmod, scoped=False):
    """the builder's words with the PC's in place of the ones untrue on the PC (the installer's launcher.over.<builder key>
    rows) and the launcher's own keys (launcher.*), in this process only (SCOPED: inside pc_scope only): its Python's texts
    (the catalog's item summaries, the plan's messages) and the page's (/api/wording) are then the same. The builder's files
    are never written; its own load() still reads them (and is read again when they change)"""
    orig = wmod.load
    if getattr(orig, 'builder_load', None): orig = orig.builder_load        # (attached again: the builder's own, once)
    cache = {}

    def load():
        bm = orig()
        if not in_scope(scoped): return bm
        hm = words.wording()
        if cache.get('key') != (id(bm), id(hm)):
            m = dict(bm)
            for k, v in hm.items():
                if k.startswith(OVER_PREFIX): m[k[len(OVER_PREFIX):]] = v
                elif k.startswith('launcher.'): m[k] = v
            cache.update(key=(id(bm), id(hm)), map=m)
        return cache['map']
    load.builder_load = orig
    wmod.load = load
    return load


def t(key, **kw):
    return words.t(key, **kw)


# ------------------------------------------------------------------ the install

def record():
    """the install record (sf3pc_install.json), read again when it changes"""
    if not L.get('install'): return {}
    p = os.path.join(L['install'], 'sf3pc_install.json')
    try: sig = (os.path.getmtime(p), os.path.getsize(p))
    except OSError: return {}
    if L.get('rsig') != sig:
        # (23 Dec 2026) read whole, then parsed (shared.read_json): an install's save meets the record open only while it is read.
        # A read that fails is not remembered as the record's: the next call reads it again (before, {} stood until the file changed)
        try: L['rec'], L['rsig'] = shared.read_json(p), sig
        except (OSError, ValueError): return {}
    return L['rec']


def installed():
    """the scenarios this install runs: S3 (its own folder), S1 and S2 (their banks)"""
    return [s for s, v in (record().get('scenarios') or {}).items() if str((v or {}).get('state', '')).startswith('runs')]


def banks_template():
    return (record().get('banks') or {}).get('template')


def portable():
    return record().get('kind', 'portable') != 'per-user'


def run_folder():
    """the folder the program opens: the install's banks/ when the banks step made one, else its S3/ (None: no install)"""
    if not L.get('install'): return None
    b = os.path.join(L['install'], 'banks')
    return b if os.path.isfile(os.path.join(b, 'layout.txt')) else os.path.join(L['install'], 'S3')


def install_switches():
    """the switches the program sets from the install before the command line's: the run folder's layout.txt OPTS file
    (switches.cpp's preset format). [] when there is none (an S3 install of a disc: options.h's defaults)"""
    d = run_folder()
    if not d: return []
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
    shared.replace_retry(tmp, path)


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
            sel = first_selection()
            named = L.get('first_name')          # (CF2: the name given on the Config page before the install)
            name = (named() if named else None) or t('launcher.profile.default_name')
            p = save_profile(dict(id=new_id(name), name=name, saves=usual_saves(), selection=sel))
            forget_launch(p['id'])
        use(p['id'])
        return p


def launcher_state():
    """DATA/launcher.json: {format, profile: the last profile used, usual_saves: the usual saves folder, once the launcher
    has written sf3pc.ini}"""
    try: st = shared.read_json(os.path.join(L['data'], 'launcher.json'))
    except (OSError, ValueError): st = {}
    return st if isinstance(st, dict) else {}


def write_state(**kw):
    write_json(os.path.join(L['data'], 'launcher.json'), dict(launcher_state(), format=1, **kw))


def use(pid):
    write_state(profile=pid)


# the Config page's part of a selection, in a saved one and in its file alike (the page's store.js _adopt, importSelection)
CONFIG_KEYS = {'config_values': dict, 'config_preset': str, 'config_custom': dict}


def share(p):
    """a profile as a file to share: the builder's selection file (its Export Selection: format sf3sync-selection, which
    the builder's Import Selection reads too) with the profile's name; never the saves folder (this machine's)"""
    sel = p.get('selection') or {}
    tpl = sel.get('template')
    by = lambda k: (sel.get(k) or {}).get(tpl)
    return {'format': 'sf3sync-selection', 'version': 1, 'template': tpl, 'enabled': list(by('enabled_by_template') or []),
            'disabled': list(by('disabled_by_template') or []), 'settings': sel.get('settings') or {},
            'target': by('target_by_template'), 'save_target': by('save_target_by_template'), 'profile': {'name': p.get('name')},
            **{k: sel[k] for k in CONFIG_KEYS if sel.get(k)}}


def unshare(obj):
    """a shared file (the builder's selection file, with or without a profile name) as the builder keeps a selection"""
    if not isinstance(obj, dict) or obj.get('format') != 'sf3sync-selection' or not isinstance(obj.get('enabled'), list):
        raise RuntimeError(t('launcher.msg.not_a_profile_file'))
    tpl = obj.get('template')
    return {**{k: obj[k] for k, kind in CONFIG_KEYS.items() if obj.get(k) and isinstance(obj[k], kind)},
            'template': tpl, 'enabled_by_template': {tpl: [x for x in obj['enabled'] if isinstance(x, str)]},
            'defaults_seen_by_template': {tpl: list((get_catalog().items.get(tpl) or {}).get('defaults') or [])},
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


# ------------------------------------------------------------------ the dated copies (CF2, the owner, 12 Dec 2026)

COPIES = 'profile-copies'           # beside profiles/ in the launcher's data folder (before an install: in the app's)
COPY_NAME = re.compile(r'\d{4}-\d\d-\d\d \d\d\.\d\d( \(\d+\))?\.json')


def copy_name(folder):
    """the next dated copy's file name, the time now: one that FOLDER doesn't have (a second in the same minute is numbered)"""
    base, n = time.strftime('%Y-%m-%d %H.%M'), 2
    name = base + '.json'
    while os.path.lexists(os.path.join(folder, name)): name, n = f'{base} ({n}).json', n + 1
    return name


def keep_copy(folder, obj, name=None, profile=None):
    """OBJ (the page's choice as its Export Selection writes it, so Import Selection reads the copy back) kept in FOLDER as
    NAME, the name the player was shown, with the profile's name in it; never over another file -> {name, folder}"""
    if not isinstance(obj, dict) or obj.get('format') != 'sf3sync-selection' or not isinstance(obj.get('enabled'), list):
        raise RuntimeError(t('launcher.msg.not_a_profile_file'))
    data = json.dumps(dict(obj, profile={'name': profile}) if profile else obj, indent=1).encode('utf-8')
    os.makedirs(folder, exist_ok=True)
    if not (isinstance(name, str) and COPY_NAME.fullmatch(name)): name = copy_name(folder)
    while True:
        path = os.path.join(folder, name)
        try: f = open(path, 'xb')
        except FileExistsError:
            name = copy_name(folder)
            continue
        try:
            with f: f.write(data)
        except OSError:
            os.remove(path)              # (a full disk: no half of a copy stays)
            raise
        return {'name': name, 'folder': folder}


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
    cache) or one the PC can't run yet (banks.PC_NOT_YET), and those that change nothing on the PC (PC_NOTHING: the films' disc space)"""
    import banks
    out = {i: t('launcher.msg.saturn_only_item', switches=', '.join(sorted(banks.SATURN_ONLY & set(m.get('switches') or []))))
           for i, m in cat.items.items() if banks.SATURN_ONLY & set(m.get('switches') or [])}
    # (15 Dec 2026) the items whose switch the PC can't run yet (banks.PC_NOT_YET: tables made from the disc at build time;
    # 16 Dec 2026, Combat Models up to 552 Polygons with a reason of its own: the PC keeps 512 polygons a side. Difficulty Config,
    # here from 17 Dec 2026 with its own, is on the PC since 18 Dec 2026: the Escape menu's Difficulty page, DC-PC A)
    own = {'COMBAT_POLYS_552': 'launcher.msg.pc_not_yet_polys'}
    for i, m in cat.items.items():
        ny = sorted(banks.PC_NOT_YET & set(m.get('switches') or []))
        if i in out or not ny: continue
        sw = ', '.join(ny)
        out[i] = t(next((own[x] for x in ny if x in own), 'launcher.msg.pc_not_yet_item'), switches=sw)
    out.update({i: t('launcher.msg.film_space_pc') for i in PC_NOTHING if i in cat.items})
    return out


def plan_env(s=None):
    s = s or settings()
    rc = B['recipes']
    return {'discs': disc_report(), 'patch': patch_report(), 'output_dir': s.get('output_dir'),
            'recipes': {k: (lambda result: []) for k in rc.RECIPES},     # (the recipes' checks are the Saturn build's)
            'layouts': rc.layouts(), 'recipe_discs': rc.recipe_discs(),
            # (the launcher: setup builds an install's banks with the builder's --force, so its planned items are in the
            # install and a profile may have them on; pcapp: the Developer Template box. The plan lists them, as information on
            # PC: pc_layer)
            'include_planned': include_planned()}


def pc_selection(cat, selection):
    """SELECTION as the PC plans it: the Saturn-only items left out (saturn_only_items), each film's form the original
    (pc_settings), the target the PC (PC_TARGET, D7). -> (that selection, {item: why it is left out})"""
    sel = dict(selection or {})
    away = saturn_only_items(cat)
    sel['enabled'] = [i for i in sel.get('enabled') or [] if i not in away]
    sets = {k: dict(v) for k, v in (sel.get('settings') or {}).items() if isinstance(v, dict)}
    for item, vals in pc_settings().items(): sets.setdefault(item, {}).update(vals)
    sel['settings'] = sets
    tpl = cat.items.get(sel.get('template')) or {}
    if PC_TARGET in (tpl.get('targets') or []): sel['target'] = PC_TARGET
    return sel, away


def plan(selection, s=None, since_launch=True, planned=None):
    """the builder's plan of SELECTION for this install (catalog.plan, the install's discs), then the PC layer (SINCE_LAUNCH:
    with the warning about New game switches changed since the profile's last launch; base_switches' own plan has none).
    PLANNED: include_planned as given (base_plan: as setup planned the banks), else include_planned()"""
    cat = get_catalog()
    sel, away = pc_selection(cat, selection)
    env = plan_env(s)
    if planned is not None: env['include_planned'] = planned
    if env['include_planned'] or L.get('planned') != 'developer' or not L.get('install'):
        p = B['catalog'].plan(cat, sel, env)
    else:
        p = plan_held(cat, sel, env)
    return pc_layer(p, cat, away, since_launch)


def plan_held(cat, sel, env):
    """D5 (b), the Developer Template box off (pcapp): the planned items the install's banks hold (install_planned: Core,
    locked and the template's, setup built them) are present, so the plan takes them as Developer on would; the planned mods a
    player ticks by hand are held back (the owner's U1: listed in planned_held, as on the builder's page; the box adds them).
    A planned item the banks don't hold keeps the builder's refusal and its reason"""
    plan_of = B['catalog'].plan
    p0 = plan_of(cat, sel, env)
    locked = set(p0.get('locked') or [])
    hand = [i for i in p0.get('planned') or [] if not cat.items[i].get('core') and i not in locked]   # (an export before U1)
    held = list(dict.fromkeys(list(p0.get('planned_held') or []) + hand))
    sel = dict(sel, enabled=[i for i in sel.get('enabled') or [] if i not in held])
    have = install_planned()
    p = plan_of(cat, sel, dict(env, include_planned=True))
    ours = [i for i in p.get('planned') or [] if i in have]
    if len(ours) != len(p.get('planned') or []):
        p = plan_of(cat, sel, env)              # (one the banks don't hold: the builder's refusal, its reason)
    elif ours:
        tech = [x for x in p.get('issues') or [] if (x.get('tech') or '').startswith('include_planned:')]
        p['issues'] = [x for x in p.get('issues') or [] if x not in tech]
        p['issues'].append({'level': 'info', 'tech': 'pc: planned items in the install: ' + ', '.join(ours),
                            'text': t('pcapp.plan.planned_in_install', list=', '.join(cat.items[i]['name'] for i in ours))})
        p['planned_included'] = False
    p['planned_held'] = held
    p['planned_in_install'] = ours
    return p


def install_planned():
    """the planned items the install's banks hold (D5 (b)): on in setup's plan of its banks template (base_plan: as setup
    made it, the planned items in), and their own switches in the install's list"""
    on = base_plan()[1]
    have = {x.split('=')[0] for x in install_switches()}
    cat = get_catalog()
    return {i for i in on if (cat.items.get(i) or {}).get('status') == 'planned'
            and set(cat.items[i].get('switches') or []) <= have}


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


def base_of(cat, tpl):
    """the template a preset template is made on (the catalog's "preset_of": Enhanced on the Definitive, 10 Dec 2026), else
    TPL itself: a preset uses its base's recipe, discs, targets and limits, and so its install"""
    return (cat.items.get(tpl) or {}).get('preset_of') or tpl


def launch_reasons(p, cat):
    """why the profile can't be launched on this install (the PC's own check): the template's scenario files must be the
    install's (the banks' template on a banks install; Scenario 3's own on an S3 install); a preset template's are its
    base's. A Base profile on a Definitive install and the other way round (ED1, 10 Dec 2026): pcapp's reason says what to do,
    install again for that edition on the Install tab (the launcher's, which has no Install tab, names setup)"""
    if not L.get('install'): return [t('pcapp.msg.no_install')]          # (pcapp before the first install)
    nm = lambda i: (cat.items.get(i) or {}).get('name') or i
    name = nm(p.get('template'))
    tpl = cat.items.get(base_of(cat, p.get('template'))) or {}
    have, bt = set(installed()), banks_template()
    if bt:
        if base_of(cat, p.get('template')) != base_of(cat, bt):
            if L.get('app') == 'pcapp':
                return [t('pcapp.msg.edition_not_installed', name=name, banks=nm(bt), edition=nm(base_of(cat, p.get('template'))))]
            return [t('launcher.msg.template_not_installed', name=name, banks=nm(bt))]
        return []
    need = set(tpl.get('scenarios') or tpl.get('discs') or ['S3'])
    if not need <= have:
        return [t('launcher.msg.needs_scenarios', name=name, slots=', '.join(B['catalog'].SLOT_NAMES[x] for x in sorted(need - have)))]
    return []


def setup_step_switches(catalog):
    """the switches whose files setup's banks step makes: catalog.BUILD_STEP_SWITCHES (a build step's, no C tests them) and,
    from SF3 Decomp 3ef8f4eb (its review rev3 P3, docs/BUILDER_MODS.md), its sibling catalog.BUILD_DATA_SWITCHES (C-tested
    switches whose data a build step makes too: POISON_ELEMENT, ROGAN_JOINS, SPECIALS_RAM, SPECIALS_CART); a switch may be in
    both. An export without one of the two names gives none from it, so earlier pins' exports work as before"""
    return set(getattr(catalog, 'BUILD_STEP_SWITCHES', ())) | set(getattr(catalog, 'BUILD_DATA_SWITCHES', ()))


def build_data_switches():
    """the switches setup's banks step makes files for (both of the catalog's lists: setup_step_switches)"""
    return setup_step_switches(B['catalog'])


def setup_differs(want, inst, steps, item_text):
    """the switches whose files setup makes (STEPS: build_data_switches) that a profile (WANT) has otherwise than the install (INST; both
    {switch: NAME or NAME=VALUE}). The Growth Randomizer's and Rogan's files are the profile's own data (profdata.py), NO_PC_DATA's are
    not on the PC, FILE_ONLY's are there and unused when the profile has them off. ITEM_TEXT: the install has the items' texts in every
    form, and the element icons (banks.item_text_table): Item descriptions and the resistance icons then follow the profile by
    themselves; an install made before it has the texts in its own form only, and the icons only with it"""
    import profdata
    out = []
    for sw in sorted(set(steps) | (set() if item_text else set(profdata.ITEM_TEXT))):
        if sw in profdata.GROWTH or sw in profdata.NO_PC_DATA: continue
        if sw == profdata.ROGAN and want.get(sw): continue
        if sw in profdata.FILE_ONLY and not want.get(sw): continue
        if sw == 'RESISTANCE_ICONS' and inst.get('WEAPON_TEXT'): continue
        if want.get(sw) != inst.get(sw): out.append(sw)
    return out


def item_switches(m):
    """the switches catalog item M can set: its own and its settings' (the setting's 'also' switches too: SPECIALS_RAM /
    SPECIALS_TABLE are Extended specials' step's; rev3 P9)"""
    ss = [v for v in (m.get('setting_switches') or {}).values() if isinstance(v, dict)]
    return (set(m.get('switches') or []) | {v.get('switch') for v in ss}
            | {x.get('switch') for v in ss for x in v.get('also') or [] if isinstance(x, dict)})


def item_of(sw, p, cat):
    """the item that sets switch SW: one the plan has on, else any (its switches or its settings' switches)"""
    return next((i for i in p.get('on') or [] if sw in item_switches(cat.items.get(i) or {})), None) \
        or next((i for i, m in cat.items.items() if sw in item_switches(m)), None)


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
    if nd.get('rogan'):
        who = item_of(profdata.ROGAN, p, cat)
        parts.append(('rogan', who, (cat.items.get(who) or {}).get('name') or profdata.ROGAN))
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
    # row says that in place of "not known yet ... once the data tables have been made". Also when the builder did count:
    # a builder run from a project checkout finds that project's Work folder and counts its latest build's tables, which
    # are not this install's (15 Dec 2026: Work's data/merged/specials.csv gave "2 of 16"); a setup's export has no Work folder
    if 'SPEC_BLOCK_FILE' in ((record().get('banks') or {}).get('ids') or {}):
        for x in p['limits']:
            if x.get('id') == 'specials':
                x.pop('value', None)
                x.pop('max', None)
                x.update(text=t('launcher.plan.specials_in_install'), note=t('launcher.plan.specials_in_install_note'))
    p['hardware'] = None
    p['code_space'] = None
    p['info'] = []
    p['output_name'], p['output_exists'] = None, False      # (the image's name: none on PC)
    p['unavailable'] = dict(p.get('unavailable') or {}, **away)
    inst_here = bool(L.get('install'))          # (pcapp before the first install: the page's discs, nothing to compare with)
    have = set(installed())
    for d in p.get('discs') or [] if inst_here else []:
        d['ok'] = d['slot'] in have
        if not d['ok']: d['why'] = t('launcher.msg.not_installed')
    for x in p['issues']:
        if (x.get('tech') or '').startswith('include_planned:'): x['level'] = 'info'
    # the switches setup's banks step makes files for (setup_step_switches: both catalog lists): a profile that differs from the install
    # there would run without those files; the plan says so (a warning: Launch pauses on it, as the builder's Build does).
    # Phase 3 (profdata.py): the Growth Randomizer's are the profile's own data, which the launcher makes (a warning with its
    # time and room, until it is made)
    want = {x.split('=')[0]: x for x in p.get('switches') or []}
    inst = {x.split('=')[0]: x for x in install_switches()}
    for sw in setup_differs(want, inst, build_data_switches(), bool((record().get('banks') or {}).get('item_text'))) if inst_here else []:
        who = item_of(sw, p, cat)
        p['issues'].append({'level': 'warn', 'item': who, 'tech': f'pc: {sw} profile {want.get(sw) or "off"}, install {inst.get(sw) or "off"}',
                            'text': t('launcher.msg.needs_setup_step', name=(cat.items.get(who) or {}).get('name') or sw,
                                      state=t('launcher.msg.on') if sw in inst else t('launcher.msg.off'))})
    # (12 Dec 2026) the mods whose own lines setup puts into the text banks (banks.TEXT_ALSO): an install made before they were there
    import banks
    for sw in banks.TEXT_ALSO if inst_here else ():
        if want.get(sw) and sw not in ((record().get('banks') or {}).get('text_also') or []) and not inst.get(sw):
            who = item_of(sw, p, cat)
            p['issues'].append({'level': 'warn', 'item': who, 'tech': f'pc: {sw}: its lines are not in this install',
                                'text': t('launcher.msg.needs_setup_step', name=(cat.items.get(who) or {}).get('name') or sw,
                                          state=t('launcher.msg.off'))})
    p['profile_data'] = profile_data(p, cat) if inst_here else None
    if since_launch and inst_here: new_game_issue(p, cat)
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


DISPLAY_RATES_TTL = 30.0           # seconds the displays' refresh rates are kept (a display may be plugged in or set again)


def display_rates(exe=None):
    """[Hz, ...]: the current refresh rate of each display, as the program reads them (sf3pc64.exe --display-rates, JSON; the
    rates its display lock reads, runtime/app/frontend.cpp). None when it can't say (a program older than the flag, no
    display, a rate of 0): the Config tab then offers every frame rate. (The owner's F3 "A)", 3 Dec 2026: the options offer
    only the rates the display can show.) The first ask per program file waits for the program (0.25 s, up to 2 s on a cold
    start); after that the last answer is given at once, and one older than DISPLAY_RATES_TTL is asked again in the
    background"""
    exe = exe or program()
    try: sig = (os.path.abspath(exe), os.path.getmtime(exe), os.path.getsize(exe))
    except (OSError, TypeError): return None
    got = L.get('drates')
    if got and got[0] == sig:
        if time.monotonic() - got[1] >= DISPLAY_RATES_TTL and not L.get('drates_busy'):
            L['drates_busy'] = True
            threading.Thread(target=ask_display_rates, args=(exe, sig), daemon=True).start()
        return got[2]
    return ask_display_rates(exe, sig)


def ask_display_rates(exe, sig):
    """display_rates' ask of the program; the answer kept against the program file SIG"""
    got = L.get('drates')
    out = None
    try:
        r = subprocess.run([exe, '--display-rates'], capture_output=True, timeout=20, cwd=os.path.dirname(exe),
                           creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        if r.returncode == 0:
            d = json.loads(r.stdout.decode('utf-8', 'replace'))
            if isinstance(d, dict) and d.get('format') == 'sf3pc-displays':
                hz = [float(x['hz']) for x in d['displays'] if isinstance(x, dict)]
                out = hz if hz and all(h > 0 for h in hz) else None
    except (OSError, ValueError, KeyError, TypeError, subprocess.TimeoutExpired):
        out = None
    if out is None and not (got and got[0] == sig and got[2] is None): log(t('launcher.log.no_display_rates', program=exe))
    L['drates'] = (sig, time.monotonic(), out)
    L['drates_busy'] = False
    return out


def rates_shown(rates, hz):
    """which of the frame RATES (numbers) a display list HZ can show: a rate is shown when some display refreshes at least that
    often (one Hz below counts: 59.94 Hz shows 60, 119.88 shows 120). The game's own rate, the lowest, is always kept; every
    rate when HZ is None (unknown)"""
    if not hz: return list(rates)
    top = max(hz)
    low = min(rates) if rates else None
    return [r for r in rates if r == low or r <= top + 1]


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
    return base_plan()[0]


def base_plan():
    """(switches, items on) of setup's plan of the install's banks template: its defaults, the planned items in (setup builds
    the banks with the builder's --force, so whatever the Developer Template box says)"""
    bt = banks_template()
    if not bt: return set(), set()
    cat = get_catalog()
    key = (bt, L.get('rsig'))
    with LOCK:
        got = L.get('base')
        if got and got[0] is cat and got[1] == key: return got[2], got[3]
    tm = cat.items.get(bt) or {}
    pb = plan({'template': bt, 'enabled': list(dict.fromkeys(tm.get('defaults') or [])), 'disabled': []}, since_launch=False, planned=True)
    out, on = {x.split('=')[0] for x in pb.get('switches') or []}, set(pb.get('on') or [])
    with LOCK: L['base'] = (cat, key, out, on)
    return out, on


def launch_switches(p):
    """(on, off, layout, fixed, unknown): the profile's switches the program takes; the install's switches this profile
    doesn't have (back to their default: the program's, else options.h's); the install's layout switches (kept as the
    install has them); the plan's switches left out because the program keeps them fixed (banks.PC_FIXED, banks.SATURN_ONLY,
    banks.PC_LEFT_OUT, banks.PC_NOT_YET, and the ones its own list says are fixed at another value), and those it doesn't know (a build step's:
    catalog.BUILD_STEP_SWITCHES, which no C reads; the names are the program's own list, --list-switches)"""
    import banks
    fixed_names = banks.PC_FIXED | banks.SATURN_ONLY | banks.PC_LEFT_OUT | banks.PC_NOT_YET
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
    shared.replace_retry(tmp, path)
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
    when only Live or On load switches differ. Launch doesn't pause on it (`pause: false`: the builder's pause.js leaves it out)"""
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
    shared.replace_retry(tmp, path)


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


# (15 Dec 2026, the lead's audit item 4; the owner's round 3 answer 6, Work/sf3pc/answers_3.md: quick enemy turns "should be
# default on. It shouldn't be active in the Base version") the Base editions' templates: the purist Base of the whole disc and
# Base (Scenario 3). Their profiles run with quick enemy turns off; every other template (Definitive, its standalones, the
# Enhanced preset on it) keeps the program's default, on in play (p0/src/main.cpp)
BASE_EDITIONS = ('base-edition', 'base')


def quick_turns_value(tpl):
    """sf3pc.ini's [run] quick_enemy_turns for a profile of template TPL: '0' in a Base edition, '' (the program's default) else"""
    return '0' if base_of(get_catalog(), tpl) in BASE_EDITIONS else ''


def remember_start(ini, key, want, written, kept, untouched=()):
    """an edition's starting value WANT of sf3pc.ini's KEY ("section.key"), unless the player has set the key by hand: the
    launcher writes it only while it holds what the launcher wrote last (DATA/launcher.json's WRITTEN) or nothing, or, before
    the launcher has ever written the key, a value of UNTOUCHED (the defaults file's own, which every install's sf3pc.ini
    holds until changed). KEPT: the console's word when the player's value stays. ({key: value} to write: none when kept)"""
    st = launcher_state()
    have = ini_read(ini).get(key, '')
    last = st.get(written, '')
    if have not in ('', last) and not (written not in st and have in untouched):
        log(t(kept, value=have))
        return {}
    if want != last or written not in st: write_state(**{written: want})
    return {key: want}


def remember_quick_turns(ini, tpl):
    """[run] quick_enemy_turns of the profile's edition (quick_turns_value) into sf3pc.ini (remember_start;
    DATA/launcher.json quick_written)"""
    return remember_start(ini, 'run.quick_enemy_turns', quick_turns_value(tpl), 'quick_written', 'launcher.log.quick_kept')


# (FR1 A, the owner 15 Dec 2026, DECISIONS.md round 33: "A), provided that Base can be changed with no issue to the 60fps") the
# Base editions start at Frame Rate 30, the Saturn's own drawing; every other edition at the program's default, 60 with the
# enhanced 3D. A starting value only: a rate the player sets (the Config page's Frame Rate row, open in every edition) stays,
# and the program draws 60 the same in every edition
def frame_rate_value(tpl):
    """sf3pc.ini's [video] frame_rate for a profile of template TPL: '30' in a Base edition, '' (the program's default, 60) else"""
    return '30' if base_of(get_catalog(), tpl) in BASE_EDITIONS else ''


def remember_frame_rate(ini, tpl):
    """[video] frame_rate of the profile's edition (frame_rate_value) into sf3pc.ini (remember_start; DATA/launcher.json
    fps_written). The defaults file's 60 (runtime/app/defaults/sf3pc.ini) counts as untouched until the launcher first
    writes the key: an install made before FR1 holds it without the player having chosen it"""
    return remember_start(ini, 'video.frame_rate', frame_rate_value(tpl), 'fps_written', 'launcher.log.fps_kept', ('60',))


# (P1b A, the owner 15 Dec 2026, DECISIONS.md rounds 9 and 33: "B) 99, it doesn't affect game balancing in any way so it's fine";
# P1b "A)", every edition except Base) the most of one item the depot and the deals keep: the Base editions start at the original's 9,
# every other edition at the program's default, 99 (p0/src/main.cpp PC_DEPOT_MOST_PLAY). A starting value: a value the player sets in
# sf3pc.ini by hand stays
def depot_most_value(tpl):
    """sf3pc.ini's [run] depot_most for a profile of template TPL: '9' in a Base edition, '' (the program's default, 99) else"""
    return '9' if base_of(get_catalog(), tpl) in BASE_EDITIONS else ''


def remember_depot_most(ini, tpl):
    """[run] depot_most of the profile's edition (depot_most_value) into sf3pc.ini (remember_start; DATA/launcher.json
    depot_written)"""
    return remember_start(ini, 'run.depot_most', depot_most_value(tpl), 'depot_written', 'launcher.log.depot_kept')


# (IC1 A, the owner 15 Dec 2026, DECISIONS.md round 33) the game window gets the app icon, the same picture as the launcher's, from
# the same files: the setup's art\app-icon.ico (front.py copies the setup's art into the builder's data folder at each start) is
# put beside the program as art\app-icon.ico, which the program sets as its window's icon (runtime/app/frontend.cpp
# window_icon). The owner's art: never in the repository; a setup without art leaves the window with the system's default icon
ICON = ('art', 'app-icon.ico')


def place_icon(ini):
    """the builder's art\app-icon.ico copied beside the program (the folder of INI, sf3pc.ini's) when it is missing there or
    differs. -> the path written, or None (nothing to copy, already there, or not written: said in the console)"""
    try: src = os.path.join(B['app_paths'].DATA_DIR, *ICON)
    except (KeyError, AttributeError): return None
    dst = os.path.join(os.path.dirname(ini), *ICON)
    try:
        if not os.path.isfile(src) or (os.path.isfile(dst) and filecmp.cmp(src, dst, shallow=False)): return None
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        tmp = f'{dst}.{os.getpid()}.tmp'
        shutil.copy2(src, tmp)
        os.replace(tmp, dst)
        return dst
    except OSError as e:
        log(t('launcher.log.icon_not_placed', path=dst, error=str(e)))
        return None


def remember(prof, path, banks=None, template=None):
    """the direct start (sf3pc64.exe with no --opts) runs this profile: sf3pc.ini's [run] opts names its switches file
    (relative to the ini's folder when inside it: ini_rel), [run] banks its own data's folder (BANKS, the install's
    banks-<profile>, relative to the install as the program reads it; none: empty, the install's banks/) and [saves] folder
    its saves (empty when that is the program's own default, so the usual folder stays the default; another folder in full:
    the program takes a relative one as the working folder's). Every other line of the file stays. A path the ini can't hold
    (a # starts a comment there) is left out, said in the console. TEMPLATE (the plan's): [run] quick_enemy_turns of its
    edition (remember_quick_turns), [video] frame_rate (remember_frame_rate, FR1) and [run] depot_most (remember_depot_most, P1b);
    the program reads them in play, so a launch and a direct start alike"""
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
    if template:
        vals.update(remember_quick_turns(ini, template))
        vals.update(remember_frame_rate(ini, template))
        vals.update(remember_depot_most(ini, template))
    ini_update(ini, vals)
    place_icon(ini)
    return ini


def prepare(prof, sel=None):
    """the profile planned and its switches file written: (plan, switches file or None, (on, off, layout, fixed, unknown)).
    SEL: the page's selection; none: the profile's, as the page would make it"""
    if sel is None:
        s, cat = prof.get('selection') or {}, get_catalog()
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
        if path: remember(prof, path, own_data(prof, p), p.get('template'))
    except Exception as e:                # (the profile is in use either way; the console says why the ini wasn't written)
        log(t('launcher.log.ini_not_written', error=str(e)))
    return prof


# (14 Dec 2026, the lead's R5 FAULT 1) the game's words for the header's job chip (the page reads result.chip, SF3Sync
# tools/builder/static/js/main.js jobChip): d7cf8a1's "Game running" texts, now only for the game, not for every PC job
GAME_CHIP = {'running': 'launcher.chip.game_running', 'done': 'launcher.chip.game_closed', 'stopped': 'launcher.chip.game_stopped',
             'failed': 'launcher.chip.game_failed'}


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
        # (folder: the log's Show button opens it; chip: the header's job chip names the game from the start, 14 Dec 2026)
        job.result = {'profile': prof['id'], 'switches': path, 'folder': saves, 'chip': GAME_CHIP}
        own_data(prof, p, say=lambda line: job.say(line, 'out'))       # (the profile's own data first, when it needs it)
        remember(prof, path, banks, p.get('template'))
        job.say(t('launcher.log.starting', name=prof.get('name'), on=len(on), off=len(off)))
        job.say(names)
        job.say(' '.join(f'"{a}"' if ' ' in a else a for a in args), 'out')
        record_launch(prof, on, off)               # (the profile's last launch: the New game warning compares with it)
        rc = job.run(args, cwd=cwd, env={FRONT: '1'})           # (its window in front when it shows: FRONT above)
        if rc: raise B['Failed'](t('launcher.log.ended_with', rc=rc))
        job.say(t('launcher.log.ended'), 'ok')
    job = B['RUNNER'].start(t('launcher.log.title', name=prof.get('name')), run)
    if job is None: return {'ok': False, 'reasons': [t('launcher.msg.running')]}
    return {'ok': True, 'job': job.snapshot(), 'command': args, 'switches': path}


def rename_table(selection):
    """the builder's Rename characters window's data for the page's SELECTION (renames.table: the limits, the characters of the
    scenarios the plan holds with their names now), read from the install's own files (pc_renames); the plan is the PC's"""
    return B['renames'].table(plan(selection or {}), None)


def closing():
    """the launcher closes (its page's Quit, its window gone, setup opened): sf3pc.ini's direct start is the profile in use as
    it is now (Q-A (c): a player who changed mods and closed without launching starts those). Once"""
    if L.get('closed'): return
    L['closed'] = True
    try:
        if L.get('host') and launcher_state().get('profile'): use_profile(current()['id'])
    except Exception as e:                    # (the launcher is closing either way)
        log(t('launcher.log.ini_not_written', error=str(e)))
