"""Which VDP1 and VDP2 features the game's frames use, over a sample of Beetle save states: the order of work for the
reference renderer (runtime/video/ref). Reads states only (no emulation).

    python tools/vdp_survey.py LIST.txt OUT.json [--report OUT.md]

LIST.txt: one state path per line, optionally "label<TAB>path" (the label groups the report: S1, S2, S3, PD, ...).
"""
import os, sys, json, struct, argparse, collections, time
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import vdpsnap
import beetle

CMD = {0: 'normal', 1: 'scaled', 2: 'distorted', 3: 'distorted(3)', 4: 'polygon', 5: 'polyline', 6: 'line',
       7: 'polyline(7)', 8: 'userclip', 9: 'sysclip', 10: 'local', 11: 'userclip(11)'}
CMODE = ['bank4', 'lut4', 'bank64', 'bank128', 'bank256', 'rgb']
CCALC = ['replace', 'shadow', 'halfluma', 'halftrans', 'gouraud', 'gouraud(5)', 'gouraud+halfluma',
         'gouraud+halftrans']


def r16(regs, off): return struct.unpack_from('>H', regs, off)[0]


def vdp2_features(regs, cram_mode):
    f = []
    tvmd = r16(regs, 0)
    f.append(f'tvmd.hreso={tvmd & 7}'); f.append(f'tvmd.vreso={(tvmd >> 4) & 3}'); f.append(f'tvmd.lsmd={(tvmd >> 6) & 3}')
    f.append(f'tvmd.disp={tvmd >> 15}')
    if tvmd & 0x100: f.append('tvmd.bdclmd')
    f.append(f'cram_mode={(r16(regs, 0x0E) >> 12) & 3}')
    bgon = r16(regs, 0x20)
    chctla, chctlb = r16(regs, 0x28), r16(regs, 0x2A)
    on = {}
    for i, name in enumerate(('nbg0', 'nbg1', 'nbg2', 'nbg3', 'rbg0', 'rbg1')):
        on[name] = bool(bgon & (1 << i))
    for name, sh in (('nbg0', 8), ('nbg1', 9), ('nbg2', 10), ('nbg3', 11), ('rbg0', 12)):
        if on.get(name) and bgon & (1 << sh): f.append(f'{name}.tpon')
    # per layer: colours, bitmap, cell size, pattern name size
    lay = {
        'nbg0': ((chctla >> 4) & 7, (chctla >> 1) & 1, chctla & 1, (chctla >> 2) & 3),
        'nbg1': ((chctla >> 12) & 3, (chctla >> 9) & 1, (chctla >> 8) & 1, (chctla >> 10) & 3),
        'nbg2': ((chctlb >> 1) & 1, 0, chctlb & 1, 0),
        'nbg3': ((chctlb >> 5) & 1, 0, (chctlb >> 4) & 1, 0),
        'rbg0': ((chctlb >> 12) & 7, (chctlb >> 9) & 1, (chctlb >> 8) & 1, (chctlb >> 10) & 1),
    }
    pncn = {'nbg0': 0x30, 'nbg1': 0x32, 'nbg2': 0x34, 'nbg3': 0x36, 'rbg0': 0x38}
    for name, (chcn, bmen, chsz, bmsz) in lay.items():
        if not on.get(name): continue
        f.append(f'{name}.on')
        f.append(f'{name}.colours={("16", "256", "2048", "32k", "16m", "?5", "?6", "?7")[chcn]}')
        if bmen: f.append(f'{name}.bitmap.size={bmsz}')
        else:
            p = r16(regs, pncn[name])
            f.append(f'{name}.cell{2 if chsz else 1}x{2 if chsz else 1}')
            f.append(f'{name}.pnd={"1word" if p & 0x8000 else "2word"}' + ('.cnsm' if p & 0x4000 else ''))
    if on['rbg1']: f.append('rbg1.on')
    plsz = r16(regs, 0x3A)
    for i, name in enumerate(('nbg0', 'nbg1', 'nbg2', 'nbg3')):
        if on[name]: f.append(f'{name}.plsz={(plsz >> (2 * i)) & 3}')
    zm = r16(regs, 0x98)
    for name, base in (('nbg0', 0x78), ('nbg1', 0x88)):
        if on[name] and (r16(regs, base) != 1 or r16(regs, base + 2) or r16(regs, base + 4) != 1 or r16(regs, base + 6)):
            f.append(f'{name}.zoom')
    scr = r16(regs, 0x9A)
    for name, sh in (('nbg0', 0), ('nbg1', 8)):
        if not on[name]: continue
        b = (scr >> sh) & 0x3F
        if b & 1: f.append(f'{name}.vcellscroll')
        if b & 2: f.append(f'{name}.linescroll.x')
        if b & 4: f.append(f'{name}.linescroll.y')
        if b & 8: f.append(f'{name}.linezoom')
    mz = r16(regs, 0x22)
    if mz & 0x1F: f.append('mosaic')
    if on['rbg0']:
        rpmd = r16(regs, 0xB0) & 3
        f.append(f'rbg0.rpmd={rpmd}')
        kt = r16(regs, 0xB4)
        if kt & 1: f.append(f'rbg0.coef.A.mode={(kt >> 2) & 3}')
        if kt & 0x100: f.append(f'rbg0.coef.B.mode={(kt >> 10) & 3}')
        if r16(regs, 0xD4) & 0xFF: f.append('rbg0.window')
    # windows
    for off, names in ((0xD0, ('nbg0', 'nbg1')), (0xD2, ('nbg2', 'nbg3')), (0xD4, ('rbg0', 'sprite')), (0xD6, ('rpw', 'ccwin'))):
        w = r16(regs, off)
        for k, name in enumerate(names):
            b = (w >> (8 * k)) & 0xFF
            if b & 0x2A: f.append(f'window.{name}' + ('.w0' if b & 2 else '') + ('.w1' if b & 8 else '') + ('.sw' if b & 0x20 else ''))
    if r16(regs, 0xD4) & 0x2A00 or r16(regs, 0xD0) & 0x2020: pass
    # line window tables
    if r16(regs, 0xD8) & 0x8000: f.append('window.w0.linetable')
    if r16(regs, 0xDC) & 0x8000: f.append('window.w1.linetable')
    spctl = r16(regs, 0xE0)
    f.append(f'sprite.type={spctl & 15:X}')
    if spctl & 0x20: f.append('sprite.mixed_rgb')
    if spctl & 0x10: f.append('sprite.window')
    sdctl = r16(regs, 0xE2)
    if sdctl & 0x13F: f.append(f'shadow.sdctl={sdctl:03X}')
    lncl = r16(regs, 0xE8)
    if lncl & 0x3F: f.append(f'linecolour.lnclen={lncl & 0x3F:02X}')
    if r16(regs, 0xAC) & 0x8000: f.append('back.per_line')
    ccctl = r16(regs, 0xEC)
    if ccctl & 0x7F:
        f.append(f'cc.enable={ccctl & 0x7F:02X}')
        f.append('cc.add' if ccctl & 0x100 else 'cc.ratio')
        if ccctl & 0x200: f.append('cc.ratio_of_second')
        if ccctl & 0x400: f.append('cc.extended')
        if ccctl & 0x40: f.append(f'cc.sprite.cond={(spctl >> 12) & 3}')
        sfcc = r16(regs, 0xEE)
        if sfcc & 0x3FF: f.append(f'cc.special.sfccmd={sfcc & 0x3FF:03X}')
    if ccctl & 0x8000: f.append('cc.gradation')
    sfpr = r16(regs, 0xEA)
    if sfpr & 0x3FF: f.append(f'priority.special.sfprmd={sfpr & 0x3FF:03X}')
    clofen = r16(regs, 0x110)
    if clofen & 0x7F:
        f.append(f'coloroffset.en={clofen & 0x7F:02X}')
        f.append(f'coloroffset.sel={r16(regs, 0x112) & 0x7F:02X}')
    return f


def vdp1_features(vram, meta):
    f = collections.Counter()
    tvmr = int(meta['tvmr']); fbcr = int(meta['fbcr'])
    f[f'tvmr={tvmr}'] += 1; f[f'fbcr={fbcr}'] += 1; f[f'ptmr={meta["ptmr"]}'] += 1
    n = 0
    for a, c in vdpsnap.vdp1_commands(vram):
        n += 1
        ctrl, link, pmod, colr = struct.unpack_from('>4H', c)
        cmd = ctrl & 15
        name = CMD.get(cmd, f'bad{cmd}')
        f[f'cmd.{name}'] += 1
        if cmd <= 7:
            if cmd <= 3:
                f[f'colour.{CMODE[(pmod >> 3) & 7] if ((pmod >> 3) & 7) < 6 else "bad"}'] += 1
                if ctrl & 0x30: f['dir.flip'] += 1
                if not pmod & 0x80: f['endcode.enabled'] += 1
                if pmod & 0x40: f['spd(transparent drawn)'] += 1
                if pmod & 0x1000: f['hss'] += 1
                if cmd == 1: f[f'scaled.zp={(ctrl >> 8) & 15}'] += 1
            f[f'calc.{CCALC[pmod & 7]}'] += 1
            if pmod & 0x8000: f['msb_on'] += 1
            if pmod & 0x100: f['mesh'] += 1
            if pmod & 0x400: f['userclip.on' + ('.outside' if pmod & 0x200 else '.inside')] += 1
            if pmod & 0x800: f['preclip.off'] += 1
    f['commands'] += n
    return f


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('list'); ap.add_argument('out'); ap.add_argument('--report')
    a = ap.parse_args()
    rows = []
    t0 = time.time()
    for line in open(a.list, encoding='utf-8'):
        line = line.rstrip('\n')
        if not line or line.startswith('#'): continue
        label, _, path = line.rpartition('\t')
        try:
            s = beetle.sections(path)
            blocks, meta = vdpsnap.from_sections(s)
        except Exception as e:
            rows.append({'label': label, 'path': path, 'error': str(e)}); continue
        scene = None
        try:
            m = beetle.be16_words(s['MAIN']['WorkRAMH'])
            gp = 0x28854 if label.startswith('S1') else 0x2A054
            g = struct.unpack_from('>I', m, gp)[0]
            if 0x06000000 <= g < 0x06100000: scene = struct.unpack_from('>H', m, g - 0x06000000 + 0x10)[0]
        except Exception:
            pass
        rows.append({'label': label, 'path': path, 'scene': scene,
                     'vdp2': vdp2_features(blocks['V2RG'], meta['cram_mode']),
                     'vdp1': dict(vdp1_features(blocks['V1RM'], meta))})
    json.dump(rows, open(a.out, 'w', encoding='utf-8'), indent=0)
    print(f'{len(rows)} states, {time.time() - t0:.0f} s')
    if a.report:
        report(rows, a.report)


def report(rows, path):
    ok = [r for r in rows if 'error' not in r]
    labels = sorted({r['label'] for r in ok})
    v2 = collections.defaultdict(collections.Counter); v1 = collections.defaultdict(collections.Counter)
    v1n = collections.defaultdict(collections.Counter)
    for r in ok:
        for k in r['vdp2']: v2[k][r['label']] += 1
        for k, n in r['vdp1'].items(): v1[k][r['label']] += 1; v1n[k][r['label']] += n
    cnt = collections.Counter(r['label'] for r in ok)
    out = ['# VDP feature survey', '', f'{len(ok)} states read ({len(rows) - len(ok)} unreadable).', '',
           '| group | states |', '|---|---|'] + [f'| {l} | {cnt[l]} |' for l in labels]
    out += ['', '## VDP2 (states using the feature, per group)', '', '| feature | ' + ' | '.join(labels) + ' |',
            '|---|' + '---|' * len(labels)]
    for k in sorted(v2): out.append(f'| {k} | ' + ' | '.join(str(v2[k][l]) for l in labels) + ' |')
    out += ['', '## VDP1 (states using it / commands using it, per group)', '', '| feature | ' + ' | '.join(labels) + ' |',
            '|---|' + '---|' * len(labels)]
    for k in sorted(v1): out.append(f'| {k} | ' + ' | '.join(f'{v1[k][l]}/{v1n[k][l]}' for l in labels) + ' |')
    open(path, 'w', encoding='utf-8').write('\n'.join(out) + '\n')


if __name__ == '__main__':
    main()
