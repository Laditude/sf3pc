#!/usr/bin/env python
"""gfxtour structural check: two surveys (survey.py: headless, VDP snapshots at aligned moments) compared moment by
moment, as numbers (vdpsum.py's VDP1 list and VDP2 layer summaries). No window, no pictures.

  python structcmp.py REF_LABEL NEW_LABEL [--only ID,...] [--base DIR] [--out REPORT.txt] [--csv FILE]

A moment = one of the scene list's frames on the reference (with its burst: the frames after it, survey.py --burst);
the new program's snapshots are those taken where it reached the same game-state keys (gstate.py). A finding
(vdpsum.compare: V1COUNT, V1GROUP, V2SETUP, V2MAP, V2COLOUR) is FLAGGED for a moment when it holds in at least
PERSIST of the moment's snapshots (all of them when fewer); one-snapshot findings are listed as "single".
UNREACHED: moments whose keys the new program never reached (survey.py's missed.json: a scene or combat scene
missing or shorter on the new program, or the game's course parted).
COURSE: a combat segment whose start has another battle action or turn on the new program (gstate's `course`: the AI
chose otherwise, so it is another combat and another picture): its findings are listed, not flagged. (A program whose
survey has no course data, made before 2 Dec 19:00, is never COURSE.)
Prints a per-run summary and the flagged moments; exit 0 always (a report, not a gate)."""
import argparse, csv, json, os, sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.dont_write_bytecode = True
import vdpsum

PERSIST = 2
REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
PROJECT = os.path.normpath(os.environ.get('SF3_PROJECT') or os.path.join(REPO, '..'))   # as tools/m2_runs.py
WORK = os.environ.get('SF3_WORK', os.path.join(PROJECT, 'Work'))


def finding_id(kind, text):
    """the part of a finding that must repeat across a moment's snapshots: the kind and the layer (V2) or the group"""
    if kind.startswith('V2'): return kind + ':' + text.split(':')[0]
    return kind


def compare_run(rdir, ndir, scenes_shots):
    rs = json.load(open(os.path.join(rdir, 'sums.json')))
    ns = json.load(open(os.path.join(ndir, 'sums.json')))
    parted = course_check(rdir, ndir)
    grid = sorted(scenes_shots)
    def moment_of(fr):
        m = None
        for g in grid:
            if g <= fr: m = g
            else: break
        return m
    moments = {}
    for nf, nk in ns.items():
        rf = str(nk['ref_frame'])
        if rf not in rs or 'sum' not in rs[rf] or 'sum' not in nk: continue
        f = vdpsum.compare(rs[rf]['sum'], nk['sum'])
        moments.setdefault(moment_of(int(rf)), []).append((int(rf), int(nf), nk['seg'], nk['off'], f,
                                                          rs[rf]['sum']['v1']['n'], nk['sum']['v1']['n']))
    missed = {}
    mp = os.path.join(ndir, 'missed.json')
    if os.path.exists(mp):
        for seg, frs in json.load(open(mp)).items():
            for fr in frs: missed.setdefault(moment_of(fr), []).append((fr, seg))
    rows, flagged = [], []
    for m in sorted(set(moments) | set(missed), key=lambda x: (x is None, x)):
        snaps = sorted(moments.get(m, []))
        need = min(PERSIST, len(snaps)) if snaps else 0
        cnt, texts = {}, {}
        for (rf, nf, seg, off, f, n1, n2) in snaps:
            for kind, text in f:
                if kind is None: continue
                i = finding_id(kind, text)
                cnt[i] = cnt.get(i, 0) + 1
                texts.setdefault(i, text)
        flags = sorted(i for i, c in cnt.items() if need and c >= need)
        singles = sorted(i for i, c in cnt.items() if not (need and c >= need))
        mi = missed.get(m, [])
        if mi and len(mi) >= max(1, len(snaps)): flags.append('UNREACHED')
        seg = snaps[0][2] if snaps else (mi[0][1] if mi else '')
        course = ''
        if parted(seg):
            course = 'COURSE'
            if flags: flags = []                              # the course parted: listed, not flagged
        r = dict(moment=m, seg=seg, snaps=len(snaps), missed=len(mi), course=course,
                 new_frames=' '.join(str(s[1]) for s in snaps), v1_ref=' '.join(str(s[5]) for s in snaps),
                 v1_new=' '.join(str(s[6]) for s in snaps), flags=' '.join(flags), singles=' '.join(singles),
                 detail=' | '.join(texts[i] for i in flags if i in texts))
        if course: r['singles'] = ' '.join(sorted(cnt))
        rows.append(r)
        if flags: flagged.append(r)
    return rows, flagged


def course_check(rdir, ndir):
    """seg -> True when the course parted there: a combat segment (cN, N >= 1) whose start has another battle action or
    turn on the new program than on the reference (another combat, so another picture: not a fault)"""
    def load(d):
        p = os.path.join(d, 'segments.json')
        return {s['seg']: s for s in json.load(open(p))} if os.path.exists(p) else {}
    rs, ns = load(rdir), load(ndir)
    def parted(seg):
        if not seg or seg.endswith('/c0'): return False
        a, b = rs.get(seg), ns.get(seg)
        if not a or not b or not a.get('course') or not b.get('course'): return False
        return a['course'] != b['course']
    return parted


def main():
    p = argparse.ArgumentParser()
    p.add_argument('ref'); p.add_argument('new'); p.add_argument('--only', default='')
    p.add_argument('--base', default=os.path.join(WORK, r'sf3pc\v2\gfxtour'))
    p.add_argument('--scenes', default=os.path.join(HERE, 'scenes.json'))
    p.add_argument('--out'); p.add_argument('--csv'); p.add_argument('--width', type=int, default=400)
    a = p.parse_args()
    scenes = {s['id']: s for s in json.load(open(a.scenes))['moments']}
    sdir = os.path.join(a.base, 'survey')
    only = [x for x in a.only.split(',') if x]
    lines, allrows = [f'gfxtour structcmp: new {a.new} against ref {a.ref} (survey {sdir})'], []
    for rid in sorted(os.listdir(os.path.join(sdir, a.new))):
        if only and rid not in only: continue
        rdir, ndir = os.path.join(sdir, a.ref, rid), os.path.join(sdir, a.new, rid)
        if not os.path.exists(os.path.join(ndir, 'sums.json')): continue
        if not os.path.exists(os.path.join(rdir, 'sums.json')):
            lines.append(f'{rid}: no reference survey'); continue
        grid = [int(x) for x in scenes[rid]['shots'].split(',')]
        rows, flagged = compare_run(rdir, ndir, grid)
        for r in rows: r['run'] = rid
        allrows += rows
        n = len(rows)
        kinds = {}
        for r in flagged:
            for k in r['flags'].split():
                kinds[k.split(':')[0]] = kinds.get(k.split(':')[0], 0) + 1
        parted = [r for r in rows if r['course']]
        lines.append(f'{rid}: {n} moments, {len(flagged)} flagged ' +
                     (('(' + ', '.join(f'{k} {v}' for k, v in sorted(kinds.items())) + ')') if kinds else '') +
                     f'; {len(parted)} where the course parted (another combat on the new program: not compared)')
        for r in flagged:
            lines.append(f'    {r["moment"]:>6} {r["seg"]:<16} new {r["new_frames"]:<20} v1 {r["v1_ref"]} -> {r["v1_new"]}: '
                         f'{r["flags"]}')
            if r['detail']: lines.append(f'           {r["detail"][:a.width]}')
        for r in parted:
            lines.append(f'    {r["moment"]:>6} {r["seg"]:<16} COURSE (findings there: {r["singles"] or "none"})')
    text = '\n'.join(lines)
    print(text)
    if a.out: open(a.out, 'w').write(text + '\n')
    if a.csv and allrows:
        with open(a.csv, 'w', newline='') as fh:
            w = csv.DictWriter(fh, fieldnames=['run'] + [k for k in allrows[0] if k != 'run']); w.writeheader(); w.writerows(allrows)


if __name__ == '__main__': main()
