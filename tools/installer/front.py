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
- BROWSER, when it is not set: Edge's or Chrome's app window (--app, the way setup's window opened), so the builder's own
  start (Python's webbrowser) opens the page there; with neither, the default browser.

The page address (server.py --open), unless --open is given:
- an install the app can use exists (pcapp's own rule, pcapp.app.found_install: pcapp.json's install, else the portable
  folder beside the setup, else the install pointer's): #build/build, the Launch step (the launcher's role). The builder's
  saved platform is set to PC first (the builder's own app_paths.save_settings, the `platform` key only), so the page opens
  on PC, where the Build step is Launch;
- else #build/link: the builder's home, the edition cards with the Saturn and PC sections.

The port is fixed (8735, not the developer builder's 8730), so a second start finds the app running: the builder's own start
then only opens its page. When the app on the port is another setup folder's (its /api/pc/state data.installer is not this
folder), it is asked to quit (/api/pc/quit, refused while it runs a job) and this one starts in its place; a newer setup
never opens an older one's page.
"""
import os, re, sys, json, time, runpy, argparse, urllib.error, urllib.request

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path: sys.path.insert(0, HERE)        # (python -I leaves the script's folder off sys.path)

PORT = 8735                                               # (the developer's builder.bat uses 8730, the editors 8723)
HOME, LAUNCH = '#build/link', '#build/build'
WINDOW = '1280,860'                                       # (the app window's first size: the builder's step pages fit it)


def say(*a):
    print('front door:', *a, flush=True)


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


def builder_settings_pc(root):
    """the builder's saved platform set to PC (its own app_paths, the `platform` key only; the Saturn's selection is kept), so
    the page opens on PC; True when it was already"""
    bdir = os.path.join(root, 'tools', 'builder')
    if bdir not in sys.path: sys.path.insert(0, bdir)
    import app_paths
    if app_paths.load_settings().get('platform') == 'pc': return True
    app_paths.save_settings({'platform': 'pc'})
    return False


def main():
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0], allow_abbrev=False)
    ap.add_argument('--port', type=int, default=PORT, help=f'the app\'s port (default {PORT})')
    ap.add_argument('--open', metavar='ADDRESS', help=f'the page address to open (default: {LAUNCH} with an install, else {HOME})')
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
    if not os.environ.get('BROWSER'):
        b = app_browser()
        if b: os.environ['BROWSER'] = b
    from pcapp import app
    inst = app.found_install(data)
    address = a.open if a.open is not None else (LAUNCH if inst else HOME)
    if address and "'--open'" not in open(server, encoding='utf-8', errors='replace').read():
        say('this builder has no --open (it is older than the decomp\'s c4854df3): its page opens where it starts')
        address = ''
    say(f'SF3SYNC_ROOT={root}')
    say(f'SF3PC_INSTALLER={HERE}')
    say(f'SF3SYNC_BUILDER_DATA={data}')
    say(f'BROWSER={os.environ.get("BROWSER") or "(the default browser)"}')
    say(f'install: {inst or "none yet"}; page: {address or "(as the builder opens it)"}; port {a.port}')
    if a.dry_run: return 0
    if inst and a.open is None:
        was = builder_settings_pc(root)
        if not was: say("the builder's saved platform set to PC (the launcher's role)")
    replace_other(a.port)
    argv = ['--port', str(a.port)] + (['--open', address] if address else []) + (['--no-browser'] if a.no_browser else []) + rest
    say('server:', server, *argv)
    sys.argv = [server] + argv
    runpy.run_path(server, run_name='__main__')
    return 0


if __name__ == '__main__':
    sys.exit(main())
