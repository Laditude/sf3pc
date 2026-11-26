"""PC funcdiff (P1; docs/ARCHITECTURE.md "Parity testing", item 1): SF3Sync's captured calls replayed on the 64-bit
program. Per call, the original SH-2 code (the interpreter) and the PC's compile of the C run from the capture's state
(the start of the frame the call was made in); tests/pc_funcdiff/pc_funcdiff.cpp (`sf3pc64.exe --funcdiff`) compares
r0, the memory written, the hardware writes and the calls out of the module as SF3Sync's emu/funcdiff.py does. Its
header lists the rules, and where the PC's differ (VRAM by final bytes, compiler helpers in line, 8/16-bit returns in
their width).

    python -I tools/pc_funcdiff.py [--build DIR] [--disc S3.cue] [--modules p1 | all | 1ST,X002,...] [--quick]
                                   [--per-fn N] [--states N] [--jobs N] [--out DIR] [--captures DIR]

--modules: p1 (default: 1ST, X001, X002, X003, X005, the plan's P1 list), all (every S3/PD engine module with capture
folders), or names. Capture folders by module: Work/runs/capture/x0NN* for module X0NN; st_*, sgl_*, lib1st_* for 1ST
(its game code, the SGL pieces and libraries now in C). Only functions the unit has C for are run.
--states N: a sample: per module at most N states (each capture state is a 9.4 MB file to read), chosen greedily to
reach every captured function, with at most --per-fn calls of each function (default 30). --quick: the nightly's
sample, --states 12 --per-fn 3. Without either every captured call runs (--per-fn then caps calls of a function per
folder; 0 = all).
--jobs N: processes per module, each with its own states (default 8).
--self-test: the comparison's sensitivity: each function's cases run another function's C (the next one with as many
parameters); a function whose cases all stay SAME there is one the test can't tell from its neighbour.

SF3Sync is only read (SF3SYNC_ROOT, as for the build): emu/funcdiff.py for its argument counts (ARGS_READ, the decomp's
own parameter counts, the C's CALLF declarations), harness.py's stubs. Captures are Saturn data and stay in Work.

Output in --out (default Work/pc_tests/funcdiff): summary.txt (per module: functions run, the same in every case,
differing with the first difference each, cases skipped by kind), summary.json, and per module the job and the
program's raw lines (<unit>.job.N, <unit>.out.N). Exit 1 on a new difference: a function differing (or stopped by a
step limit or a fatal stop) that tools/pc_funcdiff_known.json doesn't list with its cause, or the program dying on a
case. A listed function that is the same in every case run is reported (fixed, or not reached by the sample).
"""
import os, re, sys, json, time, argparse, subprocess, collections, hashlib, concurrent.futures
HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
PROJECT = os.path.normpath(os.environ.get('SF3_PROJECT') or os.path.join(REPO, '..'))
WORK = os.environ.get('SF3_WORK', os.path.join(PROJECT, 'Work'))
ROOT = os.path.normpath(os.environ.get('SF3SYNC_ROOT', os.path.join(PROJECT, 'SF3Sync', 'sf3sync')))
DISC = os.path.join(PROJECT, 'SF3Sync', 'Shining Force III - Scenario 3 - Hyouheki no Jashinguu (Japan).cue')
P1 = ['s3_1st', 's3_x001', 's3_x002', 's3_x003', 's3_x005']
HELPERS = (0x06020C6C, 0x06021190)        # 1ST's compiler helpers: shifts, divisions, memset, memcpy, string helpers
# funcdiff options the Saturn module tests used on captured calls (decomp/README.md's rows)
MODULE_OPTS = {
    # 1ST's calls out of itself are callbacks the C makes with no arguments (the job runner's tasks, the frame
    # interrupt's hooks): compared by the target alone, not the four leftover registers of funcdiff's default
    's3_1st': dict(nargs_default=0),
    's3_x005': dict(stackfill=0x0607, set={0x06023AC2: '00'}, nargs_default=1),
    's3_x006': dict(nargs_default=0),
    's3_x012': dict(stackfill=0x0607),
    # the backup library through the BIOS's table (0x06000354; the library at 0x0609B4F0): the counts the C's CALLFs
    # on the table entries declare (x032.c: SelPart 2, Format 1, Stat 3, Write 4, Read 3, Delete 2, Dir 4, Verify 3,
    # GetDate 2, SetDate 1; BUP_Init 3), as the Saturn test's --nargs; the BIOS's BUP_Init stubbed (not mapped)
    's3_x032': dict(stubs=[0x0007D600], nargs={0x0007D600: 3, 0x0609B7B4: 2, 0x0609B89A: 1, 0x0609BB62: 3,
                                                0x0609BF68: 4, 0x0609C84A: 3, 0x0609CBCC: 2, 0x0609CDA4: 4,
                                                0x0609CFBC: 3, 0x0609D360: 2, 0x0609D454: 1}),
}
MODULE_OPTS['pd_x032'] = MODULE_OPTS['s3_x032']
FOLDER_UNITS = {'st_': ['s3_1st'], 'sgl_': ['s3_1st'], 'lib1st_': ['s3_1st']}


def units_of(build):
    info = json.load(open(os.path.join(build, 'build_info.json'), encoding='utf-8'))
    man = json.load(open(os.path.join(info['units_dir'], 'units.json'), encoding='utf-8'))
    return {u['name']: u for u in man['units']}, info


def split_params(s):
    out, depth, cur = [], 0, ''
    for ch in s:
        if ch == '(':
            depth += 1
        elif ch == ')':
            depth -= 1
        if ch == ',' and depth == 0:
            out.append(cur.strip()); cur = ''
        else:
            cur += ch
    if cur.strip(): out.append(cur.strip())
    return out


def kind(t):
    """an IR type with its attributes -> v (void), i32, u8, s8, u16, s16"""
    w = t.split()
    base = 'i8' if 'i8' in w else 'i16' if 'i16' in w else 'void' if 'void' in w else 'i32'
    if base == 'void': return 'v'
    if base == 'i32': return 'i32'
    return ('s' if 'signext' in w else 'u') + base[1:]


def ir_functions(build, unit):
    """{address: dict(name, ret, ext, nparams, variadic)} of the unit's ORIG functions, from the build's rewritten IR"""
    text = open(os.path.join(build, 'll', unit + '.m3.ll'), encoding='utf-8').read()
    m = re.search(r'^@pc_disp_%s = [^\n]*' % re.escape(unit), text, re.M)
    disp = {int(a): n for a, n in re.findall(r'\{ i32 (\d+), ptr @([\w.$]+) \}', m.group(0))} if m else {}
    defs = {}
    for dm in re.finditer(r'^define ((?:internal |dso_local |hidden )*)(.*?)@([\w.$"]+)\((.*)\)[^(]*\{$', text, re.M):
        defs[dm.group(3)] = (dm.group(2).strip(), dm.group(4))
    out = {}
    for a, n in disp.items():
        if n not in defs: continue
        ret, ps = defs[n]
        params = split_params(ps)
        variadic = bool(params) and params[-1] == '...'
        if variadic: params = params[:-1]
        ext = ''.join({'u8': 'b', 's8': 'B', 'u16': 'h', 's16': 'H'}.get(kind(p), 'w') for p in params)
        out[a & 0x1FFFFFFF] = dict(name=n, ret=kind(ret), ext=ext, nparams=len(params), variadic=variadic)
    return out


def import_funcdiff():
    sys.path.insert(0, os.path.join(ROOT, 'tools', 'sh2'))
    sys.path.insert(0, os.path.join(ROOT, 'emu'))
    import funcdiff
    return funcdiff


def decomp_nargs(fd, cache_dir):
    """funcdiff.decomp_nargs(True) (21 s: it reads every decomp/s3 file), kept by the files' names, sizes and times"""
    d = os.path.join(ROOT, 'decomp', 's3')
    h = hashlib.sha1(ROOT.encode())
    for f in sorted(os.listdir(d)):
        if f.endswith('.c'):
            st = os.stat(os.path.join(d, f)); h.update(f'{f}:{st.st_size}:{st.st_mtime_ns};'.encode())
    p = os.path.join(cache_dir, 'decomp_nargs_' + h.hexdigest()[:16] + '.json')
    if os.path.exists(p): return {int(k): v for k, v in json.load(open(p)).items()}
    out = fd.decomp_nargs(True)
    os.makedirs(cache_dir, exist_ok=True)
    json.dump({str(k): v for k, v in out.items()}, open(p, 'w'))
    return out


def slot_targets(units):
    """{export slot address: [the code it jumps to, per module image holding it]} of every S3/PD module's original
    file (mov.l @(d,pc),r0; jmp @r0)"""
    out = {}
    for u in units.values():
        if u.get('kind') not in ('module', 'pdmodule') or not u.get('file'): continue
        try:
            img = original_bytes(u)
        except OSError:
            continue
        base = u['base'] & 0x1FFFFFFF
        for o in range(0, min(len(img), 0x2000) - 12, 4):  # the export tables sit at a module's start
            w = int.from_bytes(img[o:o + 2], 'big')
            if w & 0xFF00 == 0xD000 and img[o + 2:o + 4] == b'\x40\x2b':
                lit = ((base + o + 4) & ~3) - base + (w & 0xFF) * 4
                if lit + 4 <= len(img): out.setdefault(base + o, []).append(int.from_bytes(img[lit:lit + 4], 'big'))
    return out


def nargs_table(fd, cache_dir, c_files, slots=None):
    """funcdiff main()'s argument counts for calls out: ARGS_READ, then the decomp's own counts, 1ST's library counts,
    the C's CALLF declarations: {address: (registers, stack words)}. One change: an ARGS_READ entry written for an
    export slot (read off the code by hand) also counts for the code the slot jumps to, before the decomp's derived
    count there, which is the largest of the modules sharing the address (X003's 0x0603A958, one parameter, got X009's
    three, so its callers' leftover registers were compared)"""
    args_read, stk = dict(fd.ARGS_READ), {}
    for a, n in fd.ARGS_READ.items():
        for t in (slots or {}).get(a, []):
            args_read.setdefault(t & 0x1FFFFFFF, n)
    def note(a, n):
        if a not in args_read:
            args_read[a] = min(4, n)
            if n > 4: stk[a] = n - 4
    for k, v in decomp_nargs(fd, cache_dir).items(): note(k, v)
    for k, v in fd.LIB_NARGS.items(): args_read.setdefault(k, v)
    for f in c_files:
        src = open(f, encoding='utf-8', errors='replace').read()
        for m in re.finditer(r'CALLF\(0x([0-9A-Fa-f]{8}),\s*[^,()]+(?:\([^)]*\))?[^,()]*,\s*\(([^)]*)\)\)', src):
            ps = m.group(2).strip()
            note(int(m.group(1), 16), 0 if ps in ('', 'void') else ps.count(',') + 1)
    return {a: (n, stk.get(a, 0)) for a, n in args_read.items()}


def folders_for(unit, captures):
    names = sorted(x for x in os.listdir(captures) if os.path.exists(os.path.join(captures, x, 'captures.json')))
    out = []
    for x in names:
        us = next((v for p, v in FOLDER_UNITS.items() if x.startswith(p)), None)
        if us is None:
            m = re.match(r'(x\d{3})(?![0-9])', x)
            us = ['s3_' + m.group(1), 'pd_' + m.group(1)] if m else []
        if unit in us: out.append(x)
    return out


def pick_quick(calls, per_fn, max_states):
    """states chosen greedily to reach every function (per_fn calls each), at most max_states of them"""
    by_state = collections.defaultdict(list)
    for c in calls: by_state[c['state_path']].append(c)
    need = collections.Counter({c['fn']: per_fn for c in calls})
    cnts = {s: collections.Counter(c['fn'] for c in cs) for s, cs in by_state.items()}
    chosen, nstates = [], 0
    while nstates < max_states and by_state:
        def gain(s):                           # functions not reached yet first, then calls still wanted
            return (sum(1 for f in cnts[s] if need[f] == per_fn), sum(min(v, need[f]) for f, v in cnts[s].items()))
        s = max(by_state, key=lambda s: (gain(s), s))
        if gain(s)[1] == 0: break
        nstates += 1
        cs = by_state.pop(s)
        for c in cs:
            if need[c['fn']] > 0:
                chosen.append(c); need[c['fn']] -= 1
    return chosen


def collect(unit, fns, captures, quick, per_fn, max_states):
    """the cases of a unit: [dict(id, fn, args, state_path, folder, frame)], and the calls left out (kind: count)"""
    calls, skipped = [], collections.Counter()
    for folder in folders_for(unit, captures):
        caps = json.load(open(os.path.join(captures, folder, 'captures.json'), encoding='utf-8'))
        per = collections.Counter()
        for i, c in enumerate(caps):
            fn = int(c['pc'], 16) & 0x1FFFFFFF
            f = fns.get(fn)
            if f is None:
                skipped['no C in the unit'] += 1
                continue
            n = 12 if f['variadic'] else f['nparams']
            if n > 4 and 'stack' not in c:
                skipped['stack arguments not captured'] += 1
                continue
            if per_fn and not max_states and per[fn] >= per_fn:
                continue
            per[fn] += 1
            args = list(c['args'][:4]) + (list(c.get('stack', []))[:n - 4] if n > 4 else [])
            calls.append(dict(id=f'{folder}:{i}', fn=fn, args=[x & 0xFFFFFFFF for x in args], frame=c['frame'],
                              folder=folder, state_path=os.path.join(captures, folder, c['state'])))
    if max_states: calls = pick_quick(calls, per_fn or 30, max_states)
    calls.sort(key=lambda c: (c['state_path'], c['fn'], c['id']))
    return calls, skipped


def original_file(u):
    return os.path.join(WORK, 'S3' if u['disc'] == 'S3' else u['disc'], u['file'])


def original_bytes(u):
    d = open(original_file(u), 'rb').read()
    return d[u.get('offset', 0):]


def write_job(path, unit, fns, nargs, stubs, opts, cases, orig, base, swaps=(), image=None):
    L = [f'# tools/pc_funcdiff.py: {len(cases)} cases', f'unit {unit}', f'helpers {HELPERS[0]:08X} {HELPERS[1]:08X}']
    if image: L.append(f'image {image[1]:X} {image[2]:X} | {image[0]}')
    for s in sorted(set(stubs) | set(opts.get('stubs', []))): L.append(f'stub {s:08X}')
    L.append(f'nargs_default {opts.get("nargs_default", 4)}')
    for a, (r, s) in sorted(nargs.items()): L.append(f'nargs {a & 0xFFFFFFFF:08X} {r} {s}')
    if 'stackfill' in opts: L.append(f'stackfill {opts["stackfill"]:04X}')
    for a, b in swaps: L.append(f'swap {a:08X} {b:08X}')
    for a, hx in opts.get('set', {}).items(): L.append(f'set {a:08X} {hx}')
    for a in sorted({c['fn'] for c in cases}):
        f = fns[a]
        o = (a - base) & 0x1FFFFFFF
        b16 = orig[o:o + 16].hex().upper().ljust(32, '0')
        L.append(f'fn {a:08X} {f["ret"]} {f["nparams"]} {b16} {f["ext"] or "-"}')
    for c in cases:
        L.append(f'case {c["id"]} {c["fn"]:08X} {len(c["args"])} ' + ' '.join(f'{x:08X}' for x in c['args'])
                 + f' | {c["state_path"]}')
    open(path, 'w', encoding='utf-8', newline='\n').write('\n'.join(L) + '\n')


def read_out(path):
    rows = []
    if os.path.exists(path):
        for ln in open(path, encoding='utf-8', errors='replace'):
            p = ln.rstrip('\n').split('\t')
            if len(p) >= 2: rows.append((p[0], p[1], p[2] if len(p) > 2 else ''))
    return rows


def run_chunk(exe, job, out, disc, ids):
    """the program over a job, started again after a case it died on (that case recorded as PC_DIED)"""
    if os.path.exists(out): os.remove(out)
    start = 0
    while start < len(ids):
        r = subprocess.run([exe, '--funcdiff', job, out, disc, '--from', str(start)], capture_output=True, text=True,
                           errors='replace')
        rows = read_out(out)
        if r.returncode == 2 and 'funcdiff:' in (r.stderr or '') and not rows:
            return 'the program did not start: ' + (r.stderr or '').strip()[-400:]
        done = {x for x, _, _ in rows}
        k = next((i for i in range(start, len(ids)) if ids[i] not in done), len(ids))
        if k >= len(ids): break
        # the program writes PC_DIED itself for a hang, an exception or a fatal stop it couldn't end the case on; a
        # death without a word is recorded here
        if not (rows and rows[-1][1] == 'PC_DIED' and k > 0 and rows[-1][0] == ids[k - 1]):
            tail = ' '.join((r.stderr or '').split())[-300:]
            with open(out, 'a', encoding='utf-8') as f:
                f.write(f'{ids[k]}\tPC_DIED\texit {r.returncode}: {tail}\n')
            k += 1
        start = k
    return ''


def run_unit(exe, disc, build, unit, u, fd, args, out_dir):
    fns = ir_functions(build, unit)
    cases, skipped = collect(unit, fns, args.captures, args.quick, args.per_fn, args.states)
    res = dict(unit=unit, functions_with_c=len(fns), cases=len(cases), not_run=dict(skipped), folders=folders_for(unit, args.captures))
    if not cases:
        res.update(results={}, note='no captured calls of a function the unit has C for')
        return res
    c_files = [os.path.join(ROOT, 'decomp', x) for x in u.get('covers', [])]
    nargs = nargs_table(fd, os.path.join(WORK, 'pc_tests', 'cache'), [f for f in c_files if os.path.exists(f)],
                        args.slots)
    orig = original_bytes(u)
    opts = MODULE_OPTS.get(unit, {})
    for a, n in opts.get('nargs', {}).items(): nargs[a] = (min(4, n), max(0, n - 4))
    swaps = []
    if args.self_test:                         # each function's cases on the next function's C (as many parameters)
        have = sorted({c['fn'] for c in cases})
        allf = sorted(fns)
        for a in have:
            k = allf.index(a)
            b = next((allf[(k + j) % len(allf)] for j in range(1, len(allf))
                      if fns[allf[(k + j) % len(allf)]]['nparams'] == fns[a]['nparams']), None)
            if b is not None: swaps.append((a, b))
    # chunks by state, so each process reads its own states
    groups = collections.OrderedDict()
    for c in cases: groups.setdefault(c['state_path'], []).append(c)
    nj = max(1, min(args.jobs, len(groups)))
    chunks = [[] for _ in range(nj)]
    for g in sorted(groups.values(), key=len, reverse=True):
        min(chunks, key=len).extend(g)
    for ch in chunks: ch.sort(key=lambda c: (c['state_path'], c['fn'], c['id']))
    jobs = []
    for k, ch in enumerate(chunks):
        if not ch: continue
        jp, op = os.path.join(out_dir, f'{unit}.job.{k}'), os.path.join(out_dir, f'{unit}.out.{k}')
        write_job(jp, unit, fns, nargs, fd.COMMON_STUBS.keys(), opts, ch, orig, u['base'] & 0x1FFFFFFF, swaps,
                  (original_file(u), u.get('offset', 0), min(u['size'], len(orig))))
        jobs.append((jp, op, [c['id'] for c in ch]))
    with concurrent.futures.ThreadPoolExecutor(len(jobs)) as ex:
        errs = list(ex.map(lambda j: run_chunk(exe, j[0], j[1], disc, j[2]), jobs))
    if any(errs):
        res['error'] = next(e for e in errs if e)
    by_id = {c['id']: c for c in cases}
    per_fn = collections.defaultdict(lambda: dict(counts=collections.Counter(), first={}))
    work = collections.Counter()
    for _, op, _ in jobs:
        for cid, st, det in read_out(op):
            c = by_id.get(cid)
            if not c: continue
            e = per_fn[c['fn']]
            e['counts'][st] += 1
            if st == 'SAME':
                w = dict(x.split('=') for x in det.split() if '=' in x)
                for k in ('steps', 'calls', 'io', 'ram'): work[k] += int(w.get(k, 0))
                work['idle'] += all(int(w.get(k, 0)) == 0 for k in ('calls', 'io', 'ram'))
            if st not in ('SAME',) and st not in e['first']:
                e['first'][st] = f'{cid} (frame {c["frame"]}, args {" ".join(hex(x) for x in c["args"])}): {det}'
    out = {}
    for a in sorted(per_fn):
        e = per_fn[a]
        out[f'{a:08X}'] = dict(name=fns[a]['name'], counts=dict(e['counts']), first=e['first'])
    res['results'] = out
    res['work'] = dict(work)                   # over the SAME cases: the original's steps, calls out, hardware writes,
    return res                                 # work RAM bytes changed; idle: cases with none of the three


def verdict(res):
    """per unit: functions run (a case compared), the same, differing, stopped only (no case compared)"""
    rs = res.get('results', {})
    ran = [a for a, e in rs.items() if e['counts'].get('SAME', 0) + e['counts'].get('DIFF', 0)]
    diff = [a for a, e in rs.items() if e['counts'].get('DIFF', 0)]
    died = [a for a, e in rs.items() if e['counts'].get('PC_DIED', 0)]
    abort = [a for a, e in rs.items() if e['counts'].get('PC_ABORT', 0)]
    same = [a for a in ran if a not in diff and a not in died]
    tot = collections.Counter()
    for e in rs.values(): tot.update(e['counts'])
    return dict(run=len(ran), same=len(same), differ=len(diff), died=len(died), aborted=len(abort), cases=dict(tot),
                differ_list=diff, died_list=died, abort_list=abort)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--build', default=os.path.join(WORK, 'pc_tests', 'build'))
    ap.add_argument('--exe', help='the program (default BUILD/sf3pc64.exe)')
    ap.add_argument('--disc', default=DISC)
    ap.add_argument('--modules', default='p1')
    ap.add_argument('--quick', action='store_true')
    ap.add_argument('--per-fn', type=int, default=0)
    ap.add_argument('--states', type=int, default=0)
    ap.add_argument('--jobs', type=int, default=8)
    ap.add_argument('--out', default=os.path.join(WORK, 'pc_tests', 'funcdiff'))
    ap.add_argument('--captures', default=os.path.join(WORK, 'runs', 'capture'))
    ap.add_argument('--self-test', action='store_true')
    ap.add_argument('--known', default=os.path.join(HERE, 'pc_funcdiff_known.json'),
                    help='known differences, by unit and address, with their cause (they fail no run); "" for none')
    args = ap.parse_args()
    if args.quick:
        args.states = args.states or 12
        args.per_fn = args.per_fn or 3
    t0 = time.time()
    os.makedirs(args.out, exist_ok=True)
    exe = args.exe or os.path.join(args.build, 'sf3pc64.exe')
    units, info = units_of(args.build)
    if args.modules == 'p1': want = P1
    elif args.modules == 'all':
        want = [n for n, u in units.items() if u.get('kind') == 'module' and 'src' in u]
    else:
        want = []
        for m in args.modules.split(','):
            m = m.strip().lower()
            want.append(m if m in units else 's3_' + m)
    fd = import_funcdiff()
    args.slots = slot_targets(units)
    all_res, lines = {}, []
    for unit in want:
        if unit not in units or 'src' not in units[unit]:
            all_res[unit] = dict(unit=unit, error='not in this build'); continue
        t1 = time.time()
        res = run_unit(exe, args.disc, args.build, unit, units[unit], fd, args, args.out)
        res['seconds'] = round(time.time() - t1, 1)
        res['verdict'] = verdict(res)
        all_res[unit] = res
        v = res['verdict']
        print(f'{unit}: {res["cases"]} cases, functions run {v["run"]}, same {v["same"]}, differ {v["differ"]}, '
              f'died {v["died"]}, stopped {v["aborted"]} ({res["seconds"]} s) {v["cases"]}', flush=True)
    # summary
    L = [f'PC funcdiff: build {args.build} (SF3Sync {info.get("root")}), {"quick" if args.quick else f"sample ({args.states} states a module, {args.per_fn or 30} calls a function)" if args.states else "every captured call"}, '
         f'{time.strftime("%Y-%m-%d %H:%M")}, {time.time() - t0:.0f} s', '']
    known = {}
    if args.known and os.path.exists(args.known):
        known = {u: {a.upper(): why for a, why in d.items()} for u, d in json.load(open(args.known, encoding='utf-8')).items()
                 if not u.startswith('_')}
    bad, new = False, []
    for unit, res in all_res.items():
        if 'verdict' not in res:
            L.append(f'{unit}: {res.get("error") or res.get("note")}'); continue
        v = res['verdict']
        kn = known.get(unit, {})
        L.append(f'{unit}: {res["cases"]} cases; functions run {v["run"]} (of {res["functions_with_c"]} with C), '
                 f'same {v["same"]}, differ {v["differ"]} ({sum(1 for a in v["differ_list"] if a in kn)} known), '
                 f'died {v["died"]}; cases {v["cases"]}; not run {res["not_run"]}; '
                 f'work in the SAME cases {res.get("work", {})}'
                 + (f'; {res["note"]}' if res.get('note') else '') + (f'; ERROR {res["error"]}' if res.get('error') else ''))
        for a, e in res.get('results', {}).items():
            for st in ('DIFF', 'PC_DIED', 'PC_ABORT'):
                if st in e['first']:
                    limit = st == 'PC_ABORT' and 'direct call of stubbed' in e['first'][st]
                    tag = ' [known: ' + kn[a] + ']' if a in kn and st != 'PC_DIED' else ' [test limitation]' if limit else ' [NEW]'
                    L.append(f'    {a} {e["name"]}: {st} x{e["counts"][st]} of {sum(e["counts"].values())}{tag}: {e["first"][st]}')
                    if tag == ' [NEW]': new.append(f'{unit} {a} {e["name"]}: {st}: {e["first"][st]}')
            if a in kn and not (e['counts'].get('DIFF') or e['counts'].get('PC_ABORT')) and e['counts'].get('SAME'):
                L.append(f'    {a} {e["name"]}: the same in all {e["counts"]["SAME"]} cases run, though listed as a known '
                         f'difference ({args.known}): fixed, or not reached by this sample')
        bad |= bool(res.get('error'))
    bad |= bool(new)
    L.insert(2, f'Result: {"FAIL" if bad else "PASS"}: {len(new)} new difference(s)' + (f'; first: {new[0]}' if new else ''))
    L.insert(3, '')
    open(os.path.join(args.out, 'summary.txt'), 'w', encoding='utf-8').write('\n'.join(L) + '\n')
    json.dump(all_res, open(os.path.join(args.out, 'summary.json'), 'w', encoding='utf-8'), indent=1)
    print('\n'.join(L))
    sys.exit(1 if bad else 0)


if __name__ == '__main__':
    main()
