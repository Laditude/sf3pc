"""Sums vdpreplay's VDP1 differences over a set of snapshots for several option sets, run in parallel (a calibration
aid: which drawing-model choice reproduces the emulator's framebuffers best).

    python tools/vdp1_sweep.py SNAPDIR "opts A" "opts B" ... [--only PREFIX,PREFIX] [--base "common opts"]
"""
import os, sys, glob, subprocess, argparse
from concurrent.futures import ThreadPoolExecutor
HERE = os.path.dirname(os.path.abspath(__file__))
EXE = os.environ.get('VDPREPLAY') or os.path.normpath(os.path.join(HERE, '..', '..', 'Work', 'sf3pc', 'vdp_ref', 'bin', 'vdpreplay.exe'))


def run(snap, opts):
    r = subprocess.run([EXE, snap, '--quiet', *opts], capture_output=True, text=True)
    return int(r.stdout.split(',')[5])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('snapdir'); ap.add_argument('variants', nargs='+')
    ap.add_argument('--only', default=''); ap.add_argument('--base', default='--pick-vram --pick-fb --pick-vram-split --pick-vram-cmd')
    a = ap.parse_args()
    snaps = sorted(glob.glob(os.path.join(a.snapdir, '*.vdps')))
    if a.only:
        pre = a.only.split(',')
        snaps = [s for s in snaps if any(os.path.basename(s).startswith(p) for p in pre)]
    with ThreadPoolExecutor(max_workers=os.cpu_count() or 4) as ex:
        for v in a.variants:
            opts = a.base.split() + v.split()
            tot = sum(ex.map(lambda s: run(s, opts), snaps))
            print(f'{tot:9d}  {v}')


if __name__ == '__main__':
    main()
