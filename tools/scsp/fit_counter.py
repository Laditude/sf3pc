"""The reference's envelope clock for a case: the model's sample counter at the case's start that lines the envelope's
steps up with the reference's (scsp.cpp: the steps follow one count; the reference's count at our 68000 program's
first tick is not the state's GlobalCounter plus a constant across states, so it is fitted per case).

    python tools/scsp/fit_counter.py CASE_DIR [--bits 13]

Every count modulo 512 (the envelope's clock parity and its periods up to 256 samples), then the higher bits one at
a time, each kept or flipped by which gives the higher signal-to-error ratio over the whole case (a quick measure:
compare.py's global one). Writes "counter_delta" into meta.json (scsp_replay adds it to "counter").
"""
import os, sys, json, argparse, subprocess
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import scsp_case as K

EXE = os.path.join(K.WORK, 'sf3pc', 'scsp', 'build', 'scsp_replay.exe')


_ref = {}


def score(case, delta):
    import numpy as np
    env = dict(os.environ, SCSP_COUNTER_DELTA=str(delta))
    subprocess.run([EXE, case], env=env, capture_output=True, check=True)
    if case not in _ref:
        meta, recs = K.read_case(case)
        start = recs[len(K.init_writes(bytes(0x1000))) - 1][0] + 1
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
    meta_p = os.path.join(a.case, 'meta.json')
    meta = json.load(open(meta_p))
    meta.pop('counter_delta', None)
    json.dump(meta, open(meta_p, 'w'), indent=1)
    best, d = max((score(a.case, x), x) for x in range(512))
    print(f'low 9 bits: delta {d} score {best:.3f}', flush=True)
    for b in range(9, a.bits):
        s = score(a.case, d | (1 << b))
        if s > best: best, d = s, d | (1 << b)
        print(f'bit {b}: delta {d} score {best:.3f}', flush=True)
    meta['counter_delta'] = d
    json.dump(meta, open(meta_p, 'w'), indent=1)
    subprocess.run([EXE, a.case], capture_output=True, check=True)
    print(a.case, 'counter_delta', d)


if __name__ == '__main__':
    main()
