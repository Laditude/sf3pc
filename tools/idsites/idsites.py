"""The id-site checker: every site in SF3Sync's decompiled C that stores, reads, writes or uses a game id, per id kind,
so that a widening (a PC-only Extension switch, docs/DECISIONS.md "Wider ids on PC") is mechanical and complete.

    python -I tools/idsites/idsites.py scan   [--root EXPORT] [--out DIR] [--kinds K,..] [--configs orig,on] [--units J]
    python -I tools/idsites/idsites.py recall [--root EXPORT] [--out DIR] [--docs DIR] [--units J]
    python -I tools/idsites/idsites.py kinds

scan: analyses the C twice (switches at their defaults = the Saturn reference build; every OPT_ switch on = the
Extensions' paths), merges the sites and writes per kind DIR/<kind>_sites.csv, DIR/<kind>_storage.csv and
DIR/<kind>_summary.md, plus DIR/data_formats.csv. The outputs quote the decompiled C: they stay out of the repository.

recall: the check of the checker against the two widenings done by hand (OPT_WIDE_MONSTER_IDS, OPT_EXTENDED_SPECIALS):
the sites those switches changed (their accessor macros and their #if blocks in the C), against what the checker
finds in the C with the switches off (the original expressions). DIR/recall.md and DIR/recall_<kind>.csv.

EXPORT is a read-only copy of SF3Sync's tree (decomp/, scenes/); J is the PC build's units.json (module bases; optional:
the bases are built in). See README.md.
"""
import os, re, sys, csv, json, time, argparse, collections

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.setrecursionlimit(20000)
import analyze as A
import kinds as K

REPO = os.path.dirname(os.path.dirname(HERE))
PROJECT = os.path.normpath(os.environ.get('SF3_PROJECT') or os.path.join(REPO, '..'))
WORK = os.path.join(PROJECT, 'Work', 'sf3pc')
DEF_ROOT = os.environ.get('SF3SYNC_EXPORT') or os.path.join(WORK, 'sf3sync_src', '50aff43b')
DEF_OUT = os.path.join(WORK, 'idsites')
DEF_UNITS = os.path.join(WORK, 'check_50aff43b', 'units', 'units.json')

SITE_ORDER = ['write', 'write (immediate)', 'store', 'read', 'cover', 'compare', 'range', 'switch', 'mask', 'cast',
              'arith', 'index', 'pass', 'immediate', 'return', 'text', 'flag', 'macro', 'signature', 'data']
CONF_ORDER = {'high': 3, 'medium': 2, 'low': 1}


def log(*a):
    print(*a, flush=True)


# ------------------------------------------------------------------------------------------------------------ scan
def run_config(root, config, units, rounds, only=None):
    t = time.time()
    prog = A.Program(root, config, units, log=log, only=only)
    log('  [%s] loaded in %.0f s' % (config, time.time() - t))
    t = time.time()
    facts, sites = A.analyse(prog, rounds=rounds, log=log)
    log('  [%s] analysed in %.0f s' % (config, time.time() - t))
    return prog, facts, sites


def macro_sites(prog, facts):
    """Script macros carrying ids: function-like macros (scene.h, the libraries, the scene files) whose body passes one
    of their parameters to an id parameter. Returned as sites at the #define line."""
    out, seen = [], set()
    need = {}
    for ref in prog.refs:
        for i in range(len(ref.func.params)):
            kd = dict(facts.param_need.get((ref.key, i), {}))
            for k in K.seed_kinds(K.FUNCS.get(ref.func.addr), i):
                kd.setdefault(k, ('seed', 'high'))
            if kd:
                need[(ref.func.name, i)] = kd
                if ref.func.addr is not None:
                    need[(ref.func.addr, i)] = kd
    for a, d in K.FUNCS.items():
        for i in d.get('params', {}):
            for k in K.seed_kinds(d, i):
                need.setdefault((a, i), {})[k] = ('seed', 'high')
    def mk(kind, path, line, func, what, conf):
        s = A.Site()
        rel = os.path.relpath(path, prog.root).replace('\\', '/') if os.path.isabs(path) else path
        s.kind, s.file, s.line, s.func = kind, rel, line, func
        s.addr, s.site, s.what, s.conf, s.width, s.loc, s.switch = None, 'signature', what, conf, 1, None, ''
        s.disc, s.module, s.area = A.classify_path(rel)
        out.append(s)

    rets = {}
    for ref in prog.refs:
        kd = dict(facts.ret_kinds.get(ref.key, {}))
        if ref.func.addr in K.FUNCS and K.FUNCS[ref.func.addr].get('ret'):
            kd.setdefault(K.FUNCS[ref.func.addr]['ret'], ('seed', 'high'))
        for dk in K.seed_derived_rets(K.FUNCS.get(ref.func.addr)):
            kd.setdefault(dk, ('seed', 'high'))
        if kd:
            rets[ref.func.name] = kd
            if ref.func.addr is not None:
                rets[ref.func.addr] = kd
    # C functions whose id parameter or result is declared 8 bits wide
    for ref in prog.refs:
        f = ref.func
        for i, (pn, ti) in enumerate(f.params):
            if ti is None or ti.ptr or ti.width != 1:
                continue
            kd = dict(need.get((f.name, i)) or {})
            for kind, (d, c) in facts.param_kinds.get((ref.key, i), {}).items():
                if c != 'low':
                    kd.setdefault(kind, (d, c))
            for kind, (src, conf) in kd.items():
                mk(kind, ref.file.path, f.decl_line or f.line, f.name, 'parameter %d (%s) declared %s: cuts the %s id to '
                   '8 bits' % (i + 1, pn, ti.name or 'u8', kind), 'high' if src == 'seed' else 'medium')
        rt = f.ret
        if rt is not None and not rt.ptr and rt.width == 1 and f.name in rets:
            for kind, (src, conf) in rets[f.name].items():
                mk(kind, ref.file.path, f.decl_line or f.line, f.name, 'returns %s: the %s id cut to 8 bits' % (
                    rt.name or 'u8', kind), 'high' if src == 'seed' else 'medium')
    # aliases (CALLF(addr, ret, (types))) declaring an id argument or result 8 bits wide
    seen_alias = set()
    for fu in prog.files:
        for name, m in fu.macros.items():
            if m.alias is None or (m.file, m.line) in seen_alias or m.file == '<config>':
                continue
            seen_alias.add((m.file, m.line))
            toks = [x.v for x in m.body]
            if not toks or toks[0] != 'CALLF':
                continue
            depth, parts, cur = 0, [], []
            for x in toks[1:]:
                if x == '(':
                    depth += 1
                    if depth == 1:
                        continue
                elif x == ')':
                    depth -= 1
                    if depth == 0:
                        parts.append(cur)
                        break
                elif x == ',' and depth == 1:
                    parts.append(cur)
                    cur = []
                    continue
                cur.append(x)
            if len(parts) < 3:
                continue
            ret_t = ' '.join(parts[1])
            args_t = ' '.join(parts[2]).strip('() ').split(',')
            tgt = [m.alias] + [x[0] for x in sorted(prog.stubs.get(m.alias, ()))]
            for i, at in enumerate(args_t):
                w = A.C.parse_type(A.C.tokenize(at, 0), prog.typedefs)
                if w is None or w.ptr or w.width != 1:
                    continue
                for tg in tgt:
                    kd = need.get((tg, i))
                    if kd:
                        for kind, (src, conf) in kd.items():
                            mk(kind, m.file, m.line, '#define ' + name, 'alias %s declares argument %d as %s: cuts the %s '
                               'id to 8 bits' % (name, i + 1, at.strip(), kind), 'high' if src == 'seed' else 'medium')
                        break
            rw = A.C.parse_type(A.C.tokenize(ret_t, 0), prog.typedefs)
            if rw is not None and not rw.ptr and rw.width == 1:
                for tg in tgt:
                    if tg in rets:
                        for kind, (src, conf) in rets[tg].items():
                            mk(kind, m.file, m.line, '#define ' + name, 'alias %s declares its result %s: the %s id cut '
                               'to 8 bits' % (name, ret_t, kind), 'high' if src == 'seed' else 'medium')
                        break
    for fu in prog.files:
        for name, m in fu.macros.items():
            if m.params is None or not m.params or (m.file, m.line) in seen or m.file == '<config>':
                continue
            seen.add((m.file, m.line))
            body = m.body
            for k in range(len(body) - 1):
                t = body[k]
                if t.k != 'id' or body[k + 1].v != '(':
                    continue
                callee = t.v
                tgt = [callee]
                mm = fu.macros.get(callee)
                if mm is not None and mm.alias is not None:
                    tgt = [mm.alias] + [x[0] for x in sorted(prog.stubs.get(mm.alias, ()))]
                # the arguments
                args, cur, d, j = [], [], 0, k + 1
                while j < len(body):
                    v = body[j].v
                    if v == '(':
                        d += 1
                        if d == 1:
                            j += 1
                            continue
                    elif v == ')':
                        d -= 1
                        if d == 0:
                            args.append(cur)
                            break
                    elif v == ',' and d == 1:
                        args.append(cur)
                        cur = []
                        j += 1
                        continue
                    cur.append(body[j])
                    j += 1
                for i, arg in enumerate(args):
                    names = {x.v for x in arg if x.k == 'id'}
                    for tg in tgt:
                        kd = need.get((tg, i))
                        if not kd:
                            continue
                        for p in m.params:
                            if p in names:
                                rel = os.path.relpath(m.file, prog.root).replace('\\', '/') if os.path.isabs(m.file) else m.file
                                for kind, (src, conf) in kd.items():
                                    s = A.Site()
                                    s.kind, s.file, s.line, s.func = kind, rel, m.line, '#define ' + name
                                    s.addr, s.site = None, 'macro'
                                    s.what = 'macro %s(%s): its %s reaches %s argument %d (%s)' % (
                                        name, ', '.join(m.params), p, prog.names.get(tg, tg) if isinstance(tg, int) else tg,
                                        i + 1, kind)
                                    s.conf, s.width, s.loc, s.switch = ('high' if src == 'seed' else 'medium'), None, None, ''
                                    d2, mod, area = A.classify_path(rel)
                                    s.module, s.disc, s.area = mod, d2, area
                                    out.append(s)
                        break
    return out


def merge_sites(runs):
    """One row per (kind, file, line): the site kinds, texts, best confidence and the configurations it was seen in."""
    rows = {}
    for config, prog, facts, sites in runs:
        byrel = {fu.rel: fu for fu in prog.files}
        for s in sites:
            k = (s.kind, s.file, s.line)
            r = rows.get(k)
            if r is None:
                r = rows[k] = dict(kind=s.kind, file=s.file, line=s.line, function=s.func, addr=s.addr, sites=set(),
                                   what=[], conf=s.conf, width=set(), loc=set(), disc=s.disc, module=s.module,
                                   area=s.area, switch=set(), configs=set(), fu=byrel.get(s.file), prog=prog)
            r['sites'].add(s.site)
            if s.what not in r['what']:
                r['what'].append(s.what)
            if CONF_ORDER[s.conf] > CONF_ORDER[r['conf']]:
                r['conf'] = s.conf
            if s.width:
                r['width'].add(s.width)
            if s.loc:
                r['loc'].add(loc_text(s.loc))
            if s.switch:
                r['switch'].add(s.switch)
            r['configs'].add(config)
    return rows


def loc_text(loc):
    if loc[0] == 'field':
        reg = loc[1]
        return '%s +0x%X' % (reg if isinstance(reg, str) else reg[0], loc[2])
    if loc[0] in ('abs', 'absidx'):
        return '0x%08X' % loc[1]
    if loc[0] == 'glob':
        return 'global %s (%s)' % (loc[2], loc[1])
    if loc[0] == 'CTAB':
        return 'C table %s (%s)' % (loc[2], loc[1])
    if loc[0] == 'hold':
        return K.HOLDING[loc[1]][6]
    if loc[0] == 'tbl':
        return K.INDEXED[loc[1]][4]
    return str(loc)


def site_kind_text(sites):
    return ', '.join(sorted(sites, key=lambda x: SITE_ORDER.index(x) if x in SITE_ORDER else 99))


def write_sites_csv(path, rows):
    cols = ['file', 'line', 'function', 'saturn_address', 'site_kind', 'what', 'confidence', 'width', 'location', 'disc',
            'module', 'area', 'switch', 'configs', 'code']
    with open(path, 'w', newline='', encoding='utf-8') as f:
        w = csv.writer(f)
        w.writerow(cols)
        for r in sorted(rows, key=lambda r: (r['file'], r['line'])):
            code = r['prog'].source_line(r['fu'], r['line'])[:200] if r['fu'] is not None else ''
            w.writerow([r['file'], r['line'], r['function'], ('0x%08X' % r['addr']) if r['addr'] else '',
                        site_kind_text(r['sites']), ' | '.join(r['what'])[:600], r['conf'],
                        '/'.join(str(x) for x in sorted(r['width'])), '; '.join(sorted(r['loc'])), r['disc'],
                        r['module'], r['area'], '; '.join(sorted(r['switch'])), '+'.join(sorted(r['configs'])), code])


def storage_rows(kind, runs, rows):
    """The storage map: every location that holds the kind (docs' seeds, learnt in the code), with its site counts."""
    out = {}
    for config, prog, facts, sites in runs:
        for loc, d in facts.storage.items():
            if kind not in d:
                continue
            desc, conf, src, site, width = d[kind]
            key = loc_text(loc)
            e = out.get(key)
            if e is None:
                out[key] = dict(location=key, what=desc, confidence=conf, source=src, first_site=site,
                                width=width or '', configs={config})
            else:
                e['configs'].add(config)
    # the tables the docs give (indexed by the id / holding the id)
    for (b, ent, count, k, what, mod, src) in K.INDEXED:
        if k == kind:
            out.setdefault(what + ' 0x%08X' % b, dict(location='0x%08X' % b, what='%s %s (%d x %d B), indexed by the id' % (
                mod, what, count, ent), confidence='high', source='doc: ' + src, first_site='', width=ent, configs=set()))
    for (b, ent, count, foff, fw, k, what, mod, src) in K.HOLDING:
        if k == kind:
            out.setdefault(what, dict(location='0x%08X' % b, what='%s %s (%d x %d B; the id at +%d, %d B)' % (
                mod, what, count, ent, foff, fw), confidence='high', source='doc: ' + src, first_site='', width=fw,
                configs=set()))
    # the tables keyed by, or holding, a derived key
    for (b, ent, count, k, what, mod, src) in K.DERIVED_TABLES:
        if k == kind:
            out.setdefault(what + ' 0x%08X' % b, dict(location='0x%08X' % b, what='%s %s (%d x %d B), keyed by or holding '
                                                       'the key' % (mod, what, count, ent), confidence='high',
                                                       source='doc: ' + src, first_site='', width=ent, configs=set()))
    # counts of reads and writes per location
    cnt = collections.Counter()
    for r in rows:
        for l in r['loc']:
            cnt[(l, 'w' if any(s.startswith('write') or s == 'store' for s in r['sites']) else 'r')] += 1
    res = []
    for key, e in out.items():
        e['reads'] = cnt[(e['location'], 'r')] + cnt[(key, 'r')]
        e['writes'] = cnt[(e['location'], 'w')] + cnt[(key, 'w')]
        res.append(e)
    res.sort(key=lambda e: (e['source'].startswith('code'), e['location']))
    return res


def write_storage_csv(path, srows):
    cols = ['location', 'what', 'confidence', 'source', 'first_site', 'width', 'reads', 'writes', 'configs']
    with open(path, 'w', newline='', encoding='utf-8') as f:
        w = csv.writer(f)
        w.writerow(cols)
        for e in srows:
            w.writerow([e['location'], e['what'][:300], e['confidence'], e['source'], e['first_site'], e['width'],
                        e['reads'], e['writes'], '+'.join(sorted(e['configs']))])


def c_tables(kind, runs):
    """C data tables of the decomp found holding or indexed by the kind (their file and line: the disc data they are)."""
    out = []
    for config, prog, facts, sites in runs:
        for key, d in facts.ctab_kinds.items():
            if kind in d:
                out.append((key[1], key[2], d[kind][0]))
    return sorted(set(out))


def module_offset(addr):
    for mod, (b, s) in K.MODULE_BASES.items():
        if b <= addr < b + s:
            return '%s.BIN +0x%X' % (mod, addr - b)
    return ''


def write_data_formats(path, runs, kinds):
    cols = ['kind', 'file', 'place', 'width', 'what', 'source']
    with open(path, 'w', newline='', encoding='utf-8') as f:
        w = csv.writer(f)
        w.writerow(cols)
        for row in K.DATA_FORMATS:
            if row[0] in kinds:
                w.writerow(row)
        seen = set()
        for kind in kinds:
            for file, name, what in c_tables(kind, runs):
                w.writerow([kind, file, 'C table %s' % name, '', what, 'code (the decomp holds it as C data)'])
            for config, prog, facts, sites in runs:
                for loc, d in facts.storage.items():
                    if kind in d and loc[0] in ('abs', 'absidx') and d[kind][2] == 'code':
                        mo = module_offset(loc[1])
                        if mo and (kind, loc[1]) not in seen:
                            seen.add((kind, loc[1]))
                            w.writerow([kind, mo.split(' ')[0], '0x%08X (%s)' % (loc[1], mo), d[kind][4] or '',
                                        d[kind][0][:200], 'code (found: %s)' % d[kind][3]])


def derived_links(kind, rows, rows_all):
    """For a derived key: the id kinds it derives from, and how many of its site lines are also sites of each."""
    d = K.DERIVED[kind]
    mine = {(r['file'], r['line']) for r in rows}
    out = []
    for src in d['frm']:
        have = {(r['file'], r['line']) for r in rows_all.values() if r['kind'] == src} if rows_all else set()
        out.append((src, len(mine & have), len(have)))
    return d, out


def summary_md(kind, rows, srows, runs, path, rows_all=None):
    by_mod = collections.Counter()
    by_area = collections.Counter()
    by_site = collections.Counter()
    by_conf = collections.Counter()
    mods = collections.defaultdict(collections.Counter)
    for r in rows:
        by_area[r['area']] += 1
        by_conf[r['conf']] += 1
        m = r['module'] if r['area'] in ('engine', 'effect', 'header', 'sdk') else '%s %s' % (r['disc'], r['area'])
        by_mod[m] += 1
        for s in r['sites']:
            by_site[s] += 1
            mods[m][s] += 1
    L = []
    L.append('# %s: id sites' % kind)
    L.append('')
    L.append('%s. Generated by tools/idsites/idsites.py from the export at `%s` (configs: %s). **Not for the repository:** '
             'the CSV quotes the decompiled C.' % (K.KIND_TEXT[kind], runs[0][1].root, ', '.join(r[0] for r in runs)))
    L.append('')
    L.append('**%d sites** (lines) in %d functions; confidence: %s.' % (
        len(rows), len({(r['file'], r['function']) for r in rows}),
        ', '.join('%s %d' % (c, by_conf[c]) for c in ('high', 'medium', 'low'))))
    L.append('')
    if kind in K.DERIVED:
        d, links = derived_links(kind, rows, rows_all)
        L.append('## Derived key')
        L.append('')
        L.append('Not an id: computed from, or indexed by, **%s** (%s). It widens or is remapped when that id widens.' % (
            ', '.join('`%s`' % k for k in d['frm']), ', '.join('[%s_summary.md](%s_summary.md)' % (k, k) for k in d['frm'])))
        L.append('')
        L.append('- How it is made: %s.' % d['how'])
        L.append('- What it limits: %s.' % d['limits'])
        L.append('- Source: %s.' % d['source'])
        for src, both, total in links:
            L.append('- Linked to `%s`: %d of the %d site lines of this key are also `%s` sites (of %d); the others are uses of '
                     'the derived value alone.' % (src, both, len(rows), src, total))
        L.append('')
    L.append('## Counts by module and site kind')
    L.append('')
    sk = [s for s in SITE_ORDER if by_site[s]]
    L.append('| Module | Lines | ' + ' | '.join(sk) + ' |')
    L.append('|---|---|' + '---|' * len(sk))
    for m, n in sorted(by_mod.items(), key=lambda x: (-x[1], x[0])):
        L.append('| %s | %d | ' % (m, n) + ' | '.join(str(mods[m][s] or '') for s in sk) + ' |')
    L.append('| **all** | **%d** | ' % len(rows) + ' | '.join('**%d**' % by_site[s] for s in sk) + ' |')
    L.append('')
    L.append('By area: ' + ', '.join('%s %d' % (a, n) for a, n in by_area.most_common()) + '.')
    L.append('')
    L.append('## Storage map')
    L.append('')
    L.append('Where the id is held. Source "doc" = seeded from SF3Sync\'s docs (named); "code" = found by the checker '
             '(an id written there, or a value from there reaching an id use, or compared with an id: to confirm). '
             'Reads / writes = site lines touching it.')
    L.append('')
    L.append('| Location | What | Width | Source | Confidence | Reads | Writes |')
    L.append('|---|---|---|---|---|---|---|')
    for e in srows:
        L.append('| %s | %s | %s | %s | %s | %d | %d |' % (e['location'], e['what'].replace('|', '/')[:160], e['width'],
                                                         e['source'][:70].replace('|', '/'), e['confidence'], e['reads'],
                                                         e['writes']))
    L.append('')
    L.append('## Text')
    L.append('')
    for base, what in sorted(K.TEXT_BASES.get(kind, {}).items()):
        L.append('- message 0x%X + id: %s' % (base, what))
    for code, what in K.TEXT_CODES.get(kind, []):
        L.append('- text code %s: %s' % (code, what))
    tx = sum(1 for r in rows if 'text' in r['sites'])
    L.append('- %d site lines turn the id into text (message bases, message arguments).' % tx)
    L.append('')
    L.append('## Disc data formats')
    L.append('')
    for row in K.DATA_FORMATS:
        if row[0] == kind:
            L.append('- %s: %s (%s) %s [%s]' % (row[1], row[2], row[3], row[4], row[5]))
    for file, name, what in c_tables(kind, runs):
        L.append('- C table `%s` in %s: %s' % (name, file, what))
    L.append('')
    L.append('## Riskiest spots')
    L.append('')
    risky = collections.Counter()
    for r in rows:
        for s in r['sites']:
            if s in ('mask', 'cast', 'cover'):
                risky[s] += 1
        if any('a byte' in w for w in r['what']):
            risky['stored to a byte'] += 1
        if any('packed meaning' in w or 'the same byte' in w or 'monster type (characters' in w or
               'class (units 0x80' in w for w in r['what']):
            risky['shared or packed meaning'] += 1
    L.append(', '.join('%s %d' % (k, v) for k, v in risky.most_common()) + '.')
    L.append('')
    masks = collections.Counter()
    for r in rows:
        if 'mask' in r['sites']:
            for w in r['what']:
                m = re.search(r'& (0x[0-9A-F]+|\d+)', w)
                if m:
                    masks[m.group(1)] += 1
    if masks:
        L.append('Masks applied to the id: ' + ', '.join('`& %s` %d' % (k, v) for k, v in masks.most_common(12)) + '.')
        L.append('')
    L.append('## Open questions')
    L.append('')
    low = sum(1 for r in rows if r['conf'] == 'low')
    learnt = [e for e in srows if e['source'] == 'code']
    L.append('- %d low-confidence lines (a pointer not traced to a record, storage learnt from a comparison): read '
             'them before changing anything.' % low)
    L.append('- %d storage locations found in the code (not in the docs): confirm each (the storage map, source '
             '"code").' % len(learnt))
    oc = sum(1 for r in rows if r['configs'] == {'on'})
    L.append('- %d lines only in the switch-on configuration (Extension code paths: `#if OPT_...` blocks).' % oc)
    L.append('')
    open(path, 'w', encoding='utf-8', newline='\n').write('\n'.join(L))


def expand_kinds(text):
    """--kinds: a comma list; `derived` stands for the derived keys."""
    out = []
    for k in text.split(','):
        out.extend(K.DERIVED_KINDS if k == 'derived' else [k])
    return out


def write_derived_summary(path, kinds, rows, runs):
    """One page for the derived keys scanned: each with the id kind it derives from, and its site counts."""
    L = ['# Derived keys: values computed from, or indexed by, an id', '',
         'Generated by tools/idsites/idsites.py from the export at `%s`. **Not for the repository** (the CSVs quote the '
         'decompiled C).' % runs[0][1].root, '',
         'A derived key is not an id itself; it must widen or be remapped when the id it derives from widens '
         '(docs/DECISIONS.md "Wider ids on PC"). Each has its own `<key>_sites.csv`, `<key>_storage.csv` and '
         '`<key>_summary.md`; the link to its source kind is in the first column.', '']
    L.append('| Derived key | Derives from | Site lines | Functions | high / medium / low | Also sites of the source kind |')
    L.append('|---|---|---|---|---|---|')
    for kind in kinds:
        if kind not in K.DERIVED:
            continue
        kr = [r for r in rows.values() if r['kind'] == kind]
        d, links = derived_links(kind, kr, rows)
        cf = collections.Counter(r['conf'] for r in kr)
        L.append('| [%s](%s_summary.md) | %s | %d | %d | %d / %d / %d | %s |' % (
            kind, kind, ', '.join('[%s](%s_summary.md)' % (k, k) for k in d['frm']), len(kr),
            len({(r['file'], r['function']) for r in kr}), cf['high'], cf['medium'], cf['low'],
            ', '.join('%s %d' % (src, both) for src, both, total in links)))
    L.append('')
    for kind in kinds:
        if kind in K.DERIVED:
            d = K.DERIVED[kind]
            L.append('## %s' % kind)
            L.append('')
            L.append('- Derives from: %s.' % ', '.join(d['frm']))
            L.append('- How: %s.' % d['how'])
            L.append('- Limit when the source widens: %s.' % d['limits'])
            L.append('- Source: %s.' % d['source'])
            L.append('')
    open(path, 'w', encoding='utf-8', newline='\n').write('\n'.join(L))


def cmd_scan(a):
    kinds = expand_kinds(a.kinds) if a.kinds else list(K.KINDS)
    configs = a.configs.split(',')
    os.makedirs(a.out, exist_ok=True)
    runs = []
    for c in configs:
        prog, facts, sites = run_config(a.root, c, a.units, a.rounds, only=a.only.split(',') if a.only else None)
        sites = sites + macro_sites(prog, facts)
        runs.append((c, prog, facts, sites))
    rows = merge_sites(runs)
    stats = {}
    for kind in kinds:
        kr = [r for r in rows.values() if r['kind'] == kind]
        write_sites_csv(os.path.join(a.out, '%s_sites.csv' % kind), kr)
        srows = storage_rows(kind, runs, kr)
        write_storage_csv(os.path.join(a.out, '%s_storage.csv' % kind), srows)
        summary_md(kind, kr, srows, runs, os.path.join(a.out, '%s_summary.md' % kind), rows)
        stats[kind] = dict(lines=len(kr), functions=len({(r['file'], r['function']) for r in kr}),
                           by_conf=collections.Counter(r['conf'] for r in kr),
                           by_area=collections.Counter(r['area'] for r in kr),
                           storage_doc=sum(1 for e in srows if e['source'].startswith('doc')),
                           storage_code=sum(1 for e in srows if e['source'] == 'code'))
        log('%-10s %6d lines in %5d functions (%s); storage %d doc + %d found' % (
            kind, stats[kind]['lines'], stats[kind]['functions'],
            ', '.join('%s %d' % kv for kv in sorted(stats[kind]['by_conf'].items())), stats[kind]['storage_doc'],
            stats[kind]['storage_code']))
    if any(k in K.DERIVED for k in kinds):
        write_derived_summary(os.path.join(a.out, 'derived_summary.md'), kinds, rows, runs)
    write_data_formats(os.path.join(a.out, 'data_formats.csv'), runs, kinds)
    json.dump(dict(root=a.root, configs=configs, stats=stats), open(os.path.join(a.out, 'scan.json'), 'w'), indent=1)
    return runs, rows


# ------------------------------------------------------------------------------------------------------------ recall
EXT = {
    'monsters': dict(switches=('OPT_WIDE_MONSTER_IDS',), header='registry_monsters.h',
                     sites_csv='wide_monster_ids_sites.csv', manual_csv='wide_monster_ids_manual.csv'),
    'specials': dict(switches=('OPT_EXTENDED_SPECIALS', 'OPT_SPECIALS_CART'), header='registry_specials.h',
                     sites_csv='extended_specials_sites.csv', manual_csv='extended_specials_manual.csv'),
    # wide shop ids (phase 6): the sidecar's accessors are x023.c's WIDE_SEL(SHOPS, ...) lines and its three PC-only helpers
    # (x023_wide_town / _row / _list, inside #ifdef PLATFORM_PC); the helpers are read with PLATFORM_PC defined (a recall-only
    # definition: the scan itself never defines it), the switch off
    'shops': dict(switches=('OPT_WIDE_SHOPS',), header='wide_ids.h', sites_csv='', manual_csv='',
                  defines={'PLATFORM_PC': 1}),
    # wide spell ids (phase 7, X007 added by phase 9) and wide classes (phase 9): the header's accessor macros (SPELL_UGET*, SPELL_UPUT,
    # SPELL_XGET/XPUT, SPELL_ITEM, SPELL_ICON_OFS; CLS_REC/PUT/NAME, the tier tests, CLS_PROMO1, CLS_ROW_*, CLS_START, CLS_TRY/UNDO), the
    # WIDE_SEL(KIND, ...) lines, and `extra` (the typed locals spell_t / class_t that are not plain declarations, the pc_* helper calls).
    # The configuration is the generic one (switch off, PLATFORM_PC not defined: the accessors read as the original expressions).
    'spells': dict(switches=('OPT_WIDE_SPELLS',), header='wide_spells.h', sites_csv='', manual_csv='',
                   extra=r'\bspell_t\b|\bpc_spell_\w+\s*\(|\bWIDE_SEL\s*\(\s*SPELLS\b'),
    'classes': dict(switches=('OPT_WIDE_CLASSES',), header='wide_classes.h', sites_csv='', manual_csv='',
                    extra=r'\bclass_t\b|\bpc_cls_\w+\s*\(|\bWIDE_SEL\s*\(\s*CLASSES\b'),
}
LAYOUT_RE = re.compile(r'^\s*(HELPER\(|ORIG\(|__attribute__|#|\{|\}|$|(const\s+)?(static\s+)?(u8|s8|u16|s16|u32|s32|int|'
                       r'char|short|byte|word|dword|uint)\s*\**\s*\w+(\[[^\]]*\])?\s*(,\s*\**\s*\w+(\[[^\]]*\])?\s*)*;)')

# a declaration of a typed local (spell_t / class_t: with or without an initialiser) or a function header taking one: not a site
DECL_RE = re.compile(r'^\s*(?:(?:static|inline|const)\s+|__attribute__\(\(\w+\)\)\s*)*(?:spell_t|class_t)|'
                     r'^[^;={]*\)\s*$')


def header_macros(root, header):
    t = open(os.path.join(root, 'decomp', 'include', header), encoding='utf-8', errors='replace').read()
    names = set(re.findall(r'^\s*#\s*define\s+([A-Z][A-Z0-9_]+)', t, re.M))
    return {n for n in names if not n.endswith('_H')}


def ground_truth(root, kind, prog):
    """The sites the switch changed, from the C: [(file, change, first line, last line, function, lines, note)].
    prog: the recall configuration's program (which lines are compiled, the functions, the macros' expansions)."""
    ext = EXT[kind]
    if kind == 'shops':
        return ground_truth_shops(root, prog)
    names = header_macros(root, ext['header'])
    # the accessors' expansions in this configuration: an accessor whose expansion does not use its arguments has no
    # original expression (MON_NAME_IS(msg) is 0 with the switch off): its lines are additions
    mtab = {}
    for fu in prog.files:
        for n in names:
            if n in fu.macros and n not in mtab:
                mtab[n] = fu.macros[n]
    expr_macros, const_macros = set(), set()
    for n, m in mtab.items():
        if m.params is None:
            continue
        used = any(t.k == 'id' and t.v in m.params for t in m.body)
        (expr_macros if used else const_macros).add(n)
    mac_re = re.compile(r'\b(' + '|'.join(sorted(expr_macros, key=len, reverse=True)) + r')\s*\(') if expr_macros else None
    cmac_re = re.compile(r'\b(' + '|'.join(sorted(const_macros, key=len, reverse=True)) + r')\s*\(') if const_macros else None
    sw_re = re.compile(r'\b(' + '|'.join(ext['switches']) + r')\b')
    extra_re = re.compile(ext['extra']) if ext.get('extra') else None
    byrel = {fu.rel: fu for fu in prog.files}
    gt = []
    for p in A.source_files(root):
        if not p.endswith('.c'):
            continue
        rel = os.path.relpath(p, root).replace('\\', '/')
        fu = byrel.get(rel)
        raw = open(p, encoding='utf-8', errors='replace').read()
        if (not sw_re.search(raw) and not (mac_re and mac_re.search(raw)) and not (cmac_re and cmac_re.search(raw))
                and not (extra_re and extra_re.search(raw))):
            continue
        text = A.C.strip_comments(raw).split('\n')
        active = fu.active if fu is not None else set()
        stack = []
        for i, s in enumerate(text, 1):
            st = s.strip()
            m = re.match(r'#\s*(if|ifdef|ifndef|elif|else|endif)\b(.*)', st)
            if m:
                d, cond = m.group(1), m.group(2)
                if d in ('if', 'ifdef', 'ifndef'):
                    sw = bool(sw_re.search(cond))
                    neg = sw and (d == 'ifndef' or re.match(r'\s*!\s*\(?\s*' + sw_re.pattern, cond) is not None)
                    stack.append(dict(sw=sw, part=('off' if neg else 'on') if sw else 'other', start=i, lines=[],
                                      add=True))
                elif d in ('else', 'elif') and stack:
                    top = stack[-1]
                    if top['sw']:
                        if top['part'] == 'on':
                            top['add'] = False
                        top['part'] = 'off' if top['part'] == 'on' else 'on'
                elif d == 'endif' and stack:
                    top = stack.pop()
                    if top['sw']:
                        fn = func_of(fu, top['start'])
                        if top['lines']:
                            live = [l for l in top['lines'] if l in active]
                            gt.append((rel, 'replaced branch', top['lines'][0], top['lines'][-1], fn, live,
                                       '' if live else 'not compiled in this configuration'))
                        elif top['add'] and fn:
                            gt.append((rel, 'addition', top['start'], i, fn, [], ''))
                continue
            in_on = any(x['sw'] and x['part'] == 'on' for x in stack)
            in_off = [x for x in stack if x['sw'] and x['part'] == 'off']
            if in_off and not in_on:
                if not LAYOUT_RE.match(s):
                    in_off[-1]['lines'].append(i)
                continue
            if in_on or st.startswith('#'):
                continue
            fn = func_of(fu, i)
            note = '' if i in active else 'not compiled in this configuration'
            if mac_re and mac_re.search(s):
                gt.append((rel, 'accessor', i, i, fn, [i] if not note else [], note))
            elif extra_re and extra_re.search(s) and fn and not LAYOUT_RE.match(s) and not DECL_RE.match(s):
                # a typed local (spell_t / class_t) that is not a plain declaration, a pc_* helper call, a WIDE_SEL line
                gt.append((rel, 'accessor', i, i, fn, [i] if not note else [], note))
            elif (cmac_re and cmac_re.search(s)) or sw_re.search(s):
                if fn:
                    gt.append((rel, 'addition', i, i, fn, [], note))
    return gt


def ground_truth_shops(root, prog):
    """Wide shops: every line with WIDE_SEL(SHOPS, ...) is an accessor (the original expression is what the checker sees with
    the switch off), and each x023_wide_* helper is an addition (function level: found when the checker reports shops anywhere
    in it)."""
    gt = []
    for fu in prog.files:
        if not fu.rel.endswith('/x023.c'):
            continue
        raw = open(fu.path, encoding='utf-8', errors='replace').read()
        text = A.C.strip_comments(raw).split(chr(10))
        for i, s in enumerate(text, 1):
            if re.search(r'\bWIDE_SEL\s*\(\s*SHOPS\b', s):
                note = '' if i in fu.active else 'not compiled in this configuration'
                gt.append((fu.rel, 'accessor', i, i, func_of(fu, i), [i] if not note else [], note))
        for f in fu.funcs:
            if f.name.startswith('x023_wide_'):
                gt.append((fu.rel, 'addition', f.decl_line or f.line, f.end or f.line, f.name, [], ''))
    return gt


def leftover_report(a, kind, sites, acc, gt, L):
    """The other direction (kinds with accessors in a header: spells, classes): the checker's sites of the kind that are NOT on
    a converted line (an accessor, a typed local, a switch block, one line either side), by module: what the C left narrow.
    leftover_<kind>.csv has them; the per-module counts go into recall.md (WIDE_IDS.md's "stays narrow" columns are the
    expected content)."""
    if kind not in ('spells', 'classes'):
        return
    conv = collections.defaultdict(set)
    for (rel, how, l0, l1, fn, lines, note) in gt:
        for l in range(l0, l1 + 1):
            conv[rel].add(l)
    per = collections.defaultdict(lambda: [0, 0, set()])
    rows = []
    for s in sites:
        if s.kind not in acc:
            continue
        on = any((s.line + d) in conv.get(s.file, ()) for d in (-1, 0, 1))
        per[s.file][0 if on else 1] += 1
        if not on:
            per[s.file][2].add(s.func)
            rows.append((s.file, s.line, s.func, s.conf, s.what))
    with open(os.path.join(a.out, 'leftover_%s.csv' % kind), 'w', newline='', encoding='utf-8') as f:
        w = csv.writer(f)
        w.writerow(['file', 'line', 'function', 'conf', 'what'])
        for r in sorted(set(rows)):
            w.writerow(r)
    L.append('')
    L.append('Sites the checker reports for %s, by file: on a converted line / left narrow (the CSV `leftover_%s.csv` lists the '
             'left ones; their functions):' % (kind, kind))
    L.append('')
    for fl in sorted(per):
        on, off, fns = per[fl]
        L.append('- %s: %d converted, %d left narrow%s' % (fl, on, off, (' (%d functions)' % len(fns)) if off else ''))


def func_of(fu, line):
    if fu is None:
        return None
    for f in fu.funcs:
        if (f.decl_line or f.line) <= line <= (f.end or f.line):
            return f.name
    return None


def cmd_recall(a):
    os.makedirs(a.out, exist_ok=True)
    L = ['# Recall: the checker against the widenings done by hand', '',
         'For each Extension the checker ran on the C with that Extension\'s switches off and every other `OPT_` switch '
         'on (so the code of the other switches is read, and the Extension\'s accessors expand to the original '
         'expressions while its `#if` blocks fall back to the original code). The ground truth is what the switch '
         'changed in the C: (1) every line using one of its accessor macros whose switch-off expansion is an '
         'expression of its arguments (registry header), (2) every `#else` / `#if !OPT_` branch: the original code '
         'the switch replaced, found when a site is reported on any of its lines, (3) the pure additions (`#if OPT_` '
         'without an else, runtime `if (OPT_...)` lines, accessors that are a constant with the switch off) inside a '
         'function, found when the checker reports the kind anywhere in that function. A line counts as found when '
         'the checker reports the kind on it or one line either side (a statement over two lines). Lines that are '
         'only declarations, attributes or braces are not sites.', '']
    summary = {}
    for kind in a.kinds.split(',') if a.kinds else ('monsters', 'specials', 'shops', 'spells', 'classes'):
        over = {s: 0 for s in EXT[kind]['switches']}
        over.update(EXT[kind].get('defines', {}))
        prog = A.Program(a.root, 'on', a.units, log=log, overrides=over)
        facts, sites = A.analyse(prog, rounds=a.rounds, log=log)
        acc = {'monsters': ('monsters', 'classes'), 'specials': ('specials',), 'shops': ('shops',),
               'spells': ('spells',), 'classes': ('classes',)}[kind]
        have = collections.defaultdict(set)
        have_fn = collections.defaultdict(set)
        for s in sites:
            if s.kind in acc:
                have[s.file].add(s.line)
                have_fn[s.file].add(s.func)
        gt = ground_truth(a.root, kind, prog)
        res = []
        for (rel, how, l0, l1, fn, lines, note) in gt:
            if note:
                found = None
            elif how == 'addition':
                found = fn in have_fn.get(rel, set())
            else:
                hv = have.get(rel, set())
                found = any(l in hv or (l - 1) in hv or (l + 1) in hv for l in lines)
            res.append((rel, how, l0, l1, fn, found, note))
        raw_cache = {}
        with open(os.path.join(a.out, 'recall_%s.csv' % kind), 'w', newline='', encoding='utf-8') as f:
            w = csv.writer(f)
            w.writerow(['file', 'change', 'first_line', 'last_line', 'function', 'found', 'note', 'code'])
            for rel, how, l0, l1, fn, found, note in res:
                if rel not in raw_cache:
                    raw_cache[rel] = open(os.path.join(a.root, rel), encoding='utf-8', errors='replace').read().split('\n')
                code = raw_cache[rel][l0 - 1].strip()[:160] if l0 <= len(raw_cache[rel]) else ''
                w.writerow([rel, how, l0, l1, fn or '', {True: 'yes', False: 'NO', None: '-'}[found], note, code])
        line_level = [r for r in res if r[1] != 'addition' and r[5] is not None]
        add = [r for r in res if r[1] == 'addition' and r[5] is not None]
        skipped = [r for r in res if r[5] is None]
        n_found = sum(1 for r in line_level if r[5])
        a_found = sum(1 for r in add if r[5])
        summary[kind] = (n_found, len(line_level), a_found, len(add))
        L.append('## %s (%s)' % (kind, ', '.join(EXT[kind]['switches'])))
        L.append('')
        L.append('- line-level changes: **%d of %d found (%.1f%%)**' % (
            n_found, len(line_level), 100.0 * n_found / max(1, len(line_level))))
        by = collections.Counter((r[1], r[5]) for r in line_level)
        for how in ('accessor', 'replaced branch'):
            tt = by[(how, True)] + by[(how, False)]
            if tt:
                L.append('  - %s: %d of %d' % (how, by[(how, True)], tt))
        L.append('- additions inside functions (function level): %d of %d' % (a_found, len(add)))
        if skipped:
            L.append('- not counted (lines not compiled in this configuration): %d' % len(skipped))
        miss = [r for r in res if r[5] is False]
        if miss:
            L.append('')
            L.append('Misses:')
            L.append('')
            for rel, how, l0, l1, fn, found, note in miss[:80]:
                L.append('- %s:%d%s %s (%s): `%s`' % (rel, l0, ('-%d' % l1) if l1 != l0 else '', fn or '-', how,
                                                      raw_cache[rel][l0 - 1].strip()[:110]))
        leftover_report(a, kind, sites, acc, gt, L)
        dl = docs_recall(a.docs, kind, have_fn, have, prog) if a.docs else None
        if dl:
            L.append('')
            L.append('Against the doc CSV (`%s`: the rows whose status says converted / done / writer / accessor; its '
                     'lines may have moved since, so a row counts as found when the checker reports the kind in its '
                     'function or on its line): **%d of %d**.' % (EXT[kind]['sites_csv'], dl[0], dl[1]))
            for m in dl[2][:40]:
                L.append('  - not found: %s' % m)
            L.append('')
            L.append('Against all the doc CSV\'s C rows that are sites of the id (its record, call, variable, list, table and '
                     'name rows; not "other", not another structure, not data files): **%d of %d found in their '
                     'function (%.1f%%)**, %d on their line (two lines either side; the CSV\'s lines may have moved).'
                     % (dl[3], dl[5], 100.0 * dl[3] / max(1, dl[5]), dl[4]))
            for m in dl[6][:60]:
                L.append('  - not found: %s' % m)
        L.append('')
    open(os.path.join(a.out, 'recall.md'), 'w', encoding='utf-8', newline='\n').write('\n'.join(L))
    for l in L:
        if l.startswith('- ') or l.startswith('## ') or l.startswith('Against') or l.startswith('  - '):
            log(l)
    return summary


def docs_row_found(r, have_fn, have, prog):
    fns = [re.sub(r'\s*\(.*$', '', x).strip() for x in r.get('function', '').split(',')]
    f = r.get('file', '')
    if fns and fns[0].startswith('x') and '_' in fns[0]:
        pre = fns[0].split('_')[0]
        fns = [x if x.startswith(pre) else pre + x for x in fns]
    a_ = re.match(r'(?:0x)?([0-9A-Fa-f]{8})', r.get('address', '') or '')
    if a_ and prog is not None:
        for ref in prog.by_addr.get(int(a_.group(1), 16), []):
            fns.append(ref.func.name)
    fn_ok = any(x in have_fn.get(f, set()) for x in fns)
    hv = have.get(f, set())
    line_ok = False
    for x in re.findall(r'\d+', r.get('line', ''))[:4]:
        n = int(x)
        if any(n + d in hv for d in (-2, -1, 0, 1, 2)):
            line_ok = True
    return fn_ok or line_ok, line_ok, (fns[0] if fns else '')


def docs_recall(docs, kind, have_fn, have, prog=None):
    """The doc CSV of the widening: (a) its changed rows (status), (b) all its C rows that are sites (not 'other', not
    another structure, not data or a non-C file)."""
    p = os.path.join(docs, EXT[kind]['sites_csv'])
    if not os.path.isfile(p):
        return None
    rows = list(csv.DictReader(open(p, encoding='utf-8')))
    tot, found, miss = 0, 0, []
    all_tot, all_fn, all_line, all_miss = 0, 0, 0, []
    for r in rows:
        ok, line_ok, fn = docs_row_found(r, have_fn, have, prog)
        st = (r.get('status') or '').lower()
        f = r.get('file', '')
        is_c = f.endswith('.c') and f.startswith('decomp/')
        verdict = (r.get('verdict') or '').lower()
        kd = (r.get('kind') or '').lower()
        if is_c and verdict not in ('other', 'data') and 'not a unit record' not in kd:
            all_tot += 1
            all_fn += ok
            all_line += line_ok
            if not ok:
                all_miss.append('%s:%s %s [%s, %s]' % (f, r.get('line', ''), fn, verdict, kd))
        if not re.search(r'convert|done|writer|accessor', st) or st.startswith('no change') or 'nothing to change' in st:
            continue
        tot += 1
        if ok:
            found += 1
        else:
            miss.append('%s:%s %s' % (f, r.get('line', ''), fn))
    return found, tot, miss, all_fn, all_line, all_tot, all_miss


# ------------------------------------------------------------------------------------------------------------ main
def main():
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('cmd', choices=('scan', 'recall', 'kinds'))
    ap.add_argument('--root', default=DEF_ROOT, help='the SF3Sync export (holding decomp/)')
    ap.add_argument('--out', default=DEF_OUT)
    ap.add_argument('--units', default=DEF_UNITS, help="the PC build's units.json (module bases; optional)")
    ap.add_argument('--kinds', default='')
    ap.add_argument('--configs', default='orig,on')
    ap.add_argument('--rounds', type=int, default=4)
    ap.add_argument('--docs', default='', help="SF3Sync's docs (for recall: the doc CSVs of the two widenings)")
    ap.add_argument('--only', default='', help='debug: only files whose path contains one of these (comma list)')
    a = ap.parse_args()
    if a.cmd == 'kinds':
        for k in K.KINDS:
            print('%-14s %s' % (k, K.KIND_TEXT[k]))
            if k in K.DERIVED:
                print('%-14s   derives from: %s' % ('', ', '.join(K.DERIVED[k]['frm'])))
        return
    if not os.path.isdir(os.path.join(a.root, 'decomp')):
        sys.exit('no decomp/ under --root %s' % a.root)
    t = time.time()
    if a.cmd == 'scan':
        cmd_scan(a)
    else:
        cmd_recall(a)
    log('done in %.0f s' % (time.time() - t))


if __name__ == '__main__':
    main()
