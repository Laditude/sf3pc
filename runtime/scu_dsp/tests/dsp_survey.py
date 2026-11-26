"""Which Beetle save states hold an SCU DSP program, and in what condition (loaded, running, mid-DMA, ended): the
inputs for the state-level tests (state_cases.py). Reads the first part of each state only.

    python -I dsp_survey.py LIST OUT.jsonl [--jobs 3] [--sample F]

OUT.jsonl is written as it goes (one state a line) and states already in it are skipped, so a run can stop and go on.
--sample F: every state under a Work folder (raw states, quick to read) and the fraction F of the others (RetroArch's
compressed states on the emulators' folders). Mind the disk: other work shares it (a few jobs are enough).

LIST: a text file of state paths, one per line, optionally "label<TAB>path" (Work/sf3pc/vdp_ref/states_all.tsv's
"size<TAB>path" lines work too: a first field that is a number is ignored).
Each program is recognised by its first words against the game's three programs and the loader (the scenarios'
1ST.BIN in Work/<S1|S2|S3|PD>; the bytes are never written anywhere).
"""
import os, sys, json, struct, hashlib, argparse
from concurrent.futures import ProcessPoolExecutor
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import beetle_dsp as B

PROJECT = os.path.normpath(os.path.join(HERE, '..', '..', '..', '..'))
WORK = os.environ.get('SF3_WORK', os.path.join(PROJECT, 'Work'))
# the programs in S3's 1ST.BIN (loaded at 0x06004000): address, words
PROGRAMS = {'WaveMania': (0x0602197C, 0xF3), 'TexMan': (0x06021D48, 0x100), 'TransMix': (0x06022158, 0xDC)}
LOADER = (0x06022148, 4)


def program_words():
    d = open(os.path.join(WORK, 'S3', '1ST.BIN'), 'rb').read()
    get = lambda a, n: list(struct.unpack('>%dI' % n, d[a - 0x06004000:a - 0x06004000 + 4 * n]))
    return {k: get(*v) for k, v in PROGRAMS.items()}, get(*LOADER)


def classify(prog, progs, loader):
    best, score = None, 0
    for k, w in progs.items():
        n = min(len(w), 0xFC)
        m = sum(1 for i in range(n) if prog[i] == w[i])
        if m > score: best, score = k, m
    if best is None: return ('reset' if all(x == 0xF0000000 for x in prog) else 'other'), prog[0xFC:0x100] == loader
    kind = best if score >= 0.95 * min(len(progs[best]), 0xFC) else ('partial:' + best if score > 32 else 'other')
    if all(x == 0xF0000000 for x in prog): kind = 'reset'
    return kind, prog[0xFC:0x100] == loader


def survey_one(path):
    try:
        blob = B.read_state(path, limit=0x8000)
        secs = B.sections(blob)
        v = B.dsp_vars(blob, secs)
    except Exception as e:
        return {'path': path, 'error': str(e)[:200]}
    return {'path': path, 'state': v['DSP.State'], 'pc': v['DSP.PC'], 'next': v['DSP_NextInstr'],
            'end': v['DSP.FlagEnd'], 't0_until': v['DSP.T0_Until'], 'cycle': v['DSP.CycleCounter'],
            'lastts': v['DSP.LastTS'], 'lop': v['DSP.LOP'], 'top': v['DSP.TOP'], 'ct': v['DSP.CT'],
            'pramcount': v['DSP.PRAMDMABufCount'],
            'prog_sha': hashlib.sha1(struct.pack('<256I', *v['DSP_ProgRAM'])).hexdigest()[:12],
            'prog': v['DSP_ProgRAM'], 'data_sha': hashlib.sha1(struct.pack('<256I', *v['&DSP.DataRAM[0][0]'])).hexdigest()[:12]}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('list'); ap.add_argument('out')
    ap.add_argument('--jobs', type=int, default=3)
    ap.add_argument('--sample', type=float, default=1.0)
    a = ap.parse_args()
    import random
    rnd = random.Random(11)
    paths = []
    for line in open(a.list, encoding='utf-8'):
        f = line.rstrip('\r\n').split('\t')
        if not f[-1]: continue
        if '/Work/' not in f[-1].replace('\\', '/') and rnd.random() >= a.sample: continue
        paths.append(f[-1])
    done = set()
    if os.path.exists(a.out):
        for line in open(a.out, encoding='utf-8'):
            try: done.add(json.loads(line)['path'])
            except ValueError: pass
    todo = [p for p in paths if p not in done]
    print(len(paths), 'states,', len(todo), 'to read', flush=True)
    progs, loader = program_words()
    kinds = {}
    with open(a.out, 'a', encoding='utf-8') as fo, ProcessPoolExecutor(a.jobs) as ex:
        for i, r in enumerate(ex.map(survey_one, todo, chunksize=32)):
            if 'prog' in r:
                r['kind'], r['loader'] = classify(r['prog'], progs, loader)
                del r['prog']
                kinds[r['kind']] = kinds.get(r['kind'], 0) + 1
            fo.write(json.dumps(r) + '\n')
            if i % 2000 == 0:
                print(i, len(todo), kinds, flush=True)
                fo.flush()
    out = [json.loads(l) for l in open(a.out, encoding='utf-8')]
    st = {}
    for r in out:
        if 'state' in r: st[(r['kind'], r['state'])] = st.get((r['kind'], r['state']), 0) + 1
    for k in sorted(st, key=str): print(k, st[k])


if __name__ == '__main__':
    main()
