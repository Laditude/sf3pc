"""Runtime switches = compile-time switches (P8, docs/PC_NATIVE.md section 19): the same runs on two programs, one
compiled with a set of switches on (m3/build.py --preset FILE) and the generic one (the runtime-switch transform) with
the same switches set at run time (sf3pc64 --opts FILE), and their game logic compared frame by frame.

    python -I tools/rt_parity.py OUT_DIR --compiled BUILD_A\\sf3pc64.exe --runtime BUILD_B\\sf3pc64.exe --opts FILE
                                 [--runs FILE.json] [--only NAME,...] [--jobs N]

The runs are tools/m2_runs.py's (a scripted run from power-on, or a story stretch through tools/p5_story.py), each
run once per program with its logic log (the ranges lockstep compares, and SGL's random state); the default list is
rt_parity_runs.json beside this file. Both programs run headless on the counted clock from the same seed, so the logic
of the two must be the same record for record: EQUAL, else the first difference (the frame, the address, both
values). OUT_DIR/summary.txt and summary.json; exit 0 when every run that ran is EQUAL.
"""
import os, sys, json, struct, argparse, subprocess
from concurrent.futures import ThreadPoolExecutor
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import m2_runs as M2

RUNS = os.path.join(HERE, 'rt_parity_runs.json')


def side(a, name, exe, extra, runs, jobs):
    """m2_runs over the runs for one program: OUT/<name>/<run>/pc_full.logic"""
    specs = []
    for s in runs:
        s = dict(s)
        if 'story' in s:
            s['story'] = list(s['story']) + ['--logic'] + [f'--pc-arg={x}' for x in extra]
        else:
            s['pc_args'] = list(s.get('pc_args', [])) + extra
        specs.append(s)
    f = os.path.join(a.out, f'runs_{name}.json')
    json.dump({'runs': specs}, open(f, 'w', encoding='utf-8'), indent=1)
    r = subprocess.run([sys.executable, '-I', os.path.join(HERE, 'm2_runs.py'), os.path.join(a.out, name), '--exe', exe,
                        '--runs', f, '--set', 'all', '--jobs', str(jobs)], capture_output=True, text=True)
    open(os.path.join(a.out, f'{name}_m2_runs.txt'), 'w', encoding='utf-8').write(r.stdout + r.stderr)
    return r.returncode


def compare(pa, pb):
    """the two logic logs: (equal, records compared, the first difference or None)"""
    ra, xa = M2.read_log(pa)
    rb, xb = M2.read_log(pb)
    if ra != rb: return False, 0, dict(what='other logic ranges')
    n = min(len(xa), len(xb))
    for i in range(n):
        if xa[i] == xb[i]: continue
        fa, ga, da = xa[i]
        fb, gb, db = xb[i]
        if (fa, ga) != (fb, gb) and da == db:
            return False, i, dict(what='the same state at another frame', frame_a=fa, frame_b=fb)
        off = next(k for k in range(len(da)) if da[k] != db[k])
        o = off
        for at, ln in ra:
            if o < ln: addr = at + o; break
            o -= ln
        return False, i, dict(what='the logic parts', frame=fa, game_frame=ga, address=f'0x{addr:08X}',
                              compiled=da[off], runtime=db[off])
    if len(xa) != len(xb):
        return False, n, dict(what='one log is longer', records_compiled=len(xa), records_runtime=len(xb))
    return True, n, None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('out')
    ap.add_argument('--compiled', required=True)
    ap.add_argument('--runtime', required=True)
    ap.add_argument('--opts', required=True, help='the switches: a preset file or an image\'s .sf3sync.json')
    ap.add_argument('--runs', default=RUNS)
    ap.add_argument('--only')
    ap.add_argument('--jobs', type=int, default=2)
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    runs = json.load(open(a.runs, encoding='utf-8'))['runs']
    if a.only: runs = [r for r in runs if r['name'] in a.only.split(',')]
    with ThreadPoolExecutor(2) as ex:
        fa = ex.submit(side, a, 'compiled', os.path.abspath(a.compiled), [], runs, a.jobs)
        fb = ex.submit(side, a, 'runtime', os.path.abspath(a.runtime), ['--opts', os.path.abspath(a.opts)], runs, a.jobs)
        fa.result(); fb.result()
    res, ok = [], True
    for r in runs:
        la = os.path.join(a.out, 'compiled', r['name'], 'pc_full.logic')
        lb = os.path.join(a.out, 'runtime', r['name'], 'pc_full.logic')
        ra = os.path.join(a.out, 'compiled', r['name'], 'result.json')
        rb = os.path.join(a.out, 'runtime', r['name'], 'result.json')
        e = dict(name=r['name'], what=r.get('what', ''))
        for k, p in (('compiled', ra), ('runtime', rb)):
            j = json.load(open(p)) if os.path.exists(p) else {}
            e[k] = dict(result=j.get('result'), faults=j.get('faults'), course=j.get('course'))
        if not (os.path.exists(la) and os.path.exists(lb)):
            e['verdict'] = 'NO LOG'; ok = False
        else:
            eq, n, first = compare(la, lb)
            e.update(verdict='EQUAL' if eq else 'DIFFERENT', records=n, first=first)
            ok &= eq
        res.append(e)
    json.dump(res, open(os.path.join(a.out, 'summary.json'), 'w'), indent=1)
    lines = [f'rt_parity: {os.path.basename(a.opts)}; compiled {a.compiled}; runtime {a.runtime}']
    for e in res:
        lines.append(f"{e['name']}: {e['verdict']}" + (f" ({e.get('records')} logic records)" if 'records' in e else '')
                     + (f"; first difference {e['first']}" if e.get('first') else '')
                     + f"; compiled {e['compiled']['result']}, runtime {e['runtime']['result']}")
    open(os.path.join(a.out, 'summary.txt'), 'w', encoding='utf-8').write('\n'.join(lines) + '\n')
    print('\n'.join(lines))
    sys.exit(0 if ok else 1)


if __name__ == '__main__':
    main()
