#!/usr/bin/env python
"""gfxtour survey: one headless run of a program over a tour run, driven frame by frame through --control
(tools/pc_host.py), that follows the game's own state and takes VDP snapshots at aligned moments.

  python survey.py --exe PROGRAM --label NAME --only ID[,ID] [--side ref|new] [--align REF_LABEL] [--burst 0,2,4]
                   [--clock frame|game] [--keep] [--base DIR] [--scenes scenes.json]

The game-state key of a moment (gstate.py: segment = the scene, its visit and the combat scenes begun so far; offset =
frames since the segment began) pairs the reference's moment with the new program's in place of the frame number (two
programs do not stay frame-aligned: load times, the CPU budget, the AI's waits). --clock game would count 1ST's
game-frame counter (0x06029A18), but it reads 0 in the control reports of the programs tried (2 Dec): frames it is.
Reference side (--side ref, the default for a label starting with "ref"): snapshots at the scene list's frames (each
with --burst offsets after it); each one's key is written to keys.json. New side (--align REF_LABEL): snapshots
where the new run reaches each of the reference's keys; keys never reached are listed (a scene or combat the new
program did not show: a flag of its own in structcmp.py).
Settings: the run's own (scenes.json: disc, pad script, pokes, saves, seed, RTC) with the side's CPU budget
(`cpu_budget`, `ref_cpu_budget`) and --quick-enemy-turns 0 (a program that knows it), the same as run.py's window runs,
so the window's pictures can be taken at the same frames (shots.txt).
Out: OUT/LABEL/ID/{timeline.csv, segments.json, keys.json, sums.json, shots.txt, stdout.txt, done.txt} (+ dumps/ with
--keep: the snapshots hold the game's graphics, scratch only). Calls gate.ps1 before every run (one game at a time)."""
import argparse, json, os, re, struct, subprocess, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, '..'))
sys.dont_write_bytecode = True
from pc_host import PcHost
import vdpsum
import run as R

from gstate import WATCH, state, Segments


def run_cmd_args(a, sc, flags, side, d):
    """the program's arguments for a moment (as run.py's window run, without the window and the shots)"""
    disc = R.sub(sc['disc'], a)
    args = ['--no-save', '--input', R.sub(sc['input'], a), '--saves', os.path.join(d, 'saves'),
            '--cartridge', str(sc.get('cartridge', 0)), '--ai-vs-ai', '1', '--hang-frames', '3600']
    args += R.timing_args(sc, flags, side)
    if sc.get('pokes') and os.path.exists(R.sub(sc['pokes'], a)):
        args += ['--poke', open(R.sub(sc['pokes'], a)).read().strip()]
    elif sc.get('poke'):
        args += ['--poke', sc['poke']]
    if sc.get('seed'): args += ['--rng-seed', sc['seed']]
    return disc, args


def scene_rows(h, sc, a):
    """the scene table the run uses (X002's rows; a bank's rows through 0x06030260, as p5_story's scene_rows): row ->
    [file id, file name (an install folder's bank directory; '?' for a disc image), battle], so a segment's scene names
    its X1 file (the hook scenes list in docs/GFXTOUR.md)"""
    t = h.r32(0x06030260)
    if not (0x06000000 <= t < 0x06100000 or 0x18000000 <= t < 0x20000000): t = 0x0602F7D0
    bank = {'S1': 1, 'S2': 2}.get(sc.get('scenario'), 0)
    n = {0: 169, 1: 173, 2: 206}.get(bank, 169)
    d = h.read(t, 16 * n)
    names = {}
    disc = R.sub(sc['disc'], a)
    if os.path.isdir(disc):
        try:
            import p5_story
            names = p5_story.folder_names(disc, bank)
        except Exception as e:
            names = {}
    out = {}
    for k in range(n):
        fid, battle = struct.unpack_from('>HH', d, 16 * k + 2)
        out[k] = [f'{fid:#x}', names.get(fid, '?'), battle]
    return out


def survey_one(a, sc, side):
    d = os.path.join(a.out, a.label, sc['id'])
    os.makedirs(os.path.join(d, 'saves'), exist_ok=True)
    for f in os.listdir(d):
        if f in ('timeline.csv', 'segments.json', 'keys.json', 'sums.json', 'shots.txt', 'done.txt'): os.remove(os.path.join(d, f))
    dd = os.path.join(d, 'dumps'); os.makedirs(dd, exist_ok=True)
    tmp = os.path.join(a.base, 'tmp'); os.makedirs(tmp, exist_ok=True)
    env = dict(os.environ, TMP=tmp, TEMP=tmp)
    prog = R.sub(sc.get('exe_' + a.label, ''), a) or a.exe
    flags = R.known_flags(prog)
    if sc.get('save'):
        subprocess.run([prog, '--saves', os.path.join(d, 'saves'), '--import-saves', R.sub(sc['save'], a)],
                       env=env, stdout=open(os.path.join(d, 'import.txt'), 'w'), stderr=subprocess.STDOUT)
    disc, args = run_cmd_args(a, sc, flags, side, d)
    burst = [int(x) for x in a.burst.split(',') if x != '']
    grid = sorted(int(x) for x in re.split('[,]', sc['shots']) if x)
    want_frames, want_keys = set(), {}
    if side == 'ref':
        for f in grid:
            for b in burst: want_frames.add(f + b)
        last = max(want_frames) + 2
    else:
        rk = json.load(open(os.path.join(a.out, a.align, sc['id'], 'keys.json')))
        for fr, k in rk.items():
            want_keys.setdefault(k['seg'], {})[k['goff'] if a.clock == 'game' else k['off']] = int(fr)
        rlast = max(int(f) for f in rk) if rk else 1000
        last = int(rlast * 1.25) + 3000
    args = ['--frames', str(last)] + args
    if not a.no_gate: R.gate(2)
    t0 = time.time()
    h = PcHost(prog, disc, d, args=args, watch=WATCH, env=env)
    segs = Segments()
    keys, sums, tl = {}, {}, []
    lastrow = None
    pending = []                                             # snapshots asked for at the last stop: summarised now
    v_ok = None
    rows = None
    while h.alive:
        for (fr, path, k) in pending:
            if v_ok is None:
                v_ok = os.path.exists(path)
                if not v_ok: print(f'  {a.label} {sc["id"]}: the program has no `v` command; using `d`', flush=True)
            if not os.path.exists(path): continue
            try: sums[str(fr)] = dict(k, sum=vdpsum.summarise(path))
            except Exception as e: sums[str(fr)] = dict(k, error=str(e))
            if not a.keep:
                os.remove(path)
                for ext in ('.l.bin', '.h.bin'):
                    q = path[:-5] + ext
                    if os.path.exists(q): os.remove(q)
        pending = []
        st = state(h.snap)
        seg, off, goff = segs.step(h.frame, h.gf, st)
        if rows is None and h.frame >= last - 3:
            rows = scene_rows(h, sc, a)
        row = (st['scene'], st['combat'], st['round'], st['v2'])
        if row != lastrow:
            tl.append((h.frame, h.gf, seg, off, goff) + row); lastrow = row
        take = None
        if side == 'ref':
            if h.frame in want_frames: take = h.frame
        else:
            m = want_keys.get(seg)
            if m is not None:
                rf = m.get(goff if a.clock == 'game' else off)
                if rf is not None: take = rf
        if take is not None:
            k = dict(seg=seg, off=off, goff=goff, frame=h.frame, gf=h.gf, ref_frame=take, **st,
                     seg_course=segs.list[-1]['course'], seg_rng=segs.list[-1]['rng'])
            keys[str(h.frame)] = k
            path = os.path.join(dd, f'f{h.frame:05d}.vdps')
            if v_ok is False: h._cmd(f'd {path[:-5]}')
            else: h._cmd(f'v {path}')
            pending.append((h.frame, path, k))
            if side == 'new':                                  # a key is taken once
                del want_keys[seg][goff if a.clock == 'game' else off]
        h.run(1)
    for (fr, path, k) in pending:
        if os.path.exists(path): sums[str(fr)] = dict(k, sum=vdpsum.summarise(path))
    secs = time.time() - t0
    with open(os.path.join(d, 'timeline.csv'), 'w') as f:
        f.write('frame,game_frame,segment,offset,game_offset,scene,combat,round,vdp2_tvmd_bgon_chcta_chctb\n')
        for r in tl: f.write(','.join(str(x) for x in r) + '\n')
    json.dump(segs.list, open(os.path.join(d, 'segments.json'), 'w'), indent=0)
    json.dump(keys, open(os.path.join(d, 'keys.json'), 'w'), indent=0)
    json.dump(sums, open(os.path.join(d, 'sums.json'), 'w'))
    if rows: json.dump(rows, open(os.path.join(d, 'scene_rows.json'), 'w'), indent=0)
    open(os.path.join(d, 'shots.txt'), 'w').write(','.join(sorted(keys, key=int)) + '\n')
    missed = sum(len(v) for v in want_keys.values()) if side == 'new' else 0
    if side == 'new':
        json.dump({s: sorted(v.values()) for s, v in want_keys.items() if v}, open(os.path.join(d, 'missed.json'), 'w'))
    open(os.path.join(d, 'done.txt'), 'w').write(
        f'exit {h.exit}\nseconds {secs:.0f}\nframes {h.frame}\nsnapshots {len(sums)}\nmissed {missed}\nside {side}\n'
        f'args {" ".join(args)}\n')
    print(f'{a.label} {sc["id"]} ({side}): exit {h.exit}, {h.frame} frames, {len(sums)} snapshots, '
          f'{missed} keys not reached, {secs:.0f} s', flush=True)


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--exe', required=True); p.add_argument('--label', required=True)
    p.add_argument('--only', required=True); p.add_argument('--side', choices=('ref', 'new'))
    p.add_argument('--align', help='the reference label whose keys this run takes snapshots at (side new)')
    p.add_argument('--burst', default='0,2,4'); p.add_argument('--clock', choices=('frame', 'game'), default='frame')
    p.add_argument('--keep', action='store_true', help='keep the snapshots (dumps/)')
    p.add_argument('--scenes', default=os.path.join(HERE, 'scenes.json'))
    p.add_argument('--install', default='', help='the install folder the S1/S2 runs start from ({install} in scenes.json); default release_test\\smoke_us')
    p.add_argument('--base', default=os.path.join(R.WORK, r'sf3pc\v2\gfxtour'))
    p.add_argument('--out', default=''); p.add_argument('--no-gate', action='store_true')
    a = p.parse_args()
    a.out = a.out or os.path.join(a.base, 'survey')
    side = a.side or ('ref' if a.label.startswith('ref') else 'new')
    if side == 'new' and not a.align: sys.exit('--align REF_LABEL for the new side')
    scenes = json.load(open(a.scenes))['moments']
    only = [x for x in a.only.split(',') if x]
    for sc in scenes:
        if not any(sc['id'] == o or sc['id'].startswith(o + '_') or sc.get('group') == o for o in only): continue
        try: survey_one(a, sc, side)
        except Exception as e:
            import traceback; traceback.print_exc()
            print(f'{a.label} {sc["id"]}: FAILED {e}', flush=True)


if __name__ == '__main__': main()
