"""Diagnostic (superseded): the envelope clock's offset for a case, searched. Stage 2 found the rule (scsp_replay: the
state's GlobalCounter / 32 + 1, for every state), so the replay no longer reads meta "counter_delta"; this searches the
offset K (SCSP_COUNTER_K: the model's count = GlobalCounter / 32 + K) by the whole case's signal-to-error ratio, to
check a new state against the rule.

    python tools/scsp/fit_counter.py CASE_DIR [--bits 13]

Every K modulo 512, then the higher bits one at a time, each kept or flipped by which gives the higher ratio. Prints
the best K (1 when the rule holds); writes nothing.
"""
import os, sys, json, argparse, subprocess
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import scsp_case as K

EXE = os.path.join(K.WORK, 'sf3pc', 'scsp', 'build', 'scsp_replay.exe')


_ref = {}


def score(case, delta):
    import numpy as np
    env = dict(os.environ, SCSP_COUNTER_K=str(delta))
    subprocess.run([EXE, case], env=env, capture_output=True, check=True)
    if case not in _ref:
        meta, recs = K.read_case(case)
        start = recs[K.init_count(meta) - 1][0] + 1
        _ref[case] = (K.read_wav(os.path.join(case, 'beetle.wav'))[0].astype(np.int64), start)
    ref, start = _ref[case]
    mod = K.read_wav(os.path.join(case, 'model.wav'))[0].astype(np.int64)
    n = min(len(ref) - 1, len(mod))
    r, m = ref[1 + start:1 + n], mod[start:n]
    e = float(np.sum((r - m) ** 2)) or 1e-9
    return 10 * np.log10(float(np.sum(r ** 2)) / e)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('case'); ap.add_argument('--bits', type=int, default=13)
    a = ap.parse_args()
    best, d = max((score(a.case, x), x) for x in range(512))
    print(f'low 9 bits: K {d} score {best:.3f}', flush=True)
    for b in range(9, a.bits):
        sc = score(a.case, d | (1 << b))
        if sc > best: best, d = sc, d | (1 << b)
        print(f'bit {b}: K {d} score {best:.3f}', flush=True)
    print(a.case, 'K', d)


if __name__ == '__main__':
    main()
