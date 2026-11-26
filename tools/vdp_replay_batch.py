"""Snapshot replay over a list of Beetle states: a VDP snapshot and Beetle's reference frame per state
(tools/vdpsnap.py), the CPU reference renderer on each (vdpreplay.exe), and a table of the differences.

    python tools/vdp_replay_batch.py LIST.tsv OUTDIR [--exe vdpreplay.exe] [--skip-snap] [-- extra vdpreplay options]

LIST.tsv: "name<TAB>state<TAB>cue[<TAB>note]" per line. OUTDIR gets snaps/NAME.vdps, diff/NAME_*.png, results.csv and
results.md. Everything written holds the game's graphics: OUTDIR belongs under Work/sf3pc, never in the repository.
"""
import os, sys, csv, subprocess, argparse
HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
WORK = os.path.normpath(os.path.join(REPO, '..', 'Work'))


def main():
    argv = sys.argv[1:]
    extra = []
    if '--' in argv:
        i = argv.index('--'); extra = argv[i + 1:]; argv = argv[:i]
    ap = argparse.ArgumentParser()
    ap.add_argument('list'); ap.add_argument('out')
    ap.add_argument('--exe', default=os.environ.get('VDPREPLAY') or os.path.join(WORK, 'sf3pc', 'vdp_ref', 'bin', 'vdpreplay.exe'))
    ap.add_argument('--skip-snap', action='store_true', help='reuse existing snapshots')
    a = ap.parse_args(argv)
    snaps, diff = os.path.join(a.out, 'snaps'), os.path.join(a.out, 'diff')
    os.makedirs(snaps, exist_ok=True); os.makedirs(diff, exist_ok=True)
    rows = []
    for line in open(a.list, encoding='utf-8'):
        line = line.rstrip('\n')
        if not line or line.startswith('#'): continue
        f = line.split('\t')
        name, state, cue = f[0], f[1], f[2]
        note = f[3] if len(f) > 3 else ''
        snap = os.path.join(snaps, name + '.vdps')
        if not (a.skip_snap and os.path.exists(snap)):
            r = subprocess.run([sys.executable, os.path.join(HERE, 'vdpsnap.py'), 'dump', state, snap, '--ref', cue],
                               capture_output=True, text=True)
            if r.returncode:
                print(name, 'snapshot failed:', (r.stderr or r.stdout).strip().splitlines()[-1:])
                rows.append({'name': name, 'note': note, 'error': 'snapshot failed'}); continue
        r = subprocess.run([a.exe, snap, '--out', diff, '--name', name, '--quiet', *extra], capture_output=True, text=True)
        if r.returncode:
            print(name, 'replay failed', r.stderr.strip()); rows.append({'name': name, 'note': note, 'error': 'replay failed'})
            continue
        v = r.stdout.strip().split(',')
        keys = ['name', 'w', 'h', 'ref_w', 'ref_h', 'vdp1_diff', 'vdp1_area', 'vdp2_diff', 'vdp2_near', 'full_diff',
                'full_near', 'area', 'commands', 'vram_lag', 'vram_cmd', 'vram_split']
        row = dict(zip(keys, v)); row['note'] = note
        rows.append(row)
        print(name, 'vdp1', row['vdp1_diff'], 'vdp2', row['vdp2_diff'], 'full', row['full_diff'], '/', row['area'])
    with open(os.path.join(a.out, 'results.csv'), 'w', newline='', encoding='utf-8') as fo:
        w = csv.DictWriter(fo, fieldnames=sorted({k for r in rows for k in r}))
        w.writeheader(); w.writerows(rows)
    def split(v):
        if not v or v == '-100000': return ''
        v = int(v)
        return f'from {v}' if v >= 0 else f'before {-v - 1}'
    pct = lambda d, n: '-' if int(d) < 0 else f'{100.0 * (1 - int(d) / max(1, int(n))):.2f}'
    md = ['| state | what | VDP1 dots equal % | VDP2 alone equal % | full frame equal % | within 8 levels % | differing dots (VDP1 / full) | commands | VRAM lag | list split | commands from another copy |',
          '|---|---|---|---|---|---|---|---|---|---|---|']
    for r in rows:
        if 'error' in r: md.append(f"| {r['name']} | {r['note']} | {r['error']} | | | | |"); continue
        md.append(f"| {r['name']} | {r['note']} | {pct(r['vdp1_diff'], r['vdp1_area'])} | {pct(r['vdp2_diff'], r['area'])} | "
                  f"{pct(r['full_diff'], r['area'])} | {pct(r['full_near'], r['area'])} | {r['vdp1_diff']} / {r['full_diff']} | "
                  f"{r['commands']} | {r.get('vram_lag', '')} | {split(r.get('vram_split', ''))} | {r.get('vram_cmd', '')} |")
    open(os.path.join(a.out, 'results.md'), 'w', encoding='utf-8').write('\n'.join(md) + '\n')


if __name__ == '__main__':
    main()
