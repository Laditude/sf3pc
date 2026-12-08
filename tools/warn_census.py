#!/usr/bin/env python3
"""A warnings census of the game C, and an arity check of its IR.

  python -I tools/warn_census.py DIR OUTDIR [--arity LLDIR] [--results results.json] [--source-hash H]

DIR is what `m3/build.py --warn-census DIR` wrote (one <unit>.txt of clang output per unit).
OUTDIR gets: warnings_all.csv (every warning of every unit), warnings_merged.csv (one row per file + line + flag: a
header many units include warns once per unit), by_flag.csv, by_file.csv, flag_by_file_top40.csv, and REPORT.md.

--arity LLDIR reads the front end's IR (OUT/ll/*.ll): every `define` with its parameter count, every direct `call` with
its argument count. A call whose argument count differs from the callee's definition is listed (variadic callees
excepted) in arity_mismatches.csv; a call through an unprototyped type `(...)` with arguments in unprototyped_calls.csv.
Calls by address (through a register) are counted only.
"""
import argparse, collections, csv, json, os, re, sys

WARN = re.compile(r'^(?P<file>.+?):(?P<line>\d+):(?P<col>\d+): warning: (?P<msg>.*?)(?: \[(?P<flag>-W[^\],]+)[^\]]*\])?\s*$')

# the kinds most likely to be real bugs, in the report's order: (title, the flags)
RISKY = [
    ('Implicit function declarations', ['-Wimplicit-function-declaration']),
    ('Integer / pointer conversions', ['-Wint-conversion']),
    ('Incompatible function pointer types', ['-Wincompatible-function-pointer-types']),
    ('Incompatible pointer types', ['-Wincompatible-pointer-types']),
    ('Missing returns', ['-Wreturn-type']),
    ('Uninitialised uses', ['-Wuninitialized', '-Wsometimes-uninitialized', '-Wconditional-uninitialized']),
    ('Array bounds', ['-Warray-bounds']),
    ('Shift overflow', ['-Wshift-count-overflow', '-Wshift-count-negative', '-Wshift-overflow']),
    ('Unsequenced modifications', ['-Wunsequenced']),
]


def norm_file(p):
    p = p.replace('\\', '/')
    for mark in ('/decomp/', '/scenes/', '/data/'):
        i = p.find(mark)
        if i >= 0: return p[i + 1:]
    return os.path.basename(p)


def read_warnings(d):
    rows = []
    for fn in sorted(os.listdir(d)):
        if not fn.endswith('.txt'): continue
        unit = fn[:-4]
        for ln in open(os.path.join(d, fn), encoding='utf-8', errors='replace').read().splitlines():
            m = WARN.match(ln)
            if m: rows.append((unit, norm_file(m['file']), int(m['line']), m['flag'] or '(none)', m['msg']))
    return rows


# ---- the IR -----------------------------------------------------------------------------------------------------

def split_top(s):
    """the top-level comma-separated parts of an argument or parameter list"""
    parts, depth, cur = [], 0, []
    for ch in s:
        if ch in '({[<': depth += 1
        elif ch in ')}]>': depth -= 1
        if ch == ',' and depth == 0: parts.append(''.join(cur)); cur = []
        else: cur.append(ch)
    if ''.join(cur).strip(): parts.append(''.join(cur))
    return [p.strip() for p in parts]


def balanced(s, i):
    """s[i] is '(': the text inside and the index after its ')'"""
    depth = 0
    for j in range(i, len(s)):
        c = s[j]
        if c in '({[<': depth += 1
        elif c in ')}]>':
            depth -= 1
            if depth == 0: return s[i + 1:j], j + 1
    return s[i + 1:], len(s)


DEFINE = re.compile(r'^define\b[^@]*@("[^"]+"|[\w.$]+)\(')
CALL = re.compile(r'\bcall\b')


def ir_scan(lldir):
    defs = collections.defaultdict(dict)          # name -> {unit: (nparams, variadic)}
    calls = []                                    # (unit, caller, callee, nargs, fn_type_is_unproto)
    by_addr = collections.Counter()
    for fn in sorted(os.listdir(lldir)):
        if not fn.endswith('.ll') or fn.endswith('.m3.ll'): continue
        unit = fn[:-3]
        cur = None
        for ln in open(os.path.join(lldir, fn), encoding='utf-8', errors='replace'):
            if ln.startswith('define'):
                m = DEFINE.match(ln)
                if not m: continue
                name = m[1].strip('"')
                inner, _ = balanced(ln, m.end() - 1)
                ps = split_top(inner)
                var = bool(ps) and ps[-1] == '...'
                defs[name][unit] = (len(ps) - (1 if var else 0), var)
                cur = name
                continue
            if ln.startswith('}'): cur = None; continue
            if cur is None or ' call ' not in ln: continue
            i = ln.index(' call ') + 6
            at = ln.find('@', i)
            rest = ln[i:]
            # the callee: the token after the return type (and the optional function type): '@name(' or '%reg('
            m = re.search(r'(?:^|\s)(@("[^"]+"|[\w.$]+)|%[\w.$]+)\(', rest)
            if not m: continue
            unproto = '(...)' in rest[:m.start()]
            callee = m[1]
            inner, _ = balanced(rest, m.end() - 1)
            nargs = len(split_top(inner))
            if callee.startswith('@'): calls.append((unit, cur, callee[1:].strip('"'), nargs, unproto))
            else: by_addr[unit] += 1
    return defs, calls, by_addr


def arity(lldir, out):
    defs, calls, by_addr = ir_scan(lldir)
    mism, unproto, direct, skipped_var, skipped_amb = [], [], 0, 0, 0
    for unit, caller, callee, nargs, up in calls:
        d = defs.get(callee)
        if not d: continue                        # a declaration only (a library or platform function)
        direct += 1
        if unit in d: n, var = d[unit]
        else:
            vals = set(d.values())
            if len(vals) > 1: skipped_amb += 1; continue
            n, var = next(iter(vals))
        if up and nargs > 0: unproto.append((unit, caller, callee, nargs, n))
        if var: skipped_var += 1; continue
        if nargs != n: mism.append((unit, caller, callee, nargs, n))
    # the same call sits in many units (a scene's shared code is compiled per scene) and a call site may repeat: one row per
    # caller + callee + counts, with how many units and calls it stands for
    uniq = {}
    for unit, caller, callee, nargs, n in mism:
        k = (caller, callee, nargs, n)
        if k in uniq: uniq[k][1].add(unit); uniq[k][2] += 1
        else: uniq[k] = [unit, {unit}, 1]
    mism_raw = len(mism)
    mism = [(v[0], k[0], k[1], k[2], k[3], len(v[1]), v[2]) for k, v in sorted(uniq.items())]
    with open(os.path.join(out, 'arity_mismatches.csv'), 'w', newline='', encoding='utf-8') as f:
        w = csv.writer(f); w.writerow(['first_unit', 'caller', 'callee', 'args_in_call', 'params_in_definition', 'units', 'calls'])
        w.writerows(mism)
    with open(os.path.join(out, 'unprototyped_calls.csv'), 'w', newline='', encoding='utf-8') as f:
        w = csv.writer(f); w.writerow(['unit', 'caller', 'callee', 'args_in_call', 'params_in_definition'])
        w.writerows(sorted(unproto))
    return dict(defines=len(defs), direct_calls=len(calls), direct_to_defined=direct, by_address=sum(by_addr.values()),
                variadic_skipped=skipped_var, ambiguous_static_skipped=skipped_amb, mismatches=mism, mismatches_raw=mism_raw, unproto=unproto)


# ---- the report -------------------------------------------------------------------------------------------------

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('dir'); ap.add_argument('outdir')
    ap.add_argument('--arity', metavar='LLDIR')
    ap.add_argument('--results', help="the build's results.json (which units failed the front end)")
    ap.add_argument('--source-hash', default='')
    a = ap.parse_args()
    os.makedirs(a.outdir, exist_ok=True)
    rows = read_warnings(a.dir)
    nunits = len([f for f in os.listdir(a.dir) if f.endswith('.txt')])
    with open(os.path.join(a.outdir, 'warnings_all.csv'), 'w', newline='', encoding='utf-8') as f:
        w = csv.writer(f); w.writerow(['unit', 'file', 'line', 'flag', 'message']); w.writerows(rows)
    merged = {}
    for unit, file, line, flag, msg in rows:
        k = (file, line, flag)
        if k in merged: merged[k][2] += 1
        else: merged[k] = [msg, unit, 1]
    mrows = sorted(((k[0], k[1], k[2], v[0], v[1], v[2]) for k, v in merged.items()), key=lambda r: (r[2], r[0], r[1]))
    with open(os.path.join(a.outdir, 'warnings_merged.csv'), 'w', newline='', encoding='utf-8') as f:
        w = csv.writer(f); w.writerow(['file', 'line', 'flag', 'message', 'first_unit', 'units']); w.writerows(mrows)
    byflag = collections.Counter(r[2] for r in mrows)
    byfile = collections.Counter(r[0] for r in mrows)
    with open(os.path.join(a.outdir, 'by_flag.csv'), 'w', newline='', encoding='utf-8') as f:
        w = csv.writer(f); w.writerow(['flag', 'merged', 'raw'])
        raw = collections.Counter(r[3] for r in rows)
        for k, v in byflag.most_common(): w.writerow([k, v, raw[k]])
    with open(os.path.join(a.outdir, 'by_file.csv'), 'w', newline='', encoding='utf-8') as f:
        w = csv.writer(f); w.writerow(['file', 'merged']); [w.writerow(x) for x in byfile.most_common()]
    top = [k for k, _ in byfile.most_common(40)]
    flags = [k for k, _ in byflag.most_common()]
    cell = collections.Counter((r[0], r[2]) for r in mrows)
    with open(os.path.join(a.outdir, 'flag_by_file_top40.csv'), 'w', newline='', encoding='utf-8') as f:
        w = csv.writer(f); w.writerow(['file'] + flags)
        for fl in top: w.writerow([fl] + [cell[(fl, g)] or '' for g in flags])
    ar = arity(a.arity, a.outdir) if a.arity else None

    L = ['# Warnings census of the game C (as the PC compiles it)', '']
    if a.source_hash: L += [f'Game C: SF3 Decomp `main` at {a.source_hash}.', '']
    L += [f'Front end run with a warning set instead of `-Wno-everything`; the IR written is the same. {nunits} units. '
          f'{len(rows)} warnings, {len(mrows)} after merging duplicates from shared headers (file + line + flag).', '']
    if a.results and os.path.exists(a.results):
        res = json.load(open(a.results, encoding='utf-8'))
        bad = {k: v for k, v in res.items() if v.get('error')}
        L += ['## Front-end failures', '']
        if bad: L += [f'- {k}: {v["error"]}' for k, v in sorted(bad.items())]
        else: L += ['None. Every unit passed the front end.']
        L += ['']
    L += ['## Kinds most likely to be real bugs', '']
    if ar:
        few = [m for m in ar['mismatches'] if m[3] < m[4]]
        L += [f'### Arity mismatches (call and definition disagree): {len(ar["mismatches"])} distinct '
              f'({ar["mismatches_raw"]} calls over all units; {len(few)} pass fewer arguments than the definition has: the sc_whirl class)', '',
              f'{ar["defines"]} functions defined; {ar["direct_calls"]} direct calls, {ar["direct_to_defined"]} to a function '
              f'with a definition; {ar["variadic_skipped"]} to variadic callees (skipped); {ar["ambiguous_static_skipped"]} '
              f'to a name defined differently in several units (skipped); {ar["by_address"]} calls by address (counted only).', '']
        L += [f'- {u} (+{nu - 1} units): `{c}` calls `{e}` with {n} args, definition has {p}'
              for u, c, e, n, p, nu, nc in ar['mismatches'] if n < p] or ['None.']
        L += ['', 'Passing more arguments than the definition has:', '']
        L += [f'- {u} (+{nu - 1} units): `{c}` calls `{e}` with {n} args, definition has {p}'
              for u, c, e, n, p, nu, nc in ar['mismatches'] if n > p] or ['None.']
        L += ['', f'### Calls through an unprototyped type with arguments: {len(ar["unproto"])}', '']
        L += [f'- {u}: `{c}` calls `{e}` with {n} args (definition: {p} params)' for u, c, e, n, p in sorted(ar['unproto'])] or ['None.']
        L += ['']
    used = set()
    for title, fl in RISKY:
        sel = [r for r in mrows if r[2] in fl]
        used.update(fl)
        L += [f'### {title}: {len(sel)}', '']
        L += [f'- {r[0]}:{r[1]} [{r[2]}] {r[3]}' for r in sel] or ['None.']
        L += ['']
    sp = [r for r in mrows if r[2] in ('-Wstrict-prototypes', '-Wdeprecated-non-prototype')]
    used.update(['-Wstrict-prototypes', '-Wdeprecated-non-prototype'])
    L += ['## Noisy kinds (counts, 5 samples each)', '']
    for g in flags:
        if g in used and g not in ('-Wstrict-prototypes', '-Wdeprecated-non-prototype'): continue
        sel = [r for r in mrows if r[2] == g]
        L += [f'### {g}: {len(sel)}', '']
        L += [f'- {r[0]}:{r[1]} {r[3]}' for r in sel[:5]]
        L += ['']
    L += ['## Totals by flag (merged)', '', '| flag | merged | raw |', '|---|---|---|']
    L += [f'| {k} | {v} | {raw[k]} |' for k, v in byflag.most_common()]
    L += ['', 'Files: warnings_all.csv, warnings_merged.csv, by_flag.csv, by_file.csv, flag_by_file_top40.csv, '
          'arity_mismatches.csv, unprototyped_calls.csv.', '']
    open(os.path.join(a.outdir, 'REPORT.md'), 'w', encoding='utf-8', newline='\n').write('\n'.join(L))
    print(f'{len(rows)} warnings, {len(mrows)} merged; arity mismatches: {len(ar["mismatches"]) if ar else "n/a"} distinct')


if __name__ == '__main__':
    main()
