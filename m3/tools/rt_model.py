"""The switches' model of the game C for the runtime-switch survey and transform (P8; m3/tools/rt_switch.py,
rt_transform.py): every file's scan (rt_cscan.py), which macros are derived from switches as each file sees them, and
which conditionals are switch conditionals.

A switch is an OPT_<NAME> that options.h (or a registry header) defines with `#ifndef OPT_X / #define OPT_X value`.
A derived macro is one whose definition names a switch or another derived macro, or that is defined inside a switch
conditional. A file sees its own definitions, those of what it includes (transitively) and those of the .c files of
its compile (a main file and the .c parts it includes). A macro's body is read where it is used (the preprocessor's
rule), so derivation is per file over the definitions it sees.
"""
import os, re, collections
import rt_cscan as cs

SKIP_DIRS = {'drv68k'}                 # the 68000 sound driver's C: runtime/audio/drv builds it (its FIX_SND switches)
NOT_DERIVED = {'OPT'}                  # OPT(X): already the runtime flag under PLATFORM_PC (options.h)


def switch_defaults(root):
    """{NAME: default} of every switch: options.h's and the registry headers' `#ifndef OPT_X / #define OPT_X v`"""
    out = {}
    inc = os.path.join(root, 'decomp', 'include')
    for f in sorted(os.listdir(inc)):
        if not f.endswith('.h'): continue
        t = open(os.path.join(inc, f), encoding='utf-8', errors='replace').read()
        # (the #ifndef's comment may run on over more lines before the #define: options.h's MENU_DIFFICULTY, 26 Nov 2026)
        for m in re.finditer(r'^#ifndef OPT_(\w+)[^\n]*\n(?:(?!#)[^\n]*\n)*?#define OPT_\1\s+(\S+)', t, re.M):
            out[m.group(1)] = int(m.group(2), 0)
    return out


def c_files(root, skip=SKIP_DIRS):
    dec = os.path.join(root, 'decomp')
    out = []
    for d, ds, fs in os.walk(dec):
        ds[:] = sorted(x for x in ds if x not in skip and x != 'presets')
        for f in sorted(fs):
            if f.endswith(('.c', '.h')): out.append(os.path.normpath(os.path.join(d, f)))
    return out


class Def:
    __slots__ = ('file', 'line', 'name', 'params', 'body', 'groups', 'ids', 'opts', 'paste')

    def __init__(self, file, line, name, params, body, groups):
        self.file, self.line, self.name, self.params, self.body, self.groups = file, line, name, params, body, groups
        b = cs.blank(body)
        self.ids = set(cs.idents(b))
        self.opts = {t[4:] for t in self.ids if t.startswith('OPT_')}
        self.paste = bool(params) and re.search(r'\bOPT_\w*##', b) is not None

    def switch_groups(self):
        return [g for g in self.groups if g.switch]


class Model:
    """the switches, the derived macros per file and every file's scan"""

    def __init__(self, root, files=None, inc_dirs=None, fixed=()):
        self.root = root
        self.dec = os.path.normpath(os.path.join(root, 'decomp'))
        self.inc_dirs = {os.path.normpath(k): [os.path.normpath(x) for x in v] for k, v in (inc_dirs or {}).items()}
        # the switches the PC build keeps compile-time (fixed: their options.h value, everywhere; m3/tools/rt_hand.json)
        self.fixed = set(fixed)
        self.defaults = {k: v for k, v in switch_defaults(root).items() if k not in self.fixed}
        self.optnames = {'OPT_' + n for n in self.defaults}
        self.files = files or c_files(root)
        self.text = {f: open(f, encoding='utf-8', errors='replace').read() for f in self.files}
        self._visibility()
        self.scans = {f: cs.FileScan(t) for f, t in self.text.items()}
        self.defs = collections.defaultdict(list)
        for f, s in self.scans.items():
            for (line, name, params, body, groups, ctx, func) in s.defines:
                if name in self.optnames or name in NOT_DERIVED or name[4:] in self.fixed: continue
                self.defs[f].append(Def(f, line, name, params, body, groups))
        self._vdefs = {}
        self._ids_memo = {}
        self.derived = {f: {} for f in self.files}       # file -> {name: switches it reaches there}
        self.cur = None
        for _ in range(10):
            for f in self.files: self.derived[f] = self._derive_file(f)
            changed = False
            for f in self.files:
                self.cur = f
                for g in self.scans[f].groups:
                    sw = self._is_switch(g)
                    if sw != g.switch: g.switch = sw; changed = True
            if not changed: break
        # today's arms: the first arm whose condition holds with every switch at its default
        for f in self.files:
            self.cur = f
            for g in self.scans[f].groups:
                if not g.switch: continue
                g.taken, got = [], False
                for a in g.arms:
                    v = True if a[0] == 'else' else bool(self.eval_default(self.cond_of(a[0], a[1])))
                    g.taken.append(v and not got)
                    got = got or v

    # ---- files and what they see ---------------------------------------------------------------------------------
    def resolve(self, f, name):
        d = os.path.dirname(f)
        for base in [d] + self.inc_dirs.get(f, []) + [os.path.join(self.dec, 'include'), os.path.join(self.dec, 's3', 'scenes'),
                                                       os.path.join(self.dec, 's3'), os.path.join(self.dec, 's3', 'effect')]:
            p = os.path.normpath(os.path.join(base, name))
            if p in self.text: return p
        return None

    def _visibility(self):
        inc = {}
        for f, t in self.text.items():
            inc[f] = [p for p in (self.resolve(f, m) for m in re.findall(r'^\s*#\s*include\s+"([^"]+)"', t, re.M)) if p]
        memo = {}

        def closure(f):
            if f in memo: return memo[f]
            seen, todo = set(), [f]
            while todo:
                x = todo.pop()
                if x in seen: continue
                seen.add(x)
                todo += inc[x]
            memo[f] = seen
            return seen
        fam = {}
        for f in self.files:
            if f.endswith('.c'):
                parts = closure(f)
                for p in parts:
                    if p.endswith('.c'): fam.setdefault(p, set()).update(parts)
        self.vis = {f: closure(f) | fam.get(f, set()) for f in self.files}
        self.includes = inc

    def vdefs(self, f):
        """{name: [Def]} of every definition f sees"""
        if f not in self._vdefs:
            d = collections.defaultdict(list)
            for x in self.vis[f]:
                for df in self.defs.get(x, ()): d[df.name].append(df)
            self._vdefs[f] = d
        return self._vdefs[f]

    def _derive_file(self, f):
        vd = self.vdefs(f)
        reach = {}
        # the definitions that can be derived: a switch named, a token pasted onto OPT_, or under a switch conditional
        cand = [d for ds in vd.values() for d in ds]
        sw = set(self.defaults)
        gsw = {}                                         # (the def's file, group) -> its switches, once a pass
        changed = True
        while changed:
            changed = False
            for d in cand:
                r = d.opts & sw
                for t in d.ids:
                    if t in reach and t != d.name: r = r | reach[t]
                if d.paste: r = r | {'*'}
                for g in d.groups:
                    if g.switch:
                        k = (d.file, id(g))
                        if k not in gsw: gsw[k] = self._group_sw(d.file, g)
                        r = r | gsw[k]
                if r and not r <= reach.get(d.name, set()):
                    reach[d.name] = reach.get(d.name, set()) | r
                    changed = True
        return reach

    def _group_sw(self, f, g):
        out = set()
        for a in g.arms: out |= self._cond_sw(f, a[1] if a[0] not in ('ifdef', 'ifndef') else a[1].split()[0] if a[1].split() else '')
        return out

    def _cond_ids(self, cond):
        r = self._ids_memo.get(cond)
        if r is None: r = self._ids_memo[cond] = cs.idents(cs.blank(cond))
        return r

    def _cond_sw(self, f, cond):
        out = set()
        d = self.derived[f]
        for t in self._cond_ids(cond):
            if t in self.optnames: out.add(t[4:])
            elif t in d: out |= d[t]
        return out

    def _is_switch(self, g):
        for a in g.arms:
            if a[0] == 'else': continue
            c = a[1].split()[0] if a[0] in ('ifdef', 'ifndef') and a[1].split() else a[1]
            if self.names_in(cs.blank(c)): return True
        return False

    # ---- conditions --------------------------------------------------------------------------------------------
    @staticmethod
    def cond_of(kw, cond):
        if kw == 'ifdef': return f'defined({cond.split()[0]})'
        if kw == 'ifndef': return f'!defined({cond.split()[0]})'
        return cond

    def cond_switches(self, cond, f=None):
        return self._cond_sw(f or self.cur, cond)

    def names_in(self, text, f=None):
        """the switch and derived names text names (in file f)"""
        d = self.derived[f or self.cur]
        return [t for t in cs.idents(text) if t in self.optnames or t in d]

    def eval_default(self, cond, depth=0, values=None):
        """a condition's value with the switches at values (default: their defaults), derived macros expanded; any
        other name 0 (PLATFORM_PC 1)"""
        vals = values if values is not None else self.defaults
        c = cs.blank(cond)
        c = re.sub(r'\bdefined\s*\(\s*(\w+)\s*\)|\bdefined\s+(\w+)',
                   lambda m: '1' if self._is_defined(m.group(1) or m.group(2)) else '0', c)

        def val(m):
            t = m.group(0)
            if t in self.optnames: return str(vals.get(t[4:], self.defaults[t[4:]]))
            if t in self.derived[self.cur] and depth < 8:
                body = self.default_body(t)
                if body is not None:
                    try: return '(%d)' % int(self.eval_default(body, depth + 1, values))
                    except Exception: return '0'
            if t == 'PLATFORM_PC': return '1'
            return '0'
        c = re.sub(r'[A-Za-z_]\w*', val, c)
        c = re.sub(r'(?<=[0-9a-fA-F])[uUlL]+\b', '', c)
        c = c.replace('&&', ' and ').replace('||', ' or ')
        c = re.sub(r'!(?!=)', ' not ', c)
        c = c.replace('/', '//')
        try:
            return eval(c, {'__builtins__': {}}, {})
        except Exception:
            return 0

    def _is_defined(self, name):
        if name in self.optnames or name == 'PLATFORM_PC': return True
        return name in self.vdefs(self.cur)

    def default_body(self, name):
        """a derived object-like macro's body as the current file sees it (a definition outside switch conditionals,
        or the first)"""
        ds = [d for d in self.vdefs(self.cur).get(name, ()) if d.params is None]
        plain = [d for d in ds if not d.switch_groups()]
        if plain: return plain[0].body
        return ds[0].body if ds else None
