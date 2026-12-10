"""The installer's window (docs/INSTALL.md "The window"): a short wizard in the SF3Sync builder's technology and look.

    python -I tools/installer/gui/server.py [--no-open] [--port N] [--program EXE] [--discs DIR] [--install DIR]
                                            [--saves DIR] [--pointer FILE|none] [--export SF3SYNC_ROOT]
    python -I tools/installer/gui/server.py check        wording keys used but missing from text/wording.xlsx, and unused ones
    python -I tools/installer/gui/server.py launcher --install DIR [--data DIR] [--no-open] [--port N] [--program EXE] [--export SF3SYNC_ROOT]
                                                         the launcher for an install: Play, Profiles and Mods (gui/launcher.py)

With no command the window is setup's, unless an install is already complete (installed_folder: --install, else the default
portable folder beside the setup, else the install pointer's folder): then it is that install's launcher. --setup always
opens setup (to change the discs or install again). Setup's last page opens the launcher too (/api/launcher), and its first
page opens the launcher of an install folder the player chooses ("Open an install": a portable install moved elsewhere).

A small local server (Python's http.server, 127.0.0.1 only) and a page of HTML, CSS and JS, opened in an app-mode
browser window (Edge's --app) or the default browser. The page asks the server for everything; the server does no
installing: every step is a run of tools/installer/sf3install.py (identify, install, saves import) whose output it
passes on. What it adds is the window's own business: the folder dialogs, the free space, starting the game.

The look is the builder's: its stylesheet, icon and two small scripts (dom.js, wording.js) are served from the shared
pipeline's tree (SF3SYNC_ROOT/tools/builder/static, read only; /static/...), so the look stays in one place. The wizard's
own script and the few styles it adds are in gui/static (/app/...). All text is in gui/text/wording.xlsx (the builder's
file format: sheet "Wording", Key | Where | Text | Notes; wording.txt is its readable mirror).
"""
import os, sys, re, json, time, base64, socket, shutil, secrets, threading, subprocess, webbrowser, urllib.parse, importlib.util
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
INSTALLER = os.path.dirname(HERE)
sys.path.insert(0, INSTALLER)
import shared                       # (what the window and sf3install.py must agree on: the folder check, the default kind)
# setup's logic, its wording file and its dialogs (pcapp, phase 1: moved into the package the one app loads; this window
# calls the same functions)
from pcapp import setup_core, words, dialogs
from pcapp.words import read_xlsx, wording, t
from pcapp.dialogs import PICK_PS, PICK_CS, pick
from pcapp.setup_core import (READY_SLOTS, BANKS_SLOTS, RECORD, default_saves, default_install, default_portable, absdir,
                              find_cues, patch_folder, free_space, existing, installed_folder)
SF3INSTALL = os.path.join(INSTALLER, 'sf3install.py')
STATIC = os.path.join(HERE, 'static')


def launcher_module():
    """gui/launcher.py (the launcher's half of this server), loaded once by its path: python -I leaves this folder off sys.path"""
    m = sys.modules.get('launcher')
    if m is None:
        spec = importlib.util.spec_from_file_location('launcher', os.path.join(HERE, 'launcher.py'))
        m = importlib.util.module_from_spec(spec)
        sys.modules['launcher'] = m
        spec.loader.exec_module(m)
    return m

TEXT = words.TEXT
# the builder's files the page reuses (nothing else of its tree is served)
SHARED = ('css/builder.css', 'img/icon.svg', 'js/dom.js', 'js/wording.js')
# no request from the page for IDLE_S and nothing running: the window is gone, the server ends (SF3PC_IDLE_S is for tests)
IDLE_S = int(os.environ.get('SF3PC_IDLE_S') or 900)
KEEP_AFTER_FAILURE_S = 12 * 3600   # ... but after a failed job the window waits for "Try again": the server stays far longer
# (a hidden or minimised window's timers run about once a minute, so the page's 5 s ping can be a minute old when a long job ends;
# the earlier 25 s rule ended the server at that moment, and the page's next call said "Failed to fetch")
CFG = {}
TOKEN = secrets.token_hex(16)
LOCK = threading.RLock()
# the calls the page may make. A GET must change nothing (any page in the player's browser can make the browser send one), so only
# these four are allowed on GET; every /api call needs the token the page was given. The one exception: the builder's own wording.js
# (shared, read only) asks /api/wording before it can know the token; it is the page's text, nothing else.
GET_API = ('/api/state', '/api/wording', '/api/job', '/api/ping')
NO_TOKEN = ('/api/wording',)
POST_API = ('/api/pick', '/api/scan', '/api/patch', '/api/existing', '/api/space', '/api/install', '/api/saves', '/api/job',
            '/api/reveal', '/api/play', '/api/quit', '/api/launcher') + GET_API


# ------------------------------------------------------------------ jobs: a run of sf3install.py

class Job:
    def __init__(self, kind, args, env=None):
        self.id = secrets.token_hex(4)
        self.kind, self.args = kind, args
        self.lines = []
        # (setup_core.new_result: step, progress, discs, saves, problems; facts: '@json {...}' lines, values with any characters in
        # them (pointer, log_file), not read from the text)
        self.r = setup_core.new_result(kind)
        self.rc, self.status = None, 'running'
        self.t0 = time.time()
        self.proc = subprocess.Popen([sys.executable, '-I', '-B', '-X', 'utf8', SF3INSTALL] + args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                     env=dict(os.environ, **(env or {}), PYTHONIOENCODING='utf-8'), cwd=INSTALLER,
                                     creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
        for raw in self.proc.stdout:
            line = raw.decode('utf-8', 'replace').rstrip('\r\n')
            with LOCK:
                if setup_core.take_line(self.r, line): self.lines.append(line)
        self.rc = self.proc.wait()
        with LOCK:
            if self.status == 'running': self.status = 'done' if self.rc in (0,) else 'failed'

    def view(self, since=0):
        with LOCK:
            r = self.r
            return dict(id=self.id, kind=self.kind, status=self.status, rc=self.rc, step=r['step'], progress=r['progress'],
                        elapsed=int(time.time() - self.t0), n=len(self.lines), lines=self.lines[since:], discs=list(r['discs']),
                        saves=list(r['saves']), problems=list(r['problems']), facts=dict(r['facts']))


JOB = [None]


def start_job(kind, args, env=None):
    with LOCK:
        if JOB[0] and JOB[0].status == 'running': raise RuntimeError(t('msg.busy'))
        JOB[0] = Job(kind, args, env)
        return JOB[0]


# ------------------------------------------------------------------ what the page asks

def program():
    for c in shared.program_candidates(CFG.get('program'), INSTALLER):
        if c and os.path.isfile(c): return os.path.abspath(c)
    return shutil.which('sf3pc64')


def state():
    return dict(ready_slots=READY_SLOTS, banks_slots=list(BANKS_SLOTS), program=program(),
                defaults=dict(discs=CFG.get('discs') or '', install=CFG.get('install') or default_portable(),
                              install_peruser=CFG.get('install') or default_install(), kind='portable',
                              saves=CFG.get('saves') or default_saves(), pointer=CFG.get('pointer')),
                default_saves=default_saves(), saves_fixed=bool(CFG.get('saves')))


def api(path, body, query):
    if path == '/api/wording': return wording()
    if path == '/api/state': return state()
    if path == '/api/ping': return {}
    if path == '/api/pick':
        return dict(paths=pick(body.get('kind', 'folder'), body.get('start', ''), body.get('title', '')))
    if path == '/api/scan':
        cues = setup_core.cues_of(body)
        if cues is None: return dict(started=False, count=0, missing=True)      # (a typed path that is not a file)
        if not cues: return dict(started=False, count=0)
        j = start_job('identify', ['identify'] + cues)
        return dict(started=True, count=len(cues), job=j.id)
    if path == '/api/patch':
        return patch_folder(body.get('path', ''))
    if path == '/api/existing':
        return existing(body.get('folder', ''))
    if path == '/api/space':
        return setup_core.space(body['path'], body.get('check'))
    if path == '/api/install':
        return dict(job=start_job('install', setup_core.install_args(body, program(), CFG.get('pointer'))).id)
    if path == '/api/saves':
        args = setup_core.saves_args(body['paths'], body['saves'], program(), body['action'], body.get('replace'))
        return dict(job=start_job('saves-' + body['action'], args).id)
    if path == '/api/job':
        j = JOB[0]
        return j.view(int(query.get('since', ['0'])[0])) if j else dict(status='none')
    if path == '/api/reveal':
        p = absdir(body['path'])
        if os.path.isdir(p): os.startfile(p)
        return {}
    if path == '/api/play':
        exe = program()
        folder = absdir(body['folder'])
        own = os.path.join(folder, 'sf3pc64.exe')
        if body.get('kind', 'portable') != 'per-user' and os.path.isfile(own):
            # a portable install: its own program, started with nothing else (it finds the folder, its saves and its settings)
            args, usual, cwd = [own], os.path.join(folder, 'saves'), folder
        else:
            if not exe: raise RuntimeError(t('msg.no_program'))
            args, usual, cwd = [exe], default_saves(), os.path.dirname(exe)
            if body.get('pointer'): args += ['--install-pointer', body['pointer']]
            elif body.get('use_default_pointer'): pass
            else: args += [folder]
        if body.get('saves') and os.path.normcase(os.path.abspath(body['saves'])) != os.path.normcase(os.path.abspath(usual)): args += ['--saves', body['saves']]
        subprocess.Popen(args, cwd=cwd)
        return dict(started=args)
    if path == '/api/quit':
        with LOCK:
            if JOB[0] and JOB[0].status == 'running': raise RuntimeError(t('msg.quit_busy'))
        threading.Timer(0.3, CFG['server'].shutdown).start()      # (a normal exit: the bundle's trace records the modules at exit)
        return {}
    if path == '/api/launcher':
        # (launcher, 9 Dec 2026) setup's last page: the launcher of the install just made, in its own window and process (this
        # server's Python and environment, so SF3SYNC_ROOT is the same tree); setup's window then closes (its page quits).
        # (pmove, 10 Dec 2026) the first page's "Open an install" too: any install folder the player chooses, e.g. a portable
        # install moved away from beside the setup (installed_folder finds it no more)
        folder = setup_core.complete(body.get('folder'))
        with LOCK:
            if JOB[0] and JOB[0].status == 'running': raise RuntimeError(t('msg.quit_busy'))
        args = [sys.executable, '-I', '-B', os.path.abspath(__file__), 'launcher', '--install', folder]
        if CFG.get('program'): args += ['--program', CFG['program']]
        if CFG.get('no_open'): args.append('--no-open')        # (a setup with no window: tests; the launcher's server then has none either)
        p = subprocess.Popen(args, cwd=INSTALLER)
        return dict(started=args, pid=p.pid)
    raise KeyError(path)


def safe_join(root, rel):
    """the file ROOT/REL (REL as the page asked for it, with /), None when it is not inside ROOT: no drive, no backslash, no
    leading slash, no .., and the real path (links followed) must stay under ROOT"""
    if not rel or ':' in rel or '\\' in rel or rel.startswith('/') or '\0' in rel: return None
    f, r = os.path.realpath(os.path.join(root, *rel.split('/'))), os.path.realpath(root)
    try: return f if os.path.commonpath([f, r]) == r else None
    except ValueError: return None


class Handler(BaseHTTPRequestHandler):
    server_version = 'SF3PCSetup'

    def log_message(self, *a): pass

    def _send(self, code, data, ctype='application/json'):
        b = data if isinstance(data, bytes) else json.dumps(data).encode('utf-8')
        self.send_response(code)
        self.send_header('Content-Type', ctype + ('; charset=utf-8' if ctype.startswith('text') or 'json' in ctype or 'javascript' in ctype else ''))
        self.send_header('Content-Length', str(len(b)))
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        self.wfile.write(b)

    def _seen(self):
        CFG['seen'] = time.time()           # (any request counts: the page's pings, its job polls, its clicks)

    def _host_ok(self):
        h = (self.headers.get('Host') or '').split(':')[0]
        return h in ('127.0.0.1', 'localhost')

    def _token_ok(self):
        return secrets.compare_digest((self.headers.get('X-SF3-Token') or '').encode('utf-8'), TOKEN.encode('utf-8'))

    # ---- the launcher (CFG mode 'launcher', gui/launcher.py): the builder's own page calls the API with its own api.js, which
    # sends no token header, so the page's token is a cookie set with the page (HttpOnly, SameSite=Strict: no other site's page
    # can send it), named after the port (cookies are per host, not per port). A POST also needs a JSON body and no other
    # site's Origin, as the builder's own server asks
    def _cookie_name(self):
        return f'sf3pc_launcher_{self.server.server_address[1]}'

    def _launcher_auth(self, post):
        launcher = launcher_module()
        tok = launcher.L['token'].encode('utf-8')
        given = (self.headers.get('X-SF3-Token') or '').encode('utf-8')
        if not given:
            for part in (self.headers.get('Cookie') or '').split(';'):
                k, _, v = part.strip().partition('=')
                if k == self._cookie_name(): given = v.encode('utf-8')
        if not secrets.compare_digest(given, tok): return False
        if not post: return True
        o = self.headers.get('Origin')
        port = self.server.server_address[1]
        if o is not None and o not in (f'http://127.0.0.1:{port}', f'http://localhost:{port}'): return False
        return (self.headers.get('Content-Type') or '').split(';')[0].strip().lower() == 'application/json'

    def _launcher(self, post):
        launcher = launcher_module()
        u = urllib.parse.urlparse(self.path)
        p = u.path
        try:
            if not post and p in ('/', '/index.html'):
                html = open(os.path.join(launcher.STATIC, 'index.html'), encoding='utf-8').read().replace('{{TITLE}}', t('launcher.nav.title'))
                b = html.encode('utf-8')
                self.send_response(200)
                self.send_header('Content-Type', 'text/html; charset=utf-8')
                self.send_header('Content-Length', str(len(b)))
                self.send_header('Cache-Control', 'no-store')
                self.send_header('Set-Cookie', f'{self._cookie_name()}={launcher.L["token"]}; Path=/; HttpOnly; SameSite=Strict')
                self.end_headers()
                return self.wfile.write(b)
            if p.startswith('/api/'):
                if p not in launcher.NO_AUTH and not self._launcher_auth(post): return self._send(403, {'error': 'token'})
                if not post and p not in launcher.GET_API: return self._send(405, {'error': 'not a GET'})
                body = {}
                if post:
                    n = int(self.headers.get('Content-Length') or 0)
                    body = json.loads(self.rfile.read(n) or b'{}')
                return self._send(200, launcher.api(p, body, urllib.parse.parse_qs(u.query)))
            if post: return self._send(404, {'error': 'not found'})
            f = launcher.static_file(p)
            if not f: return self._send(404, {'error': 'not found'})
            return self._send(200, launcher.static_body(f), f[1])
        except RuntimeError as ex:
            return self._send(409, {'error': str(ex)})
        except KeyError:
            return self._send(404, {'error': 'not found'})
        except Exception as ex:
            return self._send(500, {'error': f'{type(ex).__name__}: {ex}'})

    def do_GET(self):
        if not self._host_ok(): return self._send(403, {'error': 'host'})
        self._seen()
        if CFG.get('mode') == 'launcher': return self._launcher(False)
        u = urllib.parse.urlparse(self.path)
        p = u.path
        try:
            if p == '/':
                html = open(os.path.join(STATIC, 'index.html'), encoding='utf-8').read()
                return self._send(200, html.replace('{{TOKEN}}', TOKEN).replace('{{TITLE}}', t('ui.nav.title')).encode('utf-8'), 'text/html')
            if p.startswith('/api/'):
                if p not in NO_TOKEN and not self._token_ok(): return self._send(403, {'error': 'token'})
                if p not in GET_API: return self._send(405, {'error': 'not a GET'})
                return self._send(200, api(p, {}, urllib.parse.parse_qs(u.query)))
            for pre, root, allow in (('/static/', os.path.join(os.environ['SF3SYNC_ROOT'], 'tools', 'builder', 'static'), SHARED),
                                     ('/app/', STATIC, None)):
                if p.startswith(pre):
                    rel = p[len(pre):]
                    f = safe_join(root, rel)
                    if not f or (allow and rel not in allow) or not os.path.isfile(f): return self._send(404, {'error': 'not found'})
                    ct = {'.css': 'text/css', '.js': 'text/javascript', '.svg': 'image/svg+xml'}.get(os.path.splitext(f)[1], 'application/octet-stream')
                    return self._send(200, open(f, 'rb').read(), ct)
            return self._send(404, {'error': 'not found'})
        except Exception as ex:
            return self._send(500, {'error': str(ex)})

    def do_POST(self):
        if CFG.get('mode') == 'launcher':
            if not self._host_ok(): return self._send(403, {'error': 'host'})
            self._seen()
            return self._launcher(True)
        if not self._host_ok() or not self._token_ok(): return self._send(403, {'error': 'token'})
        self._seen()
        n = int(self.headers.get('Content-Length') or 0)
        try:
            body = json.loads(self.rfile.read(n) or b'{}')
            path = urllib.parse.urlparse(self.path).path
            if path not in POST_API: return self._send(404, {'error': 'not found'})
            return self._send(200, api(path, body, {}))
        except RuntimeError as ex:
            return self._send(409, {'error': str(ex)})
        except Exception as ex:
            return self._send(500, {'error': f'{type(ex).__name__}: {ex}'})


# ------------------------------------------------------------------ opening the window

def find_app_browser():
    import glob
    for env in ('PROGRAMFILES(X86)', 'PROGRAMFILES'):             # (Edge's newer layout: EdgeCore\<version>\msedge.exe, newest last)
        base = os.environ.get(env)
        found = sorted(glob.glob(os.path.join(base or '', 'Microsoft', 'EdgeCore', '*', 'msedge.exe')))
        if found: return found[-1]
    for env in ('PROGRAMFILES(X86)', 'PROGRAMFILES', 'LOCALAPPDATA'):
        base = os.environ.get(env)
        if not base: continue
        for rel in ('Microsoft\\Edge\\Application\\msedge.exe', 'Google\\Chrome\\Application\\chrome.exe'):
            p = os.path.join(base, rel)
            if os.path.isfile(p): return p
    return None


def open_window(url):
    b = find_app_browser()
    if b:
        subprocess.Popen([b, f'--app={url}', '--window-size=1120,780'])
        return True
    webbrowser.open(url)
    return False


def check():
    """keys the code uses and the file lacks, keys nothing uses"""
    have = set(wording())
    used = set()
    # (setup's logic and dialogs moved into pcapp, phase 1: their keys are setup's)
    for f in [os.path.join(STATIC, 'app.js'), os.path.abspath(__file__)] + [os.path.join(INSTALLER, 'pcapp', n) for n in ('setup_core.py', 'dialogs.py')]:
        used |= set(re.findall(r"""\bt\(\s*['"]([a-z0-9_.]+)['"]""", open(f, encoding='utf-8').read()))
    used |= set(re.findall(r'data-t(?:-[a-z-]+)?="([a-z0-9_.]+)"', open(os.path.join(STATIC, 'index.html'), encoding='utf-8').read()))
    used.add('ui.nav.title')
    # keys the page builds from a name (t('ui.slot.' + slot)): listed here so the check knows them
    names = ('discs', 'where', 'saves', 'install', 'play')
    used |= {f'ui.slot.{x}' for x in ('S1', 'S2', 'S3', 'PD')} | {f'ui.steps.{x}' for x in names} | {f'ui.steps.title_{x}' for x in names}
    used |= {f'ui.where.{x}' for x in ('kind_portable', 'kind_peruser', 'kind_portable_help', 'kind_peruser_help', 'folder_note_portable', 'folder_note_peruser')}
    used |= {f'ui.discs.expect_{x}' for x in ('s1', 's2', 's3', 'pd')} | {'ui.discs.use_banks', 'ui.discs.use_s3', 'ui.discs.patch_none'}
    used |= {'msg.folder_is_drive', 'msg.folder_not_empty', 'msg.folder_too_long', 'msg.running_here'}     # (t(parts[0], ...) from shared.problem_parts)
    used |= {'ui.saves.keep', 'ui.saves.replace', 'ui.saves.dev_internal', 'ui.saves.dev_cartridge'}
    used -= {'ui.saves.', 'ui.slot.', 'ui.steps.', 'ui.steps.title_', 'ui.saves.dev_'}
    # the launcher (gui/launcher.py, gui/launcher/): its page is the builder's, so a key it uses is either the launcher's own
    # (launcher.*, in this file) or the builder's (its wording.txt); a launcher.over.<key> must name a key the builder has
    launcher = launcher_module()
    bkeys = builder_keys()
    lfiles = [os.path.join(HERE, 'launcher.py'), os.path.join(launcher.STATIC, 'launcher.js'), os.path.join(launcher.STATIC, 'index.html')]
    # (pcapp, phase 1: the launcher's logic is pcapp's core; pcapp's own calls are app.py's. Their keys are the launcher's
    # (launcher.*, pcapp.*) or the builder's)
    lfiles += [p for p in (os.path.join(INSTALLER, 'pcapp', n) for n in ('core.py', 'app.py')) if os.path.isfile(p)]
    # (pcapp, phase 2: the page modules pcapp serves at /pc/js/, drawn in the builder's page: their own words are pcapp.* and
    # launcher.*; the Config rows' choices are the page's, named from the row (t(`ui.config.row.${key}.choice.${n}`)))
    pjs = os.path.join(INSTALLER, 'pcapp', 'static', 'js')
    lfiles += sorted(os.path.join(pjs, n) for n in (os.listdir(pjs) if os.path.isdir(pjs) else []) if n.endswith('.js'))
    lfiles += [os.path.join(launcher.OVER_DIR, *r.split('/')) for r in launcher.OVERRIDES]
    lused = set()
    for f in lfiles:
        src = open(f, encoding='utf-8').read()
        lused |= set(re.findall(r"""\bt\(\s*['"]([a-z0-9_.]+)['"]""", src)) | set(re.findall(r'data-t(?:-[a-z-]+)?="([a-z0-9_.]+)"', src))
    lused |= {'launcher.call.' + x for x in set(launcher.SATURN_ONLY_CALLS.values())} | {'launcher.nav.title'}
    lused -= {'launcher.call.'}
    over = {k for k in have if k.startswith(launcher.OVER_PREFIX)}
    bad_over = sorted(k for k in over if k[len(launcher.OVER_PREFIX):] not in bkeys)
    lmissing = sorted(k for k in lused if k not in have and k not in bkeys)
    print('missing from the file:', sorted(used - have) or 'none')
    print('launcher: missing from this file and the builder\'s:', lmissing or 'none')
    print('launcher: overrides of keys the builder doesn\'t have:', bad_over if bkeys else 'not checked (no builder wording.txt)')
    print('in the file, not used:', sorted(have - used - lused - over) or 'none')
    return 1 if used - have or lmissing or (bkeys and bad_over) else 0


def builder_keys():
    """the builder's wording keys (its readable mirror, SF3SYNC_ROOT/tools/builder/text/wording.txt); empty when there is none"""
    p = os.path.join(os.environ.get('SF3SYNC_ROOT', ''), 'tools', 'builder', 'text', 'wording.txt')
    try: return {ln.split('\t', 1)[0] for ln in open(p, encoding='utf-8') if '\t' in ln}
    except OSError: return set()


def main():
    import argparse
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('cmd', nargs='?', choices=['check', 'launcher'])
    ap.add_argument('--data', help="launcher: its folder (profiles, the builder's settings, what Launch passes); default INSTALL/launcher")
    ap.add_argument('--no-open', action='store_true', help='start the server only (the address is printed)')
    ap.add_argument('--port', type=int, default=0)
    ap.add_argument('--program', help='sf3pc64.exe (else SF3PC_PROGRAM, else beside the installer)')
    ap.add_argument('--discs', help="the folder the first page starts with")
    ap.add_argument('--install', help='the install folder the second page starts with')
    ap.add_argument('--saves', help="the PC's save folder the import goes to (default: the program's own)")
    ap.add_argument('--pointer', help="where the install pointer goes: a file (else SF3PC_INSTALL_POINTER, else the user's APPDATA)")
    ap.add_argument('--export', help='SF3SYNC_ROOT: the shared pipeline tree (the builder\'s stylesheet and the installer\'s identification)')
    ap.add_argument('--setup', action='store_true', help="setup's wizard even when the install is complete (else that install's launcher opens)")
    a = ap.parse_args()
    if a.export: os.environ['SF3SYNC_ROOT'] = os.path.abspath(a.export)
    if not os.path.isfile(os.path.join(os.environ.get('SF3SYNC_ROOT', ''), 'tools', 'builder', 'static', 'css', 'builder.css')):
        raise SystemExit('SF3SYNC_ROOT must name the SF3Sync tree (tools/builder/static/css/builder.css): a checkout or an export')
    if a.cmd == 'check': sys.exit(check())
    CFG.update(program=a.program, discs=a.discs, install=a.install, saves=a.saves, pointer=a.pointer or os.environ.get('SF3PC_INSTALL_POINTER'),
               no_open=a.no_open)
    if a.cmd is None and not a.setup:
        done = installed_folder(a.install, CFG['pointer'])
        if done: a.cmd, a.install = 'launcher', done          # (a complete install: its launcher; --setup for the wizard)
    if a.cmd == 'launcher':
        if not a.install: raise SystemExit('launcher: --install DIR (an install folder: its sf3pc_install.json)')
        launcher = launcher_module()
        launcher.init(sys.modules[__name__], a.install, a.data)
        CFG['mode'] = 'launcher'
    srv = ThreadingHTTPServer(('127.0.0.1', a.port), Handler)
    CFG['server'] = srv
    if CFG.get('mode') == 'launcher':
        launcher = launcher_module()
        launcher.L['server'] = srv
    url = f'http://127.0.0.1:{srv.server_address[1]}/'
    print('SF3PC launcher:' if CFG.get('mode') == 'launcher' else 'SF3PC setup:', url, flush=True)
    if not a.no_open or os.environ.get('SF3PC_IDLE_S'):
        if not a.no_open: open_window(url)
        # the window closed (no request from the page for a long while) and nothing running: the server goes too. After a failed or
        # stopped job the window is waiting for "Try again": the server stays (KEEP_AFTER_FAILURE_S)
        def watch():
            while True:
                time.sleep(5)
                j = JOB[0]
                if CFG.get('mode') == 'launcher':            # (the launcher's job is the game's run: the builder's runner)
                    launcher = launcher_module()
                    j = launcher.B['server'].RUNNER.job
                limit = KEEP_AFTER_FAILURE_S if j and j.status == 'failed' and CFG.get('mode') != 'launcher' else IDLE_S
                if CFG.get('seen') and time.time() - CFG['seen'] > limit and not (j and j.status == 'running'):
                    print(f'SF3PC setup: no page has asked for {limit} s and nothing is running: the helper ends', flush=True)
                    CFG['server'].shutdown(); return
        threading.Thread(target=watch, daemon=True).start()
    try: srv.serve_forever()
    except KeyboardInterrupt: pass
    finally:
        if CFG.get('mode') == 'launcher': launcher_module().closing()    # (Q-A (c): the direct start is the profile as it is now)


if __name__ == '__main__':
    main()
