"""99 of one item in the depot and the deals (P1b A; SF3 Decomp docs/PC_SIZES.md section 7) through the game's own X002 functions and
the church's Save and Load, on the PC program.

    python -I -B tools/saves/depot_check.py OUT_DIR --exe BUILD/sf3pc64.exe --disc INSTALL --save IMAGE --record NAME [--old-exe EXE]

IMAGE / NAME: a player's S2 save (Work/saves/ExternalBackupRAM-Sc2-Ch1.bin, SFORCE32_04: Saraband's church 54.1), booted as
savewide_check.py does (p5_story: the one Gabriel's room, Load, the save's scene; the church's Save by the pad). The counts are raised and
lowered by the game's own exports (X002 73-75 depot, 50-52 deals) called between frames by the harness (pc_host.call, harness.cpp `f`):
SYNTHETIC calls, the game's own code and rules. Items: K, the first id without a rare byte (RARE_INDEX 0) whose row has flag 0x10 (the
deals take it); K2 the next such id; R the first id with a rare byte.

  A  (most 99: --pc-size depot_most=99, a play start's default) from the player's container: K to the depot until X002 refuses (-1):
     99, the table's nibble 9 and the plane 99; three taken: 96. R until refused: 99 (its own byte, no plane). K to the deals until
     refused: 99; two taken: 97. Then the church's Save: the container's "wide" key has depot_counts {K: 96} and deals_counts {K: 97}.
  B  (most 99) A's container alone, other bytes poked into the planes before the Load: after the Load the planes are A's (restored, not
     merged), the counts 96 and 97; a second Save keeps them.
  C  (most 9: the Base editions, --pc-size depot_most=9) A's container: the Load gives 96 (a count above the most is not cut); one more K
     is refused and the count stays 96; one taken: 95; K2 to the depot until refused: 9, as on the Saturn.
  D  (no --pc-size: a headless start keeps the Saturn's 9) the player's container (no key), bytes poked into the planes (a store's too)
     before the Load: after the Load every plane is 0; K2 until refused: 9.
  E  (--old-exe, a program from before the planes: reads only) A's container: the Load reads; the depot's nibble of K is 9, what that
     program's x002_count gives.
Writes OUT_DIR/depot.json and exits 0 when every check holds."""
import os, re, sys, json, shutil, struct, base64, argparse, subprocess
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(HERE))
import p5_story as P
import savewide_check as W

DEPOT, DEALS, RARE_INDEX, ROWS = 0x060311A0, 0x06030DF0, 0x06036520, 0x0602D54C
PLANE = {'depot': 0x2479A000, 'deals': 0x247AA000}                       # SF3 Decomp pc_sizes.h PC_SZ_DEPOT_COUNTS, _DEALS_COUNTS
STORES = [0x247BA000 + s * 0x10000 for s in range(4)]                     # PC_SZ_STORE_COUNTS
USED = 512
FN = dict(deal_add=0x0602C220, deal_count=0x0602C270, deal_take=0x0602C2C4,   # X002's ORIG addresses (exports 50-52, 73-75)
          depot_add=0x0602C2F8, depot_count=0x0602C32C, depot_take=0x0602C38C)
POKE_FRAME = W.POKE_FRAME


def plane(h, which): return bytes(h.read(PLANE[which] if which in PLANE else which, USED))
def nz(b): return {i: b[i] for i in range(len(b)) if b[i]}
def nibble(t, k): return t[k // 2] & 15 if k & 1 else t[k // 2] >> 4


def items(h):
    """K, K2 (no rare byte, row flag 0x10) and R (a rare byte), from the live index and rows"""
    idx, rows = bytes(h.read(RARE_INDEX, 300)), bytes(h.read(ROWS, 300 * 24))
    plain = [k for k in range(1, 300) if not idx[k] and rows[k * 24 + 3] & 0x10]
    rare = [k for k in range(1, 300) if idx[k]]
    return plain[0], plain[1], rare[0]


def container_counts(path):
    rec = W.container_record(path)
    out = {}
    for k in ('depot_counts', 'deals_counts', 'store0_counts', 'store1_counts', 'store2_counts', 'store3_counts'):
        m = re.search(r'"%s": "([^"]+)"' % k, rec)
        if m: out[k] = nz(base64.b64decode(m.group(1)))
    return out


class Run:
    """one boot to the loaded save with the program's extra ARGS, bytes poked into the planes at POKE_FRAME (PRE: {address: byte}),
    then `act(story, res)`"""
    def __init__(self, out, a, folder, args, pre, act, exe=None):
        self.out, self.a, self.folder, self.args, self.pre, self.act, self.exe = out, a, folder, args, pre, act, exe or a.exe
        self.res = {}

    def go(self):
        run = self
        orig_tick, orig_run, orig_init = P.Story.tick, P.Story.run, P.Story.__init__

        def tick(st, buttons=()):
            r = orig_tick(st, buttons)
            if st.h.frame == POKE_FRAME and run.pre:
                for a_, v in run.pre.items(): st.h.write(a_, bytes([v]))
            if st.h.frame == POKE_FRAME + 4 and 'pre_seen' not in run.res:
                run.res['pre_seen'] = {w: nz(plane(st.h, w)) for w in PLANE}
            return r

        def story_run(st):
            run.res['boot'] = bool(st.boot())
            run.res['after_load'] = {w: nz(plane(st.h, w)) for w in PLANE}
            run.act(st, run.res)
            st.h.close()
            return 0

        def init(st, args):
            orig_init(st, args)
            shutil.rmtree(st.saves, ignore_errors=True)
            shutil.copytree(run.folder, st.saves)

        P.Story.tick, P.Story.run, P.Story.__init__ = tick, story_run, init
        a = self.a
        sys.argv = ['p5_story', self.out, '--exe', self.exe, '--disc', a.disc, '--campsel', 's2', '--save', a.save,
                    '--record', a.record] + ['--pc-arg=' + x for x in self.args]
        os.environ['SF3PC_SAVEWIDE_LOG'] = '1'
        try:
            P.main()
        finally:
            P.Story.tick, P.Story.run, P.Story.__init__ = orig_tick, orig_run, orig_init
        return self.res


def until_refused(h, fn, k, most=120):
    """FN(k) called until it returns -1 (at most MOST calls): the returns before it, the count then"""
    n = 0
    while n < most:
        r = h.call(FN[fn], k)
        if r is None: return None
        if r == -1: break
        n += 1
    return n


def counts(h, ks):
    return {k: (h.call(FN['depot_count'], k, 0), h.call(FN['deal_count'], k, 0)) for k in ks}


def made_in(out):
    new = [os.path.join(d, f) for d, _, fs in os.walk(os.path.join(out, 'saves')) for f in fs
           if f.endswith('.sf3sav') and 'imported' not in W.container_record(os.path.join(d, f))]
    return new


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('out'); ap.add_argument('--exe', required=True); ap.add_argument('--disc', required=True)
    ap.add_argument('--save', required=True); ap.add_argument('--record', required=True)
    ap.add_argument('--old-exe', help='E: a program from before the count planes')
    ap.add_argument('--steps', default='ABCDE')
    a = ap.parse_args()
    a.exe, a.out = os.path.abspath(a.exe), os.path.abspath(a.out)
    os.makedirs(a.out, exist_ok=True)
    sys.path.insert(0, os.path.join(P.SF3SYNC, 'emu'))
    rep, ok = {}, True
    orig = os.path.join(a.out, 'orig_folder')
    shutil.rmtree(orig, ignore_errors=True)
    img, dev = P.M2.one_record(a.exe, a.save, a.record, os.path.join(a.out, 'one'))
    subprocess.run([a.exe, '--saves', orig, '--import-saves', img], capture_output=True, check=True)
    MOST99, MOST9 = ['--pc-size', 'depot_most=99'], ['--pc-size', 'depot_most=9']
    ks = {}

    def act_a(st, res):
        h = st.h
        K, K2, R = items(h)
        ks.update(K=K, K2=K2, R=R)
        res['items'] = dict(K=K, K2=K2, R=R)
        res['before'] = counts(h, (K, K2, R))
        res['depot_K_added'] = until_refused(h, 'depot_add', K)
        res['depot_K'] = h.call(FN['depot_count'], K, 0)
        res['depot_K_table'] = nibble(bytes(h.read(DEPOT, 256)), K)
        res['depot_K_plane'] = plane(h, 'depot')[K]
        for _ in range(3): h.call(FN['depot_take'], K)
        res['depot_K_after_take'] = h.call(FN['depot_count'], K, 0)
        res['depot_R_added'] = until_refused(h, 'depot_add', R)
        res['depot_R'] = h.call(FN['depot_count'], R, 0)
        res['depot_R_byte'] = bytes(h.read(DEPOT, 256))[bytes(h.read(RARE_INDEX, 300))[R]]
        res['deals_K_added'] = until_refused(h, 'deal_add', K)
        res['deals_K'] = h.call(FN['deal_count'], K, 0)
        for _ in range(2): h.call(FN['deal_take'], K)
        res['deals_K_after_take'] = h.call(FN['deal_count'], K, 0)
        res['planes_before_save'] = {w: nz(plane(h, w)) for w in PLANE}
        W.church_save(st, res)
        res['planes_after_save'] = {w: nz(plane(h, w)) for w in PLANE}

    made = None
    if 'A' in a.steps:
        folder = os.path.join(a.out, 'A_folder'); shutil.rmtree(folder, ignore_errors=True); shutil.copytree(orig, folder)
        out = os.path.join(a.out, 'A')
        r = Run(out, a, folder, MOST99, None, act_a).go()
        new = made_in(out)
        made = new[0] if new else None
        r['container'] = made
        r['container_counts'] = container_counts(made) if made else None
        K, R = ks.get('K'), ks.get('R')
        want_planes = {'depot': {K: 96}, 'deals': {K: 97}}
        good = (r['boot'] and r['after_load'] == {'depot': {}, 'deals': {}}
                and r['depot_K'] == 99 and r['depot_K_table'] == 9 and r['depot_K_plane'] == 99 and r['depot_K_after_take'] == 96
                and r['depot_R'] == 99 and r['depot_R_byte'] == 99 and r['deals_K'] == 99 and r['deals_K_after_take'] == 97
                and r['saved'] and r['planes_before_save'] == want_planes and r['planes_after_save'] == want_planes
                and r['container_counts'] == {'depot_counts': {K: 96}, 'deals_counts': {K: 97}})
        r['ok'] = bool(good); rep['A'] = r; ok &= r['ok']

    def one_folder(name):
        folder = os.path.join(a.out, name + '_folder'); shutil.rmtree(folder, ignore_errors=True)
        os.makedirs(os.path.join(folder, 'internal'))
        shutil.copyfile(made, os.path.join(folder, 'internal', os.path.basename(made)))
        return folder

    if 'B' in a.steps and made:
        K = ks['K']
        junk = {PLANE['depot'] + 3: 0x55, PLANE['depot'] + K: 0x11, PLANE['deals'] + 200: 0x66}

        def act_b(st, res):
            res['counts'] = counts(st.h, (K,))
            W.church_save(st, res)
            res['planes_after_save'] = {w: nz(plane(st.h, w)) for w in PLANE}
        out = os.path.join(a.out, 'B')
        r = Run(out, a, one_folder('B'), MOST99, junk, act_b).go()
        r['container_counts'] = [container_counts(p) for p in made_in(out)]
        good = (r['boot'] and r['pre_seen'] == {'depot': {3: 0x55, K: 0x11}, 'deals': {200: 0x66}}
                and r['after_load'] == {'depot': {K: 96}, 'deals': {K: 97}} and r['counts'] == {K: (96, 97)} and r['saved']
                and r['planes_after_save'] == {'depot': {K: 96}, 'deals': {K: 97}}
                and r['container_counts'] and all(c == {'depot_counts': {K: 96}, 'deals_counts': {K: 97}} for c in r['container_counts']))
        r['ok'] = bool(good); rep['B'] = r; ok &= r['ok']

    if 'C' in a.steps and made:
        K, K2 = ks['K'], ks['K2']

        def act_c(st, res):
            h = st.h
            res['loaded'] = counts(h, (K, K2))
            res['K_add'] = h.call(FN['depot_add'], K)
            res['K_after_add'] = h.call(FN['depot_count'], K, 0)
            h.call(FN['depot_take'], K)
            res['K_after_take'] = h.call(FN['depot_count'], K, 0)
            res['K2_added'] = until_refused(h, 'depot_add', K2)
            res['K2'] = h.call(FN['depot_count'], K2, 0)
            res['K2_plane'] = plane(h, 'depot')[K2]
        r = Run(os.path.join(a.out, 'C'), a, one_folder('C'), MOST9, None, act_c).go()
        k2_had = r['loaded'][K2][0] if r.get('loaded') else None
        good = (r['boot'] and r['loaded'][K] == (96, 97) and r['K_add'] == -1 and r['K_after_add'] == 96 and r['K_after_take'] == 95
                and r['K2'] == 9 and r['K2_added'] == 9 - k2_had and r['K2_plane'] == 0)
        r['ok'] = bool(good); rep['C'] = r; ok &= r['ok']

    if 'D' in a.steps:
        K2 = ks.get('K2')
        junk = {PLANE['depot'] + 5: 0x21, PLANE['deals'] + 7: 0x22, STORES[1] + 9: 0x23}

        def act_d(st, res):
            h = st.h
            k2 = K2 if K2 else items(h)[1]
            res['stores_after_load'] = [nz(plane(h, s)) for s in STORES]
            res['K2_before'] = h.call(FN['depot_count'], k2, 0)
            res['K2_added'] = until_refused(h, 'depot_add', k2)
            res['K2'] = h.call(FN['depot_count'], k2, 0)
        folder = os.path.join(a.out, 'D_folder'); shutil.rmtree(folder, ignore_errors=True); shutil.copytree(orig, folder)
        r = Run(os.path.join(a.out, 'D'), a, folder, [], junk, act_d).go()
        good = (r['boot'] and r['pre_seen'] == {'depot': {5: 0x21}, 'deals': {7: 0x22}} and r['after_load'] == {'depot': {}, 'deals': {}}
                and r['stores_after_load'] == [{}] * 4 and r['K2'] == 9 and r['K2_added'] == 9 - r['K2_before'])
        r['ok'] = bool(good); rep['D'] = r; ok &= r['ok']

    if 'E' in a.steps and made and a.old_exe:
        K = ks['K']

        def act_e(st, res):
            res['nibble_K'] = nibble(bytes(st.h.read(DEPOT, 256)), K)
            res['deals_nibble_K'] = nibble(bytes(st.h.read(DEALS, 256)), K)
        r = Run(os.path.join(a.out, 'E'), a, one_folder('E'), [], None, act_e, exe=os.path.abspath(a.old_exe)).go()
        good = r['boot'] and r['nibble_K'] == 9 and r['deals_nibble_K'] == 9
        r['ok'] = bool(good); rep['E'] = r; ok &= r['ok']

    json.dump(rep, open(os.path.join(a.out, 'depot.json'), 'w'), indent=1, default=str)
    for k, v in rep.items(): print(k, 'PASS' if v['ok'] else 'FAIL')
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
