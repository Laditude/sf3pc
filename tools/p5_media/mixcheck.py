"""The mixer's groups, checked on the PC's own WAVs (P5 media; the Films group and the squared sliders, DECISIONS.md
round 2): per segment, each run's level against the run at 100 % ("identical" when every sample is the same).

    python tools/p5_media/mixcheck.py BASE.wav NAME=RUN.wav... --segments LABEL:S0-S1,...     (seconds; numpy: no -I)
"""
import sys, wave, json, argparse
import numpy as np


def load(p):
    w = wave.open(p)
    return np.frombuffer(w.readframes(w.getnframes()), dtype='<i2').reshape(-1, 2).astype(np.float64)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('base'); ap.add_argument('runs', nargs='+')
    ap.add_argument('--segments', required=True)
    a = ap.parse_args()
    base = load(a.base)
    segs = []
    for s in a.segments.split(','):
        lab, _, r = s.partition(':')
        t0, t1 = (float(x) for x in r.split('-'))
        segs.append((lab, int(t0 * 44100), int(t1 * 44100)))
    out = {}
    for spec in a.runs:
        name, _, path = spec.partition('=')
        x = load(path)
        row = {}
        for lab, i0, i1 in segs:
            b, y = base[i0:i1], x[i0:i1]
            if len(y) < len(b): row[lab] = 'short'; continue
            if np.array_equal(b, y): row[lab] = 'identical'; continue
            eb, ey = (b * b).sum(), (y * y).sum()
            row[lab] = 'silent' if ey == 0 else round(10 * np.log10(ey / eb), 2)
        out[name] = row
    print(json.dumps(out, indent=1))


if __name__ == '__main__':
    main()
