"""The PC's sound against Beetle's per octave band over stretches (P3 / image sound): the method of the SCSP stage-3
check (a window's power in the octave bands 50 Hz-20 kHz, in dB, PC against Beetle), for sequenced music and effects,
where the two runs' notes drift a little in time (timer A's rate, the key-on spacing: accepted) so the waveforms are not
compared, only the sound's spectrum.

    python tools/drv/audio_bands.py REF.wav TEST.wav --segments S0-S1@HINT[,...] [--window 2.0] [--search 0.3] [--json OUT]

(numpy: run it without -I where numpy is a user package.) REF is Beetle's WAV, TEST the PC's; each segment S0-S1 is in
seconds of REF, HINT the expected offset (TEST - REF, seconds; tools/drv/audio_cmp.py finds it). Per segment the TEST
stretch is placed at the offset of the best normalised correlation of the 100 ms RMS envelopes (within --search of HINT);
the whole stretch and each --window long piece of it then give per band the difference TEST - REF in dB (bands more than
50 dB under the segment's loudest are left out), the level difference, and the correlation of the envelopes. Printed:
per segment the whole-stretch bands, then the median and the worst of the windows' band differences.
"""
import sys, json, wave, argparse
import numpy as np

EDGES = [50, 100, 200, 400, 800, 1600, 3200, 6400, 12800, 20000]
RATE = 44100


def load(p):
    w = wave.open(p)
    if w.getnchannels() != 2 or w.getsampwidth() != 2: raise SystemExit(f'{p}: not 16-bit stereo')
    return np.frombuffer(w.readframes(w.getnframes()), dtype='<i2').reshape(-1, 2).astype(np.float64)


def env(x, hop=4410):
    m = x.mean(axis=1)
    n = len(m) // hop
    return np.sqrt((m[:n * hop].reshape(n, hop) ** 2).mean(axis=1))


def bands(x, n=2048, hop=512):
    if len(x) < n: x = np.pad(x, ((0, n - len(x)), (0, 0)))
    win = np.hanning(n)
    p = np.zeros(n // 2 + 1)
    for i in range(0, len(x) - n + 1, hop):
        for ch in range(2): p += np.abs(np.fft.rfft(x[i:i + n, ch] * win)) ** 2
    f = np.fft.rfftfreq(n, 1 / RATE)
    return np.array([p[(f >= lo) & (f < hi)].sum() for lo, hi in zip(EDGES[:-1], EDGES[1:])])


def db(a): return 10 * np.log10(np.maximum(a, 1e-9))


def place(ref, t):
    """samples into t (a longer stretch of TEST) where REF lies, at the best correlation of the 100 ms envelopes"""
    a, b = env(ref), env(t)
    best = (-2, 0)
    for lag in range(0, len(b) - len(a) + 1):
        x, y = a, b[lag:lag + len(a)]
        c = float(np.corrcoef(x, y)[0, 1]) if x.std() > 0 and y.std() > 0 else 0
        if c > best[0]: best = (c, lag)
    return best[1] * 4410, best[0]


def refine(r, test, start, search, hop=882):
    """one window: samples where r lies in test, within search seconds of start (20 ms envelopes), and the correlation"""
    a = env(r, hop)
    lo = max(0, start - int(search * RATE))
    t = test[lo:start + len(r) + int(search * RATE)]
    b = env(t, hop)
    best = (-2, 0)
    for lag in range(0, len(b) - len(a) + 1):
        y = b[lag:lag + len(a)]
        c = float(np.corrcoef(a, y)[0, 1]) if a.std() > 0 and y.std() > 0 else 0
        if c > best[0]: best = (c, lag)
    return lo + best[1] * hop, best[0]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('ref'); ap.add_argument('test')
    ap.add_argument('--segments', required=True)
    ap.add_argument('--window', type=float, default=2.0)
    ap.add_argument('--search', type=float, default=0.3)
    ap.add_argument('--refine', type=float, default=0, help='re-place each window within this many seconds of the '
                    'segment offset (20 ms envelopes); windows whose correlation is under --min-corr are left out')
    ap.add_argument('--min-corr', type=float, default=0.9)
    ap.add_argument('--json')
    a = ap.parse_args()
    ref, test = load(a.ref), load(a.test)
    out = []
    for seg in a.segments.split(','):
        rng, _, hint = seg.partition('@')
        s0, _, s1 = rng.partition('-')
        s0, s1, hint = float(s0), float(s1), float(hint or 0)
        r = ref[int(s0 * RATE):int(s1 * RATE)]
        lo = max(0, int((s0 + hint - a.search) * RATE))
        t = test[lo:int((s1 + hint + a.search) * RATE)]
        off, corr = place(r, t)
        start = lo + off
        tt = test[start:start + len(r)]
        n = min(len(r), len(tt))
        r, tt = r[:n], tt[:n]
        pw = []
        rb, tb = bands(r), bands(tt)
        top = db(rb).max()
        keep = db(rb) > top - 50
        whole = np.where(keep, db(tb) - db(rb), np.nan)
        lvl = 10 * np.log10(max((tt ** 2).sum(), 1e-9) / max((r ** 2).sum(), 1e-9))
        wins, wc, left = [], [], 0
        w = int(a.window * RATE)
        for i in range(0, n - w + 1, w):
            rw, tw = r[i:i + w], tt[i:i + w]
            if a.refine:
                at, c = refine(rw, test, start + i, a.refine)
                if c < a.min_corr: left += 1; continue
                tw = test[at:at + w]; wc.append(c)
            x, y = bands(rw), bands(tw)
            k = db(x) > db(x).max() - 40
            if db(x).max() < 20: continue
            wins.append(np.where(k, db(y) - db(x), np.nan))
            if a.refine: pw.append((x, y))
        if a.refine and pw:                                  # the accepted windows together
            sx, sy = sum(p[0] for p in pw), sum(p[1] for p in pw)
            whole = np.where(db(sx) > db(sx).max() - 50, db(sy) - db(sx), np.nan)
            lvl = float(10 * np.log10(sy.sum() / sx.sum()))
        wins = np.array(wins) if wins else np.zeros((0, len(EDGES) - 1))
        med = np.nanmedian(wins, axis=0) if len(wins) else np.full(len(EDGES) - 1, np.nan)
        worst = np.nanmax(np.abs(wins), axis=0) if len(wins) else np.full(len(EDGES) - 1, np.nan)
        res = dict(segment=seg, offset_s=start / RATE - s0, env_corr=corr, level_db=float(lvl),
                   bands_db=[None if np.isnan(v) else round(float(v), 2) for v in whole],
                   win_median_db=[None if np.isnan(v) else round(float(v), 2) for v in med],
                   win_worst_db=[None if np.isnan(v) else round(float(v), 2) for v in worst], windows=len(wins), left_out=left, window_corr_median=float(np.median(wc)) if wc else None)
        out.append(res)
        print(f'{seg}: offset {res["offset_s"]:+.3f} s, envelope correlation {corr:.3f}, level {lvl:+.2f} dB, {len(wins)} windows' + (f' ({left} left out under correlation {a.min_corr}; their median {np.median(wc):.4f})' if a.refine and wc else ''))
        print('  band (Hz)      ' + ' '.join(f'{lo:>7}' for lo in EDGES[:-1]))
        for nm, v in (('whole  dB', res['bands_db']), ('median  dB', res['win_median_db']), ('worst   dB', res['win_worst_db'])):
            print(f'  {nm:<14}' + ' '.join(f'{"-" if x is None else format(x, "+.2f"):>7}' for x in v))
    if a.json: json.dump(out, open(a.json, 'w'), indent=1)


if __name__ == '__main__':
    main()
