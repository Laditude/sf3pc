"""The SCSP model's output against the reference's for a test case: alignment, then error per block and per note.

    python tools/scsp/compare.py CASE_DIR [--block 1024] [--notes N] [--quiet]

Both outputs come from the same register writes (scsp_case.py), so after one global shift (the reference's start-up:
our 68000 program's first tick, the chip's pipeline) they should agree sample for sample. Measures:
  - global: the shift, the samples equal, the largest difference, the signal-to-error ratio (SER, dB: reference
    energy over difference energy) over everything audible;
  - per block of --block samples with sound in the reference: SER, worst difference; the distribution;
  - per note (unit cases: notes.json; song cases: the model's key-ons, model_keys.csv): over the note's window,
    SER, the level difference (dB, model over reference RMS), and the note's own best shift (cross-correlation in
    +-32 samples: a timing difference rather than a waveform one).
Writes CASE_DIR/compare.json.
"""
import os, sys, json, argparse
import numpy as np
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import scsp_case as K

AUDIBLE = 64        # a block or note counts when the reference's peak reaches this (16-bit units)


def ser(ref, err):
    e = float(np.sum(err.astype(np.float64) ** 2))
    s = float(np.sum(ref.astype(np.float64) ** 2))
    if s == 0: return None
    return 99.0 if e == 0 else 10 * np.log10(s / e)


def best_shift(ref, mod, span):
    """the shift d (|d| <= span) that best lines mod up with ref: ref[n + d] ~ mod[n]"""
    best, bd = None, 0
    r, m = ref.astype(np.float64), mod.astype(np.float64)
    n = len(m) - 2 * span
    if n <= 0: return 0
    for d in range(-span, span + 1):
        a = r[span + d:span + d + n]; b = m[span:span + n]
        e = float(np.sum((a - b) ** 2))
        if best is None or e < best: best, bd = e, d
    return bd


def global_shift(ref, mod, span=400):
    """the shift by cross-correlation (FFT) of the mono sums, in +-span"""
    a = ref.sum(axis=1).astype(np.float64); b = mod.sum(axis=1).astype(np.float64)
    n = 1 << int(np.ceil(np.log2(len(a) + len(b))))
    c = np.fft.irfft(np.fft.rfft(a, n) * np.conj(np.fft.rfft(b, n)), n)
    lags = np.r_[np.arange(0, span + 1), np.arange(-span, 0)]
    vals = np.r_[c[:span + 1], c[-span:]]
    return int(lags[int(np.argmax(vals))])


def stats(v):
    v = [x for x in v if x is not None]
    if not v: return {}
    a = np.array(v)
    return {'n': len(v), 'min': round(float(a.min()), 2), 'p5': round(float(np.percentile(a, 5)), 2),
            'median': round(float(np.median(a)), 2), 'p95': round(float(np.percentile(a, 95)), 2),
            'max': round(float(a.max()), 2)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('case'); ap.add_argument('--block', type=int, default=1024)
    ap.add_argument('--notes', type=int, default=0, help='print the first N notes')
    ap.add_argument('--worst', type=int, default=8, help='print the N worst notes')
    ap.add_argument('--shift', type=int, default=1,
                    help='the reference behind the model by this many samples (1: our 68000 program writes during a '
                         'tick, the chip acts from the next sample; measured on sine notes)')
    ap.add_argument('--measure', action='store_true', help='measure the global shift by cross-correlation instead')
    ap.add_argument('--quiet', action='store_true')
    a = ap.parse_args()
    meta, recs = K.read_case(a.case)
    ref, _ = K.read_wav(os.path.join(a.case, 'beetle.wav'))
    mod, _ = K.read_wav(os.path.join(a.case, 'model.wav'))
    d = global_shift(ref, mod) if a.measure else a.shift
    # line them up: ref[n + d] against mod[n]
    if d >= 0: r, m = ref[d:], mod
    else: r, m = ref, mod[-d:]
    n = min(len(r), len(m), meta['length'] + 1024 - max(d, 0))
    r, m = r[:n].astype(np.int32), m[:n].astype(np.int32)
    err = r - m
    # before the set-up's writes are done the reference still plays the state's own sound: left out
    ninit = len(K.init_writes(bytes(0x1000)))
    start = recs[ninit - 1][0] + 1 + max(-d, 0) if len(recs) >= ninit else 0
    r, m, err = r.copy(), m.copy(), err.copy()
    r[:start] = 0; m[:start] = 0; err[:start] = 0
    loud = np.abs(r).max(axis=1) >= AUDIBLE
    out = {'case': os.path.basename(a.case), 'shift': d, 'samples': int(n),
           'equal': round(float(np.mean(np.all(err[start:] == 0, axis=1))), 4), 'start': int(start),
           'max_diff': int(np.abs(err).max()), 'ser_db': ser(r[loud], err[loud]),
           'ref_peak': int(np.abs(r).max()), 'model_peak': int(np.abs(m).max())}
    # blocks
    blocks = []
    for b0 in range(0, n - a.block + 1, a.block):
        rb, eb = r[b0:b0 + a.block], err[b0:b0 + a.block]
        if np.abs(rb).max() < AUDIBLE: continue
        blocks.append((b0, ser(rb, eb), int(np.abs(eb).max())))
    out['blocks'] = stats([b[1] for b in blocks])
    out['blocks_max_diff'] = stats([b[2] for b in blocks])
    # notes
    notes = []
    np_path = os.path.join(a.case, 'notes.json')
    if os.path.exists(np_path):
        for x in json.load(open(np_path)):
            notes.append((x['label'], x['on'], x['end']))
    else:
        keys = [tuple(map(int, l.split(','))) for l in open(os.path.join(a.case, 'model_keys.csv')).read().split()[1:]]
        ons = {}
        for t, s, on in keys:
            if on:
                ons.setdefault(s, []).append([t, None])
            elif s in ons and ons[s] and ons[s][-1][1] is None:
                ons[s][-1][1] = t
        for s, lst in ons.items():
            for i, (t0, t1) in enumerate(lst):
                nxt = lst[i + 1][0] if i + 1 < len(lst) else n
                end = min(nxt, (t1 if t1 is not None else nxt) + 4410)
                notes.append((f'slot {s} @{t0}', t0, end))
        notes.sort(key=lambda x: x[1])
    per = []
    for label, t0, t1 in notes:
        off = min(d, 0)                                   # model time t is index t + off
        t0, t1 = max(0, t0 + off), min(n, t1 + off)
        if t1 - t0 < 64: continue
        rn, mn, en = r[t0:t1], m[t0:t1], err[t0:t1]
        if np.abs(rn).max() < AUDIBLE: continue
        rr = float(np.sqrt(np.mean(rn.astype(np.float64) ** 2))); mm = float(np.sqrt(np.mean(mn.astype(np.float64) ** 2)))
        lvl = 20 * np.log10(mm / rr) if rr > 0 and mm > 0 else None
        w = min(t1 - t0, 4096)
        sh = best_shift(r[t0:t0 + w].sum(axis=1), m[t0:t0 + w].sum(axis=1), 32) if w > 128 else 0
        per.append({'note': label, 'start': t0, 'ser_db': ser(rn, en), 'level_db': None if lvl is None else round(lvl, 2),
                    'max_diff': int(np.abs(en).max()), 'shift': sh})
    out['notes'] = stats([p['ser_db'] for p in per])
    out['notes_level_db'] = stats([p['level_db'] for p in per])
    out['notes_shift'] = stats([p['shift'] for p in per])
    out['per_note'] = per
    out['per_block'] = [{'start': b[0], 'ser_db': None if b[1] is None else round(b[1], 2), 'max_diff': b[2]} for b in blocks]
    json.dump(out, open(os.path.join(a.case, 'compare.json'), 'w'), indent=1)
    if not a.quiet:
        print(f"{out['case']}: shift {d}, {out['equal'] * 100:.1f}% samples equal, max diff {out['max_diff']}, "
              f"SER {out['ser_db'] if out['ser_db'] is None else round(out['ser_db'], 2)} dB "
              f"(peaks ref {out['ref_peak']} model {out['model_peak']})")
        print('  blocks SER', out['blocks'])
        print('  notes  SER', out['notes'], 'level', out['notes_level_db'], 'shift', out['notes_shift'])
        for p in per[:a.notes]:
            print(f"    {p['note']:<28} SER {p['ser_db'] if p['ser_db'] is None else round(p['ser_db'], 1):>6} "
                  f"level {p['level_db']} max {p['max_diff']} shift {p['shift']}")
        if a.worst:
            print('  worst notes:')
            for p in sorted([p for p in per if p['ser_db'] is not None], key=lambda p: p['ser_db'])[:a.worst]:
                print(f"    {p['note']:<28} SER {round(p['ser_db'], 1):>6} level {p['level_db']} "
                      f"max {p['max_diff']} shift {p['shift']}")


if __name__ == '__main__':
    main()
