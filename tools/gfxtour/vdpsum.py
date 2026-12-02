#!/usr/bin/env python
"""gfxtour: a VDP snapshot (.vdps, the program's --dump-at / --control `v`) summarised, and two summaries compared.

  python vdpsum.py SNAP.vdps                 the summary as JSON
  python vdpsum.py REF.vdps NEW.vdps         the two compared (the findings, one a line)

Summary (numbers and hashes only, no pictures):
  v1: the VDP1 command list walked as VDP1 walks it (jumps, calls, returns; skipped commands left out):
      n (drawing commands: sprites, polygons, lines; the clip and local commands are counted apart),
      kinds {normal, scaled, distort, poly, pline, line, uclip, sclip, local: count},
      groups {"kind/CMDPMOD": count} and textures {"CMDSRCA*8": count} of the textured kinds.
  v2: the display (TVMD's DISP), the colour RAM mode, and per layer (NBG0-3, RBG0): on, transparent dot shown,
      bitmap or cells, colour count, char size, bitmap size, pattern name form (1 or 2 words, the supplement),
      palette (a bitmap's palette number), the colour RAM offset, plane size, map offset and map registers, the
      priority; `pic` a hash of the layer's picture data (a bitmap's dots; a cell layer's plane A pattern names) and
      `cols` a hash of the colour RAM the layer reads (a bitmap's palette; a cell layer's palettes named in plane A).
Compare (one aligned moment, reference against new):
  V1COUNT   the drawing commands' count changed a lot (|d| >= V1_ABS and >= V1_REL of the reference's)
  V1GROUP   a kind/CMDPMOD group with >= G_MIN commands in the reference lost more than half of them (or appeared)
  V1TEX     textures (CMDSRCA) used by >= TEX_MIN commands on one side and by fewer than TEX_FRAC of that on the other,
            together >= TEX_LOST commands (map blocks or a model's faces gone; one sprite's animation frame is 1 command)
  V2SETUP   a layer's set-up changed: on/off, bitmap or cells, colour count, char/bitmap size, pattern name form,
            palette, colour RAM offset, the colour RAM mode
  V2MAP     a layer's map offset or map registers changed (pattern data elsewhere)
  V2COLOUR  a layer's colours changed while its picture data stayed the same (the picture's dots are equal, the
            colour RAM they index is not: a palette fault, not a different picture)
  (V2CONTENT, a layer whose picture data and colours both changed, is noted, not flagged: another picture)
The memories in the snapshot are the Saturn's byte order (big-endian words)."""
import struct, sys, json, zlib

V1_ABS, V1_REL = 40, 0.15
G_MIN, G_FRAC = 16, 0.5
TEX_MIN, TEX_FRAC, TEX_LOST = 8, 0.6, 16

KINDS = {0: 'normal', 1: 'scaled', 2: 'distort', 3: 'distort', 4: 'poly', 5: 'pline', 6: 'line', 7: 'pline',
         8: 'uclip', 9: 'sclip', 10: 'local', 11: 'uclip'}
TEXTURED = {0, 1, 2, 3}


def blocks(path):
    d = open(path, 'rb').read()
    if d[:8] != b'SF3VDPS1': raise ValueError(f'{path}: not a VDP snapshot')
    n = struct.unpack_from('<I', d, 8)[0]
    p, out = 12, {}
    for _ in range(n):
        tag, sz = d[p:p + 4].decode(), struct.unpack_from('<I', d, p + 4)[0]
        out[tag] = d[p + 8:p + 8 + sz]
        p += 8 + sz + ((4 - sz % 4) % 4)
    return out


def walk_v1(vram, limit=20000):
    """(address, 16 words) in VDP1's order; skipped commands (jump mode bit 2) left out"""
    a, ret, seen = 0, None, 0
    while seen < limit:
        seen += 1
        w = struct.unpack_from('>16H', vram, a)
        ctrl = w[0]
        if ctrl & 0x8000: return
        jp = (ctrl >> 12) & 7
        if not jp & 4: yield a, w
        link = (w[1] * 8) & 0x7FFFF
        j = jp & 3
        if j == 0: a = (a + 32) & 0x7FFFF
        elif j == 1: a = link
        elif j == 2:
            if ret is None: ret = (a + 32) & 0x7FFFF
            a = link
        else:
            if ret is not None: a, ret = ret, None
            else: a = (a + 32) & 0x7FFFF


def v1_summary(vram):
    kinds, groups, tex = {}, {}, {}
    n = 0
    for a, w in walk_v1(vram):
        t = w[0] & 15
        k = KINDS.get(t, f't{t}')
        kinds[k] = kinds.get(k, 0) + 1
        if t >= 8: continue
        n += 1
        g = f'{k}/{w[2]:04X}'
        groups[g] = groups.get(g, 0) + 1
        if t in TEXTURED:
            s = f'{w[4] * 8:05X}'
            tex[s] = tex.get(s, 0) + 1
    return dict(n=n, kinds=kinds, groups=groups, textures=tex)


def crc(b): return f'{zlib.crc32(b) & 0xFFFFFFFF:08x}'


NCOL = {0: 16, 1: 256, 2: 2048, 3: 32768, 4: 1 << 24}


def v2_summary(regs, vram, cram):
    R = struct.unpack('>256H', regs)
    def r(off): return R[off // 2]
    tvmd, ramctl, bgon = r(0x00), r(0x0E), r(0x20)
    chcta, chctb, bmpna, bmpnb = r(0x28), r(0x2A), r(0x2C), r(0x2E)
    plsz, mpofn, mpofr = r(0x3A), r(0x3C), r(0x3E)
    craofa, craofb = r(0xE4), r(0xE6)
    prina, prinb, prir = r(0xF8), r(0xFA), r(0xFC)
    crmd = (ramctl >> 12) & 3
    cram_words = struct.unpack('>2048H', cram)
    out = dict(disp=(tvmd >> 15) & 1, crmd=crmd, bgon=f'{bgon:04X}', layers={})

    def cram_hash(starts_n):
        """colour RAM words of the colour ranges [(first colour, count)] (mode 2: two words a colour)"""
        per = 2 if crmd == 2 else 1
        total = 2048 if crmd != 0 else 1024
        h = 0
        for first, cnt in sorted(set(starts_n)):
            ws = []
            for c in range(first, first + cnt):
                i = (c % (total // per)) * per
                ws.extend(cram_words[i:i + per])
            h = zlib.crc32(struct.pack(f'>{len(ws)}H', *ws), h)
        return f'{h & 0xFFFFFFFF:08x}'

    specs = [
        # name, on bit, ctl bits: (chsz, bmen, bmsz, chcn, chcn_bits), bmp palette, pncn reg, plsz, mpof, mp regs, caos, prio
        ('NBG0', 0, (chcta & 1, (chcta >> 1) & 1, (chcta >> 2) & 3, (chcta >> 4) & 7), bmpna & 7, r(0x30), plsz & 3,
         mpofn & 7, (0x40, 0x42), craofa & 7, prina & 7),
        ('NBG1', 1, ((chcta >> 8) & 1, (chcta >> 9) & 1, (chcta >> 10) & 3, (chcta >> 12) & 3), (bmpna >> 8) & 7,
         r(0x32), (plsz >> 2) & 3, (mpofn >> 4) & 7, (0x44, 0x46), (craofa >> 4) & 7, (prina >> 8) & 7),
        ('NBG2', 2, (chctb & 1, 0, 0, (chctb >> 1) & 1), 0, r(0x34), (plsz >> 4) & 3, (mpofn >> 8) & 7, (0x48, 0x4A),
         (craofa >> 8) & 7, prinb & 7),
        ('NBG3', 3, ((chctb >> 4) & 1, 0, 0, (chctb >> 5) & 1), 0, r(0x36), (plsz >> 6) & 3, (mpofn >> 12) & 7,
         (0x4C, 0x4E), (craofa >> 12) & 7, (prinb >> 8) & 7),
        ('RBG0', 4, ((chctb >> 8) & 1, (chctb >> 9) & 1, (chctb >> 10) & 1, (chctb >> 12) & 7), bmpnb & 7, r(0x38),
         (plsz >> 8) & 3, mpofr & 7, (0x50, 0x52, 0x54, 0x56, 0x58, 0x5A, 0x5C, 0x5E), craofb & 7, prir & 7),
    ]
    for name, onbit, (chsz, bmen, bmsz, chcn), bmpal, pncn, pls, mpof, mpregs, caos, prio in specs:
        on = (bgon >> onbit) & 1
        L = dict(on=on)
        out['layers'][name] = L
        if not on: continue
        ncol = NCOL.get(chcn, 0)
        L.update(shown=int(prio > 0), tp=(bgon >> (8 + onbit)) & 1, bitmap=bmen, colours=ncol, chsz=chsz, caos=caos, prio=prio,
                 mpof=mpof, mp=' '.join(f'{r(o):04X}' for o in mpregs))
        if bmen:
            if name == 'RBG0': w, h = (512, 256) if bmsz == 0 else (512, 512)
            else: w, h = [(512, 256), (512, 512), (1024, 256), (1024, 512)][bmsz]
            bpp = {16: 4, 256: 8, 2048: 16, 32768: 16, 1 << 24: 32}.get(ncol, 8)
            start = (mpof * 0x20000) & 0x7FFFF
            size = w * h * bpp // 8
            data = (vram + vram)[start:start + size]
            L.update(bmsz=f'{w}x{h}', palette=bmpal, pic=crc(data))
            if ncol in (16, 256):
                L['cols'] = cram_hash([((bmpal << 8) + (caos << 8), ncol)])
            continue
        # cells: plane A of the layer (2 x 2 pages at most read)
        pnb = (pncn >> 15) & 1
        L.update(pn=f'{pncn:04X}', plsz=pls)
        page_cells = 64 if chsz == 0 else 32
        pn_bytes = 2 if pnb else 4
        page_bytes = page_cells * page_cells * pn_bytes
        pages = {0: 1, 1: 2, 2: 2, 3: 4}[pls]
        mp0 = r(mpregs[0]) & 0x3F
        mapn = ((mpof << 6) | mp0) & ~(pages - 1)
        start = (mapn * page_bytes) & 0x7FFFF
        data = (vram + vram)[start:start + page_bytes * pages]
        L['pic'] = crc(data)
        pals = set()
        if pnb:
            ws = struct.unpack(f'>{len(data) // 2}H', data)
            splt = (pncn >> 5) & 7
            for x in ws:
                if ncol == 16: pals.add(((x >> 12) & 15) | (splt << 4))
                else: pals.add(((x >> 12) & 7) << 4)
        else:
            ws = struct.unpack(f'>{len(data) // 2}H', data)[0::2]
            for x in ws:
                pals.add(x & 0x7F if ncol == 16 else x & 0x70)
        if ncol in (16, 256):
            L['npal'] = len(pals)
            L['cols'] = cram_hash([(p * 16 + (caos << 8), ncol) for p in pals])
    return out


def summarise(path):
    b = blocks(path)
    meta = dict(l.split('=', 1) for l in b.get('META', b'').decode().splitlines() if '=' in l)
    return dict(v1=v1_summary(b['V1RM']), v2=v2_summary(b['V2RG'], b['V2RM'], b['V2CR']),
                frame=int(meta.get('frame', -1)))


SETUP = ('on', 'shown', 'bitmap', 'colours', 'chsz', 'bmsz', 'pn', 'palette', 'caos')


def compare(ref, new):
    """findings: list of (kind, text); kind None = a note, not a flag"""
    out = []
    a, b = ref['v1'], new['v1']
    d = b['n'] - a['n']
    if abs(d) >= V1_ABS and abs(d) >= V1_REL * max(a['n'], 1):
        out.append(('V1COUNT', f'VDP1 drawing commands {a["n"]} -> {b["n"]}'))
    lost = []
    for g, c in a['groups'].items():
        c2 = b['groups'].get(g, 0)
        if c >= G_MIN and c2 < G_FRAC * c: lost.append(f'{g} {c}->{c2}')
    for g, c2 in b['groups'].items():
        c = a['groups'].get(g, 0)
        if c2 >= G_MIN and c < G_FRAC * c2: lost.append(f'{g} {c}->{c2}')
    if lost: out.append(('V1GROUP', 'VDP1 groups (kind/CMDPMOD ref->new): ' + ', '.join(sorted(lost))))
    tl, gone = [], 0
    for side, (p, q) in enumerate(((a['textures'], b['textures']), (b['textures'], a['textures']))):
        for t, c in p.items():
            c2 = q.get(t, 0)
            if c >= TEX_MIN and c2 < TEX_FRAC * c:
                tl.append(f'{t} {c}->{c2}' if side == 0 else f'{t} {c2}->{c}'); gone += c - c2
    if gone >= TEX_LOST:
        out.append(('V1TEX', f'VDP1 textures used much less or much more ({gone} commands; CMDSRCA ref->new): ' + ', '.join(sorted(tl))))
    A, B = ref['v2'], new['v2']
    if A['crmd'] != B['crmd']: out.append(('V2SETUP', f'colour RAM mode {A["crmd"]} -> {B["crmd"]}'))
    if A['disp'] != B['disp']: out.append(('V2SETUP', f'display {A["disp"]} -> {B["disp"]}'))
    for name in A['layers']:
        la, lb = A['layers'][name], B['layers'].get(name, {})
        diff = [k for k in SETUP if la.get(k) != lb.get(k)]
        if diff:
            out.append(('V2SETUP', f'{name}: ' + ', '.join(f'{k} {la.get(k)} -> {lb.get(k)}' for k in diff)))
            continue
        if not la.get('on') or not la.get('shown'): continue      # priority 0: the layer is not drawn
        if la.get('mpof') != lb.get('mpof') or la.get('mp') != lb.get('mp'):
            out.append(('V2MAP', f'{name}: map {la.get("mpof")}/{la.get("mp")} -> {lb.get("mpof")}/{lb.get("mp")}'))
        if 'cols' in la and la.get('cols') != lb.get('cols'):
            if la.get('pic') == lb.get('pic'):
                out.append(('V2COLOUR', f'{name}: the same picture data ({la.get("pic")}), other colours '
                                        f'({la.get("cols")} -> {lb.get("cols")}; {la.get("colours")} colours, palette '
                                        f'{la.get("palette", "cells")}, offset {la.get("caos")})'))
            else:
                out.append((None, f'{name}: another picture (data and colours differ)'))
    return out


if __name__ == '__main__':
    if len(sys.argv) == 2:
        print(json.dumps(summarise(sys.argv[1]), indent=1))
    else:
        ra, rb = summarise(sys.argv[1]), summarise(sys.argv[2])
        print(f'v1 n {ra["v1"]["n"]} -> {rb["v1"]["n"]}')
        for k, t in compare(ra, rb): print(k or 'note', t)
