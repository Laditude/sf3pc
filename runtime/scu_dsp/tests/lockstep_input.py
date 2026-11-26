"""Lockstep from power-on WITH pad input (the PC program against Beetle), for runs that go past the title: the PC runs
an --input script; Beetle gets the same presses at the same game moments, not at the same frame numbers (Beetle's boot
and CD loads take other frame counts than the PC's). The logs are p0/tools/lockstep_pc.py's, compared by its compare.

    python -I lockstep_input.py seed DISC.cue OUT.seed              Beetle, no input, to the start-up's rolls: SGL's
                                                                    random state there (lockstep_pc.py beetle's rule)
    python -I lockstep_input.py pc EXE DISC.cue SCRIPT OUTDIR --frames N --seed SEED
        the PC headless with the script and the seed: OUTDIR/pc.logic (lockstep's ranges) and OUTDIR/anchors.json
    python -I lockstep_input.py beetle DISC.cue OUTDIR [--frames N]
        Beetle from power-on, the presses of OUTDIR/anchors.json: OUTDIR/emu.logic
    python -I p0/tools/lockstep_pc.py compare OUTDIR/emu.logic OUTDIR/pc.logic

A press's anchor: the state at the end of the frame before it (lockstep's logic ranges, a few module words and the
current message id) and which entry of that state it is, and the frames (V-blanks)
from that entry to the press (1ST's game-frame counter does not run on the title and menus). Beetle presses when it
reaches the same state entry and as many frames into it (plus --margin), for as many frames. pc.logic is the PC's
log cut to lockstep's ranges.
"""
import os, sys, json, struct, argparse, subprocess
HERE = os.path.dirname(os.path.abspath(__file__))
PROJECT = os.path.normpath(os.path.join(HERE, '..', '..', '..', '..'))
REPO = os.path.normpath(os.path.join(HERE, '..', '..', '..'))
SF3SYNC = os.environ.get('SF3SYNC_ROOT', os.path.join(PROJECT, 'SF3Sync', 'sf3sync'))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(SF3SYNC, 'emu'))
sys.path.insert(0, os.path.join(REPO, 'p0', 'tools'))
import lockstep_pc as LP                                      # its log format, LOGIC, SEED_FN, SGL_RANDOM, POKE_CORE
from lockstep import LOGIC

GFC = (0x06029A18, 4)
JOBS = 0x06029A00                                             # 1ST's DSP jobs: 32 of 28 bytes (+4 kind, +8 state, +24 calls)
# besides lockstep's ranges, the first words of the modules' load areas that only ever hold module code (X002, X003,
# X005, the 0x06088000 overlays, X001), so the end of a screen's loading shows, and the message shown (sf3sync
# emu/story_run.py's MSG). The other load areas also serve as stream buffers (the movie, 0x0609D800 in Gabriel's
# room) whose bytes differ between the two sides; without any module words the title's Start came during the movie
MODULES = [(a, 16) for a in (0x0602A000, 0x06036800, 0x0603C900, 0x06088000, 0x060F6000)] + [(0x06023B04, 4)]
RANGES = list(LOGIC) + MODULES + [GFC]
NL = sum(n for _, n in LOGIC)
NA = NL + sum(n for _, n in MODULES)
# Saturn buttons -> the libretro pad (the project's Beetle map: RetroPad B = Saturn A, A = B, R = C, Y = X, X = Y, L = Z)
RETRO = {'UP': 4, 'DOWN': 5, 'LEFT': 6, 'RIGHT': 7, 'START': 3, 'A': 0, 'B': 8, 'C': 11, 'X': 1, 'Y': 9, 'Z': 10,
         'L': 12, 'R': 13}


def read_script(path):
    steps = []
    for line in open(path, encoding='utf-8'):
        line = line.split('#')[0].strip()
        if not line: continue
        f = line.split(None, 1)
        a, _, b = f[0].partition('-')
        first, last = int(a), int(b or a)
        names = [x for x in f[1].replace('+', ' ').split() if x.upper() not in ('-', 'NONE')] if len(f) > 1 else []
        steps.append((first, last, [x.upper() for x in names]))
    return steps


def cmd_pc(a):
    os.makedirs(a.outdir, exist_ok=True)
    full = os.path.join(a.outdir, 'pc_full.logic')
    ranges = ','.join(f'{x:08X}:{m:X}' for x, m in RANGES)
    cmd = [os.path.abspath(a.exe), a.disc, '--headless', '--frames', str(a.frames), '--logic-log', full, '--logic',
           ranges, '--input', a.script]
    if a.seed: cmd += ['--rng-seed', a.seed]
    if a.poke: cmd += ['--poke', a.poke]
    # saves: an empty folder of the run's own and no backup cartridge, as Beetle has with a fresh disc name (the
    # default folder is the player's own)
    import shutil
    sv = os.path.join(a.outdir, 'saves')
    shutil.rmtree(sv, ignore_errors=True); os.makedirs(sv)
    cmd += ['--saves', sv, '--cartridge', '0']
    if a.dump_at: cmd += ['--dump-at', a.dump_at, '--dump', os.path.join(a.outdir, 'pc')]
    env = dict(os.environ)
    if a.dsp_log: env['SF3PC_DSP_LOG'] = a.dsp_log
    if a.reuse and os.path.exists(full):
        r = subprocess.CompletedProcess(cmd, 0, '', '')
    else:
        r = subprocess.run(cmd, capture_output=True, text=True, env=env)
        open(os.path.join(a.outdir, 'pc_stdout.txt'), 'w').write(r.stdout + r.stderr)
    rngs, recs = LP.read_log(full)
    # pc.logic: lockstep's ranges only, a record when they change
    with open(os.path.join(a.outdir, 'pc.logic'), 'wb') as out:
        LP.write_header(out, LOGIC)
        last = None
        for fr, gf, b in recs:
            if b[:NL] != last:
                out.write(struct.pack('<II', fr, gf) + b[:NL]); last = b[:NL]
    # the anchor states, entry by entry
    entries = []                                              # (first frame, game frame at entry, state, occurrence)
    count = {}
    for fr, gf, b in recs:
        s = b[:NA]
        if not entries or entries[-1][2] != s:
            count[s] = count.get(s, 0) + 1
            entries.append((fr, gf, s, count[s]))
    anchors = []
    for first, last, names in read_script(a.script):
        # the state at the end of frame first - 1, and the game frame then
        k = max((i for i, e in enumerate(entries) if e[0] <= first - 1), default=0)
        rec = max((r for r in recs if r[0] <= first - 1), key=lambda r: r[0], default=recs[0])
        e = entries[k]
        anchors.append(dict(first=first, last=last, buttons=names, state=e[2].hex(), occurrence=e[3],
                            entry_frame=e[0], delta=first - 1 - e[0] + a.margin, frames=last - first + 1))
    dumps = []
    for f in ([int(x) for x in a.dump_at.split(',')] if a.dump_at else []):
        k = max((i for i, e in enumerate(entries) if e[0] <= f), default=0)
        rec = max((r for r in recs if r[0] <= f), key=lambda r: r[0], default=recs[0])
        e = entries[k]
        d = dict(frame=f, state=e[2].hex(), occurrence=e[3], delta=f - e[0], game_frame=rec[1], jobs=[])
        hb = os.path.join(a.outdir, f'pc_f{f:05d}.h.bin')
        if os.path.exists(hb):                                # the DSP jobs then: Beetle dumps at the same call count
            hm = open(hb, 'rb').read()
            for i in range(32):
                j = JOBS + 28 * i - 0x06000000
                st, kind, calls = (struct.unpack_from('>I', hm, j + k)[0] for k in (8, 4, 24))
                if st: d['jobs'].append(dict(slot=i, kind=kind, calls=calls))
        dumps.append(d)
    json.dump(dict(frames=a.frames, seed=a.seed, anchors=anchors, dumps=dumps),
              open(os.path.join(a.outdir, 'anchors.json'), 'w'), indent=0)
    print(json.dumps(dict(exit=r.returncode, records=len(recs), entries=len(entries), anchors=len(anchors))))


def host():
    import ctypes as C
    from libretro_host import Host
    h = Host(core=LP.POKE_CORE)
    h.lib.retro_sf3trace_captures.restype = C.c_size_t
    return h, C


def cmd_seed(a):
    h, C = host()
    L = h.lib
    h.load_game(a.disc)
    L.retro_sf3trace_watch(0x06004000, 1); L.retro_sf3trace_watch(LP.SEED_FN, 1); L.retro_sf3trace_set(4)
    entry = None
    for f in range(3000):
        h.run(1)
        k = L.retro_sf3trace_captures(None, 0, 0)
        hit = set()
        if k:
            buf = (C.c_uint32 * (6 * k))(); L.retro_sf3trace_captures(buf, k, 1)
            hit = {buf[6 * i] & 0x1FFFFFFF for i in range(k)}
        if entry is None and 0x06004000 in hit: entry = f
        if entry is not None and LP.SEED_FN in hit:
            s = h.r32(LP.SGL_RANDOM)
            open(a.out, 'w').write(f'{s:08X}@{LP.SEED_FN:08X}  # SGL random state at the end of frame {f - entry}\n')
            print(f'{s:08X} at frame {f - entry}')
            return
    raise SystemExit('the seed point was not reached')


def cmd_beetle(a):
    an = json.load(open(os.path.join(a.outdir, 'anchors.json')))
    anchors = an['anchors']
    frames = a.frames or an['frames']
    h, C = host()
    L = h.lib
    h.load_game(a.disc)
    L.retro_sf3trace_watch(0x06004000, 1); L.retro_sf3trace_watch(LP.SEED_FN, 1); L.retro_sf3trace_set(4)
    seeds = []                                                # SGL's random state at the end of each frame that
                                                              # enters X002's new-game data (the boot's rolls, a new game's)
    out = open(os.path.join(a.outdir, 'emu.logic'), 'wb')
    LP.write_header(out, LOGIC)
    entry, last, n = None, None, 0
    cur_state, entry_rel, count = None, 0, {}
    nxt, hold, pressed = 0, 0, []
    last_press = None                                         # (buttons, state, frame) of the last press made
    dumps = an.get('dumps', [])
    dump_left = {}                                            # dump index -> frames still to write (the moment + 3)
    import beetle_dsp as BD
    for f in range(frames + 4000):
        if hold > 0:
            hold -= 1
            if hold == 0: h.buttons = set()
        h.run(1)
        k = L.retro_sf3trace_captures(None, 0, 0)
        hit = set()
        if k:
            buf = (C.c_uint32 * (6 * k))(); L.retro_sf3trace_captures(buf, k, 1)
            hit = {buf[6 * i] & 0x1FFFFFFF for i in range(k)}
        if entry is None:
            if 0x06004000 in hit: entry = f
            else: continue
        rel = f - entry
        if LP.SEED_FN in hit: seeds.append(dict(frame=rel, seed=f'{h.r32(LP.SGL_RANDOM):08X}'))
        if rel > frames: break
        b = b''.join(h.read(x, m) for x, m in RANGES)
        gf = h.r32(GFC[0])
        if b[:NL] != last:
            out.write(struct.pack('<II', rel, gf) + b[:NL]); last = b[:NL]; n += 1
        s = b[:NA]
        if s != cur_state:
            cur_state = s; entry_rel = rel; count[s] = count.get(s, 0) + 1
        jt = h.read(JOBS, 32 * 28) if any(d.get('jobs') for d in dumps) else None
        for i, d in enumerate(dumps):
            if i in dump_left: pass
            elif d.get('jobs'):                               # the first job's call count, as in the PC's dump
                j0 = d['jobs'][0]
                o = 28 * j0['slot']
                st, kind, calls = (struct.unpack_from('>I', jt, o + k)[0] for k in (8, 4, 24))
                if st and kind == j0['kind'] and calls == j0['calls']:
                    dump_left[i] = 4
            elif s.hex() == d['state'] and count[s] == d['occurrence'] and rel - entry_rel >= d['delta']:
                dump_left[i] = 4
            if dump_left.get(i, 0) > 0:
                sb = h.state_bytes(); ss = BD.sections(sb)
                k = 4 - dump_left[i]
                base = os.path.join(a.outdir, f"emu_d{d['frame']:05d}_{k}")
                open(base + '.h.bin', 'wb').write(BD.region_bytes(sb, 'wramh', ss))
                open(base + '.vdp1.bin', 'wb').write(BD.region_bytes(sb, 'vdp1', ss))
                json.dump(dict(emu_frame=rel, game_frame=gf, dsp={k2: v for k2, v in BD.dsp_vars(sb, ss).items()
                                                                  if not k2.startswith('&') and 'RAM' not in k2 and 'Buf' not in k2}),
                          open(base + '.json', 'w'))
                dump_left[i] -= 1
        if hold == 0 and nxt < len(anchors) and s.hex() != anchors[nxt]['state']:
            # Beetle ahead of the PC (a message that moved on by itself sooner there): on to the later press whose
            # state it is in
            for j in range(nxt + 1, min(nxt + 6, len(anchors))):
                if anchors[j]['state'] == s.hex() and anchors[j]['occurrence'] == count[s]:
                    pressed.append(dict(n=nxt, skipped_to=j, emu_frame=rel))
                    nxt = j
                    break
        if hold == 0 and nxt < len(anchors):
            p = anchors[nxt]
            if (s.hex() == p['state'] and count[s] == p['occurrence'] and rel - entry_rel >= p['delta']):
                h.buttons = {RETRO[x] for x in p['buttons']}
                hold = p['frames']
                pressed.append(dict(n=nxt, pc_frame=p['first'], emu_frame=rel + 1, buttons=p['buttons']))
                last_press = (p['buttons'], s, rel)
                nxt += 1
            elif (last_press and last_press[0] == ['A'] and s == last_press[1] and s.hex() != p['state']
                  and rel - last_press[2] >= a.retry):
                # an A that left the state unchanged (text still printing, a voice still playing: Beetle's timing),
                # while the PC moved on: A again, as a player would
                h.buttons = {RETRO['A']}
                hold = 8
                pressed.append(dict(n=nxt - 1, retry=True, emu_frame=rel + 1, buttons=['A']))
                last_press = (['A'], s, rel)
    out.close()
    why = None
    if nxt < len(anchors) and cur_state is not None:          # what keeps the next press from coming: the ranges
        want = bytes.fromhex(anchors[nxt]['state'])          # where Beetle's state differs from the awaited one
        why, o = [], 0
        for x, m in LOGIC + MODULES:
            if cur_state[o:o + m] != want[o:o + m]:
                k = next(i for i in range(m) if cur_state[o + i] != want[o + i])
                why.append(f'{x:08X}+{k:X}: emu {cur_state[o + k]:02X} pc {want[o + k]:02X} ({sum(1 for i in range(m) if cur_state[o + i] != want[o + i])} bytes)')
            o += m
        why.append(f'occurrence emu {count.get(want, 0)} pc {anchors[nxt]["occurrence"]}')
    json.dump(dict(pressed=pressed, stuck=why, seeds=seeds), open(os.path.join(a.outdir, 'emu_presses.json'), 'w'),
              indent=0)
    print(json.dumps(dict(entry_frame=entry, states=n, presses=sum(1 for x in pressed if 'pc_frame' in x), of=len(anchors),
                          retries=sum(1 for x in pressed if x.get('retry')),
                          skips=sum(1 for x in pressed if 'skipped_to' in x), stuck=why, seeds=seeds,
                          waiting_for={k: v for k, v in anchors[nxt].items() if k != 'state'} if nxt < len(anchors)
                          else None), default=str))


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest='cmd', required=True)
    s = sub.add_parser('seed'); s.add_argument('disc'); s.add_argument('out')
    p = sub.add_parser('pc'); p.add_argument('exe'); p.add_argument('disc'); p.add_argument('script'); p.add_argument('outdir')
    p.add_argument('--frames', type=int, default=12000); p.add_argument('--seed'); p.add_argument('--dsp-log')
    p.add_argument('--poke', help="FRAME:ADDR:VALUE[,...] (sf3pc --poke): e.g. a later entry's seed from Beetle's "
                   "emu_presses.json, written at the end of the PC's frame of that entry")
    p.add_argument('--reuse', action='store_true', help="the anchors again from OUTDIR's last PC run")
    p.add_argument('--margin', type=int, default=0, help='frames Beetle waits past each anchor beyond the PC')
    p.add_argument('--dump-at', help='PC frames to dump (work RAM, the VDP snapshot); Beetle dumps the same moments')
    b = sub.add_parser('beetle'); b.add_argument('disc'); b.add_argument('outdir'); b.add_argument('--frames', type=int)
    b.add_argument('--retry', type=int, default=120, help='frames after an A that changed nothing before A again')
    a = ap.parse_args()
    {'seed': cmd_seed, 'pc': cmd_pc, 'beetle': cmd_beetle}[a.cmd](a)


if __name__ == '__main__':
    main()
