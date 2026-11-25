"""Compares the reference renderer's VDP1 framebuffer (vdpreplay --dump-fb) with the emulator's buffer on screen in a
snapshot: per-channel difference histogram, coverage differences. A calibration aid.

    python tools/fbcmp.py SNAP.vdps FB.bin [W H]
"""
import sys, os, collections
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import vdpsnap


def main():
    b, m = vdpsnap.read(sys.argv[1])
    w, h = (int(sys.argv[3]), int(sys.argv[4])) if len(sys.argv) > 4 else (320, 224)
    fb = np.frombuffer(b['V1FB'], dtype='>u2').reshape(2, 256, 512)
    e = fb[int(m['fb_draw']) ^ 1][:h, :w].astype(np.int32)
    o = np.fromfile(sys.argv[2], dtype='<u2').reshape(256, 512)[:h, :w].astype(np.int32)
    diff = o != e
    print('pixels', w * h, 'differ', int(diff.sum()))
    cov = (o == 0) != (e == 0)
    print('coverage differs', int(cov.sum()), '(ours drawn, theirs empty:', int(((o != 0) & (e == 0)).sum()), ')')
    both = diff & (o != 0) & (e != 0)
    rgb = both & (o >= 0x8000) & (e >= 0x8000)
    print('both drawn, value differs', int(both.sum()), 'of which both RGB', int(rgb.sum()))
    hist = collections.Counter()
    for ch in range(3):
        d = ((o >> (5 * ch)) & 31) - ((e >> (5 * ch)) & 31)
        hist.update(f'c{ch}:{v}' for v in d[rgb].tolist())
    print(sorted(hist.items(), key=lambda kv: -kv[1])[:20])


if __name__ == '__main__':
    main()
