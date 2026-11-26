"""The game's own SCU DSP programs from the project's Beetle states, for dsp_cases.py: each chosen state is run with its
CPUs frozen (beetle_ref.freeze_cpus) in one of these modes, and the interpreter starts from the same DSP state and memory:

  resume   the state was saved while a program ran: the rest of that run
  job      (S3-layout 1ST) the job 1ST would run next for the program loaded: its parameters written to data RAM as
           s1st_wavemania / s1st_texman / s1st_transmix write them (0x06014820, 0x06014948, 0x06014AC8), the loader
           at program address 0xFC with data RAM 62/63 set as s1st_dsp_run does (0x060147BC), started at 0xFC: the
           program-RAM DMA, its commit and the whole program
  pc0      the same parameters, the program already in program RAM, started at 0 (s1st_dsp_start(0): the same
           program run again)
  restart  (other layouts) the program in program RAM started at 0 on the data RAM as the state left it

A control run of the same state with the DSP stopped lists the words something else (the frozen CPUs' last work, a
transfer in flight) writes in those frames; they are left out of the comparison and counted.
"""
import os, sys, json, struct, random
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import beetle_dsp as B

# 1ST (S3 layout): the programs and the job system's variables
PROGS = {17: (0x0602197C, 0xF3, 'WaveMania'), 34: (0x06021D48, 0x100, 'TexMan'), 51: (0x06022158, 0xDC, 'TransMix')}
LOADER = 0x06022148
DSP_PROG, DSP_CUR, JOBS = 0x060224CC, 0x06029D82, 0x06029A00
KIND_OF = {'WaveMania': 17, 'TexMan': 34, 'TransMix': 51}


def r32(blob, secs, a): return struct.unpack('>I', B.mem_read(blob, a, 4, secs))[0]
def r16(blob, secs, a): return struct.unpack('>H', B.mem_read(blob, a, 2, secs))[0]


def s3_layout(blob, secs):
    """the state's 1ST holds the three programs and the loader at S3's addresses"""
    try:
        d = open(os.path.join(os.environ.get('SF3_WORK', os.path.join(HERE, '..', '..', '..', '..', 'Work')), 'S3', '1ST.BIN'), 'rb').read()
    except OSError:
        return False
    for a, n, _ in PROGS.values():
        if B.mem_read(blob, a, 16, secs) != d[a - 0x06004000:a - 0x06004000 + 16]: return False
    return True


def job_params(blob, secs, kind):
    """(job slot, the parameter words as 1ST writes them to data RAM, data RAM address) for the job 1ST would run
    next with this program: the current job, else the first job of that kind that is not free"""
    cur = struct.unpack('>h', B.mem_read(blob, DSP_CUR, 2, secs))[0]
    slots = ([cur & 31] if cur >= 0 else []) + list(range(32))
    for i in slots:
        job = JOBS + 28 * i
        if r32(blob, secs, job + 8) == 0 or r32(blob, secs, job + 4) != kind: continue
        pp = r32(blob, secs, job + 12)
        if not (0x06000000 <= pp < 0x06100000): continue
        p = [r32(blob, secs, pp + 4 * k) for k in range(15)]
        if kind == 17:
            w = [(p[0] & 0x0FFFFFFF) >> 2, (p[1] & 0x0FFFFFFF) >> 2, (p[2] & 0x0FFFFFFF) >> 2, p[3], p[4],
                 (p[5] & 0x0FFFFFFF) >> 2, p[6], p[7], p[8], p[9]]
            return i, w, 0
        if kind == 34:
            w = [(p[0] & 0x0FFFFFFF) >> 2, (p[1] & 0x0FFFFFFF) >> 2, (p[2] & 0x0FFFFFFF) >> 2] + p[3:12] + \
                [p[12] >> 2, p[13], p[14]]
            return i, w, 98
        if kind == 51:
            w = [(p[0] & 0x0FFFFFFF) >> 2, (p[1] & 0x0FFFFFFF) >> 2, (p[2] & 0x0FFFFFFF) >> 2, p[3] >> 1, p[4], p[5]]
            return i, w, 96
    return None


def apply_job(blob, secs, kind, mode):
    """data RAM, program RAM and the start for a job case; returns a note, or None when no job fits"""
    jp = job_params(blob, secs, kind)
    if not jp: return None
    slot, w, at = jp
    v = B.dsp_vars(blob, secs)
    data = list(v['&DSP.DataRAM[0][0]'])
    for k, x in enumerate(w): data[(at + k) & 255] = x & 0xFFFFFFFF
    vals = {'&DSP.DataRAM[0][0]': data}
    if mode == 'job':
        a, n, _ = PROGS[kind]
        data[62] = a >> 2
        data[63] = n
        prog = list(v['DSP_ProgRAM'])
        for k in range(4): prog[0xFC + k] = r32(blob, secs, LOADER + 4 * k)
        vals['DSP_ProgRAM'] = prog
        vals['DSP.PRAMDMABufCount'] = 0
    B.set_dsp_vars(blob, vals, secs)
    return f'job slot {slot}, {len(w)} words at data RAM {at}'


def cases(survey_path, max_cases=0, seed=7, per=12):
    sv = [r for r in (json.loads(l) for l in open(survey_path, encoding='utf-8')) if 'kind' in r]
    r = random.Random(seed)
    groups = {}
    for x in sv:
        k = x['kind']
        if k not in KIND_OF: continue
        groups.setdefault((k, bool(x['state'] & 1)), {}).setdefault(os.path.dirname(x['path']), []).append(x)
    picks = []
    for key in sorted(groups):                                  # up to `per` states a program and condition, each
        dirs = sorted(groups[key])                              # from another folder (another scene or run)
        r.shuffle(dirs)
        picks += [r.choice(groups[key][d]) for d in dirs[:per]]
    r.shuffle(picks)
    out = []
    for x in picks:
        base = os.path.basename(x['path']).replace(' ', '_').replace('.', '_')
        tag = f"{x['kind']}_{os.path.basename(os.path.dirname(x['path']))[:20]}_{base[-28:]}"
        modes = (['resume'] if x['state'] else []) + ['job', 'pc0', 'restart']
        for m in modes:
            out.append({'name': f'{tag}_{m}', 'state_path': x['path'], 'mode': m, 'program': x['kind'],
                        'kind': 'states'})
    if max_cases: out = out[:max_cases]
    return out
