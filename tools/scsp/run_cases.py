"""Every case (or the named ones) replayed through the model and compared with its reference, then one summary table:
the regression run after a model change.

    python tools/scsp/run_cases.py [NAME_PREFIX ...] [--jobs 6] [--out summary.md]

Cases: scsp_case.CASES (SCSP_CASES), the model: scsp_case.BUILD's scsp_replay.exe (SCSP_BUILD). A case needs its
beetle.wav (beetle_ref.py). The table is summary.py's.
"""
import os, sys, argparse, subprocess
from concurrent.futures import ThreadPoolExecutor
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import scsp_case as K


def run(d):
    exe = os.path.join(K.BUILD, 'scsp_replay.exe')
    r = subprocess.run([exe, d], capture_output=True, text=True)
    if r.returncode: return d, 'replay failed: ' + r.stderr
    r = subprocess.run([sys.executable, os.path.join(HERE, 'compare.py'), d, '--quiet'], capture_output=True, text=True)
    if r.returncode: return d, 'compare failed: ' + r.stderr
    return d, None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('names', nargs='*'); ap.add_argument('--jobs', type=int, default=6)
    ap.add_argument('--out')
    a = ap.parse_args()
    ds = []
    for n in sorted(os.listdir(K.CASES)):
        d = os.path.join(K.CASES, n)
        if not os.path.exists(os.path.join(d, 'beetle.wav')): continue
        if a.names and not any(n.startswith(p) for p in a.names): continue
        ds.append(d)
    with ThreadPoolExecutor(a.jobs) as ex:
        for d, err in ex.map(run, ds):
            if err: print(os.path.basename(d), err)
    r = subprocess.run([sys.executable, '-I', os.path.join(HERE, 'summary.py'), *ds], capture_output=True, text=True)
    sys.stdout.write(r.stdout)
    if a.out: open(a.out, 'w').write(r.stdout)


if __name__ == '__main__':
    main()
