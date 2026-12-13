"""PC compile check (SF3PC; docs/PC_NATIVE.md section 29): does the SF3Sync checkout's game C still compile for the PC?
A fast pre-merge check for the decomp session: the PC's real compile (m3/build.py's steps 1-3, optionally 5-6), no link, no run.

    python -I tools/pc_check.py --src CHECKOUT [--units X007 S3/X1BTL329 ...] [--changed-since REV] [--jobs 2]
                                [--full] [--out DIR] [--regen] [--list-units] [--gen-include DIR ...]

Exit 0: every checked unit compiles. Exit 1: a short list, one line per failed unit (unit, file:line, the first error).
Exit 2: a bad argument (a unit name the checkout does not have: the valid names are listed).

What it runs (all through m3/build.py, --stop-after; nothing is copied from it):
1. units: m3/tools/units.py makes the units and symbol tables of SF3Sync's build for the checkout (SF3SYNC_ROOT);
2. the switch rewrite of the build's copy of the game C (m3/tools/rt_switch.py, rt_transform.py, rt_hand.json:
   docs/PC_NATIVE.md section 19), into OUT/build/rt, and sf3_opts.h;
3. the i686 front end (clang -S -emit-llvm -DPLATFORM_PC, P0's prelude and sf3_opts.h) of each unit on the rewritten C.
That is the default (the "front" depth): it is what catches C that only breaks after the rewrite (a file-scope `#if` that
picked a signature while the body's `#if` became a runtime `if`: x007.c, 2 Dec 2026). A plain
`-DPLATFORM_PC -fsyntax-only` of the original C does not: both `#if`s read 0 there.
--full adds steps 5-6 (the ir_m3 rewrite of the IR and the x86-64 clang objects), still no link: what only fails there
(IR the rewrite cannot place, a PC-only symbol, x86-64 clang errors) and costs several times the front end.
--units NAME ...: the decomp's names (X007, 1ST, S3/X1BTL329, PD/X026, E17, a bare X1BTL329 for every disc) or units.py's
own (s3_x007, s3sc_x1btl329); several by spaces or commas. --changed-since REV: the units whose C changed between REV and
the checkout's HEAD (git diff, the checkout is only read) plus the dirty files, every unit when a shared header or a
build tool changed. Default: every unit.
Reads only: the checkout is never written (units.py's analysis caches and the build go to OUT; bytecode off). OUT defaults
to {work}/pc_check/<leaf>_<hash of the checkout's path> (SF3_WORK, default Work next to the project's repositories):
OUT/units (units, symbol tables, caches), OUT/build (rt copy, IR, results.json), OUT/stamp.json (the content fingerprint
of the checkout's C: when it changes the units and the rewrite are made again, otherwise the cache is reused and only the
front end runs again). A cache lives per checkout path; `--regen` forces the units and the rewrite.
"""
import os, re, sys, json, time, hashlib, argparse, subprocess, importlib.util
HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
PROJECT = os.path.normpath(os.environ.get('SF3_PROJECT') or os.path.join(REPO, '..'))
WORK = os.environ.get('SF3_WORK', os.path.join(PROJECT, 'Work'))
SHARED = ('decomp/include/', 'tools/decomp/')               # a change here can change any unit


def git(src, *a):
    r = subprocess.run(['git', '-C', src, *a], capture_output=True, text=True, errors='replace')
    return r.stdout if r.returncode == 0 else None


def fingerprint(src):
    """content hash of everything the units and the rewrite read from the checkout (mtimes lie in a git archive)"""
    h = hashlib.sha1()
    for base in ('decomp', os.path.join('tools', 'decomp'), os.path.join('data', 'translation')):
        for d, ds, fs in os.walk(os.path.join(src, base)):
            ds.sort()
            for f in sorted(fs):
                if f.endswith(('.c', '.h', '.py', '.json', '.txt')) and '__pycache__' not in d:
                    p = os.path.join(d, f)
                    h.update(os.path.relpath(p, src).replace('\\', '/').encode() + b'\0' + open(p, 'rb').read() + b'\0')
    return h.hexdigest()


def resolve_names(tokens, units):
    """decomp names to units.py names; (names, unknown tokens)"""
    have = {u['name'] for u in units if 'src' in u}
    out, bad = [], []
    for t in tokens:
        t0 = t.strip().replace('\\', '/').lower()
        if not t0: continue
        if t0 in have: out.append(t0); continue
        disc, _, f = t0.rpartition('/')
        f = re.sub(r'\.(bin|c)$', '', f)
        cand = []
        if disc in ('s3', ''):
            cand += ['s3_' + f, 'fx_' + f]
        if disc in ('pd', ''):
            cand += ['pd_' + f]
        for d, pre in (('s3', 's3sc_'), ('s1', 's1sc_'), ('s2', 's2sc_'), ('pd', 'pdsc_')):
            if disc in (d, ''): cand.append(pre + f)
        if disc == '' and f in ('overlay', 'banks', 'bestiary', 'campsel', 'bprep', 'emblem'): cand.append('ov_' + f)
        got = [c for c in dict.fromkeys(cand) if c in have]
        if got: out += got
        else: bad.append(t)
    return list(dict.fromkeys(out)), bad


def changed_units(src, rev, units):
    """units whose C changed in `git diff REV` (REV to the working tree), or every unit when a shared file changed"""
    d = git(src, 'diff', '--name-only', rev)
    if d is None: raise SystemExit(f'--changed-since {rev}: git diff failed in {src}')
    files = [x.strip() for x in d.splitlines() if x.strip()]
    if any(f.startswith(SHARED) for f in files): return [u['name'] for u in units if 'src' in u], 'a shared header or build tool changed'
    dec = {f[len('decomp/'):] for f in files if f.startswith('decomp/')}
    return [u['name'] for u in units if 'src' in u and dec & set(u.get('covers') or [])], f'{len(files)} files changed'


def main():
    ap = argparse.ArgumentParser(description='the PC compile check: the game C of an SF3Sync checkout through the PC\'s switch rewrite and front end')
    ap.add_argument('--src', required=True, help='the SF3Sync checkout (the folder holding decomp/); only read')
    ap.add_argument('--units', nargs='*', default=[], help='X007 1ST S3/X1BTL329 PD/X026 E17 ... (default: every unit)')
    ap.add_argument('--changed-since', metavar='REV', help="only the units whose C changed since REV (all if a shared header did)")
    ap.add_argument('--jobs', type=int, default=2)
    ap.add_argument('--full', action='store_true', help='also the ir_m3 rewrite and the x86-64 objects (no link)')
    ap.add_argument('--out', help='the output and cache folder (default {work}/pc_check/<leaf>_<hash of the path>)')
    ap.add_argument('--regen', action='store_true', help='make the units and the switch rewrite again')
    ap.add_argument('--gen-include', action='append', default=[], metavar='DIR', help='repeatable: a folder of generated headers '
                    '(weapon_colours_gen.h, ...), passed to build.py as -I DIR before the other include folders of the game units')
    ap.add_argument('--list-units', action='store_true', help='print the valid unit names and stop')
    a = ap.parse_args()
    src = os.path.normpath(os.path.abspath(a.src))
    if not os.path.isdir(os.path.join(src, 'decomp')): raise SystemExit(f'{src}: no decomp/ folder (not an SF3Sync checkout)')
    key = hashlib.sha1(src.lower().encode()).hexdigest()[:8]
    out = os.path.abspath(a.out or os.path.join(WORK, 'pc_check', os.path.basename(src) + '_' + key))
    try: inside = os.path.commonpath([out, src]) == src
    except ValueError: inside = False                   # (another drive)
    if inside: raise SystemExit(f'{out}: the output folder must be outside the checkout')
    os.makedirs(out, exist_ok=True)
    t0 = time.time()
    env = dict(os.environ, SF3SYNC_ROOT=src, PYTHONDONTWRITEBYTECODE='1')
    os.environ.update(SF3SYNC_ROOT=src, PYTHONDONTWRITEBYTECODE='1')
    sys.dont_write_bytecode = True
    units_dir, build_dir, stamp = os.path.join(out, 'units'), os.path.join(out, 'build'), os.path.join(out, 'stamp.json')
    fp = fingerprint(src)
    old = json.load(open(stamp)) if os.path.exists(stamp) else {}
    regen = a.regen or old.get('fingerprint') != fp or old.get('src') != src
    # the units, through m3/build.py's own gen_units (stale by the fingerprint, not by mtimes)
    spec = importlib.util.spec_from_file_location('m3build', os.path.join(REPO, 'm3', 'build.py'))
    b = importlib.util.module_from_spec(spec); spec.loader.exec_module(b)
    if os.path.normpath(b.p0.ROOT) != src: raise SystemExit(f'internal: build.py reads {b.p0.ROOT}, not {src}')
    man = b.gen_units(regen, units_dir, '')
    t_units = time.time() - t0
    json.dump(dict(fingerprint=fp, src=src), open(stamp, 'w'))
    allu = man['units']
    names = sorted(u['name'] for u in allu if 'src' in u)
    if a.list_units:
        print('units.py names (the decomp names X007, 1ST, S3/X1BTL329, PD/X026, E17 map to them):\n  ' + '\n  '.join(textwrap_cols(names)))
        return 0
    why = ''
    if a.changed_since:
        sel, why = changed_units(src, a.changed_since, allu)
        if not sel:
            print(f'pc_check: no unit changed since {a.changed_since} ({why}): nothing to compile'); return 0
    elif a.units:
        toks = [x for t in a.units for x in t.split(',')]
        sel, bad = resolve_names(toks, allu)
        if bad:
            sys.stderr.write(f'pc_check: unknown unit name(s): {", ".join(bad)}\nvalid names:\n  ' + '\n  '.join(textwrap_cols(names)) +
                             '\n(the decomp names X007, 1ST, S3/X1BTL329, PD/X026, E17, or units.py\'s as listed)\n')
            return 2
    else:
        sel = None
    cmd = [sys.executable, '-I', os.path.join(REPO, 'm3', 'build.py'), '--out', build_dir, '--units-dir', units_dir,
           '--units', ','.join(sel) if sel is not None else 'all', '--jobs', str(a.jobs), '--keep-going',
           '--stop-after', 'objects' if a.full else 'front']
    for d in a.gen_include: cmd += ['--gen-include', os.path.abspath(d)]
    t1 = time.time()
    r = subprocess.run(cmd, capture_output=True, text=True, errors='replace', env=env)
    t_build = time.time() - t1
    res_p = os.path.join(build_dir, 'results.json')
    if os.path.exists(res_p) and os.path.getmtime(res_p) >= t1:
        res = json.load(open(res_p, encoding='utf-8'))
    else:
        res = None
    chk = set(sel) if sel is not None else {u['name'] for u in allu if 'src' in u}
    nchk = len(chk)
    if sel is not None: chk.add('ov_banks')     # (the scenario layer is always compiled with them)
    fails = []
    if res is not None:
        for n in sorted(res):
            e = res[n].get('error')
            if e and n in chk and 'src' in next((u for u in allu if u['name'] == n), {}):
                fails.append((n, res[n].get('step', ''), e))
    ok = nchk - len(fails) if res is not None else 0
    mode = 'full (rewrite and objects, no link)' if a.full else 'front (switch rewrite and IR front end)'
    print(f'pc_check: {src}\n  depth {mode}; {nchk} units{" (" + why + ")" if why else ""}; units+cache {t_units:.0f} s, '
          f'build {t_build:.0f} s, total {time.time() - t0:.0f} s; output {out}')
    if res is None:                       # the build stopped before any unit result: the transform or the layer failed
        tail = [l for l in (r.stdout + r.stderr).strip().splitlines() if l.strip()][-6:]
        print('FAIL: the check could not reach the front end:\n  ' + '\n  '.join(l[:400] for l in tail))
        return 1
    if not fails:
        print(f'OK: {ok} units compile for the PC'); return 0
    print(f'FAIL: {len(fails)} of {nchk} units do not compile for the PC (line numbers are in the rewritten copy, {os.path.join(build_dir, "rt")}):')
    for n, step, e in fails:
        u = next(x for x in allu if x['name'] == n)
        f = os.path.relpath(u['src'], src).replace('\\', '/') if os.path.normpath(u['src']).startswith(src) else os.path.basename(u['src'])
        print(f'  {n} [{step}] {f}: {e}')
    return 1


def textwrap_cols(names, width=110):
    lines, cur = [], ''
    for n in names:
        if len(cur) + len(n) + 2 > width: lines.append(cur.rstrip()); cur = ''
        cur += n + '  '
    return lines + ([cur.rstrip()] if cur else [])


if __name__ == '__main__':
    sys.exit(main() or 0)
