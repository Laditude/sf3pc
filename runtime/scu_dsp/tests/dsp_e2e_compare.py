"""The DSP's results in a real game run, PC against Beetle: at the moments lockstep_input.py dumped on both sides (the
PC's --dump-at frames; Beetle at the same state entry and frame count, and the three frames after), the memory the
running DSP jobs write is compared: for each job in 1ST's table (0x06029A00) that is not free, WaveMania's field
(w x h words at its first parameter, rewritten in place each run) and TexMan's texture (rows of 2 x n bytes a cell,
`height` x repeat rows, at its VDP1 VRAM address). The job table and parameters are read from the PC's dump.

    python -I dsp_e2e_compare.py OUTDIR [--json OUT]
"""
import os, sys, json, struct, glob, argparse

JOBS = 0x06029A00


def r32(h, a): return struct.unpack_from('>I', h, a - 0x06000000)[0]
def r16(h, a): return struct.unpack_from('>h', h, a - 0x06000000)[0]


def vdps_v1(path):
    d = open(path, 'rb').read()
    assert d[:8] == b'SF3VDPS1'
    n = struct.unpack_from('<I', d, 8)[0]
    p = 12
    for _ in range(n):
        tag, size = d[p:p + 4], struct.unpack_from('<I', d, p + 4)[0]
        if tag == b'V1RM': return d[p + 8:p + 8 + size]
        p += 8 + size + ((4 - size % 4) % 4)
    raise SystemExit(f'{path}: no V1RM')


def regions(h):
    """[(name, 'wramh'|'vdp1', offset, length)] the running jobs write"""
    out = []
    for i in range(32):
        j = JOBS + 28 * i
        if not r32(h, j + 8): continue
        kind, pp = r32(h, j + 4), r32(h, j + 12)
        if not 0x06000000 <= pp < 0x06100000: continue
        p = [r32(h, pp + 4 * k) for k in range(15)]
        if kind == 17:                                              # WaveMania: the field, in place
            a = p[0] & 0x07FFFFFF
            out.append((f'job {i} WaveMania field {a | 0x20000000:08X} ({p[8]}x{p[9]})', 'wramh', a - 0x06000000,
                        4 * p[8] * p[9]))
        elif kind == 34:                                            # TexMan: the texture in VDP1 VRAM
            v = p[12] & 0x07FFFFFF
            n = 2 * p[11] * p[8] * p[9] * max(p[10], 1)
            out.append((f'job {i} TexMan texture {p[12]:08X} ({p[8]}x{p[9]} cells, {p[11] * 2} x {p[10]} texels)',
                        'vdp1', v - 0x05C00000, n))
        elif kind == 51:                                            # TransMix: its destination
            dst = p[2] & 0x07FFFFFF
            kindr = 'vdp1' if dst < 0x06000000 else 'wramh'
            out.append((f'job {i} TransMix destination {p[2]:08X}', kindr,
                        dst - (0x05C00000 if kindr == 'vdp1' else 0x06000000), p[3]))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('outdir'); ap.add_argument('--json')
    a = ap.parse_args()
    res = []
    for pcf in sorted(glob.glob(os.path.join(a.outdir, 'pc_f*.h.bin'))):
        frame = int(os.path.basename(pcf)[4:9])
        ph = open(pcf, 'rb').read()
        pv = vdps_v1(pcf[:-6] + '.vdps')
        regs = regions(ph)
        row = dict(pc_frame=frame, pc_game_frame=r32(ph, 0x06029A18), regions=[r[0] for r in regs], matches=[])
        for k in range(4):
            base = os.path.join(a.outdir, f'emu_d{frame:05d}_{k}')
            if not os.path.exists(base + '.h.bin'): continue
            eh = open(base + '.h.bin', 'rb').read(); ev = open(base + '.vdp1.bin', 'rb').read()
            meta = json.load(open(base + '.json'))
            eq = []
            for name, rg, off, n in regs:
                x = (ph if rg == 'wramh' else pv)[off:off + n]
                y = (eh if rg == 'wramh' else ev)[off:off + n]
                eq.append(dict(region=name, bytes=n, equal=x == y,
                               differ=sum(1 for i in range(0, n, 2) if x[i:i + 2] != y[i:i + 2])))
            row['matches'].append(dict(emu_k=k, emu_frame=meta['emu_frame'], emu_game_frame=meta['game_frame'],
                                       all_equal=all(e['equal'] for e in eq), regions=eq))
        res.append(row)
        best = [m for m in row['matches'] if m['all_equal']]
        print(f"PC frame {frame} (game frame {row['pc_game_frame']}): {len(regs)} job regions; " +
              (f"equal to Beetle's frame {best[0]['emu_frame']} (game frame {best[0]['emu_game_frame']})" if best else
               'no Beetle frame equal: ' + '; '.join(f"k{m['emu_k']} gf {m['emu_game_frame']}: " +
                                                       ', '.join(f"{e['differ']}/{e['bytes'] // 2}" for e in m['regions'])
                                                       for m in row['matches'])))
    if a.json: json.dump(res, open(a.json, 'w'), indent=1)


if __name__ == '__main__':
    main()
