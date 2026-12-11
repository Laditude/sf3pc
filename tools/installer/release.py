"""Release script: an SF3Sync export -> the program build, the layout records, the installer bundle, optionally a smoke test.

    python -I tools/installer/release.py EXPORT OUT [--layout [TEMPLATE=]RECORD ... | --disc S3=IMG --disc S1=IMG --disc S2=IMG]
                                         [--jobs 4] [--embed DIR] [--trace LOGDIR] [--expat COPYING] [--no-gate]
                                         [--setup BUNDLE] [--smoke --discs owner-us|owner-linked|owner-originals [--template ID]
                                          [--carry-on FOLDER] [--runs FILE] [--runs-jobs 2]]

EXPORT is SF3Sync's tree (a checkout or a read-only export; only read). OUT gets:
    build/ units/        m3/build.py --out OUT/build --units-dir OUT/units --jobs N (SF3SYNC_ROOT = EXPORT)
    SF3PC-setup/         bundle.py build ... --whole-export --layout RECORD (it compiles sf3pc-launcher.exe too), then sf3pc64.exe
                         and SDL3.dll beside sf3install.cmd
    smoke/               with --smoke: the install, the run file and the play checks' results

Layout records: --layout takes records made before (a normal banks step leaves FOLDER/pipeline/banks/layout-<template>-*.json.gz;
a glob is fine; TEMPLATE= names the template of a record whose name doesn't), else bundle.py makes them (--record-layout: one
normal build with the SH-2 compiler from the --disc images for each edition an install can be made for on the PC, the export's
templates whose base is the Definitive or the Base edition: bundle.py pc_editions; 11 Dec 2026, pin 4).

Smoke --template ID: the install's edition (sf3install install --template, as the PC app's Install tab sends the cards' edition;
a preset such as Enhanced is installed as its base, so give the base: definitive or base-edition). Without it, the Definitive.

The trace pitfall (bundle.py: "the trace holds no installer run"): a trace names the installer's files by the path they had
when it was recorded, and bundle.py takes only those under ITS OWN tools/installer. So the trace is copied to OUT/trace and a
log is added that lists every file of this tools/installer; the bundle then holds this checkout's installer whichever worktree
the trace came from, and the script can run from any worktree.

Smoke test: an install from the bundle with the arguments the window's server passes (gui/server.py /api/install), into a fresh
folder (or a copy of --carry-on), then tools/m2_runs.py on the run file (default the release_test one) with its install path
rewritten. Prints PASS or FAIL per step. Heavy steps wait for the CPU gate (bdata/gate.ps1) unless --no-gate.
"""
import os, sys, re, json, glob, time, shutil, argparse, subprocess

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


def step_bundle(a, out, env):
    setup = os.path.join(out, 'SF3PC-setup')
    if os.path.isdir(setup): raise SystemExit(f'{setup} exists: choose another OUT, or remove it')
    trace = step_trace(out)
    cmd = [sys.executable, '-I', '-B', os.path.join(HERE, 'bundle.py'), 'build', setup, '--embed', a.embed, '--export', a.export,
           '--trace', trace, '--whole-export']
    if os.path.isfile(a.expat): cmd += ['--expat', a.expat]
    # the other licence texts (docs/LICENSES.md): each under its title in NOTICE.txt; a missing one stops the release
    for title, rel in NOTICES:
        p = os.path.join(PROJECT, *rel.split('/'))
        if not os.path.isfile(p): raise SystemExit(f'the licence text for "{title}" is not here: {p}')
        cmd += ['--notice', f'{title}={p}']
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
    for n in ('sf3pc-setup.cmd', 'sf3pc-launcher.exe'):
        if not os.path.isfile(os.path.join(setup, n)): raise SystemExit(f'the bundle has no {n}')
    say(f'bundle: {setup}')
    return setup


def smoke(a, out, setup):
    """-> (installed ok, runs ok)"""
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
    # the window's server /api/install: install FOLDER --progress --portable --program EXE --disc S=P ... --linked S=P ... --translation DIR --pipeline
    args = ['install', folder, '--progress', '--portable', '--program', os.path.join(setup, 'sf3pc64.exe')]
    args += [x for s, (d, l) in discs.items() for x in ('--disc', f'{s}={d}')]
    args += [x for s, (d, l) in discs.items() if l for x in ('--linked', f'{s}={l}')]
    if os.path.isdir(PATCHES): args += ['--translation', PATCHES]
    args += ['--pipeline']
    if a.template: args += ['--template', a.template]       # (the PC app's Install tab: the cards' edition, setup_core.install_args)
    gate(4, a)
    t0 = time.time()
    r = run([os.path.join(setup, 'sf3install.cmd')] + args, os.path.join(sm, 'install.log'))
    say(f'install exit {r} in {(time.time() - t0) / 60:.1f} min')
    inst_ok = r == 0 and os.path.isfile(os.path.join(folder, 'banks', 'layout.txt'))
    if inst_ok:
        # the edition the banks were built from and how (the install's record): the one asked for, by the data-only build
        try:
            bk = json.load(open(os.path.join(folder, 'sf3pc_install.json'), encoding='utf-8')).get('banks') or {}
        except (OSError, ValueError):
            bk = {}
        got, want = bk.get('template'), a.template or 'definitive'
        say(f"banks: template {got}, build {(bk.get('build') or {}).get('mode')} ({(bk.get('build') or {}).get('why') or ''})")
        if got != want:
            say(f'the banks are the {got} template\'s, not the {want} asked for')
            inst_ok = False
    if not inst_ok: return False, False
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
    ap.add_argument('export'); ap.add_argument('out')
    ap.add_argument('--layout', action='append', default=[], metavar='[TEMPLATE=]RECORD', help='a layout record (a glob is fine; TEMPLATE= when its '
                    'name does not say), instead of making them')
    ap.add_argument('--disc', action='append', default=[], metavar='SLOT=IMAGE', help="to make the records: S3, S1, S2 (bundle.py --record-layout, "
                    'one per edition the PC offers)')
    ap.add_argument('--jobs', type=int, default=4)
    ap.add_argument('--embed', default=EMBED); ap.add_argument('--trace', default=TRACE); ap.add_argument('--expat', default=EXPAT)
    ap.add_argument('--setup', metavar='SF3PC-setup', help='use a bundle made before (no build, no bundling): with --smoke, to test it again')
    ap.add_argument('--no-gate', action='store_true', help='skip the CPU gate (bdata/gate.ps1)')
    ap.add_argument('--smoke', action='store_true'); ap.add_argument('--discs', choices=sorted(DISC_SETS), default='owner-us')
    ap.add_argument('--template', metavar='ID', help="smoke: the install's edition (sf3install --template: definitive, base-edition); default the Definitive")
    ap.add_argument('--carry-on', metavar='FOLDER', help='smoke: install into a copy of this install instead of a fresh folder')
    ap.add_argument('--runs', default=RUNS, help='smoke: the run file (its install path is rewritten)')
    ap.add_argument('--runs-jobs', type=int, default=2)
    a = ARGS = ap.parse_args()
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
        i, r = smoke(a, out, setup)
        print(f'SMOKE install: {"PASS" if i else "FAIL"}   play checks: {"PASS" if r else ("FAIL" if i else "not run")}   (details: {out}\\smoke)')
        if not (i and r): sys.exit(1)


if __name__ == '__main__':
    main()
