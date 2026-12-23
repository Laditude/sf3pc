"""Release script: an SF3Sync export -> the program build, the layout records, the installer bundle, optionally a smoke test.

    python -I tools/installer/release.py EXPORT OUT [--layout [TEMPLATE=]RECORD ... | --disc S3=IMG --disc S1=IMG --disc S2=IMG]
                                         [--jobs 4] [--embed DIR] [--trace LOGDIR] [--expat COPYING] [--no-gate] [--art DIR | --no-art]
                                         [--toolchain-src SRC]
    python -I tools/installer/release.py --check SETUP      (the release check of a setup made before: toolchain_source.check)
                                         [--setup BUNDLE] [--smoke --discs owner-us|owner-linked|owner-originals [--template ID]
                                          [--carry-on FOLDER] [--runs FILE] [--runs-jobs 2] [--no-play]]

EXPORT is SF3Sync's tree (a checkout or a read-only export; only read). OUT gets:
    build/ units/        m3/build.py --out OUT/build --units-dir OUT/units --jobs N (SF3SYNC_ROOT = EXPORT)
    SF3PC-setup/         bundle.py build ... --whole-export --layout RECORD --whole-python --site SITE (it compiles
                         sf3pc-launcher.exe too), then sf3pc64.exe and SDL3.dll beside sf3install.cmd, and the licences:
                         COPYING.txt (the GNU GPL version 3), LICENSE.txt (the Apache License 2.0) and SOURCE.txt (both
                         projects' commits; licence_files below); then saturn_toolchain/ (step_toolchain below)
    SF3PC-toolchain-source/  the compilers' source (step_toolchain_source below; it goes wherever SF3PC-setup goes)
    smoke/               with --smoke: the install, the run file and the play checks' results

Layout records: --layout takes records made before (a normal banks step leaves FOLDER/pipeline/banks/layout-<template>-*.json.gz;
a glob is fine; TEMPLATE= names the template of a record whose name doesn't), else bundle.py makes them (--record-layout: one
normal build with the SH-2 compiler from the --disc images for each edition an install can be made for on the PC, the export's
templates whose base is the Definitive or the Base edition: bundle.py pc_editions; 11 Dec 2026, pin 4).

The art (11 Dec 2026, art1): bundle.py --art DIR, DIR = --art, else <SF3_WORK>\builder\art when it is there (the owner's art
folder: the edition cards' pictures and the app icon, which also becomes sf3pc-launcher.exe's icon). --no-art: a bundle with
plain cards and no icon. The art is the owner's game art: such a setup stays local (docs/INSTALL.md "The art").

Saturn images (22 Dec 2026; the owner's A2: the setup builds Saturn images too; SF3 Decomp's fixed-paths-2):
- the compilers: step_toolchain runs the export's own `tools/build_paths.py copy SETUP/saturn_toolchain --from-this-pc`
  (the export's list, tools/saturn_toolchain.json: every file's size and SHA-1 checked), then asks build_paths.py, as the
  setup's processes will (SF3PC_INSTALLER = SETUP/installer, SF3_NO_DEV_TOOLCHAIN=1, no toolchain variable), that each set
  is found in the setup's folder. An export without the list (before fixed-paths-2) stops the release unless
  --no-saturn-toolchain (a setup that builds no Saturn image: say so to the owner).
- numpy (the Definitive's compact films, the export's tools/video/cinepak.py): --site SITE, default
  Work/sf3pc/downloads/numpy-2.4.1-cp314-win_amd64/site (numpy, numpy.libs, numpy-2.4.1.dist-info, copied from a Python
  3.14 install's site-packages, never downloaded by this script). site_check reads its wheel tag (cp314, win_amd64) and
  checks every file against the package's RECORD; its licence (the dist-info's licenses/LICENSE.txt, which holds the
  bundled libraries' too) goes into NOTICE.txt. --whole-python keeps the embeddable package whole.
- the compilers' source (22 Dec 2026; the lead's choice A of PC Native's source_offer_plan): step_toolchain_source writes
  OUT/SF3PC-toolchain-source beside the setup (toolchain_source.py: the GNU archives the export's build scripts pin, MSYS2's
  source package and .sig of every shipped DLL, BUILD_INFO.txt, README.txt, SHA256SUMS.txt) and the sections of SOURCE.txt,
  saturn_toolchain/SOURCE.txt and NOTICE.txt. --toolchain-src SRC: where this PC keeps the archives (SRC/m68k_src, SRC/msys2_src;
  default the downloads folder beside the export's MSYS2). The folder goes wherever the setup goes: the release check
  (toolchain_source.check; --check SETUP alone, and before every smoke) fails when it is not beside the setup, when a file is not
  the one its SHA256SUMS.txt names, or when a text names a drive path, a Users folder, an e-mail address or the user's name.

Smoke --template ID: the install's edition (sf3install install --template, as the PC app's Install tab sends the cards' edition;
a preset such as Enhanced is installed as its base, so give the base: definitive or base-edition). Without it, the Definitive.

The trace pitfall (bundle.py: "the trace holds no installer run"): a trace names the installer's files by the path they had
when it was recorded, and bundle.py takes only those under ITS OWN tools/installer. So the trace is copied to OUT/trace and a
log is added that lists every file of this tools/installer; the bundle then holds this checkout's installer whichever worktree
the trace came from, and the script can run from any worktree.

Smoke test (since 11 Dec 2026: the way the owner installs): the bundle's sf3pc-launcher.exe starts the one app (front.py: the
builder's server with pcapp attached) with no window, on a free port, with a builder data folder and an APPDATA of the smoke's
own (nothing of this user's is read or written); the install is the app's own call, pcapp's POST /api/pc/install, as the
Install tab sends it (the disc set, the translation's Patches folder, the Definitive edition), into a fresh folder (or a copy
of --carry-on), followed on the app's /api/job; then /api/pc/quit ends the app (it writes the install's direct start,
sf3pc.ini, as the owner's app does when it closes). Then tools/m2_runs.py on the run file (default the release_test one)
with its install path rewritten (--no-play: not run). Prints PASS or FAIL per step. Heavy steps wait for the CPU gate
(bdata/gate.ps1) unless --no-gate. (Until 11 Dec 2026 the smoke ran sf3install.cmd with the arguments of setup's own window,
gui/server.py /api/install, which the bundle no longer starts.)
"""
import os, sys, re, json, glob, time, shutil, socket, argparse, subprocess, urllib.error, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
PROJECT = os.path.normpath(os.environ.get('SF3_PROJECT') or os.path.join(REPO, '..'))
WORK = os.environ.get('SF3_WORK', os.path.join(PROJECT, 'Work'))
SF3PC = os.path.join(WORK, 'sf3pc')
EMBED = os.path.join(SF3PC, 'downloads', 'python-3.14.2-embed', 'unpacked')
EXPAT = os.path.join(SF3PC, 'downloads', 'cpython-3.14.2-expat', 'COPYING')
TRACE = os.path.join(SF3PC, 'bdata', 'trace', 'log')
# licence texts NOTICE.txt carries besides the Python package's own (docs/LICENSES.md): (title, file under PROJECT, kept for the bundle)
_MW = 'Toolchain/llvm-mingw-20261117/llvm-mingw-20261117-ucrt-x86_64'
NOTICES = [
    ('SDL3 3.4.20 (SDL3.dll; zlib licence)', 'Toolchain/SDL3-3.4.20/SDL3-3.4.20/x86_64-w64-mingw32/share/licenses/SDL3/LICENSE.txt'),
    ('MinGW-w64 runtime (statically linked into sf3pc64.exe and sf3pc-launcher.exe, and built into SDL3.dll)', _MW + '/x86_64-w64-mingw32/share/mingw32/COPYING.MinGW-w64-runtime.txt'),
    ('LLVM project: libc++, libc++abi, libunwind, compiler-rt builtins (statically linked into sf3pc64.exe, the builtins into '
     'sf3pc-launcher.exe too; Apache-2.0 with LLVM exceptions)', _MW + '/LICENSE.TXT'),
    ('zlib / zlib-ng (inside python314.dll; the zlib licence)', 'Toolchain/sh-gcc-14.2.0/msys2/usr/share/licenses/zlib/LICENSE'),
]
ART = os.path.join(WORK, 'builder', 'art')                # (the owner's art folder: bundle.py --art, when it is there)
SITE = os.path.join(SF3PC, 'downloads', 'numpy-2.4.1-cp314-win_amd64', 'site')   # (22 Dec 2026) numpy for the setup's Python
PY_TAG = 'cp314-cp314-win_amd64'                          # (the embeddable package's Python: 3.14, 64-bit)
TOOLCHAIN_VARS = ('SF3_SH2_TOOLCHAIN', 'SF3_TOOLCHAIN', 'SF3_M68K_TOOLCHAIN', 'SF3_MINGW_BIN')   # (a variable wins over a setup's folder)
# (21 Dec 2026, the owner's choice of the GNU GPL version 3 for the SF3 Decomp project) a setup's licence texts, beside sf3pc64.exe
LICENCE_FILES = (('COPYING.txt', os.path.join(REPO, 'docs', 'release', 'COPYING.txt')),   # the GPL-3.0: sf3pc64.exe as a whole
                 ('LICENSE.txt', os.path.join(REPO, 'LICENSE')))                           # the Apache-2.0: SF3PC's own work
SOURCES = (('SF3PC', 'https://github.com/Laditude/sf3pc'), ('SF3 Decomp', 'https://github.com/Laditude/sf3-decomp'))
SOURCE_TXT = '''SOURCE
The source code of the programs in this folder:
- {sf3pc_url}, commit {sf3pc}{dirty}
- The SF3 Decomp project: in this folder, sf3sync_src\\{export} (the project's own commit {decomp}). Its public
  repository is {decomp_url}, where a published commit has an id of its own.

LICENCE
- The GNU General Public License version 3 (COPYING.txt) covers the SF3 Decomp project's own work: its tools, data and
  own C code in sf3sync_src.
- The Apache License 2.0 (LICENSE.txt) covers the SF3PC project's own work: the runtime's own code, sf3pc-launcher.exe and
  the installer folder.
- sf3pc64.exe is built from both projects' code, so the program as a whole is released under the GNU General Public
  License version 3 (COPYING.txt).
Neither licence covers the game's code. sf3pc64.exe contains, and the decomp folder in sf3sync_src holds, C code
decompiled from Shining Force III. That code, the game and everything on its discs belong to their owners. The
translation belongs to the Shining Force III Translation Project.
Other people's software in this folder keeps its own licence: see NOTICE.txt.
This is a fan project. It is not made, supported or approved by SEGA.
'''


def sf3pc_commit():
    """this checkout's commit (full) and whether its tracked files have local changes -> (sha or None, dirty)"""
    try:
        r = subprocess.run(['git', '-C', REPO, 'rev-parse', 'HEAD'], capture_output=True, text=True, timeout=60)
        s = subprocess.run(['git', '-C', REPO, 'status', '--porcelain', '--untracked-files=no'], capture_output=True, text=True, timeout=120)
    except (OSError, subprocess.SubprocessError):
        return None, False
    return (r.stdout.strip() or None) if r.returncode == 0 else None, bool(s.stdout.strip())


def licence_files(setup, decomp, sf3pc=None, export=None):
    """(21 Dec 2026) the setup's licences beside sf3pc64.exe: COPYING.txt (the GNU GPL version 3, docs/release/COPYING.txt),
    LICENSE.txt (this repository's Apache License 2.0) and SOURCE.txt, which names the source commits of the programs (this
    checkout's, and DECOMP, the SF3 Decomp export's) and which licence covers what (the wording of the public R8 package's
    README). SF3PC = (sha, dirty) for a test, else this checkout's; a checkout with local changes is named so in SOURCE.txt.
    (23 Dec 2026, R9's setup) the decomp's line names its folder in the setup, sf3sync_src\\EXPORT (default DECOMP), with the
    commit as the project's own: the public repository's history is a filtered copy (publish_d: patches/sf3x and the owner's
    art left out), so a commit id of the project is not one of the public repository's"""
    sha, dirty = sf3pc if sf3pc else sf3pc_commit()
    if not sha: raise SystemExit("SOURCE.txt: this checkout's commit could not be read (git)")
    if not re.fullmatch(r'[0-9a-f]{8,40}', decomp or ''):
        raise SystemExit(f'SOURCE.txt: the SF3 Decomp commit is not known ({decomp!r}): give --decomp-commit SHA')
    for name, src in LICENCE_FILES:
        if not os.path.isfile(src): raise SystemExit(f'the licence text {name} is not here: {src}')
        shutil.copyfile(src, os.path.join(setup, name))
    with open(os.path.join(setup, 'SOURCE.txt'), 'w', encoding='utf-8', newline='\r\n') as f:
        f.write(SOURCE_TXT.format(sf3pc_url=SOURCES[0][1], sf3pc=sha, decomp_url=SOURCES[1][1], decomp=decomp, export=export or decomp,
                                  dirty=' (with local changes that are not in that commit)' if dirty else ''))
    if dirty: say('SOURCE.txt: this checkout has local changes that are not in its commit (named so in SOURCE.txt)')
    return sha, dirty
GATE = os.path.join(SF3PC, 'bdata', 'gate.ps1')
RUNS = os.path.join(SF3PC, 'release_test', 'runs_us.json')
OLD_INSTALL = os.path.join(SF3PC, 'release_test', 'smoke_us').replace('\\', '/')     # the install path inside the template run file
D = os.path.join(PROJECT, 'Discs')
PATCHES = os.path.join(PROJECT, 'Translator', 'SF3Translation', 'SF3PatchWizardV25.1', 'Patches')
# the owner's own discs: slot -> (image, linked translation image or None)
DISC_SETS = {
    'owner-us': {'S1': (os.path.join(D, 'Backup', 'Shining Force III (USA).cue'), None),
                 'S2': (os.path.join(D, 'Translated + Debug', 'GS-9188_V2.000.cue'),) * 2,
                 'S3': (os.path.join(D, 'Translated + Debug', 'GS-9203_V1.001.cue'),) * 2},
}
DISC_SETS['owner-linked'] = dict(DISC_SETS['owner-us'], S1=(DISC_SETS['owner-us']['S1'][0], os.path.join(D, 'Translated + Debug', 'MK-81383_V1.001.cue')))
# the owner's original discs (US S1, JP S2 Rev A, JP S3), no translated image: S2's and S3's English comes from the Patches
# folder (--translation PATCHES, as the setup window links it; docs/INSTALL.md "An original with the Patches folder")
DISC_SETS['owner-originals'] = {
    'S1': DISC_SETS['owner-us']['S1'],
    'S2': (os.path.join(D, 'Shining Force III - Scenario 2 - Nerawareta Miko (Japan) (Rev A).cue'), None),
    'S3': (os.path.join(D, 'Shining Force III - Scenario 3 - Hyouheki no Jashinguu (Japan).cue'), None)}


def say(*a): print(time.strftime('%H:%M:%S'), *a, flush=True)


def gate(cores, a):
    if a.no_gate: return
    r = subprocess.run(['powershell', '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', GATE, str(cores)], capture_output=True, text=True)
    say('gate:', (r.stdout or '').strip() or r.stderr.strip()[-120:])
    if r.returncode: raise SystemExit('the CPU gate timed out')


def run(cmd, log, env=None, cwd=None):
    """a heavy step: output to LOG, returns the exit code"""
    say('run:', ' '.join(f'"{c}"' if ' ' in c else c for c in cmd), '->', log)
    with open(log, 'wb') as f:
        return subprocess.run(cmd, stdout=f, stderr=subprocess.STDOUT, env=env, cwd=cwd).returncode


def step_build(a, out, env):
    gate(4, a)
    r = run([sys.executable, '-I', '-B', os.path.join(REPO, 'm3', 'build.py'), '--out', os.path.join(out, 'build'),
             '--units-dir', os.path.join(out, 'units'), '--jobs', str(a.jobs)], os.path.join(out, 'build.log'), env, REPO)
    if r or not os.path.isfile(os.path.join(out, 'build', 'sf3pc64.exe')): raise SystemExit(f'the program build failed (exit {r}; {out}\\build.log)')


def step_trace(out):
    """the trace copied, with a log naming this checkout's installer files (the module's text)"""
    dst = os.path.join(out, 'trace')
    if os.path.isdir(dst): shutil.rmtree(dst)
    shutil.copytree(a_trace(), dst)
    with open(os.path.join(dst, 'zz_release_installer.txt'), 'w', encoding='utf-8', newline='\n') as f:
        for dp, dn, fn in os.walk(HERE):
            dn[:] = [d for d in dn if d != '__pycache__']
            for n in fn:
                if n.endswith('.pyc') or (dp == HERE and n == 'release.py'): continue
                f.write('O\t' + os.path.join(dp, n) + '\n')
    return dst


def a_trace(): return ARGS.trace


def art_dir(a):
    """the art folder bundle.py gets (--art): --art, else ART when it is there; None with --no-art or when there is none"""
    if a.no_art: return None
    if a.art:
        if not os.path.isdir(a.art): raise SystemExit(f'--art {a.art}: no such folder')
        return os.path.abspath(a.art)
    return ART if os.path.isdir(ART) else None


def step_bundle(a, out, env):
    setup = os.path.join(out, 'SF3PC-setup')
    if os.path.isdir(setup): raise SystemExit(f'{setup} exists: choose another OUT, or remove it')
    trace = step_trace(out)
    cmd = [sys.executable, '-I', '-B', os.path.join(HERE, 'bundle.py'), 'build', setup, '--embed', a.embed, '--export', a.export,
           '--trace', trace, '--whole-export', '--whole-python', '--site', a.site]
    if os.path.isfile(a.expat): cmd += ['--expat', a.expat]
    for name, ver, lic in site_check(a.site):     # (22 Dec 2026) the site packages' own licence texts
        cmd += ['--notice', f'{name} {ver} (python\\site-packages; the compact films of a Saturn build. Its other licence files: '
                f'python\\site-packages\\{os.path.relpath(os.path.dirname(lic), a.site)})={lic}']
    # the other licence texts (docs/LICENSES.md): each under its title in NOTICE.txt; a missing one stops the release
    for title, rel in NOTICES:
        p = os.path.join(PROJECT, *rel.split('/'))
        if not os.path.isfile(p): raise SystemExit(f'the licence text for "{title}" is not here: {p}')
        cmd += ['--notice', f'{title}={p}']
    art = art_dir(a)
    say(f'art: {art}' if art else 'art: none (plain cards, no icon on sf3pc-launcher.exe)' + (' (--no-art)' if a.no_art else f' ({ART} is not here)'))
    if art: cmd += ['--art', art]
    if a.layout:
        recs = []
        for g in a.layout:
            m = re.match(r'([a-z0-9][a-z0-9-]*)=(.+)$', g)        # (TEMPLATE=RECORD: the template kept with each file of the glob)
            pre, pat = (m.group(1) + '=', m.group(2)) if m else ('', g)
            found = sorted(glob.glob(pat))
            if not found: raise SystemExit(f'--layout {g}: no such file')
            recs += [pre + p for p in found]
        for p in recs: cmd += ['--layout', p]
    else:
        if not a.disc: raise SystemExit('no layout record: give --layout RECORD, or --disc S3=.. --disc S1=.. --disc S2=.. to make one (slow: a normal build)')
        gate(4, a)
        cmd += ['--record-layout'] + [x for d in a.disc for x in ('--disc', d)]
    r = run(cmd, os.path.join(out, 'bundle.log'), env)
    if r: raise SystemExit(f'bundle.py failed (exit {r}; {out}\\bundle.log)')
    for n in ('sf3pc64.exe', 'SDL3.dll'): shutil.copyfile(os.path.join(out, 'build', n), os.path.join(setup, n))
    # check: the bundle's installer is this checkout's, and its window has both starts (the .cmd and the exe, bundle.py)
    for n in ('sf3install.py', 'banks.py', 'bundle.py'):
        if open(os.path.join(setup, 'installer', n), 'rb').read() != open(os.path.join(HERE, n), 'rb').read():
            raise SystemExit(f'the bundle holds another installer than this checkout ({n})')
    for n in ('sf3pc-setup.cmd', 'sf3pc-launcher.exe') + (('art/app-icon.ico',) if art else ()):
        if not os.path.isfile(os.path.join(setup, n)): raise SystemExit(f'the bundle has no {n}')
    # (11 Dec 2026) the front door: both start the one app (installer/front.py), not setup's own window
    if 'installer\\front.py' not in open(os.path.join(setup, 'sf3pc-setup.cmd'), encoding='utf-8', errors='replace').read():
        raise SystemExit('the bundle\'s sf3pc-setup.cmd does not start the one app (installer\\front.py)')
    decomp = a.decomp_commit or os.path.basename(a.export.rstrip('\\/')).lower()
    sf3pc, _ = licence_files(setup, decomp, export=os.path.basename(a.export.rstrip('\\/')))
    if step_toolchain(a, out, setup): step_toolchain_source(a, out, setup, sf3pc, decomp)
    say(f'bundle: {setup}')
    return setup


def site_check(site):
    """(22 Dec 2026) SITE's packages for the setup's Python -> [(name, version, licence file)]: each *.dist-info's wheel tag is
    PY_TAG (or py3-none-any) and every file its RECORD lists is there with that hash; SystemExit naming the first fault"""
    import csv, base64, hashlib
    if not os.path.isdir(site): raise SystemExit(f'--site {site}: no such folder (numpy for a Saturn build: docs/INSTALL.md "The bundle")')
    pkgs = []
    for di in sorted(n for n in os.listdir(site) if n.endswith('.dist-info')):
        d = os.path.join(site, di)
        tags = [ln.split(':', 1)[1].strip() for ln in open(os.path.join(d, 'WHEEL'), encoding='utf-8') if ln.startswith('Tag:')]
        if not any(t in (PY_TAG, 'py3-none-any') for t in tags): raise SystemExit(f'{di}: wheel tag {tags}, not {PY_TAG}')
        n = 0
        for row in csv.reader(open(os.path.join(d, 'RECORD'), encoding='utf-8')):
            if len(row) < 2 or not row[1] or row[0].startswith('../'): continue   # (../Scripts: pip's commands, not shipped)
            p = os.path.join(site, *row[0].split('/'))
            alg, _, want = row[1].partition('=')
            if not os.path.isfile(p): raise SystemExit(f'{di}: {row[0]} is missing')
            with open(p, 'rb') as f: got = base64.urlsafe_b64encode(hashlib.new(alg, f.read()).digest()).rstrip(b'=').decode()
            if got != want: raise SystemExit(f'{di}: {row[0]} is not the file its RECORD names')
            n += 1
        name, _, ver = di[:-len('.dist-info')].partition('-')
        lic = next((os.path.join(d, *x) for x in (('licenses', 'LICENSE.txt'), ('LICENSE.txt',)) if os.path.isfile(os.path.join(d, *x))), None)
        if not lic: raise SystemExit(f'{di}: no licence file')
        pkgs.append((name, ver, lic))
        say(f'site: {name} {ver} ({", ".join(tags)}), {n} files as its RECORD names')
    if not pkgs: raise SystemExit(f'--site {site}: no package (*.dist-info) in it')
    return pkgs


def step_toolchain(a, out, setup):
    """(22 Dec 2026) the Saturn compilers into SETUP/saturn_toolchain: the export's tools/build_paths.py copy --from-this-pc
    (its list tools/saturn_toolchain.json: size and SHA-1 of every file), then each set looked up as the setup will look"""
    bp, man = (os.path.join(a.export, 'tools', n) for n in ('build_paths.py', 'saturn_toolchain.json'))
    if a.no_saturn_toolchain:
        say('saturn_toolchain: not copied (--no-saturn-toolchain): this setup builds no Saturn image')
        return None
    if not (os.path.isfile(bp) and os.path.isfile(man)):
        raise SystemExit('the export has no Saturn toolchain list (tools/build_paths.py and tools/saturn_toolchain.json, SF3 Decomp '
                         'fixed-paths-2): give --no-saturn-toolchain for a setup that builds no Saturn image')
    dest = os.path.join(setup, 'saturn_toolchain')
    env = {k: v for k, v in os.environ.items() if k not in TOOLCHAIN_VARS + ('SF3PC_INSTALLER', 'SF3_NO_DEV_TOOLCHAIN')}
    r = run([sys.executable, '-I', '-B', bp, 'copy', dest, '--from-this-pc'], os.path.join(out, 'toolchain.log'), env, a.export)
    if r: raise SystemExit(f'the toolchain copy failed (exit {r}; {out}\\toolchain.log)')
    env.update(SF3PC_INSTALLER=os.path.join(setup, 'installer'), SF3_NO_DEV_TOOLCHAIN='1')
    q = subprocess.run([sys.executable, '-I', '-B', bp, '--json'], env=env, cwd=a.export, capture_output=True, text=True, timeout=120)
    try: got = json.loads(q.stdout)
    except ValueError: raise SystemExit(f'build_paths.py --json gave no answer (exit {q.returncode}): {q.stderr.strip()[-200:]}')
    sets = got.get('sets') or got
    bad = {k: v.get('from') for k, v in sets.items() if v.get('from') != 'install'}
    if bad: raise SystemExit(f'the setup\'s saturn_toolchain is not what its builds would take: {bad}')
    files = [os.path.join(dp, n) for dp, _, fn in os.walk(dest) for n in fn]
    size = sum(os.path.getsize(p) for p in files)
    say(f'saturn_toolchain: {len(files)} files, {size:,} bytes; the setup finds {", ".join(sorted(sets))} there')
    return dict(files=len(files), bytes=size)


def step_toolchain_source(a, out, setup, sf3pc, decomp):
    """(22 Dec 2026) the compilers' source beside the setup (toolchain_source.make), then the release check on it"""
    ts = _ts()
    pc = ts.this_pc(a.export)
    src = a.toolchain_src or ts.default_src(pc['mingw'])
    try:
        r = ts.make(a.export, setup, os.path.join(out, ts.FOLDER), src, pc['mingw'], pc['sh2'], sf3pc, decomp, log=say)
    except ts.Stop as ex:
        raise SystemExit(f'the compilers\' source: {ex}')
    release_check(setup)
    return r


def _ts():
    """toolchain_source, beside this script (python -I puts no script folder on sys.path)"""
    if HERE not in sys.path: sys.path.insert(0, HERE)
    import toolchain_source
    return toolchain_source


def release_check(setup):
    """(22 Dec 2026) toolchain_source.check: SystemExit naming every problem"""
    ts = _ts()
    bad = ts.check(setup)
    if bad: raise SystemExit('the release check failed:\n  ' + '\n  '.join(bad))
    say(f'release check: {ts.FOLDER} beside {os.path.basename(setup)} and its texts PASS' if os.path.isdir(os.path.join(setup, ts.SETS_ROOT))
        else 'release check: no saturn_toolchain, no source folder needed: PASS')


def free_port():
    with socket.socket() as k:
        k.bind(('127.0.0.1', 0))
        return k.getsockname()[1]


def app_call(url, path, method='GET', token=None, body=None, timeout=30):
    """(status, answer) of the one app's PATH; (None, error text) when it doesn't answer"""
    rq = urllib.request.Request(url + path, method=method, data=json.dumps(body or {}).encode() if method == 'POST' else None)
    if method == 'POST': rq.add_header('Content-Type', 'application/json')
    if token: rq.add_header('X-SF3-Token', token)
    try:
        with urllib.request.urlopen(rq, timeout=timeout) as r: st, data = r.status, r.read()
    except urllib.error.HTTPError as ex: st, data = ex.code, ex.read()
    except OSError as ex: return None, str(ex)
    try: return st, json.loads(data)
    except ValueError: return st, data


def app_up(setup, work, log=say):
    """the bundle's front door as the owner starts it (sf3pc-launcher.exe), with no window, on a free port, its builder data
    folder and APPDATA in WORK (the owner's are never read or written) -> (process, url, token, env), or (None, why, None, None)"""
    port = free_port()
    env = dict(os.environ, SF3SYNC_BUILDER_DATA=os.path.join(work, 'app data'), APPDATA=os.path.join(work, 'appdata'),
               LOCALAPPDATA=os.path.join(work, 'localappdata'), SF3PC_LAUNCHER_QUIET='1')
    # (the bundle's own export, installer and program; no pointer, browser or developer's folders of this machine)
    for k in ('SF3SYNC_ROOT', 'SF3PC_INSTALLER', 'SF3PC_INSTALL_POINTER', 'SF3PC_PROGRAM', 'BROWSER', 'SF3_WORK', 'SF3_PATCH_FOLDER') \
            + TOOLCHAIN_VARS: env.pop(k, None)    # (a toolchain variable would win over the setup's own saturn_toolchain)
    for d in ('appdata', 'localappdata'): os.makedirs(os.path.join(work, d), exist_ok=True)
    exe = os.path.join(setup, 'sf3pc-launcher.exe')
    p = subprocess.Popen([exe, '--no-browser', '--port', str(port)], env=env, cwd=work)
    url = f'http://127.0.0.1:{port}'
    for _ in range(600):
        st, page = app_call(url, '/', timeout=5)
        if st == 200: break
        if p.poll() is not None: return None, f'the app ended at its start (exit {p.returncode}; {setup}\\logs\\launcher.log)', None, None
        time.sleep(0.1)
    else:
        p.kill(); p.wait()
        return None, 'the app did not answer in 60 s', None, None
    m = re.search(rb'<meta name="sf3-token" content="([^"]+)">', page if isinstance(page, bytes) else b'')
    st, state = app_call(url, '/api/state')
    pc = ((state or {}).get('platforms') or {}).get('pc') if st == 200 else None
    if not m or not (pc or {}).get('available'):
        app_down(p, url, m.group(1).decode() if m else None)
        return None, f"the app has no PC side (pcapp): {(pc or {}).get('error') or st}", None, None
    log(f'app: {url} (sf3pc-launcher.exe, pid {p.pid}), pcapp attached (contract {pc.get("version")})')
    return p, url, m.group(1).decode(), env


def app_down(p, url, token):
    """/api/pc/quit, then the exe's own end -> its exit code (None: it had to be stopped)"""
    if token: app_call(url, '/api/pc/quit', 'POST', token, timeout=60)
    try: return p.wait(timeout=60)
    except subprocess.TimeoutExpired:
        subprocess.run(['taskkill', '/PID', str(p.pid), '/T', '/F'], capture_output=True)
        p.wait()
        return None


def app_install(setup, work, folder, discs, translation=None, template='definitive', log=say):
    """an install through the one app, as the Install tab makes it: the app up (app_up), pcapp's POST /api/pc/install {folder,
    kind portable, discs, linked, translation, template, no shortcuts}, its job followed on /api/job (its lines into
    WORK/install.log), the app's /api/pc/quit. DISCS: {slot: (image, linked image or None)}. -> (ok, facts): ok when the job
    ended done, the app took the folder as its install, and the app and the exe ended cleanly"""
    facts = {}
    logs_new = not os.path.isdir(os.path.join(setup, 'logs'))
    p, url, tok, env = app_up(setup, work, log)
    if p is None:
        facts['why'] = url
        return False, facts
    body = {'folder': folder, 'kind': 'portable', 'discs': {s: d for s, (d, l) in discs.items()},
            'linked': {s: l for s, (d, l) in discs.items() if l}, 'shortcuts': [], 'template': template}
    if translation: body['translation'] = translation
    ok = False
    try:
        st, r = app_call(url, '/api/pc/install', 'POST', tok, body, timeout=120)
        if st != 200 or not isinstance(r, dict) or 'job' not in r:
            facts['why'] = f'/api/pc/install answered {st}: {r if not isinstance(r, dict) else r.get("error") or r}'
            return False, facts
        n, job, seen, t0 = 0, r['job'], None, time.time()
        with open(os.path.join(work, 'install.log'), 'w', encoding='utf-8') as f:
            while True:
                st, j = app_call(url, f'/api/job?since={n}', timeout=60)
                if st != 200 or not isinstance(j, dict) or j.get('id') != job.get('id'):
                    facts['why'] = f'/api/job answered {st}'
                    break
                for ln in j.get('lines') or []: f.write((str(ln[-1]) if isinstance(ln, list) and ln else str(ln)) + '\n')     # ([time, kind, text])
                f.flush()
                n = j.get('n', n)
                res = j.get('result') or {}
                step = res.get('step')
                if step != seen:
                    seen = step
                    log(f'install: {step or "starting"} ({(time.time() - t0) / 60:.1f} min)')
                if j.get('status') != 'running':
                    facts.update(status=j.get('status'), rc=res.get('rc'), install=res.get('install'), profile=res.get('profile'),
                                 problems=res.get('problems'), minutes=round((time.time() - t0) / 60, 1))
                    break
                time.sleep(2)
        st, ps = app_call(url, '/api/pc/state')
        facts['app_install'] = ((ps or {}).get('install') or {}).get('folder') if st == 200 else None
        same = lambda x: bool(x) and os.path.normcase(os.path.abspath(x)) == os.path.normcase(os.path.abspath(folder))
        ok = facts.get('status') == 'done' and same(facts.get('install')) and same(facts.get('app_install'))
    finally:
        code = app_down(p, url, tok)
        facts['exe_exit'] = code
        if code != 0: ok = False
        lg = os.path.join(setup, 'logs')
        if os.path.isfile(os.path.join(lg, 'launcher.log')):
            shutil.copyfile(os.path.join(lg, 'launcher.log'), os.path.join(work, 'launcher.log'))
            if logs_new: shutil.rmtree(lg, ignore_errors=True)        # (the bundle is left as it was built)
    return ok, facts


def smoke(a, out, setup):
    """-> (installed ok, runs ok or None when not run)"""
    sm = os.path.join(out, 'smoke')
    os.makedirs(sm, exist_ok=True)
    folder = os.path.join(sm, 'install')
    if os.path.exists(folder): raise SystemExit(f'{folder} exists: choose another OUT')
    if a.carry_on:
        say(f'carry-on: a copy of {a.carry_on}')
        shutil.copytree(a.carry_on, folder)
    discs = DISC_SETS[a.discs]
    miss = [p for s, (d, l) in discs.items() for p in (d, l) if p and not os.path.isfile(p)]
    if miss: raise SystemExit(f'the disc set {a.discs}: not there: {miss}')
    gate(4, a)
    want = a.template or 'definitive'
    ok, facts = app_install(setup, sm, folder, discs, PATCHES if os.path.isdir(PATCHES) else None, template=want)
    say(f'install through the app: {facts}')
    banks = any(s in discs for s in ('S1', 'S2'))
    inst_ok = ok and (not banks or os.path.isfile(os.path.join(folder, 'banks', 'layout.txt')))
    if inst_ok and banks:
        # the edition the banks were built from and how (the install's record): the one asked for, by the data-only build
        try:
            bk = json.load(open(os.path.join(folder, 'sf3pc_install.json'), encoding='utf-8')).get('banks') or {}
        except (OSError, ValueError):
            bk = {}
        got = bk.get('template')
        say(f"banks: template {got}, build {(bk.get('build') or {}).get('mode')} ({(bk.get('build') or {}).get('why') or ''})")
        if got != want:
            say(f'the banks are the {got} template\'s, not the {want} asked for')
            inst_ok = False
    if not inst_ok: return False, False
    if a.no_play: return True, None
    runs = json.load(open(a.runs, encoding='utf-8'))
    fwd = folder.replace('\\', '/')
    def rew(v):
        if isinstance(v, str): return v.replace(OLD_INSTALL, fwd)
        if isinstance(v, list): return [rew(x) for x in v]
        if isinstance(v, dict): return {k: rew(x) for k, x in v.items()}
        return v
    rf = os.path.join(sm, 'runs.json')
    json.dump(rew(runs), open(rf, 'w', encoding='utf-8'), indent=1)
    gate(2, a)
    r = run([sys.executable, '-I', '-B', os.path.join(REPO, 'tools', 'm2_runs.py'), os.path.join(sm, 'runs_out'), '--exe', os.path.join(setup, 'sf3pc64.exe'),
             '--runs', rf, '--set', 'all', '--jobs', str(a.runs_jobs)], os.path.join(sm, 'runs.log'), None, REPO)
    sx = os.path.join(sm, 'runs_out', 'summary.txt')
    if os.path.isfile(sx): print(open(sx, encoding='utf-8', errors='replace').read()[:3000])
    return True, r == 0


def main():
    global ARGS
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('export', nargs='?'); ap.add_argument('out', nargs='?')
    ap.add_argument('--check', metavar='SETUP', help='only the release check of a setup made before (toolchain_source.check): the '
                    'compilers\' source beside it, its SHA256SUMS.txt, the texts\' leak check')
    ap.add_argument('--toolchain-src', metavar='SRC', help="where this PC keeps the compilers' source archives (SRC/m68k_src, "
                    "SRC/msys2_src; default: the downloads folder beside the export's MSYS2)")
    ap.add_argument('--layout', action='append', default=[], metavar='[TEMPLATE=]RECORD', help='a layout record (a glob is fine; TEMPLATE= when its '
                    'name does not say), instead of making them')
    ap.add_argument('--disc', action='append', default=[], metavar='SLOT=IMAGE', help="to make the records: S3, S1, S2 (bundle.py --record-layout, "
                    'one per edition the PC offers)')
    ap.add_argument('--jobs', type=int, default=4)
    ap.add_argument('--decomp-commit', metavar='SHA', help="the SF3 Decomp commit EXPORT was made from, for SOURCE.txt (default: EXPORT's "
                    'folder name, when it is a commit, as an export r9\\src\\<sha8>)')
    ap.add_argument('--embed', default=EMBED); ap.add_argument('--trace', default=TRACE); ap.add_argument('--expat', default=EXPAT)
    ap.add_argument('--site', default=SITE, help=f'packages for the setup\'s Python: numpy for a Saturn build (default {SITE})')
    ap.add_argument('--no-saturn-toolchain', action='store_true', help='no saturn_toolchain folder (an export before SF3 Decomp '
                    'fixed-paths-2): the setup builds no Saturn image')
    ap.add_argument('--setup', metavar='SF3PC-setup', help='use a bundle made before (no build, no bundling): with --smoke, to test it again')
    ap.add_argument('--no-gate', action='store_true', help='skip the CPU gate (bdata/gate.ps1)')
    g = ap.add_mutually_exclusive_group()
    g.add_argument('--art', metavar='DIR', help=f"the owner's art folder for bundle.py --art (default {ART} when it is there)")
    g.add_argument('--no-art', action='store_true', help='no art: plain cards, sf3pc-launcher.exe with no icon')
    ap.add_argument('--smoke', action='store_true'); ap.add_argument('--discs', choices=sorted(DISC_SETS), default='owner-us')
    ap.add_argument('--template', metavar='ID', help="smoke: the install's edition (sf3install --template: definitive, base-edition); default the Definitive")
    ap.add_argument('--carry-on', metavar='FOLDER', help='smoke: install into a copy of this install instead of a fresh folder')
    ap.add_argument('--runs', default=RUNS, help='smoke: the run file (its install path is rewritten)')
    ap.add_argument('--runs-jobs', type=int, default=2)
    ap.add_argument('--no-play', action='store_true', help='smoke: the install through the app only, not the play checks')
    a = ARGS = ap.parse_args()
    if a.check:
        release_check(os.path.abspath(a.check))
        return
    if not (a.export and a.out): ap.error('EXPORT and OUT are needed (or --check SETUP)')
    a.export, out = os.path.abspath(a.export), os.path.abspath(a.out)
    if not os.path.isfile(os.path.join(a.export, 'tools', 'builder', 'static', 'css', 'builder.css')): raise SystemExit(f'{a.export}: not an SF3Sync tree')
    os.makedirs(out, exist_ok=True)
    env = dict(os.environ, SF3SYNC_ROOT=a.export, PYTHONDONTWRITEBYTECODE='1')
    t0 = time.time()
    if a.setup:
        setup = os.path.abspath(a.setup)
        if not os.path.isfile(os.path.join(setup, 'sf3install.cmd')): raise SystemExit(f'{setup}: not a bundle (no sf3install.cmd)')
    else:
        step_build(a, out, env)
        setup = step_bundle(a, out, env)
        say(f'release built in {(time.time() - t0) / 60:.1f} min')
    if a.smoke:
        release_check(setup)                        # (22 Dec 2026: a setup without its compilers' source is not tested as a release)
        i, r = smoke(a, out, setup)
        print(f'SMOKE install: {"PASS" if i else "FAIL"}   play checks: {"PASS" if r else ("FAIL" if i and r is not None else "not run")}   (details: {out}\\smoke)')
        if not i or r is False: sys.exit(1)


if __name__ == '__main__':
    main()
