"""VDP1 error breakdown over many snapshots: runs vdpreplay --cmdstats on each and sums the dots each kind of command
wrote last and how many of those differ from the emulator's framebuffer (calibration aid).

    python tools/vdp1_errstats.py SNAPDIR [-- vdpreplay options]
"""
import os, re, sys, glob, subprocess, collections
HERE = os.path.dirname(os.path.abspath(__file__))
EXE = os.environ.get('VDPREPLAY') or os.path.normpath(os.path.join(HERE, '..', '..', 'Work', 'sf3pc', 'vdp_ref', 'bin', 'vdpreplay.exe'))
CM = ['bank4', 'lut4', 'bank64', 'bank128', 'bank256', 'rgb', '?6', '?7']
CC = ['replace', 'shadow', 'halfluma', 'halftrans', 'gouraud', 'g5', 'g+halfluma', 'g+halftrans']
CMD = {0: 'normal', 1: 'scaled', 2: 'distorted', 3: 'distorted', 4: 'polygon', 5: 'polyline', 6: 'line', 7: 'polyline'}


def kind(ctrl, pmod, size, pts):
    cmd = ctrl & 15
    k = [CMD.get(cmd, str(cmd))]
    if cmd <= 3:
        k.append(CM[(pmod >> 3) & 7])
        w = ((size >> 8) & 0x3F) * 8; h = size & 0xFF
        if cmd >= 1:
            xs, ys = pts[0::2], pts[1::2]
            axis = len(set(xs)) <= 2 and len(set(ys)) <= 2
            if axis:
                dw, dh = max(xs) - min(xs) + 1, max(ys) - min(ys) + 1
                k.append('rect ' + ('1:1' if (dw, dh) == (w, h) else 'scaled'))
            else:
                k.append('quad')
        if pmod & 0x1000: k.append('hss')
        if ctrl & 0x30: k.append('flip')
        if not pmod & 0x80: k.append('ec')
    k.append(CC[pmod & 7])
    if pmod & 0x100: k.append('mesh')
    return ' '.join(k)


def main():
    argv = sys.argv[1:]
    extra = []
    if '--' in argv:
        i = argv.index('--'); extra = argv[i + 1:]; argv = argv[:i]
    tot = collections.defaultdict(lambda: [0, 0, 0])
    for snap in sorted(glob.glob(os.path.join(argv[0], '*.vdps'))):
        r = subprocess.run([EXE, snap, '--quiet', '--cmdstats', *extra], capture_output=True, text=True)
        for line in r.stderr.splitlines():
            m = re.match(r'cmd \d+ @\w+ ctrl (\w+) pmod (\w+) colr \w+ size (\w+)\s+A\((-?\d+),(-?\d+)\) B\((-?\d+),(-?\d+)\) '
                         r'C\((-?\d+),(-?\d+)\) D\((-?\d+),(-?\d+)\)\s+own (\d+) bad (\d+)', line)
            if not m: continue
            ctrl, pmod, size = (int(m.group(i), 16) for i in (1, 2, 3))
            pts = [int(m.group(i)) for i in range(4, 12)]
            k = kind(ctrl, pmod, size, pts)
            t = tot[k]; t[0] += 1; t[1] += int(m.group(12)); t[2] += int(m.group(13))
    rows = sorted(tot.items(), key=lambda kv: -kv[1][2])
    print(f'{"kind":48} {"cmds":>6} {"dots":>8} {"differ":>8} {"%":>6}')
    for k, (n, own, bad) in rows:
        print(f'{k:48} {n:6} {own:8} {bad:8} {100.0 * bad / max(1, own):6.1f}')
    print('total', sum(v[1] for v in tot.values()), sum(v[2] for v in tot.values()))


if __name__ == '__main__':
    main()
