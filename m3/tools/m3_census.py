"""What the whole game C would ask of the M3 rewrite (route M3, PC_NATIVE.md section 9): every .c under SF3Sync's
decomp/ is compiled to IR as P0 compiles 1ST (the i686 front end: ILP32, -O2 -disable-llvm-passes, P0's prelude, no
switches set), then counted for the constructs ir_m3.py doesn't handle yet, and run through ir_m3.py's rewrite to see
whether it goes through.

    python -I m3/tools/m3_census.py [--out DIR] [--jobs 8]

Counts, per construct (files and sites): C-defined globals and string literals (need a Saturn address under M3),
function addresses used as values (need the function's Saturn address), memcpy/memset/memmove (need a platform copy),
byval/sret, varargs, atomics other than xchg, frame/return-address builtins, float/double loads and stores (not
byte-swapped by either pass yet), loads and stores of other types (vectors, aggregates), inline assembly. Writes
DIR/census.json and prints a table. Nothing is written into decomp/.
"""
import os, re, sys, json, argparse, collections, subprocess, importlib.util, concurrent.futures
HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
_s = importlib.util.spec_from_file_location('p0build', os.path.join(REPO, 'p0', 'build.py'))
p0 = importlib.util.module_from_spec(_s); _s.loader.exec_module(p0)
_s = importlib.util.spec_from_file_location('ir_m3', os.path.join(HERE, 'ir_m3.py'))
m3 = importlib.util.module_from_spec(_s); _s.loader.exec_module(m3)

CHECKS = {
    'global_data': re.compile(r'^@(?!llvm\.)(?!\.str)[\w.$-]+ = (?!external).*\b(global|constant)\b'),
    'extern_at_address': re.compile(r'^@(?!llvm\.)[\w.$-]+ = external .*\bglobal\b'),
    'string_literal': re.compile(r'^@\.str[\w.]* = '),
    'fn_address_value': None,                                    # counted in count()
    'memcpy_memset': re.compile(r'@llvm\.mem(cpy|move|set)\.'),
    'byval_sret': re.compile(r'\b(byval|sret)\('),
    'varargs': re.compile(r'(\.\.\.\)|@llvm\.va_start|\bva_arg\b)'),
    'atomic_other': re.compile(r'\b(cmpxchg|atomicrmw (?!(volatile )?xchg))'),
    'frame_builtins': re.compile(r'@llvm\.(eh\.dwarf\.cfa|frameaddress|returnaddress|stacksave|stackaddress)'),
    'float_access': re.compile(r'(= load (volatile )?(float|double), ptr|^\s*store (volatile )?(float|double) )'),
    'other_access': re.compile(r'(= load (volatile )?(<|\[|\{|%struct|i1,|i128|i24|i48)|^\s*store (volatile )?(<|\[|\{|%struct|i1 |i128|i24|i48))'),
    'inline_asm': re.compile(r'\basm\b (sideeffect )?"'),
}
CALLPOS = re.compile(r'^\s*(%[\w.$-]+ = )?(tail |musttail |notail )?call [^@]*@[\w.$-]+\(')


def count(ll):
    c = collections.Counter()
    fns = {m.group(1) for m in (re.match(r'^(?:define|declare) [^@]*@([\w.$-]+)\(', x) for x in ll) if m}
    for ln in ll:
        for k, r in CHECKS.items():
            if r and r.search(ln): c[k] += 1
        if not ln.startswith(('@llvm.used', 'define', 'declare')):
            body = re.sub(r'(call [^@(]*)@[\w.$-]+\(', r'\1(', ln, count=1)      # not the callee of a direct call
            refs = re.findall(r'\bptr @([\w.$-]+)', body)
            c['fn_address_value'] += sum(r in fns for r in refs)
            c['global_ref'] += sum(r not in fns and not r.startswith('llvm.') for r in refs)
        if m3.ASM_ANY.search(ln) and not (m3.ASM_GET.search(ln) or m3.ASM_SET.search(ln) or m3.ASM_WRAP.search(ln)
                                         or 'asm sideeffect ""' in ln):
            c['inline_asm_unknown'] += 1
        if 'asm sideeffect ""' in ln: c['asm_empty_barrier'] += 1
    return c


def one(path, out):
    rel = os.path.relpath(path, os.path.join(p0.ROOT, 'decomp')).replace('\\', '/')
    ll = os.path.join(out, rel.replace('/', '__') + '.ll')
    dec = os.path.join(p0.ROOT, 'decomp')
    inc = ['-I', os.path.join(dec, 'include'), '-I', os.path.dirname(path), '-I', os.path.join(os.path.dirname(path), '..'),
           '-I', os.path.join(dec, 's3', 'scenes'), '-I', os.path.join(dec, 's3', 'effect')]
    src = path
    b = os.path.basename(path)
    if os.path.basename(os.path.dirname(path)) == 'effect' and re.match(r'e\d+\.c$', b):
        # an effect block is built with the effect library's C before it (tools/decomp/effects.py's source())
        src = os.path.join(out, rel.replace('/', '__'))
        open(src, 'w', encoding='utf-8', newline='\n').write(
            '#include "lib_effect.c"\n#include "lib_fx.c"\n#include "%s"\n' % b)
    r = subprocess.run([p0.CC, *p0.GAME_CFLAGS, '-include', os.path.join(REPO, 'p0', 'src', 'prelude.h'), *inc,
                        '-S', '-emit-llvm', src, '-o', ll], capture_output=True, text=True)
    if src != path: os.remove(src)
    if r.returncode:
        err = next((x for x in r.stderr.splitlines() if 'error' in x), r.stderr[:200])
        return rel, None, 'front end: ' + err.split('error: ')[-1][:160]
    lines = open(ll, encoding='utf-8', errors='replace').read().split('\n')
    c = count(lines)
    try:
        res = m3.rewrite(lines, 'X', collections.Counter())
        out_ll = ll[:-3] + '.m3.ll'
        open(out_ll, 'w', encoding='utf-8', newline='\n').write('\n'.join(res) + '\n')
        r = subprocess.run([os.path.join(p0.LLVM, 'x86_64-w64-mingw32-clang.exe'), '-O0', '-Wno-everything', '-c',
                            out_ll, '-o', out_ll[:-3] + '.o'], capture_output=True, text=True)
        if r.returncode:
            err = next((x for x in r.stderr.splitlines() if 'error' in x), r.stderr[:200])
            verdict = 'x86-64 compile: ' + re.sub(r'^.*?error: ', '', err)[:160]
        else:
            verdict = 'ok'
            os.remove(out_ll[:-3] + '.o')
        os.remove(out_ll)
    except SystemExit as e:
        verdict = 'rewrite: ' + str(e)[:200]
    except Exception as e:                                      # a form the rewrite's parsing doesn't expect
        verdict = f'rewrite error: {type(e).__name__} {str(e)[:160]}'
    os.remove(ll)
    return rel, dict(c), verdict


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--out', default=os.path.join(p0.WORK, 'pc_m3', 'census'))
    ap.add_argument('--jobs', type=int, default=8)
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    files = []
    for d, _, fs in os.walk(os.path.join(p0.ROOT, 'decomp')):
        if 'drv68k' in d: continue                              # the 68000 driver: its own build (later)
        files += [os.path.join(d, f) for f in fs if f.endswith('.c')]
    res = {}
    with concurrent.futures.ThreadPoolExecutor(a.jobs) as ex:
        for rel, c, v in ex.map(lambda p: one(p, a.out), sorted(files)):
            res[rel] = {'counts': c, 'verdict': v}
    json.dump(res, open(os.path.join(a.out, 'census.json'), 'w', encoding='utf-8'), indent=1)
    tot, nfiles = collections.Counter(), collections.Counter()
    for r in res.values():
        for k, v in (r['counts'] or {}).items():
            tot[k] += v; nfiles[k] += v > 0
    verd = collections.Counter(r['verdict'].split(':')[0] for r in res.values())
    print(f'{len(res)} files: ' + ', '.join(f'{k} {v}' for k, v in verd.most_common()))
    for k in sorted(tot): print(f'  {k:22s} {tot[k]:6d} sites in {nfiles[k]:4d} files')
    reasons = collections.Counter(re.sub(r"(in |, in )[\w.$-]+:.*$|'[^']*'|%[\w.$-]+|@[\w.$-]+|\d+", '#', r['verdict'])
                                  for r in res.values() if r['verdict'] != 'ok')
    for k, v in reasons.most_common(25): print(f'  {v:4d}  {k}')


if __name__ == '__main__':
    main()
