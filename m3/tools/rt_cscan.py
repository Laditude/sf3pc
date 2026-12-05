"""A light C scanner for the runtime-switch transform (P8, m3/tools/rt_switch.py): the game C's preprocessor
conditionals, its macro definitions and where each conditional sits (file scope, a function's body, a data
initialiser, a structure), without a full C parser.

The text is read as lines; comments and string/character literals are blanked (lengths and line breaks kept), so
braces, parentheses and tokens are counted on code only. Preprocessor lines (with their continuations) are read as
directives. The brace context follows the arm a build with every switch off takes (today's compile) and the first arm
of any other conditional; each arm of a switch conditional is scanned from the context at its #if, so an arm that
leaves the braces elsewhere than the others is seen.
"""
import re

IDENT = re.compile(r'[A-Za-z_]\w*')
DIRECTIVE = re.compile(r'^\s*#\s*(\w+)\b(.*)$', re.S)
ATTR_NAMES = {'ORIG', 'ORIG_KEPT', '__attribute__', 'DATA_AT', 'HELPER', 'ENTRY', 'TAIL', 'MIDDLE', 'KEEP', 'KEEPR0',
              'SAVEMAC', '__asm__', 'asm', 'LIB', 'LIBSYM', 'LIBTAIL', 'alignas', '_Alignas', '__declspec'}
KEYWORDS = {'if', 'while', 'for', 'switch', 'return', 'sizeof', 'do', 'else', 'case', 'goto', 'break', 'continue',
            'default', '_Static_assert', 'typeof', '__typeof__', '_Alignof', '__builtin_offsetof'}
DECL_START = {'u8', 's8', 'u16', 's16', 'u32', 's32', 'int', 'char', 'short', 'long', 'unsigned', 'signed', 'const',
              'volatile', 'static', 'register', 'struct', 'union', 'enum', 'float', 'double', 'void', 'typedef',
              'extern', 'bool', '_Bool', 'auto', 'code', 'uint', 'byte', 'ushort', 'undefined', 'undefined1',
              'undefined2', 'undefined4', 'ulong', 'longlong', 'ulonglong', '__auto_type', 'typeof', '__typeof__',
              'size_t', 'uintptr_t', 'intptr_t', 'Fixed', 'FIXED', 'ANGLE', 'Uint8', 'Uint16', 'Uint32', 'Sint8',
              'Sint16', 'Sint32', 'Bool', 'BOOL'}


def blank(text, keep_strings=False):
    """text with comments and string/character literals (unless keep_strings) replaced by spaces (line breaks kept)"""
    out, i, n = [], 0, len(text)
    while i < n:
        c = text[i]
        if c == '/' and i + 1 < n and text[i + 1] == '*':
            j = text.find('*/', i + 2)
            j = n if j < 0 else j + 2
            out.append(re.sub(r'[^\n]', ' ', text[i:j])); i = j
        elif c == '/' and i + 1 < n and text[i + 1] == '/':
            j = text.find('\n', i)
            j = n if j < 0 else j
            # a // comment continued by a backslash-newline continues on the next line (the preprocessor's rule)
            while j < n and j > 0 and text[j - 1] == '\\':
                k = text.find('\n', j + 1)
                j = n if k < 0 else k
            out.append(re.sub(r'[^\n]', ' ', text[i:j])); i = j
        elif c in '"\'':
            j = i + 1
            while j < n and text[j] != c:
                if text[j] == '\\': j += 1
                elif text[j] == '\n': break
                j += 1
            j = min(j + 1, n)
            out.append(text[i:j] if keep_strings else c + ' ' * (j - i - 2) + c if j - i >= 2 else text[i:j]); i = j
        else:
            out.append(c); i += 1
    return ''.join(out)


def logical_lines(raw, blanked):
    """[(first line index, last line index, raw text, blanked text)] with backslash continuations joined for
    directives; other lines one by one"""
    rl, bl = raw.split('\n'), blanked.split('\n')
    out, i = [], 0
    while i < len(bl):
        if DIRECTIVE.match(bl[i]):
            j = i
            while j < len(bl) - 1 and bl[j].rstrip().endswith('\\'): j += 1
            out.append((i, j, '\n'.join(rl[i:j + 1]), ' '.join(x.rstrip().rstrip('\\') for x in bl[i:j + 1])))
            i = j + 1
        else:
            out.append((i, i, rl[i], bl[i])); i += 1
    return out


def idents(s):
    return IDENT.findall(s)


class Group:
    """one #if ... #endif chain: its arms [(keyword, condition, first line, last line)]"""
    def __init__(self, kw, cond, line, depth, ctx, func):
        self.arms = [[kw, cond, line, None]]
        self.line = line
        self.end = None
        self.depth = depth            # nesting among conditionals
        self.ctx = ctx                # the brace context at the #if: 'file', 'fn', 'init', 'type'
        self.func = func              # the function (a name) when ctx is 'fn'
        self.parent = None
        self.children = []
        self.arm_nets = []            # per arm: the brace stack's change (None: unbalanced inside)
        self.arm_text = []            # per arm: the blanked code lines (no directives)
        self.prev_tok = None          # the significant token before the #if (on the default path)
        self.directives = []          # directives inside (other than the chain's own): (line, keyword, rest)


class FileScan:
    """the conditionals, the macro definitions and the functions of one file"""

    def __init__(self, raw):
        self.raw = raw
        self.blanked = blank(raw)
        lines = logical_lines(raw, self.blanked)
        # a directive's text without comments, strings kept (a macro's body as written): first line -> text
        unc = blank(raw, keep_strings=True).split('\n')
        self.unc = {a: ' '.join(x.rstrip().rstrip('\\') for x in unc[a:b + 1]) for (a, b, r, t) in lines
                    if DIRECTIVE.match(t)}
        del unc
        # (memcut, 5 Dec 2026) a directive's first line -> its last (its continuations). The per-line tuples of `lines`
        # (about half of the model's memory) are not kept: the property below makes them again when something asks
        self.dir_end = {a: b for (a, b, r, t) in lines if DIRECTIVE.match(t)}
        self.groups = []              # every conditional group, in order
        self.defines = []             # (line, name, params or None, body, enclosing groups [Group...])
        self.funcs = []               # (name, header start line, body open line, body close line, header text)
        self.code_uses = []           # (line, ident, ctx, func) for identifiers in code lines (filled by uses())
        self._scan(lines)
        del lines
        self.unc = None

    @property
    def lines(self):
        """[(first line index, last line index, raw text, blanked text)] (logical_lines), made when asked for"""
        return logical_lines(self.raw, self.blanked)

    def _scan(self, lines):
        # the scan state: brace stack (kinds), paren depth, the head's tokens since the last top-level ';' or '}', the
        # head's first line, the function being read (its index in funcs), the last significant token
        st = dict(stack=[], paren=0, header=[], header_line=None, func=None, prev=None)
        gstack = []                   # open groups
        # per open group: [the state at its #if, the exit state of the arm today's compile takes, scanning this arm]
        follow = []

        def copy(x):
            return dict(x, stack=list(x['stack']), header=list(x['header']))

        def ctx_of(stk):
            if not stk: return 'file'
            return {'f': 'fn', 'i': 'init', 't': 'type', 'e': 'file'}.get(stk[0], 'file')

        def scanning():
            return all(f[2] for f in follow)

        for (a, b, rawtxt, txt) in lines:
            d = DIRECTIVE.match(txt)
            if d:
                kw, rest = d.group(1), d.group(2).strip()
                if kw in ('if', 'ifdef', 'ifndef'):
                    stack = st['stack']
                    fi = st['func'] if ctx_of(stack) == 'fn' else None
                    g = Group(kw, rest, a, len(gstack), ctx_of(stack), self.funcs[fi][0] if fi is not None else None)
                    g.func_index = fi
                    g.prev_tok = st['prev']
                    g.parent = gstack[-1] if gstack else None
                    g.scanned = scanning()
                    if g.parent: g.parent.children.append(g)
                    self.groups.append(g)
                    g.switch = False                    # (set by the model: rt_switch.Model)
                    gstack.append(g)
                    g.entry = (list(stack), st['paren'])
                    g.arm_text.append([])
                    # every arm is scanned from the state at the #if (an `#if 0` arm is not); after the #endif the
                    # first scanned arm's exit state goes on
                    follow.append([copy(st), None, not self._zero(kw, rest)])
                    continue
                if kw in ('elif', 'else') and gstack:
                    g = gstack[-1]
                    f = follow[-1]
                    g.arms[-1][3] = a - 1
                    g.arm_nets.append(self._net(g))
                    g.arms.append([kw, rest if kw == 'elif' else '', a, None])
                    g.arm_text.append([])
                    if f[2] and f[1] is None: f[1] = copy(st)
                    f[2] = not (kw == 'elif' and self._zero('if', rest))
                    st.clear(); st.update(copy(f[0]))
                    continue
                if kw == 'endif' and gstack:
                    g = gstack.pop()
                    f = follow.pop()
                    g.arms[-1][3] = a - 1
                    g.end = a
                    g.arm_nets.append(self._net(g))
                    if f[2] and f[1] is None: f[1] = copy(st)
                    if f[1] is None: f[1] = f[0]                         # no arm scanned: the state at the #if
                    st.clear(); st.update(copy(f[1]))
                    continue
                if kw == 'define':
                    du = DIRECTIVE.match(self.unc.get(a, txt))
                    m = re.match(r'(\w+)(\([^)]*\))?\s*(.*)$', du.group(2).strip() if du else rest, re.S)
                    if m:
                        stack = st['stack']
                        self.defines.append((a, m.group(1), m.group(2), m.group(3).strip(), list(gstack),
                                             ctx_of(stack), st['func'] if ctx_of(stack) == 'fn' else None))
                for g in gstack: g.directives.append((a, kw, rest))
                continue
            # code
            for g in gstack: g.arm_text[-1].append(txt)
            if not scanning(): continue
            stack = st['stack']
            for m in re.finditer(r'[A-Za-z_]\w*|[{}();=,:\[\]]|\S', txt):
                t = m.group(0)
                header = st['header']
                if t == '{':
                    if not stack:
                        htxt = ' '.join(header)
                        if st['paren'] == 0 and header and header[-1] == '=':
                            stack.append('i')
                        elif re.search(r'\b(struct|union|enum)\b[^;]*$', htxt) and not header[-1] == ')':
                            stack.append('t')
                        elif header and header[-1] == ')':
                            stack.append('f')
                            st['func'] = len(self.funcs)
                            self.funcs.append([self._fname(header), st['header_line'], a, None, htxt])
                        elif header and header[-1] == 'extern' or htxt.endswith('extern C'):
                            stack.append('e')
                        else:
                            stack.append('i' if '=' in header else 't')
                    else:
                        stack.append({'f': 'b', 'i': 'i', 't': 't', 'e': 'e'}.get(stack[0], 'b'))
                    st['header'] = []
                elif t == '}':
                    if stack:
                        k = stack.pop()
                        if not stack and k == 'f':
                            if st['func'] is not None: self.funcs[st['func']][3] = a
                            st['func'] = None
                    if not stack: st['header'] = []; st['header_line'] = None
                elif t == '(':
                    st['paren'] += 1
                    if not stack: header.append(t)
                elif t == ')':
                    st['paren'] -= 1
                    if not stack: header.append(t)
                elif t == ';':
                    if not stack and st['paren'] == 0: st['header'] = []; st['header_line'] = None
                    elif not stack: header.append(t)
                else:
                    if not stack:
                        if st['header_line'] is None: st['header_line'] = a
                        header.append(t)
                st['prev'] = t

    @staticmethod
    def _zero(kw, rest):
        return kw == 'if' and blank(rest).strip() in ('0', '(0)')

    def _net(self, g):
        """the arm just ended: its own brace balance from its text (None if it closes a brace it didn't open)"""
        depth = 0
        pd = 0
        lo = 0
        for ln in g.arm_text[-1]:
            for ch in ln:
                if ch == '{': depth += 1
                elif ch == '}':
                    depth -= 1; lo = min(lo, depth)
                elif ch == '(': pd += 1
                elif ch == ')': pd -= 1
        return (depth, pd, lo)

    @staticmethod
    def _fname(header):
        """a function definition's name from its head's tokens: the identifier before the last top-level parameter
        list that isn't an attribute macro's"""
        depth, best = 0, None
        for i, t in enumerate(header):
            if t == '(':
                if depth == 0 and i > 0 and IDENT.fullmatch(header[i - 1]) and header[i - 1] not in ATTR_NAMES \
                        and header[i - 1] not in KEYWORDS:
                    best = header[i - 1]
                depth += 1
            elif t == ')': depth -= 1
        return best
