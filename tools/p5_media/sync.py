"""Picture and sound in step, PC against Beetle (P5 media): for a film between two marks of a media.py run (pc.* and
emu.*: hashes of the decoded picture, WAVs from 1ST's entry), the offset of the film's sound between the two runs (each
window of the film's sound placed on the other by correlation: the films' PCM sound is identical sample for sample, so
one offset holds while the stream plays) against the offset of each decoded picture (films.py's common pictures).
Equal sync means every picture's offset equals the sound's, within the frame grid and the decoder's own time.

    python tools/p5_media/sync.py OUTDIR START_MARK END_MARK [--window 1.0] [--hash-index K]      (numpy: no -I)
"""
import os, sys, json, wave, argparse
import numpy as np
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import media, films

PC_FPS = 26846588 / (263 * 1707)              # the counted clock's V-blank rate (sched.cpp)


def load(p):
    w = wave.open(p)
    return np.frombuffer(w.readframes(w.getnframes()), dtype='<i2').reshape(-1, 2).astype(np.float64).mean(axis=1), \
        w.getframerate()


def lag(a, b):
    n = len(a) + len(b)
    m = 1 << (n - 1).bit_length()
    c = np.fft.irfft(np.fft.rfft(a[::-1], m) * np.fft.rfft(b, m), m)[len(a) - 1:len(b)]
    e = np.concatenate(([0.0], np.cumsum(b * b)))
    eb = e[len(a):len(a) + len(c)] - e[:len(c)]
    norm = c / np.sqrt((a * a).sum() * np.maximum(eb, 1e-9))
    k = int(np.argmax(norm))
    return k, float(norm[k])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('outdir'); ap.add_argument('start'); ap.add_argument('end')
    ap.add_argument('--window', type=float, default=1.0)
    ap.add_argument('--hash-index', type=int, default=0)
    ap.add_argument('--display', type=int, help="the PC's hash index of VDP2 RAM (against Beetle's emu.fhash)")
    a = ap.parse_args()
    pc, sr = load(os.path.join(a.outdir, 'pc.wav'))
    emu, sr2 = load(os.path.join(a.outdir, 'emu.wav'))
    mp = media.marks(os.path.join(a.outdir, 'pc.log'))
    me = media.marks(os.path.join(a.outdir, 'emu.log'))
    emu_log = media.read_macro_log(os.path.join(a.outdir, 'emu.log'))
    emu_last = max(f for f, _ in emu_log)
    emu_spf = len(emu) / (emu_last + 1)                    # Beetle's samples a frame (its WAV runs from the entry)
    pc_spf = sr / PC_FPS
    s_p, e_p, s_e, e_e = mp[a.start], mp[a.end], me[a.start], me[a.end]
    # the sound: windows of the PC's film placed in Beetle's (search the whole film +- 2 s around the marks' offset)
    hint = s_e * emu_spf - s_p * pc_spf
    win = int(a.window * sr)
    offs = []
    t = int((s_p + 30) * pc_spf)
    while t + win < int((e_p - 30) * pc_spf):
        x = pc[t:t + win]
        if np.sqrt((x * x).mean()) > 30:
            lo = int(t + hint - 2 * sr)
            seg = emu[max(0, lo):lo + win + 4 * sr]
            k, c = lag(x, seg)
            if c > 0.99: offs.append((t, max(0, lo) + k - t, c))
        t += win * 5
    if not offs: raise SystemExit('no film sound found')
    d_audio = np.array([o for _, o, _ in offs])
    res = dict(sound=dict(windows=len(offs), offset_samples=dict(min=int(d_audio.min()), max=int(d_audio.max())),
                          correlation_min=round(min(c for _, _, c in offs), 6)))
    if d_audio.min() == d_audio.max():                     # one offset: the film's span compared sample for sample
        def raw(p):
            w = wave.open(p)
            return np.frombuffer(w.readframes(w.getnframes()), dtype='<i2').reshape(-1, 2)
        rp, re_ = raw(os.path.join(a.outdir, 'pc.wav')), raw(os.path.join(a.outdir, 'emu.wav'))
        o = int(d_audio[0])
        t0, t1 = offs[0][0], offs[-1][0] + win
        x, y = rp[t0:t1], re_[t0 + o:t1 + o]
        res['sound']['span_seconds'] = round((t1 - t0) / sr, 2)
        res['sound']['stereo_samples_differing'] = int((x != y).any(axis=1).sum()) if len(x) == len(y) else 'short'
    # the pictures (films.py's common decoded pictures): Beetle's frame minus the PC's, in samples, against the sound's
    seqs = {}
    for side, s, e in (('pc', s_p, e_p), ('emu', s_e, e_e)):
        seqs[side] = films.pictures(films.read_hash(os.path.join(a.outdir, side + '.hash'), a.hash_index), s, e)
    both = {c for _, c in seqs['pc']} & {c for _, c in seqs['emu']}
    first = {}
    for side in seqs:
        for fr, c in seqs[side]:
            if c in both: first.setdefault((side, c), fr)
    da = float(np.median(d_audio))
    diffs = []
    for c in both:
        dp = first[('emu', c)] * emu_spf - first[('pc', c)] * pc_spf
        diffs.append((dp - da) / pc_spf)                    # frames by which the picture is later on Beetle than its sound
    diffs = np.array(diffs)
    hist = {}
    for x in np.round(diffs).astype(int): hist[int(x)] = hist.get(int(x), 0) + 1
    res['pictures'] = dict(common=len(both), picture_minus_sound_frames=dict(
        median=round(float(np.median(diffs)), 2), min=round(float(diffs.min()), 2), max=round(float(diffs.max()), 2)),
        histogram=dict(sorted(hist.items())))
    res['samples_a_frame'] = dict(pc=round(pc_spf, 3), emu=round(emu_spf, 3))
    # what the display showed: the PC's VDP2 RAM (--hash index a.display on the PC's side) and Beetle's output picture
    # (emu.fhash): the frames each new picture first shows, paired in order (the decoded pictures are the same and in
    # the same order: above), against the sound's offset
    if a.display is not None and os.path.exists(os.path.join(a.outdir, 'emu.fhash')):
        pcd = [fr for fr, _ in films.pictures(films.read_hash(os.path.join(a.outdir, 'pc.hash'), a.display),
                                              s_p, e_p)]
        emd = [fr for fr, _ in films.pictures([(int(x.split()[0]), x.split()[1]) for x in
                                               open(os.path.join(a.outdir, 'emu.fhash'))], s_e, e_e)]
        # each of Beetle's picture changes put on the PC's timeline by the sound's offset, and the PC's nearest change
        # (in frames): equal sync puts every one within a frame (the two frame grids are not aligned to the sound)
        pca = np.array(pcd, dtype=np.float64)
        dd = []
        for e in emd:
            p = (e * emu_spf - da) / pc_spf
            k = int(np.argmin(np.abs(pca - p)))
            dd.append(pca[k] - p)
        dd = np.array(dd)
        hist = {}
        for x in np.round(dd).astype(int):
            k = int(x) if abs(x) <= 5 else 'other'
            hist[k] = hist.get(k, 0) + 1
        res['display'] = dict(changes=dict(pc=len(pcd), emu=len(emd)),
                              pc_minus_beetle_frames=dict(median=round(float(np.median(dd)), 2),
                                                          within_1=int((np.abs(dd) <= 1.0).sum()), of=len(dd),
                                                          min=round(float(dd.min()), 2), max=round(float(dd.max()), 2)),
                              histogram=hist)
    print(json.dumps(res))


if __name__ == '__main__':
    main()
