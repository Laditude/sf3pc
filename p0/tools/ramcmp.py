"""Work RAM of the PC build against the emulator's at the same point (PC P0), by lockstep's equivalence rule.

    python -I pc/tools/ramcmp.py EMU_PREFIX PC_PREFIX [--show 40]

EMU_PREFIX.l.bin / .h.bin from pc/tools/beetle_point.py, PC_PREFIX.l.bin / .h.bin from sf3pc --stop ... --dump. The
rule (emu/lockstep.py): the game-logic ranges (LOGIC: the unit records, the game state, the event flags) must be
identical; whole RAM is compared apart from the stacks (SKIP: the master stack and SGL's area above it, the slave's
stack), and here also apart from what isn't the game's: the BIOS's work area and vector table (0x06000000-0x06000FFF;
on PC the platform's), the trap beetle_point.py wrote (its .json) and the bytes it saw still moving (.moving.json).
With --who (beetle_point.py --who's EMU_PREFIX.others.json) a difference at a byte the emulator's slave CPU wrote is
counted apart as the slave's work (SGL's command dispatcher, hand-written, has no C yet: P1); with --entry PREFIX (a
beetle_point.py --entry dump) a difference in the BIOS's and IP's area (0x06000000-0x06003FFF) at a byte the emulator
still had as at 1ST's entry is the BIOS's leftover, not the game's. Every other difference is listed as a range with its
bytes on both sides; the verdict is EQUAL when there is none, EQUAL APART FROM the explained classes when only they
differ.
"""
import os, sys, json, argparse
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..', '..', 'emu'))
# lockstep.py is SF3Sync's (emu/): SF3SYNC_ROOT names the checkout, as for p0/build.py
sys.path.insert(0, os.path.join(os.path.normpath(os.environ.get('SF3SYNC_ROOT', os.path.join(
    HERE, '..', '..', '..', 'SF3Sync', 'sf3sync'))), 'emu'))
from lockstep import LOGIC, SKIP

BIOS = [(0x06000000, 0x06001000)]


def load(prefix):
    l = open(prefix + '.l.bin', 'rb').read(); h = open(prefix + '.h.bin', 'rb').read()
    return {0x00200000: l, 0x06000000: h}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('emu'); ap.add_argument('pc'); ap.add_argument('--show', type=int, default=40)
    ap.add_argument('--who', action='store_true'); ap.add_argument('--entry')
    a = ap.parse_args()
    slave = set()
    if a.who:
        w = json.load(open(a.emu + '.others.json'))
        slave = set(w.get('slave CPU', []))
    N = load(a.entry) if a.entry else None
    expl = {'slave CPU': 0, 'BIOS leftover': 0}
    E, P = load(a.emu), load(a.pc)
    info = json.load(open(a.emu + '.json')) if os.path.exists(a.emu + '.json') else {}
    moving = set(json.load(open(a.emu + '.moving.json'))) if os.path.exists(a.emu + '.moving.json') else set()
    excl = list(SKIP) + BIOS
    if 'trap' in info:
        t = int(info['trap']['addr'], 16); excl.append((t, t + 10))
    logic = [(lo, lo + n) for lo, n in LOGIC]
    inside = lambda x, rs: any(lo <= x < hi for lo, hi in rs)
    diffs, excluded, logic_diffs = [], 0, 0
    for base in (0x00200000, 0x06000000):
        e, p = E[base], P[base]
        for i in range(len(e)):
            if e[i] == p[i]: continue
            x = base + i
            if inside(x, logic): logic_diffs += 1
            if inside(x, excl) or x in moving: excluded += 1; continue
            if x in slave: expl['slave CPU'] += 1; continue
            if N and 0x06000000 <= x < 0x06004000 and N[base][i] == e[i]: expl['BIOS leftover'] += 1; continue
            diffs.append(x)
    ranges = []
    for x in diffs:
        if ranges and x - ranges[-1][1] <= 4: ranges[-1][1] = x
        else: ranges.append([x, x])
    print(f'differing bytes: {len(diffs)} counted ({len(ranges)} ranges), {excluded} in excluded areas; '
          f'game-logic ranges: {logic_diffs} differing')
    for lo, hi in ranges[:a.show]:
        base = 0x00200000 if lo < 0x06000000 else 0x06000000
        e = E[base][lo - base:hi - base + 1]; p = P[base][lo - base:hi - base + 1]
        print(f'  {lo:08X}-{hi:08X} ({hi - lo + 1:5}) emu {e[:16].hex()}{"..." if len(e) > 16 else ""}  '
              f'PC {p[:16].hex()}{"..." if len(p) > 16 else ""}')
    if len(ranges) > a.show: print(f'  ... {len(ranges) - a.show} more ranges')
    print('explained: ' + ', '.join(f'{k} {v} bytes' for k, v in expl.items()))
    verdict = 'DIFFERS' if diffs or logic_diffs else 'EQUAL' if not any(expl.values()) else         'EQUAL APART FROM ' + ', '.join(k for k, v in expl.items() if v)
    print('verdict:', verdict)


if __name__ == '__main__':
    main()
