"""The SGL-level capture's checks (docs/SGL_PATH.md section 6; the program's --sgl-capture, p0/src/sglcap.cpp).

    python -I tools/sgl_capture.py trace PREFIX.cap [--json OUT.json]   every drawn VDP1 command traced to the stream
    python -I tools/sgl_capture.py stream PREFIX.sum [...]               the capture's cost and the stream's make-up

trace: per frame in the capture, each VDP1 command VDP1 drew (the list walked where drawing starts) with the stream
command that made it (the tags of its words: the slave's stores while that command ran, the master's records a type 40
command linked, carried through SGL's DMA into VRAM) or what else wrote it (SGL's header records copied by DMA, the
CPU). For every polygon a type 20 command (an object: SGL's object data and the current matrix) produced, the polygon of the
model it stands for is found by projecting the model's points through the command's matrix with the frame's
projection (the type 12 value): its four screen points, the attribute's draw mode, colour and Gouraud table against
the VDP1 command's, so the capture is shown complete enough to draw the polygon again.
stream: the capture's cost per frame (frames with commands only), the commands per type and the submitting units.
"""
import sys, json, argparse, collections

TYPES = {0: 'nop', 4: 'frame end (sort, DMA table)', 8: 'screen set-up', 12: 'projection', 16: 'screen mode',
         20: 'object (model + matrix)', 24: 'sprite, turned', 28: 'sprite', 32: '?32', 36: 'light',
         40: 'VDP1 command at a depth', 44: 'buffers', 48: 'slave call', 52: 'depth shift', 56: 'buffers b',
         60: 'word 60', 64: 'word 64', 68: 'word 68'}


def s32(v):
    return v - (1 << 32) if v & 0x80000000 else v


def s16(v):
    return v - 0x10000 if v & 0x8000 else v


def parse_cap(path):
    cmds, models, drawn = {}, collections.defaultdict(dict), collections.defaultdict(list)
    for line in open(path):
        f = line.split()
        if not f: continue
        if f[0] == 'C':
            seq, frame, typ, addr, n, fn, unit = int(f[1]), int(f[2]), int(f[3]), int(f[4], 16), int(f[5]), \
                int(f[6], 16), f[7]
            cmds[seq] = dict(seq=seq, frame=frame, type=typ & 124, addr=addr, len=n, fn=fn, unit=unit,
                             words=[int(x, 16) for x in f[8:]])
        elif f[0] == 'M':
            models[int(f[1])][f[2]] = [int(x, 16) for x in f[3:]]
        elif f[0] == 'D':
            drawn[int(f[1])].append(dict(slot=int(f[2], 16), kind=f[3], owner=int(f[4]), cls=f[5], ntags=int(f[6]),
                                         src=int(f[7], 16), h=[int(x, 16) for x in f[8:]]))
    return cmds, models, drawn


def project(model, words, focal):
    """the model's points through the command's matrix (16.16, rows of 4) and the projection: screen (x, y), depth"""
    m = [s32(w) for w in words[6:18]]
    p = [s32(v) for v in model['P']]
    out = []
    for k in range(0, len(p) - 2, 3):
        x, y, z = p[k], p[k + 1], p[k + 2]
        vx = ((m[0] * x + m[1] * y + m[2] * z) >> 16) + m[3]
        vy = ((m[4] * x + m[5] * y + m[6] * z) >> 16) + m[7]
        vz = ((m[8] * x + m[9] * y + m[10] * z) >> 16) + m[11]
        if vz <= 0:
            out.append(None)
            continue
        out.append(((focal * vx // vz) >> 16, (focal * vy // vz) >> 16, vz))
    return out


ORDERS = [(0, 1, 2, 3), (1, 2, 3, 0), (2, 3, 0, 1), (3, 0, 1, 2), (3, 2, 1, 0), (0, 3, 2, 1), (1, 0, 3, 2), (2, 1, 0, 3)]


def polys(model):
    q, a = model['Q'], model['A']
    for k in range(len(q) // 5):
        v = [q[5 * k + 3] >> 16, q[5 * k + 3] & 0xFFFF, q[5 * k + 4] >> 16, q[5 * k + 4] & 0xFFFF]
        at = a[3 * k:3 * k + 3]
        yield dict(v=v, flag=at[0] >> 24, sort=at[0] >> 16 & 0xFF, tex=at[0] & 0xFFFF, atr=at[1] >> 16,
                   col=at[1] & 0xFFFF, gou=at[2] >> 16, dir=at[2] & 0xFFFF)


def trace(a):
    cmds, models, drawn = parse_cap(a.cap)
    by_frame = collections.defaultdict(list)
    for c in cmds.values(): by_frame[c['frame']].append(c)
    focal = {}                                     # the projection in force at each command (type 12's value)
    cur = None
    for seq in sorted(cmds):
        c = cmds[seq]
        if c['type'] == 12 and len(c['words']) > 1: cur = c['words'][1]
        focal[seq] = cur
    report = dict(frames={}, totals=collections.Counter(), untraced=collections.Counter(), reproject={})
    err_hist = collections.Counter()
    match = collections.Counter()
    for frame in sorted(drawn):
        d = drawn[frame]
        cnt = collections.Counter()
        per_owner = collections.defaultdict(list)
        for x in d:
            if x['cls'].startswith('type'):
                key = f"{x['kind']}<-{TYPES.get(int(x['cls'][4:]), x['cls'])}"
                per_owner[x['owner']].append(x)
            else:
                key = f"{x['kind']}<-{x['cls']}"
                report['untraced'][f"{x['kind']} {x['cls']} src {x['src']:08X} slot {x['slot']:05X}"] += 1
            cnt[key] += 1
            report['totals'][key] += 1
        # type 20: each polygon matched to the model's
        for owner, xs in per_owner.items():
            c = cmds.get(owner)
            if not c or c['type'] != 20 or owner not in models or 'Q' not in models[owner]: continue
            f = models[owner]['S'][0] if 'S' in models[owner] else focal.get(owner)   # the slave's GBR+108
            if not f: continue
            pr = project(models[owner], c['words'], f)
            ps = list(polys(models[owner]))
            for x in xs:
                h = x['h']
                pts = [(s16(h[6 + 2 * k]), s16(h[7 + 2 * k])) for k in range(4)]
                best, bp, border, cands = None, None, 0, []
                for p in ps:
                    if any(i >= len(pr) or pr[i] is None for i in p['v']): continue
                    for order in ORDERS:                # the slave may start the quad at another corner or mirror it
                        e = max(max(abs(pr[p['v'][j]][0] - px), abs(pr[p['v'][j]][1] - py))
                                for j, (px, py) in zip(order, pts))
                        if best is None or e < best: best, bp, border = e, p, order
                        if e <= 1: cands.append(p)
                if best is None:
                    match['no candidate'] += 1
                    continue
                err_hist[min(best, 9)] += 1
                if best <= 1:
                    match['points within 1 dot'] += 1
                    match['in the model order' if border == ORDERS[0] else 'reordered (turned or mirrored)'] += 1
                    # the material: some polygon at these points (coincident ones are common) with the record's
                    # draw mode, colour and, for Gouraud shading, table; a lit one (the sort byte's bit 3, the light flag)
                    # gets Gouraud added and its table from the ramp the light picks: 16 + (normal . the light in
                    # the object's frame >> 12), 0-31 (the light: the slave's GBR+88..96 through the matrix's
                    # transpose)
                    ok = [p for p in cands if p['atr'] == h[2] and p['col'] == h[3] and (not p['atr'] & 4 or
                                                                                      p['gou'] == h[14])]
                    lit = [p for p in cands if p['sort'] & 8 and (p['atr'] | 4) == h[2] and p['col'] == h[3]]
                    if ok: match['material equal (draw mode, colour, Gouraud table)'] += 1
                    elif lit:
                        match['lit: draw mode + Gouraud, colour equal'] += 1
                        if 'S' in models[owner]:
                            S, m = models[owner]['S'], [s32(w) for w in c['words'][6:18]]
                            lo = [(m[k] * s32(S[1]) + m[4 + k] * s32(S[2]) + m[8 + k] * s32(S[3])) >> 16 for k in range(3)]
                            q = models[owner]['Q']
                            def idx(p):
                                k = ps.index(p)
                                dot = sum(s32(q[5 * k + i]) * lo[i] for i in range(3)) >> 16
                                return max(0, min(31, 16 + (dot >> 12)))
                            match['lit: ramp entry = 16 + n.l' if any(idx(p) == (h[14] & 31) for p in lit) else
                                  'lit: ramp entry by another rule'] += 1
                    else: match['material differs'] += 1
                    if len(set((p['atr'], p['col'], p['gou']) for p in cands)) > 1: match['coincident polygons'] += 1
        # the order: the frame end's sort (depth key at +30 descending, equal keys in submission order)
        keys = [(x['h'][15], x['owner']) for x in d if x['cls'].startswith('type') and x['kind'] not in
                ('sysclip', 'userclip', 'local')]
        bad = sum(1 for a_, b_ in zip(keys, keys[1:]) if b_[0] > a_[0] or (b_[0] == a_[0] and b_[1] < a_[1]))
        report['frames'][frame] = dict(drawn=len(d), traced=sum(1 for x in d if x['cls'].startswith('type')),
                                       by=dict(cnt), order_breaks=bad)
    report['totals'] = dict(report['totals'])
    report['untraced'] = dict(report['untraced'].most_common(40))
    report['reproject'] = dict(error_dots={str(k) + ('+' if k == 9 else ''): v for k, v in sorted(err_hist.items())},
                               **dict(match))
    types = collections.Counter(TYPES.get(c['type'], c['type']) for c in cmds.values())
    report['stream_commands'] = dict(types)
    units = collections.Counter((TYPES.get(c['type'], c['type']), c['unit']) for c in cmds.values()
                                if c['type'] in (20, 24, 28, 40))
    report['submitters'] = {f'{t} / {u}': n for (t, u), n in units.most_common(30)}
    print(f"{a.cap}: {len(drawn)} frames drawn, {sum(len(v) for v in drawn.values())} VDP1 commands, "
          f"{len(cmds)} stream commands")
    for frame, r in report['frames'].items():
        print(f"  frame {frame}: {r['drawn']} drawn, {r['traced']} traced to the stream, {r['order_breaks']} out of "
              f"the sort's order; " +
              ', '.join(f'{k} {v}' for k, v in sorted(r['by'].items(), key=lambda kv: -kv[1])))
    print('  untraced (kind, class, source, slot):')
    for k, v in report['untraced'].items(): print(f'    {v:5d}  {k}')
    print('  type 20 polygons re-projected from the capture:', json.dumps(report['reproject']))
    print('  stream commands:', json.dumps(report['stream_commands']))
    print('  submitters:', json.dumps(report['submitters']))
    if a.json: json.dump(report, open(a.json, 'w'), indent=1)


def stream(a):
    for path in a.sum:
        rows = []
        for line in open(path):
            if line.startswith('#'): continue
            f = line.split()
            if len(f) < 26: continue
            frame, sig, cmds, byts, models, unparsed, us, us_hash = map(int, f[:8])
            bt = list(map(int, f[8:26]))
            units = dict(x.split('=') for x in f[26:])
            rows.append((frame, sig, cmds, byts, models, unparsed, us, bt, units, us_hash))
        busy = [r for r in rows if r[2]]
        us = sorted(r[6] for r in busy)
        ush = sorted(r[9] for r in busy)
        uc = sorted(r[6] - r[9] for r in busy)
        if not us:
            print(f'{path}: no commands'); continue
        pct = lambda q: us[min(len(us) - 1, int(len(us) * q))]
        tot = [sum(r[7][k] for r in busy) for k in range(18)]
        units = collections.Counter()
        for r in busy:
            for u, n in r[8].items(): units[u] += int(n)
        print(f'{path}: {len(rows)} frames, {len(busy)} with commands; per such frame: {sum(r[2] for r in busy) / len(busy):.0f} '
              f'commands, {sum(r[3] for r in busy) / len(busy) / 1024:.1f} KB, {sum(r[4] for r in busy) / len(busy):.0f} '
              f'models; capture time mean {sum(us) / len(us):.1f} us, median {pct(0.5)}, p99 {pct(0.99)}, max {us[-1]} us; '
              f'max commands {max(r[2] for r in busy)}, unparsed {sum(r[5] for r in busy)}')
        pq = lambda v, q: v[min(len(v) - 1, int(len(v) * q))]
        print(f'  of which the stream copied and parsed: mean {sum(uc) / len(uc):.1f} us, median {pq(uc, 0.5)}, '
              f'p99 {pq(uc, 0.99)}, max {uc[-1]}; the models hashed: mean {sum(ush) / len(ush):.1f} us, median '
              f'{pq(ush, 0.5)}, p99 {pq(ush, 0.99)}, max {ush[-1]}')
        print('  per type:', ', '.join(f'{TYPES[4 * k]} {n}' for k, n in enumerate(tot) if n))
        print('  signals by submitting unit:', ', '.join(f'{u} {n}' for u, n in units.most_common(16)))


def main():
    ap = argparse.ArgumentParser()
    sp = ap.add_subparsers(dest='cmd', required=True)
    t = sp.add_parser('trace'); t.add_argument('cap'); t.add_argument('--json')
    s = sp.add_parser('stream'); s.add_argument('sum', nargs='+')
    a = ap.parse_args()
    trace(a) if a.cmd == 'trace' else stream(a)


if __name__ == '__main__':
    main()
