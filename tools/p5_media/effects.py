"""Battle effects in play (P5 media): every spell at each of its levels, the attack's outcomes and every special
attack's effect (type and variant), each made by the battle's own debug action editor and played in a real battle.

The editor: X048 (S3 file 0x1E5), which X013's action start (0x06080B5C) loads to 0x06048D00 and runs before every
battle action when debug mode (0x06023A1E) and story flag 0x128 are on (docs/DEBUG_FUNCTIONS.md #25, #26: the
action's kind, spell, level, a forced roll result, the critical's special; A applies, B keeps). Both switches are
TEST WRITES here (the translation patcher's "Enable Debug Mode" and the debug menu's Flg would set them; the retail
pad 2 code needs a save the debug menu writes). The force is AI-controlled (the macro's "ai on"), and its monster
allies too ("aimon on", TEST WRITE: their records get the same AI flag; without it the battle waited for their
menus), so every action, the monsters' too, comes to the editor without menus and no button is pressed while the
macro waits for it (a tap that met the editor's first pass applied or kept the action unchanged). Each action gets the
next fire:
- spells (kind MAG): number, level 1..the spell's levels (Work/data/S3/spells.csv; 0x00 and 0x19 have none);
- attacks (kind FIT): the rolls normal, critical, miss, counter, miss and counter;
- specials (kind FIT, roll critical): one special id per (effect type, variant) of Work/data/S3/special_effects.csv;
  the editor's field reaches ids up to 0xBB; a higher id is written into the editor's critical word (0x06087F44)
  after it applies (TEST WRITE, labelled "poked"), the same word the editor's own value goes to.
An action with no target (or none) is kept as it is. The editor running is told by its number buffer (0x060493EC,
just past X048's file: only x048_num writes it, a space first, every pass of the editor's loop) with X048's entry
literal (0x06048D08 = x048_edit) in place; after each fire the macro writes 0 into that buffer's first byte (TEST WRITE,
no code or data reads it: the next editor writes it again), and only while X048's literal is there (the same bytes are
an effect section's once the combat scene loads one). A first version wrote 0 over the entry literal itself: when
X013's reload found X048 already in place the call ran into the 0 and stopped (the test's own write, not the PC).
Item use is left out: with the editor's override X013 takes the typed number as the inventory slot to empty
(x013_use_item), past the unit's record; each item's effect is its spell, fired here at its level.

Beetle cannot follow this route: with the editor loaded before an action (flag 0x128 and debug mode), the first
combat scene of this battle ended in the game's address-error loop there, whether the editor's change was applied or
not; debug mode alone, or neither switch, plays the same action. The PC plays the route. Beetle's pictures of the
effects come from the SF3Sync session's captures instead (refs, below; X046's effect test, synthetic fires).

    python -I tools/p5_media/effects.py plan OUT.json
    python -I tools/p5_media/effects.py macro PLAN.json FROM OUT.txt [--count N] [--dumps 250,400]
    python -I tools/p5_media/effects.py run PLAN.json OUTDIR --exe EXE [--side pc|beetle] [--count N] [--only I,...]
    python -I tools/p5_media/effects.py summary OUTDIR [--side pc|beetle]
    python -I tools/p5_media/effects.py refs OUT [--cap DIR] [--frame N]
    python -I tools/p5_media/effects.py compare PC_OUTDIR BEETLE_OUTDIR [--skip-pictures]

run: macros of --count fires from the battle save (the player's Ch7 image, SFORCE33_03: scene 31.1, Bulzome Temple
Shrines, 36 of the force against 47) until every fire was tried: a run that ends (the battle won or lost, the editor
not coming back within its wait) is followed by one from the next fire. Each fire's mark, the effect id X014 took
(0x0609D36C), the effect sounds 1ST was asked for, faults and hangs are in the runs' logs; summary sums them up, with
EFFECT.BIN's blocks the effect ids reached.
"""
import os, re, sys, csv, json, argparse, subprocess
HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, HERE)
import media

DATA = os.path.join(media.WORK, 'data', 'S3')
SAVE = os.path.join(media.WORK, 'incoming', 'saves_2026-11-02', 'ExternalBackupRAM-Sc3-Ch7.bin') + ':SFORCE33_03'
X048_LIT, X048_WORD = '06048D08', '06048F94'     # X048's entry literal (x048_edit) at its load address
X048_NUM = '060493EC'                             # X048's number buffer (just past its file): a space while it runs
ACT = 0x0605DC00                                  # the action: +0 kind, +2 spell, +4 level, +6 targets, +8 the first
ROLL = '06087F41'                                 # the editor's roll result (X013 0x06087EA0 + 0xA1)
CRIT_WORD = '06087F44'                            # the critical's special the override uses
FX_ID = '0609D36C'                                # X014: the combat scene's effect id
FLAG_128 = ('06030FC5', '01')                     # story flag 0x128: FLAGS (0x06030FA0) + 0x25, bit 0
DEBUG = '06023A1E'
TRACE_CORE = 'P:/sf3-toolchain/beetle-saturn/mednafen_saturn_libretro.dll'   # the core the captures' states are from
CAP_DISC = os.path.join(media.PROJECT, 'SF3Sync', 'GS-9203_V1.001.cue')          # ... and their disc image
LOGIC = '06030C60:4,06023B04:4,0609D36C:2,0605DC00:10,06087F40:8,0602387C:4,060238A0:20'   # + 1ST's effect queue

BOOT = """# power-on, skip the opening, the title, Continue (the only record: the battle save), the battle
until 06024600 1 == 2 3000
wait 120
press START 8 8
until 06024600 1 == 0 3000
wait 300
press START 8 8
until 06030C60 4 == 00010001 3000
tapuntil A 150 06030C60 2 == 001F 6000
ai on
aimon on
tapuntil A 150 06029A18 4 > 00000040 6000
mark battle_on
poke {debug} 1 1
or {f0} 1 {f1}
mark editor_on
""".format(debug=DEBUG, f0=FLAG_128[0], f1=FLAG_128[1])


def plan():
    fires = []
    for r in csv.DictReader(open(os.path.join(DATA, 'spells.csv'), encoding='utf-8')):
        n, lv = int(r['id'], 0), int(r['levels'])
        if n == 0x15: continue                               # Egress ends the battle: last
        for k in range(1, lv + 1):
            fires.append(dict(tag=f's{n:02X}l{k}', what=f"{r['name']} level {k}", kind=1, no=n, lv=k, roll=0, crit=0))
    for roll, nm in ((0, 'attack'), (1, 'critical'), (2, 'miss'), (3, 'counter'), (4, 'miss and counter')):
        fires.append(dict(tag=f'atk{roll}', what=nm, kind=0, no=0, lv=1, roll=roll, crit=1 if roll == 1 else 0))
    pairs = {}
    for r in csv.DictReader(open(os.path.join(DATA, 'special_effects.csv'), encoding='utf-8')):
        pairs.setdefault((int(r['effect_type']), int(r['variant'])), []).append((int(r['key'], 16), r['name']))
    for (t, v), ks in sorted(pairs.items()):
        ks.sort()
        key, name = ks[0]
        fires.append(dict(tag=f't{t:02d}v{v}', what=f'{name} (special 0x{key:02X}, effect type {t} variant {v})', kind=0,
                          no=0, lv=1, roll=1, crit=key if key <= 0xBB else 1, poke=key if key > 0xBB else None))
    fires.append(dict(tag='s15l1', what='Egress level 1 (ends the battle)', kind=1, no=0x15, lv=1, roll=0, crit=0))
    return fires


def macro(fires, idx, dumps):
    """the macro for the fires of the index list `idx`, in that order"""
    ln = [BOOT]
    for i in idx:
        f = fires[i]
        t = f'f{i}'
        x048 = f'jumpif {X048_LIT} 4 != {X048_WORD} {t}_wait'      # X048 not in place (an effect section is):
        # no write to its buffer then, and look again a frame later
        # A tapped (battle messages, a menu) only while X048 isn't in place: its load comes frames before its first
        # pass, so no tap reaches the editor (one that did applied or kept the action as it was: below)
        ln += [f'label {t}', f'until {X048_NUM} 1 == 20 9000', x048,
               'wait 8', x048,
               # still running? (it writes its number buffer every pass; a tap of the wait that met its first pass
               # made it leave with the action as it was, B: nothing kept): else wait for the next action
               f'poke {X048_NUM} 1 0', 'wait 6', x048,
               f'jumpif {X048_NUM} 1 != 20 {t}_wait',
               f'jumpif {ACT:08X} 2 == FFFF {t}_keep',          # no action
               f'jumpif {ACT + 6:08X} 2 == 0 {t}_keep']         # no target
        if f['kind'] == 0:                                   # an attack's fire on an attack only (its target in reach:
            ln.append(f'jumpif {ACT:08X} 2 != 0 {t}_keep')     # a spell's target can be too far for a blow)
        ln += [
               f'adjust {ACT:08X} 2 {f["kind"]} UP DOWN', 'press RIGHT 4 4',
               f'adjust {ACT + 2:08X} 2 {f["no"]} UP DOWN X', 'press RIGHT 4 4',
               f'adjust {ACT + 4:08X} 2 {f["lv"]} UP DOWN', 'press RIGHT 4 4',
               f'adjust {ROLL} 1 {f["roll"]} UP DOWN', 'press RIGHT 4 4',
               f'adjust ={0} {f["crit"]} UP DOWN X',
               'press A 4 4',
               f'jumpif {X048_LIT} 4 != {X048_WORD} {t}_fired',
               f'poke {X048_NUM} 1 0',
               f'label {t}_fired',
               f'mark fire_{i}_{f["tag"]}']
        if f.get('poke'): ln.append(f'poke {CRIT_WORD} 2 {f["poke"]:X}')
        prev = 0
        for d in dumps:
            ln += [f'wait {d - prev}', f'dumpv {i}_{f["tag"]}_{d}']; prev = d
        ln += [f'jump {t}_done', f'label {t}_keep', 'press B 4 4', f'jumpif {X048_LIT} 4 != {X048_WORD} {t}_wait',
               f'poke {X048_NUM} 1 0', f'label {t}_wait', 'wait 1', f'jump {t}', f'label {t}_done']
    ln.append('wait 300\nend')
    return '\n'.join(ln) + '\n'


def done_fires(log):
    return [int(m.group(1)) for f, t in media.read_macro_log(log) for m in [re.match(r'mark fire_(\d+)_', t)] if m]


def cmd_run(a):
    fires = json.load(open(a.plan))
    os.makedirs(a.outdir, exist_ok=True)
    todo = [int(x) for x in a.only.split(',')] if a.only else list(range(a.first, len(fires)))
    k = a.run_from
    while todo:
        d = os.path.join(a.outdir, f'{a.side}_run{k:02d}_from{todo[0]:03d}')
        mac = os.path.join(d, 'macro.txt')
        os.makedirs(d, exist_ok=True)
        open(mac, 'w', newline='\n').write(macro(fires, todo[:a.count], [int(x) for x in a.dumps.split(',') if x]))
        if a.side == 'pc':
            cmd = [sys.executable, '-I', os.path.join(HERE, 'media.py'), 'pc', a.exe, 'S3', mac, d, '--frames', '400000',
                   '--save', SAVE, '--logic', LOGIC, '--pc-arg=--hang-frames', '--pc-arg=6000']
            if a.wav: cmd.append('--wav')
            log = os.path.join(d, 'pc.log')
        else:
            cmd = [sys.executable, '-I', os.path.join(HERE, 'media.py'), 'beetle', 'S3', mac, d, '--frames', '400000',
                   '--save', SAVE, '--logic', LOGIC, '--exe', a.exe]
            if a.wav: cmd.append('--wav')
            log = os.path.join(d, 'emu.log')
        r = subprocess.run(cmd, capture_output=True, text=True)
        open(os.path.join(d, 'runner.txt'), 'w').write(r.stdout + r.stderr)
        got = done_fires(log) if os.path.exists(log) else []
        print(f'run {k}: {len(todo[:a.count])} fires from {todo[0]}: {len(got)} done'
              f'{" (last " + str(got[-1]) + ")" if got else ""}', flush=True)
        if not got:
            print(f'run {k}: no fire made: stopping', flush=True); break
        todo = todo[todo.index(got[-1]) + 1:]
        k += 1


def cmd_summary(a):
    fires = None
    res = dict(runs=[], fires={})
    for d in sorted(os.listdir(a.outdir)):
        p = os.path.join(a.outdir, d)
        if not (os.path.isdir(p) and d.startswith(a.side + '_run')): continue
        log = os.path.join(p, 'pc.log' if a.side == 'pc' else 'emu.log')
        lines = media.read_macro_log(log) if os.path.exists(log) else []
        marks = [(f, t[5:]) for f, t in lines if t.startswith('mark fire_')]
        out = open(os.path.join(p, 'pc_stdout.txt'), errors='replace').read() if a.side == 'pc' and \
            os.path.exists(os.path.join(p, 'pc_stdout.txt')) else ''
        faults = [ln for ln in out.splitlines() if re.search(r'stopped|unmapped|hang:|no host function|exception|'
                                                             r'fatal|crash', ln, re.I)]
        end = [ln for ln in out.splitlines() if 'sf3pc: macro' in ln or 'frames done' in ln]
        # the effect ids X014 took after each fire (the logic log's 0x0609D36C) and the effect sounds 1ST was asked
        # for (its effect queue: write index 0x0602387C, eight ids from 0x060238A0)
        logic = os.path.join(p, 'pc.logic' if a.side == 'pc' else 'emu.logic')
        ids, snd = [], []
        if os.path.exists(logic):
            rng, recs = media.read_log(logic)
            offs, o = {}, 0
            for x, n in rng: offs[x] = o; o += n
            last, wlast = None, None
            for fr, gf, b in recs:
                v = int.from_bytes(b[offs[0x0609D36C]:offs[0x0609D36C] + 2], 'big')
                if v != last: ids.append((fr, v)); last = v
                if 0x0602387C in offs:
                    w = int.from_bytes(b[offs[0x0602387C]:offs[0x0602387C] + 4], 'big') & 7
                    if wlast is not None and w != wlast:
                        i = wlast
                        while i != w:
                            q = offs[0x060238A0] + 4 * i
                            snd.append((fr, int.from_bytes(b[q:q + 4], 'big'))); i = (i + 1) & 7
                    wlast = w
        for j, (f, name) in enumerate(marks):
            nxt = marks[j + 1][0] if j + 1 < len(marks) else 1 << 30
            seen = sorted({v for fr, v in ids if f <= fr < nxt and v != 0xFFFF})
            res['fires'][name] = dict(frame=f, run=d, effect_ids=[f'{v:04X}' for v in seen],
                                      sounds=[f'{v:03X}' for fr, v in snd if f <= fr < nxt])
        res['runs'].append(dict(run=d, fires=len(marks), faults=faults[:5], end=end[-1:] if end else
                                [t for _, t in lines[-1:]]))
    # EFFECT.BIN's blocks reached: a spell's effect id (number | level << 8) by spells.csv's slot, a special's
    # (0x8000 | variant << 8 | type) by effect_types.csv's
    slots = {int(r['id'], 0): int(r['effect_slot']) for r in csv.DictReader(open(os.path.join(DATA, 'spells.csv'),
                                                                                 encoding='utf-8'))}
    tslots = {int(r['type']): int(r['slot']) for r in csv.DictReader(open(os.path.join(DATA, 'effect_types.csv')))}
    blocks = set()
    for v in res['fires'].values():
        for x in v['effect_ids']:
            c = int(x, 16)
            b = tslots.get(c & 0xFF) if c & 0x8000 else slots.get(c & 0xFF)
            if b is not None: blocks.add(b)
    res['blocks'] = sorted(blocks)
    json.dump(res, open(os.path.join(a.outdir, f'{"pc" if a.side == "pc" else "beetle"}_summary.json'), 'w'), indent=1)
    print(json.dumps(dict(runs=res['runs'], fires=len(res['fires']),
                          with_effect=sum(1 for v in res['fires'].values() if v['effect_ids']),
                          blocks=len(res['blocks'])), indent=1))


def cmd_compare(a):
    """the PC's fires against Beetle's (each side's summary): the effect id X014 took, the effect sounds asked for
    (the same ids in the same order: the sounds themselves are the sound test's, in band with Beetle), the pictures
    (GPU = CPU at 1x on the PC's snapshots; Beetle's states through the CPU reference against Beetle's own frames)"""
    import subprocess as sp
    pcs = json.load(open(os.path.join(a.pc, 'pc_summary.json')))['fires']
    ems = json.load(open(os.path.join(a.beetle, 'beetle_summary.json')))['fires']
    rows, same_fx, same_snd, both = [], 0, 0, 0
    for name, p in pcs.items():
        e = ems.get(name)
        if not e: continue
        both += 1
        fx = p['effect_ids'] == e['effect_ids']
        # the effect's own sounds: the ids the effect section and the combat scene asked for; a combat scene's start
        # (the attack's swing, the voice) is the same kind of request on both sides
        sd = p['sounds'] == e['sounds']
        same_fx += fx; same_snd += sd
        if not (fx and sd): rows.append(dict(fire=name, pc_fx=p['effect_ids'], emu_fx=e['effect_ids'],
                                             pc_sounds=p['sounds'], emu_sounds=e['sounds']))
    res = dict(fires_on_both=both, same_effect_id=same_fx, same_sounds=same_snd, differing=rows[:40])
    if not a.skip_pictures:
        binp = os.path.join(media.WORK, 'sf3pc', 'p5media', 'bin')
        gate = dict(snapshots=0, equal=0)
        for d in sorted(os.listdir(a.pc)):
            dd = os.path.join(a.pc, d)
            if not os.path.isdir(dd) or not any(f.endswith('.vdps') for f in os.listdir(dd)): continue
            csvf = os.path.join(dd, 'gpu_vs_cpu.csv')
            if not os.path.exists(csvf):
                sp.run([os.path.join(binp, 'vdpgpu.exe'), '--dir', dd, '--csv', csvf], capture_output=True, text=True)
            for ln in open(csvf).read().splitlines()[1:]:
                x = ln.split(',')
                gate['snapshots'] += 1
                gate['equal'] += x[3] == '0' and x[5] == '0' and x[6] == '0'
        res['gpu_vs_cpu_1x'] = gate
        ref = dict(states=0, equal=0, differing=[])
        for d in sorted(os.listdir(a.beetle)):
            dd = os.path.join(a.beetle, d)
            if not os.path.isdir(dd): continue
            for f in sorted(os.listdir(dd)):
                if not f.endswith('.state'): continue
                st = os.path.join(dd, f); vd = st[:-6] + '.vdps'
                if not os.path.exists(vd):
                    sp.run([sys.executable, os.path.join(REPO, 'tools', 'vdpsnap.py'), 'dump', st, vd, '--ref', media.S3],
                           capture_output=True, text=True, env=dict(os.environ, SF3_WORK=media.WORK))
                if not os.path.exists(vd): continue
                r = sp.run([os.path.join(binp, 'vdpreplay.exe'), vd, '--quiet', '--pick-vram', '--pick-fb',
                            '--pick-vram-split', '--pick-vram-cmd'], capture_output=True, text=True)
                line = [x for x in r.stdout.splitlines() if ',' in x]
                if not line: continue
                c = line[-1].split(',')
                ref['states'] += 1
                if c[9] == '0': ref['equal'] += 1
                else: ref['differing'].append(dict(state=f, vdp1_diff=c[5], vdp2_diff=c[7], full_diff=c[9]))
        res['cpu_vs_beetle'] = ref
    json.dump(res, open(os.path.join(a.pc, 'compare.json'), 'w'), indent=1)
    print(json.dumps({k: v for k, v in res.items() if k != 'differing'}, indent=1))


def cmd_refs(a):
    """the CPU reference against Beetle on the SF3Sync session's effect captures (Work/runs/effect/cap/E<nn>: X046's
    effect test, in X014's debug viewer from a combat-test state, firing every spell at each level and every special
    effect type with its variants: SYNTHETIC fires, labelled so; the PC's own fires are in play): per fire, the captured
    state nearest --frame frames into it, made a snapshot with Beetle's own frame (tools/vdpsnap.py dump --ref) and
    rendered by vdpreplay with its timing oracles: full_diff 0 is the reference drawing what Beetle showed"""
    import subprocess as sp, gzip
    binp = os.path.join(media.WORK, 'sf3pc', 'p5media', 'bin')
    os.makedirs(a.out, exist_ok=True)
    res = dict(fires=0, equal=0, vdp2_equal=0, differing=[])
    tags = {}
    lo, hi = (int(x) for x in a.blocks.split('-'))
    for b in sorted(os.listdir(a.cap)):
        d = os.path.join(a.cap, b)
        if not os.path.isdir(d) or not re.match(r'E\d\d$', b) or not lo <= int(b[1:]) <= hi: continue
        for f in os.listdir(d):
            m = re.match(r'(.+)_f(\d+)\.state\.gz$', f)
            if m and m.group(1)[0] in a.kinds: tags.setdefault((b, m.group(1)), []).append(int(m.group(2)))
    for (b, tag), frames in sorted(tags.items()):
        fr = min(frames, key=lambda x: abs(x - a.frame))
        vd = os.path.join(a.out, f'{b}_{tag}_f{fr}.vdps')
        if not os.path.exists(vd):
            st = os.path.join(a.out, f'tmp{lo}.state')
            open(st, 'wb').write(gzip.decompress(open(os.path.join(a.cap, b, f'{tag}_f{fr}.state.gz'), 'rb').read()))
            sp.run([sys.executable, os.path.join(REPO, 'tools', 'vdpsnap.py'), 'dump', st, vd, '--ref', CAP_DISC],
                   capture_output=True, text=True, env=dict(os.environ, SF3_WORK=media.WORK,
                                                            VDPSNAP_CORE=TRACE_CORE))
        if not os.path.exists(vd): continue
        r = sp.run([os.path.join(binp, 'vdpreplay.exe'), vd, '--quiet', '--pick-vram', '--pick-fb', '--pick-vram-split',
                    '--pick-vram-cmd'], capture_output=True, text=True)
        line = [x for x in r.stdout.splitlines() if ',' in x]
        if not line: continue
        c = line[-1].split(',')
        res['fires'] += 1
        res['equal'] += c[9] == '0'
        res['vdp2_equal'] += c[7] == '0'
        if c[9] != '0': res['differing'].append(dict(block=b, fire=tag, frame=fr, vdp1_diff=int(c[5]),
                                                   vdp2_diff=int(c[7]), full_diff=int(c[9])))
    json.dump(res, open(os.path.join(a.out, f'refs_{a.blocks}_{a.kinds}.json'), 'w'), indent=1)
    print(json.dumps(dict(fires=res['fires'], equal=res['equal'], vdp2_equal=res['vdp2_equal'],
                          differing=len(res['differing'])), indent=1))


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest='cmd', required=True)
    p = sub.add_parser('plan'); p.add_argument('out')
    m = sub.add_parser('macro'); m.add_argument('plan'); m.add_argument('first', type=int); m.add_argument('out')
    m.add_argument('--count', type=int, default=400); m.add_argument('--dumps', default='250,400')
    r = sub.add_parser('run'); r.add_argument('plan'); r.add_argument('outdir')
    r.add_argument('--exe', default=os.path.join(media.WORK, 'sf3pc', 'p5media', 'build', 'sf3pc64.exe'))
    r.add_argument('--side', default='pc'); r.add_argument('--count', type=int, default=400)
    r.add_argument('--first', type=int, default=0); r.add_argument('--dumps', default='250,400')
    r.add_argument('--only', help='the fires (plan indexes, comma separated) instead of all from --first')
    r.add_argument('--run-from', type=int, default=0, help="the first run's number (its folder name)")
    r.add_argument('--wav', action='store_true')
    s = sub.add_parser('summary'); s.add_argument('outdir'); s.add_argument('--side', default='pc')
    rf = sub.add_parser('refs'); rf.add_argument('out')
    rf.add_argument('--cap', default=os.path.join(media.WORK, 'runs', 'effect', 'cap'))
    rf.add_argument('--frame', type=int, default=250)
    rf.add_argument('--blocks', default='0-68'); rf.add_argument('--kinds', default='tsx',
                                                                 help='fire tags: t special types, s spells, x codes')
    c = sub.add_parser('compare'); c.add_argument('pc'); c.add_argument('beetle')
    c.add_argument('--skip-pictures', action='store_true')
    a = ap.parse_args()
    if a.cmd == 'plan':
        f = plan(); json.dump(f, open(a.out, 'w'), indent=0); print(len(f), 'fires')
    elif a.cmd == 'macro':
        fires = json.load(open(a.plan))
        idx = list(range(a.first, min(len(fires), a.first + a.count)))
        open(a.out, 'w', newline='\n').write(macro(fires, idx, [int(x) for x in a.dumps.split(',') if x]))
    elif a.cmd == 'run': cmd_run(a)
    elif a.cmd == 'compare': cmd_compare(a)
    elif a.cmd == 'refs': cmd_refs(a)
    else: cmd_summary(a)


if __name__ == '__main__':
    main()
