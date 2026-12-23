"""The runtime-switch transform (P8; docs/ARCHITECTURE.md "Switches as runtime flags", docs/PC_NATIVE.md section 19):
the build's copy of the game C rewritten so that its switch sites follow the PC's runtime flags (sf3_opt_<NAME>).
SF3Sync's decomp is never edited: m3/build.py writes the transformed copies into its own folder.

Per site (rt_model.py finds them: a conditional naming a switch, or a macro derived from one):

- **The switches themselves** (options.h's `#ifndef OPT_X / #define OPT_X v / #endif`): `#define OPT_X ((int)sf3_opt_X)`,
  so every use in code, and every derived macro's, reads the runtime flag. A switch left in a preprocessor condition
  would not compile (the cast), so none is left by mistake.
- **options.h's implications** (`#if OPT_A && !OPT_B / #undef OPT_B / #define OPT_B 1 / #endif`, rt_model.implications):
  dropped from the copy; the build's opts.cpp applies them to the flags at start-up (sf3_opt_imply, options.h's order).
  Any other #define/#undef of a switch stops the transform (switch_redefs): no override is left at the defaults unseen.
- **Inside a function, whole statements** (every arm a complete statement list, no declaration, no case label, after a
  statement's end): `#if C` / `#elif C` / `#else` / `#endif` become `if (C) {` / `} else if (C) {` / `} else {` / `}`.
- **Inside a function, anything else** (an expression's part, a statement's head, a declaration, a case label): the
  function is written once per combination of its conditions that the switches can produce (each a static function
  with the conditions resolved, `NAME__rt<k>`), and the function itself (its ORIG() address kept) picks one at each
  call by the conditions' runtime values.
- **Macro definitions under a switch**: one definition that picks by the condition at run time (`(C ? (a) : (b))`; a
  statement block `{ if (C) a else b }`; a redefinition after `#undef`: the new body or the old); a macro defined only
  under the switch is always defined (its users are under the switch) and `defined(M)` of it is the condition. An arm's
  definitions inside a conditional of its own on the builder's defines (`#ifdef SPLIT_REC_ADDR`) are renamed per arm and
  the merge picks that name (`nested_arms`). A string per arm is merged when each use is a value in a function
  (`string_uses`); a helper an arm both defines and #undefs is left to that arm (`arm_local`).
- **File-scope definitions under a switch** (functions, data, includes): always compiled. An ORIG() function under a
  switch is gated: its dispatch entry is used only while its condition holds (`ORIG_G(addr, gate)`, ir_m3's
  @pc_gate_<unit>), so with the switch off the address runs what it ran before (the other arm, another unit, the
  original code). DATA_AT() bytes under a switch are gated the same way: written over a load only while the condition
  holds (class On load). A function defined in several arms is each arm's (`NAME__rt<k>`) behind one by its name.
  A header `#include`d inside an arm is gated at the include (`gate_includes`: push_macro and a gated ORIG/DATA_AT around it,
  what cannot be gated stops the build); a dropped `#error` check becomes a start-up refusal (`error_checks`).
- **Conditions on the builder's own defines** (`-DBANK_ALL`, `BANKS_SELF`...): a name no file defines is 0 (as the
  preprocessor has it); a defined one is read through a helper the preprocessor sets at the site (RTV_/RTD_). A
  conditional that depends on no switch once they are folded stays the preprocessor's. The builder's defines the PC
  takes as switches (rt_model.py BUILDER_SWITCHES: BANK_SYNC, the Synchronology) are none of these: the model reads them
  as OPT_<NAME>, so their sites are switch sites like options.h's.
- **Everything else** stays compile-time: its condition is fixed to today's value with the switches written as
  numbers, and it is listed with the reason.

The transform keeps every line where it was (multi-line insertions are followed by #line), so the compiler's messages
name the original lines.
"""
import os, re, sys, zlib, itertools, collections
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import rt_cscan as cs
from rt_model import REDEF

ATTR_CALL = re.compile(r'\b(ORIG|ORIG_KEPT|HELPER|ENTRY|TAIL|MIDDLE|KEEP|KEEPR0|SAVEMAC|LIB|LIBSYM|LIBTAIL|__attribute__|'
                       r'__asm__|DATA_AT)\s*\(')
STORAGE = re.compile(r'\b(static|inline|__inline__|__inline|extern|register)\b')
ORIG_USE = re.compile(r'\b(ORIG|ORIG_KEPT)\s*\(\s*(0x[0-9A-Fa-f]+)\s*\)')
SECTION_USE = re.compile(r'(section\s*\(\s*"\.orig\.0x[0-9A-Fa-f]+)(")')
DATA_AT_USE = re.compile(r'\bDATA_AT\s*\(\s*(0x[0-9A-Fa-f]+)\s*\)')
HDR_MACRO_USE = re.compile(r'\b(ORIG|ORIG_KEPT|DATA_AT)\s*\(')
HDR_DEFINER = re.compile(r'^[ \t]*#[ \t]*define[ \t]+(ORIG|ORIG_KEPT|DATA_AT)\b', re.M)
HDR_SECTION_LIT = re.compile(r'"\.(orig|data_at)\.')
NUM = re.compile(r'\b(0[xX][0-9A-Fa-f]+|\d+)[uUlL]*\b')
DEFINED = re.compile(r'\bdefined\s*\(\s*(\w+)\s*\)|\bdefined\s+(\w+)')
# the two caps on a function's runtime variants (a refusal keeps the function compile-time and is printed, see CapRefused):
# 256 combinations of its switch conditions, 2,000,000 switch-value tuples enumerated to find them (64 and 200,000 until
# 30 Nov 2026; no function of the 940e0803 build reached either, so the generated code is the same)
MAX_KEYS = 256
MAX_VALUES = 2000000
C_WORDS = {'sizeof', 'int', 'unsigned', 'long', 'char', 'short', 'u8', 'u16', 'u32', 's8', 's16', 's32'}


class NotRuntime(Exception):
    pass


class CapRefused(NotRuntime):
    """a function refused because of MAX_KEYS or MAX_VALUES (the build log names it, never silently compile-time)"""


def balanced_end(s, i):
    """s[i] is '(': the index after its matching ')'"""
    d = 0
    for j in range(i, len(s)):
        if s[j] == '(': d += 1
        elif s[j] == ')':
            d -= 1
            if d == 0: return j + 1
    return len(s)


def strip_attrs(s):
    """s without attribute macros and __attribute__((...)) (balanced)"""
    while True:
        m = ATTR_CALL.search(s)
        if not m: return s
        e = balanced_end(s, m.end() - 1)
        s = s[:m.start()] + ' ' + s[e:]


def split_top(s, sep=','):
    out, d, cur = [], 0, ''
    for ch in s:
        if ch in '([{': d += 1
        elif ch in ')]}': d -= 1
        if ch == sep and d == 0: out.append(cur); cur = ''
        else: cur += ch
    if cur.strip() or out: out.append(cur)
    return out


def param_name(p):
    """a parameter declaration's name ('' for none)"""
    p = re.sub(r'\[[^\]]*\]', '', p).strip()
    m = re.search(r'\(\s*\*+\s*(?:const\s+|volatile\s+)*(\w+)\s*\)', p)
    if m: return m.group(1)
    ids = re.findall(r'[A-Za-z_]\w*', p)
    return ids[-1] if ids else ''


def zlib_id(s):
    return zlib.crc32(s.encode()) & 0xFFFFFFFF


def arm_props(lines):
    from rt_switch import arm_props as ap
    return ap(lines)


class Gates:
    """the program's gate conditions: id -> a C expression over the runtime flags (sf3_opt_<NAME>)"""

    def __init__(self):
        self.ids, self.exprs = {}, []

    def get(self, expr):
        if expr not in self.ids:
            self.ids[expr] = len(self.exprs) + 1          # (0: no gate)
            self.exprs.append(expr)
        return self.ids[expr]


class FileT:
    """one file's transform"""

    def __init__(self, tr, f, display=None):
        self.tr, self.m, self.f = tr, tr.model, f
        self.m.cur = f
        self.s = self.m.scans[f]
        self.L = self.s.raw.split('\n')
        self.B = self.s.blanked.split('\n')
        self.out = list(self.L)
        self.pre = collections.defaultdict(list)
        self.display = (display or f).replace('\\', '/')
        self.dir_end = self.s.dir_end
        self.sites = []
        self.inc_done = set()     # includes in switch arms (gate_includes)
        self.defined_cond = {}        # macro -> its definedness as a runtime condition (made always defined here)
        self.done = set()             # groups handled (by id)
        self.helpers = {}             # (kind, name, at) -> emitted
        self.merged = {}              # macro -> (params, [(normalised condition, body)], the body otherwise)
        self.fn_renamed = set()       # functions renamed NAME__rtf (a macro of the name in another arm)
        # per line: it starts inside a block comment
        self.in_comment, inside = [], False
        for raw in self.L:
            self.in_comment.append(inside)
            k = 0
            while True:
                if inside:
                    e = raw.find('*/', k)
                    if e < 0: break
                    inside, k = False, e + 2
                else:
                    a, b = raw.find('/*', k), raw.find('//', k)
                    if a < 0 or (0 <= b < a): break
                    inside, k = True, a + 2
        self.at = None                # where RTV_/RTD_ helpers for the conditions being written go

    # ---- names in conditions -----------------------------------------------------------------------------------
    def is_switch(self, t):
        return t in self.m.optnames

    def is_derived(self, t):
        return t in self.m.derived[self.f]

    def known_undefined(self, t):
        """a name no file this one sees defines, and no unit's -D gives: 0 in a condition"""
        return (t not in self.m.vdefs(self.f) and t not in self.tr.cmdline and not self.is_switch(t)
                and t != 'PLATFORM_PC' and t not in C_WORDS)

    def helper(self, kind, name):
        """RTV_name (name's value, 0 if undefined) or RTD_name (defined(name)), set by the preprocessor at self.at"""
        h = f'RT{kind}_{name}'
        key = (kind, name, self.at)
        if key not in self.helpers:
            self.helpers[key] = True
            val = f'({name})' if kind == 'V' else '1'
            self.pre[self.at] += [f'#undef {h}', f'#ifdef {name}', f'#define {h} {val}', '#else', f'#define {h} 0', '#endif']
        return h

    def defined_rt(self, name):
        """defined(name) as a runtime condition"""
        if self.is_switch(name) or name == 'PLATFORM_PC': return '1'
        if name in self.defined_cond: return '(' + self.defined_cond[name] + ')'
        g = self.tr.defined_cond.get(name)
        if g and g[1] in self.m.vis[self.f]: return '(' + g[0] + ')'
        if self.known_undefined(name): return '0'
        if self.at is None: raise NotRuntime(f'defined({name}) outside a place for its helper')
        return self.helper('D', name)

    def norm(self, kw, cond):
        c = ' '.join(cs.blank(cond).split())
        if kw == 'ifdef': return f'defined({c.split()[0]})'
        if kw == 'ifndef': return f'!defined({c.split()[0]})'
        return c

    def rtc(self, kw, cond):
        """a #if / #elif / #ifdef / #ifndef condition as a C expression read at run time"""
        c = self.norm(kw, cond)
        c = DEFINED.sub(lambda m: self.defined_rt(m.group(1) or m.group(2)), c)

        def name(m):
            t = m.group(0)
            if self.is_switch(t) or self.is_derived(t) or t.startswith(('RTD_', 'RTV_')): return t
            if self.const_value(t) is not None: return t
            if t == 'PLATFORM_PC': return '1'
            if self.known_undefined(t): return '0'
            if self.at is None: raise NotRuntime(f'{t} outside a place for its helper')
            return self.helper('V', t)
        c = re.sub(r'(?<![\w.])[A-Za-z_]\w*', name, c)
        return '(' + c + ')'

    def depends(self, g):
        """whether a switch conditional still depends on a switch once the builder's names are folded (names no file
        defines are 0, builder defaults their number; a condition then the same for every value of its switches is
        the preprocessor's)"""
        for a in g.arms:
            if a[0] == 'else': continue
            c = self.norm(a[0], a[1])
            for m in DEFINED.finditer(c):
                n = m.group(1) or m.group(2)
                if self.is_switch(n): continue
                if n in self.defined_cond or (n in self.tr.defined_cond and self.tr.defined_cond[n][1] in self.m.vis[self.f]):
                    return True
            c = DEFINED.sub(lambda m: '1' if self.is_switch(m.group(1) or m.group(2)) else '0', c)
            c = self.fold(c)
            ids = cs.idents(c)
            if not any(self.is_switch(t) or self.is_derived(t) for t in ids): continue
            return True
        return False

    def constant(self, g):
        """a switch conditional whose conditions, the builder's names folded, have one value whatever its switches'
        values (`0 && OPT_X`): today's arm is every build's. The arms are read in order: once one holds whatever the
        switches are (`#ifdef PLATFORM_PC` first, then `#elif OPT_X`: SF3Sync's PC arms, its request 36), the arms after
        it are never reached, so they don't make the group runtime (bdata, 28 Nov 2026: with BANK_BATTLES runtime,
        bank_enter was otherwise written per combination, its dead variants calling the Saturn arm's story_switch)"""
        for a in g.arms:
            if a[0] == 'else': return True
            c = DEFINED.sub(lambda m: '1' if self.is_switch(m.group(1) or m.group(2)) or (m.group(1) or m.group(2)) == 'PLATFORM_PC'
                            else '0' if self.known_undefined(m.group(1) or m.group(2)) else m.group(0), self.norm(a[0], a[1]))
            if DEFINED.search(c): return False
            c = re.sub(r'\bPLATFORM_PC\b', '1', c)
            try:
                c = self.expand(self.fold(c))
            except NotRuntime:
                return False
            if any(not self.is_switch(t) for t in cs.idents(c)): return False
            sws = sorted({t[4:] for t in cs.idents(c)})
            if len(sws) > 6: return False
            nums = {int(n, 16) if n[:2] in ('0x', '0X') else int(n) for n in NUM.findall(c)}
            cand = sorted({0, 1, 2} | {max(n + d, 0) for n in nums for d in (-1, 0, 1)})
            seen = set()
            for vals in itertools.product(cand, repeat=len(sws)):
                seen.add(bool(self.m.eval_default(c, values=dict(self.m.defaults, **dict(zip(sws, vals))))))
                if len(seen) > 1: return False
            if seen == {True}: return True          # (always taken: the arms after it are never reached)
        return True

    def fold(self, c):
        """names no file defines: 0; builder defaults: their number"""
        def f(m):
            t = m.group(0)
            v = self.const_value(t)
            if v is not None: return str(v)
            return '0' if self.known_undefined(t) else t
        return re.sub(r'(?<![\w.])[A-Za-z_]\w*', f, c)

    def const_value(self, t):
        """a name every definition this file sees gives the same plain number (a builder default: #ifndef M /
        #define M 0), and no unit's -D: that number; else None"""
        if t in self.tr.cmdline or self.is_switch(t) or self.is_derived(t): return None
        ds = self.m.vdefs(self.f).get(t)
        if not ds: return None
        vals = set()
        for d in ds:
            if d.params is not None or d.switch_groups(): return None
            m = re.fullmatch(r'\(?\s*(0[xX][0-9A-Fa-f]+|[1-9]\d*|0)[uUlL]*\s*\)?', cs.blank(d.body).strip())
            if not m: return None
            vals.add(int(m.group(1), 0))
        return vals.pop() if len(vals) == 1 else None

    def expand(self, text, depth=0):
        """text with derived object-like macros replaced by their unconditional bodies (for gates and keys)"""
        def rep(m):
            t = m.group(0)
            if self.is_switch(t): return t
            if self.is_derived(t):
                if depth > 10: raise NotRuntime(f'{t}: macro nesting')
                plain = [d for d in self.m.vdefs(self.f).get(t, ()) if not d.switch_groups() and d.params is None]
                if not plain: raise NotRuntime(f'{t} has no unconditional object-like definition')
                return '(' + self.expand(cs.blank(plain[0].body), depth + 1) + ')'
            if self.known_undefined(t): return '0'
            return t
        return re.sub(r'[A-Za-z_]\w*', rep, text)

    def gate_expr(self, conds):
        """[(kw, cond, truth)] all to hold -> a host expression over sf3_opt_<NAME> (raises NotRuntime)"""
        parts = []
        for kw, cond, truth in conds:
            c = self.norm(kw, cond)

            def dfn(m):
                n = m.group(1) or m.group(2)
                if self.is_switch(n) or n == 'PLATFORM_PC': return '1'
                if n in self.defined_cond: return '(' + self.defined_cond[n] + ')'
                # (sync, 29 Nov 2026) a macro another file's merge made always defined, as defined_rt reads it: x039.c's
                # su_camp under `#ifdef SU_SYNC`, which save_unified.h defines under BANK_SYNC && SCENARIO_BANKS (without
                # this, with BANK_SYNC runtime, the whole OPT_SAVE_UNIFIED block around it fell back to compile-time, off)
                d = self.tr.defined_cond.get(n)
                if d and d[1] in self.m.vis[self.f]: return '(' + d[0] + ')'
                if self.known_undefined(n): return '0'
                raise NotRuntime(f'a gate on defined({n})')
            c = DEFINED.sub(dfn, c)
            c = self.expand(c)
            bad = [t for t in cs.idents(c) if not self.is_switch(t) and t != 'PLATFORM_PC']
            if bad: raise NotRuntime(f'a gate on names other than switches ({", ".join(sorted(set(bad))[:3])})')
            c = re.sub(r'\bPLATFORM_PC\b', '1', c)
            c = re.sub(r'\bOPT_(\w+)', r'sf3_opt_\1', c)
            parts.append(('(' + c + ')') if truth else ('!(' + c + ')'))
        return ' && '.join(parts) if parts else '1'

    def arm_chain(self, g, k):
        """[(kw, cond, truth)]: arm k of g is taken"""
        out = []
        for j in range(k):
            if g.arms[j][0] != 'else': out.append((g.arms[j][0], g.arms[j][1], False))
        if g.arms[k][0] != 'else': out.append((g.arms[k][0], g.arms[k][1], True))
        return out

    def enclosing_chain(self, line):
        """the runtime switch conditions (every enclosing arm) of a line"""
        out = []
        for g in self.s.groups:
            if not g.switch or not (g.line < line <= (g.end or g.line)) or self.attr_only(g): continue
            if id(g) in self.tr_ct or not self.depends(g): continue
            k = self.arm_of(g, line)
            if k is not None: out += self.arm_chain(g, k)
        return out

    def arm_of(self, g, line):
        for k, a in enumerate(g.arms):
            first = self.dir_end.get(a[2], a[2]) + 1
            if a[3] is not None and first <= line <= a[3]: return k
        return None

    def fix(self, kw, cond, values=None):
        """a condition with the switches as numbers (today's values, or values) and derived macros expanded: the
        preprocessor evaluates the rest"""
        vals = dict(self.m.defaults)
        if values: vals.update(values)
        c = self.norm(kw, cond)

        def dfn(m):
            n = m.group(1) or m.group(2)
            if self.is_switch(n): return '1'
            if n in self.defined_cond or n in self.tr.defined_cond:
                return '1' if self.defined_under(n, vals) else '0'
            return m.group(0)
        c = DEFINED.sub(dfn, c)

        def rep(m):
            t = m.group(0)
            if t.startswith('OPT_') and t[4:] in vals: return str(vals[t[4:]])
            if self.is_derived(t):
                b = self.body_under(t, vals)
                if b is None: return t
                return '(' + re.sub(r'[A-Za-z_]\w*', rep, cs.blank(b)) + ')'
            return t
        return re.sub(r'(?<![\w.])[A-Za-z_]\w*', rep, c)

    def body_under(self, name, vals):
        for d in self.m.vdefs(self.f).get(name, ()):
            if d.params is not None: continue
            if not d.switch_groups() or self.def_holds(d, vals): return d.body
        return None

    def defined_under(self, name, vals):
        return any(not d.switch_groups() or self.def_holds(d, vals) for d in self.m.vdefs(self.f).get(name, ()))

    def def_holds(self, d, vals):
        """a definition inside switch conditionals: its arms hold with the switches at vals"""
        save = self.m.cur
        try:
            self.m.cur = d.file
            for g in d.switch_groups():
                k = None
                for j, a in enumerate(g.arms):
                    if a[2] < d.line <= (a[3] if a[3] is not None else d.line): k = j
                if k is None: return False
                for kw, cond, truth in self.arm_chain(g, k):
                    c = self.m.cond_of(kw, cond)
                    if bool(self.m.eval_default(c, values=vals)) != truth: return False
            return True
        finally:
            self.m.cur = save

    # ---- output ------------------------------------------------------------------------------------------------
    def set_line(self, i, text):
        self.out[i] = text
        last = self.dir_end.get(i, i)
        for j in range(i + 1, last + 1): self.out[j] = ''
        # a block comment the replaced line(s) opened and a later line closes: its rest goes too
        j = last + 1
        while j < len(self.L) and self.in_comment[j]:
            e = self.L[j].find('*/')
            if e < 0: self.out[j] = ''; j += 1; continue
            self.out[j] = ' ' * (e + 2) + self.L[j][e + 2:]
            break

    def site(self, g, disposition, reason='', kind=None):
        self.sites.append(dict(file=self.display, line=g.line + 1, end=(g.end or g.line) + 1,
                               cond=' | '.join(f'#{a[0]} {a[1]}'.strip() for a in g.arms),
                               switches=sorted(self.m.cond_switches(' '.join(a[1] for a in g.arms), self.f)),
                               ctx=g.ctx, func=g.func, kind=kind, disposition=disposition, reason=reason))
        # (optimp) the macros its arms define or #undef (a compile-time one keeps them at the default arm: rt_switch lists them)
        ms = sorted({re.split(r'[\s(]', rest.strip(), maxsplit=1)[0] for _, kw, rest in g.directives
                     if kw in ('define', 'undef') and rest.strip()})
        if ms: self.sites[-1]['macros'] = ms

    # ---- a site that gives up leaves no edit (pcm2, 23 Dec 2026) --------------------------------------------------
    def keep(self):
        """what a site's rewrite can change, copied: this file's lines and records (every attribute: a list, dict or set
        by its contents, anything else by itself) and the build's gates (Gates.get adds one per new condition)"""
        st = {}
        for k, v in vars(self).items():
            if isinstance(v, collections.defaultdict): st[k] = (v, {a: list(b) if isinstance(b, list) else b for a, b in v.items()})
            elif isinstance(v, list): st[k] = (v, list(v))
            elif isinstance(v, (dict, set)): st[k] = (v, v.copy())
            else: st[k] = (v, None)
        return st, dict(self.tr.gates.ids), list(self.tr.gates.exprs)

    def undo(self, kept):
        """KEPT (keep()) put back, so a site that gives up (NotRuntime: compile_time() next) starts from the lines as
        they were. Before, file_arms() had already removed a group's #else and #endif lines when a later step gave up (the
        ORIG gate of an arm under `#if !PCM_LEAN`, a macro whose value depends on a builder define: the SF3 Decomp's pcm2,
        23 Dec 2026), and compile_time() rewrote only the #if lines: the message "unterminated conditional directive" (pc_check)."""
        st, ids, exprs = kept
        for k in [k for k in vars(self) if k not in st]: delattr(self, k)
        for k, (v, c) in st.items():
            setattr(self, k, v)
            if c is None: continue
            if isinstance(v, list): v[:] = c
            else:
                v.clear()
                v.update(c)
        g = self.tr.gates
        g.ids.clear()
        g.ids.update(ids)
        g.exprs[:] = exprs

    def compile_time(self, g, reason, values=None):
        """the group's conditions fixed: the switches as numbers (today's values unless values says otherwise)"""
        for a in g.arms:
            if a[0] == 'else': continue
            kw = 'if' if a[0] in ('if', 'ifdef', 'ifndef') else 'elif'
            self.set_line(a[2], f'#{kw} {self.fix(a[0], a[1], values)}')
        self.done.add(id(g))
        self.tr_ct.add(id(g))
        self.site(g, 'compile-time', reason)

    def hand_sites(self, groups):
        """the hand list's compile-time entries for this file, matched to their #if blocks by condition (m3/tools/
        rt_hand.json: `if` the first arm's condition, `next` the start of the first line after it, `n` which of the
        remaining matches, `line` a hint only): {id(group): why}. An entry matching nothing or more than one block
        stops the build, except that an entry marked `optional` may match nothing (a block only newer exports have:
        an older export builds as it did)"""
        out = {}
        for e in self.tr.force_ct.get(self.display, []):
            cond = ' '.join(e['if'].split())
            cand = []
            for g in self.s.groups:
                if g.arms[0][0] != 'if' or ' '.join(g.arms[0][1].split()) != cond: continue
                if e.get('next') is not None:
                    j = g.line + 1
                    while j < len(self.L) and not self.L[j].strip(): j += 1
                    if not (j < len(self.L) and self.L[j].strip().startswith(e['next'].strip())): continue
                cand.append(g)
            n = e.get('n')
            where = f'{self.display} `#if {cond}`' + (f' (next line `{e["next"]}`)' if e.get('next') is not None else '') +                     f' (hint: line {e.get("line")})'
            if n is None and len(cand) > 1:
                raise SystemExit(f'rt_hand.json compile_time entry matches {len(cand)} blocks, not one (add "next" or "n"): '
                                 f'{where}; at lines {[g.line + 1 for g in cand]}')
            if n is not None: cand = cand[n - 1:n]
            if not cand and e.get('optional'):          # (an entry for a block newer exports have: an older one builds as before)
                self.tr.hand_used.add(id(e))
                continue
            if not cand:
                raise SystemExit(f'rt_hand.json compile_time entry matches no #if block: {where}')
            g = cand[0]
            if g not in groups:
                raise SystemExit(f'rt_hand.json compile_time entry names a block that is not a switch conditional: {where}')
            why = e['why']
            out[id(g)] = (why, e['values']) if e.get('values') else why
            self.tr.hand_used.add(id(e))
        return out

    def leave(self, g, why):
        """a conditional the preprocessor keeps (no switch once the builder's own names are folded)"""
        self.done.add(id(g))
        self.site(g, 'preprocessor', why)

    # ---- the file ------------------------------------------------------------------------------------------------
    def run(self):
        self.tr_ct = set()
        self.switch_redefs()
        self.implication_groups()
        groups = [g for g in self.s.groups if g.switch and id(g) not in self.done]
        forced = self.hand_sites(groups)
        by_fn = collections.defaultdict(list)
        for g in groups:
            if self.default_guard(g):
                self.done.add(id(g)); continue
            own = g.arms[0][0] == 'ifndef' and self.is_switch(g.arms[0][1].split()[0])
            if id(g) in forced:                                          # (the hand list's, before any other rule)
                why = forced[id(g)]                                      # (a reason, or (reason, {switch: value}))
                self.compile_time(g, *(why if isinstance(why, tuple) else (why,)))
                self.sites[-1]['hand'] = True
                continue
            if not own and not self.depends(g):
                self.leave(g, 'depends on the builder\'s own defines only (no switch once they are folded)')
                continue
            if not own and self.constant(g):
                self.compile_time(g, 'the same arm for every value of its switches once the builder\'s defines are '
                                     'folded (no switch decides it)')
                self.sites[-1]['disposition'] = 'preprocessor'
                continue
            if g.ctx == 'fn' and g.func_index is not None: by_fn[g.func_index].append(g)
        for g in groups:
            if id(g) in self.done or g.ctx == 'fn': continue
            self.at = g.line
            if g.ctx == 'file': self.file_group(g)
            else: self.compile_time(g, 'inside a ' + ('data initialiser' if g.ctx == 'init' else 'structure') +
                                    ': the layout is today\'s')
        for fi, gs in sorted(by_fn.items()):
            self.function(fi, [g for g in gs if id(g) not in self.done])
        for g in groups:                                    # (in a function the scan didn't find: compile-time)
            if id(g) not in self.done and not self.default_guard(g):
                self.compile_time(g, 'in code the scan could not place')
        self.audit_includes(groups)
        self.static_checks()
        text = []
        for i, ln in enumerate(self.out):
            if self.pre.get(i):
                text += self.pre[i] + [f'#line {i + 1} "{self.display}"']
            text.append(ln)
        return '\n'.join(text)

    def switch_redefs(self):
        """(optimp, 8 Dec 2026) a `#define` or `#undef` of a switch (OPT_<NAME>, options.h's or a builder switch's) anywhere
        but its own `#ifndef OPT_X` default and options.h's implication blocks (rt_model.implications) stops the build: the
        PC's flag would not follow it (before, options.h's implications fell back to compile-time at the switches'
        defaults, so FIX_STATUS_CASTERS_ALL alone never brought FIX_STATUS_CASTERS, and nothing said so)"""
        names = set(self.m.defaults) | self.m.fixed
        imp = [(b['line'] - 1, b['end'] - 1) for b in self.m.implications] if self.f == self.m.imply_file else []
        for i, ln in enumerate(self.B):
            m = REDEF.match(ln)
            if not m or m.group(2) not in names or any(a <= i <= b for a, b in imp): continue
            if m.group(1) == 'define' and any(h.line < i <= (h.end or h.line) and h.arms[0][0] == 'ifndef' and len(h.arms) == 1
                                              and h.arms[0][1].split()[:1] == ['OPT_' + m.group(2)] for h in self.s.groups):
                continue
            raise SystemExit(f'rt_transform: {self.display}:{i + 1}: `#{m.group(1)} OPT_{m.group(2)}` outside its #ifndef '
                             f'default and options.h\'s implication blocks: the PC\'s runtime flag cannot follow it. Only '
                             f'options.h\'s top-level `#if COND` / `#undef OPT_X` / `#define OPT_X value` / `#endif` is applied '
                             f'at run time (m3/tools/rt_model.py implications, opts.cpp sf3_opt_imply)')

    def implication_groups(self):
        """(optimp, 8 Dec 2026) options.h's implication blocks (rt_model.implications: a switch brought by another, or forced
        off without one): dropped from the copy, the start-up sets the flags instead (m3/build.py gen_opts writes them into
        opts.cpp as sf3_opt_imply, in options.h's order; p0/src/main.cpp calls it once the switches are set, before the
        checks). A block that sets a switch this build keeps compile-time (rt_hand.json "fixed") stops the build"""
        if self.f != self.m.imply_file: return
        imps = {b['line']: b for b in self.m.implications}
        for g in self.s.groups:
            b = imps.get(g.line + 1)
            if b is None: continue
            fx = sorted({t for _, _, sets in b['arms'] for t, _ in sets} & self.m.fixed)
            if fx:
                raise SystemExit(f'rt_transform: {self.display}:{g.line + 1}: an implication sets {", ".join(fx)}, which this '
                                 f'build keeps compile-time (m3/tools/rt_hand.json "fixed"): the start-up cannot set it')
            for i in range(g.line, g.end + 1):
                if cs.DIRECTIVE.match(self.B[i]): self.set_line(i, '')
            self.done.add(id(g))
            self.site(g, 'runtime', 'an implication: applied to the runtime flags at start-up, in options.h\'s order '
                      '(opts.cpp sf3_opt_imply, before the checks)', 'implication')
            self.sites[-1]['implies'] = [dict(kw=kw, cond=c, sets=[list(x) for x in sets]) for kw, c, sets in b['arms']]

    def static_checks(self):
        """_Static_assert on a switch's value (or a macro of one): a check of the Saturn build's values; with the
        switches read at run time it is no constant, so it goes (listed)"""
        text = '\n'.join(self.B)
        for m in re.finditer(r'\b_Static_assert\s*\(', text):
            e = balanced_end(text, m.end() - 1)
            if not self.m.names_in(text[m.start():e], self.f): continue
            a, b = text.count('\n', 0, m.start()), text.count('\n', 0, e)
            if any(self.out[i] != self.L[i] for i in range(a, b + 1)): continue     # (already rewritten: inside a variant)
            semi = text.find(';', e)
            b = text.count('\n', 0, semi) if semi >= 0 else b
            for i in range(a, b + 1): self.out[i] = ''
            self.sites.append(dict(file=self.display, line=a + 1, end=b + 1, cond='_Static_assert', ctx='file', func=None,
                                   switches=sorted(self.m.cond_switches(text[m.start():e], self.f)), kind='static check',
                                   disposition='runtime', reason='a static check of the switches\' values: left out (the '
                                   'values are runtime flags)'))

    def default_guard(self, g):
        """#ifndef M / #define M ... / #endif: a default for a macro (the builder may pass -DM); not a switch site"""
        if g.arms[0][0] != 'ifndef' or len(g.arms) != 1: return False
        name = g.arms[0][1].split()[0] if g.arms[0][1].split() else ''
        if name.startswith('OPT_'): return False
        code = ''.join(''.join(t).strip() for t in g.arm_text)
        defs = [d for d in g.directives if d[1] == 'define']
        return not code and len(defs) == 1 and re.split(r'[\s(]', defs[0][2].strip(), maxsplit=1)[0] == name

    # ---- file scope --------------------------------------------------------------------------------------------
    def file_group(self, g):
        self.done.add(id(g))
        a0 = g.arms[0]
        # the switches' own definitions
        if a0[0] == 'ifndef' and self.is_switch(a0[1].split()[0]):
            name = a0[1].split()[0]
            self.set_line(a0[2], f'#define {name} ((int)sf3_opt_{name[4:]})')
            for i in range(a0[2] + 1, g.end + 1): self.out[i] = '' if cs.DIRECTIVE.match(self.B[i]) else self.out[i]
            self.site(g, 'runtime', 'the switch: its runtime flag', 'switch')
            return
        code = [''.join(t).strip() for t in g.arm_text]
        dirs = g.directives
        if any(k == 'error' for _, k, _ in dirs) and not any(code):
            for i in range(g.line, g.end + 1): self.out[i] = ''
            checks = self.error_checks(g)
            self.site(g, 'runtime', 'a value check (#error): the program refuses to start when it holds ('
                      + (str(len(checks)) + ' check' + ('s' if len(checks) != 1 else '') if checks else 'none on the PC') + ')',
                      'check')
            self.sites[-1]['checks'] = checks
            return
        # attributes only (a function's head written per arm: its Saturn placement or GCC's optimisation options)
        if self.attr_only(g):
            self.compile_time(g, 'a function head\'s attributes or Saturn placement per arm (HELPER, ORIG address, '
                                 'GCC optimize): the same C on PC')
            return
        kept = self.keep()
        try:
            self.file_arms(g)
        except NotRuntime as e:
            self.undo(kept)
            self.compile_time(g, str(e))

    def error_checks(self, g):
        """the `#error` lines of a dropped check group as [{expr, msg, switches}]: expr is the C condition over the runtime
        flags (the arm's, and every enclosing switch arm's) under which the Saturn build would not compile; m3/build.py
        writes them into opts.cpp (sf3_opt_conflict) and the program refuses to start when one holds. A group under an
        #ifndef PLATFORM_PC holds on no PC build (no entry); any other enclosing conditional that is not a switch's stops
        the build (SystemExit): its condition is unknown here"""
        out = []
        outer = []
        p = g.parent
        while p is not None:
            if not p.switch and p.arms[0][0] == 'ifndef' and len(p.arms) == 1 and any(
                    d[1] == 'define' and d[2].split()[:1] == p.arms[0][1].split()[:1] for d in p.directives):
                pass                                                          # (an include guard)
            elif not p.switch:
                k = self.arm_of(p, g.line)
                for kw, cond, truth in (self.arm_chain(p, k) if k is not None else []):
                    n = self.norm(kw, cond)
                    if n not in ('defined(PLATFORM_PC)', '!defined(PLATFORM_PC)'):
                        raise SystemExit(f'rt_transform: cannot turn the #error check at {self.display}:{g.line + 1} into a start-up '
                                         f'refusal: it sits under `#{kw} {cond}`, which is not a switch condition')
                    if (n == 'defined(PLATFORM_PC)') != truth: return []        # never holds on the PC
            p = p.parent
        for (line, kw, rest) in g.directives:
            if kw != 'error': continue
            k = self.arm_of(g, line)
            m = re.match(r'\s*#\s*error\s+"(.*)"\s*$', self.L[line])
            if k is None or not m:
                raise SystemExit(f'rt_transform: cannot turn the #error at {self.display}:{line + 1} into a start-up refusal '
                                 f'(an arm or a message the transform does not read)')
            conds = self.enclosing_chain(g.line) + self.arm_chain(g, k)
            try:
                expr = self.gate_expr(conds)
            except NotRuntime as e:
                raise SystemExit(f'rt_transform: cannot turn the #error at {self.display}:{line + 1} into a start-up refusal: {e}')
            sw = sorted(self.m.cond_switches(' '.join(c for _, c, _ in conds), self.f))
            out.append(dict(expr=expr, msg=m.group(1), switches=sw, line=line + 1))
        return out

    def attr_only(self, g):
        code = [''.join(t).strip() for t in g.arm_text]
        return (g.ctx == 'file' and any(code) and not any(';' in c or '{' in c for c in code)
                and not any(k in ('define', 'undef', 'include') for _, k, _ in g.directives))

    def arm_local(self, g, by_name):
        """(optimp) the macros of g's arms that are local to one arm: every #define and #undef of the name in g is in that
        arm (none in another arm, none in a nested conditional), the first a #define, the last an #undef, and no file this
        one sees defines it anywhere else (an #undef that took away an outer definition is not local)"""
        out = []
        inner = [(c.line, c.end) for c in g.children]
        for name, lst in by_name.items():
            ks = {k for k, _ in lst}
            if len(ks) != 1 or None in ks: continue
            k = ks.pop()
            ds = sorted((ln, kw) for ln, kw, rest in g.directives if kw in ('define', 'undef')
                        and re.split(r'[\s(]', rest.strip(), maxsplit=1)[0] == name)
            if not ds or ds[0][1] != 'define' or ds[-1][1] != 'undef': continue
            if any(self.arm_of(g, ln) != k or any(a <= ln <= b for a, b in inner) for ln, _ in ds): continue
            if any(not (d.file == self.f and g.line < d.line <= g.end) for d in self.m.vdefs(self.f).get(name, ())): continue
            out.append(name)
        return out

    def string_uses(self, name, g):
        """(optimp) whether `(C ? "a" : "b")` can stand for a string macro of a switch everywhere it is used: None when every
        use is a value inside a function (an argument, an assignment's right side, a return, a conditional's arm), else
        the first use that is not (next to another string: concatenation; under sizeof, &, an initialiser's brace or an
        array's `=`; in a directive: another macro or a condition; outside a function: a constant initialiser)"""
        pat = re.compile(r'\b%s\b' % re.escape(name))
        for f2 in self.m.files:
            if self.f not in self.m.vis[f2]: continue
            s2 = self.m.scans[f2]
            t = s2.blanked
            if name not in t: continue
            dirl = {i for a, b in s2.dir_end.items() for i in range(a, b + 1)}
            spans = [(fn[2], fn[3]) for fn in s2.funcs if fn[3] is not None]
            for m in pat.finditer(t):
                line = t.count('\n', 0, m.start())
                if f2 == self.f and g.line <= line <= (g.end or g.line): continue
                where = f'{os.path.relpath(f2, self.m.dec).replace(os.sep, "/")}:{line + 1}'
                if line in dirl: return f'used in a directive at {where}'
                if not any(a <= line <= b for a, b in spans): return f'used outside a function at {where}'
                before = re.findall(r'[A-Za-z_]\w*|\S', t[max(0, m.start() - 160):m.start()])
                after = re.findall(r'[A-Za-z_]\w*|\S', t[m.end():m.end() + 160])
                p1, p2 = (before[-1] if before else ''), (before[-2] if len(before) > 1 else '')
                n1 = after[0] if after else ''
                if p1 == '"' or n1 == '"': return f'next to another string (concatenated) at {where}'
                if p1 in ('sizeof', '&', '{', '_Alignof', 'typeof', '__typeof__') or (
                        p1 == '(' and p2 in ('sizeof', '_Alignof', 'typeof', '__typeof__')):
                    return f'its array read (sizeof, &, an initialiser) at {where}'
                if p1 == '=' and p2 == ']': return f'an array\'s initialiser at {where}'
                if p1 not in ('(', ',', '=', '?', ':', 'return') or n1 not in (')', ',', ';', ':'):
                    return f'in an expression the transform does not read at {where}'
        return None

    def old_body(self, name, before, params, g=None):
        """the definition of name in force before line `before` (this file's last, else an unconditional one this file
        sees), as an expression taking params: (body) or (body)(params) for an object-like one"""
        mine = [d for d in self.m.defs.get(self.f, ()) if d.name == name and d.line < before]
        ds = mine[-1:] or [d for d in self.m.vdefs(self.f).get(name, ()) if d.file != self.f and not d.switch_groups()]
        if not ds: raise NotRuntime(f'#undef {name}: no earlier definition found')
        d = ds[-1]
        enclosing, p = set(), g.parent if g is not None else None
        while p is not None: enclosing.add(id(p)); p = p.parent
        if any(id(x) not in enclosing for x in d.switch_groups()):
            raise NotRuntime(f'#undef {name}: its earlier definition is under another switch conditional')
        if d.params == params: return d.body
        if d.params is None and params:
            return f'({d.body})' + params
        if d.params and params:
            old = [p.strip() for p in d.params.strip('()').split(',')]
            new = [p.strip() for p in params.strip('()').split(',')]
            if len(old) != len(new): raise NotRuntime(f'#undef {name}: another parameter count')
            b = d.body
            for o, n in zip(old, new): b = re.sub(r'\b%s\b' % re.escape(o), n, b)
            return b
        raise NotRuntime(f'#undef {name}: an object-like redefinition of a function-like macro')

    def nested_true(self, g, d):
        """(wcpc, 4 Dec 2026) the definition d lies in g, inside nested groups that are each `#if 1` (what model.has_include_fold
        makes of `#if __has_include("x_gen.h")` when the header is there) and in the first arm: g's own definition for the
        always-defined rule (WC_ON, defined under `#if OPT_WEAPON_COLOURS && 1` > `#if 1`)"""
        chain = d[4]
        if g not in chain: return False
        rest = chain[chain.index(g) + 1:]
        return bool(rest) and all(len(x.arms) == 1 and x.arms[0][0] == 'if' and cs.blank(x.arms[0][1]).strip() == '1' for x in rest)

    def dead_line(self, line):
        """(wcpc, 4 Dec 2026) the line lies in a group whose only arm is `#if 0` (what model.has_include_fold makes of
        `#if __has_include("x_gen.h")` when the header is not there): never compiled, so it gets no gate (x013's friendship
        rates, whose friendship_gen.h the PC does not make, took a gate of its own that nothing read)"""
        for x in self.s.groups:
            if not (x.line < line <= (x.end or x.line)) or len(x.arms) != 1 or x.arms[0][0] != 'if': continue
            if cs.blank(x.arms[0][1]).strip() == '0' and self.arm_of(x, line) == 0: return True
        return False

    def file_arms(self, g):
        """every arm's definitions compiled; ORIG and DATA_AT gated by the arm's condition; macros merged"""
        own_defs = [d for d in self.s.defines if d[4] and (d[4][-1] is g or self.nested_true(g, d))]
        inner = [(c.line, c.end) for c in g.children]
        undefs = {x[2].split()[0]: x for x in g.directives if x[1] == 'undef'
                  and not any(a <= x[0] <= b for a, b in inner)}
        # every arm complete at the top level (a function's head in an arm, its body after the #endif: not mergeable)
        for k, t in enumerate(g.arm_text):
            toks = re.findall(r'[{};]|[A-Za-z_]\w*|\S', ' '.join(t))
            if toks and toks[-1] not in (';', '}'):
                raise NotRuntime("an arm ends inside a definition (a function's head per arm, its body after the #endif)")
        by_name = collections.OrderedDict()
        for d in own_defs:
            k = self.arm_of(g, d[0])
            by_name.setdefault(d[1], []).append((k, d))
        # (optimp, 8 Dec 2026) a helper an arm defines and #undefs again inside itself (hp_display.h's HPD_C in hpd_cram,
        # under OPT_SHOW_HIGH_HP): nothing outside the arm sees it, so it is not merged and the arm keeps its lines. Before,
        # its #undef sent the whole group to compile-time ("no earlier definition"), and HPD_CRAM / HPD_X011_TABLE stayed
        # the switch's default arm whatever the flag
        for n in self.arm_local(g, by_name):
            by_name.pop(n, None)
            undefs.pop(n, None)
        for n in undefs:
            if n not in by_name: raise NotRuntime(f'#undef {n} under a switch without a new definition')
        renames = self.nested_arms(g, by_name, undefs)          # ([(line, text)]: nested definitions renamed)
        # the functions each arm defines (this group's own arms)
        fn_arms = collections.defaultdict(list)
        for fi, fn in enumerate(self.s.funcs):
            k = self.arm_of(g, fn[2]) if g.line < fn[2] <= g.end else None
            if k is not None and fn[0]: fn_arms[fn[0]].append((k, fi))
        merged = {}
        for name, lst in by_name.items():
            # a macro in one arm, a function of the same name in another (`#define f(x) 0u` / u32 f(s32 x) {...}): the
            # function is f__rtf, the macro picks it or the macro's body
            other = [(k, fi) for k, fi in fn_arms.get(name, []) if k not in {k2 for k2, _ in lst}]
            if other and len(lst) == 1 and len(other) == 1:
                (km, d), (kf, fi) = lst[0], other[0]
                if d[2] is None: raise NotRuntime(f'{name}: an object-like macro in one arm, a function in another')
                fn = self.s.funcs[fi]
                for i in range(fn[1], fn[2] + 1):
                    if re.search(r'\b%s\s*\(' % re.escape(name), self.out[i]):
                        self.out[i] = re.sub(r'\b%s(\s*\()' % re.escape(name), name + r'__rtf\1', self.out[i], count=1)
                        break
                params = [p.strip() for p in d[2].strip('()').split(',') if p.strip()]
                merged[name] = (f'#define {name}{d[2]} ({self.gate_rt(g, km)} ? ({d[3]}) : '
                                f'{name}__rtf({", ".join(params)}))')
                self.fn_renamed.add(name)
                continue
            if name in fn_arms and len(lst) == 1: raise NotRuntime(f'{name}: a macro and a function of that name')
            ks = [k for k, _ in lst]
            if len(set(ks)) != len(ks): raise NotRuntime(f'{name} defined twice in one arm')
            params = {d[2] for _, d in lst}
            if len(params) != 1: raise NotRuntime(f'{name}: other parameters per arm')
            pd = lst[0][1][2] or ''
            arms = {k: d for k, d in lst}
            bodies = [arms[k][3] if k in arms else None for k in range(len(g.arms))]
            if name in undefs:
                # a redefinition: the arms without one keep the definition before (#undef stays, unconditional)
                old = self.old_body(name, g.line, lst[0][1][2], g)
                bodies = [b if b is not None else old for b in bodies]
                if g.arms[-1][0] != 'else': bodies.append(old)
            elif len(lst) == 1:
                k, d = lst[0]
                self.defined_cond[name] = self.gate_rt(g, k)
                continue                                    # always defined: the definition stays where it is
            kinds = {self.body_kind(b) for b in bodies if b is not None}
            if kinds == {'init'} and all(re.fullmatch(r'("\s*"\s*)+', cs.blank(b).strip()) for b in bodies if b is not None):
                # (optimp, 8 Dec 2026) a string per arm (FIX_LEVEL_LABEL's LV_LOW / LV_UP: "L" or "Lv"): one expression
                # `(C ? "a" : "b")` when every use is a value a pointer can stand for (string_uses); before, every string
                # macro was compile-time as a possible initialiser
                why = self.string_uses(name, g)
                if why: raise NotRuntime(f'{name}: a string per arm, {why}')
                kinds = {'expr'}
            fallback = next(x for x in reversed(bodies) if x is not None)
            conds = [self.rtc(a[0], a[1]) if a[0] != 'else' else None for a in g.arms]
            last = bodies[len(g.arms)] if len(bodies) > len(g.arms) else bodies[-1] if g.arms[-1][0] == 'else' else None
            # (for a function written per combination whose key holds these conditions: each its arm's body)
            self.merged[name] = (pd, [(self.norm(a[0], a[1]), bodies[k]) for k, a in enumerate(g.arms) if a[0] != 'else'],
                                 last if last is not None else '')
            if kinds <= {'expr'}:
                expr = '(' + (last if last is not None else fallback) + ')'
                for k in reversed(range(len(g.arms))):
                    if conds[k] is None: continue
                    b = '(' + (bodies[k] if bodies[k] is not None else fallback) + ')'
                    expr = f'({conds[k]} ? {b} : {expr})'
                merged[name] = f'#define {name}{pd} {expr}'
            elif kinds <= {'block', 'empty', 'expr'} and 'block' in kinds:
                def st(b):
                    if b is None or not b.strip(): return ';'
                    bb = cs.blank(b).strip()
                    return b.strip() if bb.startswith('{') else f'{{ {b.strip()}; }}'
                stmt = st(last) if last is not None else None
                for k in reversed(range(len(g.arms))):
                    if conds[k] is None: continue
                    stmt = f'if {conds[k]} {st(bodies[k])}' + (f' else {stmt}' if stmt else '')
                merged[name] = f'#define {name}{pd} {{ {stmt} }}'
            elif kinds <= {'attr', 'empty'}:
                merged[name] = f'#define {name}{pd} {fallback}'      # (attributes: the same code on PC)
            else:
                raise NotRuntime(f'{name}: a {"/".join(sorted(kinds))} macro with a value per arm')
        for i, t in renames: self.out[i] = t
        # nested switch groups are processed on their own; this group's directives go, the arms stay
        for k, a in enumerate(g.arms): self.set_line(a[2], '')
        self.set_line(g.end, '')
        for name, text in merged.items():
            first = True
            for k, d in sorted(by_name[name], key=lambda x: x[0]):
                if d[5] == 'nested':                        # (an arm's nested conditional: the merge after it)
                    if first: self.pre[d[0]].append(text); first = False
                    continue
                if first: self.set_line(d[0], text); first = False
                else: self.set_line(d[0], '')
            if name in undefs:
                u = undefs[name]
                if u[0] > by_name[name][0][1][0]: raise NotRuntime(f'#undef {name} after its new definition')
        # ORIG and DATA_AT inside the arms: gated (lines of this group's arms; nested groups' chains included)
        for k, a in enumerate(g.arms):
            first = self.dir_end.get(a[2], a[2]) + 1
            for i in range(first, (a[3] if a[3] is not None else first - 1) + 1):
                ln = self.out[i]
                if not ('ORIG' in ln or 'DATA_AT' in ln or '.orig.' in ln) or cs.DIRECTIVE.match(self.B[i]): continue
                if not (ORIG_USE.search(ln) or DATA_AT_USE.search(ln) or SECTION_USE.search(ln)): continue
                if self.dead_line(i): continue
                gid = self.tr.gates.get(self.gate_expr(self.enclosing_chain(i)))
                ln2 = ORIG_USE.sub(lambda m: f'{m.group(1)}_G({m.group(2)}, {gid})', ln)
                ln2 = SECTION_USE.sub(lambda m: f'{m.group(1)}.g{gid}{m.group(2)}', ln2)
                ln2 = DATA_AT_USE.sub(lambda m: f'DATA_AT_G({m.group(1)}, {gid})', ln2)
                self.out[i] = ln2
        # a function defined in more than one arm (the same name): each arm's renamed, one by name that picks
        names = collections.defaultdict(list)
        for fi, fn in enumerate(self.s.funcs):
            k = self.arm_of(g, fn[2]) if g.line < fn[2] <= g.end else None
            if k is not None and fn[0]: names[fn[0]].append((k, fi))
        for name, lst in names.items():
            if len(lst) > 1: self.two_arm_function(g, name, lst)
        inc_gated = self.gate_includes(g)
        gated = inc_gated or any('_G(' in self.out[i] or '.g' in self.out[i] and '.orig.' in self.out[i]
                                 for i in range(g.line, g.end + 1))
        self.site(g, 'runtime', 'always compiled' + ('; ORIG/DATA_AT gated' if gated else '')
                  + ('; headers gated at the #include' if inc_gated else '')
                  + ('; macros merged' if merged else '') + ('; a function per arm' if any(len(v) > 1 for v in names.values()) else ''),
                  'file')

    # ---- headers included inside a switch arm (rtgate, 4 Dec 2026) ------------------------------------------------
    def header_uses(self, p):
        """what a file contributes that a switch must gate: (macro uses ORIG/ORIG_KEPT/DATA_AT, literal .orig./.data_at.
        section strings), and the lines of the first kind"""
        t = self.m.text[p]
        if HDR_DEFINER.search(t): return [], [], True            # (the file that defines the macros: sf3.h)
        code = self.m.scans[p].blanked
        macro = [code.count('\n', 0, m.start()) for m in HDR_MACRO_USE.finditer(code)]
        nocom = re.sub(r'/\*.*?\*/|//[^\n]*', lambda m: re.sub(r'[^\n]', ' ', m.group(0)), t, flags=re.S)
        lit = [nocom.count('\n', 0, m.start()) for m in HDR_SECTION_LIT.finditer(nocom)]
        return macro, lit, False

    def include_closure(self, p):
        """p and every file it includes in turn (any condition: a superset of what one compile reads)"""
        seen, todo = [], [p]
        while todo:
            x = todo.pop(0)
            if x in seen: continue
            seen.append(x)
            todo += self.m.includes.get(x, [])
        return seen

    def included_before(self, x, line):
        """x is in the closure of an include of this file above `line`"""
        for i in range(line):
            m = re.match(r'\s*#\s*include\s+"([^"]+)"', self.L[i])
            q = self.m.resolve(self.f, m.group(1)) if m else None
            if q is not None and x in self.include_closure(q): return True
        return False

    def guarded(self, p):
        t = self.m.scans[p].blanked
        if re.search(r'^\s*#\s*pragma\s+once\b', t, re.M): return True
        ds = [m for m in re.finditer(r'^\s*#\s*(\w+)\s*(\w*)', t, re.M)][:2]
        return len(ds) == 2 and ds[0].group(1) == 'ifndef' and ds[1].group(1) == 'define' and ds[0].group(2) == ds[1].group(2)

    def include_hits(self, line, g):
        """the #include on `line` inside switch group g: (name, resolved path or None, [(file, n)] what its closure
        contributes). SystemExit for what cannot be gated: a literal section string in a header, a header with gates of
        its own (the section would need both), a guarded header another file includes too (only the first inclusion
        reads it), a file that defines the macros and was not included before this one"""
        m = re.match(r'\s*#\s*include\s+"([^"]+)"', self.L[line])
        if not m: return None
        name = m.group(1)
        p = self.m.resolve(self.f, name)
        where = f'{self.display}:{line + 1} `#include "{name}"` under `#{g.arms[0][0]} {g.arms[0][1]}`'
        if p is None:
            return name, None, []
        hit = []
        for x in self.include_closure(p):
            macro, lit, definer = self.header_uses(x)
            rel = os.path.relpath(x, self.m.dec).replace('\\', '/')
            if definer:
                if not self.included_before(x, line):
                    raise SystemExit(f'rt_transform: cannot gate {where}: it brings in {rel}, which defines the macros, '
                                     f'before this file has included it (the include would redefine them)')
                continue
            if lit:
                raise SystemExit(f'rt_transform: cannot gate {where}: {rel} line {lit[0] + 1} writes a section name '
                                 f'(.orig./.data_at.) as a literal, which the include\'s macros cannot redirect. Write it with '
                                 f'ORIG()/DATA_AT() in the header, or take the include out of the switch arm')
            if not macro: continue
            for h in self.m.scans[x].groups:
                if h.switch and any(h.line < l <= (h.end or h.line) for l in macro):
                    raise SystemExit(f'rt_transform: cannot gate {where}: {rel} has ORIG/DATA_AT under a switch of its own '
                                     f'(line {h.line + 1}); the section would need both gates')
            inc = [f2 for f2, lst in self.m.includes.items() for h2 in lst if h2 == x]
            if self.guarded(x) and len(inc) > 1:
                raise SystemExit(f'rt_transform: cannot gate {where}: {rel} has an include guard and is included from '
                                 f'{len(inc)} places: the first inclusion decides for all of them')
            hit.append((rel, len(macro)))
        return name, p, hit

    def gate_includes(self, g):
        """a header included inside a switch arm: its ORIG()/ORIG_KEPT()/DATA_AT() (and those of what it includes in
        turn) are gated by the arm's condition, as the .c file's own lines are. The macros are redefined around the
        #include (`#pragma push_macro`, `#define DATA_AT(a) DATA_AT_G(a, gate)`, `#pragma pop_macro` after it), so every
        use the preprocessor reaches inside it takes the gated form. True when one was gated (include_hits: what stops
        the build)"""
        done = False
        for (line, kw, rest) in g.directives:
            if kw != 'include' or line in self.inc_done or self.arm_of(g, line) is None: continue
            r = self.include_hits(line, g)
            if r is None: continue
            name, p, hit = r
            if p is None: what = 'not in the export (a header the build or the builder writes: not seen here)'
            elif not hit: what = 'no ORIG/DATA_AT/section in it'
            else:
                gid = self.tr.gates.get(self.gate_expr(self.enclosing_chain(line)))
                self.pre[line] += ['#pragma push_macro("DATA_AT")', '#pragma push_macro("ORIG")', '#pragma push_macro("ORIG_KEPT")',
                                   '#undef DATA_AT', '#undef ORIG', '#undef ORIG_KEPT',
                                   f'#define DATA_AT(a) DATA_AT_G(a, {gid})', f'#define ORIG(a) ORIG_G(a, {gid})',
                                   f'#define ORIG_KEPT(a) ORIG_KEPT_G(a, {gid})']
                end = self.dir_end.get(line, line)
                self.pre[end + 1][0:0] = ['#pragma pop_macro("DATA_AT")', '#pragma pop_macro("ORIG")', '#pragma pop_macro("ORIG_KEPT")']
                what = f'gated (gate {gid}): ' + ', '.join(f'{rel} {n} uses' for rel, n in hit)
                done = True
            self.inc_done.add(line)
            self.include_site(g, line, name, 'file', what)
        return done

    def include_site(self, g, line, name, how, what):
        self.sites.append(dict(file=self.display, line=line + 1, end=line + 1, cond=f'#include "{name}"', ctx=g.ctx, func=g.func,
                               switches=sorted(self.m.cond_switches(' '.join(a[1] for a in g.arms), self.f)), kind='include',
                               disposition='runtime' if how == 'file' else how, reason=what))

    def audit_includes(self, groups):
        """every other #include inside a switch arm (a group that is not file-scope runtime: a function's, a structure's, a
        compile-time or preprocessor one): listed with what it brings; an ORIG/DATA_AT one inside a function or a
        structure stops the build (only a file-scope arm is gated)"""
        for g in groups:
            for (line, kw, rest) in g.directives:
                if kw != 'include' or line in self.inc_done or self.arm_of(g, line) is None: continue
                if re.match(r'\s*#\s*include\s+<', self.L[line]): continue
                r = self.include_hits(line, g)
                if r is None: continue
                name, p, hit = r
                self.inc_done.add(line)
                ct = id(g) in self.tr_ct
                if hit and not ct:
                    raise SystemExit(f'rt_transform: cannot gate {self.display}:{line + 1} `#include "{name}"` under '
                                     f'`#{g.arms[0][0]} {g.arms[0][1]}`: the header has ORIG/DATA_AT ({hit[0][0]}) and the '
                                     f'conditional is not at file scope')
                how = 'compile-time' if ct else 'preprocessor'
                self.include_site(g, line, name, how, (('today\'s arm only: ' if ct else 'the preprocessor\'s: ')
                                                       + ('; '.join(f'{rel} {n} uses' for rel, n in hit) or 'no ORIG/DATA_AT/section in it')))

    def nested_arms(self, g, by_name, undefs):
        """a macro an arm of g defines inside a conditional of its own on the builder's defines, and another arm defines
        too (save_unified.h: `#if OPT_SPLIT_BATTLE` / `#ifdef SPLIT_REC_ADDR` / `#define SU_CONT_REC SPLIT_REC_ADDR` /
        `#else` / `#define SU_CONT_REC 0x060C6D4C` / `#endif` / `#else` / `#define SU_CONT_REC 0`): the nested conditional
        stays the preprocessor's, its definitions are renamed NAME__rta<arm>, and the arm's body in the merge is that name
        (by_name gets an entry for the arm, placed after the nested conditional; the renames are returned, written by file_arms once its merge holds). Before (splitrec, 29 Nov 2026) the merge
        took only g's own definitions, so the other arm's stayed unconditional after the nested ones and won: SU_CONT_REC
        was 0 whatever the switch, and with SPLIT_BATTLE on a Continue wrote the record's state byte to address 0. A form
        the rename can't take (a nested conditional of a switch, one without an #else, an arm's definition at its top level
        and in a nested conditional, two levels down, an #undef) stops the merge: the group is compile-time"""
        nested = collections.defaultdict(list)            # name -> [(arm, definition)]: in a conditional inside an arm
        renames, add = [], []                             # (written by file_arms once its merge holds)
        for d in self.s.defines:
            if g in d[4] and d[4][-1] is not g: nested[d[1]].append((self.arm_of(g, d[0]), d))
        for name, lst in nested.items():
            own = {k for k, _ in by_name.get(name, [])}
            if len(own | {k for k, _ in lst}) < 2: continue        # (one arm's only: the preprocessor's, as before)
            bad = f'{name}: defined in a nested conditional of an arm and in another arm, '
            if name in undefs: raise NotRuntime(bad + 'with an #undef')
            for k in sorted({k for k, _ in lst}):
                ds = [d for kk, d in lst if kk == k]
                if k is None or k in own: raise NotRuntime(bad + 'and at the arm\'s top level')
                h = ds[0][4][ds[0][4].index(g) + 1]
                if h.parent is not g or any(d[4][-1] is not h for d in ds):
                    raise NotRuntime(bad + 'more than one conditional down')
                if h.switch: raise NotRuntime(bad + 'the nested conditional names a switch')
                if h.arms[-1][0] != 'else' or len(ds) != len(h.arms) or {self.arm_of(h, d[0]) for d in ds} != set(range(len(h.arms))):
                    raise NotRuntime(bad + 'not once in every arm of the nested conditional')
                if any(x[1] == 'undef' and x[2].split()[:1] == [name] and h.line < x[0] < h.end for x in g.directives):
                    raise NotRuntime(bad + 'with an #undef in the nested conditional')
                params = {d[2] for d in ds}
                if len(params) != 1 or '...' in (ds[0][2] or ''): raise NotRuntime(bad + 'other parameters')
                alias = f'{name}__rta{k}'
                for d in ds:
                    ln = re.sub(r'^(\s*#\s*define\s+)%s\b' % re.escape(name), lambda m: m.group(1) + alias, self.out[d[0]], count=1)
                    if ln == self.out[d[0]]: raise NotRuntime(bad + 'a definition the rename can\'t find')
                    renames.append((d[0], ln))
                add.append((name, k, (h.end + 1, name, ds[0][2], alias + (ds[0][2] or ''), ds[0][4][:-1], 'nested', None)))
        for name, k, d in add: by_name.setdefault(name, []).append((k, d))
        return renames

    def gate_rt(self, g, k):
        """arm k of g taken, as a runtime C condition"""
        parts = []
        for kw, cond, truth in self.arm_chain(g, k):
            c = self.rtc(kw, cond)
            parts.append(c if truth else '!' + c)
        return '(' + (' && '.join(parts) if parts else '1') + ')'

    @staticmethod
    def body_kind(body):
        b = cs.blank(body).strip()
        if not b: return 'empty'
        if b.startswith('{') and b.endswith('}'): return 'block' if ';' in b else 'init'
        if re.match(r'do\s*\{', b): return 'block'
        if b.startswith('__attribute__'): return 'attr'
        if b.endswith(',') or re.fullmatch(r'("\s*"\s*)+', b): return 'init'
        return 'expr'

    def two_arm_function(self, g, name, lst):
        """name defined in several arms: arm k's is name__rt<k>; a function by the name calls the one whose arm holds"""
        heads = []
        for k, fi in lst:
            fn = self.s.funcs[fi]
            head = self.head_parts(fi)
            if head is None: raise NotRuntime(f'{name}: its head is not one the transform reads')
            heads.append((k, fi, head))
        ret, params, storage = heads[0][2]
        if any((h[2][0], h[2][1]) != (ret, params) for h in heads):
            raise NotRuntime(f'{name}: another signature per arm')
        args = self.args_of(params)
        if args is None: raise NotRuntime(f'{name}: parameters the transform cannot pass on')
        for k, fi, _ in heads:
            fn = self.s.funcs[fi]
            for i in range(fn[1], fn[2] + 1):
                if re.search(r'\b%s\s*\(' % re.escape(name), self.out[i]):
                    self.out[i] = re.sub(r'\b%s(\s*\()' % re.escape(name), name + '__rt%d\\1' % k, self.out[i], count=1)
                    break
        void = re.fullmatch(r'\s*void\s*', ret) is not None
        body = []
        for k, fi, head in heads:
            call = f'{name}__rt{k}({", ".join(args)})'
            body.append(f'if ({self.gate_rt(g, k)}) {{ {call if void else "return " + call}; {"return; " if void else ""}}}')
        body.append(f'sf3_pc_rt_none(0x{zlib_id(self.display + name):08X}u);' + ('' if void else f' return ({ret})0;'))
        sc = 'static ' if 'static' in storage else ''
        protos = ''.join(f'{sc}{ret} {name}__rt{k}({params}); ' for k, _, _ in heads)
        self.pre[g.end + 1].append(protos + f'{sc}{ret} {name}({params}) {{ {" ".join(body)} }}')

    # ---- functions ---------------------------------------------------------------------------------------------
    def head_parts(self, fi):
        """(return type, parameter list text, storage words) of function fi's head, or None"""
        name, hl, ol, cl, _ = self.s.funcs[fi]
        if hl is None or not name: return None
        col = self.B[ol].find('{')
        lines = []
        for i in range(hl, ol + 1):
            if cs.DIRECTIVE.match(self.B[i]): continue
            lines.append(self.B[i][:col] if i == ol else self.B[i])
        h = ' '.join(' '.join(lines).split())
        storage = ' '.join(sorted(set(STORAGE.findall(h))))
        h = strip_attrs(h)
        h = STORAGE.sub(' ', h)
        m = None
        for mm in re.finditer(r'\b%s\s*\(' % re.escape(name), h): m = mm
        if not m: return None
        e = balanced_end(h, m.end() - 1)
        ret = ' '.join(h[:m.start()].split())
        params = h[m.end():e - 1].strip()
        if not ret: return None
        return ret, params, storage

    @staticmethod
    def args_of(params):
        p = params.strip()
        if p in ('', 'void'): return []
        out = []
        for x in split_top(p):
            if x.strip() == '...': return None
            n = param_name(x)
            if not n: return None
            out.append(n)
        return out

    def ifable(self, g):
        """a group inside a function that can be a C if: whole statements in every arm, nothing declared or labelled"""
        if any(k in ('define', 'undef', 'include', 'error') for _, k, _ in g.directives): return False
        if g.prev_tok not in (';', '{', '}', ':', None): return False
        if not all(n[0] == 0 and n[1] == 0 and n[2] >= 0 for n in g.arm_nets): return False
        for t in g.arm_text:
            p = arm_props(t)
            if not p['stmt'] or p['decl'] or p['case'] or p['label']: return False
            first = ' '.join(t).split()
            if first and re.match(r'else(?![\w])', first[0]): return False
            # a declaration in a nested block: an if would put that local in the function's frame with the switch off
            # too (an array or a local whose address is taken lives on the PC's copy of the Saturn stack, and the
            # frame's size moves every callee's stack, which code reading unwritten stack sees): written per
            # combination instead, so today's combination is today's function
            toks = re.findall(r'[A-Za-z_]\w*|[{};()]|\S', ' '.join(t))
            for i, tk in enumerate(toks):
                if tk in cs.DECL_START and tk not in ('const', 'volatile', 'void') and (i == 0 or toks[i - 1] in ('{', ';', '}')):
                    return False
        return True

    def if_lines(self, g):
        """{line: text} of g's directives as C"""
        out = {}
        for k, a in enumerate(g.arms):
            if k == 0: out[a[2]] = f'if ({self.rtc(a[0], a[1])}) {{'
            elif a[0] == 'elif': out[a[2]] = f'}} else if ({self.rtc(a[0], a[1])}) {{'
            else: out[a[2]] = '} else {'
        out[g.end] = '}'
        return out

    def function(self, fi, gs):
        if not gs: return
        name = self.s.funcs[fi][0]
        force = (self.display, name) in self.tr.force_variants
        var = [g for g in gs if force or not self.ifable(g)]
        kept = self.keep()
        try:
            if not var:
                lines = {}
                for g in gs:
                    self.at = g.line
                    lines.update(self.if_lines(g))
                for i, t in lines.items(): self.set_line(i, t)
                for g in gs:
                    self.done.add(id(g))
                    self.site(g, 'runtime', 'if', 'function: statements')
                return
            self.variants(fi, gs, var)
        except NotRuntime as e:
            self.undo(kept)
            if isinstance(e, CapRefused):
                print(f'rt_transform: CAP: {self.display}: {name} stays compile-time: {e}', flush=True)
            for g in gs: self.compile_time(g, f'{name}: {e}')

    def variants(self, fi, gs, var):
        name, hl, ol, cl, _ = self.s.funcs[fi]
        if cl is None: raise NotRuntime('the function\'s end was not found')
        hp = self.head_parts(fi)
        if hp is None: raise NotRuntime('its head is not one the transform reads')
        ret, params, storage = hp
        args = self.args_of(params)
        if args is None: raise NotRuntime('parameters the transform cannot pass on (...)')
        # the variants go before the function's head (before a conditional holding its first line), with the helpers
        # their conditions need
        at = hl
        for g in self.s.groups:
            if g.line <= hl <= (g.end or g.line) and (g.end or g.line) < ol: at = min(at, g.line)
        self.at = at
        # the key: the distinct conditions of the groups that need variants; every group of the function whose
        # conditions are all among them is resolved by the key, the others are ifs
        conds = []
        for g in var:
            for a in g.arms:
                if a[0] != 'else':
                    c = self.norm(a[0], a[1])
                    if c not in conds: conds.append(c)
        keyed = [g for g in gs if all(a[0] == 'else' or self.norm(a[0], a[1]) in conds for a in g.arms)]
        others = [g for g in gs if g not in keyed]
        for g in others:
            if not self.ifable(g): raise NotRuntime('a group that is neither keyed nor an if')
        rts = [self.rtc('if', c) for c in conds]
        keys = self.reachable(conds)
        if len(keys) > MAX_KEYS: raise CapRefused(f'{len(keys)} combinations of {len(conds)} conditions (more than {MAX_KEYS})')
        col = self.B[ol].find('{')
        if col < 0 or not self.B[cl].rstrip().endswith('}'):
            raise NotRuntime('the body\'s braces are not where the transform expects them')
        if_text = {}
        for g in others: if_text.update(self.if_lines(g))
        texts = []
        for key in keys:
            body = []
            for i in range(ol, cl + 1):
                ln = self.out[i] if i != ol else self.L[i][col:]
                drop = False
                for g in keyed:
                    if not (g.line <= i <= g.end): continue
                    if i == g.end or any(a[2] <= i <= self.dir_end.get(a[2], a[2]) for a in g.arms):
                        drop = True; break
                    k = self.arm_of(g, i)
                    if k is None or k != self.choice(g, conds, key): drop = True; break
                if drop: body.append(''); continue
                if i in if_text: body.append(if_text[i]); continue
                if any(a < i <= self.dir_end.get(a, a) for a in if_text): body.append(''); continue
                body.append(ln)
            texts.append(body)
        uniq, which = [], []                              # identical bodies share one function
        for t in texts:
            if t in uniq: which.append(uniq.index(t))
            else: which.append(len(uniq)); uniq.append(t)
        void = re.fullmatch(r'\s*void\s*', ret) is not None
        sc = 'static ' if 'static' in storage else ''
        ins = []
        if re.search(r'\b%s\s*\(' % re.escape(name), '\n'.join(sum(uniq, []))):
            ins.append(f'{sc}{ret} {name}({params});')
        # macros of this file merged per condition, used in the body, on conditions the key holds: each variant has
        # its key's arm (a body naming what only that arm's code declares: a local under the same condition)
        pinned = [(m, v) for m, v in self.merged.items() if all(c in conds for c, _ in v[1])
                  and re.search(r'\b%s\b' % re.escape(m), '\n'.join(self.L[ol:cl + 1]))]
        # macros the body itself defines (#define w (fr.w) for a local): each variant starts from the state before
        # the function; after them the state the function leaves today (today's variant's directives again)
        own = []
        for i in range(ol, cl + 1):
            d = cs.DIRECTIVE.match(self.B[i])
            if d and d.group(1) in ('define', 'undef'):
                n = d.group(2).split('(')[0].split()[0]
                if n not in own: own.append(n)
        for k, body in enumerate(uniq):
            key = keys[which.index(k)]
            ins += [f'#pragma push_macro("{m}")' for m in own]
            for m, (pd, arms, other) in pinned:
                b = next((bb for c, bb in arms if key[conds.index(c)]), other)
                ins += [f'#pragma push_macro("{m}")', f'#undef {m}', f'#define {m}{pd} {b if b is not None else ""}']
            ins.append(f'#line {ol + 1} "{self.display}"')
            body = list(body)
            body[0] = f'static {ret} {name}__rt{k}({params}) ' + body[0]
            ins += body
            ins += [f'#pragma pop_macro("{m}")' for m, _ in pinned]
            ins += [f'#pragma pop_macro("{m}")' for m in own]
        if own:                                           # (after the function: its head may name them, as today)
            today, tail = uniq[0], []
            j = 0
            while j < len(today):
                d = cs.DIRECTIVE.match(cs.blank(today[j]))
                if d and d.group(1) in ('define', 'undef'):
                    while True:
                        tail.append(today[j])
                        if not today[j].rstrip().endswith('\\') or j + 1 >= len(today): break
                        j += 1
                j += 1
            if cl + 1 < len(self.L): self.pre[cl + 1] += tail
        self.pre[at] += ins
        kexpr = ' | '.join(f'({r} ? {1 << b}u : 0u)' for b, r in enumerate(rts)) or '0u'
        cases = []
        for key, k in zip(keys, which):
            v = sum(1 << b for b, x in enumerate(key) if x)
            call = f'{name}__rt{k}({", ".join(args)})'
            cases.append(f'case {v}u: ' + (f'{call}; return;' if void else f'return {call};'))
        fid = zlib_id(self.display + ':' + name)
        tail = f'default: sf3_pc_rt_none(0x{fid:08X}u);' + ('' if void else f' return ({ret})0;')
        self.out[ol] = self.L[ol][:col] + f'{{ unsigned rt_key_ = {kexpr}; switch (rt_key_) {{ {" ".join(cases)} {tail} }} }}'
        for i in range(ol + 1, cl + 1): self.out[i] = ''
        for g in gs:
            self.done.add(id(g))
            self.site(g, 'runtime', f'variants: {name} written {len(uniq)} ways ({len(conds)} conditions)' if g in keyed
                      else 'if (inside a function with variants)', 'function: variants' if g in keyed else 'function: statements')

    def choice(self, g, conds, key):
        for k, a in enumerate(g.arms):
            if a[0] == 'else': return k
            if key[conds.index(self.norm(a[0], a[1]))]: return k
        return None

    def reachable(self, conds):
        """the combinations of the conditions' values the switches can produce (a condition naming anything but
        switches and macros of them: both values)"""
        pure, sws, consts = [], set(), collections.defaultdict(set)
        for c in conds:
            other = []

            def dfn(m):
                n = m.group(1) or m.group(2)
                if self.is_switch(n) or n == 'PLATFORM_PC': return '1'
                # (sync, 29 Nov 2026) a macro this file's or another file's merge made always defined: its condition, so
                # each combination has its value (x032_list's `#ifdef SU_SYNC`, SU_SYNC defined under BANK_SYNC &&
                # SCENARIO_BANKS). Any other name: both values. (Before, the placeholder for one, RTX, was itself
                # expanded to 0 as a name no file defines, so the combinations with it true had no variant and stopped
                # in sf3_pc_rt_none.)
                if n in self.defined_cond: return '(' + self.defined_cond[n] + ')'
                d = self.tr.defined_cond.get(n)
                if d and d[1] in self.m.vis[self.f]: return '(' + d[0] + ')'
                if self.known_undefined(n): return '0'
                other.append(n)
                return '0'
            try:
                e = self.expand(re.sub(r'\bPLATFORM_PC\b', '1', DEFINED.sub(dfn, c)))
                ok = not other and all(self.is_switch(t) for t in cs.idents(e))
            except NotRuntime:
                ok, e = False, ''
            pure.append(e if ok else None)
            if ok:
                for t in cs.idents(e):
                    sws.add(t[4:])
                    for n in NUM.findall(e): consts[t[4:]].add(int(n, 16) if n[:2] in ('0x', '0X') else int(n))
        sw = sorted(sws)
        cand = []
        for n in sw:
            v = {0, 1, self.m.defaults[n]}
            for c in consts[n]: v |= {max(c - 1, 0), c, c + 1}
            cand.append(sorted(v))
        total = 1
        for c in cand: total *= len(c)
        if total > MAX_VALUES: raise CapRefused(f'too many switch values to enumerate ({total}, more than {MAX_VALUES})')
        keys = set()
        free = [i for i, p in enumerate(pure) if p is None]
        for vals in itertools.product(*cand):
            env = dict(self.m.defaults, **dict(zip(sw, vals)))
            base = [None if p is None else bool(self.m.eval_default(p, values=env)) for p in pure]
            for fv in itertools.product([False, True], repeat=len(free)):
                k = list(base)
                for i, x in zip(free, fv): k[i] = x
                keys.add(tuple(k))
        today = tuple(bool(self.m.eval_default(p)) if p is not None else False for p in pure)
        return sorted(keys, key=lambda k: (k != today, k))


class Transform:
    """the whole build's transform: the model, the gates, the per-file results"""

    def __init__(self, model, force_variants=(), force_ct=None, cmdline=()):
        self.model = model
        self.gates = Gates()
        self.defined_cond = {}            # macro -> (its definedness as a runtime condition, the file defining it)
        self.force_variants = set(force_variants)
        self.force_ct = {}                            # file -> [hand entries]: the sites that stay compile-time
        for e in force_ct or []: self.force_ct.setdefault(e['file'], []).append(e)
        self.hand_used = set()
        self.cmdline = set(cmdline)                   # names some unit's -D defines

    def check_hand(self):
        """every hand entry found its block (a file the build no longer has would leave its entry unused)"""
        bad = [e for es in self.force_ct.values() for e in es if id(e) not in self.hand_used]
        if bad: raise SystemExit('rt_hand.json compile_time entries whose file the build does not have: ' +
                                 ', '.join(f"{e['file']} `#if {e['if']}`" for e in bad))

    def file(self, f, display=None):
        t = FileT(self, f, display)
        text = t.run()
        for n, c in t.defined_cond.items(): self.defined_cond.setdefault(n, (c, f))
        return text, t.sites
