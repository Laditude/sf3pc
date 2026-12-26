"""pcapp's attach (CONTRACT.md): the /api/pc/* routes and the builder's hooks, over setup's logic (setup_core), the
launcher's (core), the installer's words (words) and the dialogs (dialogs). One app in one process: the builder's server.

- The install: the one pcapp.json names, else setup's default (installed_folder). None before the first install (D4).
- Long runs (sf3install.py: identify, install, upgrade, verify, saves import; Launch) are jobs on the builder's RUNNER, one at a
  time, followed on its /api/job; an sf3install run's @-lines go into the job's result (setup_core.take_line), its plain
  lines into the log.
- Every call runs in core.pc_scope: the builder's words and Rename readers are the PC's in that thread only (CONTRACT.md 6).
"""
import os, re, sys, json, time, hmac, atexit, _thread, threading, subprocess, importlib, inspect
from . import CONTRACT_VERSION, KNOWN_VERSIONS, Refused, words, dialogs, setup_core, core
from .words import t
from .core import L, B

HERE = os.path.dirname(os.path.abspath(__file__))
STATIC = os.path.join(HERE, 'static')          # the PC panels' files (phase 2), served at /pc/
STATE_FILE = 'pcapp.json'                       # in the builder's data folder: {format, install, selection} (D4)
CTX_FIELDS = ('catalog', 'get_catalog', 'make_plan', 'RUNNER', 'wording', 'renames', 'app_paths')
TOKEN_HEADER = 'X-SF3-Token'
NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
A = {}                                          # the attach's: ctx fields, token, shutdown, data folder, jobs module


# ------------------------------------------------------------------ attach

def field(ctx, k):
    return ctx.get(k) if isinstance(ctx, dict) else getattr(ctx, k, None)


def builder_module(name, bdir):
    """the builder's module NAME from its folder BDIR (already loaded by its server, else imported from there)"""
    m = sys.modules.get(name)
    if m is not None and os.path.dirname(os.path.abspath(getattr(m, '__file__', '') or '')) == bdir: return m
    if bdir not in sys.path: sys.path.insert(0, bdir)
    sys.modules.pop(name, None)
    return importlib.import_module(name)


class ScopedRunner:
    """the builder's RUNNER, its jobs' functions run in pc_scope (a job's thread is not the request's)"""
    def __init__(self, runner): self.runner = runner

    def start(self, title, fn):
        def go(job):
            with core.pc_scope(): fn(job)
        return self.runner.start(title, go)

    def busy(self): return self.runner.busy()

    @property
    def job(self): return self.runner.job

    def snapshot(self, since=0): return self.runner.snapshot(since)


class Host:
    """what core asks of its caller (the launcher's is setup's server module): the program setup installs, the per-user saves
    folder, a typed path made absolute"""
    @staticmethod
    def program(): return setup_core.program()
    default_saves = staticmethod(setup_core.default_saves)
    absdir = staticmethod(setup_core.absdir)


def attach(ctx):
    v = field(ctx, 'version')
    if v not in KNOWN_VERSIONS:
        raise Refused(t('pcapp.msg.contract_version', version=v, known=', '.join(str(x) for x in KNOWN_VERSIONS)))
    missing = [k for k in CTX_FIELDS if field(ctx, k) is None]
    if missing: raise Refused(t('pcapp.msg.contract_fields', fields=', '.join(missing)))
    cat_mod = field(ctx, 'catalog')
    bdir = os.path.dirname(os.path.abspath(cat_mod.__file__))
    runner = field(ctx, 'RUNNER')
    jm = sys.modules.get(type(runner).__module__)
    A.clear()
    A.update(ctx=ctx, version=v, token=field(ctx, 'token') or None, shutdown=field(ctx, 'shutdown'), request_quit=field(ctx, 'request_quit'),
             make_plan=field(ctx, 'make_plan'),
             data=os.path.abspath(field(ctx, 'app_paths').DATA_DIR), jobs=jm, runner=runner)
    B.clear()
    B.update(catalog=cat_mod, get_catalog=field(ctx, 'get_catalog'), wording=field(ctx, 'wording'), renames=field(ctx, 'renames'),
             app_paths=field(ctx, 'app_paths'), recipes=builder_module('recipes', bdir), discs=builder_module('discs', bdir),
             RUNNER=ScopedRunner(runner), Failed=getattr(jm, 'Failed', RuntimeError))
    core.pc_wording(B['wording'], scoped=True)
    core.pc_renames(B['renames'], scoped=True)
    L.clear()
    L.update(host=Host, planned='developer', first_selection=lambda: app_state().get('selection'), first_name=lambda: app_state().get('profile_name'),
             root=os.path.dirname(os.path.dirname(bdir)), app='pcapp')
    use_install(found_install())
    try: L['disc_moved'] = migrate_saved_discs(B['app_paths'])
    except Exception as ex: L['disc_moved'] = {}; print(f'pcapp: the saved disc links were not looked at: {ex}', file=sys.stderr)
    if not A.get('atexit'):
        atexit.register(at_exit)
        A['atexit'] = True
    return {'routes': {p: handler(p) for p in ROUTES}, 'plan': plan_hook, 'state': state_hook, 'wording': wording_hook,
            'names': names_hook, 'save_selection': save_selection, 'pick': pick_hook, 'static': STATIC}


# ------------------------------------------------------------------ the app's own file and its install (D4)

def app_state(data=None):
    """pcapp.json of the builder's data folder (DATA: that folder before attach, the front door's question)"""
    try: st = setup_core.shared.read_json(os.path.join(data or A['data'], STATE_FILE))
    except (OSError, ValueError): st = {}
    return st if isinstance(st, dict) else {}


def write_app_state(**kw):
    core.write_json(os.path.join(A['data'], STATE_FILE), dict(app_state(), format=1, **kw))


def complete(folder):
    e = setup_core.existing(folder) if folder else {}
    return bool(e.get('found') and e.get('readable') and not e.get('unfinished') and not e.get('running'))


def found_install(data=None):
    """the app's install: pcapp.json's when it is complete, else setup's default (the portable folder beside the bundle, else
    the install pointer's), else None. DATA: the builder's data folder, before attach (front.py: the page opens at Launch
    when there is one)"""
    f = app_state(data).get('install')
    if f and complete(f): return os.path.abspath(f)
    return setup_core.installed_folder(None, os.environ.get('SF3PC_INSTALL_POINTER'))


def use_install(folder):
    """FOLDER (a complete install, or None) is the one the calls read; its records healed as the launcher's start does"""
    with core.LOCK:
        core.set_install(folder)
        if folder:
            core.start_install()
            if app_state().get('install') != folder: write_app_state(install=folder)


def installed_here():
    return bool(L.get('install'))


def need_install():
    if not installed_here(): raise RuntimeError(t('pcapp.msg.no_install'))


def program():
    return core.program() if installed_here() else setup_core.program()


# ------------------------------------------------------------------ the hooks

def pc_plan(selection):
    """the PC's plan of SELECTION (CONTRACT.md 4, the plan rule), with the switch classes (classes)"""
    with core.pc_scope():
        if installed_here(): p = core.plan(selection or {})
        else:
            cat = core.get_catalog()           # (read outside the scope first: make_plan's own call then finds it loaded)
            sel, away = core.pc_selection(cat, selection or {})
            p = core.pc_layer(A['make_plan'](sel), cat, away, since_launch=False)
        c = p['classes'] = classes()
        # (the page's Config reads the switches' classes as plan.switch_classes, its BUILDER_GUIDE "The Config page": the same
        # map as classes.switches, the program's names; a row is in the PC's in-game menu when a switch of it is Live or On load)
        p['switch_classes'] = dict(c['switches']) if c else None
        return p


CLASS_ORDER = (core.NEW_GAME, 'On load', 'Live')     # (the program's switch classes, --list-switches: the strictest first)
FREE_CLASSES = ('On load', 'Live')                    # (the owner's IA2: a loaded profile changes these freely)


def classes():
    """IA2: the program's class of each switch (--list-switches: Live, On load, New game) and of each mod (its strictest
    switch's; a class the program names that is not one of these counts as New game). None when the program can't list
    them (no program yet, or one older than the flag): the page then marks nothing"""
    exe = program()
    ps = core.program_switches(exe) if exe else None
    if not ps: return None
    rank = lambda c: CLASS_ORDER.index(c) if c in CLASS_ORDER else 0
    items = {}
    for i, m in core.get_catalog().items.items():
        got = {ps[x].get('class') for x in core.item_switches(m) if x in ps and not ps[x].get('fixed')}
        if got: items[i] = CLASS_ORDER[min(rank(c) for c in got)]
    return {'switches': {n: x.get('class') for n, x in ps.items()}, 'items': items, 'free': list(FREE_CLASSES)}


def plan_hook(p, cat, selection):
    return pc_plan(selection)


def this_pc():
    return {'id': core.PC_TARGET, 'name': t('launcher.pc.target_name'), 'text': t('launcher.pc.target_text')}


def install_time():
    """the mods that must be set at install time (OS3): the ones that set a switch setup's banks step makes files for, less
    the profile's own data's (the Growth Randomizer) and the ones the PC has no files for"""
    import profdata
    sw = sorted(core.build_data_switches() - set(profdata.GROWTH) - set(profdata.NO_PC_DATA) - {profdata.ROGAN})
    cat = core.get_catalog()
    items = []
    for i, m in cat.items.items():
        if m.get('kind') == 'template': continue
        mine = sorted(core.item_switches(m) & set(sw))
        if mine: items.append({'id': i, 'name': m.get('name'), 'switches': mine})
    inst = None
    if installed_here():
        have = {x.split('=')[0]: x for x in core.install_switches()}
        inst = {s: have.get(s) for s in sw}
    return {'switches': sw, 'items': items, 'install': inst}


def state_hook(st=None):
    with core.pc_scope():
        p = core.current() if installed_here() else None
        return {'available': True, 'version': CONTRACT_VERSION, 'installed': installed_here(), 'install': L.get('install'),
                'profile': {'id': p['id'], 'name': p.get('name')} if p else None, 'target': this_pc(), 'install_time': install_time(),
                'update': update_offer(st), 'disc_types': disc_types(st), 'disc_moved': L.get('disc_moved') or {}}


def page_discs(st=None):
    s = (st or {}).get('settings') if isinstance(st, dict) else None
    if not isinstance(s, dict): s = B['app_paths'].load_settings()
    return {k: v for k, v in (s.get('discs') or {}).items() if isinstance(v, str) and v.strip()}


def builder_refuses_types():
    """(26 Dec 2026) the Builder refuses a chosen disc that is not a .cue or an .iso itself, with its message on the disc's card
    (SF3 Decomp 3b439765 and later: discs.identify(path, chosen=...)); an older Builder takes a track's .bin"""
    d = B.get('discs')
    try: return d is not None and 'chosen' in inspect.signature(d.identify).parameters
    except (TypeError, ValueError, AttributeError): return False


def disc_types(st=None):
    """(26 Dec 2026, the owner: a .cue or an .iso only) {slot: the plain message} for the page's discs the PC does not take (the
    Link step's disc detail says so at once; the Install refuses them; no Update is offered for them). None when the Builder
    refuses them on its own card (builder_refuses_types): one message there, not two"""
    if builder_refuses_types(): return {}
    return {k: why for k, v in page_discs(st).items() for why in [setup_core.disc_refusal(v)] if why}


def migrate_saved_discs(paths):
    """(26 Dec 2026) the Builder's saved disc links (its settings, PATHS = app_paths) from before the .cue-or-.iso rule: a link
    to a .bin moves to the .cue beside it that names it (the same disc for the Saturn side too). One without such a .cue stays
    for the Saturn side; the PC's Link step asks for a .cue or .iso there (disc_types). {slot: [old, new]}. Once a start, at
    attach: a .bin typed later in the run is refused, not moved. The install's record is not touched"""
    s = paths.load_settings()
    discs = s.get('discs') if isinstance(s.get('discs'), dict) else {}
    moved = {k: [v, setup_core.saved_disc(v)] for k, v in discs.items() if isinstance(v, str) and v.strip() and setup_core.disc_refusal(v)}
    moved = {k: v for k, v in moved.items() if v[1]}
    if moved: paths.save_settings({'discs': dict(discs, **{k: v[1] for k, v in moved.items()})})
    return moved


def same_disc(page, inst):
    """the page's disc is the install's: the same path, or the .cue beside the install's track file that names it (a saved
    link moved by migrate_saved_discs: no Update for it, so an install made from a .bin goes on as it is)"""
    if norm(page) == norm(inst): return True
    return bool(inst) and os.path.splitext(page)[1].lower() == '.cue' and setup_core.cue_names(page, inst)


def norm(path):
    return os.path.normcase(os.path.abspath(path)) if path else ''


def newer_than(folder, when, limit=20000):
    """a file under FOLDER changed after WHEN (a time stamp): a translation unpacked over the one the install was made from.
    Upgrade then compares the files themselves (sf3install: the Patches folder's items by their contents)"""
    n = 0
    for d, _dirs, files in os.walk(folder):
        for f in files:
            n += 1
            if n > limit: return False
            try:
                if os.path.getmtime(os.path.join(d, f)) > when: return True
            except OSError:
                pass
    return False


def update_offer(st=None):
    """IA1, IA4: what the page's discs and translation folder (the builder's settings: the same fields on both platforms)
    would change in the install: {needed, discs {slot: {page, install}}, translation {page, install, why: path or newer} or
    null, program {page, install} or null}; null with no install. needed: the Install step offers Update, and Launch reads
    "Update and Launch" (the page's). program: a portable install whose own program is not this setup's (a newer setup folder:
    its Update copies this setup's program in and redoes what its pipeline makes differently, R3, 11 Dec 2026). notes: the
    wording keys of the note above Update, for the reasons there are (15 Dec 2026, R5's "found, not fixed": with only the
    program newer the note said the discs or the translation differ). unfinished (17 Dec 2026, R8's Update check): the steps the
    record's last run left unfinished (setup_core.unfinished_steps), so an Update stopped part of the way offers Update again,
    which finishes it, instead of "up to date" with the old data; none while a run holds the folder (the Update itself)"""
    if not installed_here(): return None
    s = (st or {}).get('settings') if isinstance(st, dict) else None
    if not isinstance(s, dict): s = B['app_paths'].load_settings()
    rec = core.record()
    have = rec.get('discs') or {}
    # (the scenarios setup installs: READY_SLOTS. A PD disc on the page is not one yet: it joins when it is in the banks)
    discs = {slot: {'page': path, 'install': have.get(slot)} for slot, path in sorted((s.get('discs') or {}).items())
             if slot in setup_core.READY_SLOTS and isinstance(path, str) and path.strip() and not same_disc(path, have.get(slot))
             and not setup_core.disc_refusal(path)}       # (26 Dec 2026: a page's .bin is refused, not an Update)
    tr = ((rec.get('sources') or {}).get('translation') or {}).get('path')
    page = s.get('patch_folder') if isinstance(s.get('patch_folder'), str) else ''
    translation = None
    # (the install records the Patches folder itself, setup_core.patch_folder: a page naming the folder above it, as the
    # patcher's own folder, is the same translation. Comparing the typed path offered Update at every start: R2, 11 Dec 2026)
    if page.strip() and norm(setup_core.patch_folder(page)['path']) != norm(tr):
        translation = {'page': page, 'install': tr, 'why': 'path'}
    elif tr and os.path.isdir(tr):
        try: made = os.path.getmtime(os.path.join(L['install'], setup_core.RECORD))
        except OSError: made = None
        if made and newer_than(tr, made): translation = {'page': page or tr, 'install': tr, 'why': 'newer'}
    prog = program_offer()
    left = [] if setup_core.shared.lock_holder(os.path.join(L['install'], setup_core.shared.LOCK)) is not None else \
        setup_core.unfinished_steps(rec)
    notes = (['pcapp.install.update_needed'] if discs or translation else []) + (['pcapp.install.update_unfinished'] if left else []) + \
            ([('pcapp.install.update_program_also' if discs or translation or left else 'pcapp.install.update_program')] if prog else [])
    return {'needed': bool(discs or translation or prog or left), 'discs': discs, 'translation': translation, 'program': prog,
            'unfinished': left, 'notes': notes}


_SHA = {}


def file_sha(path):
    """a file's SHA-1, kept while its size and time stay (the state is asked often; the program is 40 MB)"""
    import hashlib
    try: st = os.stat(path)
    except OSError: return None
    k = (norm(path), st.st_size, st.st_mtime_ns)
    if k not in _SHA:
        h = hashlib.sha1()
        with open(path, 'rb') as f:
            for b in iter(lambda: f.read(1 << 20), b''): h.update(b)
        _SHA[k] = h.hexdigest()
    return _SHA[k]


def program_offer():
    """{page: this setup's sf3pc64.exe, install: the install's own} when a portable install's program is not this setup's, else
    None (a per-user install starts this setup's program already)"""
    if not core.portable(): return None
    own, mine = os.path.join(L['install'], 'sf3pc64.exe'), setup_core.program()
    if not mine or not os.path.isfile(own) or norm(own) == norm(mine): return None
    a, b = file_sha(own), file_sha(mine)
    return {'page': mine, 'install': own} if a and b and a != b else None


def wording_hook():
    """{file, over: {builder key: the PC's text}, own: {the PC's own key: text}} (CONTRACT.md 8)"""
    w = words.wording()
    pre = core.OVER_PREFIX
    return {'file': words.XLSX, 'over': {k[len(pre):]: v for k, v in w.items() if k.startswith(pre)},
            'own': {k: v for k, v in w.items() if (k.startswith('launcher.') and not k.startswith(pre)) or k.startswith('pcapp.')}}


def names_hook(selection):
    with core.pc_scope():
        return B['renames'].table(pc_plan(selection or {}), None)


def save_selection(sel):
    """the page's selection on PC: the profile in use's (Q3 (a)); before the first install, the app's own (D4: the install's
    first profile takes it)"""
    if not isinstance(sel, dict): raise ValueError('selection')
    with core.pc_scope():
        if installed_here():
            p = core.save_profile(dict(core.current(), selection=sel))
            return {'profile': p['id'], 'selection': p.get('selection')}
        write_app_state(selection=sel)
        return {'profile': None, 'selection': sel}


def pick_hook(kind='folder', start='', title=''):
    got = dialogs.pick(kind, start or '', title or '')
    return got[0] if got else ''


def at_exit():
    """the server ends: the direct start is the profile in use as it is now (the launcher's closing, Q-A (c))"""
    try:
        if installed_here() and not L.get('closed'):
            with core.pc_scope(): core.closing()
    except Exception:
        pass


# ------------------------------------------------------------------ jobs: sf3install.py runs on the builder's RUNNER

def publish(job, r):
    """the job's result, a copy (the page's /api/job serialises it while the run goes on)"""
    c = json.loads(json.dumps(r))
    with job.lock: job.result = c


def run_tool(job, args, r):
    """sf3install.py ARGS in its own process for JOB: its @-lines into R (published as they come), its plain lines into the
    log; Cancel stops it (the RUNNER's job.cancel kills job.proc's tree). -> its exit code"""
    jm = A['jobs']
    if job.cancel_req: raise getattr(jm, 'Cancelled', RuntimeError)()
    cmd = [sys.executable, '-I', '-B', '-X', 'utf8', setup_core.SF3INSTALL] + list(args)
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, cwd=setup_core.INSTALLER,
                         env=dict(os.environ, PYTHONIOENCODING='utf-8'), creationflags=NO_WINDOW)
    job.proc = p
    try:
        for raw in p.stdout:
            line = raw.decode('utf-8', 'replace').rstrip('\r\n')
            step = r['step']
            if setup_core.take_line(r, line):
                job.say(line, 'out')
                m = DAMAGED.match(line)
                if m and r['kind'] == 'verify': r['damaged'].append({'state': m.group(1), 'file': m.group(2)})
                if r['step'] != step or m: publish(job, r)
            else:
                publish(job, r)
        rc = p.wait()
    finally:
        job.proc = None
    r['rc'] = rc
    publish(job, r)
    if job.cancel_req: raise getattr(jm, 'Cancelled', RuntimeError)()
    return rc


DAMAGED = re.compile(r'^  (missing|changed): (.+)$')       # (sf3install verify's lines: a file of the record missing or changed)


# (14 Dec 2026, the lead's R5 FAULT 1) the header's job chip names the job: the page reads result.chip's wording keys
# (SF3Sync tools/builder/static/js/main.js jobChip; the builder's own words when a job has none). The game's are core.py's.
CHIP_RUNNING = {'identify': 'pcapp.chip.identify', 'install': 'pcapp.chip.install', 'update': 'pcapp.chip.update',
                'verify': 'pcapp.chip.verify', 'saves-plan': 'pcapp.chip.saves', 'saves-import': 'pcapp.chip.saves'}
CHIP_END = {'done': 'pcapp.job.done', 'stopped': 'pcapp.job.cancelled', 'failed': 'pcapp.job.failed'}


def tool_job(kind, args, title, done=None):
    """a job on the RUNNER running sf3install.py ARGS; DONE(job, r) when it ended with exit code 0 (else the job fails), or
    DONE handles every exit code itself when it is given as (fn, True). -> the job's snapshot"""
    fn, any_rc = done if isinstance(done, tuple) else (done, False)

    def run(job):
        r = setup_core.new_result(kind)
        r.update(rc=None, damaged=[], install=None, profile=None, chip=dict(CHIP_END, running=CHIP_RUNNING[kind]))
        publish(job, r)
        rc = run_tool(job, args, r)
        if rc and not any_rc: raise B['Failed'](t('pcapp.msg.run_failed', title=title, rc=rc))
        if fn: fn(job, r)
        publish(job, r)
    job = B['RUNNER'].start(title, run)
    if job is None: raise RuntimeError(t('pcapp.msg.busy', title=(B['RUNNER'].job.title if B['RUNNER'].job else '')))
    return job.snapshot()


def not_busy():
    j = B['RUNNER'].job
    if B['RUNNER'].busy(): raise RuntimeError(t('pcapp.msg.busy', title=j.title if j else ''))


# ------------------------------------------------------------------ the routes

ROUTES = {}                                     # path -> (methods, fn)


def route(path, *methods):
    def deco(fn):
        ROUTES[path] = (methods or ('POST',), fn)
        return fn
    return deco


def header(headers, name):
    if headers is None: return None
    try:
        v = headers.get(name)
        if v is not None: return v
    except AttributeError:
        return None
    if isinstance(headers, dict):
        for k, v in headers.items():
            if str(k).lower() == name.lower(): return v
    return None


def token_ok(headers):
    tok = A.get('token')
    if not tok: return True
    return hmac.compare_digest(str(header(headers, TOKEN_HEADER) or '').encode('utf-8'), str(tok).encode('utf-8'))


def qget(query, k, default=None):
    v = (query or {}).get(k, default)
    return v[0] if isinstance(v, (list, tuple)) and v else v


def handler(path):
    methods, fn = ROUTES[path]

    def handle(method, body=None, query=None, headers=None):
        method = str(method or 'GET').upper()
        if method not in methods:
            return 405, {'error': t('pcapp.msg.method', method=method, methods=', '.join(methods))}
        if method == 'POST':
            if not token_ok(headers): return 403, {'error': t('pcapp.msg.token')}
            if body is None: body = {}
            if not isinstance(body, dict): return 400, {'error': t('pcapp.msg.bad_request', error='a JSON object')}
        try:
            with core.pc_scope():
                return 200, fn(method, body or {}, query or {})
        except RuntimeError as ex:
            return 409, {'error': str(ex)}
        except (KeyError, TypeError, ValueError) as ex:
            return 400, {'error': t('pcapp.msg.bad_request', error=f'{type(ex).__name__}: {ex}')}
        except Exception as ex:
            return 500, {'error': f'{type(ex).__name__}: {ex}'}
    handle.methods = methods
    return handle


@route('/api/pc/state', 'GET')
def r_state(m, b, q):
    inst = None
    if installed_here():
        f = L['install']
        inst = {'folder': f, 'kind': core.record().get('kind', 'portable'), 'portable': core.portable(), 'slots': core.installed(),
                'banks_template': core.banks_template(), 'program': core.program(), 'record': setup_core.existing(f)}
    p = core.current() if inst else None
    return {'available': True, 'version': CONTRACT_VERSION, 'install': inst, 'profile': p, 'profiles': core.profiles() if inst else [],
            'usual_saves': core.usual_saves() if inst else None, 'discs': core.disc_report() if inst else {},
            'patch': core.patch_report() if inst else None, 'install_time': install_time(), 'target': this_pc(),
            # (front door, 11 Dec 2026: installer, the folder this pcapp is in; a setup's front.py asks another setup's app on its port to quit)
            # (CF2) copies: the folder of the dated copies, once there is one
            'data': {'app': A['data'], 'profiles': L.get('data'), 'installer': setup_core.INSTALLER,
                     'copies': copies_folder() if os.path.isdir(copies_folder()) else None},
            'selection': None if inst else app_state().get('selection'),
            'installed': bool(inst), 'update': update_offer(),
            # (26 Dec 2026, the owner: a .cue or an .iso only) the Link step's PC detail (static/js/disc.js) reads these here:
            # the page's discs the PC does not take, and the saved links moved to their .cue at attach
            'disc_types': disc_types(), 'disc_moved': L.get('disc_moved') or {},
            # (phase 2: the Install step's suggestions and the scenarios it installs: S3 alone, or S1, S2 and S3 with the banks)
            'defaults': {'portable': setup_core.default_portable(), 'per_user': setup_core.default_install()},
            'slots': {'ready': list(setup_core.READY_SLOTS), 'banks': list(setup_core.BANKS_SLOTS)}}


@route('/api/pc/identify')
def r_identify(m, b, q):
    why = setup_core.disc_refusal(b.get('file')) if b.get('file') else ''
    if why: return {'started': False, 'count': 0, 'refused': why}                  # (26 Dec 2026: a .cue or an .iso only)
    cues = setup_core.cues_of(b)
    if cues is None: return {'started': False, 'count': 0, 'missing': True}       # (a typed path that is not a file)
    if not cues: return {'started': False, 'count': 0}
    return {'started': True, 'count': len(cues), 'job': tool_job('identify', ['identify'] + cues, t('pcapp.job.identify'))}


@route('/api/pc/patch')
def r_patch(m, b, q):
    return setup_core.patch_folder(b.get('path', ''))


@route('/api/pc/existing')
def r_existing(m, b, q):
    return setup_core.existing(b.get('folder', ''))


@route('/api/pc/space')
def r_space(m, b, q):
    return setup_core.space(b['path'], b.get('check'))


def edition_of(tpl):
    """TPL (the body's or the query's `template`: one of the catalog's templates) as the edition an install is made for: a
    preset's base (Enhanced: the Definitive's), else itself. Not a template: a ValueError (400)"""
    cat = core.get_catalog()
    if not isinstance(tpl, str) or (cat.items.get(tpl) or {}).get('kind') != 'template': raise ValueError('template: a template of the catalog')
    return core.base_of(cat, tpl)


def edition_text(tpl):
    """why this setup can't make an install of the edition TPL's scenario banks, in words (setup_core.edition_problem), or ''"""
    import banks
    pr = setup_core.edition_problem(tpl)
    if not pr: return ''
    cat = core.get_catalog()
    name = lambda i: (cat.items.get(i) or {}).get('name') or i
    kw = dict(pr[1], name=name(tpl), default=name(banks.TEMPLATE))
    return t('pcapp.msg.edition_no_template', **kw) if pr[0] == 'no_template' else t('pcapp.msg.edition_no_layout', **kw)


@route('/api/pc/edition', 'GET')
def r_edition(m, b, q):
    """ED1 (10 Dec 2026): what an install of the edition ?template= (a preset gives its base) is made from: {template, name,
    problem: why this setup can't make its scenario banks, in words, or '', portable: a portable install's suggested folder for
    it (setup_core.default_portable: 'Shining Force III <its name>')}. The Install step asks it before Install"""
    tpl = edition_of(qget(q, 'template'))
    name = (core.get_catalog().items.get(tpl) or {}).get('name') or tpl
    return {'template': tpl, 'name': name, 'problem': edition_text(tpl), 'portable': setup_core.default_portable(name)}


@route('/api/pc/install')
def r_install(m, b, q):
    not_busy()
    setup_core.refuse_disc_types(b)             # (26 Dec 2026, the owner: a .cue or an .iso only)
    if b.get('template') is not None:
        # the edition chosen on the cards (ED1): the banks are built from it; refused at once when setup can't make its banks
        b = dict(b, template=edition_of(b['template']))
        if any(s in (b.get('discs') or {}) for s in setup_core.BANKS_SLOTS):
            why = edition_text(b['template'])
            if why: raise RuntimeError(why)
    # (13 Dec 2026, review) this setup's program, as Update takes (r_update): program() is the open install's own, which a newer
    # setup's "Install again" copied
    args = setup_core.install_args(b, setup_core.program() or program(), os.environ.get('SF3PC_INSTALL_POINTER'))
    folder = args[1]

    def done(job, r):
        # D4: the finished install is the app's; its first profile is made from the PC's selection (core.current)
        if not complete(folder): return
        use_install(folder)
        r['install'], r['profile'] = folder, core.current()['id']
    return {'job': tool_job('install', args, t('pcapp.job.install'), done)}


def target_folder(b):
    if b.get('folder'): return setup_core.absdir(b['folder'])
    need_install()
    return L['install']


@route('/api/pc/update')
def r_update(m, b, q):
    not_busy()
    setup_core.refuse_disc_types(b)
    folder = target_folder(b)
    args = ['upgrade', folder]
    # (this setup's program: a portable install takes it in, so a newer setup folder's Update brings its program; the install's own
    # program was given before, which kept an install on the program it was made with: R3, 11 Dec 2026)
    exe = setup_core.program() or program()
    if exe: args += ['--program', exe]
    args += [x for s, p in (b.get('discs') or {}).items() for x in ('--disc', f'{s}={setup_core.absdir(p)}')]
    args += [x for s, p in (b.get('linked') or {}).items() for x in ('--linked', f'{s}={setup_core.absdir(p)}')]
    if b.get('translation'): args += ['--translation', setup_core.absdir(b['translation'])]

    def done(job, r):
        if folder == L.get('install'): use_install(folder)          # (the record changed: read again)
    return {'job': tool_job('update', args, t('pcapp.job.update'), done)}


@route('/api/pc/verify')
def r_verify(m, b, q):
    not_busy()
    args = ['verify', target_folder(b)] + (['--deep'] if b.get('deep') else [])

    def done(job, r):
        if r['rc'] not in (0, 1): raise B['Failed'](t('pcapp.msg.run_failed', title=t('pcapp.job.verify'), rc=r['rc']))
        r['ok'] = r['rc'] == 0                  # (1: files missing or changed, listed in damaged)
    return {'job': tool_job('verify', args, t('pcapp.job.verify'), (done, True))}


@route('/api/pc/shortcut')
def r_shortcut(m, b, q):
    places = b.get('places') or []
    if isinstance(places, str): places = places.split(',')
    places = [x for x in places if x in ('desktop', 'startmenu')]
    if not places: raise ValueError('places: desktop, startmenu')
    r = subprocess.run([sys.executable, '-I', '-B', '-X', 'utf8', setup_core.SF3INSTALL, 'shortcut', target_folder(b), ','.join(places)],
                       capture_output=True, cwd=setup_core.INSTALLER, env=dict(os.environ, PYTHONIOENCODING='utf-8'), timeout=120,
                       creationflags=NO_WINDOW)
    return {'ok': r.returncode == 0, 'lines': r.stdout.decode('utf-8', 'replace').splitlines()}


@route('/api/pc/saves')
def r_saves(m, b, q):
    not_busy()
    action = b.get('action')
    if action not in ('plan', 'import'): raise ValueError('action: plan or import')
    src = b.get('from') or []
    if not isinstance(src, list) or not src: raise ValueError('from: the saves to import')
    saves = b.get('saves')
    if not saves:
        need_install()
        saves = core.current().get('saves') or core.usual_saves()
    args = setup_core.saves_args(src, saves, program(), action, b.get('replace_names'), b.get('to'))
    title = {'plan': t('pcapp.job.saves_plan'), 'import': t('pcapp.job.saves_import')}[action]
    return {'job': tool_job('saves-' + action, args, title)}


@route('/api/pc/open-install')
def r_open_install(m, b, q):
    not_busy()
    folder = setup_core.complete(b.get('folder'))
    if installed_here() and not L.get('closed'): core.closing()        # (the install left: its direct start as it is now)
    use_install(folder)
    return r_state(m, {}, {})


@route('/api/pc/profiles', 'GET')
def r_profiles(m, b, q):
    need_install()
    return {'profiles': core.profiles(), 'current': core.current()['id']}


@route('/api/pc/profile', 'GET', 'POST')
def r_profile(m, b, q):
    need_install()
    if m == 'GET':
        pid = qget(q, 'id')
        p = core.get_profile(pid) if pid else core.current()
        if not p: raise RuntimeError(t('launcher.msg.no_such_profile'))
        return p
    if b.get('action') == 'save':
        if not isinstance(b.get('selection'), dict): raise ValueError('selection')
        p = core.get_profile(b['id']) if b.get('id') else core.current()
        if not p: raise RuntimeError(t('launcher.msg.no_such_profile'))
        return core.save_profile(dict(p, selection=b['selection']))
    return core.profile_api(b)


def copies_folder():
    return os.path.join(L['data'] if installed_here() else A['data'], core.COPIES)


@route('/api/pc/profile-copy', 'GET', 'POST')
def r_profile_copy(m, b, q):
    """CF2 (the owner, 12 Dec 2026), the Config page's Next. GET: the name the next dated copy takes. POST: the page's choice
    (file, as Export Selection writes it) kept under it (as), then the profile in use takes the name given, if one was
    (before the first install: the install's first profile takes it, as it takes the choice, D4)"""
    folder = copies_folder()
    if m == 'GET': return {'name': core.copy_name(folder), 'folder': folder}
    name = str(b.get('name') or '').strip()
    p = core.current() if installed_here() else {'name': app_state().get('profile_name')}
    kept = core.keep_copy(folder, b.get('file'), b.get('as'), name or p.get('name'))
    if name and p.get('id'): core.save_profile(dict(p, name=name))
    elif name: write_app_state(profile_name=name)
    return dict(kept, profile=name or p.get('name'))


@route('/api/pc/launch')
def r_launch(m, b, q):
    need_install()
    return core.launch(b)


@route('/api/pc/last', 'GET')
def r_last(m, b, q):
    need_install()
    import profdata
    pid = qget(q, 'profile') or core.current()['id']
    if not profdata.safe_id(pid) or not core.get_profile(pid): raise RuntimeError(t('launcher.msg.no_such_profile'))
    f = core.last_path(pid)
    when = time.strftime('%Y-%m-%dT%H:%M:%S', time.localtime(os.path.getmtime(f))) if os.path.isfile(f) else None
    j = B['RUNNER'].job
    res = getattr(j, 'result', None) if j else None
    ran = {'status': j.status, 'ended': j.ended, 'title': j.title} if isinstance(res, dict) and res.get('profile') == pid and res.get('switches') else None
    return {'profile': pid, 'switches': core.last_launch(pid), 'when': when, 'job': ran}


@route('/api/pc/switches', 'GET')
def r_switches(m, b, q):
    sw = core.program_switches(program()) if program() else None
    return {'available': sw is not None, 'switches': sw or {}}


# ---- the PC's own Config rows (phase 2): the decomp's tools/builder/data/config_rows.json is the one list. Every PC row
# (kind pc, pc_only) with a pc_key is a value in sf3pc.ini beside the program ("section.key": the machine's setting, not a
# profile's). A list or toggle row names the ini value of each choice in pc_values (a toggle: [off, on]); "@key" there means
# "the value of that key" (crt's on value is "@video.crt_level": CRT on is the CRT Strength row's value, as F5 does). A slider's
# ini value is the row's divided by pc_scale (crt_str: 0-1 in the ini, % in the row). The page's values are the row's own: a
# list's choice number, a toggle's true or false, a slider's number.
CONFIG_ROWS = ('data', 'config_rows.json')      # (in the builder's folder, ctx.catalog's: catalog.CONFIG_FILE)


def config_rows():
    """the PC's own rows of the builder's config_rows.json, in its order ([] for a builder without the file: the rows then
    come with the builder's next export). Read again when the file changes"""
    cm = B.get('catalog')
    f = getattr(cm, 'CONFIG_FILE', None) or os.path.join(os.path.dirname(os.path.abspath(cm.__file__)), *CONFIG_ROWS)
    try: sig = (f, os.path.getmtime(f), os.path.getsize(f))
    except OSError: return []
    if A.get('rows_sig') != sig:
        try: d = json.load(open(f, encoding='utf-8'))
        except (OSError, ValueError): d = {}
        A['rows'] = [r for r in (d.get('rows') or []) if isinstance(r, dict) and r.get('pc_only') and isinstance(r.get('key'), str)]
        A['rows_sig'] = sig
    return A['rows']


def row_planned(r):
    """a PC row still In development (status planned, or pc_later): shown, never changed unless Developer Template is on (U1)"""
    return r.get('status') == 'planned' or bool(r.get('pc_later'))


def developer():
    return bool(B['app_paths'].load_settings().get('show_developer'))


def same_value(a, b):
    """two ini values the program reads alike: the same text, or the same number ("0" and "0.0")"""
    if str(a).strip() == str(b).strip(): return True
    try: return float(a) == float(b)
    except (TypeError, ValueError): return False


def num_text(x):
    """a number as the ini holds it: 60 -> 60, 0.6000000000000001 -> 0.6"""
    x = round(float(x), 6)
    return str(int(x)) if x == int(x) else f'{x:g}'


def row_ini(r, v, ini_now):
    """the ini value of row R for the page's value V, or a RuntimeError naming what the row takes. INI_NOW(key): a key's
    value now (the request's own writes first), for an "@key" entry"""
    name = r['key']
    bad = lambda allowed: RuntimeError(t('pcapp.msg.config_value', setting=name, value=v, allowed=allowed))
    kind = r.get('t')
    if kind in ('toggle', 'list'):
        vals = r.get('pc_values') or []
        if kind == 'toggle':
            if v is True or v in ('1', 'true', 'on') or (type(v) is int and v == 1): i = 1
            elif v is False or v in ('0', 'false', 'off') or (type(v) is int and v == 0): i = 0
            else: raise bad(t('pcapp.msg.config_on_off'))
        else:
            if isinstance(v, bool): raise bad(f'0-{len(vals) - 1}')
            try: i = int(str(v).strip())
            except ValueError: raise bad(f'0-{len(vals) - 1}')
            if not 0 <= i < len(vals): raise bad(f'0-{len(vals) - 1}')
        out = vals[i]
        return ini_now(out[1:]) if out.startswith('@') else out
    if kind == 'slider':
        lo, hi = (r.get('range') or [0, 100])[:2]
        try: x = float(str(v).strip())
        except ValueError: raise bad(f'{lo}-{hi}')
        if isinstance(v, bool) or not lo <= x <= hi: raise bad(f'{lo}-{hi}')
        return num_text(x / float(r.get('pc_scale') or 1))
    raise bad('-')


def row_value(r, raw):
    """the page's value of row R from its ini value RAW (None: not in the file: the row's default d). A choice is the
    pc_values entry RAW equals (a number by its value: "0.0" is "0"); an "@key" entry stands for every other value"""
    d = r.get('d')
    if raw is None or str(raw).strip() == '': return d
    kind = r.get('t')
    if kind in ('toggle', 'list'):
        vals = r.get('pc_values') or []
        i = next((n for n, x in enumerate(vals) if not x.startswith('@') and same_value(raw, x)), None)
        if i is None: i = next((n for n, x in enumerate(vals) if x.startswith('@')), None)
        if i is None: return d
        return bool(i) if kind == 'toggle' else i
    if kind == 'slider':
        try: x = round(float(raw) * float(r.get('pc_scale') or 1), 6)
        except ValueError: return d
        return int(x) if x == int(x) else x
    return d


FRAME_RATE_KEY = 'video.frame_rate'      # the Frame Rate row's ini key (config_rows.json "fps")


def missing_choices(r):
    """the choices of row R this install cannot give: pc_files names the file of the install folder a choice needs (the
    Japanese English fonts: made only when a Japanese disc is linked, FT3). The page leaves them out of the list, except the
    row's value now. Frame Rate: the rates no display connected now can show (the owner's F3 "A)", 3 Dec 2026; the program's
    --display-rates, core.rates_shown: a 60 Hz display leaves out 120); a saved 120 stays listed and the program draws it at
    the rate the window's display shows"""
    d = L.get('install')
    out = [int(i) for i, f in (r.get('pc_files') or {}).items() if not (d and os.path.isfile(os.path.join(d, *f.split('/'))))]
    if r.get('pc_key') == FRAME_RATE_KEY and installed_here():
        try: rates = [float(x) for x in r.get('pc_values') or []]
        except ValueError: rates = []
        shown = core.rates_shown(rates, core.display_rates()) if rates else []
        out += [i for i, x in enumerate(rates) if x not in shown and i not in out]
    return out


def config_state():
    """GET /api/pc/config's answer (see the route)"""
    ini = core.ini_path() if installed_here() else None
    got = core.ini_read(ini) if ini else {}
    rows = config_rows()
    dev = developer()
    busy = B['RUNNER'].busy()
    out = {'files': {'settings': ini}, 'exists': bool(ini and os.path.isfile(ini)), 'installed': installed_here(), 'developer': dev,
           'busy': busy, 'rows': [], 'values': {}, 'ini': {}}
    for r in rows:
        k = r.get('pc_key')
        planned = row_planned(r)
        why = ('planned' if planned and not dev else 'no_key' if not k else 'no_install' if not installed_here() else 'busy' if busy else None)
        out['rows'].append({x: r.get(x) for x in ('key', 'pc_key', 'cat', 'group', 't', 'n', 'range', 'd', 'pc_values', 'pc_scale', 'status')}
                           | {'planned': planned, 'usable': why is None, 'why': why, 'missing': missing_choices(r)})
        if k:
            out['ini'][k] = got.get(k)
            out['values'][r['key']] = row_value(r, got.get(k))
    return out


@route('/api/pc/config', 'GET', 'POST')
def r_config(m, b, q):
    """the PC's own Config rows (config_rows): GET {files {settings}, exists, installed, developer, busy, rows [{key, pc_key,
    cat, group, t, n, range, d, pc_values, pc_scale, status, planned, usable, why, missing [choice]}], values {row key: the page's value},
    ini {pc_key: the file's text or null}}; POST {row key or pc_key: the page's value, ...} -> {ok, written {pc_key: ini
    value}, values}. Refused (409): nothing installed, a job running (the game writes the file as it closes), a key that is
    no PC row, a row still In development with Developer Template off (U1), a row the program has no key for yet, a value
    the row doesn't take. Nothing is written unless every key is right"""
    if m == 'GET': return config_state()
    need_install()
    not_busy()
    rows = config_rows()
    by_key = {r['key']: r for r in rows}
    by_pc = {r['pc_key']: r for r in rows if r.get('pc_key')}
    dev = developer()
    ini = core.ini_path()
    got = core.ini_read(ini) if ini else {}
    want = []
    for key, v in b.items():
        r = by_key.get(key) or by_pc.get(key)
        if r is None: raise RuntimeError(t('pcapp.msg.config_key', setting=key))
        if row_planned(r) and not dev: raise RuntimeError(t('pcapp.msg.config_planned', setting=r['key']))
        if not r.get('pc_key'): raise RuntimeError(t('pcapp.msg.config_no_key', setting=r['key']))
        want.append((r, v))
    # the plain rows first (a slider's value an "@key" choice of the same request reads), then the ones naming another key
    want.sort(key=lambda x: any(str(p).startswith('@') for p in x[0].get('pc_values') or []))
    vals = {}

    def ini_now(k):
        if k in vals: return vals[k]
        if got.get(k) not in (None, ''): return got[k]
        r = by_pc.get(k)
        return row_ini(r, r.get('d'), lambda _k: '') if r else ''
    for r, v in want:
        vals[r['pc_key']] = row_ini(r, v, ini_now)
    # a key another row's "@key" choice stands for: while that row is on that choice, it follows the key (F6 / F7 move crt
    # with crt_level while CRT is on)
    for r in rows:
        if r.get('pc_key') in vals: continue
        for i, p in enumerate(r.get('pc_values') or []):
            if str(p).startswith('@') and p[1:] in vals and row_value(r, got.get(r['pc_key'])) == choice(r, i):
                vals[r['pc_key']] = vals[p[1:]]
    if vals and ini: core.ini_update(ini, vals)
    now = core.ini_read(ini) if ini else {}
    return {'ok': True, 'written': vals, 'values': {r['key']: row_value(r, now.get(r['pc_key'])) for r in rows if r.get('pc_key')}}


def choice(r, i):
    """the page's value of choice I of a list or toggle row"""
    return bool(i) if r.get('t') == 'toggle' else i


@route('/api/pc/log', 'GET')
def r_log(m, b, q):
    j = B['RUNNER'].job
    res = getattr(j, 'result', None) if j else None
    facts = res.get('facts') if isinstance(res, dict) else None
    out = {'folder': None, 'files': [], 'job_log_file': (facts or {}).get('log_file')}
    if not installed_here(): return out
    d = os.path.join(L['install'], 'logs')
    out['folder'] = d
    try: names = sorted(n for n in os.listdir(d) if os.path.isfile(os.path.join(d, n)))
    except OSError: names = []
    out['files'] = [{'name': n, 'bytes': os.path.getsize(os.path.join(d, n)),
                     'modified': time.strftime('%Y-%m-%dT%H:%M:%S', time.localtime(os.path.getmtime(os.path.join(d, n))))} for n in names]
    want = qget(q, 'file')
    if want:
        if want not in names: raise RuntimeError(t('pcapp.msg.no_log', file=want))
        n = max(1, min(int(qget(q, 'lines') or 200), 5000))
        with open(os.path.join(d, want), encoding='utf-8', errors='replace') as f: lines = f.read().splitlines()
        out['file'] = {'name': want, 'lines': lines[-n:]}
    return out


@route('/api/pc/quit')
def r_quit(m, b, q):
    not_busy()
    if installed_here() and not L.get('closed'): core.closing()
    # the builder's own quit when its ctx has it (the decomp's pgm5, 11 Dec 2026: request_quit(force=False), refused while a job
    # runs; the server run as a script holds it, so it is never imported), else its shutdown; after the answer has gone out
    rq = A.get('request_quit')
    stop = (lambda: rq(force=False)) if rq else (A.get('shutdown') or _thread.interrupt_main)
    threading.Timer(0.3, stop).start()
    return {}
