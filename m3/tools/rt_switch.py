"""Runtime switches (P8, docs/ARCHITECTURE.md "Switches as runtime flags"; docs/PC_NATIVE.md section 19): the survey of
every switch site in the game C, and the build's transform of its copy so that the sites follow the PC's runtime
flags (rt_transform.py; the model of switches and derived macros: rt_model.py).

    python -I m3/tools/rt_switch.py survey [--root SF3SYNC_ROOT] [--out FILE.json]
    python -I m3/tools/rt_switch.py transform --units UNITS.json --out DIR [--root SF3SYNC_ROOT]

survey: every switch conditional (its condition names a switch or a derived macro) by where it is (a function's
statements or expressions, a macro definition, file-scope definitions, DATA_AT data, ORIG functions, a structure, a
data initialiser), and the code lines naming a switch or a derived macro. transform: what m3/build.py does (the
transformed copy of decomp/ and of the units' generated sources in DIR; DIR/rt_sites.json lists every site's
disposition: runtime, with how, or compile-time, with why).
"""
import os, re, sys, json, argparse, collections
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import rt_cscan as cs
from rt_model import (Model, switch_defaults, c_files, SKIP_DIRS, NOT_DERIVED, BUILDER_SWITCHES,  # noqa: F401 (m3/build.py uses them)
                      implications, imply_c, imply_values)
import rt_model as rtm


def arm_props(lines):
    """a switch conditional's arm, its code lines (blanked): statement-complete, declarations, case labels"""
    toks = []
    for ln in lines: toks += re.findall(r'[A-Za-z_]\w*|\d\w*|[{}();=,:?\[\]]|\S', ln)
    if not toks: return dict(empty=True, stmt=True, decl=False, case=False, label=False)
    depth = pd = 0
    ok = True
    starts = [0]
    for i, t in enumerate(toks):
        if t == '{': depth += 1
        elif t == '(': pd += 1
        elif t == '}': depth -= 1; ok &= depth >= 0
        elif t == ')': pd -= 1; ok &= pd >= 0
        if depth == 0 and pd == 0 and t in (';', '}'): starts.append(i + 1)
    last = toks[-1]
    stmt = ok and depth == 0 and pd == 0 and last in (';', '}')
    decl = case = label = False
    for s in starts:
        if s >= len(toks): continue
        t = toks[s]
        if t in cs.DECL_START: decl = True
        if s + 1 < len(toks) and toks[s + 1] == ':' and cs.IDENT.fullmatch(t) and t != 'default': label = True
    for i, t in enumerate(toks):
        if t == 'case' or (t == 'default' and i + 1 < len(toks) and toks[i + 1] == ':'): case = True
    return dict(empty=False, stmt=stmt, decl=decl, case=case, label=label)


def default_guard(g):
    """#ifndef M / #define M ... / #endif: a default for a macro the build may pass (-DM); not a switch site"""
    if g.arms[0][0] != 'ifndef' or len(g.arms) != 1: return False
    name = g.arms[0][1].split()[0] if g.arms[0][1].split() else ''
    if name.startswith('OPT_'): return False
    code = ''.join(''.join(t).strip() for t in g.arm_text)
    defs = [d for d in g.directives if d[1] == 'define']
    return not code and len(defs) == 1 and re.split(r'[\s(]', defs[0][2].strip(), 1)[0] == name


def site_kind(model, s, g):
    props = [arm_props(t) for t in g.arm_text]
    dirs = g.directives
    has_define = any(k in ('define', 'undef') for _, k, _ in dirs)
    has_include = any(k == 'include' for _, k, _ in dirs)
    text = '\n'.join(s.raw.split('\n')[g.line:(g.end or g.line) + 1])
    balanced = all(n[0] == 0 and n[1] == 0 and n[2] >= 0 for n in g.arm_nets)
    code = any(''.join(t).strip() for t in g.arm_text)
    if g.arms[0][0] == 'ifndef' and g.arms[0][1].split()[0] in model.optnames: return 'switch definition', balanced
    if g.ctx == 'fn':
        kind = 'function: statements' if balanced and all(p['stmt'] for p in props) else 'function: expression/partial'
        if kind == 'function: statements' and any(p['decl'] for p in props): kind = 'function: declarations'
        if kind == 'function: statements' and any(p['case'] or p['label'] for p in props): kind = 'function: case/labels'
        if has_define and not code: kind = 'function: macro definitions'
    elif g.ctx == 'init': kind = 'data: initialiser contents'
    elif g.ctx == 'type': kind = 'type: structure members'
    elif 'DATA_AT(' in text: kind = 'file: DATA_AT data'
    elif re.search(r'\bORIG(?:_KEPT)?\s*\(', text): kind = 'file: ORIG functions'
    elif any(k == 'error' for _, k, _ in dirs) and not code: kind = 'file: value check (#error)'
    elif has_define and not code: kind = 'file: macro definitions'
    elif has_include and not code: kind = 'file: includes'
    else: kind = 'file: definitions'
    return kind, balanced


def survey(model):
    sites = []
    for f in model.files:
        s = model.scans[f]
        model.cur = f
        rel = os.path.relpath(f, model.dec).replace('\\', '/')
        for g in s.groups:
            if not g.switch or default_guard(g): continue
            kind, balanced = site_kind(model, s, g)
            arith = bool(re.search(r'(==|!=|>=|<=|[<>])', cs.blank(' '.join(a[1] for a in g.arms))))
            sites.append(dict(file=rel, line=g.line + 1, end=(g.end or 0) + 1,
                              cond=' | '.join(f'#{a[0]} {a[1]}'.strip() for a in g.arms),
                              switches=sorted(model.cond_switches(' '.join(a[1] for a in g.arms))), kind=kind,
                              func=g.func, arith=arith, arms=len(g.arms), balanced=balanced, ctx=g.ctx,
                              directives=sum(1 for a in g.arms) + 1))
    # code lines naming a switch or a derived macro (outside conditions): per function / file scope
    uses = []
    for f in model.files:
        s = model.scans[f]
        model.cur = f
        rel = os.path.relpath(f, model.dec).replace('\\', '/')
        fn_at = [(o, c, name) for (name, h, o, c, head) in s.funcs if c is not None]
        for (a, b, raw, txt) in s.lines:
            if cs.DIRECTIVE.match(txt): continue
            ns = model.names_in(txt)
            if not ns: continue
            fn = next((n for (o, c, n) in fn_at if o <= a <= c), None)
            uses.append(dict(file=rel, line=a + 1, func=fn, names=sorted(set(ns))))
    defs = []
    for f in model.files:
        for d in model.defs.get(f, ()):
            if d.name not in model.derived[f]: continue
            defs.append(dict(name=d.name, file=os.path.relpath(f, model.dec).replace('\\', '/'), line=d.line + 1,
                             conditional=bool(d.switch_groups()), function_like=d.params is not None,
                             switches=sorted(model.derived[f][d.name])))
    return dict(switches=model.defaults, derived=sorted({d['name'] for d in defs}), sites=sites, uses=uses,
                derived_defs=defs)


def table(sv):
    c = collections.Counter(s['kind'] for s in sv['sites'])
    lines = [f'{len(sv["switches"])} switches, {len(sv["derived"])} derived macros '
             f'({len(sv["derived_defs"])} definitions, {sum(1 for d in sv["derived_defs"] if d["conditional"])} under a switch)',
             f'{len(sv["sites"])} switch conditionals ({sum(s["directives"] for s in sv["sites"])} directive lines; '
             f'{sum(1 for s in sv["sites"] if s["arith"])} compare a value; '
             f'{sum(1 for s in sv["sites"] if not s["balanced"])} with arms that leave the braces unbalanced):']
    for k, n in sorted(c.items()): lines.append(f'  {n:4d}  {k}')
    fn_uses = [u for u in sv['uses'] if u['func']]
    lines.append(f'{len(sv["uses"])} code lines naming a switch or derived macro ({len(fn_uses)} in '
                 f'{len({(u["file"], u["func"]) for u in fn_uses})} functions)')
    return '\n'.join(lines)


def transform_build(root, units, out, force_variants=(), force_ct=None, fixed=(), log=print, defines=(), gen_dirs=(),
                    strict=False):
    """the build's copy of the game C, transformed (rt_transform.py), in OUT: decomp/ mirrored (every .c and .h; the
    68000 driver's left out) and the units' generated sources (units/src) in OUT/units_src. Returns the path map
    {original: transformed}, the gates and the sites. DEFINES: the -D flags every unit gets besides its own (the generic
    program's, pc_layer.generic_defines). STRICT (m3/build.py): a compile-time macro block no hand entry names stops
    the transform instead of being logged"""
    import rt_transform as rtt, time
    t0 = time.time()
    rtm.GEN_DIRS[:] = [os.path.abspath(d) for d in gen_dirs]          # (--gen-include: what __has_include finds)
    files = c_files(root, skip=set())                       # (the 68000 driver's C too: runtime/audio/drv builds it)
    dec = os.path.normpath(os.path.join(root, 'decomp'))
    gen, inc = [], {}
    for u in units:
        src = u.get('src')
        if not src: continue
        src = os.path.normpath(src)
        if not src.startswith(dec + os.sep) and src not in gen:
            gen.append(src)
            inc[src] = u.get('includes') or []
    model = Model(root, files + gen, inc, fixed)
    log(f'rt_switch: the model of {len(files)} decomp files and {len(gen)} generated sources ({time.time() - t0:.0f} s)')
    # (30 Nov 2026) with the generic program's -D names too: without them a switch condition that also names one
    # (x032's `OPT_SAVE_UNIFIED && BANK_ALL`, the all-in-one's every-scenario Load) folded it to 0 as a name no file
    # defines, or to its #ifndef default (BANK_FILE_*: 0), though every unit is compiled with the PC's value
    cmdline = {m.group(1) for d in [d for u in units for d in u.get('defines') or []] + list(defines)
               for m in [re.match(r'-D(\w+)', d)] if m and not m.group(1).startswith('OPT_')}
    # two passes: the first learns which macros the transform makes always defined (and under what condition), so
    # that a file processed before the header defining one reads defined(M) right
    tr = rtt.Transform(model, force_variants, force_ct, cmdline)
    for f in files + gen: tr.file(f)
    seed = dict(tr.defined_cond)
    tr = rtt.Transform(model, force_variants, force_ct, cmdline)
    tr.defined_cond.update(seed)
    paths, sites = {}, []
    for f in files + gen:
        if f in gen: dst = os.path.join(out, 'units_src', os.path.basename(f))
        else: dst = os.path.join(out, 'decomp', os.path.relpath(f, dec))
        disp = os.path.relpath(f, dec).replace('\\', '/') if f not in gen else 'units/' + os.path.basename(f)
        text, ss = tr.file(f, disp)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        open(dst, 'w', encoding='utf-8', newline='\n').write(text)
        paths[f] = dst
        sites += ss
    tr.check_hand()
    log(f'rt_switch: {len(sites)} switch sites, {len(tr.gates.exprs)} gates ({time.time() - t0:.0f} s)')
    # (optimp, 8 Dec 2026) a switch block of macro definitions the transform could not make follow the flags, and no hand
    # entry keeps compile-time on purpose: its macros stay at the switches' default arm whatever the flags (listed, not
    # silent: the reason says what the merge could not take)
    held = [s for s in sites if s['disposition'] == 'compile-time' and s.get('macros') and not s.get('hand')]
    lines = [f"rt_switch: compile-time macro block (its macros keep the default arm whatever the flags): {s['file']}:{s['line']} "
             f"`{s['cond'][:80]}` ({', '.join(s['macros'][:6])}{' ...' if len(s['macros']) > 6 else ''}): {s['reason'][:160]}"
             for s in held]
    # (rrpc, 9 Dec 2026) the build stops on one: since the sheet's S11 every such block is either made to follow the
    # flags or named in rt_hand.json with its reason, so a new one in a later export is a gap to settle, not a log line
    if strict and lines:
        raise SystemExit('\n'.join(lines) + '\nrt_switch: a switch block the PC cannot follow at run time: make the game C '
                         'mergeable, or name it in m3/tools/rt_hand.json compile_time with the reason (docs/PC_NATIVE.md section 19)')
    for ln in lines: log(ln)
    gates = tr.gates.exprs
    # (memcut, 5 Dec 2026) the model (every file's text and scan, in reference cycles) is not needed past this point: freed
    # now, not at some later collection, so the build's front end and the rest run without it
    del tr, model
    import gc
    gc.collect()
    return paths, gates, sites


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest='cmd', required=True)
    s = sub.add_parser('survey')
    s.add_argument('--root', default=os.environ.get('SF3SYNC_ROOT'))
    s.add_argument('--out')
    t = sub.add_parser('transform')
    t.add_argument('--root', default=os.environ.get('SF3SYNC_ROOT'))
    t.add_argument('--units', help="the build's units.json (none: the decomp's own files only, as the include audit needs)")
    t.add_argument('--includes', action='store_true', help='print the includes inside switch arms and how each is gated')
    t.add_argument('--out', required=True)
    t.add_argument('--hand', default=os.path.join(os.path.dirname(os.path.abspath(__file__)), 'rt_hand.json'))
    c = sub.add_parser('classes')
    c.add_argument('--root', default=os.environ.get('SF3SYNC_ROOT'))
    a = ap.parse_args()
    if a.cmd == 'classes':
        here = os.path.dirname(os.path.abspath(__file__))
        cl = json.load(open(os.path.join(here, 'rt_classes.json'), encoding='utf-8'))['classes']
        fixed = json.load(open(os.path.join(here, 'rt_hand.json'), encoding='utf-8')).get('fixed', {})
        n = collections.Counter()
        for s in sorted(switch_defaults(a.root)):
            k, basis, why = cl.get(s, ['New game', 'not reviewed', 'a new switch is New game until reviewed'])
            n[k] += 1
            print(f'{s:28s} {k:9s} {basis:12s} {why}' + ('  [compile-time on PC]' if s in fixed else ''))
        print(', '.join(f'{k} {v}' for k, v in sorted(n.items())))
        return
    if a.cmd == 'transform':
        import pc_layer
        man = json.load(open(a.units, encoding='utf-8')) if a.units else {'units': []}
        hand = json.load(open(a.hand, encoding='utf-8')) if os.path.exists(a.hand) else {}
        paths, gates, sites = transform_build(a.root, man['units'], a.out, [tuple(x) for x in hand.get('variants', [])],
                                              hand.get('compile_time', []),
                                              sorted(hand.get('fixed', {})), defines=pc_layer.generic_defines(a.root))
        json.dump(dict(gates=gates, sites=sites), open(os.path.join(a.out, 'rt_sites.json'), 'w', encoding='utf-8'), indent=0)
        c = collections.Counter((x['disposition'], x.get('kind')) for x in sites)
        for k, n in sorted(c.items(), key=str): print(f'  {n:5d}  {k}')
        if a.includes:
            for x in sorted((x for x in sites if x.get('kind') == 'include'), key=lambda x: (x['file'], x['line'])):
                print(f"  {x['file']}:{x['line']}  {x['cond']}  ({', '.join(x['switches'])})  {x['reason']}")
        return
    m = Model(a.root)
    sv = survey(m)
    if a.out: json.dump(sv, open(a.out, 'w', encoding='utf-8'), indent=1)
    print(table(sv))


if __name__ == '__main__':
    main()
