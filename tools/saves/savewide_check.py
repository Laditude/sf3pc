"""The wide key of a save (docs/SAVES.md "The wide key") through the game's own menus, on the PC program.

    python -I -B tools/saves/savewide_check.py OUT_DIR --exe BUILD/sf3pc64.exe --disc INSTALL --save IMAGE --record NAME

IMAGE / NAME: a player's S2 save (Work/saves/ExternalBackupRAM-Sc2-Ch1.bin, SFORCE32_04: Saraband's church 54.1). Each step is one
p5_story boot (the one Gabriel's room, Load, the save's scene), then the church's Save by the pad, then reads of the planes.
SF3PC_SAVEWIDE_LOG=1 (test only) makes the program log its calls; the steps read that log.

  S  (SYNTHETIC: spell hi bytes poked into characters 0, 1, 5, 59 (plane indices 188+) and class hi bytes into 0 and 59, after the load) the church's Save: the file's container
     carries "wide" (checks a: the key, c: the file list the Save shows read the existing file and left the planes alone);
  A  (a) the container from S alone in the folder, other bytes (SYNTHETIC) poked into the planes before the Load: after the
     game's Load the planes are S's values (restored, not merged); then Save again: the container still has them;
  R  (SYNTHETIC, wide79: PC_NATIVE.md 27) character 5's record made class 300 and spell 300 (class byte 44 + hi 1, slot 0 byte 44 level 3 +
     hi 1, written into the record and the planes after the load), then the church's Save: the container carries both planes;
  L  (SYNTHETIC) that container alone: after the game's Load the record bytes are the file's (class byte 44, slot 44 / level 3) and the
     planes bring the hi bytes back (class 300, spell 300 in slot 0, level 3); a second Save keeps them.
  B  (b, d) the player's original container (no key) alone, bytes (SYNTHETIC) poked before the Load: after the Load every
     element is 0; then Save: the new container has no wide key and its mod record is the default one (d).
The Bestiary Trackers' kind, bt_records (17 Dec 2026, BT1 B; SAVES.md "The wide key"): the state on the cartridge at 0x227F0800,
4,754 bytes; T, U, V run the program with --opt BESTIARY_TRACKERS=1, W without it:
  T  (SYNTHETIC: a valid state, the head and a few counters, poked after the Load) the church's Save: the container carries
     bt_records, those bytes; then the program's --export-saves of that folder (bkr or bcr, the file's device) still writes it;
  U  T's container alone, other bytes (SYNTHETIC) poked over the state before the Load: after the Load the state is T's
     (restored, head included); the Save again keeps it;
  V  the player's original container (no key) alone, bytes poked before the Load: after the Load the state is all zeros;
  W  BESTIARY_TRACKERS off: T's container alone, bytes poked before the Load: after the Load they are still there (the kind is
     left alone); then Save: the new container has no bt_records, and the save's own size (the header's N, what the file list
     shows) is T's: the Trackers add nothing to the save's bytes.
Writes OUT_DIR/savewide.json and exits 0 when every check holds."""
import os, re, sys, json, shutil, struct, base64, argparse, subprocess
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE)))
import p5_story as P

# the kept bytes, as savewide.cpp's table: the 60 characters are the planes' indices 188-247 ((record - 0x0602BAA0) / 0xB0,
# CHAR_REC(c) = 0x06033BE0 + 0xB0 c). Offsets below: 0-239 spells_unit (character c slot s: c * 4 + s), 240-299 classes_unit (c)
CHAR0 = 188
SPELLS0, CLASSES0 = 0x23100000 + CHAR0 * 4, 0x23200000 + CHAR0
NSPELLS, NCLASSES = 240, 60


def at(off): return SPELLS0 + off if off < NSPELLS else CLASSES0 + off - NSPELLS
POKE_FRAME = 1500


def planes(h): return bytes(h.read(SPELLS0, NSPELLS)) + bytes(h.read(CLASSES0, NCLASSES))
def nz(b): return {i: b[i] for i in range(len(b)) if b[i]}


def container_record(path):
    b = open(path, 'rb').read()
    r = struct.unpack_from('<I', b, 52)[0]
    return b[64:64 + r].decode()


def container_planes(path):
    rec = container_record(path)
    ms, mc = (re.search(r'"%s": "([^"]+)"' % k, rec) for k in ('spells_unit', 'classes_unit'))
    if not ms and not mc: return None
    return (base64.b64decode(ms.group(1)) if ms else bytes(NSPELLS)) + (base64.b64decode(mc.group(1)) if mc else bytes(NCLASSES))


BT, BTN = 0x227F0800, 8 + 339 * 14     # SF3 Decomp cart_map.h CART_BT_ADDR, bestiary_trackers.h BT_BYTES
TRACKERS = ['--opt', 'BESTIARY_TRACKERS=1']


def bt_state():
    """(SYNTHETIC) a valid Trackers state: the head 'BTRK' 0x4254524B, 0x00010153, counters (big-endian u16) in records 0, 120, 338"""
    b = bytearray(BTN)
    struct.pack_into('>II', b, 0, 0x4254524B, 0x00010153)
    for rec, off, v in ((0, 0, 5), (0, 2, 3), (120, 4, 12), (338, 12, 0x0102)): struct.pack_into('>H', b, 8 + rec * 14 + off, v)
    return bytes(b)


def sig(b):
    """a short summary of state bytes for the report"""
    import hashlib
    return 'zeros' if not any(b) else f'{hashlib.sha1(b).hexdigest()[:12]} ({sum(1 for x in b if x)} non-zero)'


def container_bt(path):
    """a container's bt_records bytes (None: no such key)"""
    m = re.search(r'"bt_records": "([^"]+)"', container_record(path))
    return base64.b64decode(m.group(1)) if m else None


def container_n(path):
    """the save's own size N (the header's +12)"""
    return struct.unpack_from('<I', open(path, 'rb').read(), 12)[0]


class Run:
    """one boot to the loaded save, then the commands of `act(story, res)`; pc: more program arguments; pre_bt: bytes written over
    the Trackers' state at POKE_FRAME (before the Load)"""
    def __init__(self, out, a, folder, pre, act, pc=None, pre_bt=None):
        self.out, self.a, self.folder, self.pre, self.act = out, a, folder, pre, act
        self.pc, self.pre_bt = pc or [], pre_bt
        self.res = {}

    def go(self):
        run = self
        orig_tick, orig_run = P.Story.tick, P.Story.run

        def tick(st, buttons=()):
            r = orig_tick(st, buttons)
            if st.h.frame == POKE_FRAME and run.pre:
                for off, v in run.pre.items(): st.h.write(at(off), bytes([v]))
            if st.h.frame == POKE_FRAME and run.pre_bt: st.h.write(BT, run.pre_bt)
            if st.h.frame == POKE_FRAME + 4 and 'pre_seen' not in run.res:
                run.res['pre_seen'] = nz(planes(st.h))
                run.res['_pre_bt'] = bytes(st.h.read(BT, BTN))
            return r

        def story_run(st):
            ok = st.boot()
            run.res['boot'] = bool(ok)
            run.res['after_load'] = nz(planes(st.h))
            run.res['_after_load_bt'] = bytes(st.h.read(BT, BTN))
            run.act(st, run.res)
            run.res['_after_save_bt'] = bytes(st.h.read(BT, BTN))
            st.h.close()
            return 0

        P.Story.tick, P.Story.run = tick, story_run
        orig_init = P.Story.__init__

        def init(st, args):
            orig_init(st, args)
            # the run's save folder: exactly the containers of `folder` (the program reads it at the first BUP_Init)
            shutil.rmtree(st.saves, ignore_errors=True)
            shutil.copytree(run.folder, st.saves)

        P.Story.__init__ = init
        a = self.a
        sys.argv = ['p5_story', self.out, '--exe', a.exe, '--disc', a.disc, '--campsel', 's2', '--save', a.save,
                    '--record', a.record] + ['--pc-arg=' + x for x in self.pc]
        env = dict(os.environ, SF3PC_SAVEWIDE_LOG='1')
        os.environ.update(env)
        try:
            P.main()
        finally:
            P.Story.tick, P.Story.run, P.Story.__init__ = orig_tick, orig_run, orig_init
        self.res['log'] = [l for l in open(os.path.join(self.out, 'pc_stderr.txt'), errors='replace') if 'savewide' in l]
        return self.res


REC5 = 0x06033BE0 + 5 * 0xB0           # character 5's record (plane index 193)
RPOKE = {REC5 + 0x78: b',', REC5 + 0x24: b',', REC5 + 0x25: b''}     # class byte 44; spell slot 0: id 44, level 3


def rec5(h):
    """character 5's class byte, spell slot 0 (id, level), and the planes' hi bytes of both: what R makes and L must see again"""
    r = bytes(h.read(REC5, 0xB0))
    pl = planes(h)
    return dict(class_byte=r[0x78], spell_id=r[0x24], spell_lvl=r[0x25], class_hi=pl[NSPELLS + 5], spell_hi=pl[5 * 4])


def church_save(st, res, poke=None, rec=None):
    """the Save of Saraband's church by the pad: C through the priest's lines to the icon menu, DOWN to Save, then C until the
    program has written (the log's 'write 0x' line)"""
    h = st.h
    def log_n():
        try: return sum('savewide: write' in l for l in open(os.path.join(st.out, 'pc_stderr.txt'), errors='replace'))
        except OSError: return 0
    for _ in range(25):
        for _ in range(3): st.tick({'C'})
        for _ in range(37): st.tick()
    for _ in range(3): st.tick({'DOWN'})
    for _ in range(20): st.tick()
    if poke:
        for off, v in poke.items(): h.write(at(off), bytes([v]))
    if rec:
        for a_, v_ in rec.items(): h.write(a_, v_)
    res['before_save'] = nz(planes(h))
    res['rec5_before_save'] = rec5(h)
    n0 = log_n()
    for i in range(20):
        for _ in range(3): st.tick({'C'})
        for _ in range(57): st.tick()
        if log_n() > n0: break
    for _ in range(60): st.tick()
    res['saved'] = log_n() > n0
    res['after_save'] = nz(planes(h))
    res['rec5_after_save'] = rec5(h)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('out'); ap.add_argument('--exe', required=True); ap.add_argument('--disc', required=True)
    ap.add_argument('--save', required=True); ap.add_argument('--record', required=True)
    ap.add_argument('--steps', default='SAB', help='S A B (the planes), R L (SYNTHETIC: a record made class 300 / spell 300), '
                    'T U V W (the Bestiary Trackers\' state, bt_records)')
    a = ap.parse_args()
    a.exe, a.out = os.path.abspath(a.exe), os.path.abspath(a.out)
    os.makedirs(a.out, exist_ok=True)
    sys.path.insert(0, os.path.join(P.SF3SYNC, 'emu'))
    rep, ok = {}, True
    # the player's original container alone (no key): the import of the one record
    orig = os.path.join(a.out, 'orig_folder')
    shutil.rmtree(orig, ignore_errors=True)
    img, dev = P.M2.one_record(a.exe, a.save, a.record, os.path.join(a.out, 'one'))
    subprocess.run([a.exe, '--saves', orig, '--import-saves', img], capture_output=True, check=True)
    SYN = {0: 0x01, 6: 0x02, 23: 0x03, 237: 0x7F, 240: 0x01, 299: 0x02}   # spells: characters 0 slot 0, 1 slot 2, 5 slot 3, 59 slot 1; classes: 0, 59
    made = None
    if 'S' in a.steps:
        folder = os.path.join(a.out, 'S_folder'); shutil.rmtree(folder, ignore_errors=True); shutil.copytree(orig, folder)
        r = Run(os.path.join(a.out, 'S'), a, folder, None, lambda st, res: church_save(st, res, SYN)).go()
        new = [os.path.join(d, f) for d, _, fs in os.walk(os.path.join(a.out, 'S', 'saves')) for f in fs
               if f.endswith('.sf3sav') and 'imported' not in container_record(os.path.join(d, f))]
        made = new[0] if new else None
        r['container'] = made
        r['container_planes'] = nz(container_planes(made)) if made and container_planes(made) else None
        good = r['saved'] and r['before_save'] == SYN and r['after_save'] == SYN and r['container_planes'] == SYN
        r['ok'] = good; rep['S'] = r; ok &= good
    if 'A' in a.steps and made:
        folder = os.path.join(a.out, 'A_folder'); shutil.rmtree(folder, ignore_errors=True)
        os.makedirs(os.path.join(folder, 'internal'))
        shutil.copyfile(made, os.path.join(folder, 'internal', os.path.basename(made)))
        junk = {3: 0x55, 100: 0x66, 250: 0x44}
        r = Run(os.path.join(a.out, 'A'), a, folder, junk, lambda st, res: church_save(st, res)).go()
        new = [os.path.join(d, f) for d, _, fs in os.walk(os.path.join(a.out, 'A', 'saves')) for f in fs if f.endswith('.sf3sav')]
        r['container_planes'] = [nz(container_planes(p) or b'') for p in new]
        good = (r['pre_seen'] == junk and r['after_load'] == SYN and r['saved'] and r['after_save'] == SYN
                and all(c == SYN for c in r['container_planes']))
        r['ok'] = good; rep['A'] = r; ok &= good
    WANT = dict(class_byte=44, spell_id=44, spell_lvl=3, class_hi=1, spell_hi=1)
    if 'R' in a.steps:
        folder = os.path.join(a.out, 'R_folder'); shutil.rmtree(folder, ignore_errors=True); shutil.copytree(orig, folder)
        r = Run(os.path.join(a.out, 'R'), a, folder, None,
                lambda st, res: church_save(st, res, {NSPELLS + 5: 1, 5 * 4: 1}, RPOKE)).go()
        new = [os.path.join(d, f) for d, _, fs in os.walk(os.path.join(a.out, 'R', 'saves')) for f in fs
               if f.endswith('.sf3sav') and 'imported' not in container_record(os.path.join(d, f))]
        made_r = new[0] if new else None
        r['container'] = made_r
        r['container_planes'] = nz(container_planes(made_r)) if made_r and container_planes(made_r) else None
        r['ok'] = (r['saved'] and r['rec5_before_save'] == WANT and r['container_planes'] == {NSPELLS + 5: 1, 5 * 4: 1})
        rep['R'] = r; ok &= r['ok']
        made = made_r
        if 'L' in a.steps and made_r:
            folder = os.path.join(a.out, 'L_folder'); shutil.rmtree(folder, ignore_errors=True)
            os.makedirs(os.path.join(folder, 'internal'))
            shutil.copyfile(made_r, os.path.join(folder, 'internal', os.path.basename(made_r)))
            junk = {44: 0x66, 250: 0x44}                          # other plane bytes poked before the Load: restored, not merged
            r2 = Run(os.path.join(a.out, 'L'), a, folder, junk, lambda st, res: church_save(st, res)).go()
            new = [os.path.join(d, f) for d, _, fs in os.walk(os.path.join(a.out, 'L', 'saves')) for f in fs if f.endswith('.sf3sav')]
            r2['container_planes'] = [nz(container_planes(p) or b'') for p in new]
            r2['rec5_after_load'] = None
            good = (r2['pre_seen'] == junk and r2['after_load'] == {NSPELLS + 5: 1, 5 * 4: 1} and r2['saved']
                    and r2['rec5_before_save'] == WANT and r2['rec5_after_save'] == WANT
                    and all(c == {NSPELLS + 5: 1, 5 * 4: 1} for c in r2['container_planes']))
            r2['ok'] = good; rep['L'] = r2; ok &= good
    if 'B' in a.steps:
        folder = os.path.join(a.out, 'B_folder'); shutil.rmtree(folder, ignore_errors=True); shutil.copytree(orig, folder)
        junk = {0: 0x09, 77: 0x08, 241: 0x07}
        r = Run(os.path.join(a.out, 'B'), a, folder, junk, lambda st, res: church_save(st, res)).go()
        news = [os.path.join(d, f) for d, _, fs in os.walk(os.path.join(a.out, 'B', 'saves')) for f in fs
                if f.endswith('.sf3sav') and 'imported' not in container_record(os.path.join(d, f))]
        recs = [container_record(p) for p in news]
        r['new_records'] = recs
        good = (r['pre_seen'] == junk and r['after_load'] == {} and r['saved'] and r['after_save'] == {} and bool(recs)
                and all('wide' not in x and x.count('\n') == 1 and x.endswith('"mods": []}\n') for x in recs))
        r['ok'] = good; rep['B'] = r; ok &= good
    ok &= bt_steps(a, orig, rep)
    for r in rep.values():
        for k in [k for k in r if k.startswith('_')]: r[k[1:]] = sig(r.pop(k))
    json.dump(rep, open(os.path.join(a.out, 'savewide.json'), 'w'), indent=1, default=str)
    for k, v in rep.items(): print(k, 'PASS' if v['ok'] else 'FAIL')
    return 0 if ok else 1


def bt_steps(a, orig, rep):
    """T U V W: the Bestiary Trackers' kind (the docstring)"""
    ok, SYN, made = True, bt_state(), None
    junk = bytes((i * 7 + 3) & 0xFF for i in range(BTN))
    def news(run):
        return [os.path.join(d, f) for d, _, fs in os.walk(os.path.join(a.out, run, 'saves')) for f in fs
                if f.endswith('.sf3sav') and 'imported' not in container_record(os.path.join(d, f))]
    def alone(name, src):
        folder = os.path.join(a.out, name + '_folder'); shutil.rmtree(folder, ignore_errors=True)
        os.makedirs(os.path.join(folder, 'internal'))
        shutil.copyfile(src, os.path.join(folder, 'internal', os.path.basename(src)))
        return folder
    if 'T' in a.steps:
        folder = os.path.join(a.out, 'T_folder'); shutil.rmtree(folder, ignore_errors=True); shutil.copytree(orig, folder)
        r = Run(os.path.join(a.out, 'T'), a, folder, None, lambda st, res: church_save(st, res, rec={BT: SYN}), pc=TRACKERS).go()
        new = news('T')
        made = new[0] if new else None
        r['container'] = made
        r['container_bt'] = sig(container_bt(made) or b'') if made else None
        r['n'] = container_n(made) if made else None
        fmt = 'bcr' if made and os.path.basename(os.path.dirname(made)) == 'cartridge' else 'bkr'     # (the device it was written on)
        ex = os.path.join(a.out, 'T', 'export.' + fmt)
        e = subprocess.run([a.exe, '--saves', os.path.join(a.out, 'T', 'saves'), '--export-saves', ex, '--format', fmt],
                           capture_output=True, text=True)
        name = open(made, 'rb').read()[24:35].rstrip(b'\0') if made else b'?'
        r['export'] = dict(rc=e.returncode, size=os.path.getsize(ex) if os.path.exists(ex) else None,
                           has_name=os.path.exists(ex) and name in open(ex, 'rb').read(), out=(e.stdout + e.stderr)[-300:])
        good = bool(r['saved'] and made and container_bt(made) == SYN and r['export']['rc'] == 0 and r['export']['has_name'])
        r['ok'] = good; rep['T'] = r; ok &= good
    if 'U' in a.steps and made:
        r = Run(os.path.join(a.out, 'U'), a, alone('U', made), None, lambda st, res: church_save(st, res), pc=TRACKERS, pre_bt=junk).go()
        new = news('U') + [os.path.join(d, f) for d, _, fs in os.walk(os.path.join(a.out, 'U', 'saves')) for f in fs
                           if f.endswith('.sf3sav')]
        r['containers_bt'] = sorted({sig(container_bt(p) or b'') for p in new})
        good = (r['_pre_bt'] == junk and r['_after_load_bt'] == SYN and r['saved'] and r['_after_save_bt'] == SYN
                and all(container_bt(p) == SYN for p in new))
        r['ok'] = good; rep['U'] = r; ok &= good
    if 'V' in a.steps:
        folder = os.path.join(a.out, 'V_folder'); shutil.rmtree(folder, ignore_errors=True); shutil.copytree(orig, folder)
        r = Run(os.path.join(a.out, 'V'), a, folder, None, lambda st, res: None, pc=TRACKERS, pre_bt=junk).go()
        good = r['_pre_bt'] == junk and not any(r['_after_load_bt'])
        r['ok'] = good; rep['V'] = r; ok &= good
    if 'W' in a.steps and made:
        r = Run(os.path.join(a.out, 'W'), a, alone('W', made), None, lambda st, res: church_save(st, res), pre_bt=junk).go()
        new = [p for p in news('W') if os.path.basename(p) != os.path.basename(made)] or news('W')
        r['containers_bt'] = sorted({sig(container_bt(p) or b'') for p in new})
        r['n'] = [container_n(p) for p in new] + [container_n(made)]          # (the save's own size: without the Trackers = with them)
        good = (r['_pre_bt'] == junk and r['_after_load_bt'] == junk and r['saved'] and r['_after_save_bt'] == junk
                and bool(new) and all(container_bt(p) is None for p in new) and len(set(r['n'])) == 1)
        r['ok'] = good; rep['W'] = r; ok &= good
    return ok


if __name__ == '__main__':
    sys.exit(main())
