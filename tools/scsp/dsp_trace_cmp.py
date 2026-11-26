"""The effect DSP's state, reference against model, frame by frame: beetle_ref.py --dsp-trace writes the reference's
at every frame end (ref_dsp.jsonl); scsp_replay with SCSP_DSP_AT writes the model's after the same samples (less the
comparison's shift). Prints the first frames that differ and what differs.

    python tools/scsp/dsp_trace_cmp.py CASE_DIR [--shift 1] [--frames 3]
"""
import os, sys, json, hashlib, struct, argparse, subprocess
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import scsp_case as K

EXE = os.path.join(K.WORK, 'sf3pc', 'scsp2', 'build', 'scsp_replay.exe')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('case'); ap.add_argument('--shift', type=int, default=1); ap.add_argument('--frames', type=int, default=3)
    a = ap.parse_args()
    ref = [json.loads(l) for l in open(os.path.join(a.case, 'ref_dsp.jsonl'))]
    at = os.path.join(a.case, 'dsp_at.txt')
    open(at, 'w').write('\n'.join(str(r['samples'] - a.shift) for r in ref if r['samples'] > a.shift) + '\n')
    subprocess.run([EXE, a.case], env=dict(os.environ, SCSP_DSP_AT=at), check=True, capture_output=True)
    mod = {}
    for line in open(os.path.join(a.case, 'model_dsp.txt')):
        p = line.split()
        n = int(p[0]); mdec = int(p[1]); vals = [int(x, 16) for x in p[2:2 + 176]]
        ring = b''.join(struct.pack('>H', int(x, 16)) for x in p[p.index('R') + 1:])
        mod[n + a.shift] = {'mdec': mdec, 'temp': vals[:128], 'mems': vals[128:160], 'efreg': vals[160:176],
                            'ring': hashlib.sha1(ring).hexdigest()}
    shown = 0
    for r in ref:
        m = mod.get(r['samples'])
        if not m: continue
        d = []
        if r['mdec'] != m['mdec']: d.append(f"MDEC_CT ref {r['mdec']:#x} model {m['mdec']:#x}")
        for k in ('temp', 'mems', 'efreg'):
            bad = [i for i in range(len(r[k])) if r[k][i] != m[k][i]]
            if bad: d.append(f'{k} {len(bad)} differ: ' + ', '.join(f'[{i}] {r[k][i]:X}/{m[k][i]:X}' for i in bad[:6]))
        if r['ring'] != m['ring']: d.append('ring differs')
        if d:
            print(f"after {r['samples']} samples:", '; '.join(d))
            shown += 1
            if shown >= a.frames: break
    if not shown: print('all', len(ref), 'frames equal')


if __name__ == '__main__':
    main()
