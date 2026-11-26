"""The ending film, PC against Beetle (P5 media): X049 plays F33ED.CPK as seven clips (X1ENDING), each a stream of
its own; per clip (from X049's state word 0x0604F39C going 0 -> 1 -> 2, logged by the ending macro's run on both
sides): its length, the decoded pictures (the small-picture buffer 0x060AA000 hashed, films.py's rule: the pictures
both sides hold at some frame's end, in order), the clip's sound placed on Beetle's by correlation (one offset per
clip when the stream is the same sample for sample) and each common picture's offset against it.

    python tools/p5_media/ending.py OUTDIR      (numpy; OUTDIR with pc.* and emu.* of tools/p5_media/macros/ending.txt)
"""
import os, sys, json, wave
import numpy as np
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import media, films, sync

STATE = 0x0604F39C


def clips(path):
    rng, recs = media.read_log(path)
    off, o = None, 0
    for x, n in rng:
        if x == STATE: off = o
        o += n
    out, last, start = [], None, None
    for fr, gf, b in recs:
        v = int.from_bytes(b[off:off + 2], 'big')
        if v != last:
            if v == 1 and last == 0: start = fr
            if v == 2 and start is not None: out.append((start, fr)); start = None
            last = v
    return out


def main():
    d = sys.argv[1]
    pc, sr = sync.load(os.path.join(d, 'pc.wav'))
    emu, _ = sync.load(os.path.join(d, 'emu.wav'))
    emu_last = max(f for f, _ in media.read_macro_log(os.path.join(d, 'emu.log')))
    pspf, espf = sr / sync.PC_FPS, len(emu) / (emu_last + 1)
    cp, ce = clips(os.path.join(d, 'pc.logic')), clips(os.path.join(d, 'emu.logic'))
    ph, eh = films.read_hash(os.path.join(d, 'pc.hash'), 0), films.read_hash(os.path.join(d, 'emu.hash'), 0)
    rows = []
    for k, ((p0, p1), (e0, e1)) in enumerate(zip(cp, ce)):
        sp, se = films.pictures(ph, p0, p1), films.pictures(eh, e0, e1)
        both = {c for _, c in sp} & {c for _, c in se}
        a = [c for _, c in sp if c in both]; b = [c for _, c in se if c in both]
        # the clip's sound: 1 s windows of the PC's placed in Beetle's around the clips' starts' offset
        hint = e0 * espf - p0 * pspf
        offs = []
        t = int((p0 + 60) * pspf)
        while t + sr < int((p1 - 60) * pspf):
            x = pc[t:t + sr]
            if np.sqrt((x * x).mean()) > 30:
                lo = int(t + hint - 2 * sr)
                kk, c = sync.lag(x, emu[max(0, lo):lo + 5 * sr])
                if c > 0.99: offs.append(max(0, lo) + kk - t)
            t += 4 * sr
        row = dict(clip=k, pc_frames=p1 - p0, emu_frames=e1 - e0, pictures_pc=len(sp), pictures_emu=len(se),
                   common=len(both), same_order=a == b, sound_windows=len(offs),
                   sound_offsets=sorted(set(offs))[:3])
        if offs and len(set(offs)) == 1:
            da = offs[0]
            first = {}
            for side, seq in (('pc', sp), ('emu', se)):
                for fr, c in seq:
                    if c in both: first.setdefault((side, c), fr)
            dd = np.array([(first[('emu', c)] * espf - first[('pc', c)] * pspf - da) / pspf for c in both])
            row['decoded_minus_sound_frames'] = dict(median=round(float(np.median(dd)), 2), min=round(float(dd.min()), 2),
                                                     max=round(float(dd.max()), 2))
        rows.append(row)
    res = dict(clips_pc=len(cp), clips_emu=len(ce), rows=rows)
    json.dump(res, open(os.path.join(d, 'ending.json'), 'w'), indent=1)
    print(json.dumps(res, indent=1))


if __name__ == '__main__':
    main()
