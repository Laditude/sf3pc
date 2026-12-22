"""The one app's front door (11 Dec 2026; docs/INSTALL.md "The front door"): what the setup's sf3pc-launcher.exe and
sf3pc-setup.cmd start. It runs the builder's own server, SF3SYNC_ROOT/tools/builder/server.py, in this process (as
`python server.py` would run it), with SF3PC's pcapp attached: the setup, the builder and the launcher are one app.

    python -I -B installer/front.py [--port N] [--open ADDRESS] [--no-browser] [--data DIR] [--dry-run] [server.py's own options]

SF3SYNC_ROOT names the builder's tree: the bundle's sf3sync_src\\<export> (the exe and the .cmd set it), or a checkout. This
file sets the rest of the environment before the server starts:
- SF3PC_INSTALLER: this file's folder, which holds pcapp (always: the front door is this installer's);
- SF3SYNC_BUILDER_DATA: the builder's data folder (its settings, pcapp.json, mods): --data, else the variable when it is set,
  else %APPDATA%\\SF3Sync\\SF3PC\\builder, beside SF3PC's own user data (the saves, the install pointer);
- SF3_NO_DEV_DISCS=1: the builder suggests no developer's disc paths;
- SF3_NO_DEV_TOOLCHAIN=1 (22 Dec 2026): a Saturn image build takes its compilers from the setup's own saturn_toolchain folder
  (SF3 Decomp's tools/build_paths.py), never from the developer's folders, so a setup on the developer's computer builds as it
  does on any other;
- BROWSER, when it is not set: Edge's or Chrome's app window (--app, the way setup's window opened), so the builder's own
  start (Python's webbrowser) opens the page there; with neither, the default browser.

The platform: the page opens on the builder's saved one (its settings.json). The front door preselects PC only when none is
saved yet (a first start from the PC setup). A saved platform is the player's choice and stays: one who last chose Saturn
lands on Saturn. (The owner, 11 Dec 2026: the presets preselect and signpost, they don't oblige or force.) The preselection
is the server's `--platform pc` (that start only; the page reads /api/state's start_platform) when the builder has it, else,
for an older builder, a write of the `platform` key to its settings.

The page address (server.py --open), unless --open is given:
- the platform this start opens on is PC (the saved one, else the preselection) and an install the app can use exists
  (pcapp's own rule, pcapp.app.found_install: pcapp.json's install, else the portable folder beside the setup, else the
  install pointer's): #build/build, the Build step, which on PC is Launch (the launcher's role). (With --platform nothing
  is saved, so an install made at the first start finds no saved platform at the next one: the preselection is PC, and
  the page opens ready to Launch.)
- else #build/link: the builder's home, the edition cards with the Saturn and PC sections.

The end: `--idle-exit 15` when the builder has it (the server ends 15 minutes after its page went away, never during a job:
setup's own window ended so); an older builder runs until Quit (/api/pc/quit).

Each server option (--open, --platform, --idle-exit) is passed only when the export's server.py has it, so an older export's
server still starts.

The art (11 Dec 2026, art1): a setup made with the owner's art (bundle.py --art) has it in its art folder, beside installer.
The builder serves /art/<name> only from its data folder's art folder, so each start copies into SF3SYNC_BUILDER_DATA's art
folder each file of the setup's that is missing there or differs (another size; the same size, another time and another SHA-1). The folder's
other files (the player's own) are never changed or deleted; a file that can't be written is named in the line and the start
goes on. One line says what was done (--dry-run: what would be; nothing is written).

The port is fixed (8735, not the developer builder's 8730), so a second start finds the app running: the builder's own start
then only opens its page. When the app on the port is another setup folder's (its /api/pc/state data.installer is not this
folder), it is asked to quit (/api/pc/quit, refused while it runs a job) and this one starts in its place; a newer setup
never opens an older one's page.
"""
import os, re, sys, json, time, runpy, shutil, hashlib, argparse, urllib.error, urllib.request

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path: sys.path.insert(0, HERE)        # (python -I leaves the script's folder off sys.path)

PORT = 8735                                               # (the developer's builder.bat uses 8730, the editors 8723)
HOME, LAUNCH = '#build/link', '#build/build'
WINDOW = '1280,860'                                       # (the app window's first size: the builder's step pages fit it)
IDLE_MINUTES = 15                                         # (setup's own window ended 15 minutes after it was closed)
ART = 'art'                                               # (the setup's art\ and the builder's data folder's: bundle.py ART)


def say(*a):
    print('front door:', *a, flush=True)
    return ' '.join(map(str, a))


def default_data():
    """the builder's data folder for this user: beside SF3PC's own user data (pcapp.setup_core.default_saves's folder)"""
    return os.path.join(os.environ.get('APPDATA') or os.path.expanduser('~'), 'SF3Sync', 'SF3PC', 'builder')


def app_browser():
    """BROWSER's value for Python's webbrowser: Edge's or Chrome's app window at the address (%s), started in the background
    (the trailing &), or None when neither is found or its path can't be written in that form"""
    from pcapp.dialogs import find_app_browser
    b = find_app_browser()
    if not b or '"' in b or os.pathsep in b: return None
    return f'"{b}" --app=%s --window-size={WINDOW} &'


def server_options(server):
    """the options of ours the builder's server.py has: {'--open', '--platform', '--idle-exit'} or fewer (an older export's
    server has fewer; c4854df3 has --open only). Read from its source: its argparse names each one quoted."""
    src = open(server, encoding='utf-8', errors='replace').read()
    return {o for o in ('--open', '--platform', '--idle-exit') if f"'{o}'" in src or f'"{o}"' in src}


def given(rest, opt):
    """True when the caller passed OPT itself (in server.py's options): then it is not added"""
    return any(x == opt or x.startswith(opt + '=') for x in rest)


def http(port, path, method='GET', token=None, timeout=3):
    """(status, body bytes) of a call to the app on PORT; None when nothing answers there"""
    rq = urllib.request.Request(f'http://127.0.0.1:{port}{path}', method=method, data=b'{}' if method == 'POST' else None)
    if method == 'POST': rq.add_header('Content-Type', 'application/json')
    if token: rq.add_header('X-SF3-Token', token)
    try:
        with urllib.request.urlopen(rq, timeout=timeout) as r: return r.status, r.read()
    except urllib.error.HTTPError as ex:
        return ex.code, ex.read()
    except (OSError, ValueError):
        return None


def free(port, secs):
    """True once nothing answers on PORT (within SECS)"""
    for _ in range(int(secs * 10)):
        if http(port, '/api/tools', timeout=1) is None: return True
        time.sleep(0.1)
    return False


def replace_other(port):
    """another setup folder's app on PORT is asked to quit, so this one starts there. -> what was found: 'none', 'ours',
    'quit' (it ended), 'busy' (it runs a job: its page is opened instead), 'other' (not this app: the builder's start then
    opens its page or says the port is taken)"""
    r = http(port, '/api/pc/state')
    if r is None: return 'none'
    st, body = r
    try: d = json.loads(body) if st == 200 else {}
    except ValueError: d = {}
    if st != 200 or not isinstance(d, dict) or not d.get('available'): return 'other'
    there = (d.get('data') or {}).get('installer')
    if there and os.path.normcase(os.path.abspath(there)) == os.path.normcase(HERE): return 'ours'
    page = http(port, '/')
    m = re.search(rb'<meta name="sf3-token" content="([^"]+)">', page[1]) if page and page[0] == 200 else None
    if not m: return 'other'
    r = http(port, '/api/pc/quit', 'POST', m.group(1).decode('ascii', 'replace'), timeout=10)
    if not r or r[0] != 200:
        say(f'the app on port {port} is another setup folder\'s ({there or "unknown"}) and is busy: its page opens')
        return 'busy'
    ok = free(port, 20)
    say(f'the app on port {port} was another setup folder\'s ({there or "unknown"}): ' + ('it quit' if ok else 'it did not quit in 20 s'))
    return 'quit' if ok else 'busy'


def builder_paths(root):
    """the builder's own app_paths (its data folder is SF3SYNC_BUILDER_DATA's, set before this)"""
    bdir = os.path.join(root, 'tools', 'builder')
    if bdir not in sys.path: sys.path.insert(0, bdir)
    import app_paths
    return app_paths


def saved_platform(root):
    """the platform saved in the builder's settings file ('saturn' or 'pc'), None when none is saved yet. (The file itself is
    read: the builder's load_settings fills in its default, Saturn, for a missing key.)"""
    try:
        with open(builder_paths(root).SETTINGS_FILE, encoding='utf-8') as f: s = json.load(f)
    except (OSError, ValueError):
        return None
    p = s.get('platform') if isinstance(s, dict) else None
    return p if p in ('saturn', 'pc') else None


def preselect_pc_in_settings(root):
    """the first start's preselection for a builder without --platform: its saved platform set to PC (its own
    app_paths.save_settings, the `platform` key only). This is the only write the front door makes to the builder's
    settings, and only when no platform is saved: a saved one is the player's and is never changed here. A builder with
    --platform (the decomp's pgm5 and later) gets that instead, and this write is not made."""
    builder_paths(root).save_settings({'platform': 'pc'})


def sha1(p):
    h = hashlib.sha1()
    with open(p, 'rb') as f:
        for b in iter(lambda: f.read(1 << 20), b''): h.update(b)
    return h.hexdigest()


def same_file(src, dst):
    """True when DST holds SRC's bytes: the same size and the same modification time (sync_art's copies keep the setup's
    time), else the same size and SHA-1. False when DST is missing"""
    try: s, d = os.stat(src), os.stat(dst)
    except OSError: return False
    if s.st_size != d.st_size: return False
    if abs(s.st_mtime - d.st_mtime) < 1: return True
    try: return sha1(src) == sha1(dst)
    except OSError: return False


def sync_art(src, dst, dry=False):
    """the setup's art folder SRC into the builder's DST (data folder\\art, what /art/<name> serves): each file of SRC missing
    from DST or differing is copied (to a temporary name, then renamed over the old one, its time kept). DST's other files are
    the player's: never changed or deleted. A file that can't be read or written is named and skipped; this never stops the
    start. DRY: nothing written. -> the line it said"""
    if not os.path.isdir(src): return say('art: this setup has none (the page shows plain cards)')
    try: names = sorted(n for n in os.listdir(src) if os.path.isfile(os.path.join(src, n)))
    except OSError as ex: return say(f'art: {src} not read ({ex}): not copied')
    todo = [n for n in names if not same_file(os.path.join(src, n), os.path.join(dst, n))]
    if dry: return say(f'art: {len(names)} files in {src}; would copy {len(todo)} into {dst}' + (f' ({", ".join(todo)})' if todo else ''))
    done, bad = [], []
    for n in todo:
        tmp = os.path.join(dst, f'.{n}.{os.getpid()}.tmp')
        try:
            os.makedirs(dst, exist_ok=True)
            shutil.copy2(os.path.join(src, n), tmp)
            os.replace(tmp, os.path.join(dst, n))
            done.append(n)
        except OSError as ex:
            bad.append(f'{n}: {ex.strerror or ex}')
            try: os.remove(tmp)
            except OSError: pass
    return say(f'art: {len(names)} files in {src}: {len(done)} copied into {dst}, {len(names) - len(todo)} already there'
               + (f'; {len(bad)} not copied ({"; ".join(bad)})' if bad else ''))


def main():
    # (13 Dec 2026, review) the log in UTF-8, as sf3install.main's: started from sf3pc-launcher.exe, stdout is a file in the Windows
    # code page (python -I ignores PYTHONUTF8), and a path with a letter outside it (the user's folder) stopped the launcher at its
    # first message. The builder's server runs in this process (runpy, below), so it is covered too
    for stream in (sys.stdout, sys.stderr):
        try: stream.reconfigure(encoding='utf-8', errors='backslashreplace')
        except (AttributeError, ValueError): pass
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0], allow_abbrev=False)
    ap.add_argument('--port', type=int, default=PORT, help=f'the app\'s port (default {PORT})')
    ap.add_argument('--open', metavar='ADDRESS', help=f'the page address to open (default: {LAUNCH} on PC with an install, else {HOME})')
    ap.add_argument('--no-browser', action='store_true', help='start the server only (the address is printed)')
    ap.add_argument('--data', help='the builder\'s data folder (default: SF3SYNC_BUILDER_DATA, else %%APPDATA%%\\SF3Sync\\SF3PC\\builder)')
    ap.add_argument('--dry-run', action='store_true', help='say what would start, start nothing')
    a, rest = ap.parse_known_args()
    root = os.environ.get('SF3SYNC_ROOT') or ''
    server = os.path.join(root, 'tools', 'builder', 'server.py')
    if not os.path.isfile(server):
        raise SystemExit(f'SF3SYNC_ROOT must name the builder\'s tree (tools/builder/server.py): {root or "not set"}')
    os.environ['SF3PC_INSTALLER'] = HERE
    data = os.path.abspath(a.data or os.environ.get('SF3SYNC_BUILDER_DATA') or default_data())
    os.environ['SF3SYNC_BUILDER_DATA'] = data
    os.environ['SF3_NO_DEV_DISCS'] = '1'
    os.environ['SF3_NO_DEV_TOOLCHAIN'] = '1'
    if not os.environ.get('BROWSER'):
        b = app_browser()
        if b: os.environ['BROWSER'] = b
    has = server_options(server)
    from pcapp import app
    inst = app.found_install(data)
    saved = saved_platform(root)
    platform = saved or 'pc'                              # (what this start opens on: the saved one, else PC preselected)
    address = a.open if a.open is not None else (LAUNCH if inst and platform == 'pc' else HOME)
    if address and '--open' not in has:
        say('this builder has no --open (it is older than the decomp\'s c4854df3): its page opens where it starts')
        address = ''
    argv = ['--port', str(a.port)] + (['--open', address] if address else [])
    preselect = '' if saved or given(rest, '--platform') else ('option' if '--platform' in has else 'settings')
    if preselect == 'option': argv += ['--platform', 'pc']          # (this start only; the saved settings are left as they are)
    if '--idle-exit' in has and not given(rest, '--idle-exit'): argv += ['--idle-exit', str(IDLE_MINUTES)]
    argv += (['--no-browser'] if a.no_browser else []) + rest
    say(f'SF3SYNC_ROOT={root}')
    say(f'SF3PC_INSTALLER={HERE}')
    say(f'SF3SYNC_BUILDER_DATA={data}')
    say(f'BROWSER={os.environ.get("BROWSER") or "(the default browser)"}')
    say(f'server options: {" ".join(sorted(has)) or "none of ours"}')
    say('saved platform: ' + (saved or {'option': 'none yet: PC preselected (--platform pc)',
                                         'settings': "none yet: PC preselected (the builder's settings: it has no --platform)",
                                         '': 'none yet'}[preselect]))
    say(f'install: {inst or "none yet"}; page: {address or "(as the builder opens it)"}; port {a.port}')
    sync_art(os.path.join(os.path.dirname(HERE), ART), os.path.join(data, ART), a.dry_run)     # (the setup's art\, beside installer\)
    if a.dry_run: return 0
    if preselect == 'settings':
        preselect_pc_in_settings(root)
        say("no saved platform yet: PC preselected in the builder's settings")
    replace_other(a.port)
    say('server:', server, *argv)
    sys.argv = [server] + argv
    runpy.run_path(server, run_name='__main__')
    return 0


if __name__ == '__main__':
    sys.exit(main())
