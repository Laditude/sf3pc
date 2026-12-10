"""Scripted runs headless, checked for faults, hangs and logic splits (M2, docs/PLAN.md P4; the nightly can add it as a
step, as tools/nightly_pc.py runs its own).

    python -I tools/m2_runs.py OUT_DIR [--exe BUILD\\sf3pc64.exe] [--runs tools/m2_runs.json] [--only NAME,...]
                               [--set quick|all] [--jobs N] [--beetle] [--frames-scale X] [--slim] [--sgl-check] [--sgl-e2] [--sgl-native-check] [--sgl-native]

Each run (tools/m2_runs.json) is a pad script from power-on (`--input`), optionally from one of the player's saves
(an emulator backup image and the record kept: only that record is imported, so Gabriel's Continue loads it), with the
force's units AI-controlled (`--ai-vs-ai 1`, test only: the flag goes on a unit at the end of the frame it is on
the field, on both sides, so the run lists use 1, not a frame in the middle of a state) for AI-vs-AI battles. The PC side runs through
runtime/scu_dsp/tests/lockstep_input.py's `pc` (headless, the logic log, the anchors Beetle needs), with
`--hang-frames`. Per run:
- fault: the program stopped (sf3pc's fatal stops: kept code stopped or past its budget, a call with no host function,
  any other `sf3pc:` stop), ended with another exit code (a crash), or logged an unmapped access;
- hang: `--hang-frames` (nothing that shows the game going on changed for that many frames, input-driven screens
  included) or the wall-clock time-out (no frames at all);
- course: the scenes it went through; for a battle run (ai_from) whether the battle ended within the frame budget and
  how (the force or the enemies left standing), else "budget";
- with --sgl-check, gate E0 of the SGL-level path (docs/SGL_PATH.md section 4; p0/src/sgltap.cpp): at every drawing
  start the list the exact back end builds from the scene list against VDP1 VRAM, word for word; a run with a
  difference is a fault (runs with a program of their own, P6's images, are not checked);
- with --sgl-e2, gate E2's comparison (docs/SGL_PATH.md section 9.6; runtime/video/enhanced/e2.cpp): the float front end's
  enhanced list against the exact records every frame; the summary is in sgl_e2.txt (frames with a worse or missing
  polygon in sgl_e2.txt.frames) and its numbers go on the run's line; reported, never a fault;
- with --sgl-native-check, gate E1 (docs/SGL_PATH.md section 9, SG5; p0/src/sglnative.cpp): at every slave signal the game's
  own C for SGL's slave runs on a shadow of the memory and its result is compared word for word with the interpreter's
  (the records, the DMA table, the master-visible state); a run with a difference is a fault. --sgl-native runs the slave
  as that C (the sf3pc.ini switch [video] sgl_native);
- an image made by SF3Sync's builder (P6): the run names its disc (a .cue path), the program built for it ("exe":
  m3/build.py --image) and the image's units folder ("image": m3/tools/image_units.py's; the Beetle side's watches then
  follow the image's layout, SF3PC_IMAGE); an install's banks (P6, docs/INSTALL.md "The banks"): the run's disc is the
  install folder, the generic program runs it, and "beetle_disc" names the builder's image of the same export for Beetle;
- with --beetle (runs marked "beetle"): Beetle gets the same presses at the same game moments (lockstep_input.py
  `beetle`, A taps of its own once the runs part: --free-after), and p0/tools/lockstep_pc.py compares the logic:
  EQUAL, or the first difference classified: "drift" when SGL's random state already differed between the two at
  the last equal state and the first difference is in the turn order or the units' records (the turn order, hits
  and AI choices follow it: the AI-drift rule), "split" otherwise (to look at: event flags or other game state
  parting, or logic parting with the random state equal, is not the drift the rule allows).
- with --record-ref FILE / --check-ref FILE: the PC reference (docs/PC_NATIVE.md, "The PC reference set"): every run's
  measurements as numbers and hashes (course, end frame, E0 totals, the logic logs' and the saves' hashes; a save's hash
  without the program's version string) written to FILE, or a rerun compared with it (any difference: exit 1);
  --rehash-saves REF converts a format-1 reference (its save hashes over the whole file) from its kept run folders;
OUT_DIR/summary.txt (one page) and summary.json; exit 0 when no run had a fault or a hang (and, with --beetle, no
"split"), 1 otherwise. Inputs that aren't there (the player's saves are never in git) skip their run, listed.
"""
import os, re, sys, json, time, shutil, struct, hashlib, argparse, subprocess
from concurrent.futures import ThreadPoolExecutor
HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
PROJECT = os.path.normpath(os.environ.get('SF3_PROJECT') or os.path.join(REPO, '..'))
WORK = os.environ.get('SF3_WORK', os.path.join(PROJECT, 'Work'))
DISCS = {'S3': os.path.join(PROJECT, 'SF3Sync', 'Shining Force III - Scenario 3 - Hyouheki no Jashinguu (Japan).cue')}
LOCK = os.path.join(REPO, 'runtime', 'scu_dsp', 'tests', 'lockstep_input.py')
LOCKPC = os.path.join(REPO, 'p0', 'tools', 'lockstep_pc.py')
GS, CHARS, MONS, REC = 0x06030C50, 0x06033BE0, 0x060312A0, 0xB0
SGL_RNG = 0x060FFF3C


def run_tree(cmd, timeout=None, env=None):
    """subprocess.run(capture_output, text) whose time limit ends the whole process tree this call started (the
    lockstep script's sf3pc64.exe too, which subprocess.run's kill of the script alone left running), and nothing
    else: taskkill /T follows only the parent links of the started process"""
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env)
    try:
        out, err = p.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        if os.name == 'nt': subprocess.run(['taskkill', '/T', '/F', '/PID', str(p.pid)], capture_output=True)
        p.kill()
        out, err = p.communicate()
        raise subprocess.TimeoutExpired(cmd, timeout, out, err)
    return subprocess.CompletedProcess(cmd, p.returncode, out, err)


def subst(v):
    return v.replace('{work}', WORK).replace('{repo}', REPO).replace('{project}', PROJECT) if isinstance(v, str) else v


def read_log(path):
    d = open(path, 'rb').read()
    k = struct.unpack_from('<I', d, 8)[0]
    ranges = [struct.unpack_from('<II', d, 12 + 8 * i) for i in range(k)]
    size, p, recs = sum(n for _, n in ranges), 12 + 8 * k, []
    while p + 8 + size <= len(d):
        fr, gf = struct.unpack_from('<II', d, p)
        recs.append((fr, gf, d[p + 8:p + 8 + size])); p += 8 + size
    return ranges, recs


def reader(ranges, b):
    offs, o = [], 0
    for a, n in ranges: offs.append((a, n, o)); o += n
    def rd(addr, n):
        for a, ln, o in offs:
            if a <= addr and addr + n <= a + ln: return b[o + addr - a:o + addr - a + n]
        return None
    return rd


def units(rd):
    """force standing, force on the field, enemies standing, enemies on the field"""
    fs = fo = es = eo = 0
    for base, enemy in ((CHARS, False), (MONS, True)):
        for i in range(60):
            r = base + REC * i
            on, side, hp = rd(r + 0x99, 1)[0], rd(r + 0x97, 1)[0], struct.unpack('>h', rd(r + 0x82, 2))[0]
            if not on or (enemy and not side): continue
            if enemy: eo += 1; es += hp > 0
            else: fo += 1; fs += hp > 0
    return fs, fo, es, eo


def course(path, ai_from):
    ranges, recs = read_log(path)
    scenes, last = [], None
    battle = None
    for fr, gf, b in recs:
        rd = reader(ranges, b)
        sc = struct.unpack('>HH', rd(GS + 0x10, 4))
        if sc != last: scenes.append([fr, f'{sc[0]}.{sc[1]}']); last = sc
        if ai_from and fr >= ai_from:
            u = units(rd)
            if battle is None and u[1] and u[3]: battle = dict(scene=list(sc), from_frame=fr, start=u)
            if battle and not battle.get('end'):
                if sc[0] != battle['scene'][0]:
                    battle['end'] = dict(frame=fr, to=f'{sc[0]}.{sc[1]}', outcome=battle.get('outcome', '?'))
                elif u[1] or u[3]:
                    battle['last'] = u
                    # enemies left standing when the battle's scene is left: a loss (a key character fell; the
                    # force wakes in a church) or an Egress
                    battle['outcome'] = 'won' if u[2] == 0 and u[0] else 'lost'
    if battle and not battle.get('end'):
        battle['end'] = None
    return dict(scenes=scenes, battle=battle, last_frame=recs[-1][0] if recs else 0)


FATAL = re.compile(r'^sf3pc: (?!units loaded|sound|CD |disc:|slave CPU|kept SH-2 code run|frames done|BIOS routine|BIOS-range|'
                   r'--rng-seed|CD buffer|read of|write of|SMPC|import|  )(.*)$')


def e2_numbers(text):
    """gate E2's comparison line of a run's output (runtime/video/enhanced/e2.cpp), or None"""
    m = re.search(r'E2 polygons compared (\d+): exact (\d+), within one dot (\d+), worse (\d+); missing in the enhanced list (\d+), '
                  r'missing in the records (\d+); order: (\d+) matched items out of place in (\d+) frames', text)
    return dict(zip(('polys', 'exact', 'within1', 'worse', 'miss_enh', 'miss_rec', 'order', 'order_frames'), map(int, m.groups()))) if m else None


def bios_reads(text):
    """sf3pc64 --low-log's first sightings: [address, size, frame, the functions entered last] per distinct read"""
    out = []
    for m in re.finditer(r'^sf3pc: BIOS-range (read|write) of 0x([0-9A-F]+) \(size (\d)[^)]*\) at frame (\d+), calls ([0-9A-F ]+)',
                         text, re.M):
        out.append(dict(kind=m.group(1), addr=m.group(2), size=int(m.group(3)), frame=int(m.group(4)),
                        calls=m.group(5).split()))
    return out


def faults(text, code):
    out = []
    for ln in text.splitlines():
        if '(unmapped)' in ln: out.append(dict(kind='unmapped', what=ln[len('sf3pc: '):]))
    fatal = [m.group(1) for m in map(FATAL.match, text.splitlines()) if m]
    calls = next((ln for ln in text.splitlines() if ln.startswith('last calls')), '')
    at = next((ln.strip() for ln in text.splitlines() if ln.startswith('  at frame')), '')
    if code == 2 and fatal:
        msg = fatal[-1]
        out.append(dict(kind='hang' if msg.startswith('hang:') else 'stop', what=msg, calls=calls, at=at))
    elif code is None:                  # (no exit code and no "frames done": the program never ran, e.g. it could not start)
        out.append(dict(kind='crash', what='no exit code: the program did not report (did it start? see pc_stdout.txt)', calls=calls, at=at))
    elif code not in (0, 2):
        out.append(dict(kind='crash', what=f'exit code {code} ({code & 0xFFFFFFFF:#x})', calls=calls, at=at))
    return out


def one_record(exe, image, record, dest):
    """the image's record alone, as a Mednafen image (.bcr for the cartridge, .bkr internal): the player's save,
    unchanged, without the others (so Continue loads it)"""
    tmp = dest + '.tmp'
    shutil.rmtree(tmp, ignore_errors=True)
    r = subprocess.run([exe, '--saves', tmp, '--import-saves', image], capture_output=True, text=True)
    if r.returncode: raise RuntimeError(f'import {image}: {r.stdout}{r.stderr}')
    dev = None
    for d in ('cartridge', 'internal'):
        folder = os.path.join(tmp, d)
        if not os.path.isdir(folder): continue
        for f in os.listdir(folder):
            if f[:-len('.sf3sav')] == record: dev = d
            else: os.remove(os.path.join(folder, f))
    if not dev: raise RuntimeError(f'{record} is not in {image}')
    out = dest + ('.bcr' if dev == 'cartridge' else '.bkr')
    r = subprocess.run([exe, '--saves', tmp, '--export-saves', out, '--format', 'bcr' if dev == 'cartridge' else 'bkr',
                        '--from', dev], capture_output=True, text=True)
    if r.returncode: raise RuntimeError(f'export {record}: {r.stdout}{r.stderr}')
    shutil.rmtree(tmp, ignore_errors=True)
    return out, dev


def script_continue_ai(path, frames):
    """Continue with a save: Start at the title, A through Gabriel's lines and the list (as the saves proof), then A
    for 3 frames in every 20 (an AI battle's dialogue, as SF3Sync's AI-vs-AI tests tap)"""
    ln = ['# m2_runs.py continue_ai: title Start, A every 150 frames through Gabriel and the list, then A 3 in 20',
          '6400-6408 START']
    ln += [f'{f}-{f + 8} A' for f in range(6700, 8701, 150)]
    ln += [f'{f + 10}-{f + 12} A' for f in range(8800, frames, 20)]
    open(path, 'w').write('\n'.join(ln) + '\n')


def classify(rundir):
    """the Beetle comparison's verdict and the drift class of its first difference"""
    r = subprocess.run([sys.executable, '-I', LOCKPC, 'compare', os.path.join(rundir, 'emu.logic'),
                        os.path.join(rundir, 'pc.logic'), '--json', os.path.join(rundir, 'compare.json')],
                       capture_output=True, text=True)
    try: res = json.load(open(os.path.join(rundir, 'compare.json')))
    except Exception: return dict(verdict='no comparison', detail=(r.stdout + r.stderr)[-400:])
    out = dict(verdict=res['verdict'])
    try: stuck = json.load(open(os.path.join(rundir, 'emu_presses.json'))).get('stuck')
    except Exception: stuck = None
    if res['verdict'].startswith('EQUAL'):
        out['class'] = 'equal'
        if stuck and 'SHORTER' in res['verdict']:
            # Beetle waited for a press's game moment that didn't come (equal so far; the anchoring lost the step)
            out['class'] = 'equal until Beetle waited'
            out['beetle_waiting'] = stuck[:3]
        if res.get('last'): out['last'] = res['last']
        return out
    out.update(pc_frame=res['pc_frame'], emu_frame=res['emu_frame'], first_bytes=res.get('first_bytes', [])[:8])
    def rng_before(path, frame):
        ranges, recs = read_log(path)
        prev = [b for fr, gf, b in recs if fr < frame]
        if not prev: return None
        rd = reader(ranges, prev[-1])
        v = rd(SGL_RNG, 4)
        return v.hex().upper() if v else None
    pr = rng_before(os.path.join(rundir, 'pc_full.logic'), res['pc_frame'])
    er = rng_before(os.path.join(rundir, 'emu_full.logic'), res['emu_frame'])
    out.update(rng_pc=pr, rng_emu=er)
    a0 = int(out['first_bytes'][0].split()[0], 16) if out['first_bytes'] else 0
    out['where'] = what_is(a0)
    # drift: the random state already differed AND the first difference is where battles draw on it (the turn order,
    # the units' records: hits, damage, statuses, level-ups, the AI's word); anything else (event flags, the game
    # state's other fields) is a split to look at, whatever the random state
    random_place = GS + 44 <= a0 < GS + 44 + 2 * 101 or CHARS <= a0 < CHARS + 60 * REC or MONS <= a0 < MONS + 60 * REC
    out['class'] = 'drift' if pr and er and pr != er and random_place else 'split'
    return out


def what_is(a):
    """the first differing byte's meaning (the game's data; docs: SF3Sync BATTLE_TABLES.md, x007.c, x012.c)"""
    if GS + 44 <= a < GS + 44 + 2 * 101:
        return 'the turn order (GS +44): x007_turn_order 0x06056B18, keys + s1st_rand16 (random)'
    for base, who in ((CHARS, 'character'), (MONS, 'monster')):
        if base <= a < base + 60 * REC:
            k, o = divmod(a - base, REC)
            f = {0x82: 'HP', 0x83: 'HP', 0x84: 'MP', 0x74: 'AI word (X012)', 0x75: 'AI word (X012)',
                 0x76: 'AI word (X012)', 0x77: 'AI word (X012)', 0x95: 'EXP'}.get(o, f'+{o:#x}')
            return f'{who} record {k + (0x80 if who == "monster" else 0):#x} {f}'
    if GS <= a < GS + 0x350: return f'game state +{a - GS:#x}'
    return f'{a:#010x}'


P5 = os.path.join(HERE, 'p5_story.py')


def run_story(a, spec, exe):
    """a run of tools/p5_story.py (P5: a story stretch from one of the player's saves to a scene, or a walk plan): its
    faults, hangs and course; with --beetle (runs marked "beetle") the same rules on Beetle and the comparison"""
    name = spec['name']
    d = os.path.join(a.out, name)
    shutil.rmtree(d, ignore_errors=True); os.makedirs(d)
    res = dict(name=name, what=spec.get('what', ''), expect=spec.get('expect'), kind='story')
    args = [subst(x) for x in spec['story']]
    need = [x for x in args if os.sep in os.path.normpath(x) and x.lower().endswith(('.bin', '.bcr', '.bkr', '.cue'))] + [exe]
    need += [args[i + 1] for i, x in enumerate(args[:-1]) if x == '--disc']      # (an install folder too: P6)
    missing = [p for p in need if not os.path.exists(p)]
    if missing:
        res.update(result='SKIP', why='missing: ' + ', '.join(missing)); return res
    cmp_ = a.beetle and spec.get('beetle')
    pc_extra = ['--logic', '--seed', spec.get('seed', '1AD5FE49@0602BBB4'), '--low-read', '50=20,51=00'] if cmp_ else []
    own = bool(spec.get('exe'))                                    # (a program of its own, an image's: no checks)
    e0 = a.sgl_check and not own
    e1 = a.sgl_native_check and not own
    if e0: pc_extra += ['--pc-arg=--sgl-check', f'--pc-arg={os.path.join(d, "sgl_check.txt")}']
    if a.sgl_e2 and not own: pc_extra += ['--pc-arg=--sgl-e2', f'--pc-arg={os.path.join(d, "sgl_e2.txt")}']
    if e1: pc_extra += ['--pc-arg=--sgl-native-check', f'--pc-arg={os.path.join(d, "sgl_native_check.txt")}']
    if a.sgl_native and not own: pc_extra += ['--pc-arg=--sgl-native', '--pc-arg=1']
    tmo = spec.get('timeout_s', 3600) * (3 if e1 else 1)
    t = time.time()
    try:
        r = run_tree([sys.executable, '-I', P5, d, '--exe', exe] + args + pc_extra +
                     [f'--pc-arg={x}' for x in a.pc_arg], timeout=tmo, env=spec_env(spec))
        open(os.path.join(d, 'story_stdout.txt'), 'w', encoding='utf-8').write(r.stdout + r.stderr)
    except subprocess.TimeoutExpired:
        res['faults'] = [dict(kind='hang', what=f'wall-clock time-out ({tmo} s)')]
    res['pc_seconds'] = round(time.time() - t, 1)
    try:
        st = json.load(open(os.path.join(d, 'story.json'), encoding='utf-8'))
    except (OSError, ValueError):
        st = None
    if st:
        res['faults'] = st['faults']
        res['bios'] = st.get('bios', [])
        res['exit'] = st['exit']
        res['course'] = dict(scenes=[[x['frame'], f"{x['scene']}.{x['entry']}"] for x in st['steps']], battle=None,
                             last_frame=st['frames'], why=st['why'],
                             battles=[f"{x['scene']}" + (' forced' if x.get('forced_win') else '') for x in st['battles']],
                             saves=st['saves'])
        if st['why'] not in ('until', 'plan', 'frames') and not any(f['kind'] in ('stop', 'crash', 'hang')
                                                                     for f in res['faults']):
            res['faults'].append(dict(kind='stop', what=f"the run ended: {st['why']}"))
        if spec.get('until_required') and st['why'] != 'until':
            res['faults'].append(dict(kind='stuck', what=f"--until not reached ({st['why']} at frame {st['frames']})"))
    elif 'faults' not in res:
        res['faults'] = [dict(kind='crash', what='no story.json: ' + (r.stdout + r.stderr)[-300:])]
    if spec.get('expect_log') and 'faults' in res:            # lines the program must print (a run's own check: a path taken)
        try: text = open(os.path.join(d, 'pc_stdout.txt'), errors='replace').read()
        except OSError: text = ''
        res['faults'] += [dict(kind='expect', what=f'the program printed no line matching {x!r}')
                          for x in spec['expect_log'] if not re.search(x, text)]
    if (e0 or e1 or a.sgl_e2) and 'faults' in res:
        try: text = open(os.path.join(d, 'pc_stdout.txt'), errors='replace').read()
        except OSError: text = ''
        if a.sgl_e2 and not own: res['e2'] = e2_numbers(text)
        m = re.search(r'E1 (\d+) signals: (\d+) equal, (\d+) differ', text) if e1 else None
        if m:
            res['e1'] = dict(zip(('signals', 'equal', 'differ'), map(int, m.groups())))
            if res['e1']['differ']:
                res['faults'].append(dict(kind='e1', what=f"{res['e1']['differ']} of {res['e1']['signals']} slave signals' results "
                                                         "differ from the interpreter's (sgl_native_check.txt)"))
        m = re.search(r'E0 (\d+) drawing starts: (\d+) equal, (\d+) differ, (\d+) without a scene list', text) if e0 else None
        if m:
            res['e0'] = dict(zip(('starts', 'equal', 'differ', 'none'), map(int, m.groups())))
            if res['e0']['differ']:
                res['faults'].append(dict(kind='e0', what=f"{res['e0']['differ']} of {res['e0']['starts']} drawing starts' lists "
                                                         "differ from the scene list's (sgl_check.txt)"))
    if cmp_ and not any(f['kind'] in ('stop', 'crash', 'hang') for f in res['faults']):
        t = time.time()
        frames = next((int(args[i + 1]) for i, x in enumerate(args) if x == '--frames'), 30000)
        bargs = [x for x in args]
        if '--frames' in bargs: bargs[bargs.index('--frames') + 1] = str(frames + spec.get('beetle_extra', 3000))
        if spec.get('beetle_disc') and '--disc' in bargs:     # (P6: an install's banks on the PC, the builder's image of
            bargs[bargs.index('--disc') + 1] = subst(spec['beetle_disc'])    # the same export on Beetle)
        rb = run_tree([sys.executable, '-I', P5, d, '--exe', exe, '--host', 'beetle', '--logic'] + bargs,
                      timeout=spec.get('beetle_timeout_s', 7200), env=spec_env(spec))
        open(os.path.join(d, 'beetle_stdout.txt'), 'w', encoding='utf-8').write(rb.stdout + rb.stderr)
        res['beetle_seconds'] = round(time.time() - t, 1)
        res['parity'] = classify(d)
    res['result'] = verdict(res)
    if a.record_ref or a.check_ref: res['ref'] = ref_entry(a, spec, res, d)
    json.dump(res, open(os.path.join(d, 'result.json'), 'w'), indent=1)
    return res


def spec_env(spec):
    """the run's environment: an image's units folder for the Beetle side's watches (lockstep_pc.emu_fn)"""
    return dict(os.environ, SF3PC_IMAGE=subst(spec['image'])) if spec.get('image') else None


def run_one(a, spec, exe):
    name = spec['name']
    d = os.path.join(a.out, name)
    if spec.get('exe'): exe = os.path.abspath(subst(spec['exe']))      # (P6: the program built for the run's image)
    if 'story' in spec and not a.beetle_only: return run_story(a, spec, exe)
    if a.beetle_only:                                         # the PC part as it ran before: Beetle's part only
        if not spec.get('beetle') or not os.path.exists(os.path.join(d, 'result.json')):
            f = os.path.join(d, 'result.json')
            r = json.load(open(f)) if os.path.exists(f) else dict(name=name, result='SKIP', why='no PC run', faults=[])
            return r
        res = json.load(open(os.path.join(d, 'result.json')))
        save = next((os.path.join(d, f) for f in ('save.bcr', 'save.bkr') if os.path.exists(os.path.join(d, f))), None)
        beetle_part(a, spec, res, d, subst(DISCS.get(spec.get('disc', 'S3'), spec.get('disc'))),
                    int(spec['frames'] * a.frames_scale), save)
        res['result'] = verdict(res)
        json.dump(res, open(os.path.join(d, 'result.json'), 'w'), indent=1)
        return res
    shutil.rmtree(d, ignore_errors=True); os.makedirs(d)
    res = dict(name=name, what=spec.get('what', ''), expect=spec.get('expect'))
    disc = subst(DISCS.get(spec.get('disc', 'S3'), spec.get('disc')))
    frames = int(spec['frames'] * a.frames_scale)
    need = [disc, exe] + [subst(spec[k]) for k in ('save', 'script', 'image') if k in spec]
    missing = [p for p in need if not os.path.exists(p)]
    if missing:
        res.update(result='SKIP', why='missing: ' + ', '.join(missing)); return res
    cmd = [sys.executable, '-I', LOCK, 'pc', exe, disc]
    script = os.path.join(d, 'script.txt')
    if 'script' in spec: shutil.copyfile(subst(spec['script']), script)
    else: script_continue_ai(script, frames)
    cmd += [script, d, '--frames', str(frames), f'--pc-arg=--hang-frames', f'--pc-arg={spec.get("hang_frames", 3600)}',
            '--pc-arg=--low-log']
    save = None
    if 'save' in spec:
        save, dev = one_record(exe, subst(spec['save']), spec['record'], os.path.join(d, 'save'))
        cmd += ['--import-save', save] + (['--cart'] if dev == 'cartridge' else [])
        res['save'] = f'{os.path.basename(subst(spec["save"]))} {spec["record"]}'
    if spec.get('seed'): cmd += ['--seed', spec['seed']]
    if spec.get('ai_from'): cmd += ['--ai-from', str(spec['ai_from'])]
    cmd += [f'--pc-arg={subst(x)}' for x in spec.get('pc_args', [])]       # ({repo} / {work} in a path)
    cmd += [f'--pc-arg={x}' for x in a.pc_arg]                  # every run's extra program arguments (e.g. --pc-arg=--ram-cart --pc-arg=0)
    e0 = a.sgl_check and not spec.get('exe')
    if e0: cmd += ['--pc-arg=--sgl-check', f'--pc-arg={os.path.join(d, "sgl_check.txt")}']
    if a.tex_report and not spec.get('exe'): cmd += ['--pc-arg=--tex-report', f'--pc-arg={os.path.join(d, "tex_report.txt")}']
    if a.hd_pack and not spec.get('exe'): cmd += ['--pc-arg=--hd-pack', f'--pc-arg={a.hd_pack}']
    if a.tex_dump and not spec.get('exe'): cmd += ['--pc-arg=--tex-dump', f'--pc-arg={os.path.join(d, "tex_dump")}']
    if a.sgl_e2 and not spec.get('exe'): cmd += ['--pc-arg=--sgl-e2', f'--pc-arg={os.path.join(d, "sgl_e2.txt")}']
    e1 = a.sgl_native_check and not spec.get('exe')           # (SG5) gate E1: SGL's slave as the game's C against the interpreter
    if e1: cmd += ['--pc-arg=--sgl-native-check', f'--pc-arg={os.path.join(d, "sgl_native_check.txt")}']
    if a.sgl_native and not spec.get('exe'): cmd += ['--pc-arg=--sgl-native', '--pc-arg=1']
    t = time.time()
    try:
        r = run_tree(cmd, timeout=spec.get('timeout_s', 900) * (3 if e1 else 1), env=spec_env(spec))
        to = False
    except subprocess.TimeoutExpired:
        to = True
    res['pc_seconds'] = round(time.time() - t, 1)
    text = open(os.path.join(d, 'pc_stdout.txt'), errors='replace').read() if os.path.exists(
        os.path.join(d, 'pc_stdout.txt')) else ''
    m = re.search(r'frames done \(frame (\d+)', text)
    code = 0 if m else (2 if 'last calls' in text else None)
    if to: res['faults'] = [dict(kind='hang', what=f'wall-clock time-out ({spec.get("timeout_s", 900)} s)')]
    else:
        ex = re.search(r'"exit": (-?\d+)', r.stdout)
        code = int(ex.group(1)) if ex else code
        res['faults'] = faults(text, code)
    res['bios'] = bios_reads(text)
    res['exit'] = code
    if a.sgl_e2 and not spec.get('exe'): res['e2'] = e2_numbers(text)
    if e0 and not to:
        m = re.search(r'E0 (\d+) drawing starts: (\d+) equal, (\d+) differ, (\d+) without a scene list', text)
        if m:
            res['e0'] = dict(zip(('starts', 'equal', 'differ', 'none'), map(int, m.groups())))
            if res['e0']['differ']:
                res['faults'].append(dict(kind='e0', what=f"{res['e0']['differ']} of {res['e0']['starts']} drawing starts' "
                                                         "lists differ from the scene list's (sgl_check.txt)"))
        elif not any(f['kind'] in ('stop', 'crash') for f in res['faults']):
            res['faults'].append(dict(kind='e0', what='no gate E0 totals in the output'))
    if e1 and not to:
        m = re.search(r'E1 (\d+) signals: (\d+) equal, (\d+) differ', text)
        if m:
            res['e1'] = dict(zip(('signals', 'equal', 'differ'), map(int, m.groups())))
            if res['e1']['differ']:
                res['faults'].append(dict(kind='e1', what=f"{res['e1']['differ']} of {res['e1']['signals']} slave signals' results "
                                                         "differ from the interpreter's (sgl_native_check.txt)"))
        elif not any(f['kind'] in ('stop', 'crash') for f in res['faults']):
            res['faults'].append(dict(kind='e1', what='no gate E1 totals in the output'))
    if os.path.exists(os.path.join(d, 'pc_full.logic')):
        res['course'] = course(os.path.join(d, 'pc_full.logic'), spec.get('ai_from'))
    if a.beetle and spec.get('beetle') and not any(f['kind'] in ('stop', 'crash', 'hang') for f in res['faults']):
        beetle_part(a, spec, res, d, disc, frames, save)
    res['result'] = verdict(res)
    if a.record_ref or a.check_ref: res['ref'] = ref_entry(a, spec, res, d)
    json.dump(res, open(os.path.join(d, 'result.json'), 'w'), indent=1)
    if a.slim and res['result'] in ('PASS', 'WARN') and 'parity' not in res:
        # the nightly's runs: the logic logs (up to 1 GB a battle run) and the save folders only for runs to look at
        for f in ('pc_full.logic', 'pc.logic'):
            try: os.remove(os.path.join(d, f))
            except OSError: pass
        shutil.rmtree(os.path.join(d, 'saves'), ignore_errors=True)
    return res


# ---- the PC reference set (docs/PC_NATIVE.md, "The PC reference set"): what a rerun must reproduce ----
# format 2 (3 Dec 2026): a save's hash leaves out the program's version string (save_sha); format 1 hashed the whole file,
# so every rebuilt program changed every save hash
REF_FORMAT = 2
# not compared on a check: the wall time (a machine's speed, not the game's)
REF_SKIP = ('seconds',)


def sha_file(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for blk in iter(lambda: f.read(1 << 22), b''):
            h.update(blk)
    return h.hexdigest()


def save_sha(path):
    """a save file's SHA-256 for the reference. An SF3PC container (docs/SAVES.md, format 1) is hashed without the program's
    version string: its mod record's "runtime" key is taken out (the other keys in their order, written compact), and the
    header's two lengths that follow from the record's (the header size at 10, the record's size at 52) and the padding are
    left out; everything else is hashed as written (the format, the save's size and CRC-32, device, language, block count,
    name, comment, date, the block list, the save's bytes). A rebuilt program so gives the same hash for the same save. Any
    other file: its plain SHA-256"""
    b = open(path, 'rb').read()
    if len(b) < 64 or b[:8] != b'SF3PCSAV' or struct.unpack_from('<H', b, 8)[0] != 1:
        return hashlib.sha256(b).hexdigest()
    h, n = struct.unpack_from('<HI', b, 10)
    nb, rl = struct.unpack_from('<H', b, 22)[0], struct.unpack_from('<I', b, 52)[0]
    if 64 + rl + 2 * nb > h or h + n > len(b): return hashlib.sha256(b).hexdigest()
    text = b[64:64 + rl].decode('utf-8', 'replace')
    try:
        rec = json.loads(text)
        rec.pop('runtime')
        rec = json.dumps(rec, separators=(',', ':'), ensure_ascii=False)
    except (ValueError, AttributeError, KeyError):        # (not a JSON object, or no key: the key's text taken out as written)
        rec = re.sub(r'"runtime"\s*:\s*"(?:[^"\\]|\\.)*"\s*,?\s*', '', text)
    return hashlib.sha256(b'SF3PCSAV/2' + b[8:10] + b[12:52] + b[56:64] + rec.encode('utf-8')
                          + b[64 + rl:64 + rl + 2 * nb] + b[h:h + n]).hexdigest()


def saves_hashes(sv, fn=save_sha):
    """{the file's path in the run's save folder: its hash} for every file there"""
    return {os.path.relpath(os.path.join(r, f), sv).replace(os.sep, '/'): fn(os.path.join(r, f))
            for r, _, fs in os.walk(sv) for f in sorted(fs)}


def rehash_saves(path, dirs):
    """--rehash-saves REF (format 1) with the recording's run folders (OUT_DIR, then each --rehash-from DIR): every run's save
    hashes taken again by save_sha from the first <DIR>/<run>/saves whose files' plain SHA-256 are the recorded ones (so they are
    the files the reference was made from); the file becomes format 2, the old one is kept as <REF>.format1.json. A run whose
    files are not found keeps no save hashes but "saves_unverified" (its saves are then not compared: re-record it)"""
    ref = json.load(open(path))
    if ref.get('format', 1) >= 2: sys.exit(f'{path}: already format {ref["format"]}')
    lines, missing = [], []
    for name, e in sorted(ref['runs'].items()):
        if 'saves_sha256' not in e: continue
        hit = next((sv for sv in (os.path.join(d, name, 'saves') for d in dirs)
                    if os.path.isdir(sv) and saves_hashes(sv, sha_file) == e['saves_sha256']), None)
        if hit:
            e['saves_sha256'] = saves_hashes(hit)
            lines.append(f'{name}: re-hashed from {hit}')
        else:
            del e['saves_sha256']
            e['saves_unverified'] = 'format 1 hashes; the recorded files were not found to re-hash'
            missing.append(name)
            lines.append(f'{name}: NOT RE-HASHED (no run folder with the recorded files)')
    shutil.copyfile(path, os.path.splitext(path)[0] + '.format1.json')
    ref['format'] = REF_FORMAT
    json.dump(ref, open(path, 'w'), indent=1, sort_keys=True)
    print('\n'.join(lines + [f'{path}: format {REF_FORMAT}; {len(missing)} run(s) not re-hashed' + (f': {", ".join(missing)}' if missing else '')]))
    return 1 if missing else 0


def scenario_of(spec):
    """S1, S2, S3, PD or SYNC (the Synchronology): from the run's disc, program or name (the original S3 disc is the default)"""
    n = spec['name']
    if n.startswith(('p6_s1', 'p6b_s1')): return 'S1'
    if n.startswith(('p6_s2', 'p6b_s2')): return 'S2'
    if n.startswith('p6_pd'): return 'PD'
    if n.startswith('p6b_sync'): return 'SYNC'
    return 'S3'


def pc_arg_value(spec, flag, default):
    """a program argument's value from the run's own words (pc_args, or a story's --pc-arg=)"""
    words = list(spec.get('pc_args', []))
    for x in spec.get('story', []):
        if x.startswith('--pc-arg='): words.append(x[len('--pc-arg='):])
    return next((words[i + 1] for i, x in enumerate(words[:-1]) if x == flag), default)


def ref_entry(a, spec, res, d):
    """what the run measured that a rerun with the same inputs must reproduce exactly: the course (scenes and their
    frames, the end frame, the battle's end), the E0 totals, the hashes of the logic logs and of the run's save files;
    no game data (hashes and numbers only)"""
    c = res.get('course') or {}
    e = dict(scenario=scenario_of(spec), group='synthetic' if 'SYNTHETIC' in spec.get('what', '') else 'proof',
             against_beetle=bool(spec.get('beetle')), kind=res.get('kind', 'script'),
             inputs=dict(seed=(spec.get('seed') if 'story' not in spec or (a.beetle and spec.get('beetle')) else None) or 'default',
                         cpu_budget=int(pc_arg_value(spec, '--cpu-budget', 1)), rtc=pc_arg_value(spec, '--rtc', 'default 2026-11-22T12:00'),
                         frames=spec.get('frames') or next((int(x) for i, x in enumerate(spec.get('story', [])[1:]) if spec['story'][i] == '--frames'), None),
                         pc_args=[x for x in spec.get('pc_args', [])]),
             result=res['result'], faults=sorted(f['kind'] for f in res.get('faults', [])), exit=res.get('exit'),
             end_frame=c.get('last_frame'), scenes=c.get('scenes'))
    if c.get('why'): e['ended'] = c['why']
    if c.get('battle'): e['battle'] = c['battle']
    if c.get('battles') is not None: e['battles'] = c['battles']
    if res.get('e0'): e['e0'] = res['e0']
    if res.get('parity'): e['beetle'] = {k: v for k, v in res['parity'].items() if k in ('verdict', 'class', 'pc_frame', 'emu_frame', 'last')}
    for k, f in (('logic_sha256', 'pc.logic'), ('logic_full_sha256', 'pc_full.logic')):
        if os.path.exists(os.path.join(d, f)): e[k] = sha_file(os.path.join(d, f))
    sv = os.path.join(d, 'saves')
    if os.path.isdir(sv): e['saves_sha256'] = saves_hashes(sv)        # (without the program's version string: save_sha)
    e['seconds'] = res.get('pc_seconds')
    return json.loads(json.dumps(e))                          # (as the file reads back: tuples are lists)


def ref_diff(old, new, skip=()):
    """the differences between a recorded entry and a rerun's: [(field, recorded, rerun)]"""
    out = []
    for k in sorted(set(old) | set(new)):
        if k in REF_SKIP or k in skip: continue
        if old.get(k) != new.get(k):
            if isinstance(old.get(k), list) and isinstance(new.get(k), list):
                i = next((i for i, (x, y) in enumerate(zip(old[k], new[k])) if x != y), min(len(old[k]), len(new[k])))
                out.append((k, f'{len(old[k])} items, first difference at item {i}: {old[k][i:i + 1]}', f'{len(new[k])} items: {new[k][i:i + 1]}'))
            else: out.append((k, old.get(k), new.get(k)))
    return out


def ref_finish(a, exe, results, specs):
    """--record-ref FILE: the reference of this set; --check-ref FILE: a rerun against it (the summary gets a line a run,
    the exit code 1 on any difference)"""
    entries = {r['name']: r['ref'] for r in results if 'ref' in r}
    if a.record_ref:
        old = json.load(open(a.record_ref)) if os.path.exists(a.record_ref) else None
        ref = old if old and old.get('format') == REF_FORMAT and a.merge_ref else dict(
            format=REF_FORMAT, what='the PC reference set (docs/PC_NATIVE.md): numbers and hashes of scripted runs, no game data', runs={})
        ref.update(exe=dict(file=os.path.basename(exe), sha256=sha_file(exe), commit=a.exe_commit), export_commit=a.export_commit,
                   recorded=time.strftime('%Y-%m-%d'), runs_file=os.path.basename(a.runs), runs={**ref['runs'], **entries})
        json.dump(ref, open(a.record_ref, 'w'), indent=1, sort_keys=True)
        return [f'recorded {len(entries)} runs in {a.record_ref}'], True
    ref = json.load(open(a.check_ref))
    lines, ok = [], True
    if ref['exe']['sha256'] != sha_file(exe):
        lines.append(f"note: the exe differs from the recorded one (recorded {ref['exe']['commit']}, {ref['exe']['sha256'][:12]}; now {sha_file(exe)[:12]})")
    old_saves = ref.get('format', 1) < 2
    if old_saves:
        lines.append(f"note: the reference is format {ref.get('format', 1)}: its save hashes include the program's version string, so the "
                     "saves are not compared (--rehash-saves converts it)")
    for r in results:
        n = r['name']
        if n not in ref['runs']: lines.append(f'{n}: NOT IN THE REFERENCE'); ok = False; continue
        if 'ref' not in r: lines.append(f'{n}: no measurement ({r["result"]})'); ok = r['result'] == 'SKIP' and ok; continue
        unver = 'saves_unverified' in ref['runs'][n]
        if unver: lines.append(f'{n}: note: its saves are not compared ({ref["runs"][n]["saves_unverified"]})')
        df = ref_diff(ref['runs'][n], r['ref'], ('saves_sha256', 'saves_unverified') if old_saves or unver else ())
        if not df: lines.append(f'{n}: EQUAL (end frame {r["ref"]["end_frame"]})')
        else:
            ok = False
            lines.append(f'{n}: DIFFERENT in {", ".join(k for k, _, _ in df)}')
            lines += [f'    {k}: recorded {o}; now {w}' for k, o, w in df]
    return lines, ok


def verdict(res):
    """FAULT (a stop, crash or hang; a story run that showed the game's CD error screen, cd_error), SPLIT (logic parted
    from Beetle's with the random state equal), WARN (an unmapped access), PASS"""
    if res.get('expect') == 'hang':                           # the detector's own check: the hang must be seen
        return 'PASS' if any(f['kind'] == 'hang' for f in res['faults']) else 'FAULT'
    if any(f['kind'] in ('stop', 'crash', 'hang', 'stuck', 'e0', 'e1', 'cd_error', 'expect') for f in res['faults']): return 'FAULT'
    if res.get('parity', {}).get('class') == 'split': return 'SPLIT'
    return 'WARN' if res['faults'] else 'PASS'


def beetle_part(a, spec, res, d, disc, frames, save):
    """Beetle with the PC's presses at the same game moments (its own A taps once the runs part), then the comparison"""
    bcmd = [sys.executable, '-I', LOCK, 'beetle', disc, d, '--frames', str(frames + spec.get('beetle_extra', 4000))]
    if save: bcmd += ['--bram', save] + (['--cart', 'backup'] if save.endswith('.bcr') else [])
    if spec.get('ai_from'): bcmd += ['--free-after', '600']
    t = time.time()
    rb = run_tree(bcmd, timeout=spec.get('beetle_timeout_s', 3600), env=spec_env(spec))
    open(os.path.join(d, 'beetle_stdout.txt'), 'w').write(rb.stdout + rb.stderr)
    res['beetle_seconds'] = round(time.time() - t, 1)
    if os.path.exists(os.path.join(d, 'emu_full.logic')):
        res['beetle_course'] = course(os.path.join(d, 'emu_full.logic'), spec.get('ai_from') and 1)
    res['parity'] = classify(d)


def line(res):
    s = f"{res['name']:28s} {res['result']:5s} "
    if res['result'] == 'SKIP': return s + res['why']
    c = res.get('course') or {}
    b = c.get('battle')
    if b:
        e = b.get('end')
        s += (f"battle {b['scene'][0]}.{b['scene'][1]} {e['outcome']} at frame {e['frame']} (to {e['to']})" if e else
              f"battle {b['scene'][0]}.{b['scene'][1]}: budget reached (frame {c['last_frame']}, standing "
              f"{b.get('last', b['start'])[0]} v {b.get('last', b['start'])[2]})")
    elif c.get('why'):                                        # a story run (tools/p5_story.py)
        s += (f"{len(c['scenes'])} steps, last {c['scenes'][-1][1] if c['scenes'] else '-'}, {c['why']} at frame "
              f"{c['last_frame']}; battles {' '.join(c['battles']) or '-'}")
    elif c:
        s += 'scenes ' + ' '.join(x[1] for x in c['scenes'][-4:]) + f" (to frame {c['last_frame']})"
    if res.get('e1'): s += f"; E1 {res['e1']['equal']}/{res['e1']['signals']} signals equal"
    if res.get('e2'): s += f"; E2 {res['e2']['exact']} exact + {res['e2']['within1']} within one dot / {res['e2']['polys']} polygons, {res['e2']['worse']} worse, {res['e2']['miss_enh']}+{res['e2']['miss_rec']} missing"
    if res.get('e0'): s += f"; E0 {res['e0']['equal']}/{res['e0']['starts']} equal ({res['e0']['none']} without a scene list)"
    for f in res['faults']: s += f"; {f['kind'].upper()}: {f['what']}"
    other = sorted({x['addr'] for x in res.get('bios', []) if x['addr'] not in ('00000050', '00000051')})
    if other: s += '; BIOS-area reads besides 0x50/0x51: ' + ', '.join('0x' + x for x in other)
    p = res.get('parity')
    if p:
        s += f"; Beetle: {p.get('class', p['verdict'])}"
        if p.get('last'): s += f" (to PC frame {p['last']['pc_frame']} / Beetle {p['last']['emu_frame']})"
        if p.get('pc_frame'):
            s += f" from PC frame {p['pc_frame']} / Beetle {p['emu_frame']}: {p.get('where', '')}"
            if p.get('rng_pc'): s += f" (random state before it: PC {p['rng_pc']}, Beetle {p['rng_emu']})"
    s += f"; {res.get('pc_seconds', 0)} s" + (f" + Beetle {res['beetle_seconds']} s" if 'beetle_seconds' in res else '')
    return s


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('out')
    ap.add_argument('--exe', default=os.path.join(WORK, 'pc_tests', 'nightly', 'build', 'sf3pc64.exe'))
    ap.add_argument('--runs', default=os.path.join(HERE, 'm2_runs.json'))
    ap.add_argument('--only')
    ap.add_argument('--set', default='quick', choices=['quick', 'all'])
    ap.add_argument('--jobs', type=int, default=3)
    ap.add_argument('--beetle', action='store_true')
    ap.add_argument('--frames-scale', type=float, default=1.0)
    ap.add_argument('--beetle-only', action='store_true', help="the runs' Beetle part only (their PC runs kept)")
    ap.add_argument('--slim', action='store_true', help="a passing run's logic logs and save folder removed (nightly)")
    ap.add_argument('--pc-arg', action='append', default=[], help="an extra program argument for every run (repeat per word)")
    ap.add_argument('--sgl-e2', action='store_true', help="gate E2's comparison (the float front end against the records), reported")
    ap.add_argument('--sgl-check', action='store_true', help="gate E0 of the SGL-level path in every run (nightly)")
    ap.add_argument('--hd-pack', default=None, help="an HD texture pack folder in every run (SG3b: --hd-pack; lookups counted in the exit summary)")
    ap.add_argument('--tex-dump', action='store_true', help="every run's textures as PNG by key in <run>/tex_dump (SG3b: --tex-dump)")
    ap.add_argument('--tex-report', action='store_true', help="the texture content-key stability report in every run (SG3: tex_report.txt, .keys, .detail)")
    ap.add_argument('--sgl-native-check', action='store_true', help="gate E1 (SG5): SGL's slave as the game's C against the interpreter, every signal")
    ap.add_argument('--sgl-native', action='store_true', help="every run with the native slave (--sgl-native 1)")
    ap.add_argument('--record-ref', metavar='FILE', help="write the PC reference (numbers and hashes) of the runs to FILE")
    ap.add_argument('--check-ref', metavar='FILE', help="rerun and compare with the reference FILE: exit 1 on any difference")
    ap.add_argument('--merge-ref', action='store_true', help="--record-ref adds to / replaces the runs of an existing FILE instead of starting it")
    ap.add_argument('--exe-commit', default='unknown', help="--record-ref: the SF3PC commit of the program")
    ap.add_argument('--export-commit', default='unknown', help="--record-ref: the decomp export's commit the program was built on")
    ap.add_argument('--group', default='all', choices=['all', 'proof', 'synthetic'], help="the runs marked SYNTHETIC are their own group")
    ap.add_argument('--summarize', action='store_true', help="no runs: OUT_DIR's results classified and summed up again")
    ap.add_argument('--rehash-saves', metavar='REF', help="no runs: a format-1 reference's save hashes taken again without the "
                    "program's version string, from the run folders in OUT_DIR (and --rehash-from); the file becomes format 2")
    ap.add_argument('--rehash-from', action='append', default=[], metavar='DIR', help="--rehash-saves: another folder of the recording's runs")
    a = ap.parse_args()
    if a.rehash_saves: return rehash_saves(a.rehash_saves, [a.out] + a.rehash_from)
    if a.record_ref and a.merge_ref and os.path.exists(a.record_ref) and json.load(open(a.record_ref)).get('format', 1) != REF_FORMAT:
        sys.exit(f'{a.record_ref} is another reference format than {REF_FORMAT}: --rehash-saves it first, or record a new file')
    os.makedirs(a.out, exist_ok=True)
    exe = os.path.abspath(a.exe)
    specs = json.load(open(a.runs))['runs']
    if a.only: specs = [s for s in specs if s['name'] in a.only.split(',')]
    elif a.set == 'quick': specs = [s for s in specs if s.get('quick')]
    if a.group != 'all': specs = [s for s in specs if ('SYNTHETIC' in s.get('what', '')) == (a.group == 'synthetic')]
    if a.record_ref and a.check_ref: sys.exit('--record-ref or --check-ref, not both')
    t = time.time()
    if a.summarize:                                           # the runs already in OUT_DIR, classified again
        results = []
        for s in specs:
            f = os.path.join(a.out, s['name'], 'result.json')
            if not os.path.exists(f): continue
            r = json.load(open(f))
            if r.get('kind') != 'story' and os.path.exists(os.path.join(a.out, s['name'], 'pc_full.logic')):
                r['course'] = course(os.path.join(a.out, s['name'], 'pc_full.logic'), s.get('ai_from'))
            if os.path.exists(os.path.join(a.out, s['name'], 'emu.logic')):
                r['parity'] = classify(os.path.join(a.out, s['name']))
            if r['result'] != 'SKIP': r['result'] = verdict(r)
            results.append(r)
    else:
        with ThreadPoolExecutor(max_workers=a.jobs) as ex:
            results = list(ex.map(lambda s: run_one(a, s, exe), specs))
    ok = all(r['result'] in ('PASS', 'WARN', 'SKIP') for r in results)
    head = f"SF3PC M2 runs, {time.strftime('%Y-%m-%d %H:%M')}: {'PASS' if ok else 'FAIL'} ({round(time.time() - t)} s, " \
           f"{len(results)} runs, exe {exe})"
    txt = '\n'.join([head, ''] + [line(r) for r in results]) + '\n'
    if a.record_ref or a.check_ref:
        rl, rok = ref_finish(a, exe, results, specs)
        txt += '\nPC reference ' + ('recorded' if a.record_ref else f"check against {a.check_ref}: {'ALL EQUAL' if rok else 'DIFFERENCES'}") + '\n' + '\n'.join(rl) + '\n'
        ok = ok and (rok or bool(a.record_ref))
    open(os.path.join(a.out, 'summary.txt'), 'w', encoding='utf-8').write(txt)
    json.dump(dict(ok=ok, runs=results), open(os.path.join(a.out, 'summary.json'), 'w'), indent=1)
    print(txt)
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
