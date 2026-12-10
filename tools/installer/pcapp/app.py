"""pcapp's attach (CONTRACT.md): the /api/pc/* routes and the builder's hooks, over setup's logic (setup_core), the
launcher's (core), the installer's words (words) and the dialogs (dialogs). One app in one process: the builder's server.

- The install: the one pcapp.json names, else setup's default (installed_folder). None before the first install (D4).
- Long runs (sf3install.py: identify, install, upgrade, verify, saves import; Launch) are jobs on the builder's RUNNER, one at a
  time, followed on its /api/job; an sf3install run's @-lines go into the job's result (setup_core.take_line), its plain
  lines into the log.
- Every call runs in core.pc_scope: the builder's words and Rename readers are the PC's in that thread only (CONTRACT.md 6).
"""
import os, re, sys, json, time, hmac, atexit, _thread, threading, subprocess, importlib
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
    A.update(ctx=ctx, version=v, token=field(ctx, 'token') or None, shutdown=field(ctx, 'shutdown'), make_plan=field(ctx, 'make_plan'),
             data=os.path.abspath(field(ctx, 'app_paths').DATA_DIR), jobs=jm, runner=runner)
    B.clear()
    B.update(catalog=cat_mod, get_catalog=field(ctx, 'get_catalog'), wording=field(ctx, 'wording'), renames=field(ctx, 'renames'),
             app_paths=field(ctx, 'app_paths'), recipes=builder_module('recipes', bdir), discs=builder_module('discs', bdir),
             RUNNER=ScopedRunner(runner), Failed=getattr(jm, 'Failed', RuntimeError))
    core.pc_wording(B['wording'], scoped=True)
    core.pc_renames(B['renames'], scoped=True)
    L.clear()
    L.update(host=Host, planned='developer', first_selection=lambda: app_state().get('selection'),
             root=os.path.dirname(os.path.dirname(bdir)))
    use_install(found_install())
    if not A.get('atexit'):
        atexit.register(at_exit)
        A['atexit'] = True
    return {'routes': {p: handler(p) for p in ROUTES}, 'plan': plan_hook, 'state': state_hook, 'wording': wording_hook,
            'names': names_hook, 'save_selection': save_selection, 'pick': pick_hook, 'static': STATIC}


# ------------------------------------------------------------------ the app's own file and its install (D4)

def app_state():
    try: st = json.load(open(os.path.join(A['data'], STATE_FILE), encoding='utf-8'))
    except (OSError, ValueError): st = {}
    return st if isinstance(st, dict) else {}


def write_app_state(**kw):
    core.write_json(os.path.join(A['data'], STATE_FILE), dict(app_state(), format=1, **kw))


def complete(folder):
    e = setup_core.existing(folder) if folder else {}
    return bool(e.get('found') and e.get('readable') and not e.get('unfinished') and not e.get('running'))


def found_install():
    """the app's install: pcapp.json's when it is complete, else setup's default (the portable folder beside the bundle, else
    the install pointer's), else None"""
    f = app_state().get('install')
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
        p['classes'] = classes()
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
    sw = sorted(core.build_data_switches() - set(profdata.GROWTH) - set(profdata.NO_PC_DATA))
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
                'update': update_offer(st)}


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
    null}; null with no install. needed: the Install tab offers Update, and Launch reads "Update and Launch" (the page's)"""
    if not installed_here(): return None
    s = (st or {}).get('settings') if isinstance(st, dict) else None
    if not isinstance(s, dict): s = B['app_paths'].load_settings()
    rec = core.record()
    have = rec.get('discs') or {}
    discs = {slot: {'page': path, 'install': have.get(slot)} for slot, path in sorted((s.get('discs') or {}).items())
             if isinstance(path, str) and path.strip() and norm(path) != norm(have.get(slot))}
    tr = ((rec.get('sources') or {}).get('translation') or {}).get('path')
    page = s.get('patch_folder') if isinstance(s.get('patch_folder'), str) else ''
    translation = None
    if page.strip() and norm(page) != norm(tr):
        translation = {'page': page, 'install': tr, 'why': 'path'}
    elif tr and os.path.isdir(tr):
        try: made = os.path.getmtime(os.path.join(L['install'], setup_core.RECORD))
        except OSError: made = None
        if made and newer_than(tr, made): translation = {'page': page or tr, 'install': tr, 'why': 'newer'}
    return {'needed': bool(discs or translation), 'discs': discs, 'translation': translation}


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


def tool_job(kind, args, title, done=None):
    """a job on the RUNNER running sf3install.py ARGS; DONE(job, r) when it ended with exit code 0 (else the job fails), or
    DONE handles every exit code itself when it is given as (fn, True). -> the job's snapshot"""
    fn, any_rc = done if isinstance(done, tuple) else (done, False)

    def run(job):
        r = setup_core.new_result(kind)
        r.update(rc=None, damaged=[], install=None, profile=None)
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
            'data': {'app': A['data'], 'profiles': L.get('data')}, 'selection': None if inst else app_state().get('selection'),
            'installed': bool(inst), 'update': update_offer()}


@route('/api/pc/identify')
def r_identify(m, b, q):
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


@route('/api/pc/install')
def r_install(m, b, q):
    not_busy()
    args = setup_core.install_args(b, program(), os.environ.get('SF3PC_INSTALL_POINTER'))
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
    folder = target_folder(b)
    args = ['upgrade', folder]
    exe = program()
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


# ---- the PC's own settings rows (PC_PARTS 1c; Work/sf3pc/mockups/config_items.md): sf3pc.ini and input.ini beside the program.
# (key, kind, (min, max) or choices, the program's default: runtime/app/defaults; test_installer finding 53 compares them)
PAD = ('up', 'down', 'left', 'right', 'a', 'b', 'c', 'x', 'y', 'z', 'l', 'r', 'start')
CONFIG = ([(f'audio.{k}', 'int', (0, 100), '100') for k in ('vol_master', 'vol_music', 'vol_sfx', 'vol_voice', 'vol_films')]
          + [('window.mode', 'choice', ('windowed', 'borderless', 'fullscreen'), 'windowed'),
             ('window.width', 'int', (320, 16384), '1280'), ('window.height', 'int', (224, 16384), '960'),
             ('video.vsync', 'bool', None, '1'), ('video.scaling', 'choice', ('integer', 'fit', 'stretch'), 'fit'),
             ('video.scale', 'int', (1, 8), '2'), ('video.filter', 'choice', ('sharp', 'sharp-bilinear', 'smooth'), 'sharp-bilinear'),
             ('video.crt', 'float', (0, 1), '0'), ('video.crt_level', 'float', (0, 1), '0.6'),
             ('video.mesh', 'choice', ('dots', 'transparency'), 'dots'), ('video.texture_filter', 'bool', None, '0'),
             ('video.frame_rate', 'choice', ('30', '60', '120'), '30')]
          + [(f'keyboard.{k}', 'keys', None, d) for k, d in zip(PAD, ('Up', 'Down', 'Left', 'Right', 'Z', 'X', 'C', 'A', 'S', 'D', 'Q', 'W', 'Return'))]
          + [(f'gamepad.{k}', 'keys', None, d) for k, d in zip(PAD, ('dpup, lefty-', 'dpdown, lefty+', 'dpleft, leftx-', 'dpright, leftx+', 'south', 'east',
                                                                    'rightshoulder', 'west', 'north', 'leftshoulder', 'lefttrigger', 'righttrigger', 'start'))]
          + [('options.stick_deadzone', 'float', (0, 1), '0.5'), ('options.trigger_threshold', 'float', (0, 1), '0.3')])
INPUT_SECTIONS = ('keyboard', 'gamepad', 'options')     # input.ini's; the others are sf3pc.ini's


def config_files():
    ini = core.ini_path() if installed_here() else None
    return (ini, os.path.join(os.path.dirname(ini), 'input.ini')) if ini else (None, None)


def config_row(key, kind, rng, default):
    r = {'key': key, 'kind': kind, 'default': default}
    if kind in ('int', 'float'): r.update(min=rng[0], max=rng[1])
    if kind == 'choice': r['choices'] = list(rng)
    return r


@route('/api/pc/config', 'GET', 'POST')
def r_config(m, b, q):
    ini, inp = config_files()
    if m == 'GET':
        got = core.ini_read(ini) if ini else {}
        gin = core.ini_read(inp) if inp else {}
        out = {'files': {'settings': ini, 'input': inp}, 'exists': bool(ini and os.path.isfile(ini)),
               'video': {}, 'window': {}, 'audio': {}, 'input': {s: {} for s in INPUT_SECTIONS},
               'rows': [config_row(*c) for c in CONFIG]}
        for key, kind, rng, default in CONFIG:
            sec, k = key.split('.', 1)
            v = (gin if sec in INPUT_SECTIONS else got).get(key, default)
            (out['input'][sec] if sec in INPUT_SECTIONS else out[sec])[k] = v
        return out
    need_install()
    not_busy()
    rows = {c[0]: c for c in CONFIG}
    vals = {}
    for key, v in b.items():
        if key not in rows: raise RuntimeError(t('pcapp.msg.config_key', setting=key))
        vals[key] = config_value(rows[key], v)
    sf = {k: v for k, v in vals.items() if k.split('.', 1)[0] not in INPUT_SECTIONS}
    ip = {k: v for k, v in vals.items() if k.split('.', 1)[0] in INPUT_SECTIONS}
    if sf: core.ini_update(ini, sf)
    if ip: core.ini_update(inp, ip)
    return {'ok': True, 'written': sorted(vals)}


def config_value(row, v):
    """V as the ini holds it for ROW, or a RuntimeError naming the row's values"""
    key, kind, rng, _d = row
    bad = lambda allowed: RuntimeError(t('pcapp.msg.config_value', setting=key, value=v, allowed=allowed))
    if kind == 'bool':
        if v in (True, 1, '1', 'true', 'on'): return '1'
        if v in (False, 0, '0', 'false', 'off'): return '0'
        raise bad('0, 1')
    if kind == 'int':
        try: n = int(str(v).strip())
        except ValueError: raise bad(f'{rng[0]}-{rng[1]}')
        if not rng[0] <= n <= rng[1]: raise bad(f'{rng[0]}-{rng[1]}')
        return str(n)
    if kind == 'float':
        try: f = float(str(v).strip())
        except ValueError: raise bad(f'{rng[0]}-{rng[1]}')
        if not rng[0] <= f <= rng[1]: raise bad(f'{rng[0]}-{rng[1]}')
        return f'{f:g}'
    if kind == 'choice':
        if str(v) not in rng: raise bad(', '.join(rng))
        return str(v)
    s = str(v).strip()                          # keys: names separated by commas (input.ini's own format)
    if not s or any(c in s for c in '#=[]\r\n'): raise bad(t('pcapp.msg.config_keys'))
    return ', '.join(x.strip() for x in s.split(',') if x.strip())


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
    stop = A.get('shutdown') or _thread.interrupt_main
    threading.Timer(0.3, stop).start()
    return {}
