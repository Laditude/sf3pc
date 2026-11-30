"""Id-widening switches on against off (SF3Sync's OPT_WIDE_*): with the data unchanged, the game-logic log of the same
program with the named switch(es) on must equal its log with them off, frame by frame.

    python -I tools/widecheck.py OUT_DIR --exe EXE --switch NAME [--switch NAME ...] [--base-opts FILE]
                                 [--runs FILE.json] [--set quick|all] [--only NAME,...] [--jobs 2]
                                 [--seed-on HEX]   (negative test of the tool: a different run seed on the "on" side)

EXE is the generic program (runtime switches, sf3pc64 --opts / --opt). "off" = the base options (--base-opts, or none),
"on" = the base plus the named switches set to 1 (sf3pc64 --opt NAME). Both sides run every run of tools/m2_runs.py
(default: its quick set) headless on the counted clock from the same seed, and their logic logs (the ranges
lockstep compares, plus SGL's random state; tools/rt_parity.py's side() and record reader) are compared record for
record. EQUAL, or the first difference: the frame, the address, both values. Not rt_parity (compiled against runtime
program): both sides here are the same program.

EXCLUDED holds, per switch, the logged ranges where on and off are DESIGNED to differ (a mapped or moved field), each
with its reason. Those bytes are ignored in the comparison and the summary lists them. Add an entry only with the
reason and only for the narrowest range. OUT_DIR/summary.txt and summary.json; exit 0 only when every run is EQUAL.

Both sides run at --cpu-budget 16 unless a --pc-arg sets one: a switch adds code, and at the Saturn's budget (1) that
counted work moves frame boundaries at busy moments (boot, scene loads, battle starts), so on and off reach the same
states a frame apart. That is timing, not logic (WIDE_MONSTER_IDS on e64c93aa: at budget 1 one-frame lags from frame 46
in every run; at 16 equal but for its designed field).
"""
import os, sys, json, argparse
from concurrent.futures import ThreadPoolExecutor
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import m2_runs as M2
import rt_parity as RP

# switch name (without OPT_) -> [(start address, length, reason) or (start, length, reason, (first frame, last frame))].
# The optional frame window limits the exclusion to those PC frames. Empty = the logs must be fully equal.
EXCLUDED = {
    # the monster records (S3: 0x0602BAA0 + 0xB0 id, ids 0x80-0xBB; registry_chars.h MON_RECS_REFERENCE): their +0x72
    # halfword is the wide base type id (registry_monsters.h REC_MON_WIDE: "0 = not set; free in every original build"),
    # which the switch's writer sets and nothing reads with the switch off
    'WIDE_MONSTER_IDS': [(0x0602BAA0 + 0xB0 * i + 0x72, 2, 'a monster record\'s +0x72: the wide base type id (REC_MON_WIDE)')
                         for i in range(0x80, 0xBC)],
}


def masked(switches):
    return sorted(((e[0], e[1], e[2], s, e[3] if len(e) > 3 else None) for s in switches for e in EXCLUDED.get(s, [])),
                  key=lambda m: m[:2])


def compare(pa, pb, mask):
    """(equal, records, first difference or None); bytes inside the mask ranges are ignored"""
    ra, xa = M2.read_log(pa)
    rb, xb = M2.read_log(pb)
    if ra != rb: return False, 0, dict(what='other logic ranges')
    offs, o = [], 0
    for at, ln in ra: offs.append((at, ln, o)); o += ln
    skip = []                                              # (offset in a record, frame window or None)
    for a, n, _, _, win in mask:
        for at, ln, o in offs:
            lo, hi = max(a, at), min(a + n, at + ln)
            skip += [(k, win) for k in range(o + lo - at, o + max(lo, hi) - at)]
    n = min(len(xa), len(xb))
    for i in range(n):
        if xa[i] == xb[i]: continue
        fa, ga, da = xa[i]
        fb, gb, db = xb[i]
        sk = {k for k, w in skip if w is None or w[0] <= fa <= w[1]}
        k = next((k for k in range(len(da)) if da[k] != db[k] and k not in sk), None)
        if k is None: continue
        if (fa, ga) != (fb, gb) and da == db:
            return False, i, dict(what='the same state at another frame', frame_off=fa, frame_on=fb)
        o = k
        for at, ln in ra:
            if o < ln: addr = at + o; break
            o -= ln
        return False, i, dict(what='the logic parts', frame=fa, game_frame=ga, address=f'0x{addr:08X}', off=da[k], on=db[k])
    if len(xa) != len(xb):
        return False, n, dict(what='one log is longer', records_off=len(xa), records_on=len(xb))
    return True, n, None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('out')
    ap.add_argument('--exe', required=True)
    ap.add_argument('--switch', action='append', required=True, help='switch name, e.g. WIDE_MONSTER_IDS (repeat)')
    ap.add_argument('--base-opts')
    ap.add_argument('--runs', default=os.path.join(HERE, 'm2_runs.json'))
    ap.add_argument('--set', default='quick', choices=['quick', 'all'])
    ap.add_argument('--only')
    ap.add_argument('--jobs', type=int, default=2)
    ap.add_argument('--seed-on', help='TEST OF THE TOOL: the "on" side runs with this seed value (see m2_runs seeds)')
    ap.add_argument('--pc-arg', action='append', default=[],
                    help='an sf3pc64 argument for both sides (repeat; e.g. --pc-arg=--cpu-budget --pc-arg=16: a switch whose extra '
                         'counted work moves a frame boundary then shows as a timing shift no more)')
    a = ap.parse_args()
    sw = [s[4:] if s.startswith('OPT_') else s for s in a.switch]
    os.makedirs(a.out, exist_ok=True)
    runs = json.load(open(a.runs, encoding='utf-8'))['runs']
    if a.only: runs = [r for r in runs if r['name'] in a.only.split(',')]
    elif a.set == 'quick': runs = [r for r in runs if r.get('quick')]
    exe = os.path.abspath(a.exe)
    budget = [] if '--cpu-budget' in a.pc_arg else ['--cpu-budget', '16']      # (logic, not timing: the docstring)
    base = (['--opts', os.path.abspath(a.base_opts)] if a.base_opts else []) + budget + a.pc_arg
    on = base + ['--opt', ','.join(sw)]
    ron = runs
    if a.seed_on:
        ron = [dict(r, seed=a.seed_on) for r in runs]
    # one side after the other: each side's m2_runs already runs --jobs runs at once
    RP.side(a, 'off', exe, base, runs, a.jobs)
    RP.side(a, 'on', exe, on, ron, a.jobs)
    mask = masked(sw)
    res, ok = [], True
    for r in runs:
        la, lb = (os.path.join(a.out, s, r['name'], 'pc_full.logic') for s in ('off', 'on'))
        e = dict(name=r['name'], what=r.get('what', ''))
        for s in ('off', 'on'):
            p = os.path.join(a.out, s, r['name'], 'result.json')
            j = json.load(open(p)) if os.path.exists(p) else {}
            e[s] = dict(result=j.get('result'), faults=j.get('faults'))
        if not (os.path.exists(la) and os.path.exists(lb)):
            e['verdict'] = 'NO LOG'; ok = False
        else:
            eq, n, first = compare(la, lb, mask)
            e.update(verdict='EQUAL' if eq else 'DIFFERENT', records=n, first=first)
            ok &= eq
        res.append(e)
    json.dump(dict(ok=ok, switches=sw, excluded=[list(m) for m in mask], runs=res),
              open(os.path.join(a.out, 'summary.json'), 'w'), indent=1)
    L = [f"widecheck: {'+'.join(sw)} on against off; exe {exe}; base opts {a.base_opts or 'none'}"
         + (f"; TEST: on side seed {a.seed_on}" if a.seed_on else '')]
    L += [f'excluded (by design) {m[3]} 0x{m[0]:08X}+{m[1]}' + (f' frames {m[4][0]}-{m[4][1]}' if m[4] else '') + f': {m[2]}' for m in mask] or ['excluded ranges: none']
    for e in res:
        L.append(f"{e['name']}: {e['verdict']}" + (f" ({e.get('records')} logic records)" if 'records' in e else '')
                 + (f"; first difference {e['first']}" if e.get('first') else '')
                 + f"; off {e['off']['result']}, on {e['on']['result']}")
    L.append('ALL EQUAL' if ok else 'DIFFERENCES')
    open(os.path.join(a.out, 'summary.txt'), 'w', encoding='utf-8').write('\n'.join(L) + '\n')
    print('\n'.join(L))
    sys.exit(0 if ok else 1)


if __name__ == '__main__':
    main()
