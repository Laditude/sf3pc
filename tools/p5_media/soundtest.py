"""The game's own sound test, PC against Beetle (P5 media: voices and effect sounds in play).

S3's options window opens the sound test below its last item once the file list has found a completed save
(0x060214D1, X032; X018 export 2 `x018_sound_test`): rows music, jingle, S.E. (C plays effect 0x200 + n; A sends
0xFB-0xFD, which stops the effect slots) and voice (A or C plays VOICE.DAT's clip VOICES[n] through X039, the same
stream path as the combat voices); Right / Left step a row's number by 1, R / L by 10; X sends 0xF0 (the music fades).
The player's Ch7 image holds a completed save (SFORCE33_13) beside the newest one (SFORCE33_05, Guarder Indoors), which
Continue loads.

    python -I tools/p5_media/soundtest.py macro OUT.txt [--effects all|N,N-M,...] [--voices N,...]
    python tools/p5_media/soundtest.py compare OUTDIR [--json OUT]               (numpy: no -I)

compare: each effect's window (from its mark, --fx-frames long) placed on Beetle's by correlation, octave bands
50 Hz-20 kHz and the 23 ms envelope (as the SCSP stage 3 check); each voice clip's window placed by correlation and
compared sample for sample (the stream path: equal or not).
"""
import os, sys, json, wave, argparse
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import media

VOICES_DEFAULT = [0, 6, 55, 76, 100, 200, 300, 400, 505, 506, 546]     # VOICE.DAT: first, the two 22,254 Hz ones,
                                                                      # the shortest, spread, the two longest, last
FX_FRAMES = 150
BOOT = """# boot, skip the opening, the title, Continue (the newest record), the field
until 06024600 1 == 2 3000
wait 120
press START 8 8
until 06024600 1 == 0 3000
wait 300
press START 8 8
until 06030C60 4 == 00010001 3000
tapuntil A 150 06030C60 2 == 0077 6000
tapuntil A 150 06023AD0 4 != 0 3000
mark field
wait 200
press B 4 30
# the options (Start), Down to below the last item: the sound test
press START 8 8
wait 60
""" + 'press DOWN 4 4\n' * 11 + """wait 30
mark sound_test
dump sound_test
press X 4 4
wait 240
"""


def steps_to(cur, target):
    out = []
    d = target - cur
    while d >= 10: out.append('press R 4 4'); d -= 10
    while d <= -10: out.append('press L 4 4'); d += 10
    while d > 0: out.append('press RIGHT 4 4'); d -= 1
    while d < 0: out.append('press LEFT 4 4'); d += 1
    return out


def parse_list(spec, top):
    if spec == 'all': return list(range(top + 1))
    out = []
    for x in filter(None, spec.split(',')):
        a, _, b = x.partition('-')
        out += list(range(int(a), int(b or a) + 1))
    return out


def cmd_macro(a):
    ln = [BOOT]
    fx = parse_list(a.effects, 0x95) if a.effects else []
    vo = parse_list(a.voices, 0x222) if a.voices else []
    ln.append('press DOWN 4 4\npress DOWN 4 4')                      # music -> jingle -> S.E.
    cur = 0
    for k in fx:
        ln += steps_to(cur, k); cur = k
        ln += [f'press C 4 4', f'mark fx_{k}', f'wait {FX_FRAMES - 8}', 'press A 4 16']
    ln.append('press DOWN 4 4\nwait 30\nmark voice_row')              # S.E. -> voice
    cur = 0
    for k in vo:
        ln += steps_to(cur, k); cur = k
        ln += ['press A 4 4', f'mark voice_{k}', 'until 06024600 1 != 0 300', 'until 06024600 1 == 0 1800',
               f'mark voice_{k}_end', 'wait 40']
    ln.append('wait 60\nend')
    open(a.out, 'w', newline='\n').write('\n'.join(ln) + '\n')
    print(f'{a.out}: {len(fx)} effects, {len(vo)} voice clips')


# ---- compare --------------------------------------------------------------------------------------------------------

EDGES = [50, 100, 200, 400, 800, 1600, 3200, 6400, 12800, 20000]


def cmd_compare(a):
    import numpy as np

    def load(p):
        w = wave.open(p)
        return np.frombuffer(w.readframes(w.getnframes()), dtype='<i2').reshape(-1, 2).astype(np.float64)

    def bands(x, rate=44100, n=2048, hop=512):
        if len(x) < n: x = np.pad(x, ((0, n - len(x)), (0, 0)))
        win = np.hanning(n)
        p = np.zeros(n // 2 + 1)
        for i in range(0, len(x) - n + 1, hop):
            for ch in range(2): p += np.abs(np.fft.rfft(x[i:i + n, ch] * win)) ** 2
        f = np.fft.rfftfreq(n, 1 / rate)
        return np.array([p[(f >= lo) & (f < hi)].sum() for lo, hi in zip(EDGES[:-1], EDGES[1:])])

    def place(x, y, at, search):
        """the lag of x (mono sum) in y around `at` (+- search samples): (index in y, correlation)"""
        xm = x.mean(axis=1)
        lo = max(0, at - search)
        ym = y[lo:at + search + len(x)].mean(axis=1)
        n = len(xm) + len(ym); m = 1 << (n - 1).bit_length()
        c = np.fft.irfft(np.fft.rfft(xm[::-1], m) * np.fft.rfft(ym, m), m)[len(xm) - 1:len(ym)]
        e = np.concatenate(([0.0], np.cumsum(ym * ym)))
        eb = e[len(xm):len(xm) + len(c)] - e[:len(c)]
        norm = c / np.sqrt(max((xm * xm).sum(), 1e-9) * np.maximum(eb, 1e-9))
        k = int(np.argmax(norm))
        return lo + k, float(norm[k])

    pc, emu = load(os.path.join(a.outdir, 'pc.wav')), load(os.path.join(a.outdir, 'emu.wav'))
    mp = media.marks(os.path.join(a.outdir, 'pc.log'))
    me = media.marks(os.path.join(a.outdir, 'emu.log'))
    emu_last = max(f for f, _ in media.read_macro_log(os.path.join(a.outdir, 'emu.log')))
    pc_spf, emu_spf = 44100 / (26846588 / (263 * 1707)), len(emu) / (emu_last + 1)
    res = dict(effects=[], voices=[])
    tot_p, tot_e = np.zeros(9), np.zeros(9)
    for name in sorted((k for k in mp if k.startswith('fx_')), key=lambda s: int(s[3:])):
        if name not in me: continue
        p0 = int(mp[name] * pc_spf); n = int(FX_FRAMES * pc_spf)
        x = pc[p0:p0 + n]
        if np.sqrt((x * x).mean()) < 4:
            res['effects'].append(dict(effect=0x200 + int(name[3:]), silent=True)); continue
        e0, c = place(x, emu, int(me[name] * emu_spf), 4410)
        y = emu[e0:e0 + n]
        bp, be = bands(x), bands(y)
        tot_p += bp; tot_e += be
        share = be / max(be.sum(), 1e-9)
        dev = [10 * np.log10(q / r) if r > 0 and q > 0 else 0.0 for r, q in zip(be, bp)]
        worst = max(((abs(v), v, EDGES[i]) for i, v in enumerate(dev) if share[i] > 0.05), default=(0, 0, 0))
        er = [np.sqrt(np.mean(y[j:j + 1024] ** 2)) for j in range(0, n - 1024, 1024)]
        ep = [np.sqrt(np.mean(x[j:j + 1024] ** 2)) for j in range(0, n - 1024, 1024)]
        ed = [20 * np.log10(q / r) for r, q in zip(er, ep) if r > 30 and q > 0]
        res['effects'].append(dict(effect=0x200 + int(name[3:]), corr=round(c, 3), worst_band_db=round(worst[1], 2),
                                   worst_band_hz=worst[2], level_db=round(10 * np.log10(bp.sum() / be.sum()), 2),
                                   envelope_worst_db=round(max((abs(v) for v in ed), default=0), 2)))
    if res['effects']:
        fx = [r for r in res['effects'] if not r.get('silent')]
        res['effects_summary'] = dict(
            compared=len(fx), silent=len(res['effects']) - len(fx),
            all_bands_pc_minus_beetle_db=[round(10 * np.log10(q / r), 2) for r, q in zip(tot_e, tot_p)],
            band_share_pct=[round(100 * r / tot_e.sum(), 1) for r in tot_e],
            over_0_5_db=sum(1 for r in fx if abs(r['worst_band_db']) > 0.5),
            over_1_db=sum(1 for r in fx if abs(r['worst_band_db']) > 1.0),
            worst=sorted(fx, key=lambda r: -abs(r['worst_band_db']))[:8])
    for name in sorted((k for k in mp if k.startswith('voice_') and not k.endswith('_end') and k != 'voice_row'),
                       key=lambda s: int(s[6:])):
        if name not in me or name + '_end' not in mp: continue
        p0 = int(mp[name] * pc_spf); p1 = int(mp[name + '_end'] * pc_spf)
        x = pc[p0:p1]
        e0, c = place(x, emu, int(me[name] * emu_spf), 22050)
        y = emu[e0:e0 + len(x)]
        diff = int((x != y).any(axis=1).sum())
        loud = int((np.abs(x).max(axis=1) > 0).sum())
        err = ((x - y) ** 2).sum()
        ser = 99.0 if err == 0 else 10 * np.log10((y * y).sum() / err)
        res['voices'].append(dict(clip=int(name[6:]), seconds=round(len(x) / 44100, 2), corr=round(c, 6),
                                  samples_differing=diff, nonzero_samples=loud, ser_db=round(ser, 1),
                                  pc_minus_beetle_frames=round((e0 / emu_spf) - me[name] - ((p0 / pc_spf) - mp[name]), 2)))
    out = json.dumps(res, indent=1)
    if a.json: open(a.json, 'w').write(out)
    print(json.dumps(dict(effects_summary=res.get('effects_summary'), voices=res['voices'])))


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest='cmd', required=True)
    m = sub.add_parser('macro'); m.add_argument('out')
    m.add_argument('--effects', default=''); m.add_argument('--voices', default=','.join(map(str, VOICES_DEFAULT)))
    c = sub.add_parser('compare'); c.add_argument('outdir'); c.add_argument('--json')
    a = ap.parse_args()
    (cmd_macro if a.cmd == 'macro' else cmd_compare)(a)


if __name__ == '__main__':
    main()
