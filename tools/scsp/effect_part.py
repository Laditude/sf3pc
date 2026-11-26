"""The effect path's share of a song case: the same case recorded dry (EFSDL masked, bench_record.py) and with the
effect path on (--dsp) has the same register timeline apart from the effect returns, so their difference is what the
effect returns add; this measures it on the reference and on the model, and the model's error on it.

    python tools/scsp/effect_part.py DRY_CASE DSP_CASE
"""
import os, sys, json
import numpy as np
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import scsp_case as K


def ser(ref, err):
    s, e = float(np.sum(ref.astype(np.float64) ** 2)), float(np.sum(err.astype(np.float64) ** 2))
    return None if s == 0 else (99.0 if e == 0 else 10 * np.log10(s / e))


def main():
    dry, wet = sys.argv[1], sys.argv[2]
    rd, md = K.read_wav(os.path.join(dry, 'beetle.wav'))[0], K.read_wav(os.path.join(dry, 'model.wav'))[0]
    rw, mw = K.read_wav(os.path.join(wet, 'beetle.wav'))[0], K.read_wav(os.path.join(wet, 'model.wav'))[0]
    meta, recs = K.read_case(wet)
    start = recs[K.init_count(meta) - 1][0] + 1
    n = min(len(rd), len(rw), len(md) + 1, len(mw) + 1) - 1
    ref_e = rw[1 + start:1 + n].astype(np.int64) - rd[1 + start:1 + n].astype(np.int64)
    mod_e = mw[start:n].astype(np.int64) - md[start:n].astype(np.int64)
    ee, ew = float(np.sum(ref_e.astype(np.float64) ** 2)), float(np.sum(rw[1 + start:1 + n].astype(np.float64) ** 2))
    out = {'effect_level_db': 10 * np.log10(ee / ew) if ee else None,
           'effect_ser_db': ser(ref_e, ref_e - mod_e), 'wet_ser_db': ser(rw[1 + start:1 + n], rw[1 + start:1 + n].astype(np.int64) - mw[start:n]),
           'dry_ser_db': ser(rd[1 + start:1 + n], rd[1 + start:1 + n].astype(np.int64) - md[start:n])}
    print(os.path.basename(wet), {k: None if v is None else round(float(v), 2) for k, v in out.items()})


if __name__ == '__main__':
    main()
