"""Voices in play (P5 media): which VOICE.DAT / VOICEEG.DAT clips a run's voice-only WAV holds (the PC run with
--vol music=0,sfx=0,films=0: only the Voice group sounds), each found by correlating the WAV against the clips' own
samples read from the player's disc (never written anywhere). A clip found whole, at a correlation near 1, is the
clip as the disc holds it, played through the stream path the sound test compares with Beetle sample for sample.

    python tools/p5_media/voices.py identify RUN.wav [--file VOICE.DAT|VOICEEG.DAT] [--from S] [--to S]   (numpy)
    python tools/p5_media/voices.py search RUN.wav [--file ...] [--from S] [--to S]   (each clip's best place)
"""
import os, sys, json, wave, struct, argparse
import numpy as np
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import media
sys.path.insert(0, os.path.join(media.ROOT, 'tools', 'disc'))
TRACK1 = os.path.join(media.PROJECT, 'SF3Sync', 'Shining Force III - Scenario 3 - Hyouheki no Jashinguu (Japan) (Track 1).bin')


def clips(name):
    """[(sector, rate, samples as float)] of every clip of the file (a 2048-byte header: u32 samples, u32 channels,
    u32 bits, the rate as an 80-bit float; then 8-bit signed mono samples from the next sector)"""
    from iso import Iso
    iso = Iso(TRACK1)
    e = {x['name']: x for x in iso.walk()}[name]
    data = iso.read(e['lba'], e['size'])
    out, s = [], 0
    while s * 2048 + 16 <= len(data):
        n, ch, bits = struct.unpack_from('>III', data, s * 2048)
        exp, mant = struct.unpack_from('>HH', data, s * 2048 + 12)
        rate = mant * 2.0 ** (exp - 16383 - 15) if exp else 0
        if ch == 1 and bits == 8 and 8000 < rate < 48000 and 0 < n < 10_000_000:
            pcm = np.frombuffer(data[(s + 1) * 2048:(s + 1) * 2048 + n], dtype=np.int8).astype(np.float64)
            out.append((s, round(rate), pcm))
            s += 1 + (n + 2047) // 2048
        else:
            s += 1
    return out


def ncc(a, b):
    """normalised correlation of a over b at every lag: (best lag, value)"""
    n = len(a) + len(b); m = 1 << (n - 1).bit_length()
    c = np.fft.irfft(np.fft.rfft(a[::-1], m) * np.fft.rfft(b, m), m)[len(a) - 1:len(b)]
    e = np.concatenate(([0.0], np.cumsum(b * b)))
    eb = e[len(a):len(a) + len(c)] - e[:len(c)]
    v = c / np.sqrt((a * a).sum() * np.maximum(eb, 1e-9))
    k = int(np.argmax(v))
    return k, float(v[k])


def search(a):
    """every clip of the file looked for in the whole window (its first 0.18 s): where it fits best, how well (a run
    with other sound mixed in: Beetle's full mix)"""
    w = wave.open(a.wav)
    w.setpos(int(a.t0 * 44100))
    x = np.frombuffer(w.readframes(int(min(a.t1 - a.t0, 3600) * 44100)), dtype='<i2').reshape(-1, 2).astype(np.float64)
    x = x.sum(axis=1)
    out = []
    for sec, rate, pcm in clips(a.file):
        hd = np.repeat(pcm, 2)[:8000] if rate == 22050 else np.interp(np.arange(0, len(pcm), rate / 44100),
                                                                      np.arange(len(pcm)), pcm)[:8000]
        k, v = ncc(hd, x)
        out.append(dict(sector=sec, at_s=round(a.t0 + k / 44100, 2), corr=round(v, 4)))
    print(json.dumps(dict(file=a.file, clips=out), indent=1))


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest='cmd', required=True)
    for n in ('identify', 'search'):
        p = sub.add_parser(n); p.add_argument('wav')
        p.add_argument('--file', default='VOICE.DAT'); p.add_argument('--from', dest='t0', type=float, default=0)
        p.add_argument('--to', dest='t1', type=float, default=1e9)
    a = ap.parse_args()
    if a.cmd == 'search': return search(a)
    w = wave.open(a.wav)
    x = np.frombuffer(w.readframes(w.getnframes()), dtype='<i2').reshape(-1, 2).astype(np.float64).sum(axis=1)
    x = x[int(a.t0 * 44100):int(min(a.t1 * 44100, len(x)))]
    lib = clips(a.file)
    # the voice's stretches: 23 ms windows above the floor, joined across gaps under 0.2 s
    rms = np.sqrt(np.array([np.mean(x[i:i + 1024] ** 2) for i in range(0, len(x) - 1024, 1024)]) + 1e-9)
    on = rms > 20
    segs, i = [], 0
    while i < len(on):
        if on[i]:
            j = i
            while j < len(on) and (on[j] or (j + 8 < len(on) and on[j:j + 8].any())): j += 1
            if j - i >= 8: segs.append((i * 1024, j * 1024))
            i = j
        i += 1
    # each clip's first 0.18 s at the chip's 44.1 kHz (each 22,050 Hz sample twice; another rate by interpolation)
    heads = []
    for sec, rate, pcm in lib:
        up = np.repeat(pcm, 2) if rate == 22050 else np.interp(np.arange(0, len(pcm), rate / 44100), np.arange(len(pcm)), pcm)
        heads.append((sec, rate, len(pcm), up[:8000]))
    found = []
    for s0, s1 in segs:
        y = x[max(0, s0 - 4410):s0 + 13230]                  # around the stretch's start
        best = None
        for sec, rate, n, hd in heads:
            if len(hd) < 8000 or len(y) <= len(hd): continue
            k, v = ncc(hd, y)
            if best is None or v > best[1]: best = (sec, v, k, rate, n)
        found.append(dict(at_s=round(a.t0 + (max(0, s0 - 4410) + best[2]) / 44100, 2),
                          seconds=round((s1 - s0) / 44100, 2), sector=best[0], corr=round(best[1], 4), rate=best[3],
                          clip_seconds=round(best[4] / best[3], 2)))
    print(json.dumps(dict(file=a.file, clips_in_file=len(lib), stretches=len(segs), found=found,
                          matched=sum(1 for f in found if f['corr'] > 0.98)), indent=1))


if __name__ == '__main__':
    main()
