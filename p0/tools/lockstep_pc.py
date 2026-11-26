"""Lockstep of the PC program against the emulator (P1): the game-logic memory of both runs, by SF3Sync's lockstep rule
(emu/lockstep.py, read-only through SF3SYNC_ROOT: its LOGIC ranges, the character and monster records, the game state,
the event flags). The sequence of distinct logic states, in order, must be identical; the frame each state shows up in
may differ (the PC never slows down, and its frames are counted from 1ST's entry).

    python -I p0/tools/lockstep_pc.py beetle DISC.cue OUT.logic [--frames N]
        Beetle from power-on, no input: from the frame 1ST's entry (0x06004000) runs, the logic ranges after every
        frame, written when they changed (frames counted from that entry frame). Also OUT.logic.seed: SGL's random
        state (0x060FFF3C) at the end of the frame that first enters X002's new-game data (0x0602BBB4; the start-up's
        random rolls follow it), for the PC's --rng-seed
    python -I p0/tools/lockstep_pc.py pc EXE DISC.cue OUT.logic [--frames N] [--dump-at LIST --dump PREFIX]
                                                                [--seed-from EMU.logic.seed | --rng-seed SEED]
        the PC program headless, the same ranges at every frame end (sf3pc --headless --logic-log); with the
        emulator's seed (test only: docs/DECISIONS.md), its start-up rolls start from the emulator's random state
    python -I p0/tools/lockstep_pc.py compare EMU.logic PC.logic [--show 40] [--json OUT]
        the verdict: EQUAL (the same distinct states in the same order, to the end of the shorter run), or the first
        state that differs, with the frames on both sides and the bytes that differ (address, range, emulator, PC).
        Stretches where the runs part and meet again at a common state are listed under "split" (the frames, the states
        on each side, the ranges the stretch changes; "split" when its states hold each byte as one of the two ends,
        "rejoined" when an operation spanning frames was caught halfway at other points)

File (both sides): "SF3LOGIC", u32 range count, {u32 address, u32 length} per range, then records {u32 frame, u32 game
frame counter (0x06029A18), the ranges' bytes} each time they changed; little-endian numbers, memory in the Saturn's
byte order.
"""
import os, sys, json, struct, argparse, subprocess
HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
ROOT = os.path.normpath(os.environ.get('SF3SYNC_ROOT', os.path.join(REPO, '..', 'SF3Sync', 'sf3sync')))
sys.path.insert(0, os.path.join(ROOT, 'emu'))
from lockstep import LOGIC                                   # SF3Sync's rule: the game-logic ranges

POKE_CORE = 'P:/sf3-toolchain/beetle-saturn/mednafen_saturn_poke_libretro.dll'
GAME_FRAME = 0x06029A18
SGL_RANDOM = 0x060FFF3C                                      # SGL's random state (sgl_rand16's linear congruence)
SEED_FN = 0x0602BBB4                                         # X002's new-game data: the start-up's rolls follow it
NAMES = {0x06033BE0: 'character records', 0x060312A0: 'monster records', 0x06030C50: 'game state',
         0x06030FA0: 'event flags'}
_REMAP = None


def emu_fn(a, unit=None):
    """(P6) a function named by its ORIG() address where the emulator finds it on the image under test: an image made by
    SF3Sync's builder has its code laid out afresh (its 1ST and modules relinked), so a watch on the emulator needs the
    image's address. SF3PC_IMAGE names m3/tools/image_units.py's folder for that image (its layout/<unit>.json maps);
    unset, the original disc: the address itself. The PC's entry probes keep the ORIG() address, so its side (--rng-seed
    SEED@ADDR) still names that. UNIT: the unit whose function it is (default: the one module or 1ST that has it)"""
    global _REMAP
    d = os.environ.get('SF3PC_IMAGE')
    if not d: return a
    if _REMAP is None:
        _REMAP = {}
        lay = os.path.join(d, 'layout')
        for f in sorted(os.listdir(lay)) if os.path.isdir(lay) else []:
            _REMAP[f[:-5]] = {int(o): n for o, n in (json.load(open(os.path.join(lay, f))).get('remap') or {}).items()}
    if unit: return _REMAP.get(unit, {}).get(a, a)
    hits = {m[a] for u, m in _REMAP.items() if u.startswith('s3_') and a in m}
    if len(hits) > 1: raise SystemExit(f'0x{a:08X}: more than one module of the image moved a function from there; name the unit')
    return hits.pop() if hits else a


def write_header(f, ranges):
    f.write(b'SF3LOGIC' + struct.pack('<I', len(ranges)))
    for a, n in ranges: f.write(struct.pack('<II', a, n))


def read_log(path):
    d = open(path, 'rb').read()
    if d[:8] != b'SF3LOGIC': raise SystemExit(f'{path}: not a logic log')
    k = struct.unpack_from('<I', d, 8)[0]
    ranges = [struct.unpack_from('<II', d, 12 + 8 * i) for i in range(k)]
    size = sum(n for _, n in ranges)
    p, recs = 12 + 8 * k, []
    while p + 8 + size <= len(d):
        fr, gf = struct.unpack_from('<II', d, p)
        recs.append((fr, gf, d[p + 8:p + 8 + size]))
        p += 8 + size
    return ranges, recs


def beetle(a):
    import ctypes as C
    from libretro_host import Host
    h = Host(core=POKE_CORE)
    L = h.lib
    L.retro_sf3trace_captures.restype = C.c_size_t
    h.load_game(a.disc)
    L.retro_sf3trace_watch(0x06004000, 1)
    seed_emu = emu_fn(SEED_FN, 's3_x002')
    L.retro_sf3trace_watch(seed_emu, 1)
    L.retro_sf3trace_set(4)
    out = open(a.out, 'wb')
    write_header(out, LOGIC)
    entry, last, n = None, None, 0
    seed = None
    for f in range(a.frames + 2000):
        h.run(1)
        k = L.retro_sf3trace_captures(None, 0, 0) if seed is None else 0
        hit = set()
        if k:
            buf = (C.c_uint32 * (6 * k))(); L.retro_sf3trace_captures(buf, k, 1)
            hit = {buf[6 * i] & 0x1FFFFFFF for i in range(k)}
        if entry is None:
            if 0x06004000 in hit: entry = f
            else: continue
        rel = f - entry
        if rel > a.frames: break
        # the start-up's random rolls follow X002's new-game data (SEED_FN): SGL's random state at the end of the frame
        # that first entered it is what the PC's --rng-seed writes at the end of its own such frame
        if seed is None and seed_emu in hit:
            seed = (h.r32(SGL_RANDOM), rel)
            L.retro_sf3trace_set(0)
        cur = b''.join(h.read(x, m) for x, m in LOGIC)
        if cur != last:
            out.write(struct.pack('<II', rel, h.r32(GAME_FRAME)) + cur)
            last = cur; n += 1
    out.close()
    if seed:
        open(a.out + '.seed', 'w').write(f'{seed[0]:08X}@{SEED_FN:08X}  # SGL random state at the end of frame {seed[1]} '
                                         f"(from 1ST's entry), the first to enter 0x{SEED_FN:08X}\n")
    print(json.dumps(dict(entry_frame=entry, frames=a.frames, states=n,
                          seed=f'{seed[0]:08X}' if seed else None, seed_frame=seed[1] if seed else None)))


def pc(a):
    ranges = ','.join(f'{x:08X}:{m:X}' for x, m in LOGIC)
    cmd = [os.path.abspath(a.exe), a.disc, '--headless', '--frames', str(a.frames), '--logic-log', a.out, '--logic', ranges]
    if a.dump_at: cmd += ['--dump-at', a.dump_at, '--dump', a.dump]
    seed = a.rng_seed or (open(a.seed_from).read().split()[0] if a.seed_from else None)
    if seed: cmd += ['--rng-seed', seed]
    r = subprocess.run(cmd, capture_output=True, text=True, errors='replace')
    sys.stdout.write(r.stdout[-3000:]); sys.stderr.write(r.stderr[-3000:])
    _, recs = read_log(a.out)
    print(json.dumps(dict(frames=a.frames, states=len(recs), exit=r.returncode)))


def where(ranges, off):
    for a, n in ranges:
        if off < n: return a + off, NAMES.get(a, hex(a))
        off -= n
    return None, None


def compare(a):
    re, E = read_log(a.emu)
    rp, P = read_log(a.pc)
    if re != rp: raise SystemExit('the two logs have other ranges')
    # before 1ST's main clears its area (0x0602A000-0x060C0000, the logic ranges among it) the emulator's RAM holds
    # what the BIOS left there and the PC's zeros: both sides start at their first all-zero state
    def from_clear(R):
        for i, r in enumerate(R):
            if not any(r[2]): return R[i:], i
        return R, 0
    E, skip_e = from_clear(E)
    P, skip_p = from_clear(P)
    res = dict(emu_states=len(E), pc_states=len(P), skipped_before_clear=dict(emu=skip_e, pc=skip_p), split=[])
    # walk both sequences. Where they part, the next state both show again closes the stretch, which is listed: "split"
    # when every state in it, on both sides, holds each byte as the last common state or the next one does (the same
    # writes split across frames another way), "rejoined" when halfway values differ too (an operation spanning frames,
    # its in-place work caught at other points). Runs that never meet again differ
    index = {}
    for j, r in enumerate(P): index.setdefault(r[2], []).append(j)
    i = j = 0
    bad = None
    while i < len(E) and j < len(P):
        if E[i][2] == P[j][2]: i += 1; j += 1; continue
        nxt = None
        for i2 in range(i, len(E)):
            js = [k for k in index.get(E[i2][2], []) if k >= j]
            if js: nxt = (i2, js[0]); break
        if nxt is None or i == 0: bad = (i, j); break
        i2, j2 = nxt
        A, B = E[i - 1][2], E[i2][2]
        def between(r):
            return all(r[k] == A[k] or r[k] == B[k] for k in range(len(r)))
        off = [x for x in E[i:i2] + P[j:j2] if not between(x[2])]
        changed = sorted({where(re, k)[1] for k in range(len(A)) if A[k] != B[k]})
        res['split'].append(dict(emu_frames=[E[i][0], E[i2][0]], pc_frames=[P[j][0], P[j2][0]], emu_states=i2 - i,
                                 pc_states=j2 - j, kind='split' if not off else 'rejoined',
                                 ranges_changed=changed))
        i, j = i2, j2
    res['compared'] = dict(emu=i, pc=j)
    if bad is None:
        res['verdict'] = 'EQUAL' if i == len(E) and j == len(P) else 'EQUAL TO THE END OF THE SHORTER RUN'
        if res['split']:
            res['verdict'] = ('EQUAL' if i == len(E) and j == len(P) else 'EQUAL TO THE END OF THE SHORTER RUN') +                 f' APART FROM {len(res["split"])} STRETCH(ES) WHERE THE RUNS PART AND MEET AGAIN (listed under split)'
        res['last'] = dict(emu_frame=E[i - 1][0], pc_frame=P[j - 1][0]) if i and j else None
        print(json.dumps(res, indent=1))
    else:
        first_e, first_p = bad
        e, p = E[first_e], P[first_p]
        diffs = [k for k in range(len(e[2])) if e[2][k] != p[2][k]]
        res.update(verdict='DIFFERS', state=dict(emu=first_e, pc=first_p), emu_frame=e[0], pc_frame=p[0],
                   emu_game_frame=e[1], pc_game_frame=p[1], bytes=len(diffs))
        res['pc_state_in_emu'] = next((k for k in range(len(E)) if E[k][2] == p[2]), None)
        res['emu_state_in_pc'] = next((k for k in range(len(P)) if P[k][2] == e[2]), None)
        rows = []
        for k in diffs[:a.show]:
            ad, nm = where(re, k)
            rows.append(f'{ad:08X} {nm}: emu {e[2][k]:02X} pc {p[2][k]:02X}')
        res['first_bytes'] = rows
        print(json.dumps(res, indent=1))
    if a.json: json.dump(res, open(a.json, 'w'), indent=1)
    return 0 if res['verdict'].startswith('EQUAL') else 1


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest='cmd', required=True)
    b = sub.add_parser('beetle'); b.add_argument('disc'); b.add_argument('out'); b.add_argument('--frames', type=int, default=9000)
    p = sub.add_parser('pc'); p.add_argument('exe'); p.add_argument('disc'); p.add_argument('out')
    p.add_argument('--frames', type=int, default=9000); p.add_argument('--dump-at'); p.add_argument('--dump', default='pc')
    p.add_argument('--rng-seed', help="SEED[@ADDR]: the emulator's random state at the start-up's rolls (sf3pc --rng-seed)")
    p.add_argument('--seed-from', help='the seed file `beetle` wrote (OUT.logic.seed)')
    c = sub.add_parser('compare'); c.add_argument('emu'); c.add_argument('pc'); c.add_argument('--show', type=int, default=40)
    c.add_argument('--json')
    a = ap.parse_args()
    if a.cmd == 'beetle': beetle(a)
    elif a.cmd == 'pc': pc(a)
    else: sys.exit(compare(a))


if __name__ == '__main__':
    main()
