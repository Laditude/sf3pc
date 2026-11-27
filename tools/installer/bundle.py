"""The installer's bundle (P7, docs/INSTALL.md "The bundle"): the installer, the shared pipeline's files and an embedded Python in one folder.

    python -I tools/installer/bundle.py tracer  OUT_DIR  --embed UNPACKED
    python -I tools/installer/bundle.py build   OUT_DIR  --embed UNPACKED --export SF3SYNC_ROOT --trace LOG_DIR [--zip FILE] [--no-decomp | --whole-export]

UNPACKED is python.org's embeddable package (python-3.x.y-embed-amd64.zip) unpacked; it is only read. SF3SYNC_ROOT is the
shared pipeline (SF3Sync's tree, a checkout or a read-only export); it is only read.

Nothing is listed by hand. What goes in is what a real install opened:

1. `tracer` makes a copy of the embeddable Python whose sys.path has a sitecustomize.py that records, per process, every
   file opened (audit event `open`), every directory listed and every module imported, into OUT_DIR/log/<pid>.txt. The
   installer is then run with that python.exe as the bundle is meant to be run (a full install with --pipeline: the
   pipeline starts its steps as `sys.executable -I script.py`, and the child processes are traced the same way).
2. `build` reads those logs:
   - the pipeline files (into sf3sync_src/<export's folder name>/, where the installer's pipeline_identity reads an
     export's name from): every file under SF3SYNC_ROOT a process opened (not __pycache__), at the same relative path;
   - the installer files: every file under tools/installer a process opened;
   - the Python: the package's files, minus the extension modules (and the DLLs only they load) that no process of the
     run imported. The standard library itself (python314.zip) is kept whole: its modules import the optional ones
     (ssl, sqlite3 ...) inside try/except or inside functions, and the run can't prove those paths unused for every use
     of the installer, only that the extension is never loaded.
   Then python314._pth (the search path: the stdlib zip, the python folder, the installer folder; no `import site`, so no
   user site, no PYTHONPATH, no registry), the launcher sf3install.cmd, NOTICE.txt (the package's LICENSE.txt) and
   MANIFEST.txt (every file's size and SHA-1) are written.

Bundle layout:   python/  installer/  sf3sync_src/<export name>/ (SF3SYNC_ROOT's files)  sf3install.cmd  sf3pc-setup.cmd (the window)  NOTICE.txt  MANIFEST.txt
"""
import os, sys, json, shutil, hashlib, argparse, zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))

# DLLs that only one extension module loads (the package's layout; checked by the full install's own run)
DLL_OF = {'sqlite3.dll': '_sqlite3', 'libssl-3.dll': '_ssl', 'libffi-8.dll': '_ctypes'}
DLL_OF_ANY = {'libcrypto-3.dll': ('_hashlib', '_ssl')}

SITECUSTOMIZE = r'''import sys, os, atexit
_f = open(os.path.join(%(log)r, '%%d.txt' %% os.getpid()), 'a', encoding='utf-8', buffering=1)
_busy = [False]
def _h(ev, args):
    if _busy[0]: return
    _busy[0] = True
    try:
        if ev == 'open' and isinstance(args[0], (str, bytes)):
            _f.write('O\t%%s\n' %% os.fsdecode(args[0]))
        elif ev in ('os.listdir', 'os.scandir') and args and isinstance(args[0], (str, bytes)):
            _f.write('L\t%%s\n' %% os.fsdecode(args[0]))
    finally:
        _busy[0] = False
sys.addaudithook(_h)
def _end():
    _f.write('X\t%%s\n' %% ' '.join(sorted(sys.modules)))
atexit.register(_end)
'''


def sha1_file(p):
    h = hashlib.sha1()
    with open(p, 'rb') as f:
        for b in iter(lambda: f.read(1 << 20), b''): h.update(b)
    return h.hexdigest()


def norm(p):
    return os.path.normcase(os.path.abspath(p))


def tracer(a):
    out = os.path.abspath(a.out)
    os.makedirs(os.path.join(out, 'log'), exist_ok=True)
    shutil.copytree(a.embed, os.path.join(out, 'python'), dirs_exist_ok=True)
    os.makedirs(os.path.join(out, 'sc'), exist_ok=True)
    with open(os.path.join(out, 'sc', 'sitecustomize.py'), 'w', encoding='utf-8') as f:
        f.write(SITECUSTOMIZE % dict(log=os.path.join(out, 'log')))
    with open(os.path.join(out, 'python', 'python314._pth'), 'w', encoding='ascii', newline='\n') as f:
        f.write('python314.zip\n.\n../sc\nimport site\n')
    print(f'tracing python: {out}\\python\\python.exe  (logs: {out}\\log)')


def read_logs(logdir):
    opened, listed, modules = set(), set(), set()
    for n in os.listdir(logdir):
        if not n.endswith('.txt'): continue
        with open(os.path.join(logdir, n), encoding='utf-8', errors='replace') as f:
            for line in f:
                k, _, v = line.rstrip('\n').partition('\t')
                if k == 'O':
                    p = norm(v.split(chr(9))[0])
                    opened.add(p)
                    d, n = os.path.split(p)
                    if os.path.basename(d) == '__pycache__' and n.endswith('.pyc'):
                        # a module imported from its cached bytecode: the source's bytes are not opened, but the
                        # bundle has no cache, so the source is what runs
                        opened.add(os.path.join(os.path.dirname(d), n.split('.')[0] + '.py'))
                elif k == 'L': listed.add(norm(v))
                elif k == 'X': modules.update(v.split())
    return opened, listed, modules


def under(files, root):
    """the files of ROOT among FILES (normalised paths), with the case the disk spells them in: the pipeline hashes file names
    as they are (workdisc._tools_sig), so a name must not come out lower-cased"""
    real = {}
    for dp, dn, fn in os.walk(root):
        dn[:] = [d for d in dn if d != '__pycache__']
        for f in fn: real[norm(os.path.join(dp, f))] = os.path.join(dp, f)
    return sorted(real[p] for p in files if p in real)


def build(a):
    out = os.path.abspath(a.out)
    if os.path.exists(out) and os.listdir(out): raise SystemExit(f'{out} is not empty')
    opened, listed, modules = read_logs(a.trace)
    export, inst_dir = os.path.abspath(a.export), HERE
    if a.whole_export and a.no_decomp: raise SystemExit('--whole-export and --no-decomp exclude each other')
    if a.whole_export:
        # the banks step runs the builder, which copies the project's code (shutil.copy2: no audit `open` event) and starts
        # native tools (the compiler reads the C sources: untraced), so a trace does not list what it needs: the whole export
        for dp, dn, fn in os.walk(export):
            dn[:] = [d for d in dn if d != '__pycache__']
            opened |= {norm(os.path.join(dp, f)) for f in fn}
    PIPE = 'sf3sync_src/' + os.path.basename(export) + '/'     # the installer's pipeline_identity names an export by this folder
    files = {}                                   # bundle path -> source
    dsha = None
    if a.no_decomp:
        # decomp/ is only hashed (the installer's decomp_sha1): its value, from the whole export by the installer's own
        # function, goes into the bundle's sf3pc_bundle.json and the tree is left out
        os.environ['SF3SYNC_ROOT'] = export
        sys.path.insert(0, inst_dir)
        import discid, sf3install
        dsha = sf3install.decomp_sha1(export, discid.sf3sync_import('recipes')[0])
        opened = {p for p in opened if not p.startswith(os.path.join(norm(export), 'decomp') + os.sep)}
        # the one file of decomp/ the pipeline needs: SF3Sync's app_paths takes the tree for a repository only with it
        opened.add(norm(os.path.join(export, 'decomp', 'include', 'options.h')))
    for p in under(opened, export):
        files[PIPE + os.path.relpath(p, export).replace('\\', '/')] = p
    for p in under(opened, inst_dir):
        files['installer/' + os.path.relpath(p, inst_dir).replace('\\', '/')] = p
    if 'installer/sf3install.py' not in files: raise SystemExit('the trace holds no installer run')
    keep, dropped = [], []
    for n in sorted(os.listdir(a.embed)):
        src = os.path.join(a.embed, n)
        if n == 'python314._pth': continue
        mod = os.path.splitext(n)[0]
        if n.endswith('.pyd') and mod not in modules: dropped.append(n); continue
        if n in DLL_OF and DLL_OF[n] not in modules: dropped.append(n); continue
        if n in DLL_OF_ANY and not any(m in modules for m in DLL_OF_ANY[n]): dropped.append(n); continue
        keep.append(n)
        files['python/' + n] = src
    for dest, src in files.items():
        d = os.path.join(out, dest)
        os.makedirs(os.path.dirname(d), exist_ok=True)
        shutil.copyfile(src, d)
    if dsha:
        with open(os.path.join(out, PIPE + 'sf3pc_bundle.json'), 'w', encoding='utf-8', newline='\n') as f:
            json.dump(dict(decomp_sha1=dsha, export=os.path.basename(export), note='decomp/ left out of the bundle; this is the export\'s'), f, indent=1)
    # the pipeline starts its steps with -I (environment ignored): the python folder's sitecustomize sets the flag in each.
    # Shipped as bytecode (a .py would be compiled, and its cache written, by the first start, before it could say no)
    import py_compile
    sc = os.path.join(out, 'sitecustomize.tmp.py')
    with open(sc, 'w', newline='\n') as f: f.write('import sys\nsys.dont_write_bytecode = True\n')
    py_compile.compile(sc, cfile=os.path.join(out, 'python', 'sitecustomize.pyc'), doraise=True,
                       invalidation_mode=py_compile.PycInvalidationMode.UNCHECKED_HASH)
    os.remove(sc)
    def text(rel, s):
        with open(os.path.join(out, rel), 'w', encoding='utf-8', newline='\n') as f: f.write(s)
    with open(os.path.join(out, 'python', 'python314._pth'), 'w', encoding='ascii', newline='\r\n') as f:
        f.write('python314.zip\n.\n..\\installer\nimport site\n')
    notice = open(os.path.join(a.embed, 'LICENSE.txt'), encoding='utf-8', newline='').read()
    if a.expat:
        # pyexpat.pyd is Expat (MIT): the package's LICENSE.txt does not hold its notice; CPython's Modules/expat/COPYING does
        notice = notice.rstrip() + '\n\n' + '=' * 78 + '\nExpat (the pyexpat module)\n' + '=' * 78 + '\n' + \
                 open(a.expat, encoding='utf-8', newline='').read()
    with open(os.path.join(out, 'NOTICE.txt'), 'w', encoding='utf-8', newline='') as f: f.write(notice)
    with open(os.path.join(out, 'sf3install.cmd'), 'w', newline='\r\n') as f:
        f.write('@echo off\nset "SF3SYNC_ROOT=%~dp0' + PIPE.rstrip('/').replace('/', '\\') + '"\n'
                '"%~dp0python\\python.exe" -I -B "%~dp0installer\\sf3install.py" %*\n')
    if 'installer/gui/server.py' in files:
        # the window (installer/gui): the same environment as sf3install.cmd; arguments (--program, --discs ...) are the server's
        with open(os.path.join(out, 'sf3pc-setup.cmd'), 'w', newline='\r\n') as f:
            f.write('@echo off\nset "SF3SYNC_ROOT=%~dp0' + PIPE.rstrip('/').replace('/', '\\') + '"\n'
                    '"%~dp0python\\python.exe" -I -B "%~dp0installer\\gui\\server.py" %*\n')
    rows = []
    for root, _, names in os.walk(out):
        for n in sorted(names):
            p = os.path.join(root, n)
            rows.append((os.path.relpath(p, out).replace(chr(92), '/'), os.path.getsize(p), sha1_file(p)))
    rows.sort()
    text('MANIFEST.txt', ''.join(f'{sz:>10}  {sha}  {rel}\n' for rel, sz, sha in rows))
    tot = sum(r[1] for r in rows)
    print(f'bundle {out}: {len(rows)} files, {tot:,} bytes; pipeline {sum(1 for k in files if k.startswith("sf3sync_src/"))} files, '
          f'installer {sum(1 for k in files if k.startswith("installer/"))}; python kept {len(keep)}, dropped {", ".join(dropped) or "none"}')
    ndirs = [p for p in listed if p.startswith(norm(export) + os.sep) and os.path.isdir(p)]
    print(f'directories the run listed under the pipeline: {len(ndirs)}')
    if a.zip:
        with zipfile.ZipFile(a.zip, 'w', zipfile.ZIP_DEFLATED, compresslevel=9) as z:
            for rel, _, _ in rows:
                z.write(os.path.join(out, rel), 'sf3pc-installer/' + rel)
        print(f'zip {a.zip}: {os.path.getsize(a.zip):,} bytes')


def main():
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    sub = ap.add_subparsers(dest='cmd', required=True)
    t = sub.add_parser('tracer'); t.add_argument('out'); t.add_argument('--embed', required=True); t.set_defaults(fn=tracer)
    b = sub.add_parser('build'); b.add_argument('out'); b.add_argument('--embed', required=True)
    b.add_argument('--export', required=True); b.add_argument('--trace', required=True); b.add_argument('--zip'); b.add_argument('--no-decomp', action='store_true')
    b.add_argument('--whole-export', action='store_true', help='every file of the export (the banks step needs more than a trace lists), not the traced ones')
    b.add_argument('--expat', help='Expat\'s COPYING (CPython Modules/expat/COPYING), appended to NOTICE.txt')
    b.set_defaults(fn=build)
    a = ap.parse_args()
    a.fn(a)


if __name__ == '__main__':
    main()
