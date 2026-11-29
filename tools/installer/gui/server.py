"""The installer's window (docs/INSTALL.md "The window"): a short wizard in the SF3Sync builder's technology and look.

    python -I tools/installer/gui/server.py [--no-open] [--port N] [--program EXE] [--discs DIR] [--install DIR]
                                            [--saves DIR] [--pointer FILE|none] [--export SF3SYNC_ROOT]
    python -I tools/installer/gui/server.py check        wording keys used but missing from text/wording.xlsx, and unused ones

A small local server (Python's http.server, 127.0.0.1 only) and a page of HTML, CSS and JS, opened in an app-mode
browser window (Edge's --app) or the default browser. The page asks the server for everything; the server does no
installing: every step is a run of tools/installer/sf3install.py (identify, install, saves import) whose output it
passes on. What it adds is the window's own business: the folder dialogs, the free space, starting the game.

The look is the builder's: its stylesheet, icon and two small scripts (dom.js, wording.js) are served from the shared
pipeline's tree (SF3SYNC_ROOT/tools/builder/static, read only; /static/...), so the look stays in one place. The wizard's
own script and the few styles it adds are in gui/static (/app/...). All text is in gui/text/wording.xlsx (the builder's
file format: sheet "Wording", Key | Where | Text | Notes; wording.txt is its readable mirror).
"""
import os, sys, re, json, time, base64, socket, shutil, secrets, threading, subprocess, webbrowser, urllib.parse
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
INSTALLER = os.path.dirname(HERE)
sys.path.insert(0, INSTALLER)
import shared                       # (what the window and sf3install.py must agree on: the folder check, the default kind)
SF3INSTALL = os.path.join(INSTALLER, 'sf3install.py')
STATIC = os.path.join(HERE, 'static')
TEXT = os.path.join(HERE, 'text')
# the builder's files the page reuses (nothing else of its tree is served)
SHARED = ('css/builder.css', 'img/icon.svg', 'js/dom.js', 'js/wording.js')
READY_SLOTS = ['S1', 'S2', 'S3']   # the scenarios the installer can install: S3 alone, or S1, S2 and S3 together (the scenario banks); the PD joins when it is in the banks
BANKS_SLOTS = ('S1', 'S2')         # ticking these runs the pipeline and the banks step (needs S3 too)
# no request from the page for IDLE_S and nothing running: the window is gone, the server ends (SF3PC_IDLE_S is for tests)
IDLE_S = int(os.environ.get('SF3PC_IDLE_S') or 900)
KEEP_AFTER_FAILURE_S = 12 * 3600   # ... but after a failed or stopped job the window waits for "Try again": the server stays far longer
# (a hidden or minimised window's timers run about once a minute, so the page's 5 s ping can be a minute old when a long job ends;
# the earlier 25 s rule ended the server at that moment, and the page's next call said "Failed to fetch")
CFG = {}
TOKEN = secrets.token_hex(16)
LOCK = threading.RLock()


# ------------------------------------------------------------------ wording (the builder's file format)

def _col(ref):
    n = 0
    for c in re.match(r'[A-Z]+', ref).group(0): n = n * 26 + ord(c) - 64
    return n - 1


def read_xlsx(path):
    """[(key, where, text, notes)] of the Wording sheet, standard library only (the bundle's python has no openpyxl)"""
    import zipfile
    import xml.etree.ElementTree as ET
    ns = {'m': 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'}
    z = zipfile.ZipFile(path)
    try:
        shared = []
        if 'xl/sharedStrings.xml' in z.namelist():
            for si in ET.fromstring(z.read('xl/sharedStrings.xml')).findall('m:si', ns):
                shared.append(''.join(t.text or '' for t in si.iter('{%s}t' % ns['m'])))
        rows = []
        for row in ET.fromstring(z.read('xl/worksheets/sheet1.xml')).iter('{%s}row' % ns['m']):
            if int(row.get('r', '0')) < 2: continue
            cells = [None] * 4
            for c in row.findall('m:c', ns):
                i = _col(c.get('r'))
                if i > 3: continue
                v = c.find('m:v', ns)
                if c.get('t') == 'inlineStr': val = ''.join(x.text or '' for x in c.iter('{%s}t' % ns['m']))
                elif v is None: val = None
                elif c.get('t') == 's': val = shared[int(v.text)]
                else: val = v.text
                cells[i] = val
            if cells[0] is None or not str(cells[0]).strip(): continue
            rows.append(tuple(('' if x is None else x.replace('\r\n', '\n')) for x in cells))
        return rows
    finally:
        z.close()


def wording():
    """{key: text}; the sheet, read again when its time changes"""
    p = os.path.join(TEXT, 'wording.xlsx')
    sig = (os.path.getmtime(p), os.path.getsize(p))
    if CFG.get('wsig') != sig:
        CFG['wsig'], CFG['wmap'] = sig, {r[0].strip(): r[2] for r in read_xlsx(p)}
    return CFG['wmap']


def t(key, **kw):
    s = wording().get(key, key)
    for k, v in kw.items(): s = s.replace('{' + k + '}', str(v))
    return s


# ------------------------------------------------------------------ the folder dialogs

PICK_PS = r'''
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
Add-Type -AssemblyName System.Windows.Forms
[System.Windows.Forms.Application]::EnableVisualStyles()
$o = New-Object System.Windows.Forms.Form
$o.TopMost = $true; $o.ShowInTaskbar = $false; $o.StartPosition = 'CenterScreen'; $o.Size = New-Object System.Drawing.Size(1, 1)
$o.Opacity = 0; $o.Show(); $o.Activate()
$kind = $env:SF3_PICK_KIND; $start = $env:SF3_PICK_START
if ($kind -eq 'folder') {
  $d = New-Object System.Windows.Forms.FolderBrowserDialog
  $d.Description = $env:SF3_PICK_TITLE; $d.ShowNewFolderButton = $true
  if ($start -and (Test-Path -LiteralPath $start)) { $d.SelectedPath = $start }
  if ($d.ShowDialog($o) -eq 'OK') { [Console]::Out.Write($d.SelectedPath) }
} else {
  $d = New-Object System.Windows.Forms.OpenFileDialog
  $d.Title = $env:SF3_PICK_TITLE; $d.Filter = $env:SF3_PICK_FILTER; $d.Multiselect = ($kind -eq 'files')
  if ($start -and (Test-Path -LiteralPath $start)) { $d.InitialDirectory = $(if (Test-Path -LiteralPath $start -PathType Leaf) { Split-Path -Parent $start } else { $start }) }
  if ($d.ShowDialog($o) -eq 'OK') { [Console]::Out.Write(($d.FileNames -join "`n")) }
}
$o.Close()
'''


def pick(kind, start='', title=''):
    """the paths the player chose ([] if cancelled). Windows' own dialogs through PowerShell (Windows PowerShell 5.1 is
    on every Windows 10 and 11), because the bundled python has no tkinter and no ctypes."""
    flt = {'disc': t('msg.dialog.disc_images') + '|*.cue;*.iso;*.bin;*.img|' + t('msg.dialog.all_files') + '|*.*',
           'files': t('msg.dialog.all_files') + '|*.*'}.get(kind, t('msg.dialog.all_files') + '|*.*')
    env = dict(os.environ, SF3_PICK_KIND='files' if kind == 'files' else ('folder' if kind == 'folder' else 'file'),
               SF3_PICK_START=start or '', SF3_PICK_TITLE=title or '', SF3_PICK_FILTER=flt)
    enc = base64.b64encode(PICK_PS.encode('utf-16-le')).decode()
    exe = shutil.which('powershell') or 'powershell.exe'
    with LOCK:
        r = subprocess.run([exe, '-NoProfile', '-NonInteractive', '-STA', '-ExecutionPolicy', 'Bypass', '-EncodedCommand', enc],
                           capture_output=True, env=env, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    if r.returncode != 0:
        raise RuntimeError(t('msg.dialog.no_dialog') + ' ' + r.stderr.decode('utf-8', 'replace')[-200:])
    return [os.path.normpath(x) for x in r.stdout.decode('utf-8', 'replace').split('\n') if x.strip()]


# ------------------------------------------------------------------ jobs: a run of sf3install.py

class Job:
    def __init__(self, kind, args, env=None):
        self.id = secrets.token_hex(4)
        self.kind, self.args = kind, args
        self.lines, self.discs, self.saves, self.problems = [], [], [], []
        self.facts = {}                  # '@json {...}' lines: values with any characters in them (pointer, log_file), not read from the text
        self.progress, self.step, self.rc, self.status = None, None, None, 'running'
        self.t0 = time.time()
        self.proc = subprocess.Popen([sys.executable, '-I', '-B', '-X', 'utf8', SF3INSTALL] + args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                     env=dict(os.environ, **(env or {}), PYTHONIOENCODING='utf-8'), cwd=INSTALLER,
                                     creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
        for raw in self.proc.stdout:
            line = raw.decode('utf-8', 'replace').rstrip('\r\n')
            with LOCK:
                try:
                    if line.startswith('@json '): self.facts.update(json.loads(line[6:]))
                    elif line.startswith('@disc '): self.discs.append(json.loads(line[6:]))
                    elif line.startswith('@save '): self.saves.append(json.loads(line[6:]))
                    elif line.startswith('@saveproblem '): self.problems.append(json.loads(line[13:]))
                    elif line.startswith('@progress '):
                        _, step, d, n, *text = line.split(None, 4)
                        self.progress = dict(step=step, done=int(d), total=int(n), text=text[0] if text else '')
                    else:
                        self.lines.append(line)
                        m = re.match(r'^(identify|files:\w+|pipeline:\w+|banks|record):$', line)
                        if m: self.step = m.group(1)
                except (ValueError, json.JSONDecodeError):
                    self.lines.append(line)
        self.rc = self.proc.wait()
        with LOCK:
            if self.status == 'running': self.status = 'done' if self.rc in (0,) else 'failed'

    def cancel(self):
        with LOCK:
            if self.status == 'running':
                self.status = 'cancelled'
                self.proc.terminate()

    def view(self, since=0):
        with LOCK:
            return dict(id=self.id, kind=self.kind, status=self.status, rc=self.rc, step=self.step, progress=self.progress,
                        elapsed=int(time.time() - self.t0), n=len(self.lines), lines=self.lines[since:], discs=list(self.discs),
                        saves=list(self.saves), problems=list(self.problems), facts=dict(self.facts))


JOB = [None]


def start_job(kind, args, env=None):
    with LOCK:
        if JOB[0] and JOB[0].status == 'running': raise RuntimeError(t('msg.busy'))
        JOB[0] = Job(kind, args, env)
        return JOB[0]


# ------------------------------------------------------------------ what the page asks

def default_saves():
    return os.path.join(os.environ.get('APPDATA') or os.path.expanduser('~'), 'SF3Sync', 'SF3PC', 'saves')


def default_install():
    """a per-user install's suggested folder"""
    return os.path.join(os.environ.get('LOCALAPPDATA') or os.path.expanduser('~'), 'SF3PC')


def default_portable():
    """a portable install's suggested folder: 'Shining Force III Definitive Edition' next to the setup (a sibling of the
    folder the setup is unpacked in: the bundle's root, or tools/ in a checkout; the owner's choice, 28 Nov 2026)"""
    root = os.path.dirname(INSTALLER)
    return os.path.join(os.path.dirname(root), 'Shining Force III Definitive Edition')


def program():
    for c in (CFG.get('program'), os.environ.get('SF3PC_PROGRAM'), os.path.join(INSTALLER, 'sf3pc64.exe'),
              os.path.join(os.path.dirname(INSTALLER), 'sf3pc64.exe')):
        if c and os.path.isfile(c): return os.path.abspath(c)
    return shutil.which('sf3pc64')


def state():
    return dict(ready_slots=READY_SLOTS, banks_slots=list(BANKS_SLOTS), program=program(),
                defaults=dict(discs=CFG.get('discs') or '', install=CFG.get('install') or default_portable(),
                              install_peruser=CFG.get('install') or default_install(), kind='portable',
                              saves=CFG.get('saves') or default_saves(), pointer=CFG.get('pointer')),
                default_saves=default_saves(), saves_fixed=bool(CFG.get('saves')))


def find_cues(folder, depth=2):
    out = []
    base = os.path.abspath(folder)
    for root, dirs, files in os.walk(base):
        if root[len(base):].count(os.sep) >= depth: dirs[:] = []
        dirs.sort()
        out += [os.path.join(root, f) for f in sorted(files) if f.lower().endswith('.cue')]
    return out


def patch_folder(path):
    """the translation's Patches folder, as the builder's card reads it (SF3Sync discs.patch_folder): the folder itself or the
    one above it; its items are the folders holding a metadata.json. {state: ok|missing|wrong, path, items, found}"""
    p = os.path.normpath(os.path.expanduser((path or '').strip().strip('"')))
    r = dict(state='missing', path=p, items=0, found=os.path.isdir(p))
    if not path or not r['found']: return r
    if os.path.isdir(os.path.join(p, 'Patches')): p = r['path'] = os.path.join(p, 'Patches')
    r['items'] = sum(1 for d in os.listdir(p) if os.path.isfile(os.path.join(p, d, 'metadata.json')))
    r['state'] = 'ok' if r['items'] else 'wrong'
    return r


def free_space(path):
    p = os.path.abspath(path)
    while p and not os.path.exists(p):
        q = os.path.dirname(p)
        if q == p: break
        p = q
    return shutil.disk_usage(p).free, p


RECORD = 'sf3pc_install.json'      # (the install record sf3install.py writes into the folder)
KNOWN_STEPS = ('identify', 'files:S1', 'files:S2', 'files:S3', 'files:PD', 'trv', 'pipeline:ports', 'pipeline:pd', 'banks', 'record')


def existing(folder):
    """what an install folder already holds, from its record: {found, kind, discs, linked, translation, steps, unfinished,
    missing}. unfinished: the steps that failed or never ended (a record whose last run stopped), so the window can offer
    "Carry on" instead of starting over; missing: the recorded disc images no longer where they were"""
    p = os.path.join(os.path.normpath((folder or '').strip().strip('"') or '.'), RECORD)
    if not folder or not os.path.isfile(p): return dict(found=False)
    try:
        rec = json.load(open(p, encoding='utf-8'))
        steps = {k: (v or {}).get('state') for k, v in (rec.get('steps') or {}).items() if k in KNOWN_STEPS}
    except (OSError, ValueError, AttributeError):
        return dict(found=True, readable=False, unfinished=[], steps={})
    unfinished = [k for k, v in steps.items() if v in ('failed', 'running')]
    if steps.get('record') != 'done' and 'record' not in unfinished: unfinished.append('record')
    discs, linked = rec.get('discs') or {}, rec.get('linked') or {}
    tr = ((rec.get('sources') or {}).get('translation') or {}).get('path') or ''
    why = {k: (v or {}).get('why', '') for k, v in (rec.get('steps') or {}).items() if (v or {}).get('state') == 'failed'}
    return dict(found=True, readable=True, kind=shared.record_kind(rec), discs=discs, linked=linked, translation=tr, steps=steps,
                unfinished=unfinished, why=why, missing=[s for s, f in {**discs, **{'link ' + s: f for s, f in linked.items() if f not in discs.values()}}.items() if not os.path.isfile(f)])


def api(path, body, query):
    if path == '/api/wording': return wording()
    if path == '/api/state': return state()
    if path == '/api/ping':
        CFG['ping'] = time.time()
        return {}
    if path == '/api/pick':
        return dict(paths=pick(body.get('kind', 'folder'), body.get('start', ''), body.get('title', '')))
    if path == '/api/scan':
        if body.get('file') and not os.path.isfile(body['file']): return dict(started=False, count=0, missing=True)      # (a typed path that is not a file)
        cues = [body['file']] if body.get('file') else find_cues(body['folder'])
        if not cues: return dict(started=False, count=0)
        j = start_job('identify', ['identify'] + cues)
        return dict(started=True, count=len(cues), job=j.id)
    if path == '/api/patch':
        return patch_folder(body.get('path', ''))
    if path == '/api/existing':
        return existing(body.get('folder', ''))
    if path == '/api/space':
        free, on = free_space(body['path'])
        return dict(free=free, on=on)
    if path == '/api/install':
        problem = shared.folder_problem(body['folder'], os.path.isfile(os.path.join(os.path.normpath(body['folder']), RECORD)))
        if problem: raise RuntimeError(problem)
        if any(s in body['discs'] for s in BANKS_SLOTS) and not all(s in body['discs'] for s in ('S1', 'S2', 'S3')):
            raise RuntimeError(t('msg.banks_need_all'))
        portable = body.get('kind', 'portable') != 'per-user'
        args = ['install', body['folder'], '--progress'] + (['--portable'] if portable else ['--per-user'])
        if program(): args += ['--program', program()]
        args += [x for s, p in body['discs'].items() for x in ('--disc', f'{s}={p}')]
        args += [x for s, p in (body.get('linked') or {}).items() for x in ('--linked', f'{s}={p}')]   # (translation images: the pipeline's text input, never installed)
        if body.get('translation'): args += ['--translation', body['translation']]      # (the patcher's Patches folder, optional: recorded with the install)
        if any(s in body['discs'] for s in BANKS_SLOTS): args += ['--pipeline']     # (the pipeline's steps and the banks step)
        ptr = body.get('pointer') or CFG.get('pointer')
        if portable: pass                                             # (a portable install has no pointer)
        elif body.get('no_default'): args += ['--pointer', 'none']
        elif ptr: args += ['--pointer', ptr]
        return dict(job=start_job('install', args).id)
    if path == '/api/saves':
        exe = program()
        if not exe: raise RuntimeError(t('msg.no_program'))
        base = ['saves', 'import'] + body['paths'] + ['--program', exe, '--saves', body['saves']]
        if body['action'] == 'plan': args = base + ['--plan']
        else: args = base + (['--replace-names'] + body['replace'] if body.get('replace') else [])
        return dict(job=start_job('saves-' + body['action'], args).id)
    if path == '/api/job':
        j = JOB[0]
        return j.view(int(query.get('since', ['0'])[0])) if j else dict(status='none')
    if path == '/api/cancel':
        if JOB[0]: JOB[0].cancel()
        return {}
    if path == '/api/reveal':
        p = body['path']
        if os.path.isdir(p): os.startfile(p)
        return {}
    if path == '/api/play':
        exe = program()
        own = os.path.join(body['folder'], 'sf3pc64.exe')
        if body.get('kind', 'portable') != 'per-user' and os.path.isfile(own):
            # a portable install: its own program, started with nothing else (it finds the folder, its saves and its settings)
            args, usual, cwd = [own], os.path.join(body['folder'], 'saves'), body['folder']
        else:
            if not exe: raise RuntimeError(t('msg.no_program'))
            args, usual, cwd = [exe], default_saves(), os.path.dirname(exe)
            if body.get('pointer'): args += ['--install-pointer', body['pointer']]
            elif body.get('use_default_pointer'): pass
            else: args += [body['folder']]
        if body.get('saves') and os.path.normcase(os.path.abspath(body['saves'])) != os.path.normcase(os.path.abspath(usual)): args += ['--saves', body['saves']]
        subprocess.Popen(args, cwd=cwd)
        return dict(started=args)
    if path == '/api/quit':
        threading.Timer(0.3, CFG['server'].shutdown).start()      # (a normal exit: the bundle's trace records the modules at exit)
        return {}
    raise KeyError(path)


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

    def do_GET(self):
        if not self._host_ok(): return self._send(403, {'error': 'host'})
        self._seen()
        u = urllib.parse.urlparse(self.path)
        p = u.path
        try:
            if p == '/':
                html = open(os.path.join(STATIC, 'index.html'), encoding='utf-8').read()
                return self._send(200, html.replace('{{TOKEN}}', TOKEN).replace('{{TITLE}}', t('ui.nav.title')).encode('utf-8'), 'text/html')
            if p.startswith('/api/'):
                return self._send(200, api(p, {}, urllib.parse.parse_qs(u.query)))
            for pre, root, allow in (('/static/', os.path.join(os.environ['SF3SYNC_ROOT'], 'tools', 'builder', 'static'), SHARED),
                                     ('/app/', STATIC, None)):
                if p.startswith(pre):
                    rel = p[len(pre):]
                    if '..' in rel or (allow and rel not in allow): return self._send(404, {'error': 'not found'})
                    f = os.path.join(root, *rel.split('/'))
                    if not os.path.isfile(f): return self._send(404, {'error': 'not found'})
                    ct = {'.css': 'text/css', '.js': 'text/javascript', '.svg': 'image/svg+xml'}.get(os.path.splitext(f)[1], 'application/octet-stream')
                    return self._send(200, open(f, 'rb').read(), ct)
            return self._send(404, {'error': 'not found'})
        except Exception as ex:
            return self._send(500, {'error': str(ex)})

    def do_POST(self):
        if not self._host_ok() or self.headers.get('X-SF3-Token') != TOKEN: return self._send(403, {'error': 'token'})
        self._seen()
        n = int(self.headers.get('Content-Length') or 0)
        try:
            body = json.loads(self.rfile.read(n) or b'{}')
            return self._send(200, api(urllib.parse.urlparse(self.path).path, body, {}))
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
    for f in [os.path.join(STATIC, 'app.js'), os.path.abspath(__file__)]:
        used |= set(re.findall(r"""\bt\(\s*['"]([a-z0-9_.]+)['"]""", open(f, encoding='utf-8').read()))
    used |= set(re.findall(r'data-t(?:-[a-z-]+)?="([a-z0-9_.]+)"', open(os.path.join(STATIC, 'index.html'), encoding='utf-8').read()))
    used.add('ui.nav.title')
    # keys the page builds from a name (t('ui.slot.' + slot)): listed here so the check knows them
    names = ('discs', 'where', 'saves', 'install', 'play')
    used |= {f'ui.slot.{x}' for x in ('S1', 'S2', 'S3', 'PD')} | {f'ui.steps.{x}' for x in names} | {f'ui.steps.title_{x}' for x in names}
    used |= {f'ui.where.{x}' for x in ('kind_portable', 'kind_peruser', 'kind_portable_help', 'kind_peruser_help', 'folder_note_portable', 'folder_note_peruser')}
    used |= {f'ui.discs.expect_{x}' for x in ('s1', 's2', 's3', 'pd')} | {'ui.discs.use_banks', 'ui.discs.use_s3', 'ui.discs.patch_none'}
    used |= {'ui.saves.keep', 'ui.saves.replace', 'ui.saves.dev_internal', 'ui.saves.dev_cartridge'}
    used -= {'ui.saves.', 'ui.slot.', 'ui.steps.', 'ui.steps.title_', 'ui.saves.dev_'}
    print('missing from the file:', sorted(used - have) or 'none')
    print('in the file, not used:', sorted(have - used) or 'none')
    return 1 if used - have else 0


def main():
    import argparse
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('cmd', nargs='?', choices=['check'])
    ap.add_argument('--no-open', action='store_true', help='start the server only (the address is printed)')
    ap.add_argument('--port', type=int, default=0)
    ap.add_argument('--program', help='sf3pc64.exe (else SF3PC_PROGRAM, else beside the installer)')
    ap.add_argument('--discs', help="the folder the first page starts with")
    ap.add_argument('--install', help='the install folder the second page starts with')
    ap.add_argument('--saves', help="the PC's save folder the import goes to (default: the program's own)")
    ap.add_argument('--pointer', help="where the install pointer goes: a file (else SF3PC_INSTALL_POINTER, else the user's APPDATA)")
    ap.add_argument('--export', help='SF3SYNC_ROOT: the shared pipeline tree (the builder\'s stylesheet and the installer\'s identification)')
    a = ap.parse_args()
    if a.export: os.environ['SF3SYNC_ROOT'] = os.path.abspath(a.export)
    if not os.path.isfile(os.path.join(os.environ.get('SF3SYNC_ROOT', ''), 'tools', 'builder', 'static', 'css', 'builder.css')):
        raise SystemExit('SF3SYNC_ROOT must name the SF3Sync tree (tools/builder/static/css/builder.css): a checkout or an export')
    if a.cmd == 'check': sys.exit(check())
    CFG.update(program=a.program, discs=a.discs, install=a.install, saves=a.saves, pointer=a.pointer or os.environ.get('SF3PC_INSTALL_POINTER'))
    srv = ThreadingHTTPServer(('127.0.0.1', a.port), Handler)
    CFG['server'] = srv
    url = f'http://127.0.0.1:{srv.server_address[1]}/'
    print('SF3PC setup:', url, flush=True)
    if not a.no_open or os.environ.get('SF3PC_IDLE_S'):
        if not a.no_open: open_window(url)
        # the window closed (no request from the page for a long while) and nothing running: the server goes too. After a failed or
        # stopped job the window is waiting for "Try again": the server stays (KEEP_AFTER_FAILURE_S)
        def watch():
            while True:
                time.sleep(5)
                j = JOB[0]
                limit = KEEP_AFTER_FAILURE_S if j and j.status in ('failed', 'cancelled') else IDLE_S
                if CFG.get('seen') and time.time() - CFG['seen'] > limit and not (j and j.status == 'running'):
                    print(f'SF3PC setup: no page has asked for {limit} s and nothing is running: the helper ends', flush=True)
                    CFG['server'].shutdown(); return
        threading.Thread(target=watch, daemon=True).start()
    try: srv.serve_forever()
    except KeyboardInterrupt: pass


if __name__ == '__main__':
    main()
