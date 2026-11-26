"""The C front end of the id-site checker: a small preprocessor (conditionals by a switch configuration, macros expanded
on their line), a tokenizer, the split into functions and data tables, a statement walker and an expression parser.

It is made for the SF3Sync decompilation's C (Ghidra-derived functions, hand-written C, scene files) and errs on the side
of reading on: a construct it cannot parse is skipped, never fatal. Line numbers are always the source file's.
"""
import os, re

# ------------------------------------------------------------------------------------------------------------ tokens
TOKEN_RE = re.compile(r'''
 (?P<ws>[ \t\r\f\v\n]+)
|(?P<num>0[xX][0-9A-Fa-f]+[uUlL]*|\d+\.\d*(?:[eE][-+]?\d+)?[fFlL]?|\.\d+(?:[eE][-+]?\d+)?[fFlL]?|\d+[uUlL]*)
|(?P<id>[A-Za-z_]\w*)
|(?P<chr>L?'(?:\\.|[^'\\])*')
|(?P<str>L?"(?:\\.|[^"\\])*")
|(?P<op>\.\.\.|<<=|>>=|->|\+\+|--|<<|>>|<=|>=|==|!=|&&|\|\||\+=|-=|\*=|/=|%=|&=|\|=|\^=|\#\#|[-+*/%&|^~!<>=?:;,.()\[\]{}\#\\@$`])
|(?P<other>.)
''', re.X)


class Tok:
    __slots__ = ('k', 'v', 'line')

    def __init__(self, k, v, line):
        self.k, self.v, self.line = k, v, line

    def __repr__(self):
        return '%s:%r@%d' % (self.k, self.v, self.line)


def tokenize(text, line):
    out = []
    for m in TOKEN_RE.finditer(text):
        k = m.lastgroup
        if k == 'ws':
            continue
        out.append(Tok(k, m.group(), line))
    return out


def num_value(s):
    s = s.rstrip('uUlL')
    try:
        if s[:2] in ('0x', '0X'):
            return int(s, 16)
        if '.' in s or 'e' in s or 'E' in s:
            return None
        if len(s) > 1 and s[0] == '0':
            return int(s, 8)
        return int(s)
    except ValueError:
        return None


def chr_value(s):
    body = s[s.index("'") + 1:-1]
    esc = {'n': 10, 't': 9, 'r': 13, '0': 0, '\\': 92, "'": 39, '"': 34, 'a': 7, 'b': 8, 'f': 12, 'v': 11}
    if body.startswith('\\'):
        if body[1:2] == 'x':
            return int(body[2:], 16) & 0xFF
        if body[1:2].isdigit():
            return int(body[1:], 8) & 0xFF
        return esc.get(body[1:2], 0)
    return ord(body[0]) if body else 0


# ------------------------------------------------------------------------------------------------------------ comments
def strip_comments(text):
    """Comments replaced by spaces, newlines kept (so line numbers hold)."""
    out, i, n = [], 0, len(text)
    while i < n:
        c = text[i]
        if c == '/' and i + 1 < n and text[i + 1] == '*':
            j = text.find('*/', i + 2)
            j = n if j < 0 else j + 2
            out.append(''.join('\n' if ch == '\n' else ' ' for ch in text[i:j]))
            i = j
        elif c == '/' and i + 1 < n and text[i + 1] == '/':
            j = text.find('\n', i)
            j = n if j < 0 else j
            i = j
        elif c in '"\'':
            j = i + 1
            while j < n and text[j] != c and text[j] != '\n':
                j += 2 if text[j] == '\\' else 1
            out.append(text[i:j + 1])
            i = j + 1
        else:
            out.append(c)
            i += 1
    return ''.join(out)


def logical_lines(text):
    """(first physical line number, text) per logical line: backslash continuations joined."""
    phys = text.split('\n')
    out, i = [], 0
    while i < len(phys):
        start, cur = i + 1, phys[i]
        while cur.endswith('\\') and i + 1 < len(phys):
            i += 1
            cur = cur[:-1] + ' ' + phys[i]
        out.append((start, cur))
        i += 1
    return out


# ------------------------------------------------------------------------------------------------------------ macros
class Macro:
    __slots__ = ('name', 'params', 'body', 'variadic', 'file', 'line', 'alias')

    def __init__(self, name, params, body, variadic, file, line):
        self.name, self.params, self.body, self.variadic, self.file, self.line = name, params, body, variadic, file, line
        self.alias = None           # a function's address when the macro only names it (CALLF or a cast constant)


ALIAS_RES = (re.compile(r'^\s*CALLF\s*\(\s*(?:FN1ST\s*\(|FN\s*\()?\s*(0x[0-9A-Fa-f]+)'),
             re.compile(r'^\s*\(\s*\(\s*[\w\s\*]+\(\s*\*\s*\)\s*\([^()]*\)\s*\)\s*\(?\s*(0x[0-9A-Fa-f]+)\s*\)?\s*\)\s*$'))


DEFINE_RE = re.compile(r'\s*#\s*define\s+([A-Za-z_]\w*)(\(([^)]*)\))?\s*(.*)$', re.S)
# never expanded: the call and address helpers are read by name (CALLF's address names the callee), the function
# attributes carry the Saturn address
KEEP = {'CALLF', 'FN', 'FN1ST', 'ORIG', 'ORIG_KEPT', 'HELPER', 'NO_TABLES', '__attribute__', 'defined'}


def parse_define(text, file, line):
    m = DEFINE_RE.match(text)
    if not m:
        return None
    name, fl, params, body = m.group(1), m.group(2), m.group(3), m.group(4)
    if fl is not None and text[m.start(2) - 1:m.start(2)].isspace():
        fl = None            # "#define X (a)": an object-like macro whose body starts with a parenthesis
    if fl is not None:
        ps = [p.strip() for p in params.split(',') if p.strip()]
        variadic = bool(ps) and ps[-1].endswith('...')
        if variadic:
            ps[-1] = ps[-1][:-3].strip() or '__VA_ARGS__'
        return Macro(name, ps, tokenize(body, line), variadic, file, line)
    m2 = Macro(name, None, tokenize(body, line), False, file, line)
    for r in ALIAS_RES:
        a = r.match(body)
        if a:
            m2.alias = int(a.group(1), 16)
            break
    return m2


def _collect_args(toks, i):
    """toks[i] is '('; the argument token lists and the index after ')' (None if unbalanced)."""
    depth, args, cur, j = 0, [], [], i
    while j < len(toks):
        t = toks[j]
        if t.v == '(' and t.k == 'op':
            depth += 1
            if depth > 1:
                cur.append(t)
        elif t.v == ')' and t.k == 'op':
            depth -= 1
            if depth == 0:
                args.append(cur)
                return args, j + 1
            cur.append(t)
        elif t.v == ',' and t.k == 'op' and depth == 1:
            args.append(cur)
            cur = []
        else:
            cur.append(t)
        j += 1
    return None, None


def expand(toks, macros, line, hide=frozenset(), depth=0):
    """Macro expansion of a token list (one logical line). Hidden names (a macro inside its own body) and KEEP stay."""
    if depth > 40:
        return toks
    out, i, n = [], 0, len(toks)
    while i < n:
        t = toks[i]
        m = macros.get(t.v) if t.k == 'id' and t.v not in hide and t.v not in KEEP else None
        if m is not None and m.alias is not None:
            m = None
        if m is None:
            out.append(t)
            i += 1
            continue
        if m.params is None:
            body = [Tok(b.k, b.v, line) for b in m.body]
            out.extend(expand(body, macros, line, hide | {m.name}, depth + 1))
            i += 1
            continue
        if i + 1 >= n or toks[i + 1].v != '(':
            out.append(t)
            i += 1
            continue
        args, j = _collect_args(toks, i + 1)
        if args is None:
            out.append(t)
            i += 1
            continue
        if len(args) == 1 and not args[0] and not m.params:
            args = []
        names = list(m.params)
        amap = {}
        for k, p in enumerate(names):
            if m.variadic and k == len(names) - 1:
                rest = []
                for a in args[k:]:
                    if rest:
                        rest.append(Tok('op', ',', line))
                    rest.extend(a)
                amap[p] = rest
            else:
                amap[p] = args[k] if k < len(args) else []
        if m.variadic and '__VA_ARGS__' not in amap:
            amap['__VA_ARGS__'] = amap.get(names[-1], [])
        body, b = [], m.body
        k = 0
        while k < len(b):
            bt = b[k]
            if bt.v == '#' and k + 1 < len(b) and b[k + 1].v in amap:
                body.append(Tok('str', '"%s"' % ' '.join(x.v for x in amap[b[k + 1].v]), line))
                k += 2
                continue
            if k + 1 < len(b) and b[k + 1].v == '##':
                left = amap[bt.v] if bt.v in amap else [bt]
                k += 2
                right_t = b[k] if k < len(b) else None
                right = (amap[right_t.v] if right_t is not None and right_t.v in amap else ([right_t] if right_t else []))
                glued = (left[-1].v if left else '') + (right[0].v if right else '')
                body.extend(Tok(x.k, x.v, line) for x in left[:-1])
                body.extend(tokenize(glued, line))
                body.extend(Tok(x.k, x.v, line) for x in right[1:])
                k += 1
                continue
            if bt.k == 'id' and bt.v in amap:
                body.extend(expand([Tok(x.k, x.v, line) for x in amap[bt.v]], macros, line, hide, depth + 1))
            else:
                body.append(Tok(bt.k, bt.v, line))
            k += 1
        out.extend(expand(body, macros, line, hide | {m.name}, depth + 1))
        i = j
    return out


# ------------------------------------------------------------------------------------------------------------ preprocessor
COND_RE = re.compile(r'\s*#\s*(if|ifdef|ifndef|elif|else|endif|define|undef|include|error|pragma|line|warning)\b(.*)$', re.S)


class Pre:
    """Preprocesses files for one switch configuration.

    config 'orig': every OPT_<NAME> at its options.h default (the Saturn reference build, what the C was before an
    Extension); 'on': every OPT_<NAME> set to 1 (the Extensions' code paths). PLATFORM_PC is never defined: the shared
    C's PC-only paths are read in the 'on' run only when they are guarded by an OPT_ switch."""

    def __init__(self, include_dirs, opt_defaults, config, extra_defines=None):
        self.include_dirs = include_dirs
        self.config = config
        self.base = {}
        for name, val in opt_defaults.items():
            v = '1' if config == 'on' else val
            self.base[name] = Macro(name, None, tokenize(v, 0), False, '<config>', 0)
        for name, val in (extra_defines or {}).items():
            self.base[name] = Macro(name, None, tokenize(str(val), 0), False, '<config>', 0)
        self.header_cache = {}
        self.warnings = []

    # the value of a #if expression
    def eval_cond(self, text, macros, line):
        text = re.sub(r'\bdefined\s*\(\s*(\w+)\s*\)|\bdefined\s+(\w+)',
                      lambda m: '1' if (m.group(1) or m.group(2)) in macros else '0', text)
        toks = expand(tokenize(text, line), macros, line)
        parts = []
        for t in toks:
            if t.k == 'num':
                v = num_value(t.v)
                parts.append(str(v if v is not None else 0))
            elif t.k == 'chr':
                parts.append(str(chr_value(t.v)))
            elif t.k == 'id':
                parts.append('0')
            elif t.v == '&&':
                parts.append(' and ')
            elif t.v == '||':
                parts.append(' or ')
            elif t.v == '!':
                parts.append(' not ')
            elif t.v == '/':
                parts.append('//')
            elif t.v == '?' or t.v == ':':
                return self._ternary(toks, macros, line)
            else:
                parts.append(t.v)
        try:
            return bool(eval(''.join(parts), {'__builtins__': {}}, {}))
        except Exception:
            self.warnings.append('#if not evaluated (taken as 0) at line %d: %s' % (line, text.strip()[:80]))
            return False

    def _ternary(self, toks, macros, line):
        self.warnings.append('#if with ?: taken as 0 at line %d' % line)
        return False

    def find_include(self, name, cur_dir):
        for d in [cur_dir] + list(self.include_dirs):
            p = os.path.join(d, name)
            if os.path.isfile(p):
                return os.path.normpath(p)
        return None

    def run(self, path, macros=None, emit=True, seen=None):
        """Returns (lines, macros): lines = [(line, tokens, switch_stack)] for the active code lines of path (macros
        expanded), when emit; macros = the table after the file (headers included)."""
        macros = dict(self.base) if macros is None else macros
        seen = set() if seen is None else seen
        try:
            raw = open(path, encoding='utf-8', errors='replace').read()
        except OSError:
            return [], macros
        text = strip_comments(raw)
        cur_dir = os.path.dirname(path)
        lines_out = []
        # stack entries: [active, taken, parent_active, switch_label]
        stack = []
        active = True
        pending = None              # a code line whose macro call continues on the next lines
        for ln, s in logical_lines(text):
            st = s.lstrip()
            if st.startswith('#'):
                m = COND_RE.match(st)
                if not m:
                    continue
                d, rest = m.group(1), m.group(2)
                if d in ('if', 'ifdef', 'ifndef'):
                    if not active:
                        stack.append([False, True, False, None, None])
                    else:
                        if d == 'if':
                            v = self.eval_cond(rest, macros, ln)
                        elif d == 'ifdef':
                            v = rest.strip().split()[0] in macros if rest.strip() else False
                        else:
                            v = rest.strip().split()[0] not in macros if rest.strip() else True
                        label = self._label(d, rest)
                        stack.append([v, v, True, label if v else None, label])
                        active = v
                elif d == 'elif':
                    if not stack:
                        continue
                    top = stack[-1]
                    if not top[2] or top[1]:
                        top[0] = False
                    else:
                        v = self.eval_cond(rest, macros, ln)
                        top[0] = v
                        top[1] = v
                        if v and len(top) > 4:
                            top[3] = 'elif ' + rest.strip()[:60]
                    active = top[0] and top[2]
                elif d == 'else':
                    if not stack:
                        continue
                    top = stack[-1]
                    top[0] = top[2] and not top[1]
                    top[1] = True
                    if top[0] and len(top) > 4 and top[4]:
                        top[3] = 'else of ' + top[4]
                    active = top[0]
                elif d == 'endif':
                    if stack:
                        stack.pop()
                    active = all(x[0] for x in stack)
                elif not active:
                    continue
                elif d == 'define':
                    mac = parse_define(st, path, ln)
                    if mac:
                        macros[mac.name] = mac
                elif d == 'undef':
                    macros.pop(rest.strip(), None)
                elif d == 'include':
                    mi = re.match(r'\s*"([^"]+)"', rest)
                    if mi:
                        p = self.find_include(mi.group(1), cur_dir)
                        if p and p not in seen:
                            seen.add(p)
                            self.run(p, macros, emit=False, seen=seen)
                continue
            if not active or not emit:
                continue
            if not s.strip():
                continue
            toks = tokenize(s, ln)
            if pending is not None:
                toks = pending[1] + toks
                ln0 = pending[0]
                if _paren_balance(toks) > 0 and ln - ln0 < 12:
                    pending = (ln0, toks)
                    continue
                pending = None
                lines_out.append((ln0, expand(_relined(toks, ln0, keep=True), macros, ln0), self._switches(stack)))
                continue
            if _paren_balance(toks) > 0 and _starts_macro_call(toks, macros):
                pending = (ln, toks)
                continue
            lines_out.append((ln, _expand_keep_lines(toks, macros), self._switches(stack)))
        if pending is not None:
            lines_out.append((pending[0], expand(pending[1], macros, pending[0]), self._switches(stack)))
        return lines_out, macros

    @staticmethod
    def _label(d, rest):
        r = rest.strip()
        if 'OPT' not in r:
            return None
        return ('#if ' if d == 'if' else '#' + d + ' ') + re.sub(r'\s+', ' ', r)[:80]

    @staticmethod
    def _switches(stack):
        labs = [x[3] for x in stack if len(x) > 3 and x[3]]
        return ' / '.join(labs)


def _paren_balance(toks):
    b = 0
    for t in toks:
        if t.k == 'op':
            if t.v == '(':
                b += 1
            elif t.v == ')':
                b -= 1
    return b


def _starts_macro_call(toks, macros):
    """An unbalanced line that opens a function-like macro's arguments (joined with the next lines to expand it)."""
    b = 0
    for i, t in enumerate(toks):
        if t.k == 'op' and t.v == '(':
            b += 1
        elif t.k == 'op' and t.v == ')':
            b -= 1
        if t.k == 'id' and i + 1 < len(toks) and toks[i + 1].v == '(':
            m = macros.get(t.v)
            if m is not None and m.params is not None and t.v not in KEEP:
                # this call's own parentheses must be the unbalanced ones
                sub = toks[i + 1:]
                if _paren_balance(sub) > 0:
                    return True
    return False


def _relined(toks, line, keep=False):
    return toks if keep else [Tok(t.k, t.v, line) for t in toks]


def _expand_keep_lines(toks, macros):
    if not toks:
        return toks
    return expand(toks, macros, toks[0].line)


def parse_options(path):
    """OPT_<NAME> defaults from options.h (`#ifndef OPT_X` then `#define OPT_X v`)."""
    t = open(path, encoding='utf-8', errors='replace').read()
    out = {}
    for m in re.finditer(r'^#ifndef\s+(OPT_\w+)[^\n]*\n(?:(?!#)[^\n]*\n)*?#define\s+\1\s+(\S+)', t, re.M):
        out[m.group(1)] = m.group(2)
    return out


# ------------------------------------------------------------------------------------------------------------ types
BASE_TYPES = {
    'char': 1, 'signed': 4, 'unsigned': 4, 'short': 2, 'int': 4, 'long': 4, 'float': 4, 'double': 8, 'void': 0,
    '_Bool': 1, 'u8': 1, 's8': 1, 'u16': 2, 's16': 2, 'u32': 4, 's32': 4, 'u64': 8, 's64': 8, 'undefined': 1,
    'undefined1': 1, 'byte': 1, 'uchar': 1, 'undefined2': 2, 'word': 2, 'ushort': 2, 'undefined4': 4, 'dword': 4,
    'uint': 4, 'ulong': 4, 'undefined8': 8, 'ulonglong': 8, 'longlong': 8, 'bool': 4, 'code': 4, 'size_t': 4,
    'int8_t': 1, 'uint8_t': 1, 'int16_t': 2, 'uint16_t': 2, 'int32_t': 4, 'uint32_t': 4, 'Fixed32': 4,
    'gh_undefined1': 1, 'gh_undefined2': 2, 'gh_undefined4': 4, 'gh_undefined': 1, 'gh_byte': 1, 'gh_word': 2,
    'gh_dword': 4, 'gh_uint': 4, 'gh_ushort': 2, 'gh_uchar': 1, 'gh_bool': 4, 'gh_code': 4, 'gh_char': 1,
}
QUALIFIERS = {'const', 'volatile', 'static', 'extern', 'register', 'inline', '__inline', 'restrict', '__restrict',
              'auto', 'struct', 'union', 'enum', 'signed', 'unsigned'}


class TypeInfo:
    __slots__ = ('width', 'ptr', 'signed', 'name')

    def __init__(self, width, ptr, signed=False, name=''):
        self.width, self.ptr, self.signed, self.name = width, ptr, signed, name

    def deref_width(self):
        return self.width if self.ptr == 1 else 4

    def __repr__(self):
        return '%s%s' % (self.name or 'w%d' % self.width, '*' * self.ptr)


def is_type_word(t, typedefs):
    return t.k == 'id' and (t.v in BASE_TYPES or t.v in QUALIFIERS or t.v in typedefs or t.v.startswith('gh_')
                            or t.v.startswith('undefined'))


def parse_type(toks, typedefs):
    """A type from tokens (a cast's inside or a declaration's specifiers + pointer stars); None if not a type."""
    if not toks:
        return None
    width, ptr, signed, name, seen_base, i = 4, 0, False, '', False, 0
    while i < len(toks):
        t = toks[i]
        if t.k == 'id':
            if t.v in ('struct', 'union', 'enum'):
                name = t.v + ' ' + (toks[i + 1].v if i + 1 < len(toks) else '')
                width = 4 if t.v == 'enum' else 0
                seen_base = True
                i += 2
                continue
            if t.v in QUALIFIERS:
                if t.v == 'signed':
                    signed = True
                i += 1
                continue
            if t.v in BASE_TYPES or t.v.startswith('gh_') or t.v.startswith('undefined'):
                w = BASE_TYPES.get(t.v, 4)
                if t.v in ('short',):
                    width = 2
                elif t.v in ('long', 'int') and seen_base and width in (1, 2):
                    pass
                else:
                    width = w
                if t.v.startswith('s') and t.v[1:].isdigit() or t.v in ('short', 'int', 'long', 'char', 'longlong'):
                    signed = True
                name = name or t.v
                seen_base = True
                i += 1
                continue
            if t.v in typedefs:
                td = typedefs[t.v]
                width, signed, name = td.width, td.signed, t.v
                ptr += td.ptr
                seen_base = True
                i += 1
                continue
            return None
        if t.v == '*':
            ptr += 1
            i += 1
            continue
        if t.v in ('(', ')') and seen_base:
            # a function pointer type "ret (*)(args)": a pointer, width 4
            return TypeInfo(4, max(ptr, 1), False, name + ' (*)()')
        return None
    if not seen_base:
        return None
    return TypeInfo(width, ptr, signed, name)


def collect_typedefs(paths):
    """typedef names from headers: simple ones get their width and pointer depth."""
    tds = {}
    for p in paths:
        try:
            t = strip_comments(open(p, encoding='utf-8', errors='replace').read())
        except OSError:
            continue
        for m in re.finditer(r'\btypedef\s+([^;{]*?)\s*;', t):
            body = m.group(1)
            parts = body.replace('*', ' * ').split(',')
            first = tokenize(parts[0], 0)
            if not first:
                continue
            spec, last = first[:-1], first[-1]
            ti = parse_type([x for x in spec if x.v != '*'], tds) or TypeInfo(4, 0, False, '')
            nptr = sum(1 for x in spec if x.v == '*')
            if last.k == 'id':
                tds[last.v] = TypeInfo(ti.width, nptr, ti.signed, last.v)
            for extra in parts[1:]:
                et = tokenize(extra, 0)
                if et and et[-1].k == 'id':
                    tds[et[-1].v] = TypeInfo(ti.width, sum(1 for x in et if x.v == '*'), ti.signed, et[-1].v)
        for m in re.finditer(r'\btypedef\s+(?:struct|union)\s*\w*\s*\{', t):
            depth, j = 1, m.end()
            while j < len(t) and depth:
                if t[j] == '{':
                    depth += 1
                elif t[j] == '}':
                    depth -= 1
                j += 1
            mm = re.match(r'\s*(\w+)', t[j:])
            if mm:
                tds[mm.group(1)] = TypeInfo(0, 0, False, mm.group(1))
        for m in re.finditer(r'\btypedef\s+[\w\s\*]+\(\s*\*?\s*(\w+)\s*\)\s*\(', t):
            tds[m.group(1)] = TypeInfo(4, 0, False, m.group(1))
    return tds


# ------------------------------------------------------------------------------------------------------------ units
class Func:
    __slots__ = ('name', 'addr', 'params', 'ret', 'body', 'line', 'end', 'file', 'decl_line', 'export')

    def __init__(self):
        self.name = self.addr = self.ret = self.export = None
        self.params, self.body = [], []


class DataTable:
    __slots__ = ('name', 'type', 'line', 'end', 'values', 'file', 'dims', 'addr')

    def __init__(self, name, typ, line, end, values, file, dims):
        self.name, self.type, self.line, self.end, self.values, self.file, self.dims = name, typ, line, end, values, file, dims
        self.addr = None            # DATA_AT(addr): the Saturn address the table is placed at


ATTR_ADDR_RE = re.compile(r'^(ORIG|ORIG_KEPT|HELPER)$')


def split_units(lines, typedefs, path):
    """The file's top level: functions (with ORIG/HELPER addresses) and initialised data tables, plus global
    declarations (name -> TypeInfo)."""
    toks = []
    switch_at = {}
    for ln, tl, sw in lines:
        toks.extend(tl)
        if sw:
            switch_at[ln] = sw
    funcs, tables, globs = [], [], {}
    i, n = 0, len(toks)
    decl = []
    while i < n:
        t = toks[i]
        if t.k == 'op' and t.v == ';':
            _global_decl(decl, typedefs, globs)
            decl = []
            i += 1
            continue
        if t.k == 'op' and t.v == '{':
            j = _match_brace(toks, i)
            if any(x.v == '=' for x in _top_level(decl)):
                vals = [num_value(x.v) for x in toks[i + 1:j] if x.k == 'num']
                name, typ, dims = _decl_name(decl, typedefs)
                if name:
                    dt = DataTable(name, typ, t.line, toks[min(j, n - 1)].line, vals, path, dims)
                    ma = re.search(r'data_at\.\s*"?\s*(0x[0-9A-Fa-f]+)', ' '.join(x.v for x in decl).replace('" "', ''))
                    if ma:
                        dt.addr = int(ma.group(1), 16)
                    tables.append(dt)
                    globs[name] = TypeInfo(typ.width if typ else 4, (typ.ptr if typ else 0) + 1, False, 'array')
                # skip to ';'
                i = j + 1
                while i < n and toks[i].v != ';':
                    i += 1
                decl = []
                i += 1
                continue
            f = _func_header(decl, typedefs)
            if f is not None and decl:
                f.body = toks[i + 1:j]
                f.line = t.line
                f.decl_line = decl[0].line
                f.end = toks[min(j, n - 1)].line
                f.file = path
                funcs.append(f)
                decl = []
                i = j + 1
                continue
            # struct/union/enum definitions: skipped with their declarators
            i = j + 1
            continue
        decl.append(t)
        i += 1
    return funcs, tables, globs, switch_at


def _match_brace(toks, i):
    depth = 0
    for j in range(i, len(toks)):
        v = toks[j].v
        if toks[j].k != 'op':
            continue
        if v == '{':
            depth += 1
        elif v == '}':
            depth -= 1
            if depth == 0:
                return j
    return len(toks) - 1


def _top_level(decl):
    out, d = [], 0
    for t in decl:
        if t.v in ('(', '['):
            d += 1
        elif t.v in (')', ']'):
            d -= 1
        elif d == 0:
            out.append(t)
    return out


def _decl_name(decl, typedefs):
    """name, element type, dims of 'T name[..][..] =' (data tables)."""
    top = []
    for t in decl:
        if t.v == '=':
            break
        top.append(t)
    name, k = None, None
    for idx in range(len(top) - 1, -1, -1):
        if top[idx].k == 'id' and top[idx].v not in ('__attribute__',):
            # the declarator name: an identifier not inside brackets
            d = 0
            for x in top[idx:]:
                if x.v == '[':
                    d += 1
            if not _inside_parens(top, idx):
                name, k = top[idx].v, idx
                break
    if name is None:
        return None, None, []
    spec = [x for x in top[:k] if x.k == 'id' or x.v == '*']
    typ = parse_type(spec, typedefs)
    dims = []
    j = k + 1
    while j < len(top):
        if top[j].v == '[':
            e = j + 1
            while e < len(top) and top[e].v != ']':
                e += 1
            vals = [num_value(x.v) for x in top[j + 1:e] if x.k == 'num']
            dims.append(vals[0] if vals else None)
            j = e
        j += 1
    return name, typ, dims


def _inside_parens(toks, idx):
    d = 0
    for t in toks[:idx]:
        if t.v in ('(', '['):
            d += 1
        elif t.v in (')', ']'):
            d -= 1
    return d > 0


def _func_header(decl, typedefs):
    """A function definition's header: name, params, return type, Saturn address from ORIG/HELPER."""
    if not decl:
        return None
    # the last ')' at top level closes the parameter list
    d, close = 0, None
    for idx in range(len(decl) - 1, -1, -1):
        v = decl[idx].v
        if v == ')':
            close = idx
            break
        if decl[idx].k == 'id' and decl[idx].v in ('__attribute__',):
            continue
    if close is None:
        return None
    # find its '('
    d, open_ = 0, None
    for idx in range(close, -1, -1):
        v = decl[idx].v
        if v == ')':
            d += 1
        elif v == '(':
            d -= 1
            if d == 0:
                open_ = idx
                break
    if open_ is None or open_ == 0 or decl[open_ - 1].k != 'id':
        return None
    # skip trailing __attribute__((..)) groups after the params: the name precedes the param list
    name_tok = decl[open_ - 1]
    if name_tok.v in ('__attribute__', 'ORIG', 'HELPER', 'ORIG_KEPT', 'NO_TABLES') or name_tok.v in BASE_TYPES:
        # "ret name(params) __attribute__((x))" or an attribute last: look for an earlier param list
        return _func_header(decl[:open_ - 1], typedefs) if open_ > 1 else None
    f = Func()
    f.name = name_tok.v
    text = ' '.join(x.v for x in decl)
    m = re.search(r'\b(ORIG|ORIG_KEPT|HELPER)\s*\(\s*(0x[0-9A-Fa-f]+)\s*\)', text)
    if m:
        f.addr = int(m.group(2), 16)
    spec = [x for x in decl[:open_ - 1] if x.k == 'id' and x.v not in ('ORIG', 'ORIG_KEPT', 'HELPER', 'NO_TABLES')
            or x.v == '*']
    # drop attribute junk: keep from the last type word run
    f.ret = parse_type([x for x in spec if is_type_word(x, typedefs) or x.v == '*'], typedefs)
    params = []
    cur = []
    dd = 0
    for x in decl[open_ + 1:close]:
        if x.v in ('(', '['):
            dd += 1
        elif x.v in (')', ']'):
            dd -= 1
        if x.v == ',' and dd == 0:
            params.append(cur)
            cur = []
        else:
            cur.append(x)
    if cur:
        params.append(cur)
    for p in params:
        ids = [x for x in p if x.k == 'id']
        if not ids or (len(ids) == 1 and ids[0].v == 'void' and len(p) == 1):
            continue
        pname = None
        # function-pointer parameter: "ret (*name)(args)"
        for k2 in range(len(p) - 1):
            if p[k2].v == '(' and p[k2 + 1].v == '*' and k2 + 2 < len(p) and p[k2 + 2].k == 'id':
                pname = p[k2 + 2].v
        if pname is None:
            last = [x for x in _top_level(p) if x.k == 'id']
            pname = last[-1].v if last and not (last[-1].v in BASE_TYPES or last[-1].v in typedefs) else None
        ti = parse_type([x for x in p if (x.k == 'id' and x.v != pname) or x.v == '*'], typedefs) or TypeInfo(4, 0)
        if any(x.v == '[' for x in p):
            ti = TypeInfo(ti.width, ti.ptr + 1, ti.signed, ti.name)
        f.params.append((pname, ti))
    return f


def _global_decl(decl, typedefs, globs):
    if not decl or decl[0].v in ('typedef',):
        return
    top = _top_level(decl)
    if any(x.v == '(' for x in decl) and not any(x.v == '=' for x in top):
        return              # a prototype
    name, typ, dims = _decl_name(decl, typedefs)
    if name and typ:
        globs[name] = TypeInfo(typ.width, typ.ptr + (1 if dims else 0), typ.signed, typ.name)


# ------------------------------------------------------------------------------------------------------------ statements
class Stmt:
    """kind: 'expr' (e), 'decl' (decls [(name, type, init_expr)]), 'if' (e, a, b), 'loop' (e, body, init, step),
    'switch' (e, body), 'case' (e), 'return' (e), 'block' (list), 'other'."""
    __slots__ = ('kind', 'e', 'a', 'b', 'body', 'init', 'step', 'decls', 'line', 'items')

    def __init__(self, kind, line):
        self.kind, self.line = kind, line
        self.e = self.a = self.b = self.body = self.init = self.step = None
        self.decls, self.items = [], []


class StmtParser:
    def __init__(self, toks, typedefs):
        self.t, self.i, self.typedefs = toks, 0, typedefs

    def peek(self, k=0):
        j = self.i + k
        return self.t[j] if j < len(self.t) else None

    def take(self):
        t = self.t[self.i]
        self.i += 1
        return t

    def block(self):
        items = []
        while self.i < len(self.t):
            s = self.stmt()
            if s is not None:
                items.append(s)
        return items

    def _until(self, stop, start_depth=0):
        """tokens up to the stop op at depth 0 (not consumed)."""
        out, d = [], 0
        while self.i < len(self.t):
            x = self.t[self.i]
            if x.k == 'op':
                if x.v in ('(', '[', '{'):
                    d += 1
                elif x.v in (')', ']', '}'):
                    if d == 0:
                        break
                    d -= 1
                elif x.v in stop and d == 0:
                    break
            out.append(x)
            self.i += 1
        return out

    def _paren(self):
        """'(' ... ')' -> inner tokens."""
        if not self.peek() or self.peek().v != '(':
            return []
        self.i += 1
        inner = self._until((')',))
        if self.peek() and self.peek().v == ')':
            self.i += 1
        return inner

    def stmt(self):
        t = self.peek()
        if t is None:
            return None
        line = t.line
        if t.k == 'op':
            if t.v == ';':
                self.i += 1
                return None
            if t.v == '{':
                self.i += 1
                inner = self._until(('}',))
                if self.peek() and self.peek().v == '}':
                    self.i += 1
                s = Stmt('block', line)
                s.items = StmtParser(inner, self.typedefs).block()
                return s
            if t.v == '}':
                self.i += 1
                return None
        if t.k == 'id':
            v = t.v
            if v == 'if':
                self.i += 1
                s = Stmt('if', line)
                s.e = self._paren()
                s.a = self.stmt()
                if self.peek() and self.peek().v == 'else':
                    self.i += 1
                    s.b = self.stmt()
                return s
            if v in ('while', 'for'):
                self.i += 1
                inner = self._paren()
                s = Stmt('loop', line)
                if v == 'for':
                    parts, cur, d = [], [], 0
                    for x in inner:
                        if x.v in ('(', '['):
                            d += 1
                        elif x.v in (')', ']'):
                            d -= 1
                        if x.v == ';' and d == 0:
                            parts.append(cur)
                            cur = []
                        else:
                            cur.append(x)
                    parts.append(cur)
                    while len(parts) < 3:
                        parts.append([])
                    s.init, s.e, s.step = parts[0], parts[1], parts[2]
                else:
                    s.e = inner
                s.body = self.stmt()
                return s
            if v == 'do':
                self.i += 1
                s = Stmt('loop', line)
                s.body = self.stmt()
                if self.peek() and self.peek().v == 'while':
                    self.i += 1
                    s.e = self._paren()
                if self.peek() and self.peek().v == ';':
                    self.i += 1
                return s
            if v == 'switch':
                self.i += 1
                s = Stmt('switch', line)
                s.e = self._paren()
                s.body = self.stmt()
                return s
            if v in ('case', 'default'):
                self.i += 1
                s = Stmt('case', line)
                s.e = self._until((':',)) if v == 'case' else []
                if self.peek() and self.peek().v == ':':
                    self.i += 1
                return s
            if v == 'return':
                self.i += 1
                s = Stmt('return', line)
                s.e = self._until((';',))
                if self.peek() and self.peek().v == ';':
                    self.i += 1
                return s
            if v in ('break', 'continue', 'goto'):
                self._until((';',))
                self.i += 1
                return None
            if self.peek(1) is not None and self.peek(1).v == ':' and v not in BASE_TYPES:
                self.i += 2            # a label
                return None
            if v == 'else':
                self.i += 1
                return self.stmt()
        # a declaration or an expression statement
        toks = self._until((';',))
        if self.peek() and self.peek().v == ';':
            self.i += 1
        if not toks:
            return None
        d = self._declaration(toks)
        if d is not None:
            return d
        s = Stmt('expr', line)
        s.e = toks
        return s

    def _declaration(self, toks):
        """'T a = e, *b, c[4];' -> decl statement; None if toks are not a declaration."""
        j = 0
        while j < len(toks) and toks[j].k == 'id' and (toks[j].v in QUALIFIERS or toks[j].v == '__attribute__'):
            if toks[j].v == '__attribute__':
                return None
            j += 1
        if j >= len(toks) or not is_type_word(toks[j], self.typedefs):
            return None
        if toks[j].v in ('struct', 'union', 'enum'):
            j += 2
        else:
            while j < len(toks) and toks[j].k == 'id' and is_type_word(toks[j], self.typedefs):
                j += 1
        spec = toks[:j]
        base = parse_type(spec, self.typedefs)
        if base is None:
            return None
        rest = toks[j:]
        if not rest:
            return None
        # a cast-like expression "(u8)x;" is not a declaration; the declarator must start with '*', '(' + '*', or a name
        if rest[0].k != 'id' and rest[0].v not in ('*', '('):
            return None
        s = Stmt('decl', toks[0].line)
        parts, cur, d = [], [], 0
        for x in rest:
            if x.v in ('(', '[', '{'):
                d += 1
            elif x.v in (')', ']', '}'):
                d -= 1
            if x.v == ',' and d == 0:
                parts.append(cur)
                cur = []
            else:
                cur.append(x)
        parts.append(cur)
        for p in parts:
            eq = next((k for k, x in enumerate(p) if x.v == '=' and x.k == 'op'), None)
            dec = p[:eq] if eq is not None else p
            init = p[eq + 1:] if eq is not None else None
            stars = sum(1 for x in dec if x.v == '*')
            names = [x for x in dec if x.k == 'id' and x.v not in QUALIFIERS]
            if not names:
                continue
            arr = any(x.v == '[' for x in dec)
            ti = TypeInfo(base.width, base.ptr + stars + (1 if arr else 0), base.signed, base.name)
            if any(x.v == '(' for x in dec) and stars:
                ti = TypeInfo(4, 1, False, 'fnptr')
            s.decls.append((names[0].v, ti, init, arr))
        return s


# ------------------------------------------------------------------------------------------------------------ expressions
class E:
    """Expression node: op in num, id, str, call, callf, index, member, unary, post, cast, bin, cond, assign, comma,
    sizeof. args holds the children."""
    __slots__ = ('op', 'v', 'args', 'line', 'type')

    def __init__(self, op, v, args, line, type=None):
        self.op, self.v, self.args, self.line, self.type = op, v, args, line, type

    def __repr__(self):
        return 'E(%s,%r,%r)' % (self.op, self.v, self.args)


BIN_PREC = {
    '*': 13, '/': 13, '%': 13, '+': 12, '-': 12, '<<': 11, '>>': 11, '<': 10, '<=': 10, '>': 10, '>=': 10,
    '==': 9, '!=': 9, '&': 8, '^': 7, '|': 6, '&&': 5, '||': 4,
}
ASSIGN_OPS = {'=', '+=', '-=', '*=', '/=', '%=', '&=', '|=', '^=', '<<=', '>>='}


class ExprParser:
    def __init__(self, toks, typedefs):
        self.t, self.i, self.typedefs = toks, 0, typedefs

    def peek(self, k=0):
        j = self.i + k
        return self.t[j] if j < len(self.t) else None

    def line(self):
        p = self.peek()
        return p.line if p else (self.t[-1].line if self.t else 0)

    def parse(self):
        if not self.t:
            return None
        e = self.comma()
        return e

    def comma(self):
        e = self.assign()
        items = [e]
        while self.peek() and self.peek().v == ',':
            self.i += 1
            items.append(self.assign())
        return items[0] if len(items) == 1 else E('comma', None, items, items[0].line if items[0] else 0)

    def assign(self):
        lhs = self.cond()
        p = self.peek()
        if p is not None and p.k == 'op' and p.v in ASSIGN_OPS:
            self.i += 1
            rhs = self.assign()
            return E('assign', p.v, [lhs, rhs], p.line)
        return lhs

    def cond(self):
        c = self.binary(0)
        if self.peek() and self.peek().v == '?':
            ln = self.peek().line
            self.i += 1
            a = self.comma()
            if self.peek() and self.peek().v == ':':
                self.i += 1
            b = self.cond()
            return E('cond', None, [c, a, b], ln)
        return c

    def binary(self, minp):
        lhs = self.unary()
        while True:
            p = self.peek()
            if p is None or p.k != 'op' or p.v not in BIN_PREC:
                break
            prec = BIN_PREC[p.v]
            if prec < minp:
                break
            self.i += 1
            rhs = self.binary(prec + 1)
            lhs = E('bin', p.v, [lhs, rhs], p.line)
        return lhs

    def _cast_type(self):
        """At '(': a type inside? (the type, the index after ')') or None."""
        j, d = self.i + 1, 1
        while j < len(self.t) and d:
            if self.t[j].v == '(':
                d += 1
            elif self.t[j].v == ')':
                d -= 1
            j += 1
        inner = self.t[self.i + 1:j - 1]
        if not inner or not is_type_word(inner[0], self.typedefs):
            return None
        ti = parse_type(inner, self.typedefs)
        if ti is None:
            return None
        return ti, j

    def unary(self):
        p = self.peek()
        if p is None:
            return E('num', 0, [], 0)
        ln = p.line
        if p.k == 'op':
            if p.v == '(':
                ct = self._cast_type()
                if ct is not None:
                    ti, j = ct
                    # a compound literal "(T){...}" is skipped as an opaque value
                    self.i = j
                    if self.peek() and self.peek().v == '{':
                        self._skip_braces()
                        return E('num', None, [], ln)
                    x = self.unary()
                    return E('cast', ti, [x], ln)
            if p.v in ('*', '&', '-', '+', '!', '~'):
                self.i += 1
                x = self.unary()
                return E('unary', p.v, [x], ln)
            if p.v in ('++', '--'):
                self.i += 1
                x = self.unary()
                return E('unary', p.v, [x], ln)
        if p.k == 'id' and p.v == 'sizeof':
            self.i += 1
            if self.peek() and self.peek().v == '(':
                ct = self._cast_type()
                if ct is not None:
                    self.i = ct[1]
                    return E('num', ct[0].width or 4, [], ln)
            x = self.unary()
            return E('num', 4, [], ln)
        return self.postfix(self.primary())

    def _skip_braces(self):
        d = 0
        while self.i < len(self.t):
            v = self.t[self.i].v
            self.i += 1
            if v == '{':
                d += 1
            elif v == '}':
                d -= 1
                if d == 0:
                    return

    def primary(self):
        p = self.peek()
        if p is None:
            return E('num', 0, [], 0)
        ln = p.line
        self.i += 1
        if p.k == 'num':
            return E('num', num_value(p.v), [], ln)
        if p.k == 'chr':
            return E('num', chr_value(p.v), [], ln)
        if p.k == 'str':
            while self.peek() and self.peek().k == 'str':
                self.i += 1
            return E('str', p.v, [], ln)
        if p.k == 'id':
            if p.v == 'CALLF' and self.peek() and self.peek().v == '(':
                inner = self._args_raw()
                txt = ' '.join(x.v for x in (inner[0] if inner else []))
                m = re.search(r'0x[0-9A-Fa-f]+|\b\d+\b', txt)
                addr = int(m.group(), 0) if m else None
                ret = parse_type(inner[1], self.typedefs) if len(inner) > 1 else None
                return E('callf', addr, [], ln, ret)
            if p.v in ('FN', 'FN1ST') and self.peek() and self.peek().v == '(':
                inner = self._args_raw()
                txt = ' '.join(x.v for x in (inner[0] if inner else []))
                m = re.search(r'0x[0-9A-Fa-f]+', txt)
                return E('num', int(m.group(), 16) if m else None, [], ln)
            if p.v == '__attribute__' and self.peek() and self.peek().v == '(':
                self._args_raw()
                return self.unary()
            return E('id', p.v, [], ln)
        if p.k == 'op' and p.v == '(':
            e = self.comma()
            if self.peek() and self.peek().v == ')':
                self.i += 1
            return e if e is not None else E('num', None, [], ln)
        if p.k == 'op' and p.v == '{':
            self.i -= 1
            self._skip_braces()
            return E('num', None, [], ln)
        return E('num', None, [], ln)

    def _args_raw(self):
        """'(' a, b ')' -> raw token lists (no parse)."""
        out, cur, d = [], [], 0
        while self.i < len(self.t):
            x = self.t[self.i]
            self.i += 1
            if x.v == '(':
                d += 1
                if d == 1:
                    continue
            elif x.v == ')':
                d -= 1
                if d == 0:
                    out.append(cur)
                    return out
            elif x.v == ',' and d == 1:
                out.append(cur)
                cur = []
                continue
            cur.append(x)
        out.append(cur)
        return out

    def postfix(self, e):
        while True:
            p = self.peek()
            if p is None or p.k != 'op':
                return e
            if p.v == '(':
                self.i += 1
                args = []
                if self.peek() and self.peek().v == ')':
                    self.i += 1
                else:
                    while True:
                        a = self.assign()
                        args.append(a)
                        if self.peek() and self.peek().v == ',':
                            self.i += 1
                            continue
                        if self.peek() and self.peek().v == ')':
                            self.i += 1
                        break
                e = E('call', None, [e] + args, p.line)
            elif p.v == '[':
                self.i += 1
                idx = self.comma()
                if self.peek() and self.peek().v == ']':
                    self.i += 1
                e = E('index', None, [e, idx], p.line)
            elif p.v in ('.', '->'):
                self.i += 1
                name = self.peek().v if self.peek() else ''
                self.i += 1
                e = E('member', (p.v, name), [e], p.line)
            elif p.v in ('++', '--'):
                self.i += 1
                e = E('post', p.v, [e], p.line)
            else:
                return e


def parse_expr(toks, typedefs):
    if not toks:
        return None
    try:
        return ExprParser(toks, typedefs).parse()
    except (IndexError, RecursionError, AttributeError):
        return None
