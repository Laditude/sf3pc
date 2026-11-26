"""The PC's sound against Beetle's for the same boot (P3): signal-to-error after aligning, window by window.

    python tools/drv/audio_cmp.py REF.wav TEST.wav --segments S0-S1@HINT[,...] [--window 0.5] [--search 0.1]
                                  [--search-first 1.0] [--json OUT] [--label NAME]

(numpy: run it without -I where numpy is a user package.) REF (Beetle) is cut into windows of --window seconds over
each segment S0-S1 (seconds of REF). The runs drift apart in pieces (the PC's CD reads at once, so loading takes no
time; the films' pictures follow their sound), so each segment has its own expected offset HINT (TEST - REF, seconds):
its first window is placed within --search-first of it, each later one within --search of where the one before went,
at the lag of the largest normalised correlation, then to the sample with the least error (+-2). Per window: the offset
(TEST - REF, samples), the correlation, the signal-to-error ratio SER = 10 log10(sum ref^2 / sum (ref - test)^2) of
both channels' samples, the spectral SER (the same on the magnitudes of 2048-point Hann spectra 512 samples apart: blind
to phase and to timing within a spectrum, so it measures the sound rather than its sample alignment) and the level
difference. Overall: the energy-weighted SERs, the median and the 10th percentile of the windows'. Windows where REF is
below -60 dBFS are left out.
"""
import sys, json, wave, argparse
import numpy as np


def load(p):
    w = wave.open(p)
    if w.getnchannels() != 2 or w.getsampwidth() != 2: raise SystemExit(f'{p}: not 16-bit stereo')
    return np.frombuffer(w.readframes(w.getnframes()), dtype='<i2').reshape(-1, 2).astype(np.float64), w.getframerate()


def best_lag(a, b):
    """the lag k in [0, len(b) - len(a)] at which a matches b[k:k + len(a)] best (normalised correlation), and that
    correlation"""
    n = len(a) + len(b)
    m = 1 << (n - 1).bit_length()
    c = np.fft.irfft(np.fft.rfft(a[::-1], m) * np.fft.rfft(b, m), m)[len(a) - 1:len(b)]
    e = np.concatenate(([0.0], np.cumsum(b * b)))
    eb = e[len(a):len(a) + len(c)] - e[:len(c)]
    norm = c / np.sqrt((a * a).sum() * np.maximum(eb, 1e-9))
    k = int(np.argmax(norm))
    return k, float(norm[k])


def ser(ref, test):
    e = ((ref - test) ** 2).sum()
    s = (ref ** 2).sum()
    return 99.0 if e == 0 else 10 * np.log10(s / e) if s > 0 else 0.0


def mags(x, n=2048, hop=512):
    w = np.hanning(n)
    out = []
    for ch in range(x.shape[1]):
        fr = [np.abs(np.fft.rfft(x[i:i + n, ch] * w)) for i in range(0, len(x) - n + 1, hop)]
        out.append(np.array(fr))
    return np.array(out)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('ref'); ap.add_argument('test')
    ap.add_argument('--segments', required=True, help='S0-S1@HINT, comma separated (seconds)')
    ap.add_argument('--window', type=float, default=0.5)
    ap.add_argument('--search', type=float, default=0.1)
    ap.add_argument('--search-first', type=float, default=1.0)
    ap.add_argument('--json'); ap.add_argument('--label', default='')
    a = ap.parse_args()
    ref, rate = load(a.ref)
    test, rate2 = load(a.test)
    if rate != rate2: raise SystemExit('the sample rates differ')
    W = int(a.window * rate)
    rows = []
    segs = []
    for s in a.segments.split(','):
        span, hint = s.split('@')
        x, y = span.split('-')
        segs.append((float(x), float(y), float(hint)))
    for s0, s1, hint in segs:
        prev = None
        for r in range(int(s0 * rate), int(s1 * rate) - W + 1, W):
            rw = ref[r:r + W]
            level = 20 * np.log10(np.sqrt((rw ** 2).mean()) / 32768 + 1e-12)
            if level < -60:
                rows.append(dict(seg=s0, t=round(r / rate, 3), level=round(float(level), 1), silent=True)); continue
            centre, span = (int(hint * rate), int(a.search_first * rate)) if prev is None else (prev, int(a.search * rate))
            lo = max(0, r + centre - span)
            hi = min(len(test), r + centre + span + W)
            if hi - lo < W: break
            k, corr = best_lag(rw.sum(axis=1), test[lo:hi].sum(axis=1))
            off = lo + k - r
            best = (ser(rw, test[r + off:r + off + W]), off)
            for d in (-2, -1, 1, 2):
                if r + off + d < 0 or r + off + d + W > len(test): continue
                sv = ser(rw, test[r + off + d:r + off + d + W])
                if sv > best[0]: best = (sv, off + d)
            sv, off = best
            tw = test[r + off:r + off + W]
            mr, mt = mags(rw), mags(tw)
            gain = 20 * np.log10(np.sqrt((tw ** 2).mean() + 1e-9) / np.sqrt((rw ** 2).mean() + 1e-9))
            rows.append(dict(seg=s0, t=round(r / rate, 3), offset=int(off), corr=round(corr, 4), ser=round(float(sv), 2),
                             spec_ser=round(float(ser(mr, mt)), 2), level=round(float(level), 1),
                             gain_db=round(float(gain), 2), e_ref=float((rw ** 2).sum()),
                             e_err=float(((rw - tw) ** 2).sum()), m_ref=float((mr ** 2).sum()),
                             m_err=float(((mr - mt) ** 2).sum())))
            prev = off
    snd = [x for x in rows if not x.get('silent')]
    if not snd: raise SystemExit('no window with sound')
    sers = np.array([x['ser'] for x in snd])
    specs = np.array([x['spec_ser'] for x in snd])
    tot = 10 * np.log10(sum(x['e_ref'] for x in snd) / max(1e-9, sum(x['e_err'] for x in snd)))
    stot = 10 * np.log10(sum(x['m_ref'] for x in snd) / max(1e-9, sum(x['m_err'] for x in snd)))
    exact = sum(1 for x in snd if x['e_err'] == 0)
    res = dict(label=a.label, ref=a.ref, test=a.test, segments=segs, window_s=a.window, windows=len(snd),
               silent_windows=len(rows) - len(snd), identical_windows=exact,
               ser_db=round(float(min(tot, 99.0)), 2), ser_median=round(float(np.median(sers)), 2),
               ser_p10=round(float(np.percentile(sers, 10)), 2),
               spec_ser_db=round(float(min(stot, 99.0)), 2), spec_ser_median=round(float(np.median(specs)), 2),
               spec_ser_p10=round(float(np.percentile(specs, 10)), 2),
               gain_db_median=round(float(np.median([x['gain_db'] for x in snd])), 2),
               rows=[{k: v for k, v in x.items() if k not in ('e_ref', 'e_err', 'm_ref', 'm_err')} for x in rows])
    print(f'{a.label or a.test}: {len(snd)} windows of {a.window} s ({exact} identical): SER {res["ser_db"]} dB '
          f'(median {res["ser_median"]}, p10 {res["ser_p10"]}); spectral SER {res["spec_ser_db"]} dB (median '
          f'{res["spec_ser_median"]}, p10 {res["spec_ser_p10"]}); level difference median {res["gain_db_median"]} dB')
    if a.json: json.dump(res, open(a.json, 'w'), indent=1)


if __name__ == '__main__':
    main()
