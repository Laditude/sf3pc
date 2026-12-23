"""The installer's bundle (P7, docs/INSTALL.md "The bundle"): the installer, the shared pipeline's files and an embedded Python in one folder.

    python -I tools/installer/bundle.py tracer  OUT_DIR  --embed UNPACKED
    python -I tools/installer/bundle.py build   OUT_DIR  --embed UNPACKED --export SF3SYNC_ROOT --trace LOG_DIR [--zip FILE] [--no-decomp | --whole-export]
                                                [--record-layout --disc S3=IMAGE --disc S1=IMAGE --disc S2=IMAGE [--layout-work DIR] [--edition ID ...]]
                                                [--layout [TEMPLATE=]RECORD ...] [--art DIR | --public] [--site DIR] [--whole-python]
    python -I tools/installer/bundle.py exe     OUT_EXE --export-name NAME [--icon ICO]    (sf3pc-launcher.exe alone, as `build` makes it)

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
   - (22 Dec 2026) --whole-python: every file of the package, none dropped. A setup that builds Saturn images runs the
     builder's whole image build under this Python (about a hundred processes the install's trace never saw), so what an
     install imported proves nothing for it; the extension modules a trace would drop are about 3 MB.
   - (22 Dec 2026) --site DIR: DIR's packages (release.py: numpy, for a Saturn build's compact films) into
     python/site-packages, copied whole (no __pycache__) and named on python314._pth.
   Then python314._pth (the search path: the stdlib zip, the python folder, the installer folder; no `import site`, so no
   user site, no PYTHONPATH, no registry), the launcher sf3install.cmd, NOTICE.txt (the package's LICENSE.txt) and
   MANIFEST.txt (every file's size and SHA-1) are written. With the front door (installer/front.py) and the builder's server
   (the export's tools/builder/server.py) in the bundle: sf3pc-setup.cmd, which starts the one app (front.py runs the
   builder's server with pcapp attached; docs/INSTALL.md "The front door"), and sf3pc-launcher.exe (the same start with no
   console window; compiled here from tools/installer/exe/sf3pc-launcher.c with llvm-mingw's clang, p0/targets.py's
   compiler folder, SF3PC_LLVM overriding). (Until 11 Dec 2026 both started installer/gui/server.py, SF3PC's own setup
   window, which is retired.)

The layout records (28 Nov 2026, SF3Sync request 37; docs/INSTALL.md "The banks"): the installer's banks step runs the
builder's data-only build, which needs no SH-2 compiler, when the bundle carries a layout record for the template's switch
list and the export's decomp/ (where a normal build laid the code out: link maps of SF3Sync's own code, no game data).
`--record-layout` makes them here, on the build machine: one normal build with the compiler (the builder's own
`--record-layout`) for each edition an install can be made for on the PC, from the --disc images, each in
--layout-work/<template> (default OUT_DIR.layout_work; its own builder data folder, so no install or setting is touched).
The editions (11 Dec 2026, pin 4): the export's templates whose base (`preset_of`, else the id) is in EDITIONS_PC, the
Definitive first (`pc_editions`: today the Definitive, whose banks Enhanced's install uses too, and the Base edition,
`base-edition`; an export without the Base edition gives the Definitive alone); `--edition ID` names them instead.
`--layout [TEMPLATE=]RECORD` ships a record made before (a normal banks step writes one beside its image:
FOLDER/pipeline/banks/layout-<template>-*.json.gz, the template read from that name; else the Definitive's, unless
TEMPLATE= says). Each is checked against the export: the record's
own decomp_sha1 is the builder's copy's decomp/ (the export's with the layer's generated include/banks_map.h, which the record
holds), worked out again with SF3Sync's own recipes._tree_sig; it goes in as
sf3sync_src/layouts/layout-<template>-<switches' SHA-1>-<the export's decomp SHA-1>.json.gz, the name the installer looks for.

The art (11 Dec 2026, art1; docs/INSTALL.md "The art"): `--art DIR` (opt-in) copies ART_FILES from DIR into the bundle's art/:
the edition cards' pictures, the painting behind the Link step and the application icon, which the builder's page shows when
they are in its data folder's art folder (front.py copies them there at each start). They are the owner's game art: local setup
folders only, never git or a published bundle; `--public` refuses `--art`. With --art, sf3pc-launcher.exe gets DIR's
app-icon.ico as its icon (a resource compiled at bundle time in OUT.work, removed after); without it the exe has no icon.

Bundle layout:   python/  installer/  sf3sync_src/<export name>/ (SF3SYNC_ROOT's files)  sf3sync_src/layouts/ (layout records)
                 art/ (with --art)  sf3install.cmd  sf3pc-setup.cmd (the one app)  sf3pc-launcher.exe (the one app, no console)
                 NOTICE.txt  MANIFEST.txt
"""
import os, re, sys, json, time, shutil, hashlib, argparse, zipfile, subprocess
sys.dont_write_bytecode = True        # (the export's modules imported here, read only: no __pycache__ written into it)

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
LAUNCHER_C = os.path.join(HERE, 'exe', 'sf3pc-launcher.c')
LAUNCHER_EXE = 'sf3pc-launcher.exe'
FRONT = 'installer/front.py'          # the one app's front door: what sf3pc-setup.cmd and sf3pc-launcher.exe start
BUILDER_SERVER = 'tools/builder/server.py'    # (under the export: the server front.py runs)

# (11 Dec 2026, art1) the art --art copies (the owner's art folder, Work/builder/art, holds more: the pages as given (*_src), the
# scripts that make the crops and the icon, a README, and full-size pictures the page does not ask for). The page's requests
# (the decomp's 982dcdc8, tools/builder/static/js): build/link.js the cards' <key>_card.webp (base, definitive, enhanced,
# definitive-s1/s2/s3/pd) and link-bg.webp behind the Link step; main.js app-icon-32.png (the page's icon), app-icon-52.png (the
# app bar), app-icon.png (either, when those are missing). The other cards (link-bg, template-bg), the other icon sizes and
# app-icon.ico (sf3pc-launcher.exe's icon) complete the owner's set
ART = 'art'
ART_ICON = 'app-icon.ico'
ART_FILES = tuple(f'{k}_card.webp' for k in ('base', 'definitive', 'enhanced', 'definitive-s1', 'definitive-s2', 'definitive-s3',
                                             'definitive-pd', 'link-bg', 'template-bg')) + ('link-bg.webp',) \
    + ('app-icon.png', 'app-icon-16.png', 'app-icon-32.png', 'app-icon-48.png', 'app-icon-52.png', ART_ICON)

# DLLs that only one extension module loads (the package's layout; checked by the full install's own run)
DLL_OF = {'sqlite3.dll': '_sqlite3', 'libssl-3.dll': '_ssl', 'libffi-8.dll': '_ctypes'}
SITE_DIR = 'site-packages'                       # (22 Dec 2026) --site's folder in python/, named on python314._pth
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


def export_decomp_sha1(export):
    """the export's decomp/ SHA-1 as the installer works it out (sf3install.decomp_sha1: SF3Sync's recipes._tree_sig)"""
    os.environ['SF3SYNC_ROOT'] = export
    if HERE not in sys.path: sys.path.insert(0, HERE)
    import discid, sf3install
    return sf3install.decomp_sha1(export, discid.sf3sync_import('recipes')[0])


# the editions an install can be made for on the PC (ED1, 10 Dec 2026): the export's builder page offers on the PC the
# templates whose base is one of these (store.js pcOffered); Enhanced is a preset of the Definitive ("preset_of"), so its
# install is the Definitive's and needs no record of its own. Each edition's banks need a layout record of their own switch list
EDITIONS_PC = ('definitive', 'base-edition')


def pc_editions(export):
    """the editions of EXPORT's catalog an install can be made for on the PC, the Definitive first: the bases (`preset_of`, else
    the id) of its templates (tools/builder/catalog/templates/**.json, kind template) that are in EDITIONS_PC"""
    if HERE not in sys.path: sys.path.insert(0, HERE)
    import banks
    bases = set()
    for d, _dirs, fn in os.walk(os.path.join(export, 'tools', 'builder', 'catalog', 'templates')):
        for f in fn:
            if not f.endswith('.json'): continue
            try:
                with open(os.path.join(d, f), encoding='utf-8') as fh: t = json.load(fh)
            except (OSError, ValueError):
                continue
            if isinstance(t, dict) and t.get('kind') == 'template' and t.get('id'): bases.add(t.get('preset_of') or t['id'])
    return sorted((e for e in EDITIONS_PC if e in bases), key=lambda e: e != banks.TEMPLATE)


def make_layout(a, export, template):
    """--record-layout: one normal build of TEMPLATE with the SH-2 compiler, its layout record written by the builder
    (build.py --record-layout) -> the record's path. Each template in its own folder under --layout-work (its own builder data,
    as an install's banks step has: one template, a fresh folder)"""
    if HERE not in sys.path: sys.path.insert(0, HERE)
    import banks
    tc = banks.toolchain(export)
    if not tc: raise SystemExit("--record-layout: the SH-2 compiler is not here (the export's tools/build_paths.py finds none: "
                                'SF3_SH2_TOOLCHAIN, the setup\'s saturn_toolchain, the developer\'s folder; an older export: '
                                'SF3_SH2_TOOLCHAIN or the folder its tools/decomp/hybrid.py names): a layout record needs one normal build')
    discs = dict(d.split('=', 1) for d in a.disc)
    miss = [s for s in ('S3', 'S1', 'S2') if s not in discs]
    if miss: raise SystemExit(f'--record-layout needs --disc for {", ".join(miss)} (the all-in-one is built from S3, S1 and S2)')
    work = os.path.join(os.path.abspath(a.layout_work or a.out.rstrip('\\/') + '.layout_work'), template)
    data, tmp, img = (os.path.join(work, n) for n in ('builder_data', 'tmp', 'image'))
    for d in (data, tmp, img): os.makedirs(d, exist_ok=True)
    rec = os.path.join(work, banks.LAYOUT_TMP)
    if os.path.isfile(rec): os.remove(rec)
    env = banks.builder_env(data, tmp)          # (the install's: only the --disc images, no developer's disc list)
    cmd = [sys.executable, '-I', '-B', os.path.join(export, 'tools', 'builder', 'build.py'), template, '--out', img,
           '--replace', '--force'] + [f'--disc={s}={os.path.abspath(p)}' for s, p in sorted(discs.items())] + banks.setting_args(export) \
        + ['--record-layout', rec]
    log_path = os.path.join(work, 'build.log')
    print(f'layout record: a normal {template} build with the compiler at {tc} (log: {log_path})', flush=True)
    t = time.time()
    with open(log_path, 'w', encoding='utf-8') as log, \
            subprocess.Popen(cmd, cwd=export, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                             encoding='utf-8', errors='replace') as p:
        for ln in p.stdout:
            log.write(ln); log.flush()
            if ' STE ' in ln or ' BAD ' in ln or ln.startswith(('done', 'failed', 'template', 'layout record')): print('  ' + ln.rstrip(), flush=True)
    if p.returncode or not os.path.isfile(rec): raise SystemExit(f'--record-layout: the {template} build stopped (exit {p.returncode}; {log_path})')
    print(f'layout record ({template}): {rec} ({round(time.time() - t)} s)')
    check_layout_plan(export, rec, discs, env, template)
    return rec


def check_layout_plan(export, rec, discs, env, template=None):
    """a record the banks step can find: its switch list is the one an install of TEMPLATE (the Definitive when None) with
    these discs plans (banks.plan_switches, the install's environment), else the bundle stops here rather than ship a record
    no install matches"""
    if HERE not in sys.path: sys.path.insert(0, HERE)
    import banks
    template = template or banks.TEMPLATE
    info = banks.layout_info(rec)
    if not info: raise SystemExit(f'--record-layout: the record {rec} does not read as a layout record')
    plan, why = banks.plan_switches(export, env, {s: os.path.abspath(p) for s, p in discs.items()}, template)
    if plan is None: raise SystemExit(f"--record-layout: the install's plan of {template} for these discs was not read ({why})")
    if sorted(plan) != sorted(info['switches']):
        extra, miss = sorted(set(info['switches']) - set(plan)), sorted(set(plan) - set(info['switches']))
        raise SystemExit(f"--record-layout: the record's switches ({banks.switch_sig(info['switches'])}) are not the ones an install "
                         f"of {template} with these discs plans ({banks.switch_sig(plan)}): only in the record {extra}, only in the plan {miss}")
    print(f"layout record: its {len(plan)} switches ({banks.switch_sig(plan)}) are the install's plan of {template} for these discs")


def record_decomp_sha1(export, path, tmp):
    """what a layout record of this export says its decomp/ is: SF3Sync's recipes._tree_sig over a copy of the export's
    decomp/ with the record's layer/ALL/banks_map.h as include/banks_map.h (the builder's copy has that file: the layer step
    writes it)"""
    import gzip
    with (gzip.open if path.endswith('.gz') else open)(path, 'rt', encoding='utf-8') as f: rec = json.load(f)
    lm = rec['files'].get('layer/ALL/banks_map.h')
    if lm is None: return None
    d = os.path.join(tmp, 'decomp_check')
    if os.path.isdir(d): shutil.rmtree(d)
    shutil.copytree(os.path.join(export, 'decomp'), os.path.join(d, 'decomp'), ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
    with open(os.path.join(d, 'decomp', 'include', 'banks_map.h'), 'w', encoding='utf-8', newline='') as f: f.write(lm)
    import discid
    sig = discid.sf3sync_import('recipes')[0]._tree_sig(d, ('decomp',))
    shutil.rmtree(d)
    return sig


def layout_arg(spec):
    """--layout's [TEMPLATE=]RECORD -> (template, path): TEMPLATE= when given; else the template a banks step's record is named
    for (layout-<template>-<switches 12>-<decomp 12>.json[.gz]); else the Definitive's (bundle.py's own layout_record.json.gz)"""
    if HERE not in sys.path: sys.path.insert(0, HERE)
    import banks
    m = re.match(r'([a-z0-9][a-z0-9-]*)=(.+)$', spec)
    if m: return m.group(1), os.path.abspath(m.group(2))
    n = re.match(r'layout-(.+)-[0-9a-f]{12}-[0-9a-z]{7,12}\.json(\.gz)?$', os.path.basename(spec))
    return (n.group(1) if n else banks.TEMPLATE), os.path.abspath(spec)


def layouts_in(a, export, dsha):
    """{bundle path: source} of the layout records: --record-layout's (one per edition: a.edition, else pc_editions) and
    --layout's, each checked against the export and named for its template"""
    if HERE not in sys.path: sys.path.insert(0, HERE)
    import banks
    eds = []
    if a.record_layout:
        eds = list(dict.fromkeys(a.edition)) or pc_editions(export)
        if not eds: raise SystemExit(f'--record-layout: the export has no edition the PC offers ({", ".join(EDITIONS_PC)})')
        print(f'layout records to make: {", ".join(eds)} (the editions an install can be made for on the PC)', flush=True)
    srcs = [(t, make_layout(a, export, t)) for t in eds] + [layout_arg(p) for p in a.layout]
    out = {}
    tmp = os.path.abspath(a.layout_work or a.out.rstrip('\\/') + '.layout_work')
    os.makedirs(tmp, exist_ok=True)
    for template, p in srcs:
        info = banks.layout_info(p)
        if not info: raise SystemExit(f'{p}: not a layout record (SF3Sync tools/decomp/dataonly.py)')
        mine = record_decomp_sha1(export, p, tmp)
        if mine != info['decomp_sha1']:
            raise SystemExit(f"{p}: made from another decomp/ than this export's (the record says {str(info['decomp_sha1'])[:12]}, this "
                             f"export with the record's banks_map.h gives {str(mine)[:12]}): make it again from this export")
        name = banks.layout_name(template, info['switches'], dsha)
        key = 'sf3sync_src/' + banks.LAYOUTS + '/' + name
        if key in out: raise SystemExit(f'two layout records for {name}: {out[key]} and {p}')
        out[key] = p
        print(f'layout record {name}: {len(info["switches"])} switches, {info["files"]} files, {os.path.getsize(p):,} bytes')
    return out


def art_files(d):
    """--art DIR -> {bundle path: source} of ART_FILES; every one must be in DIR (a half set would show half the cards)"""
    d = os.path.abspath(d)
    if not os.path.isdir(d): raise SystemExit(f'--art {d}: no such folder')
    miss = [n for n in ART_FILES if not os.path.isfile(os.path.join(d, n))]
    if miss: raise SystemExit(f'--art {d}: missing {", ".join(miss)}')
    return {ART + '/' + n: os.path.join(d, n) for n in ART_FILES}


def icon_object(windres, icon, work):
    """ICON as a resource object for the link: WORK/sf3pc-launcher.rc (`1 ICON "app-icon.ico"`, the icon copied beside it, so
    no path is written into the .rc) compiled by llvm-mingw's windres -> WORK/sf3pc-launcher_res.o"""
    os.makedirs(work, exist_ok=True)
    shutil.copyfile(icon, os.path.join(work, ART_ICON))
    with open(os.path.join(work, 'sf3pc-launcher.rc'), 'w', encoding='ascii', newline='\n') as f: f.write(f'1 ICON "{ART_ICON}"\n')
    o = os.path.join(work, 'sf3pc-launcher_res.o')
    r = subprocess.run([windres, '--no-preprocess', '-O', 'coff', '-i', 'sf3pc-launcher.rc', '-o', o], cwd=work, capture_output=True,
                       text=True, errors='replace')
    if r.returncode or not os.path.isfile(o):
        raise SystemExit(f'sf3pc-launcher.exe: the icon resource did not compile (exit {r.returncode}; {windres}):\n{r.stdout}{r.stderr}')
    return o


def launcher_exe(dest, export_name, icon=None, work=None):
    """sf3pc-launcher.exe (tools/installer/exe/sf3pc-launcher.c) compiled to DEST with the export's folder name built in, as
    sf3pc-setup.cmd has it: a Windows GUI program, static, stripped and with no time stamp (the same source and name give
    the same bytes). The compiler is the program's own (p0/targets.py's windows row: SF3PC_LLVM, else the project's Toolchain
    folder; SF3_PROJECT names the project). ICON (an .ico; bundle.py build --art gives the art's app-icon.ico): the exe's
    icon, a resource compiled with the same folder's windres in WORK (default DEST.work), which is removed after -> DEST"""
    if not re.fullmatch(r'[A-Za-z0-9._-]+', export_name or ''):
        raise SystemExit(f'sf3pc-launcher.exe: the export folder name {export_name!r} is not a plain name (letters, digits, . _ -)')
    import importlib.util
    spec = importlib.util.spec_from_file_location('sf3pc_targets', os.path.join(REPO, 'p0', 'targets.py'))
    targets = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(targets)
    project = os.path.normpath(os.environ.get('SF3_PROJECT') or os.path.join(REPO, '..'))
    t = targets.get(project, 'windows')
    cc = os.path.join(t['llvm'], t['cc64']) if t['llvm'] else t['cc64']
    if t['llvm'] and not os.path.isfile(cc):
        raise SystemExit(f'sf3pc-launcher.exe: no compiler at {cc} (SF3PC_LLVM names llvm-mingw\'s bin folder)')
    dest = os.path.abspath(dest)
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    res = []
    if icon:
        work = os.path.abspath(work or dest + '.work')
        windres = os.path.join(t['llvm'], t['cc64'].replace('clang', 'windres')) if t['llvm'] else t['cc64'].replace('clang', 'windres')
        res = [icon_object(windres, os.path.abspath(icon), work)]
    cmd = [cc, '-O2', '-Wall', '-municode', '-mwindows', '-static', '-s', '-Wl,--no-insert-timestamp',
           f'-DSF3SYNC_EXPORT="{export_name}"', LAUNCHER_C] + res + ['-o', dest]
    r = subprocess.run(cmd, capture_output=True, text=True, errors='replace')
    if r.returncode or not os.path.isfile(dest):
        raise SystemExit(f'sf3pc-launcher.exe: the compile failed (exit {r.returncode}):\n{r.stdout}{r.stderr}')
    if icon: shutil.rmtree(work, ignore_errors=True)       # (the .rc, the icon's copy, the object: only for this link)
    return dest


def exe(a):
    print(f'{launcher_exe(a.out, a.export_name, a.icon)}: {os.path.getsize(a.out):,} bytes' + (f', icon {a.icon}' if a.icon else ', no icon'))


# (23 Dec 2026, R10) the export's folders a setup leaves out: patches/sf3x, the SF3X project's research code, which the public
# copy of the SF3 Decomp project leaves out too (the owner, 28 Nov 2026) and no build reads (the decomp's disc tools carry their
# own copies since 19 Dec, tools/disc/iso_patch.py; R9's Saturn image build opened none of its files). The owner's art in
# assets/user_art stays: the builder reads it (campsel_art.py) and it may ship with every build (the owner, 24 Nov 2026)
EXPORT_LEAVE_OUT = ('patches/sf3x/',)


def build(a):
    out = os.path.abspath(a.out)
    if os.path.exists(out) and os.listdir(out): raise SystemExit(f'{out} is not empty')
    if a.public and a.art:
        raise SystemExit('--public: a public bundle carries no art (the art is the owner\'s game art, for local setups only): not with --art')
    if a.site and not os.path.isdir(a.site): raise SystemExit(f'--site {a.site}: no such folder')
    art = art_files(a.art) if a.art else {}       # (checked before the slow steps)
    if (a.record_layout or a.layout) and a.no_decomp:
        raise SystemExit('a layout record is for the banks step, which needs decomp/ (--whole-export): not with --no-decomp')
    lays = layouts_in(a, os.path.abspath(a.export), export_decomp_sha1(os.path.abspath(a.export))) if (a.record_layout or a.layout) else {}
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
        rel = os.path.relpath(p, export).replace('\\', '/')
        if rel.startswith(EXPORT_LEAVE_OUT): continue
        files[PIPE + rel] = p
    for p in under(opened, inst_dir):
        files['installer/' + os.path.relpath(p, inst_dir).replace('\\', '/')] = p
    if 'installer/sf3install.py' not in files: raise SystemExit('the trace holds no installer run')
    files.update(lays)
    files.update(art)
    keep, dropped = [], []
    for n in sorted(os.listdir(a.embed)):
        src = os.path.join(a.embed, n)
        if n == 'python314._pth': continue
        mod = os.path.splitext(n)[0]
        if not a.whole_python:
            if n.endswith('.pyd') and mod not in modules: dropped.append(n); continue
            if n in DLL_OF and DLL_OF[n] not in modules: dropped.append(n); continue
            if n in DLL_OF_ANY and not any(m in modules for m in DLL_OF_ANY[n]): dropped.append(n); continue
        keep.append(n)
        files['python/' + n] = src
    for dest, src in files.items():
        d = os.path.join(out, dest)
        os.makedirs(os.path.dirname(d), exist_ok=True)
        shutil.copyfile(src, d)
    nsite = 0
    if a.site:                                   # (22 Dec 2026) the site packages, whole: python/site-packages
        for dp, dn, fn in os.walk(a.site):
            dn[:] = [x for x in dn if x != '__pycache__']
            for n in fn:
                if n.endswith('.pyc'): continue
                d = os.path.join(out, 'python', SITE_DIR, os.path.relpath(os.path.join(dp, n), a.site))
                os.makedirs(os.path.dirname(d), exist_ok=True)
                shutil.copyfile(os.path.join(dp, n), d)
                nsite += 1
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
        f.write('python314.zip\n.\n' + (SITE_DIR + '\n' if a.site else '') + '..\\installer\nimport site\n')
    notice = open(os.path.join(a.embed, 'LICENSE.txt'), encoding='utf-8', newline='').read()
    # the other notices (docs/LICENSES.md): each TITLE=FILE under its own heading, the file's text as it is. --expat is the
    # first of them (pyexpat.pyd is Expat, MIT: the package's LICENSE.txt does not hold its notice)
    extra = ([('Expat (the pyexpat module)', a.expat)] if a.expat else []) + [tuple(x.split('=', 1)) for x in a.notice]
    for title, path in extra:
        notice = notice.rstrip() + '\n' + '\n' + '=' * 78 + '\n' + title + '\n' + '=' * 78 + '\n' +                  open(path, encoding='utf-8', errors='replace', newline='').read()
    if extra:
        notice = ('Third-party components of this package (the Python licence text first, then one section for each of:\n'
                  + ''.join(f'  - {t}\n' for t, _ in extra) + ')\n\n') + notice
    with open(os.path.join(out, 'NOTICE.txt'), 'w', encoding='utf-8', newline='') as f: f.write(notice)
    with open(os.path.join(out, 'sf3install.cmd'), 'w', newline='\r\n') as f:
        f.write('@echo off\nset "SF3SYNC_ROOT=%~dp0' + PIPE.rstrip('/').replace('/', '\\') + '"\n'
                '"%~dp0python\\python.exe" -I -B "%~dp0installer\\sf3install.py" %*\n')
    if FRONT in files and PIPE + BUILDER_SERVER in files:
        # the one app (front.py: the builder's server with pcapp attached): the same environment as sf3install.cmd; front.py
        # sets the rest (SF3PC_INSTALLER, the builder's data folder, ...); arguments (--port, --open ...) are front.py's and the server's
        with open(os.path.join(out, 'sf3pc-setup.cmd'), 'w', newline='\r\n') as f:
            f.write('@echo off\nset "SF3SYNC_ROOT=%~dp0' + PIPE.rstrip('/').replace('/', '\\') + '"\n'
                    '"%~dp0python\\python.exe" -I -B "%~dp0' + FRONT.replace('/', '\\') + '" %*\n')
        # the same start as a Windows program with no console window (exe/sf3pc-launcher.c), the export's folder built in;
        # with --art, the art's app-icon.ico is its icon (compiled in OUT.work, beside the bundle, not in it)
        launcher_exe(os.path.join(out, LAUNCHER_EXE), os.path.basename(export), os.path.join(out, ART, ART_ICON) if art else None,
                     out.rstrip('\\/') + '.work')
    rows = []
    for root, _, names in os.walk(out):
        for n in sorted(names):
            p = os.path.join(root, n)
            rows.append((os.path.relpath(p, out).replace(chr(92), '/'), os.path.getsize(p), sha1_file(p)))
    rows.sort()
    text('MANIFEST.txt', ''.join(f'{sz:>10}  {sha}  {rel}\n' for rel, sz, sha in rows))
    tot = sum(r[1] for r in rows)
    print(f'bundle {out}: {len(rows)} files, {tot:,} bytes; pipeline {sum(1 for k in files if k.startswith(PIPE))} files, '
          f'installer {sum(1 for k in files if k.startswith("installer/"))}, layout records {len(lays)}, art {len(art)}'
          + (' (public: no art)' if a.public else '') + f'; python kept {len(keep)}, '
          f'dropped {", ".join(dropped) or "none"}' + (' (--whole-python)' if a.whole_python else '')
          + (f'; site-packages {nsite} files' if a.site else ''))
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
    b.add_argument('--notice', action='append', default=[], metavar='TITLE=FILE', help='a licence text appended to NOTICE.txt under TITLE (repeatable)')
    b.add_argument('--record-layout', action='store_true', help="make the banks step's layout record: one normal build with the "
                   'SH-2 compiler from the --disc images (the installer then needs no compiler)')
    b.add_argument('--disc', action='append', default=[], metavar='SLOT=IMAGE', help="with --record-layout: S3, S1, S2 (as an install's pipeline gets them)")
    b.add_argument('--layout-work', help="with --record-layout: the builds' folder (default OUT_DIR.layout_work; one folder per template)")
    b.add_argument('--edition', action='append', default=[], metavar='ID', help='with --record-layout: the edition templates to record '
                   f'(default: each one the export offers on the PC, of {", ".join(EDITIONS_PC)})')
    b.add_argument('--layout', action='append', default=[], metavar='[TEMPLATE=]RECORD', help="a layout record made before (a normal banks step's "
                   'FOLDER/pipeline/banks/layout-<template>-*.json.gz; the template from that name, else TEMPLATE=, else the Definitive), shipped as it is')
    b.add_argument('--art', metavar='DIR', help="the owner's art folder: its cards, Link painting and icons (ART_FILES) into OUT/art, and "
                   'app-icon.ico as sf3pc-launcher.exe\'s icon. Game art: local setups only')
    b.add_argument('--public', action='store_true', help='a bundle to publish: refuses --art (no game art in it)')
    b.add_argument('--site', metavar='DIR', help='packages for the setup\'s Python (numpy for a Saturn build): DIR\'s contents into '
                   'python/site-packages, named on python314._pth')
    b.add_argument('--whole-python', action='store_true', help='every file of the embeddable package (a setup that builds Saturn '
                   'images: the trace of an install does not cover an image build)')
    b.set_defaults(fn=build)
    e = sub.add_parser('exe', help='sf3pc-launcher.exe alone (build makes it in every bundle with the front door)')
    e.add_argument('out'); e.add_argument('--export-name', required=True, help="the export's folder name in sf3sync_src")
    e.add_argument('--icon', metavar='ICO', help='its icon (build --art gives the art\'s app-icon.ico)')
    e.set_defaults(fn=exe)
    a = ap.parse_args()
    a.fn(a)


if __name__ == '__main__':
    main()
