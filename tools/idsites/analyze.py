"""The analysis: every function of every file walked statement by statement, values tracked as abstract values (which
id kinds a value carries and where it was read from; which structure a pointer points into), and every place an id is
stored, read, written, compared, masked, used as an index, passed on, returned or turned into text recorded as a site.

Interprocedural facts are found by repeating the walk until nothing new is learnt: a parameter that reaches an id
parameter is an id parameter; a function that returns an id returns that kind; a location an id is written to (or
compared with) holds that kind; a pointer passed in points into the caller's structure.
"""
import os, re, collections
import cfront as C
import kinds as K

CMP_EQ = {'==', '!='}
CMP_REL = {'<', '<=', '>', '>='}
RANK = {'high': 3, 'medium': 2, 'low': 1}


def weaker(a, b):
    return a if RANK[a] <= RANK[b] else b


def hx(v):
    if v is None:
        return '?'
    return ('-0x%X' % -v) if v < 0 else ('0x%X' % v if v > 9 else str(v))


DKINDS = frozenset(K.DERIVED_KINDS)


class Ids(dict):
    """An abstract value's kinds. The derived keys (kinds.DERIVED) ride along as entries of their own, but the checks that
    ask whether a value carries an id at all (`if v.ids`, `not v.ids`) see only the id kinds: a derived key must not change
    what the other kinds report."""
    __slots__ = ()

    def __bool__(self):
        return any(k not in DKINDS for k in self)


class AV:
    """An abstract value. ids: kind -> (where from, confidence); ptr: (region, offset) for a pointer into a known
    structure ('REC', 'ITEM', ... or ('HOLD', n), ('TBL', n), ('IDARR', kind, width), ('CTAB', file, name)); const: a
    known integer; loc: where it was loaded from (a location key, used to learn storage); param: the index of the
    parameter it still is; fn: a function address (a callee value)."""
    __slots__ = ('_ids', 'ptr', 'const', 'loc', 'param', 'fn', 'var', 'unit')

    @property
    def ids(self):
        return self._ids

    @ids.setter
    def ids(self, d):
        self._ids = d if isinstance(d, Ids) else Ids(d)

    def __init__(self, ids=None, ptr=None, const=None, loc=None, param=None, fn=None, var=None, unit=None):
        self.ids = ids if ids is not None else {}
        self.ptr, self.const, self.loc, self.param, self.fn, self.var = ptr, const, loc, param, fn, var
        self.unit = unit            # a unit record's owner when known: 'char' (below 0x80) or 'mon'

    def copy(self):
        return AV(dict(self.ids), self.ptr, self.const, self.loc, self.param, self.fn, self.var, self.unit)


NONE = AV()


def merge_ids(a, b):
    out = dict(a)
    for k, v in b.items():
        if k not in out or RANK[v[1]] > RANK[out[k][1]]:
            out[k] = v
    return out


# --------------------------------------------------------------------------------------------------------- the program
class FnRef:
    __slots__ = ('file', 'func', 'module', 'disc', 'key', 'stmts', 'types', 'area')

    def __init__(self, file, func, module, disc, area):
        self.file, self.func, self.module, self.disc, self.area = file, func, module, disc, area
        self.key = (file, func.name, func.line)
        self.stmts = None
        self.types = None


class FileUnit:
    __slots__ = ('path', 'rel', 'module', 'disc', 'area', 'funcs', 'tables', 'globs', 'switch_at', 'aliases', 'macros',
                 'base', 'src_lines', 'active')

    def __init__(self):
        self.funcs, self.tables, self.globs, self.switch_at, self.aliases = [], [], {}, {}, {}


def classify_path(rel):
    """(disc, module, area) of a source file path relative to the export root."""
    r = rel.replace('\\', '/')
    parts = r.split('/')
    name = os.path.splitext(parts[-1])[0]
    if parts[0] == 'scenes':
        return 'SDK', 'sdk/' + name, 'sdk'
    disc = {'s3': 'S3', 's1': 'S1', 's2': 'S2', 'pd': 'PD'}.get(parts[1], '-') if len(parts) > 2 else '-'
    if parts[1] == 'include':
        return 'all', 'include/' + name, 'header'
    if 'scenes' in parts:
        area = 'scene library' if name.startswith('lib_') or name in ('scene', 'ghidra') else 'scene'
        return disc, name.upper(), area
    if 'effect' in parts:
        return disc, 'EFFECT ' + name, 'effect'
    m = re.match(r'(x\d{3})', name)
    if m:
        return disc, m.group(1).upper(), 'engine'
    if name.startswith('1st'):
        return disc, '1ST', 'engine'
    return disc, name, 'engine'


OVERLAY_DEFINES = {'banks.c': {'OPT_SCENARIO_BANKS': 1}, 'bestiary.c': {'OPT_HQ_BESTIARY': 1},
                   'campsel.c': {'OPT_CAMPAIGN_SELECT': 1}, 'bprep.c': {'OPT_BATTLE_PREP': 1},
                   'emblem.c': {'OPT_SYNC_EMBLEM': 1}}


def source_files(root):
    out = []
    for sub in ('decomp/include', 'decomp/s3', 'decomp/s3/effect', 'decomp/s3/scenes', 'decomp/s1/scenes',
                'decomp/s2/scenes', 'decomp/pd', 'decomp/pd/scenes', 'scenes/sdk'):
        d = os.path.join(root, sub)
        if not os.path.isdir(d):
            continue
        for f in sorted(os.listdir(d)):
            if f.endswith('.c') or f.endswith('.h'):
                out.append(os.path.join(d, f))
    return out


def module_ranges(units_json):
    """(base, end, module name) from the PC build's units.json (optional)."""
    import json
    out = []
    if not units_json or not os.path.isfile(units_json):
        return out
    for u in json.load(open(units_json))['units']:
        if u.get('kind') in ('module', 'pdmodule') and u.get('base') and u.get('size'):
            out.append((u['base'], u['base'] + u['size'], u['file'].split('.')[0], u['disc']))
    return out


class Program:
    def __init__(self, root, config, units_json=None, log=print, only=None, overrides=None):
        self.root, self.config, self.log = root, config, log
        inc = [os.path.join(root, 'decomp', 'include'), os.path.join(root, 'decomp', 's3'),
               os.path.join(root, 'decomp', 's3', 'scenes'), os.path.join(root, 'decomp', 'pd')]
        self.opts = C.parse_options(os.path.join(root, 'decomp', 'include', 'options.h'))
        hdrs = [p for p in source_files(root) if p.endswith('.h')]
        self.typedefs = C.collect_typedefs(hdrs)
        self.files = []
        self.ranges = module_ranges(units_json) or [(b, b + s, m, 'S3') for m, (b, s) in K.MODULE_BASES.items()]
        warnings = 0
        for p in source_files(root):
            rel = os.path.relpath(p, root).replace('\\', '/')
            if only and not any(o in rel for o in only):
                continue
            extra = dict(overrides or {})
            extra.update(OVERLAY_DEFINES.get(os.path.basename(p), {}))
            m = re.match(r'e(\d+)\.c$', os.path.basename(p))
            if '/effect/' in rel and m:
                extra['EFFECT_BLOCK'] = int(m.group(1))
            pre = C.Pre([os.path.dirname(p)] + inc, self.opts, config, extra)
            lines, macros = pre.run(p)
            warnings += len(pre.warnings)
            fu = FileUnit()
            fu.path, fu.rel = p, rel
            fu.disc, fu.module, fu.area = classify_path(rel)
            fu.funcs, fu.tables, fu.globs, fu.switch_at = C.split_units(lines, self.typedefs, rel)
            fu.macros = macros
            fu.active = {ln for ln, _, _ in lines}
            fu.aliases = {n: m.alias for n, m in macros.items() if m.alias is not None}
            fu.src_lines = None
            self.files.append(fu)
        self.log('[%s] %d files, %d functions, %d C tables, %d #if warnings' % (
            config, len(self.files), sum(len(f.funcs) for f in self.files), sum(len(f.tables) for f in self.files),
            warnings))
        # indexes
        self.by_addr = collections.defaultdict(list)
        self.by_name = collections.defaultdict(list)
        self.refs = []
        for fu in self.files:
            for fn in fu.funcs:
                r = FnRef(fu, fn, fu.module, fu.disc, fu.area)
                self.refs.append(r)
                self.by_name[fn.name].append(r)
                a = fn.addr
                if a is None:
                    mm = re.match(r'(?:f|FUN|sub)_([0-9A-Fa-f]{8})$', fn.name)
                    if mm:
                        a = int(mm.group(1), 16)
                        fn.addr = a
                if a is not None:
                    self.by_addr[a].append(r)
        # export stubs: "export N" in the comment above an ORIG function; stub = module base + 12 N
        self.stubs = collections.defaultdict(set)
        self._find_stubs()
        self.names = {}
        for a, rs in self.by_addr.items():
            self.names[a] = rs[0].func.name
        for fu in self.files:
            for n, a in fu.aliases.items():
                self.names.setdefault(a, n)
        for a, d in K.FUNCS.items():
            self.names.setdefault(a, d['name'])

    def _find_stubs(self):
        bases = {}
        for b, e, mod, disc in self.ranges:
            bases.setdefault(mod, b)
        for fu in self.files:
            if fu.area != 'engine' or fu.module not in bases:
                continue
            base = bases[fu.module]
            try:
                raw = open(fu.path, encoding='utf-8', errors='replace').read().split('\n')
            except OSError:
                continue
            for ln, s in enumerate(raw, 1):
                m = re.match(r'(?:HELPER\(0x[0-9A-Fa-f]+\)\s*)?ORIG(?:_KEPT)?\((0x[0-9A-Fa-f]+)\)', s)
                if not m:
                    continue
                for back in range(1, 12):
                    if ln - back < 1:
                        break
                    prev = raw[ln - back - 1]
                    me = re.match(r'\s*/\*\s*exports?\s+(\d+)\b', prev)
                    if me:
                        stub = base + 12 * int(me.group(1))
                        self.stubs[stub].add((int(m.group(1), 16), fu.module))
                        break
                    if prev.strip().startswith('}') or prev.strip().endswith(';'):
                        break

    def source_line(self, fu, line):
        if fu.src_lines is None:
            try:
                fu.src_lines = open(fu.path, encoding='utf-8', errors='replace').read().split('\n')
            except OSError:
                fu.src_lines = []
        return fu.src_lines[line - 1].strip() if 0 < line <= len(fu.src_lines) else ''

    def module_of_addr(self, a):
        out = []
        for b, e, mod, disc in self.ranges:
            if b <= a < e:
                out.append(mod)
        return out


# --------------------------------------------------------------------------------------------------------- facts
class Facts:
    """What the rounds learn (and the seeds)."""

    def __init__(self, prog):
        self.prog = prog
        self.param_kinds = collections.defaultdict(dict)    # (fnkey, i) -> kind -> (desc, conf): what it carries
        self.param_need = collections.defaultdict(dict)     # (fnkey, i) -> kind -> (desc, conf): the callee uses it so
        self.param_region = {}                              # (fnkey, i) -> region
        self.ret_kinds = collections.defaultdict(dict)      # fnkey -> kind -> (desc, conf)
        self.ret_region = {}                                # fnkey -> region
        self.out_arr = {}                                   # (fnkey, i) -> kind
        self.local_marks = collections.defaultdict(dict)    # (fnkey, var) -> kind -> (desc, conf)
        self.storage = collections.defaultdict(dict)        # loc -> kind -> (desc, conf, source, first site)
        self.ctab_kinds = collections.defaultdict(dict)     # ('CTAB', file, name) -> kind -> (desc, conf)
        self.changed = 0
        self._seed()

    def _seed(self):
        for (reg, off, w, count, stride, kind, what, src) in K.FIELDS:
            for k in range(count):
                o = off + k * stride
                self.storage[('field', reg, o)][kind] = (
                    '%s +0x%X: %s' % (K.REGIONS[reg][0], o, what), 'high', 'doc: ' + src, '', w)
        for (addr, w, kind, what, src) in K.GLOBALS:
            self.storage[('abs', addr)][kind] = ('0x%08X: %s' % (addr, what), 'high', 'doc: ' + src, '', w)

    # function keys for an address (seeds work without C too)
    def fn_seed(self, addr):
        return K.FUNCS.get(addr)

    def learn_param(self, fkey, i, kind, desc, conf, need=False):
        for d in ((self.param_kinds[(fkey, i)], self.param_need[(fkey, i)]) if need else (self.param_kinds[(fkey, i)],)):
            if kind not in d or RANK[conf] > RANK[d[kind][1]]:
                d[kind] = (desc, conf)
                self.changed += 1

    def learn_ret(self, fkey, kind, desc, conf):
        d = self.ret_kinds[fkey]
        if kind not in d or RANK[conf] > RANK[d[kind][1]]:
            d[kind] = (desc, conf)
            self.changed += 1

    def learn_storage(self, loc, kind, desc, conf, site, width):
        if loc[0] in ('abs', 'absidx') and loc[1] in K.NOT_ID_ADDRS:
            return
        if loc[0] == 'field' and loc[1] in K.KNOWN_LAYOUT:
            return
        d = self.storage[loc]
        if kind not in d:
            d[kind] = (desc, conf, 'code', site, width)
            self.changed += 1
        elif RANK[conf] > RANK[d[kind][1]] and d[kind][2] == 'code':
            d[kind] = (desc, conf, 'code', d[kind][3] or site, width)
            self.changed += 1

    def learn_local(self, fkey, var, kind, desc, conf):
        d = self.local_marks[(fkey, var)]
        if kind not in d:
            d[kind] = (desc, conf)
            self.changed += 1


# --------------------------------------------------------------------------------------------------------- the walker
class Site:
    __slots__ = ('kind', 'file', 'line', 'func', 'addr', 'site', 'what', 'conf', 'width', 'loc', 'switch', 'module',
                 'disc', 'area')


class Walker:
    """One function's walk."""

    def __init__(self, prog, facts, ref, sites):
        self.p, self.F, self.ref, self.sites = prog, facts, ref, sites
        self.fu = ref.file
        self.fn = ref.func
        self.env = {}
        self.types = {}
        self.bounds = {}            # loop variable -> its largest value (from 'i < N')
        self._unit = None
        self.arrays = {}            # local array var -> kind of the ids it holds
        self.local_arrays = set()
        self.params = {}
        for i, (pn, ti) in enumerate(self.fn.params):
            if not pn:
                continue
            self.types[pn] = ti
            self.params[pn] = i
            av = AV(param=i, var=pn)
            pk = self.F.param_kinds.get((ref.key, i))
            if pk:
                av.ids = dict(pk)
            reg = self.F.param_region.get((ref.key, i))
            if reg:
                av.ptr = (reg, 0)
            seed = K.FUNCS.get(self.fn.addr) if self.fn.addr else None
            if seed:
                for kd in K.seed_kinds(seed, i):
                    av.ids.setdefault(kd, ('parameter %s of %s' % (pn, self.fn.name), 'high'))
                if i in seed.get('out', {}):
                    av.ptr = (('IDARR', seed['out'][i], 2), 0)
            self.env[pn] = av

    # ------------------------------------------------------------------ sites
    def site(self, kind, line, site, what, conf, width=None, loc=None):
        s = Site()
        s.kind, s.file, s.line, s.func = kind, self.fu.rel, line, self.fn.name
        s.addr = self.fn.addr
        s.site, s.what, s.conf, s.width, s.loc = site, what, conf, width, loc
        s.switch = self.fu.switch_at.get(line, '')
        s.module, s.disc, s.area = self.fu.module, self.fu.disc, self.fu.area
        self.sites.append(s)

    # ------------------------------------------------------------------ statements
    def run(self):
        if self.ref.stmts is None:
            self.ref.stmts = prepare(C.StmtParser(self.fn.body, self.p.typedefs).block(), self.p.typedefs)
        for st in self.ref.stmts:
            self.stmt(st)

    def stmt(self, s):
        k = s.kind
        if k == 'expr':
            if s.e is not None:
                self.ev(s.e)
        elif k == 'decl':
            for name, ti, init, arr in s.decls:
                self.types[name] = ti
                if arr:
                    self.local_arrays.add(name)
                if init is not None and not isinstance(init, list):
                    v = self.ev(init)
                    self.assign_var(name, v, s.line)
                else:
                    self.env[name] = self.marked(name, AV(var=name))
        elif k == 'if':
            if s.e is not None:
                self.ev(s.e)
            if s.a is not None:
                self.stmt(s.a)
            if s.b is not None:
                self.stmt(s.b)
        elif k == 'loop':
            if s.init is not None:
                self.ev(s.init)
            # a loop bound: 'i < N', 'i <= N'
            c = s.e
            if isinstance(c, C.E) and c.op == 'bin' and c.v in ('<', '<=') and c.args[0].op == 'id' and \
                    c.args[1].op == 'num' and c.args[1].v is not None:
                self.bounds[c.args[0].v] = c.args[1].v - (1 if c.v == '<' else 0)
            # the variables the loop changes are not constants inside it
            for n in loop_vars(s):
                v = self.env.get(n)
                if v is not None and v.const is not None:
                    v = v.copy()
                    v.const = None
                    self.env[n] = v
            if s.e is not None:
                self.ev(s.e)
            if s.body is not None:
                self.stmt(s.body)
            if s.step is not None:
                self.ev(s.step)
            if s.e is not None and s.body is not None:
                self.ev(s.e)
        elif k == 'switch':
            v = self.ev(s.e) if s.e is not None else NONE
            if v.ids:
                cases = []
                collect_cases(s.body, cases)
                for kind, (src, conf) in v.ids.items():
                    vals = ', '.join(hx(c) for c in cases[:24]) + (' ...' if len(cases) > 24 else '')
                    self.site(kind, s.line, 'switch', 'switch on %s: cases %s' % (src, vals or '-'), conf)
            if s.body is not None:
                self.stmt(s.body)
        elif k == 'return':
            if s.e is not None:
                v = self.ev(s.e)
                for kind, (src, conf) in v.ids.items():
                    if ': gets ' not in src:
                        self.F.learn_ret(self.ref.key, kind, 'returned by %s' % self.fn.name, weaker(conf, 'medium'))
                    self.site(kind, s.line, 'return', 'returns %s' % src, conf)
                # a function seeded as computing a derived key from an id: this return is where it is made
                for dk in K.seed_derived_rets(K.FUNCS.get(self.fn.addr) if self.fn.addr else None):
                    if dk not in v.ids:
                        self.site(dk, s.line, 'return', 'returns the derived key (%s), computed here: %s' % (
                            dk, expr_text(s.e)), 'high')
                if v.ptr and isinstance(v.ptr[0], str) and v.ptr[1] == 0:
                    if self.F.ret_region.get(self.ref.key) != v.ptr[0]:
                        self.F.ret_region[self.ref.key] = v.ptr[0]
                        self.F.changed += 1
        elif k == 'block':
            for x in s.items:
                self.stmt(x)

    # ------------------------------------------------------------------ variables
    def marked(self, name, av):
        mk = self.F.local_marks.get((self.ref.key, name))
        if mk:
            av = av.copy()
            for kind, v in mk.items():
                av.ids.setdefault(kind, v)
        return av

    def assign_var(self, name, v, line):
        nv = v.copy()
        nv.var = name
        if name in self.params and v.param != self.params[name]:
            nv.param = None
        self.env[name] = self.marked(name, nv)

    # ------------------------------------------------------------------ static types
    def stype(self, e):
        op = e.op
        if op == 'id':
            t = self.types.get(e.v)
            if t is None:
                t = self.fu.globs.get(e.v)
            return t
        if op == 'cast':
            return e.v
        if op == 'unary':
            if e.v == '*':
                t = self.stype(e.args[0])
                if t and t.ptr:
                    return C.TypeInfo(t.width, t.ptr - 1, t.signed, t.name)
                return None
            if e.v == '&':
                t = self.stype(e.args[0])
                return C.TypeInfo(t.width, t.ptr + 1, t.signed, t.name) if t else C.TypeInfo(1, 1)
            return self.stype(e.args[0])
        if op == 'index':
            t = self.stype(e.args[0])
            if t and t.ptr:
                return C.TypeInfo(t.width, t.ptr - 1, t.signed, t.name)
            return None
        if op == 'bin' and e.v in ('+', '-'):
            a = self.stype(e.args[0])
            if a and a.ptr:
                return a
            b = self.stype(e.args[1])
            if b and b.ptr and e.v == '+':
                return b
            return a
        if op == 'call':
            c = e.args[0]
            if c.op == 'callf' and c.type is not None:
                return c.type
            if c.op == 'id':
                rs = self.p.by_name.get(c.v)
                if rs and rs[0].func.ret is not None:
                    return rs[0].func.ret
            return None
        if op == 'cond':
            return self.stype(e.args[1])
        if op == 'assign':
            return self.stype(e.args[0])
        return None

    def elem_width(self, e):
        t = self.stype(e)
        if t is None:
            return 1
        if t.ptr >= 2:
            return 4
        if t.ptr == 1:
            return t.width or 1
        return 1

    # ------------------------------------------------------------------ addresses
    def linear(self, e, scale=1, out=None):
        """e as const + sum(scale_i * term_i): (const, [(E, scale)])."""
        if out is None:
            out = [0, []]
        op = e.op
        if op == 'num' and e.v is not None:
            out[0] += e.v * scale
            return out
        if op == 'cast' and e.v.ptr == 0 and e.v.width >= 4 or op == 'cast' and e.v.ptr:
            # integer casts of addresses and pointer casts are transparent for address arithmetic
            return self.linear(e.args[0], scale, out)
        if op == 'bin':
            a, b = e.args
            if e.v == '+':
                ta, tb = self.stype(a), self.stype(b)
                if ta is not None and ta.ptr:
                    self.linear(a, scale, out)
                    self.linear(b, scale * self._pw(ta), out)
                    return out
                if tb is not None and tb.ptr:
                    self.linear(a, scale * self._pw(tb), out)
                    self.linear(b, scale, out)
                    return out
                self.linear(a, scale, out)
                self.linear(b, scale, out)
                return out
            if e.v == '-':
                ta = self.stype(a)
                self.linear(a, scale, out)
                self.linear(b, -scale * (self._pw(ta) if ta is not None and ta.ptr else 1), out)
                return out
            if e.v == '*':
                if a.op == 'num' and a.v is not None:
                    return self.linear(b, scale * a.v, out)
                if b.op == 'num' and b.v is not None:
                    return self.linear(a, scale * b.v, out)
            if e.v == '<<' and b.op == 'num' and b.v is not None and 0 <= b.v < 16:
                return self.linear(a, scale << b.v, out)
        out[1].append((e, scale))
        return out

    @staticmethod
    def _pw(t):
        if t.ptr >= 2:
            return 4
        return t.width or 1

    def address(self, e, extra_off=0, idx=None):
        """An address expression resolved: returns (base AV or None, const, [(AV, scale, E)])."""
        const, terms = self.linear(e)
        const += extra_off
        base, idx_terms = None, []
        evs = []
        for te, sc in terms:
            v = self.ev(te)
            if v.const is not None and v.ptr is None and not v.ids:
                const += v.const * sc            # a variable holding a known address or offset
                continue
            evs.append((v, sc, te))
        # the base: a pointer-valued term at scale 1
        for v, sc, te in evs:
            if sc == 1 and base is None and (v.ptr is not None):
                base = v
                continue
            idx_terms.append((v, sc, te))
        if base is None:
            # an untyped pointer variable (a Ghidra int) at scale 1 with no other base: the base
            for k, (v, sc, te) in enumerate(idx_terms):
                if sc == 1 and not v.ids and te.op in ('id', 'call', 'unary', 'index') and not (0x06000000 <= const < 0x06100000):
                    base = v
                    idx_terms.pop(k)
                    break
        if idx is not None:
            # an index expression p[c + j * k]: its constant is in extra_off, its terms (E, scale) here
            for te, sc in idx:
                idx_terms.append((self.ev(te), sc, te))
        return base, const, idx_terms

    def resolve(self, base, const, idx_terms, line, width):
        """-> (where, region/entry, offset) and index sites for the id terms."""
        if base is not None and base.ptr is not None:
            reg, off = base.ptr
            return ('ptr', reg, (off or 0) + const), idx_terms
        if base is None and const:
            self.derived_table_sites(const, idx_terms, line, width)
            # absolute: an array of known structures, an indexed table, a holding table
            for ent in K.ARRAYS:
                b, stride, count, reg, ikind, src = ent[:6]
                if not self.owns(b):
                    continue
                if len(ent) > 6 and ent[6] == 'indexed':
                    if not (b <= const < b + stride and any(t[1] % stride == 0 for t in idx_terms)):
                        continue
                elif not (b <= const < b + stride * count):
                    continue
                off = (const - b) % stride
                self.index_sites(idx_terms, stride, ikind, '%s array 0x%08X' % (K.REGIONS[reg][0], b), line, base=b)
                self._unit = self.array_unit(b)
                return ('ptr', reg, off), [t for t in idx_terms if t[1] % stride != 0]
            for n, (b, ent, count, kind, what, mod, src) in enumerate(K.INDEXED):
                if b <= const < b + ent * max(count, 1) and (const - b) < ent and self.owns(b, mod):
                    self.index_sites(idx_terms, ent, kind, '%s %s 0x%08X' % (mod, what, b), line, force=True, base=b)
                    return ('tbl', n, const - b), idx_terms
            for n, (b, ent, count, foff, fw, kind, what, mod, src) in enumerate(K.HOLDING):
                if b <= const < b + ent * max(count, 1) and self.owns(b, mod):
                    return ('ptr', ('HOLD', n), (const - b) % ent), idx_terms
            if not idx_terms:
                return ('abs', const, 0), idx_terms
            if const >= 0x00200000:
                return ('absidx', const, 0), idx_terms
            return ('unknown', None, const), idx_terms
        if base is not None and base.ptr is None:
            return ('unknown', base, const), idx_terms
        return ('none', None, const), idx_terms

    def derived_table_sites(self, const, idx_terms, line, width):
        """An access to a table keyed by or holding a derived key (kinds.DERIVED_TABLES): a site of that key. Only adds
        sites of the derived kinds: the resolution below, and so every other kind's sites, are not touched."""
        for (b, ent, count, kind, what, mod, src) in K.DERIVED_TABLES:
            if b <= const < b + ent * max(count, 1) and self.owns(b, mod):
                if idx_terms:
                    self.site(kind, line, 'index', 'index into %s %s 0x%08X (%d B entries)' % (mod, what, b, ent),
                              'high', width, ('abs', b))
                else:
                    self.site(kind, line, 'read', 'access to %s %s 0x%08X' % (mod, what, b), 'high', width, ('abs', b))
                return

    def abs_entries(self, loc):
        """The kinds an absolute address holds, as seen from this file: an address in an overlay window holds the
        loaded overlay's data, so an entry learnt (or seeded) for one module is not read from another."""
        a = loc[1]
        if a in K.NOT_ID_ADDRS:
            return []
        items = self.F.storage.get(loc, {}).items()
        if not (a >= 0x06048D00 or 0x0028C000 <= a < 0x00290000):
            return list(items)
        out = []
        for kind, e in items:
            owner = K.OWNER.get(a)
            if owner is None and e[3]:
                owner = classify_path(e[3].split(':')[0])[1]
            if owner is None or self.fu.module == owner or self.fu.module in K.OWNER_ALSO.get(owner, ()):
                out.append((kind, e))
        return out

    @staticmethod
    def array_unit(b):
        return {0x06033BE0: 'char', 0x060312A0: 'mon'}.get(b)

    def bound(self, te):
        """How far an index term goes (its largest value): a loop's bound when the term is its variable, else 3."""
        if te is not None and te.op == 'id' and te.v in self.bounds:
            return max(0, self.bounds[te.v])
        return 3

    def owns(self, addr, mod=None):
        """An absolute address of a table may be read as that table: resident memory (X002, work RAM) from anywhere,
        an overlay's own data only from that overlay's code (another overlay has other data there)."""
        owner = mod or K.OWNER.get(addr)
        if owner is None or owner in ('X002', 'RAM', '1ST'):
            return True
        return self.fu.module in (owner,) + K.OWNER_ALSO.get(owner, ())

    def index_sites(self, idx_terms, stride, ikind, desc, line, force=False, base=None):
        loc = ('abs', base) if base is not None else None
        for v, sc, te in idx_terms:
            if stride and sc % stride:
                continue
            for kind, (src, conf) in v.ids.items():
                self.site(kind, line, 'index', 'index into %s: %s' % (desc, src), conf, None, loc)
            if ikind and ikind not in v.ids:
                self.site(ikind, line, 'index', 'index into %s: %s' % (desc, expr_text(te)),
                          'high' if v.const is None else 'medium', None, loc)
                if te.op == 'id' and te.v in self.env:
                    self.mark_back(te, v, ikind, 'indexes %s' % desc, 'medium', line)

    def mark_back(self, te, v, kind, why, conf, line):
        """A value that reaches an id use without carrying the kind: learn where it came from."""
        if v.param is not None:
            self.F.learn_param(self.ref.key, v.param, kind, 'parameter of %s (%s)' % (self.fn.name, why), conf,
                               need=True)
        if v.loc is not None and v.loc[0] != 'unk' and conf == 'high':
            self.F.learn_storage(v.loc, kind, why, 'medium', '%s:%d' % (self.fu.rel, line), None)
        if te is not None and te.op == 'id' and v.param is None and te.v not in self.params and v.loc is None \
                and v.ptr is None:
            self.F.learn_local(self.ref.key, te.v, kind, 'a local that %s' % why, 'medium')

    # ------------------------------------------------------------------ memory
    def field_matches(self, reg, off, width, idx_terms):
        out = []
        strides = {sc for _, sc, _ in idx_terms}
        if idx_terms is None:
            idx_terms = []
        if isinstance(reg, tuple) and reg[0] == 'HOLD':
            b, ent, count, foff, fw, kind, what, mod, src = K.HOLDING[reg[1]]
            o = off % ent
            if o <= foff < o + (width or fw) or foff <= o < foff + fw:
                out.append((kind, '%s %s 0x%08X' % (mod, what, b), 'high', fw))
            return out
        if isinstance(reg, tuple) and reg[0] == 'IDARR':
            return [(reg[1], 'an array of %s ids' % reg[1], 'medium', reg[2])]
        if isinstance(reg, tuple) and reg[0] == 'CTAB':
            for kind, (d, c) in self.F.ctab_kinds.get(reg, {}).items():
                out.append((kind, d, c, None))
            return out
        w = width or 1
        for (freg, foff, fw, count, stride, kind, what, src) in K.FIELDS:
            if freg != reg:
                continue
            span = fw + (count - 1) * stride
            if not idx_terms and not (foff - w < off < foff + span or off == foff):
                continue
            if idx_terms:
                # the index terms reach off .. off + reach (indexes small and not negative)
                reach = sum(abs(sc) * self.bound(te) for _, sc, te in idx_terms)
                lo, hi = off, off + reach + w
                if lo < foff + span and foff < hi:
                    single = len(strides) == 1 and stride and next(iter(strides)) == stride
                    if single and (off - foff) % stride:
                        continue
                    out.append((kind, '%s +0x%X: %s (indexed)' % (K.REGIONS[reg][0], foff, what),
                                'high' if single or off >= foff else 'medium', fw))
                continue
            for k in range(count):
                o = foff + k * (stride or 0)
                if off < o + fw and o < off + w:
                    note = ''
                    if w > fw:
                        note = ' (a %d-byte access covering it)' % w
                    elif w < fw:
                        note = ' (byte %d of the %d-byte field)' % (off - o, fw)
                    out.append((kind, '%s +0x%X: %s%s' % (K.REGIONS[reg][0], o, what, note),
                                'high' if w == fw else 'medium', fw))
                    break
        # learnt fields
        for kind, (d, c, srcs, site, fw) in self.F.storage.get(('field', reg, off), {}).items():
            if srcs == 'code' and not any(m[0] == kind for m in out):
                out.append((kind, '%s +0x%X (found in code: %s)' % (K.REGIONS.get(reg, (str(reg),))[0], off, d), c, fw))
        return out

    def unit_filter(self, reg, off, ms, base):
        """The shared byte +0x78: a class for a character's record, a monster type for a monster's."""
        unit = (base.unit if base is not None else None) or self._unit
        if reg != 'REC' or not unit:
            return ms
        drop = 'monsters' if unit == 'char' else 'classes'
        return [m for m in ms if m[0] != drop]

    def load(self, addr_e, width, line, extra_idx=None, extra_off=0):
        self._unit = None
        base, const, idx_terms = self.address(addr_e, extra_off, extra_idx)
        where, idx_terms = self.resolve(base, const, idx_terms, line, width)
        out = AV()
        kind0 = where[0]
        if kind0 == 'ptr':
            reg, off = where[1], where[2]
            # pointer fields: the game state pointer etc. read through absolute addresses only
            ms = self.unit_filter(reg, off, self.field_matches(reg, off, width, idx_terms), base)
            if not ms:
                self.copy_cover(reg, off, idx_terms, line, 'read')
            for kind, what, conf, fw in ms:
                c2 = conf if base is None or base.ptr is None else weaker(conf, self._ptr_conf(base))
                out.ids[kind] = (what, c2)
                site = 'read' if not (width and fw and width > fw) else 'cover'
                self.site(kind, line, site, 'read %s' % what, c2, width, ('field', reg, off))
            if isinstance(reg, str):
                out.loc = ('field', reg, off)
            elif reg[0] == 'HOLD':
                out.loc = ('hold', reg[1], off)
            elif reg[0] == 'CTAB':
                out.loc = reg
            # an index into a structure array by an id term (records by unit id etc.)
            for v, sc, te in idx_terms:
                if isinstance(reg, str) and sc == K.REGIONS.get(reg, ('', 0))[1]:
                    for kind, (src, conf) in v.ids.items():
                        self.site(kind, line, 'index', 'index into %s rows: %s' % (K.REGIONS[reg][0], src), conf)
            return out
        if kind0 == 'tbl':
            b, ent, count, kind, what, mod, src = K.INDEXED[where[1]]
            out.loc = ('tbl', where[1], where[2])
            return out
        if kind0 == 'abs':
            a = where[1]
            if a in K.POINTERS:
                reg, ikind, what = K.POINTERS[a]
                out.ptr = (reg, 0)
                return out
            for kind, (d, c, srcs, site, fw) in self.abs_entries(('abs', a)):
                d2 = d if srcs != 'code' else '%s (found in code)' % d
                out.ids[kind] = (d2, c)
                self.site(kind, line, 'read', 'read %s' % d2, c, width, ('abs', a))
            out.loc = ('abs', a)
            return out
        if kind0 == 'absidx':
            a = where[1]
            out.loc = ('absidx', a)
            for kind, (d, c, srcs, site, fw) in self.abs_entries(('absidx', a)):
                d2 = d if srcs != 'code' else '%s (found in code)' % d
                out.ids[kind] = (d2, c)
                self.site(kind, line, 'read', 'read %s' % d2, c, width, ('absidx', a))
            for v, sc, te in idx_terms:
                for kind, (src, conf) in v.ids.items():
                    self.site(kind, line, 'index', 'index into the table at 0x%08X (x%d): %s' % (a, sc, src), conf)
            return out
        if kind0 == 'unknown':
            bv, off = where[1], where[2]
            if off in K.UNKNOWN_BASE_OFFSETS and (width in (None, 1)) and not idx_terms:
                for kind, what, conf, fw in self.field_matches('REC', off, 1, []):
                    out.ids[kind] = (what + ' (a pointer not traced to a record)', 'low')
                    self.site(kind, line, 'read', 'read %s on a pointer not traced to a record' % what, 'low', width,
                              ('field', 'REC', off))
            out.loc = ('unk', off)
            for v, sc, te in idx_terms:
                for kind, (src, conf) in v.ids.items():
                    self.site(kind, line, 'index', 'index (x%d) into %s+0x%X: %s' % (sc, self.describe(bv), off, src),
                              conf)
            return out
        return out

    def copy_cover(self, reg, off, idx_terms, line, verb):
        """A loop over a whole structure (a copy or a clear: d[i] = s[i], r[i] = 0) from at or before its first id field:
        a cover site for every kind the structure holds."""
        if not isinstance(reg, str) or reg not in FIRST_FIELD or off > FIRST_FIELD[reg]:
            return
        if not any(abs(sc) in (1, 2, 4) and not v.ids and v.const is None for v, sc, te in idx_terms):
            return
        for kind, fields in REGION_KINDS[reg].items():
            self.site(kind, line, 'cover', '%s a whole %s in a loop from +0x%X (a copy or clear over its %s: %s)' % (
                verb, K.REGIONS[reg][0], off, kind, fields), 'medium', None, ('field', reg, off))

    def _ptr_conf(self, base):
        return 'medium' if base.param is not None else 'high'

    def describe(self, v):
        if v is None:
            return '?'
        if v.var:
            return v.var
        if v.ptr:
            return str(v.ptr[0])
        return 'a pointer'

    def store(self, addr_e, width, val, line, extra_idx=None, extra_off=0, op='='):
        self._unit = None
        base, const, idx_terms = self.address(addr_e, extra_off, extra_idx)
        where, idx_terms = self.resolve(base, const, idx_terms, line, width)
        kind0 = where[0]
        vdesc = ('the constant %s' % hx(val.const)) if val.const is not None else (
            ', '.join(sorted(set(s for k, (s, c) in val.ids.items() if k not in DKINDS))) if val.ids else 'a value')
        matched = set()
        loc = None
        if kind0 == 'ptr':
            reg, off = where[1], where[2]
            loc = ('field', reg, off) if isinstance(reg, str) else (
                ('hold', reg[1], off) if reg[0] == 'HOLD' else (reg if reg[0] == 'CTAB' else None))
            fm = self.unit_filter(reg, off, self.field_matches(reg, off, width, idx_terms), base)
            if not fm:
                self.copy_cover(reg, off, idx_terms, line, 'write')
            for kind, what, conf, fw in fm:
                matched.add(kind)
                sk = 'write'
                note = ''
                if width and fw and width < fw:
                    note = ' (%d of its %d bytes)' % (width, fw)
                elif width and fw and width > fw:
                    sk = 'cover'
                if val.const is not None and sk == 'write':
                    sk = 'write (immediate)'
                self.site(kind, line, sk, 'write %s%s %s %s' % (what, note, op, vdesc), conf, width, loc)
                if val.const is None and kind not in val.ids and val.var and op == '=':
                    self.mark_back(None, val, kind, 'is written to %s' % what, 'medium', line)
        elif kind0 == 'abs':
            a = where[1]
            loc = ('abs', a)
            for kind, (d, c, srcs, site, fw) in self.abs_entries(loc):
                matched.add(kind)
                self.site(kind, line, 'write', 'write %s %s %s' % (d, op, vdesc), c, width, loc)
        elif kind0 == 'absidx':
            loc = ('absidx', where[1])
            for kind, (d, c, srcs, site, fw) in self.abs_entries(loc):
                matched.add(kind)
                self.site(kind, line, 'write', 'write %s %s %s' % (d, op, vdesc), c, width, loc)
        elif kind0 == 'unknown':
            bv, off = where[1], where[2]
            if off in K.UNKNOWN_BASE_OFFSETS and width in (None, 1) and not idx_terms:
                for kind, what, conf, fw in self.field_matches('REC', off, 1, []):
                    matched.add(kind)
                    self.site(kind, line, 'write', 'write %s on a pointer not traced to a record %s %s' % (
                        what, op, vdesc), 'low', width, ('field', 'REC', off))
        # an id value stored somewhere else: a store site, and the place learnt
        if kind0 in ('abs', 'absidx') and where[1] in K.NOT_ID_ADDRS:
            return matched
        for kind, (src, conf) in val.ids.items():
            if kind in matched:
                continue
            place = self.place_text(where)
            nb = ' (a byte)' if width == 1 else (' (%d bytes)' % width if width else '')
            self.site(kind, line, 'store', 'stores %s to %s%s' % (src, place, nb), weaker(conf, 'medium'), width, loc)
            if loc is not None and solid(src, conf) and op == '=':
                self.F.learn_storage(loc, kind, '%s (written from %s)' % (place, src), weaker(conf, 'medium'),
                                     '%s:%d' % (self.fu.rel, line), width)
        return matched

    def place_text(self, where):
        k = where[0]
        if k == 'ptr':
            reg = where[1]
            if isinstance(reg, str):
                return '%s +0x%X' % (K.REGIONS[reg][0], where[2])
            if reg[0] == 'HOLD':
                return K.HOLDING[reg[1]][6]
            if reg[0] == 'IDARR':
                return 'an array of %s' % reg[1]
            if reg[0] == 'CTAB':
                return 'the C table %s (%s)' % (reg[2], reg[1])
            return str(reg)
        if k in ('abs', 'absidx'):
            return '0x%08X%s' % (where[1], ' (indexed)' if k == 'absidx' else '')
        if k == 'tbl':
            return K.INDEXED[where[1]][4]
        if k == 'unknown':
            return '%s +0x%X' % (self.describe(where[1]), where[2])
        return 'memory'

    # ------------------------------------------------------------------ expressions
    def ev(self, e):
        if e is None:
            return NONE
        op = e.op
        if op == 'num':
            if e.v is not None and e.v >= 0x06000000:
                self.derived_table_sites(e.v, None, e.line, None)       # a table's address (a pointer set to it)
            return AV(const=e.v)
        if op == 'id':
            return self.ev_id(e)
        if op == 'str':
            return NONE
        if op == 'callf':
            return AV(fn=e.v)
        if op == 'call':
            return self.ev_call(e)
        if op == 'index':
            return self.ev_index(e)
        if op == 'member':
            self.ev(e.args[0])
            return AV()
        if op == 'unary':
            return self.ev_unary(e)
        if op == 'post':
            v = self.ev(e.args[0])
            return v
        if op == 'cast':
            return self.ev_cast(e)
        if op == 'bin':
            return self.ev_bin(e)
        if op == 'cond':
            self.ev(e.args[0])
            a, b = self.ev(e.args[1]), self.ev(e.args[2])
            out = AV(merge_ids(a.ids, b.ids), a.ptr or b.ptr)
            if a.const is not None and a.const == b.const:
                out.const = a.const
            return out
        if op == 'assign':
            return self.ev_assign(e)
        if op == 'comma':
            v = NONE
            for x in e.args:
                v = self.ev(x)
            return v
        return NONE

    def ev_id(self, e):
        n = e.v
        if n in self.env:
            v = self.env[n]
            return self.marked(n, v) if (self.ref.key, n) in self.F.local_marks else v
        if n in self.fu.aliases:
            return AV(fn=self.fu.aliases[n])
        # a C table or global of this file
        for t in self.fu.tables:
            if t.name == n:
                key = ('CTAB', self.fu.rel, n)
                return AV(ptr=(key, 0), var=n)
        if n in self.fu.globs:
            key = ('glob', self.fu.rel, n)
            out = AV(loc=key, var=n)
            for kind, (d, c, srcs, site, fw) in self.F.storage.get(key, {}).items():
                out.ids[kind] = (d if srcs != 'code' else '%s (found in code)' % d, c)
                self.site(kind, e.line, 'read', 'read %s' % d, c, fw, key)
            return out
        rs = self.p.by_name.get(n)
        if rs:
            return AV(fn=('name', n))
        return AV(var=n)

    def ev_cast(self, e):
        v = self.ev(e.args[0])
        t = e.v
        if t.ptr and v.const is not None and v.ptr is None and v.const >= 0x00200000:
            pv = self.ev_ptr_from(None, v.const)
            if pv.ptr is not None:
                return pv
        if v.ids and t.ptr == 0 and t.width == 1:
            for kind, (src, conf) in v.ids.items():
                self.site(kind, e.line, 'cast', '(%s) cast of %s: cut to 8 bits' % (t.name or 'u8', src), conf, 1)
        if v.ids and t.ptr == 0 and t.width == 2:
            for kind, (src, conf) in v.ids.items():
                if kind in ('items', 'monsters', 'specials', 'characters'):
                    continue
                self.site(kind, e.line, 'cast', '(%s) cast of %s: 16 bits' % (t.name or 's16', src), conf, 2)
        return v

    def ev_unary(self, e):
        o = e.v
        x = e.args[0]
        if o == '*':
            t = self.stype(x)
            w = (t.width if t and t.ptr == 1 else (4 if t and t.ptr >= 2 else None))
            return self.load(x, w, e.line)
        if o == '&':
            if x.op == 'index':
                # &p[i]: a pointer
                base, const, idx = self.address(x.args[0])
                v = self.ev(x.args[1])
                pv = self.ev_ptr_from(base, const)
                if pv.ptr and v.const is not None:
                    reg, off = pv.ptr
                    return AV(ptr=(reg, off + v.const * self.elem_width(x.args[0])))
                return pv
            if x.op == 'unary' and x.args[0] is not None and x.v == '*':
                return self.ev_addr_value(x.args[0])
            if x.op == 'id' and x.v in self.env:
                v = self.env[x.v]
                if v.ids:
                    return AV(ptr=(('IDARR', next(k for k in v.ids if k not in DKINDS), 4), 0))
            self.ev(x)
            return AV()
        v = self.ev(x)
        if o in ('++', '--'):
            return v
        if o == '-' and v.const is not None:
            return AV(const=-v.const)
        if o == '~' and v.const is not None:
            return AV(const=~v.const)
        if o == '!':
            for kind, (src, conf) in v.ids.items():
                self.site(kind, e.line, 'compare', '%s == 0' % src, conf)
            return AV()
        return AV(ids=dict(v.ids)) if v.ids else AV()

    def ev_ptr_from(self, base, const):
        if base is not None and base.ptr is not None:
            return AV(ptr=(base.ptr[0], base.ptr[1] + const))
        if base is None and const:
            for ent in K.ARRAYS:
                b, stride, count, reg, ikind, src = ent[:6]
                if len(ent) > 6 or not self.owns(b):
                    continue
                if b <= const < b + stride * count:
                    return AV(ptr=(reg, (const - b) % stride), unit=self.array_unit(b))
            for n, (b, ent, count, foff, fw, kind, what, mod, src) in enumerate(K.HOLDING):
                if b <= const < b + ent * max(count, 1) and self.owns(b, mod):
                    return AV(ptr=(('HOLD', n), (const - b) % ent))
            return AV(const=const)
        return AV()

    def ev_addr_value(self, x):
        """the value of an address expression (pointer arithmetic, not a load)."""
        base, const, idx_terms = self.address(x)
        if base is not None and base.ptr is not None:
            reg, off = base.ptr
            for v, sc, te in idx_terms:
                for kind, (src, conf) in v.ids.items():
                    self.site(kind, x.line, 'index', 'index (x%d) into %s: %s' % (sc, self.place_text(('ptr', reg, off)), src), conf)
            return AV(ptr=norm(reg, off + const), unit=base.unit)
        if base is None:
            if not idx_terms:
                return self.ev_ptr_from(None, const) if const else AV(const=const)
            where, rest = self.resolve(None, const, idx_terms, x.line, None)
            if where[0] == 'ptr':
                return AV(ptr=(where[1], where[2]))
            if where[0] == 'tbl':
                return AV()
            return AV()
        # untyped base: keep its facts
        out = base.copy()
        out.const = None
        return out

    def ev_index(self, e):
        b, i = e.args
        w = self.elem_width(b)
        # p[c + j * k]: the address p + c * w + j * k * w
        if i.op == 'num' and i.v is not None:
            return self.load(b, w, e.line, extra_off=i.v * w)
        # local arrays holding ids
        if b.op == 'id' and b.v in self.arrays and b.v not in self.params:
            iv = self.ev(i)
            kind = self.arrays[b.v]
            out = AV(ids={kind: ('the local array %s' % b.v, 'medium')})
            for kd, (src, conf) in iv.ids.items():
                self.site(kd, e.line, 'index', 'index into the local array %s: %s' % (b.v, src), conf)
            return out
        ci, ti = self.linear(i)
        return self.load(b, w, e.line, extra_off=ci * w, extra_idx=[(te, sc * w) for te, sc in ti])

    def ev_assign(self, e):
        lhs, rhs = e.args
        v = self.ev(rhs)
        op = e.v
        if op != '=':
            cur = self.ev(lhs)
            v2 = AV(merge_ids(cur.ids, v.ids))
            if cur.ptr is not None and v.const is not None and op in ('+=', '-='):
                # a pointer stepped through a structure array: p += 0x7B
                w = self.elem_width(lhs)
                v2 = AV(ptr=norm(cur.ptr[0], cur.ptr[1] + (v.const if op == '+=' else -v.const) * w), unit=cur.unit)
            for kind, (src, conf) in cur.ids.items():
                if op == '&=' and rhs.op == 'num':
                    self.site(kind, e.line, 'mask', '%s &= %s' % (src, hx(rhs.v)), conf)
                else:
                    self.site(kind, e.line, 'arith', '%s %s %s' % (src, op, expr_text(rhs)), conf)
            v = v2
        if lhs.op == 'id':
            name = lhs.v
            if name in self.env or name in self.types or name not in self.fu.globs:
                self.assign_var(name, v, e.line)
                return v
            key = ('glob', self.fu.rel, name)
            for kind, (d, c, srcs, site, fw) in self.F.storage.get(key, {}).items():
                if kind not in v.ids:
                    self.site(kind, e.line, 'write', 'write %s = %s' % (d, hx(v.const) if v.const is not None else 'a value'), c)
            for kind, (src, conf) in v.ids.items():
                self.site(kind, e.line, 'store', 'stores %s to the global %s' % (src, name), conf)
                self.F.learn_storage(key, kind, 'the global %s (%s)' % (name, self.fu.rel), weaker(conf, 'medium'),
                                     '%s:%d' % (self.fu.rel, e.line), None)
            return v
        if lhs.op == 'unary' and lhs.v == '*':
            t = self.stype(lhs.args[0])
            w = t.width if t and t.ptr == 1 else (4 if t and t.ptr >= 2 else None)
            self.store(lhs.args[0], w, v, e.line, op=op)
            return v
        if lhs.op == 'index':
            b, i = lhs.args
            w = self.elem_width(b)
            if b.op == 'id' and self._is_local_array(b.v):
                if op == '=':
                    for kind, (src, conf) in v.ids.items():
                        if self.arrays.get(b.v) != kind and solid(src, conf):
                            self.arrays[b.v] = kind
                iv = self.ev(i)
                for kd, (src, conf) in iv.ids.items():
                    self.site(kd, e.line, 'index', 'index into the local array %s: %s' % (b.v, src), conf)
                return v
            if i.op == 'num' and i.v is not None:
                self.store(b, w, v, e.line, extra_off=i.v * w, op=op)
            else:
                ci, ti = self.linear(i)
                self.store(b, w, v, e.line, extra_off=ci * w, extra_idx=[(te, sc * w) for te, sc in ti], op=op)
            return v
        if lhs.op == 'member':
            self.ev(lhs.args[0])
            return v
        self.ev(lhs)
        return v

    def _is_local_array(self, name):
        return name in self.local_arrays

    def ev_bin(self, e):
        o = e.v
        a, b = e.args
        if o in ('&&', '||'):
            self.ev(a)
            self.ev(b)
            return AV()
        if o in ('+', '-'):
            ta, tb = self.stype(a), self.stype(b)
            if (ta is not None and ta.ptr) or (tb is not None and tb.ptr and o == '+'):
                return self.ev_addr_value(e)
            const, terms = self.linear(e)
            if 0x06000000 <= const < 0x06100000 or 0x00200000 <= const < 0x00300000:
                return self.ev_addr_value(e)
        va, vb = self.ev(a), self.ev(b)
        if va.const is not None and vb.const is not None:
            try:
                return AV(const=_fold(o, va.const, vb.const))
            except Exception:
                return AV()
        line = e.line
        if o in CMP_EQ or o in CMP_REL:
            self.compare(o, va, vb, a, b, line)
            return AV()
        if o == '&':
            for x, y in ((va, vb), (vb, va)):
                if x.ids and y.const is not None:
                    for kind, (src, conf) in x.ids.items():
                        mean = K.MASKS.get(kind, {}).get(y.const, '')
                        self.site(kind, line, 'mask', '%s & %s%s' % (src, hx(y.const), (': ' + mean) if mean else ''),
                                  conf)
                    return AV(ids={k: (s + ' & ' + hx(y.const), c) for k, (s, c) in x.ids.items()}, loc=x.loc,
                              param=x.param)
            return AV(merge_ids(va.ids, vb.ids))
        if o in ('+', '-'):
            # pointers held in integer variables (Ghidra's int): the address value from the evaluated sides
            for x, y in ((va, vb), (vb, va)):
                if x.ptr is not None and (o == '+' or x is va):
                    if y.const is not None:
                        return AV(ptr=norm(x.ptr[0], x.ptr[1] + (y.const if o == '+' else -y.const)), unit=x.unit)
                    for kind, (src, conf) in y.ids.items():
                        self.site(kind, line, 'index', 'index into %s: %s' % (
                            self.place_text(('ptr',) + tuple(x.ptr)), src), conf)
                    return AV(ptr=x.ptr)
            if o == '+':
                for x, y, xe in ((va, vb, a), (vb, va, b)):
                    if y.const is not None and not x.ids and x.const is None:
                        for kind, tb in K.TEXT_BASES.items():
                            if y.const in tb:
                                self.site(kind, line, 'text', 'message %s + %s: the %s (the value is not traced to an '
                                          'id)' % (hx(y.const), expr_text(xe), tb[y.const]), 'low')
            for x, y in ((va, vb), (vb, va)):
                if x.ids and y.const is not None:
                    c = y.const if (o == '+' or x is va) else None
                    out = AV()
                    for kind, (src, conf) in x.ids.items():
                        tb = K.TEXT_BASES.get(kind, {})
                        if o == '+' and c in tb:
                            self.site(kind, line, 'text', 'message %s + %s: the %s' % (hx(c), src, tb[c]), conf)
                            continue
                        if o == '+' and c is not None and 0x380 <= c <= 0x3FF and kind == 'battles':
                            self.site(kind, line, 'flag', 'flag 0x%X + %s' % (c, src), conf)
                            continue
                        self.site(kind, line, 'arith', '%s %s %s' % (src, o, hx(y.const)), conf)
                        out.ids[kind] = ('%s %s %s' % (src, o, hx(y.const)), conf)
                    return out
            # an id plus a computed value: an index computation keeps the id (p + id * k is handled above), a sum of
            # two values is a computed value
            return AV()
        if o in ('*', '/', '%', '<<', '>>', '|', '^'):
            for x, y in ((va, vb), (vb, va)):
                if x.ids and y.const is not None:
                    for kind, (src, conf) in x.ids.items():
                        self.site(kind, line, 'arith', '%s %s %s' % (src, o, hx(y.const)), conf)
                    if o in ('*', '<<'):
                        return AV(ids=dict(x.ids))
                    return AV(ids={k: ('%s %s %s' % (s, o, hx(y.const)), c) for k, (s, c) in x.ids.items()})
            return AV()
        return AV()

    def compare(self, o, va, vb, a, b, line):
        for x, y, ye, xe in ((va, vb, b, a), (vb, va, a, b)):
            for kind, (src, conf) in x.ids.items():
                if y.const is not None:
                    mean = K.NOTABLE.get(kind, {}).get(y.const, '')
                    oo = o if x is va else _flip(o)
                    sk = 'range' if o in CMP_REL else 'compare'
                    self.site(kind, line, sk, '%s %s %s%s' % (src, oo, hx(y.const), (': ' + mean) if mean else ''),
                              conf)
                elif kind in y.ids:
                    if x is va:
                        self.site(kind, line, 'compare', '%s %s %s' % (src, o, y.ids[kind][0]), weaker(conf, y.ids[kind][1]))
                else:
                    oo = o if x is va else _flip(o)
                    self.site(kind, line, 'range' if o in CMP_REL else 'compare',
                              '%s %s %s' % (src, oo, expr_text(ye)), weaker(conf, 'medium'))
                    if o in CMP_EQ and conf == 'high' and solid(src, conf):
                        # the other side holds the same kind (a list of ids compared with the id)
                        if y.loc is not None and y.loc[0] in ('field', 'abs', 'glob', 'hold', 'absidx', 'CTAB', 'tbl'):
                            self.F.learn_storage(y.loc, kind, 'compared with %s' % src, 'low',
                                                 '%s:%d' % (self.fu.rel, line), None)
                        if ye.op == 'index' and ye.args[0].op == 'id':
                            self._learn_ctab(ye.args[0].v, kind, 'compared with %s' % src, line)

    def _learn_ctab(self, name, kind, why, line):
        for t in self.fu.tables:
            if t.name == name:
                key = ('CTAB', self.fu.rel, name)
                d = self.F.ctab_kinds[key]
                if kind not in d:
                    d[kind] = ('the C table %s (%s:%d)' % (name, self.fu.rel, t.line), 'low')
                    self.F.changed += 1
                    self.F.learn_storage(key, kind, 'the C table %s: %s' % (name, why), 'low',
                                         '%s:%d' % (self.fu.rel, line), None)

    # ------------------------------------------------------------------ calls
    def resolve_callee(self, c):
        """(address or None, [FnRef], name, hint module)."""
        name, addr, hint = None, None, None
        if c.op == 'id':
            name = c.v
            rs = self.p.by_name.get(name, [])
            if rs:
                same = [r for r in rs if r.file is self.fu]
                if same:
                    return same[0].func.addr, same, name, None
                disc = [r for r in rs if r.disc == self.fu.disc or r.area == 'engine']
                return rs[0].func.addr, (disc or rs)[:1], name, None
            if name in self.fu.aliases:
                addr = self.fu.aliases[name]
                m = re.match(r'(x\d{3})_', name)
                hint = m.group(1).upper() if m else None
            elif name in self.env and self.env[name].fn is not None:
                f = self.env[name].fn
                if isinstance(f, int):
                    addr = f
        elif c.op == 'callf':
            addr = c.v
        else:
            # (*(code *)0x...)(..), ((T (*)())0x...)(..)
            x = c
            while x.op in ('cast', 'unary') and x.args:
                if x.op == 'unary' and x.v not in ('*',):
                    break
                x = x.args[0]
            if x.op == 'num' and x.v is not None:
                addr = x.v
            elif x.op == 'callf':
                addr = x.v
            elif x.op == 'id':
                return self.resolve_callee(x)
        if addr is None:
            return None, [], name, hint
        targets = [addr]
        if addr in self.p.stubs:
            cand = sorted(self.p.stubs[addr])
            if hint:
                h = [t for t in cand if t[1] == hint]
                cand = h or cand
            targets = [t[0] for t in cand] + [addr]
        refs = []
        for t in targets:
            rs = self.p.by_addr.get(t, [])
            if not rs:
                continue
            same = [r for r in rs if r.file is self.fu]
            if same:
                refs = same
                break
            eng = [r for r in rs if r.area == 'engine' and (not hint or r.module == hint)]
            lib = [r for r in rs if r.disc == self.fu.disc and r.area == 'scene library']
            if eng:
                refs = eng[:1]
                break
            if lib:
                refs = lib[:1]
                break
        real = targets[0]
        return real, refs, name or self.p.names.get(real) or self.p.names.get(addr), hint

    def ev_call(self, e):
        c = e.args[0]
        args = e.args[1:]
        addr, refs, name, hint = self.resolve_callee(c)
        if c.op not in ('id', 'callf'):
            self.ev(c)
        avs = [self.ev(a) for a in args]
        cname = name or (hx(addr) if addr is not None else expr_text(c))
        seed = None
        for a in ([addr] if addr is not None else []) + [r.func.addr for r in refs if r.func.addr]:
            if a in K.FUNCS:
                seed = K.FUNCS[a]
                break
        ref = refs[0] if refs else None
        line = e.line
        out = AV()
        # message arguments
        if addr in K.TEXT_ARG_SET or (ref and ref.func.addr in K.TEXT_ARG_SET) or name in K.TEXT_ARG_SET_NAMES                 or (name or '').endswith('_msg_arg_set'):
            if len(avs) >= 2 and avs[1].const in K.TEXT_ARG_TYPES:
                kind = K.TEXT_ARG_TYPES[avs[1].const]
                v = avs[0]
                src = v.ids[kind][0] if kind in v.ids else (('the constant ' + hx(v.const)) if v.const is not None else expr_text(args[0]))
                conf = v.ids[kind][1] if kind in v.ids else ('high' if v.const is not None else 'medium')
                self.site(kind, line, 'text', 'message argument type %d (%s) = %s' % (avs[1].const, kind, src), conf)
                if kind == 'characters' and v.const is not None and v.const > 59:
                    self.site('monsters', line, 'text', 'message argument type 1 = the constant %s (a monster)' % hx(v.const), conf)
                if kind not in v.ids and v.const is None:
                    self.mark_back(args[0], v, kind, 'is a message argument of type %d' % avs[1].const, 'medium', line)
            return out
        if addr in K.TEXT_ARG_TAKE or (ref and ref.func.addr in K.TEXT_ARG_TAKE):
            if avs and avs[0].const in K.TEXT_ARG_TYPES:
                kind = K.TEXT_ARG_TYPES[avs[0].const]
                out.ids[kind] = ('message argument type %d' % avs[0].const, 'high')
                self.site(kind, line, 'text', 'takes message argument type %d (%s)' % (avs[0].const, kind), 'high')
            return out
        # flags made from a battle id
        if addr in K.FLAG_FUNCS or (ref and ref.func.addr in K.FLAG_FUNCS):
            if args:
                const, terms = self.linear(args[0])
                for kind, base, what in K.FLAG_BASES:
                    if base <= const <= base + 0x7F:
                        if not terms:
                            self.site(kind, line, 'flag', '%s: immediate flag %s (%s %s)' % (cname, hx(const), kind[:-1], hx(const - base)), 'medium')
                        elif len(terms) == 1 and terms[0][1] == 1 and const == base:
                            tv = self.ev(terms[0][0])
                            src = tv.ids[kind][0] if kind in tv.ids else expr_text(terms[0][0])
                            self.site(kind, line, 'flag', '%s(%s + %s): %s' % (cname, hx(base), src, what), 'medium')
                            if kind not in tv.ids:
                                self.mark_back(terms[0][0], tv, kind, 'makes the flag %s' % what, 'medium', line)
            return out
        for i, (ae, av) in enumerate(zip(args, avs)):
            pk = {}
            for kd in K.seed_kinds(seed, i):
                pk[kd] = ('high', 'parameter %d of %s' % (i, cname))
            if ref is not None:
                for kind, (d, conf) in self.F.param_need.get((ref.key, i), {}).items():
                    pk.setdefault(kind, (conf, d))
            # what the argument carries
            for kind, (src, conf) in av.ids.items():
                self.site(kind, line, 'pass', 'passes %s to %s (argument %d)%s' % (
                    src, cname, i + 1, '' if kind in pk else ''), conf)
                if ref is not None and kind not in pk and ': gets ' not in src and conf != 'low':
                    # one hop only: a value carried in from a caller is not carried on again
                    self.F.learn_param(ref.key, i, kind, 'parameter %d of %s: gets %s' % (i, ref.func.name, src),
                                       weaker(conf, 'medium'))
            for kind, (pconf, pd) in pk.items():
                if kind in av.ids:
                    continue
                if av.const is not None:
                    self.site(kind, line, 'immediate', '%s %s to %s (argument %d: %s)' % (
                        kind[:-1] if kind.endswith('s') else kind, hx(av.const), cname, i + 1, pd), pconf)
                else:
                    self.site(kind, line, 'pass', 'passes %s to %s (argument %d: %s)' % (
                        expr_text(ae), cname, i + 1, pd), weaker(pconf, 'medium'))
                    self.mark_back(ae, av, kind, 'reaches %s' % pd, weaker(pconf, 'medium'), line)
            # a structure pointer with a constant size beside it: a block copy or clear covering its id fields
            if av.ptr is not None and isinstance(av.ptr[0], str) and av.ptr[0] in FIRST_FIELD:
                reg, off = av.ptr
                for j, o in enumerate(avs):
                    if j != i and o.const is not None and 8 <= o.const <= 0x1000 and off <= FIRST_FIELD[reg] < off + o.const:
                        copyish = bool(re.search(r'cop|cpy|move|mov|fill|clear|set|save|load|zero', cname or '', re.I))
                        for kind, fields in REGION_KINDS[reg].items():
                            self.site(kind, line, 'cover', 'passes %s +0x%X with the size %s to %s (a block covering its '
                                      '%s: %s)' % (K.REGIONS[reg][0], off, hx(o.const), cname, kind, fields),
                                      'medium' if copyish else 'low', None, ('field', reg, off))
                        break
            # pointers into structures passed on
            if ref is not None and av.ptr is not None and isinstance(av.ptr[0], str) and av.ptr[1] == 0:
                k2 = (ref.key, i)
                if self.F.param_region.get(k2) is None:
                    self.F.param_region[k2] = av.ptr[0]
                    self.F.changed += 1
            # out arrays
            if seed and i in seed.get('out', {}):
                self.site(seed['out'][i], line, 'pass', 'passes %s for %s to fill with %s ids (argument %d)' % (
                    expr_text(ae), cname, seed['out'][i], i + 1), 'high')
                n = _base_name(ae) if ae.op in ('id', 'unary', 'cast') else None
                if n:
                    self.arrays[n] = seed['out'][i]
        # the result
        if seed:
            if 'ret' in seed:
                out.ids[seed['ret']] = ('the result of %s' % cname, 'high')
            for dk in K.seed_derived_rets(seed):
                out.ids.setdefault(dk, ('the result of %s (derived key)' % cname, 'high'))
            if 'ret_region' in seed:
                out.ptr = (seed['ret_region'], 0)
                if seed['ret_region'] == 'REC' and avs:
                    a0 = avs[0]
                    if a0.const is not None:
                        out.unit = 'char' if a0.const < 0x80 else 'mon'
                    elif args[0].op == 'id' and args[0].v in self.bounds and self.bounds[args[0].v] < 0x80:
                        out.unit = 'char'
        if ref is not None:
            for kind, (d, conf) in self.F.ret_kinds.get(ref.key, {}).items():
                out.ids.setdefault(kind, ('the result of %s' % cname, conf))
            reg = self.F.ret_region.get(ref.key)
            if reg and out.ptr is None:
                out.ptr = (reg, 0)
        return out


FIRST_FIELD = {}
REGION_KINDS = collections.defaultdict(dict)
for _f in K.FIELDS:
    _reg, _off, _w, _cnt, _str, _kind, _what = _f[:7]
    if 'OPT_' in _what:
        continue
    FIRST_FIELD[_reg] = min(FIRST_FIELD.get(_reg, 0x10000), _off)
    _d = REGION_KINDS[_reg]
    _d[_kind] = (_d[_kind] + ', ' if _kind in _d else '') + '+0x%X' % _off


def _assigned(e, out):
    if not isinstance(e, C.E):
        return
    if e.op == 'assign' and e.args[0].op == 'id':
        out.add(e.args[0].v)
    if e.op in ('unary', 'post') and e.v in ('++', '--') and e.args[0].op == 'id':
        out.add(e.args[0].v)
    for a in e.args:
        _assigned(a, out)


def _assigned_stmt(s, out):
    if s is None:
        return
    for x in (s.e, s.init, s.step):
        _assigned(x, out)
    if s.kind == 'decl':
        for d in s.decls:
            out.add(d[0])
    for x in (s.a, s.b, s.body):
        _assigned_stmt(x, out)
    for x in s.items:
        _assigned_stmt(x, out)


def loop_vars(s):
    out = set()
    _assigned(s.step, out)
    _assigned_stmt(s.body, out)
    return out


def norm(reg, off):
    """An offset inside an array of structures, back into one element."""
    if isinstance(reg, str) and reg in K.REGIONS and K.REGIONS[reg][1] and not 0 <= off < K.REGIONS[reg][1]:
        off %= K.REGIONS[reg][1]
    return (reg, off)


def solid(src, conf):
    """A source good enough to learn from: not itself learnt, not carried in from a caller."""
    return conf != 'low' and 'found in code' not in src and ': gets ' not in src and \
        'the local array' not in src and 'compared with' not in src


def _base_name(e):
    while e.op in ('cast', 'unary') and e.args:
        if e.op == 'unary' and e.v not in ('&', '*'):
            break
        e = e.args[0]
    return e.v if e.op == 'id' else None


def _flip(o):
    return {'<': '>', '>': '<', '<=': '>=', '>=': '<='}.get(o, o)


def _fold(o, a, b):
    if o == '+':
        return a + b
    if o == '-':
        return a - b
    if o == '*':
        return a * b
    if o == '/':
        return int(a / b)
    if o == '%':
        return a % b
    if o == '<<':
        return a << b
    if o == '>>':
        return a >> b
    if o == '&':
        return a & b
    if o == '|':
        return a | b
    if o == '^':
        return a ^ b
    if o in ('==', '!=', '<', '<=', '>', '>='):
        return int(eval('%d %s %d' % (a, o, b)))
    raise ValueError(o)


def expr_text(e, depth=0):
    """A short C text of an expression (for the reports)."""
    if e is None:
        return ''
    if depth > 6:
        return '...'
    op = e.op
    if op == 'num':
        return hx(e.v)
    if op == 'id':
        return e.v
    if op == 'str':
        return '"..."'
    if op == 'callf':
        return 'CALLF(%s)' % hx(e.v)
    if op == 'call':
        return '%s(%s)' % (expr_text(e.args[0], depth + 1), ', '.join(expr_text(a, depth + 1) for a in e.args[1:]))
    if op == 'index':
        return '%s[%s]' % (expr_text(e.args[0], depth + 1), expr_text(e.args[1], depth + 1))
    if op == 'member':
        return '%s%s%s' % (expr_text(e.args[0], depth + 1), e.v[0], e.v[1])
    if op == 'unary':
        return '%s%s' % (e.v, expr_text(e.args[0], depth + 1))
    if op == 'post':
        return '%s%s' % (expr_text(e.args[0], depth + 1), e.v)
    if op == 'cast':
        return '(%r)%s' % (e.v, expr_text(e.args[0], depth + 1))
    if op == 'bin':
        return '(%s %s %s)' % (expr_text(e.args[0], depth + 1), e.v, expr_text(e.args[1], depth + 1))
    if op == 'cond':
        return '(%s ? %s : %s)' % tuple(expr_text(a, depth + 1) for a in e.args)
    if op == 'assign':
        return '%s %s %s' % (expr_text(e.args[0], depth + 1), e.v, expr_text(e.args[1], depth + 1))
    if op == 'comma':
        return ', '.join(expr_text(a, depth + 1) for a in e.args)
    return '?'


def collect_cases(s, out):
    if s is None:
        return
    if s.kind == 'case' and isinstance(s.e, C.E):
        if s.e.op == 'num' and s.e.v is not None:
            out.append(s.e.v)
    if s.kind == 'block':
        for x in s.items:
            collect_cases(x, out)
    elif s.kind == 'if':
        collect_cases(s.a, out)
        collect_cases(s.b, out)


def prepare(items, typedefs):
    """Token lists in statements parsed into expression trees, once."""
    out = []
    for s in items:
        p = _prep(s, typedefs)
        if p is not None:
            out.append(p)
    return out


def _prep(s, td):
    if s is None:
        return None
    k = s.kind
    if k in ('expr', 'return', 'case'):
        s.e = C.parse_expr(s.e, td) if isinstance(s.e, list) else s.e
    elif k == 'decl':
        nd = []
        for name, ti, init, arr in s.decls:
            if init is not None and isinstance(init, list):
                if init and init[0].v == '{':
                    init = [init]               # an initializer list: kept as a list (skipped)
                else:
                    init = C.parse_expr(init, td)
            nd.append((name, ti, init, arr))
        s.decls = nd
    elif k == 'if':
        s.e = C.parse_expr(s.e, td) if isinstance(s.e, list) else s.e
        s.a = _prep(s.a, td)
        s.b = _prep(s.b, td)
    elif k == 'loop':
        s.e = C.parse_expr(s.e, td) if isinstance(s.e, list) else s.e
        s.init = C.parse_expr(s.init, td) if isinstance(s.init, list) else s.init
        if isinstance(s.init, list):
            s.init = None
        s.step = C.parse_expr(s.step, td) if isinstance(s.step, list) else s.step
        s.body = _prep(s.body, td)
    elif k == 'switch':
        s.e = C.parse_expr(s.e, td) if isinstance(s.e, list) else s.e
        s.body = _prep(s.body, td)
    elif k == 'block':
        s.items = [x for x in (_prep(y, td) for y in s.items) if x is not None]
    return s


# --------------------------------------------------------------------------------------------------------- driver
def analyse(prog, rounds=4, log=print, facts=None):
    F = facts or Facts(prog)
    sites = []
    for r in range(rounds):
        F.changed = 0
        sites = []
        for ref in prog.refs:
            try:
                Walker(prog, F, ref, sites).run()
            except RecursionError:
                log('  recursion limit in %s %s' % (ref.file.rel, ref.func.name))
        log('  round %d: %d sites, %d new facts' % (r + 1, len(sites), F.changed))
        if F.changed == 0:
            break
    sites.extend(placed_data_sites(prog))
    return F, sites


def placed_data_sites(prog):
    """C data placed at a Saturn address (DATA_AT) inside a structure array or an id table: the data of one id."""
    out = []
    for fu in prog.files:
        for t in fu.tables:
            a = t.addr
            if a is None:
                continue
            hits = []
            for ent in K.ARRAYS:
                b, stride, count, reg, ikind, src = ent[:6]
                if b <= a < b + stride * count and len(ent) == 6:
                    n, off = divmod(a - b, stride)
                    if ikind:
                        hits.append((ikind, 'C data placed in %s %s of id %s (+0x%X)' % (K.REGIONS[reg][0], hx(b), hx(n), off)))
                    for (freg, foff, fw, cnt, st, kind, what, s2) in K.FIELDS:
                        size = ((t.type.width if t.type else 1) or 1) * ((t.dims[0] or 1) if t.dims else 1)
                        if freg == reg and foff < off + size and off < foff + fw + (cnt - 1) * st:
                            hits.append((kind, 'C data placed over %s +0x%X (%s)' % (K.REGIONS[reg][0], foff, what)))
            for (b, ent, count, kind, what, mod, src) in K.INDEXED:
                if b <= a < b + ent * count:
                    hits.append((kind, 'C data placed in %s %s at entry %s' % (mod, what, hx((a - b) // ent))))
            for (b, ent, count, foff, fw, kind, what, mod, src) in K.HOLDING:
                if b <= a < b + ent * count:
                    hits.append((kind, 'C data placed in %s %s (its entries are ids)' % (mod, what)))
            for kind, what in hits:
                s = Site()
                s.kind, s.file, s.line, s.func, s.addr = kind, fu.rel, t.line, t.name, a
                s.site, s.what, s.conf, s.width, s.loc = 'data', what, 'high', None, ('abs', a)
                s.switch = fu.switch_at.get(t.line, '')
                s.module, s.disc, s.area = fu.module, fu.disc, fu.area
                out.append(s)
    return out
