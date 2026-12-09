"""The switches' model of the game C for the runtime-switch survey and transform (P8; m3/tools/rt_switch.py,
rt_transform.py): every file's scan (rt_cscan.py), which macros are derived from switches as each file sees them, and
which conditionals are switch conditionals.

A switch is an OPT_<NAME> that options.h (or a registry header) defines with `#ifndef OPT_X / #define OPT_X value`, or
one of the builder's own defines the PC takes as a switch (BUILDER_SWITCHES: BANK_SYNC, read as OPT_BANK_SYNC).
options.h's implications (a block that sets a switch from others: `#if OPT_A && !OPT_B / #undef OPT_B / #define OPT_B 1`)
are read by implications(): the PC applies them to the runtime flags at start-up, and any other redefinition of a switch
stops the build.
A derived macro is one whose definition names a switch or another derived macro, or that is defined inside a switch
conditional. A file sees its own definitions, those of what it includes (transitively) and those of the .c files of
its compile (a main file and the .c parts it includes). A macro's body is read where it is used (the preprocessor's
rule), so derivation is per file over the definitions it sees.
"""
import os, re, collections
import rt_cscan as cs

SKIP_DIRS = {'drv68k'}                 # the 68000 sound driver's C: runtime/audio/drv builds it (its FIX_SND switches)
NOT_DERIVED = {'OPT'}                  # OPT(X): already the runtime flag under PLATFORM_PC (options.h)
# (sync, 29 Nov 2026) the builder's own defines the generic program takes as runtime switches: SF3Sync's builder passes
# them per build (-DBANK_SYNC=1: the all-in-one with the Synchronology, banks_build.py BANKS_SYNC), a header gives the
# default (banks.h `#ifndef BANK_SYNC / #define BANK_SYNC 0`). The model reads each as OPT_<NAME> (the build's copy names it
# so: rename()), so its sites follow sf3_opt_<NAME> as options.h's switches' do, `--opt NAME` sets it, and an install's
# switches.txt names it as the others (tools/installer/banks.py takes it from the builder's stage flags)
BUILDER_SWITCHES = ('BANK_SYNC',)


def builder_defaults(root):
    """{NAME: default} of BUILDER_SWITCHES the export's headers give (`#ifndef NAME / #define NAME v`); a name the
    export doesn't have is left out (an older export: no switch)"""
    out = {}
    inc = os.path.join(root, 'decomp', 'include')
    for f in sorted(os.listdir(inc)):
        if not f.endswith('.h'): continue
        t = open(os.path.join(inc, f), encoding='utf-8', errors='replace').read()
        for n in BUILDER_SWITCHES:
            m = re.search(r'^#ifndef %s[^\n]*\n(?:(?!#)[^\n]*\n)*?#define %s\s+(\S+)' % (n, n), t, re.M)
            if m and n not in out: out[n] = int(m.group(1), 0)
    return out


def rename(text, names):
    """the builder switches NAMES as OPT_<NAME> (whole words: OPT_BANK_SYNC and BANKS_SYNC stay)"""
    for n in names:
        if n in text: text = re.sub(r'\b%s\b' % n, 'OPT_' + n, text)
    return text


def switch_defaults(root):
    """{NAME: default} of every switch: options.h's and the registry headers' `#ifndef OPT_X / #define OPT_X v`, and the
    builder's defines taken as switches (BUILDER_SWITCHES)"""
    out = {}
    inc = os.path.join(root, 'decomp', 'include')
    for f in sorted(os.listdir(inc)):
        if not f.endswith('.h'): continue
        t = open(os.path.join(inc, f), encoding='utf-8', errors='replace').read()
        # (the #ifndef's comment may run on over more lines before the #define: options.h's MENU_DIFFICULTY, 26 Nov 2026)
        for m in re.finditer(r'^#ifndef OPT_(\w+)[^\n]*\n(?:(?!#)[^\n]*\n)*?#define OPT_\1\s+(\S+)', t, re.M):
            out[m.group(1)] = int(m.group(2), 0)
    for n, v in builder_defaults(root).items():
        if n in out: raise SystemExit(f'rt_model: {n} is both an options.h switch and a builder define')
        out[n] = v
    return out


REDEF = re.compile(r'^\s*#\s*(define|undef)\s+OPT_(\w+)(.*)$', re.S)


def _guard(g):
    """an include guard: `#ifndef X` / `#define X` ... `#endif`, one arm, X not a switch"""
    n = g.arms[0][1].split()[0] if g.arms[0][1].split() else ''
    return (g.arms[0][0] == 'ifndef' and len(g.arms) == 1 and not n.startswith('OPT_')
            and any(kw == 'define' and rest.split()[:1] == [n] for _, kw, rest in g.directives))


def implications(root, names=None):
    """(optimp, 8 Dec 2026) options.h's implications, in its order: the blocks that set a switch from others, which the
    Saturn's preprocessor reads after the defaults (`#if OPT_A && !OPT_B` / `#undef OPT_B` / `#define OPT_B 1` / `#endif`:
    A brings B; `#define OPT_B 0`: B off without A). On the PC the switches are runtime flags, so the program applies them
    once its switches are set (m3/build.py writes them into opts.cpp as sf3_opt_imply; p0/src/main.cpp calls it before
    the start-up checks) and the transform drops the blocks (rt_transform.FileT.implication_groups).
    [dict(line, arms=[(keyword, condition, [(target, value)])])], 1-based lines; conditions and values as written (comments
    blanked). Any other form stops the build (SystemExit), never left at the switches' defaults: a #define/#undef of a switch
    outside its own `#ifndef` default and these blocks, a block with anything else in it (code, nested conditionals, other
    directives, a define without its #undef), a block that names a switch options.h defines only further down, or an
    `#error` check above a block that reads a switch the block sets (the PC checks after the implications).
    NAMES: every switch (default: switch_defaults)."""
    p = os.path.join(root, 'decomp', 'include', 'options.h')
    if not os.path.exists(p): return []
    names = set(names if names is not None else switch_defaults(root))
    s = cs.FileScan(open(p, encoding='utf-8', errors='replace').read())
    B = s.blanked.split('\n')
    where = lambda i: f'decomp/include/options.h:{i + 1}'
    # where each switch gets its default (`#ifndef OPT_X` / `#define OPT_X v`)
    deflt = {}
    for g in s.groups:
        n = g.arms[0][1].split()[0] if g.arms[0][1].split() else ''
        if g.arms[0][0] == 'ifndef' and len(g.arms) == 1 and n.startswith('OPT_'): deflt.setdefault(n[4:], g.line)

    def check_names(text, i, what):
        for t in cs.idents(cs.blank(text)):
            if t == 'defined': continue
            if not t.startswith('OPT_') or t[4:] not in names:
                raise SystemExit(f'rt_model: {where(i)}: an implication whose {what} names `{t}`, not a switch: the PC '
                                 f'cannot apply it at run time (m3/tools/rt_model.py implications)')
            if deflt.get(t[4:], 1 << 30) > i:
                raise SystemExit(f'rt_model: {where(i)}: an implication names {t} before options.h gives its default: the '
                                 f'Saturn reads an undefined name there (0), the PC would read the flag')

    out = []
    for g in s.groups:
        if _guard(g): continue                                                     # (the include guard)
        red = [(ln, kw, rest) for ln, kw, rest in g.directives if kw in ('define', 'undef') and REDEF.match(B[ln])
               and REDEF.match(B[ln]).group(2) in names]
        if not red: continue
        n0 = g.arms[0][1].split()[0] if g.arms[0][1].split() else ''
        if g.arms[0][0] == 'ifndef' and len(g.arms) == 1 and all(kw == 'define' and rest.split()[:1] == [n0]
                                                                 for _, kw, rest in red): continue   # (its default)
        p_ = g.parent
        while p_ is not None:
            if not _guard(p_):
                raise SystemExit(f'rt_model: {where(g.line)}: an implication inside `#{p_.arms[0][0]} {p_.arms[0][1]}` '
                                 f'(line {p_.line + 1}): only top-level blocks are applied at run time')
            p_ = p_.parent
        bad = (g.children or any(''.join(t).strip() for t in g.arm_text) or len(red) != len(g.directives)
               or any(a[0] not in ('if', 'elif', 'else') for a in g.arms))
        if bad:
            raise SystemExit(f'rt_model: {where(g.line)}: a switch set inside `#{g.arms[0][0]} {g.arms[0][1].strip()}` with '
                             f'more than the implication form (`#if COND` / `#undef OPT_X` / `#define OPT_X value` ... '
                             f'/ `#endif`: no code, no nested conditional, no other directive)')
        arms = []
        for k, a in enumerate(g.arms):
            first, last = s.dir_end.get(a[2], a[2]) + 1, a[3]
            mine = [(ln, kw, REDEF.match(B[ln])) for ln, kw, rest in red if first <= ln <= last]
            sets = []
            for j in range(0, len(mine), 2):
                u, d = mine[j], mine[j + 1] if j + 1 < len(mine) else None
                if u[1] != 'undef' or d is None or d[1] != 'define' or d[2].group(2) != u[2].group(2) or \
                        re.match(r'\(', d[2].group(3)):
                    raise SystemExit(f'rt_model: {where(u[0])}: an implication arm must be `#undef OPT_X` then '
                                     f'`#define OPT_X value` for each switch it sets')
                val = ' '.join(' '.join(x.rstrip().rstrip('\\') for x in B[d[0]:s.dir_end.get(d[0], d[0]) + 1]).split())
                val = REDEF.match(val).group(3).strip()
                if not val: raise SystemExit(f'rt_model: {where(d[0])}: OPT_{d[2].group(2)} set to nothing')
                check_names(val, g.line, 'value')
                check_names('OPT_' + d[2].group(2), g.line, 'target')
                sets.append((d[2].group(2), val))
            if a[0] != 'else': check_names(a[1], g.line, 'condition')
            arms.append((a[0], ' '.join(cs.blank(a[1]).split()), sets))
        out.append(dict(line=g.line + 1, end=(g.end or g.line) + 1, arms=arms))
    # every #define/#undef of a switch in options.h: its default or one of these blocks
    inside = [(b['line'] - 1, b['end'] - 1) for b in out]
    for i, ln in enumerate(B):
        m = REDEF.match(ln)
        if not m or m.group(2) not in names or any(a <= i <= b for a, b in inside): continue
        if m.group(1) == 'define' and any(g.line < i <= (g.end or g.line) and g.arms[0][0] == 'ifndef' and len(g.arms) == 1
                                          and g.arms[0][1].split()[:1] == ['OPT_' + m.group(2)] for g in s.groups): continue
        raise SystemExit(f'rt_model: {where(i)}: `#{m.group(1)} OPT_{m.group(2)}` outside its #ifndef default and options.h\'s '
                         f'implication blocks: the PC cannot follow it at run time (m3/tools/rt_model.py implications)')
    # an #error check above a block, on a switch the block sets: the Saturn checks the value before it, the PC after
    for g in s.groups:
        if not any(kw == 'error' for _, kw, _ in g.directives): continue
        conds = ' '.join(a[1] for a in g.arms)
        p_ = g.parent
        while p_ is not None:
            if not _guard(p_): conds += ' ' + ' '.join(a[1] for a in p_.arms)
            p_ = p_.parent
        read = {t[4:] for t in cs.idents(cs.blank(conds)) if t.startswith('OPT_')}
        for b in out:
            hit = read & {t for _, _, sets in b['arms'] for t, _ in sets}
            if b['line'] - 1 > g.line and hit:
                raise SystemExit(f'rt_model: {where(g.line)}: the #error check reads {", ".join(sorted(hit))}, which the '
                                 f'implication at line {b["line"]} sets after it; the PC applies the implications before its '
                                 f'checks (sf3_opt_imply, then sf3_opt_conflict): move the check below the block')
    return out


def imply_c(text):
    """an implication's condition or value as C over the runtime flags (defined(OPT_X) is 1: every switch has a default)"""
    t = re.sub(r'\bdefined\s*\(\s*OPT_\w+\s*\)|\bdefined\s+OPT_\w+', '1', ' '.join(cs.blank(text).split()))
    return '(' + re.sub(r'\bOPT_(\w+)', r'sf3_opt_\1', t) + ')'


def imply_values(values, imps):
    """{NAME: value} with the implications applied in order (options.h's preprocessor reading, the switches at values)"""
    v = dict(values)

    def ev(e):
        e = re.sub(r'\bdefined\s*\(\s*OPT_\w+\s*\)|\bdefined\s+OPT_\w+', '1', e)
        e = re.sub(r'\bOPT_(\w+)', lambda m: str(v.get(m.group(1), 0)), e)
        e = re.sub(r'(?<=[0-9a-fA-F])[uUlL]+\b', '', e).replace('&&', ' and ').replace('||', ' or ')
        e = re.sub(r'!(?!=)', ' not ', e).replace('/', '//')
        return int(eval(e, {'__builtins__': {}}, {}))
    for b in imps:
        for kw, cond, sets in b['arms']:
            if kw == 'else' or ev(cond):
                for t, val in sets: v[t] = ev(val)
                break
    return v


def c_files(root, skip=SKIP_DIRS):
    dec = os.path.join(root, 'decomp')
    out = []
    for d, ds, fs in os.walk(dec):
        ds[:] = sorted(x for x in ds if x not in skip and x != 'presets')
        for f in sorted(fs):
            if f.endswith(('.c', '.h')): out.append(os.path.normpath(os.path.join(d, f)))
    return out


GEN_DIRS = []             # --gen-include folders (m3/build.py): the generated headers `__has_include` can find (below)
HAS_INCLUDE = re.compile(r'__has_include\s*\(\s*["<]([^">]+)[">]\s*\)')
DEFINED_HAS = re.compile(r'\bdefined\s*\(\s*__has_include\s*\)|\bdefined\s+__has_include\b')


def has_include_fold(text, f, dec):
    """(4 Dec 2026, wcpc) the compiler's `defined(__has_include)` and `__has_include("x.h")` in the file's text as the constants
    the compile will read: 1, and whether x.h is in the file's own folder, decomp/include or a --gen-include folder (the
    folders the units' compiles search). Without this the model read both as names no file defines (0), and every
    `#if OPT_X && defined(__has_include)` header (weapon_colours.h, friendship_gen.h's x013 group ...) was decided off
    for every run of the program, with or without the generated header"""
    if '__has_include' not in text: return text
    dirs = [os.path.dirname(f), os.path.join(dec, 'include')] + list(GEN_DIRS)
    text = DEFINED_HAS.sub('1', text)
    return HAS_INCLUDE.sub(lambda m: '1' if any(os.path.isfile(os.path.join(d, m.group(1))) for d in dirs) else '0', text)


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
        raw = switch_defaults(root)
        # (optimp, 8 Dec 2026) options.h's implications (implications(): a form the PC cannot follow stops the build here):
        # the transform drops their blocks (the start-up applies them, opts.cpp sf3_opt_imply), and today's values are the
        # Saturn default build's, the implications applied
        self.implications = implications(root, names=raw)
        self.imply_file = os.path.normpath(os.path.join(self.dec, 'include', 'options.h'))
        self.defaults = {k: v for k, v in imply_values(raw, self.implications).items() if k not in self.fixed}
        self.optnames = {'OPT_' + n for n in self.defaults}
        self.files = files or c_files(root)
        # (the builder's defines taken as switches read as OPT_<NAME>: BUILDER_SWITCHES; the transform writes this text)
        self.builder = sorted(n for n in builder_defaults(root) if n not in self.fixed)
        self.text = {f: has_include_fold(rename(open(f, encoding='utf-8', errors='replace').read(), self.builder), f, self.dec)
                     for f in self.files}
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
        # (memcut, 5 Dec 2026) the derivation is done: a definition's identifier sets were only read by _derive_file
        for ds in self.defs.values():
            for d in ds: d.ids = d.opts = None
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
