"""SCU DSP state-level tests: each case runs in Beetle (beetle_ref.py: a save state edited so that only the DSP runs)
and in the interpreter (scu_dsp_runner), and the DSP's state and the memory it wrote are compared.

    python -I dsp_cases.py unit [--only SUBSTR]          directed cases (unit_cases.py)
    python -I dsp_cases.py random N [--seed S]           random programs (random_cases.py)
    python -I dsp_cases.py states SURVEY.json [--max N]  the game's own programs from states (state_cases.py)
    common: [--jobs N] [--keep] [--out DIR]

Compared: program RAM, the four data RAMs, PC, the fetched word and its LPS mark, CT0-3, RX, RY, A, P, RA0, WA0, LOP,
TOP, the flags Z S C V E, running or stopped, a pending program RAM DMA's word count; and every 32-bit word of work
RAM-H/L, the cartridge RAM and VDP1 VRAM that changed (address and new value). Results: OUT/results_<kind>.json and
OUT/summary_<kind>.txt (OUT default Work/sf3pc/scu_dsp); a failing case's directory is kept in OUT/cases/<kind>.
The game data (states, discs, the extracted 1ST.BIN) is read locally and never written to the repository.
"""
import os, sys, json, struct, shutil, subprocess, argparse, time, traceback
from concurrent.futures import ProcessPoolExecutor
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, '..', 'tools'))
import beetle_dsp as B
import beetle_ref as R

PROJECT = R.PROJECT
WORK = os.environ.get('SF3_WORK', os.path.join(PROJECT, 'Work'))
OUT = os.path.join(WORK, 'sf3pc', 'scu_dsp')
RUNNER = os.path.join(OUT, 'build', 'x86_64', 'scu_dsp_runner.exe')
BASE_STATE = os.path.join(WORK, 'states', 's3jp', 'cap_btl301_m1', 'f1010.state')
M48 = (1 << 48) - 1
RUNNER_REGIONS = ('wramh', 'cart', 'vdp1')


def dsp_in(v):
    """the state's DSP variables -> the runner's dsp_in.txt"""
    h = lambda xs: ' '.join('%X' % (x & 0xFFFFFFFF) for x in xs)
    pend = v['DSP.PRAMDMABufCount']
    t0 = 0
    lines = [f"prog {h(v['DSP_ProgRAM'])}", f"data {h(v['&DSP.DataRAM[0][0]'])}",
             f"pc {v['DSP.PC']:X}", f"next {v['DSP_NextInstr']:X}", f"looped {v['DSP_NextInstrLooped']:X}",
             f"ct {h(v['DSP.CT'])}", f"rx {v['DSP.RX']:X}", f"ry {v['DSP.RY']:X}",
             f"a {v['DSP.AC.T'] & M48:X}", f"p {v['DSP.P.T'] & M48:X}", f"ra0 {v['DSP.RAO']:X}",
             f"wa0 {v['DSP.WAO']:X}", f"lop {v['DSP.LOP']:X}", f"top {v['DSP.TOP']:X}",
             f"z {v['DSP.FlagZ']:X}", f"s {v['DSP.FlagS']:X}", f"c {v['DSP.FlagC']:X}", f"v {v['DSP.FlagV']:X}",
             f"e {v['DSP.FlagEnd']:X}", f"ex {v['DSP.State'] & 1:X}", f"t0 {t0:X}",
             f"prg {min(pend, 256):X} {1 if pend else 0:X} {h(v['DSP.PRAMDMABuf'])}"]
    return '\n'.join(lines) + '\n'


def read_kv(path):
    kv = {}
    for line in open(path):
        f = line.split()
        if f: kv[f[0]] = [int(x, 16) for x in f[1:]]
    return kv


def ours(kv):
    """the runner's dsp_out.txt -> the same names as beetle_dsp's"""
    g = lambda k: kv[k][0]
    return {'DSP_ProgRAM': kv['prog'], '&DSP.DataRAM[0][0]': kv['data'], 'DSP.PC': g('pc'),
            'DSP_NextInstr': g('next'), 'DSP_NextInstrLooped': g('looped'), 'DSP.CT': kv['ct'], 'DSP.RX': g('rx'),
            'DSP.RY': g('ry'), 'DSP.AC.T': g('a'), 'DSP.P.T': g('p'), 'DSP.RAO': g('ra0'), 'DSP.WAO': g('wa0'),
            'DSP.LOP': g('lop'), 'DSP.TOP': g('top'), 'DSP.FlagZ': g('z'), 'DSP.FlagS': g('s'),
            'DSP.FlagC': g('c'), 'DSP.FlagV': g('v'), 'DSP.FlagEnd': g('e'), 'DSP.State': g('ex'),
            'DSP.PRAMDMABufCount': g('prgcount') if g('prgpending') else 0}


COMPARED = ['DSP_ProgRAM', '&DSP.DataRAM[0][0]', 'DSP.PC', 'DSP_NextInstr', 'DSP_NextInstrLooped', 'DSP.CT',
            'DSP.RX', 'DSP.RY', 'DSP.AC.T', 'DSP.P.T', 'DSP.RAO', 'DSP.WAO', 'DSP.LOP', 'DSP.TOP', 'DSP.FlagZ',
            'DSP.FlagS', 'DSP.FlagC', 'DSP.FlagV', 'DSP.FlagEnd', 'DSP.State', 'DSP.PRAMDMABufCount']


def norm(name, v):
    if name in ('DSP.AC.T', 'DSP.P.T'): return v & M48
    if name == 'DSP.State': return v & 1
    if isinstance(v, list): return [x & 0xFFFFFFFF for x in v]
    return v


def compare(ref, mine, ref_mem, mine_mem, exclude=()):
    diffs = []
    for k in COMPARED:
        a, b = norm(k, ref[k]), norm(k, mine[k])
        if a != b:
            if isinstance(a, list):
                idx = [i for i in range(len(a)) if a[i] != b[i]]
                diffs.append(f"{k}: {len(idx)} words differ, first [{idx[0]}] ref {a[idx[0]]:08X} ours {b[idx[0]]:08X}")
            else:
                diffs.append(f"{k}: ref {a:X} ours {b:X}")
    rm = {(r, o): n for r, m in ref_mem.items() for o, (_, n) in m.items() if (r, o) not in exclude}
    mm = {(r, o): n for (r, o), n in mine_mem.items() if (r, o) not in exclude}
    if rm != mm:
        only_r = sorted(set(rm) - set(mm)); only_m = sorted(set(mm) - set(rm))
        val = sorted(k for k in set(rm) & set(mm) if rm[k] != mm[k])
        msg = f"memory: {len(rm)} words written by ref, {len(mm)} by ours"
        if only_r: msg += f"; ref only {len(only_r)} e.g. {only_r[0][0]}+{only_r[0][1]:X}={rm[only_r[0]]:08X}"
        if only_m: msg += f"; ours only {len(only_m)} e.g. {only_m[0][0]}+{only_m[0][1]:X}={mm[only_m[0]]:08X}"
        if val: msg += f"; values differ {len(val)} e.g. {val[0][0]}+{val[0][1]:X} ref {rm[val[0]]:08X} ours {mm[val[0]]:08X}"
        diffs.append(msg)
    return diffs


def write_regions(blob, d, secs=None):
    secs = secs or B.sections(blob)
    os.makedirs(d, exist_ok=True)
    for r in RUNNER_REGIONS:
        if r == 'cart' and 'CART_EXTRAM' not in secs: continue
        open(os.path.join(d, r + '.bin'), 'wb').write(B.region_bytes(blob, r, secs))


def run_ours(case_dir, regions_dir=None, cycles=None):
    cmd = [RUNNER, case_dir] + (['--regions', regions_dir] if regions_dir else []) + \
          (['--cycles', str(cycles)] if cycles else [])
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode: raise RuntimeError('runner: ' + r.stderr[-500:])
    kv = read_kv(os.path.join(case_dir, 'dsp_out.txt'))
    mem = {}
    for line in open(os.path.join(case_dir, 'mem_out.txt')):
        f = line.split()
        if f: mem[(f[0], int(f[1], 16))] = int(f[3], 16)
    return ours(kv), mem, kv


# ---- workers: one Beetle per process ----
_W = {}


def _worker(base, cue):
    key = (base, cue)
    if key not in _W:
        ref = R.Ref(base, cue, cart=not os.environ.get('SCU_DSP_NOCART'))
        reg_dir = os.path.join(OUT, 'regions', os.path.basename(os.path.dirname(base)) + '_' +
                               os.path.splitext(os.path.basename(base))[0] + '_%d' % os.getpid())
        write_regions(ref.base, reg_dir)
        _W[key] = (ref, reg_dir)
    return _W[key]


def run_state_case(case):
    """a game state (state_cases.py): its CPUs frozen, the DSP set up by mode, a control run with the DSP stopped
    for the words something else writes, then the run; the interpreter from the same DSP state and memory"""
    import state_cases as S
    t = time.time()
    ref, _ = _worker(BASE_STATE, R.CUE_S3JP)
    blob = bytearray(B.read_state(case['state_path']))
    secs = B.sections(blob)
    if ('CART_EXTRAM' not in secs) != bool(os.environ.get('SCU_DSP_NOCART')):   # the core's cartridge must match
        return {'name': case['name'], 'kind': 'states', 'ok': None, 'skipped': True, 'diffs': [],
                'why': 'RAM cartridge differs from this run (--nocart runs the states saved without one)'}
    # the state may come from another disc image (a translation or test build): the core refuses a state whose disc
    # digest is not the loaded disc's, so the digest is the loaded one's (the CPUs are held; nothing reads the disc)
    k = [x for x in secs['BIOS_HASH'] if x.startswith('sr_dig')][0]
    o, n = secs['BIOS_HASH'][k]
    bo, bn = ref.secs['BIOS_HASH']['sr_dig.b']
    blob[o:o + n] = ref.base[bo:bo + bn]
    R.freeze_cpus(blob, secs)
    mode, note = case['mode'], ''
    kind = S.KIND_OF[case['program']]
    if mode == 'resume':
        if not B.dsp_vars(blob, secs)['DSP.State'] & 1: return None
    else:
        # settle: with the DSP stopped, two frames for a master saved in the middle of its work to reach its frame
        # wait (it may touch the DSP's port on the way); the case starts from there
        B.set_dsp_vars(blob, {'DSP.State': 0}, secs)
        R.set_dsp_event(blob, secs, 0x7FFFFFFF)
        ref.h.load_state(bytes(blob))
        ref.h.run(2)
        blob = bytearray(ref.h.state_bytes())
        secs = B.sections(blob)
        if mode in ('job', 'pc0'):
            if not S.s3_layout(blob, secs): return None
            note = S.apply_job(blob, secs, kind, mode)
            if note is None: return None
            R.start_dsp(blob, secs, 0xFC if mode == 'job' else 0)
        else:
            R.start_dsp(blob, secs, 0)
    # the control run (the DSP stopped): the master must be held in a loop, touching no memory; else something other
    # than the DSP could read or write the DSP's port during the run, and the case is not used
    ctrl = bytearray(blob)
    cs = B.sections(ctrl)
    B.set_dsp_vars(ctrl, {'DSP.State': 0}, cs)
    R.set_dsp_event(ctrl, cs, 0x7FFFFFFF)
    out = ref.run_blob(blob, frames=1, until_stopped=True, max_frames=12)
    frames = out['frames']
    c = ref.run_blob(bytes(ctrl), frames=frames)
    pc0 = struct.unpack_from('<I', ctrl, cs['SH2-M']['PC'][0])[0]
    cb = c['blob']; cbs = B.sections(cb)
    pc1 = struct.unpack_from('<I', cb, cbs['SH2-M']['PC'][0])[0]
    exclude = {(rg, o) for rg, m in c['mem'].items() for o in m}
    if c['mem'].get('wramh'):
        return {'name': case['name'], 'kind': 'states', 'ok': None, 'skipped': True, 'diffs': [],
                'why': 'master not held (PC %08X -> %08X, %d words written)' % (pc0, pc1, len(exclude))}
    cdir = os.path.join(OUT, 'cases', 'states', case['name'])
    os.makedirs(cdir, exist_ok=True)
    write_regions(blob, cdir, B.sections(blob))
    open(os.path.join(cdir, 'dsp_in.txt'), 'w').write(dsp_in(B.dsp_vars(blob)))
    mine, mem, kv = run_ours(cdir)
    e_read = out['dsp']['DSP.FlagEnd'] == 0 and mine['DSP.FlagEnd'] == 1 and kv['irq'][0]
    if e_read:                                                  # the held master's loop read PPAF after the ENDI
        mine = dict(mine, **{'DSP.FlagEnd': 0, 'DSP.FlagV': mine['DSP.FlagV'] if out['dsp']['DSP.FlagV'] else 0})
        note = (note + '; ' if note else '') + 'E (and V) cleared by an SH-2 read of PPAF in the reference'
    diffs = compare(out['dsp'], mine, out['mem'], mem, exclude)
    if out['dsp']['DSP.State'] & 1: diffs.append('ref still running after %d frames' % frames)
    res = {'name': case['name'], 'kind': 'states', 'ok': not diffs, 'diffs': diffs, 'mode': mode,
           'program': case['program'], 'note': note, 'frames': frames, 'cycles': kv['cycles'][0],
           'instructions': kv['instructions'][0], 'stray': kv['stray'][0], 'dmas': kv['dmas'][0],
           'written': len(mem), 'excluded': len(exclude), 'irq': kv['irq'][0], 'secs': round(time.time() - t, 2),
           'state': case['state_path']}
    for r in RUNNER_REGIONS:
        try: os.remove(os.path.join(cdir, r + '.bin'))
        except OSError: pass
    if not diffs and not case.get('keep'): shutil.rmtree(cdir, ignore_errors=True)
    else: json.dump({'case': case, 'result': res}, open(os.path.join(cdir, 'case.json'), 'w'), indent=1)
    return res


def run_case(case):
    """case: {name, kind, prog, start_pc, data, regs, mem, frames, base, cue} -> result dict"""
    t = time.time()
    if 'state_path' in case:
        try:
            r = run_state_case(case)
            return r or {'name': case['name'], 'kind': 'states', 'ok': None, 'diffs': [], 'skipped': True,
                         'why': 'mode does not apply'}
        except Exception as e:
            return {'name': case['name'], 'kind': 'states', 'ok': False, 'diffs': ['error: ' + str(e)],
                    'trace': traceback.format_exc()[-1500:]}
    try:
        ref, reg_dir = _worker(case.get('base', BASE_STATE), case.get('cue', R.CUE_S3JP))
        blob = ref.prepare(case['prog'], case.get('start_pc', 0), case.get('data'), case.get('regs'),
                           case.get('mem', ()))
        v0 = B.dsp_vars(blob)
        cdir = os.path.join(OUT, 'cases', case['kind'], case['name'])
        os.makedirs(cdir, exist_ok=True)
        open(os.path.join(cdir, 'dsp_in.txt'), 'w').write(dsp_in(v0))
        with open(os.path.join(cdir, 'patch.txt'), 'w') as f:
            for addr, b in case.get('mem', ()):
                for k in range(0, len(b), 8192):
                    f.write('%X %s\n' % ((addr + k) & 0x07FFFFFF, b[k:k + 8192].hex()))
        out = ref.run_blob(blob, frames=case.get('frames', 1), until_stopped=True)
        mine, mem, kv = run_ours(cdir, reg_dir)
        diffs = compare(out['dsp'], mine, out['mem'], mem)
        if out['dsp']['DSP.State'] & 1: diffs.append('ref still running after %d frames' % out['frames'])
        res = {'name': case['name'], 'kind': case['kind'], 'ok': not diffs, 'diffs': diffs,
               'cycles': kv['cycles'][0], 'instructions': kv['instructions'][0], 'stray': kv['stray'][0],
               'dmas': kv['dmas'][0], 'written': len(mem), 'secs': round(time.time() - t, 2)}
        if not diffs and not case.get('keep'): shutil.rmtree(cdir, ignore_errors=True)
        else:
            json.dump({'case': {k: v for k, v in case.items() if k != 'mem'}, 'result': res},
                      open(os.path.join(cdir, 'case.json'), 'w'), default=str, indent=1)
        return res
    except Exception as e:
        return {'name': case['name'], 'kind': case['kind'], 'ok': False, 'diffs': ['error: ' + str(e)],
                'trace': traceback.format_exc()[-1500:]}


def run_all(cases, kind, jobs, out_dir=OUT):
    os.makedirs(out_dir, exist_ok=True)
    res, skipped = [], []
    with ProcessPoolExecutor(jobs) as ex:
        for r in ex.map(run_case, cases, chunksize=4 if kind != 'states' else 1):
            if r.get('skipped'):
                if r.get('why', '').startswith('master'): print('skip ' + r['name'] + '  ' + r['why'], flush=True)
                skipped.append(r)
                continue
            res.append(r)
            print(('ok   ' if r['ok'] else 'FAIL ') + r['name'] + ('' if r['ok'] else '  ' + ' | '.join(r['diffs'])), flush=True)
    json.dump(res, open(os.path.join(out_dir, f'results_{kind}.json'), 'w'), indent=1)
    if skipped: json.dump(skipped, open(os.path.join(out_dir, f'skipped_{kind}.json'), 'w'), indent=1)
    n_ok = sum(1 for r in res if r['ok'])
    line = f'{kind}: {n_ok}/{len(res)} equal' + (f' ({len(skipped)} skipped)' if skipped else '')
    with open(os.path.join(out_dir, f'summary_{kind}.txt'), 'w') as f:
        f.write(line + '\n')
        for r in res:
            if not r['ok']: f.write(r['name'] + ': ' + ' | '.join(r['diffs']) + '\n')
    print(line)
    return res


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('kind', choices=('unit', 'random', 'states'))
    ap.add_argument('arg', nargs='?')
    ap.add_argument('--only')
    ap.add_argument('--seed', type=int, default=1)
    ap.add_argument('--max', type=int, default=0)
    ap.add_argument('--per', type=int, default=12, help='states: how many states a program and condition')
    ap.add_argument('--jobs', type=int, default=6)
    ap.add_argument('--keep', action='store_true')
    ap.add_argument('--nocart', action='store_true', help='states saved without the RAM cartridge (the core set up so)')
    a = ap.parse_args()
    if a.nocart: os.environ['SCU_DSP_NOCART'] = '1'
    if a.kind == 'unit':
        import unit_cases
        cases = unit_cases.cases()
        if a.only: cases = [c for c in cases if a.only in c['name']]
    elif a.kind == 'random':
        import random_cases
        cases = random_cases.cases(int(a.arg or 100), a.seed)
    else:
        import state_cases
        cases = state_cases.cases(a.arg, a.max, per=a.per)
    for c in cases:
        c.setdefault('kind', a.kind)
        if a.keep: c['keep'] = True
    run_all(cases, a.kind + ('_nocart' if a.nocart else ''), a.jobs)


if __name__ == '__main__':
    main()
