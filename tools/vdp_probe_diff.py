"""Finds differing dots in a replay's VDP2 diff picture and runs vdpreplay --probe on a few of them (calibration aid).

    python tools/vdp_probe_diff.py SNAP.vdps DIFF.png [N] [-- vdpreplay options]
"""
import os, sys, subprocess
from PIL import Image
HERE = os.path.dirname(os.path.abspath(__file__))
EXE = os.environ.get('VDPREPLAY') or os.path.normpath(os.path.join(HERE, '..', '..', 'Work', 'sf3pc', 'vdp_ref', 'bin', 'vdpreplay.exe'))


def main():
    argv = sys.argv[1:]
    extra = []
    if '--' in argv:
        i = argv.index('--'); extra = argv[i + 1:]; argv = argv[:i]
    snap, diff = argv[0], argv[1]
    n = int(argv[2]) if len(argv) > 2 else 3
    im = Image.open(diff).convert('RGB')
    w, h = im.size
    px = im.load()
    bad = [(x, y) for y in range(h) for x in range(w) if px[x, y][0] == 255 and px[x, y][2] == 0]
    print(len(bad), 'differing dots')
    step = max(1, len(bad) // n)
    for x, y in bad[::step][:n]:
        r = subprocess.run([EXE, snap, '--quiet', '--probe', f'{x},{y}', *extra], capture_output=True, text=True)
        lines = r.stderr.splitlines()
        half = len(lines) // 2
        print('\n'.join(lines[half:] if half else lines))


if __name__ == '__main__':
    main()
