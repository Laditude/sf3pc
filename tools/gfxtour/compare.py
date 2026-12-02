#!/usr/bin/env python
"""gfxtour pixel check: the window pictures of a new program against a reference program's, paired by the game's state.

  python compare.py REF_DIR NEW_DIR [--surveys REF_LABEL,NEW_LABEL] [--ref-survey LABEL] [--new-survey LABEL]
                    [--only ID,...] [--pics DIR] [--csv FILE] [--out REPORT.txt] [--tol 3]

REF_DIR / NEW_DIR = runs\\LABEL\\SET (run.py's: one folder per run id, pictures in shots\\, the game-state log logic.bin).
Pairing (gstate.py): each picture's moment is (segment, offset): the scene and its visit, the combat scenes begun so far,
frames since the segment began. A new picture is paired with the reference picture of the same segment whose offset is
nearest, within --tol frames; none: the picture is "unpaired" (the new program did not reach that moment, or no
reference picture is near it). A run made without a logic log takes the timeline of a survey (--ref-survey /
--new-survey LABEL: survey.py's run of the same program with the same settings, survey\\LABEL\\ID\\segments.json).
A moment = one frame of the scene list on the reference with its burst (run.py --burst: the frames after it); its
pictures are compared one pair at a time and the findings must persist over the moment's pictures.
Flags (numbers on a 320-wide copy, 8 x 8 blocks; the speckle on a 640-wide copy, 16 x 16 blocks):
  REGION   blocks whose mean colour difference from the reference (every channel, the best of the 9 one-dot shifts, so a
           sub-dot move does not count) is >= PIX_T and >= SELF_K x the reference's own change over its burst (the
           largest difference between its neighbouring burst pictures in that block: a film or a fast pan changes by
           itself), in a connected region of >= REGION_MIN blocks, in at least PERSIST of the moment's pairs (the blocks
           may move by one between pairs). In any colour: a dark sea where a deck should be counts as much as black.
  SPECKLE  blocks whose neighbouring-dot difference is far above the reference's (>= SPECK_ABS and >= SPECK_REL x the
           reference's 3 x 3 neighbourhood), >= SPECK_BLOCKS connected, persistent as above.
  WHOLE    more than WHOLE_FRAC of the blocks differ: another picture altogether (the course parted, a fade at another
           moment, or a fault that changes everything); listed apart, not as a region.
  CONTENT  (--surveys: the headless surveys of the same two programs, whose snapshots sit at the same keys) a shown
           VDP2 bitmap layer holds other picture data on the new program at that key (vdpsum `pic`): another film
           frame or backdrop, so the pixels may differ without a fault; the moment's flags are listed under CONTENT.
           A palette fault keeps the picture data (the speckle) and a missing VDP1 part touches no layer (the deck).
--pics: one picture per file (a caption bar, the flagged blocks boxed); the new and its reference as separate files."""
import argparse, csv, glob, json, os, re, sys
import numpy as np
from PIL import Image, ImageDraw
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.dont_write_bytecode = True
import gstate

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
PROJECT = os.path.normpath(os.environ.get('SF3_PROJECT') or os.path.join(REPO, '..'))   # as tools/m2_runs.py
WORK = os.environ.get('SF3_WORK', os.path.join(PROJECT, 'Work'))
PIX_T = 14.0              # tuned 2 Dec: the S3 ship's dark deck against the dark sea is 15-30 per block
SELF_K = 2.0
REGION_MIN = 6
PERSIST = 2
WHOLE_FRAC = 0.5
BLOCK = 16
SPECK_ABS = 22.0
SPECK_REL = 2.5
SPECK_BLOCKS = 12


def load(path, w):
    im = Image.open(path).convert('RGB')
    if im.size[0] != w:
        im = im.resize((w, round(im.size[1] * w / im.size[0])), Image.BOX)
    return np.asarray(im, dtype=np.float32)


def region_mask(new, ref):
    """8 x 8 blocks of the 320-wide copies whose mean colour difference (best one-dot shift) is >= PIX_T"""
    h = min(new.shape[0], ref.shape[0]); w = min(new.shape[1], ref.shape[1])
    n, r = new[:h, :w], ref[:h, :w]
    rp = np.pad(r, ((1, 1), (1, 1), (0, 0)), mode='edge')
    best = None
    for dy in (0, 1, 2):
        for dx in (0, 1, 2):
            d = np.abs(n - rp[dy:dy + h, dx:dx + w]).mean(axis=2)
            best = d if best is None else np.minimum(best, d)
    bh, bw = h // 8, w // 8
    blk = best[:bh * 8, :bw * 8].reshape(bh, 8, bw, 8).mean(axis=(1, 3))
    return blk >= PIX_T, blk


def hf_blocks(img):
    g = img.mean(axis=2)
    s = np.abs(np.diff(g, axis=1))[:-1, :] + np.abs(np.diff(g, axis=0))[:, :-1]
    h = (s.shape[0] // BLOCK) * BLOCK; w = (s.shape[1] // BLOCK) * BLOCK
    return s[:h, :w].reshape(h // BLOCK, BLOCK, w // BLOCK, BLOCK).mean(axis=(1, 3))


def speckle_mask(new, ref):
    hn, hr = hf_blocks(new), hf_blocks(ref)
    h = min(hn.shape[0], hr.shape[0]); w = min(hn.shape[1], hr.shape[1])
    hn, hr = hn[:h, :w], hr[:h, :w]
    pr = np.pad(hr, 1, mode='edge')
    hm = np.max([pr[i:i + h, j:j + w] for i in range(3) for j in range(3)], axis=0)
    return (hn >= SPECK_ABS) & (hn >= SPECK_REL * hm)


def dilate1(m):
    p = np.pad(m, 1)
    return np.any([p[i:i + m.shape[0], j:j + m.shape[1]] for i in range(3) for j in range(3)], axis=0)


def components(m):
    """4-connected components: list of (size, y0, y1, x0, x1), largest first"""
    seen = np.zeros_like(m, dtype=bool)
    out = []
    H, W = m.shape
    for y in range(H):
        for x in range(W):
            if m[y, x] and not seen[y, x]:
                st, n, y0, y1, x0, x1 = [(y, x)], 0, y, y, x, x
                seen[y, x] = True
                while st:
                    cy, cx = st.pop(); n += 1
                    y0, y1, x0, x1 = min(y0, cy), max(y1, cy), min(x0, cx), max(x1, cx)
                    for ny, nx in ((cy + 1, cx), (cy - 1, cx), (cy, cx + 1), (cy, cx - 1)):
                        if 0 <= ny < H and 0 <= nx < W and m[ny, nx] and not seen[ny, nx]:
                            seen[ny, nx] = True; st.append((ny, nx))
                out.append((n, y0, y1, x0, x1))
    return sorted(out, reverse=True)


def persistent(masks):
    """blocks set in at least PERSIST of the masks (each widened by one block); one mask: itself"""
    if len(masks) == 1: return masks[0]
    h = min(m.shape[0] for m in masks); w = min(m.shape[1] for m in masks)
    cnt = sum(dilate1(m[:h, :w]).astype(np.int32) for m in masks)
    anyraw = np.any([m[:h, :w] for m in masks], axis=0)
    return (cnt >= min(PERSIST, len(masks))) & anyraw


def shots_of(d):
    out = {}
    for f in sorted(glob.glob(os.path.join(d, 'shots', '*.png'))):
        m = re.search(r'_f(\d+)_', os.path.basename(f))
        if m: out[int(m.group(1))] = f
    return out


def caption(path, out, text, boxes=(), scale_blocks=8, base_w=320):
    im = Image.open(path).convert('RGB')
    s = im.size[0] / base_w
    dr = ImageDraw.Draw(im)
    for (n, y0, y1, x0, x1) in boxes:
        dr.rectangle([x0 * scale_blocks * s, y0 * scale_blocks * s, (x1 + 1) * scale_blocks * s - 1,
                      (y1 + 1) * scale_blocks * s - 1], outline=(255, 0, 0), width=2)
    bar = Image.new('RGB', (im.size[0], 28), (20, 20, 20))
    ImageDraw.Draw(bar).text((6, 7), text, fill=(255, 255, 255))
    res = Image.new('RGB', (im.size[0], im.size[1] + 28))
    res.paste(bar, (0, 0)); res.paste(im, (0, 28))
    os.makedirs(os.path.dirname(out), exist_ok=True)
    res.save(out)


def content_check(a, rid):
    """(seg, off) -> '' or the shown VDP2 bitmap layer whose picture data differ between the two programs' surveys at
    that key (--surveys REF_LABEL,NEW_LABEL); None without surveys"""
    if not a.surveys: return None
    rl, nl = a.surveys.split(',')
    pr, pn = (os.path.join(a.base, 'survey', l, rid, 'sums.json') for l in (rl, nl))
    if not (os.path.exists(pr) and os.path.exists(pn)): return None
    rs, ns = json.load(open(pr)), json.load(open(pn))
    nkey = {}
    for v in ns.values():
        if 'sum' in v: nkey[(v['seg'], v['off'])] = v
    def check(seg, off):
        v = None
        for d in (0, 1, -1, 2, -2):
            v = nkey.get((seg, off + d))
            if v: break
        if not v: return ''
        r = rs.get(str(v['ref_frame']))
        if not r or 'sum' not in r: return ''
        for L, x in r['sum']['v2']['layers'].items():
            y = v['sum']['v2']['layers'].get(L, {})
            if x.get('on') and x.get('shown') and x.get('bitmap') and y.get('bitmap') and x.get('pic') != y.get('pic'):
                return f'{L} bitmap {x.get("pic")} -> {y.get("pic")}'
        return ''
    return check


def main():
    p = argparse.ArgumentParser()
    p.add_argument('ref'); p.add_argument('new')
    p.add_argument('--surveys', default='', help='REF_LABEL,NEW_LABEL: the two programs\' surveys (the CONTENT check)')
    p.add_argument('--ref-survey', default=''); p.add_argument('--new-survey', default='')
    p.add_argument('--base', default=os.path.join(WORK, r'sf3pc\v2\gfxtour'))
    p.add_argument('--scenes', default=os.path.join(HERE, 'scenes.json'))
    p.add_argument('--tol', type=int, default=3)
    p.add_argument('--out'); p.add_argument('--csv'); p.add_argument('--pics'); p.add_argument('--only', default='')
    p.add_argument('--max-pics', type=int, default=3, help='moments written per run and flag kind')
    a = p.parse_args()
    scenes = {s['id']: s for s in json.load(open(a.scenes))['moments']}
    only = [x for x in a.only.split(',') if x]
    ids = sorted(x for x in os.listdir(a.new) if os.path.isdir(os.path.join(a.new, x, 'shots')))
    lines, rows = [f'gfxtour compare: new {a.new}\n                 ref {a.ref}'], []
    for rid in ids:
        if only and rid not in only: continue
        rdir, ndir = os.path.join(a.ref, rid), os.path.join(a.new, rid)
        ns, rs = shots_of(ndir), shots_of(rdir)
        if not rs: lines.append(f'{rid}: no reference pictures'); continue
        sv = lambda lab: os.path.join(a.base, 'survey', lab, rid) if lab else None
        tr, tn = gstate.timeline_of(rdir, sv(a.ref_survey)), gstate.timeline_of(ndir, sv(a.new_survey))
        if tr is None or tn is None:
            lines.append(f'{rid}: no game-state timeline for the {"reference" if tr is None else "new"} pictures '
                         '(a run without logic.bin needs --ref-survey / --new-survey)')
            continue
        grid = sorted(int(x) for x in scenes[rid]['shots'].split(',')) if rid in scenes else sorted(rs)
        def moment_of(fr):
            m = grid[0]
            for g in grid:
                if g <= fr: m = g
                else: break
            return m
        rkey = {}
        for fr, f in rs.items():
            seg, off = tr.at(fr)
            if seg: rkey.setdefault(seg, []).append((off, fr, f))
        moments, unpaired = {}, 0
        for fr, f in sorted(ns.items()):
            seg, off = tn.at(fr)
            cand = [(abs(o - off), rf, rfile) for (o, rf, rfile) in rkey.get(seg, [])]
            if not cand or min(cand)[0] > a.tol:
                unpaired += 1
                rows.append(dict(run=rid, frame=fr, seg=seg, off=off, ref_frame='', moment='', region_blocks='',
                                 speckle_blocks='', whole='', file=f, ref_file=''))
                continue
            dist, rf, rfile = min(cand)
            moments.setdefault(moment_of(rf), []).append((fr, f, rf, rfile, seg, off))
        content = content_check(a, rid)
        parted = None
        if a.surveys:
            import structcmp
            rl, nl = a.surveys.split(',')
            parted = structcmp.course_check(os.path.join(a.base, 'survey', rl, rid), os.path.join(a.base, 'survey', nl, rid))
        flagged = {'REGION': [], 'SPECKLE': [], 'WHOLE': [], 'CONTENT': [], 'COURSE': []}
        for m, pairs in sorted(moments.items()):
            if parted and parted(pairs[0][4]):                  # another combat on the new program: not compared
                flagged['COURSE'].append((m, pairs, [], 'the battle action or turn differs at this combat\'s start'))
                continue
            rm, sm, wh = [], [], 0
            refs = sorted({(rf, rfile) for (fr, f, rf, rfile, seg, off) in pairs})
            rimg = {rf: load(rfile, 320) for rf, rfile in refs}
            noise = np.zeros((30, 40), np.float32)
            if len(refs) > 1:                                  # the reference's own change over its burst
                ks = [rf for rf, _ in refs]
                noise = np.max([region_mask(rimg[ks[i]], rimg[ks[i + 1]])[1] for i in range(len(ks) - 1)], axis=0)
            for (fr, f, rf, rfile, seg, off) in pairs:
                _, blk = region_mask(load(f, 320), rimg[rf])
                nz = noise[:blk.shape[0], :blk.shape[1]]
                bad = (blk >= PIX_T) & (blk >= SELF_K * nz)
                spk = speckle_mask(load(f, 640), load(rfile, 640))
                whole = bad.mean() > WHOLE_FRAC
                wh += whole
                rm.append(bad); sm.append(spk)
                rows.append(dict(run=rid, frame=fr, seg=seg, off=off, ref_frame=rf, moment=m,
                                 region_blocks=int(bad.sum()), speckle_blocks=int(spk.sum()), whole=int(whole),
                                 file=f, ref_file=rfile))
            need = min(PERSIST, len(pairs))
            found = []
            if wh >= need:
                found.append(('WHOLE', (m, pairs, [], int(np.mean([x.mean() for x in rm]) * 100))))
            else:
                regs = [c for c in components(persistent(rm)) if c[0] >= REGION_MIN]
                if regs: found.append(('REGION', (m, pairs, regs, regs[0][0])))
                sregs = [c for c in components(persistent(sm)) if c[0] >= SPECK_BLOCKS]
                if sregs: found.append(('SPECKLE', (m, pairs, sregs, sregs[0][0])))
            why = [content(seg, off) for (fr, f, rf, rfile, seg, off) in pairs] if content else []
            why = [w for w in why if w]
            if found and why:                                   # other picture data in a VDP2 bitmap: not a fault
                kinds = '+'.join(k for k, _ in found)
                m0, p0, r0, s0 = found[0][1]
                flagged['CONTENT'].append((m0, p0, r0, f'{kinds} ({why[0]})'))
                continue
            for k, item in found: flagged[k].append(item)
        lines.append(f'{rid}: {len(ns)} pictures, {len(moments)} moments paired, {unpaired} pictures unpaired; '
                     f'REGION {len(flagged["REGION"])}, SPECKLE {len(flagged["SPECKLE"])}, WHOLE {len(flagged["WHOLE"])}'
                     f'; CONTENT {len(flagged["CONTENT"])}, COURSE {len(flagged["COURSE"])} (not faults)' + ('' if content else ' (no surveys: no CONTENT check)'))
        for kind in ('REGION', 'SPECKLE', 'WHOLE', 'CONTENT', 'COURSE'):
            for (m, pairs, regs, score) in flagged[kind]:
                fr, f, rf, rfile, seg, off = pairs[0]
                lines.append(f'    {kind:<7} moment {m:>6} {seg}+{off} (new {",".join(str(x[0]) for x in pairs)}; ref '
                             f'{",".join(str(x[2]) for x in pairs)}): ' +
                             (f'{score}' if kind in ('CONTENT', 'COURSE') else f'{score}% of blocks differ' if kind == 'WHOLE'
                              else f'largest {score} blocks, {len(regs)} regions'))
            if a.pics and kind not in ('CONTENT', 'COURSE'):
                for (m, pairs, regs, score) in sorted(flagged[kind], key=lambda x: -x[3])[:a.max_pics]:
                    fr, f, rf, rfile, seg, off = pairs[0]
                    bs, bw = (8, 320) if kind != 'SPECKLE' else (BLOCK, 640)
                    base = os.path.join(a.pics, f'{rid}_{kind.lower()}_m{m}')
                    caption(f, base + '_1new.png', f'NEW | {rid} frame {fr} = {seg}+{off} | {kind} {score}',
                            boxes=regs[:8], scale_blocks=bs, base_w=bw)
                    caption(rfile, base + '_2ref.png', f'REFERENCE | {rid} frame {rf}, the same moment ({seg})',
                            boxes=regs[:8], scale_blocks=bs, base_w=bw)
    text = '\n'.join(lines)
    print(text)
    if a.out: open(a.out, 'w').write(text + '\n')
    if a.csv and rows:
        with open(a.csv, 'w', newline='') as fh:
            w = csv.DictWriter(fh, fieldnames=list(rows[0])); w.writeheader(); w.writerows(rows)


if __name__ == '__main__': main()
