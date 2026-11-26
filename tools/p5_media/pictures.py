"""Pictures, PC against Beetle (P5 media): for a media.py run whose macro dumped the same moments on both sides
(pc_NAME.vdps from the PC, emu_NAME.state from Beetle), each moment rendered and compared:

- CPU reference = Beetle: Beetle's state made a snapshot with its own frame (tools/vdpsnap.py dump --ref), rendered by
  vdpreplay with its test oracles (the timing picks) against that frame: full_diff 0 means the reference draws what
  Beetle showed;
- PC = Beetle: the PC's snapshot and Beetle's state as it is (vdpsnap without --ref), both rendered by the CPU
  reference, compared dot for dot (a group of consecutive dumps NAME_1, NAME_2, ... on each side: the best pairing, as
  the two machines' frames are not aligned);
- GPU = CPU at 1x on the PC's snapshots (vdpgpu, D3D12 by default).

    python tools/p5_media/pictures.py OUTDIR [--bin DIR] [--driver direct3d12|vulkan] [--skip-gpu]   (PIL: no -I)
"""
import os, re, sys, json, glob, argparse, subprocess
from PIL import Image, ImageChops
HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, HERE)
import media


def render(binp, vdps, outdir, name, oracle=False):
    cmd = [os.path.join(binp, 'vdpreplay.exe'), vdps, '--out', outdir, '--name', name, '--quiet']
    if oracle: cmd += ['--pick-vram', '--pick-fb', '--pick-vram-split', '--pick-vram-cmd']
    r = subprocess.run(cmd, capture_output=True, text=True)
    line = [ln for ln in r.stdout.splitlines() if ln.startswith(name + ',')]
    return line[0].split(',') if line else None


def diff(a, b):
    if not (os.path.exists(a) and os.path.exists(b)): return None
    x, y = Image.open(a).convert('RGB'), Image.open(b).convert('RGB')
    if x.size != y.size: return 'size'
    d = ImageChops.difference(x, y).convert('L')
    return sum(1 for v in d.getdata() if v)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('outdir')
    ap.add_argument('--bin', default=os.path.join(media.WORK, 'sf3pc', 'p5media', 'bin'))
    ap.add_argument('--driver', default='direct3d12')
    ap.add_argument('--skip-gpu', action='store_true')
    a = ap.parse_args()
    png = os.path.join(a.outdir, 'png')
    os.makedirs(png, exist_ok=True)
    names = sorted(os.path.basename(p)[3:-5] for p in glob.glob(os.path.join(a.outdir, 'pc_*.vdps')))
    groups = {}
    for n in names: groups.setdefault(re.sub(r'_\d+$', '', n), []).append(n)
    res = dict(groups={})
    for g, ns in sorted(groups.items()):
        row = dict(cpu_vs_beetle=[], pc_vs_beetle=None)
        for n in ns:
            render(a.bin, os.path.join(a.outdir, f'pc_{n}.vdps'), png, f'pc_{n}')
            st = os.path.join(a.outdir, f'emu_{n}.state')
            if not os.path.exists(st): continue
            ev = os.path.join(a.outdir, f'emu_{n}.vdps')
            if not os.path.exists(ev):
                subprocess.run([sys.executable, os.path.join(REPO, 'tools', 'vdpsnap.py'), 'dump', st, ev, '--ref',
                                media.S3], capture_output=True, text=True, env=dict(os.environ, SF3_WORK=media.WORK))
            # the state as it is (vdpsnap's --ref runs on to VDP1's next frame change, many frames in a film, and
            # takes VDP2 from there): the picture the state holds, for the PC = Beetle check
            rv = os.path.join(a.outdir, f'emu_{n}_state.vdps')
            if not os.path.exists(rv):
                subprocess.run([sys.executable, os.path.join(REPO, 'tools', 'vdpsnap.py'), 'dump', st, rv],
                               capture_output=True, text=True, env=dict(os.environ, SF3_WORK=media.WORK))
            render(a.bin, rv, png, f'emus_{n}')
            c = render(a.bin, ev, png, f'emu_{n}', oracle=True)
            if c:   # name, w, h, ref_w, ref_h, vdp1_diff, vdp1_area, vdp2_diff, vdp2_near, full_diff, full_near, ...
                row['cpu_vs_beetle'].append(dict(dump=n, full_diff=int(c[9]), vdp2_diff=int(c[7]), area=int(c[11])))
        best = None
        for n in ns:
            for m in ns:
                d = diff(os.path.join(png, f'pc_{n}_ours.png'), os.path.join(png, f'emus_{m}_ours.png'))
                if isinstance(d, int) and (best is None or d < best[0]): best = (d, n, m)
        if best: row['pc_vs_beetle'] = dict(differing_dots=best[0], pc=best[1], emu=best[2])
        res['groups'][g] = row
    if not a.skip_gpu:
        r = subprocess.run([os.path.join(a.bin, 'vdpgpu.exe'), '--dir', a.outdir, '--driver', a.driver,
                            '--csv', os.path.join(a.outdir, 'gpu_vs_cpu.csv')], capture_output=True, text=True)
        rows = [ln.split(',') for ln in open(os.path.join(a.outdir, 'gpu_vs_cpu.csv')).read().splitlines()[1:]]
        pcs = [x for x in rows if os.path.basename(x[0]).startswith('pc_')]
        res['gpu_vs_cpu_1x'] = dict(snapshots=len(pcs), equal=sum(1 for x in pcs if x[3] == '0' and x[5] == '0'
                                                                    and x[6] == '0'),
                                    summary=[ln for ln in r.stderr.splitlines() if 'GPU = CPU' in ln])
    json.dump(res, open(os.path.join(a.outdir, 'pictures.json'), 'w'), indent=1)
    print(json.dumps(res, indent=1))


if __name__ == '__main__':
    main()
