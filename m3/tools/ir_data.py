"""The game C's own data for the PC data region (P1; m3/tools/ir_m3.py): sizes and layouts of LLVM types under the
front end's ILP32 data layout (i686-w64-windows-gnu, the IR ir_m3.py starts from), and global initialisers turned into
the Saturn's bytes (big-endian, every pointer a 32-bit Saturn address).

    layout = Layout(type_lines)          # the module's named types: '%struct.X = type { ... }'
    layout.size_align('[4 x %struct.X]') -> (size, align)
    data_bytes(layout, 'TYPE INIT', addr_of) -> bytes  (addr_of(name) gives a symbol's Saturn address)

Only constant forms clang writes for C initialisers are read: integers, floats, null, zeroinitializer, undef/poison,
c"..." strings, arrays, structures (packed too), vectors, @symbols, getelementptr, inttoptr/ptrtoint/bitcast and integer
arithmetic on those. Anything else stops with the text it couldn't read.
"""
import re, struct

TOKEN = re.compile(r'\s*(c"[^"]*"|"[^"]*"|<\{|\}>|@"[^"]*"|![\w.]+|[@%]?[\w.$-]+|[\[\]{}()<>,*=:])')
SCALARS = {'i1': (1, 1), 'i8': (1, 1), 'i16': (2, 2), 'i32': (4, 4), 'i64': (8, 8), 'i128': (16, 16), 'ptr': (4, 4),
           'float': (4, 4), 'double': (8, 8), 'half': (2, 2)}      # i686-w64-windows-gnu: i64:64, f64 default 64


class Toks:
    def __init__(self, s):
        self.t, self.i, pos = [], 0, 0
        s = s.rstrip()
        while pos < len(s):
            m = TOKEN.match(s, pos)
            if not m:
                if s[pos:].strip() == '': break
                raise ValueError(f'cannot read {s[pos:pos + 60]!r}')
            self.t.append(m.group(1)); pos = m.end()

    def peek(self, k=0):
        return self.t[self.i + k] if self.i + k < len(self.t) else None

    def next(self):
        v = self.peek(); self.i += 1
        if v is None: raise ValueError('unexpected end')
        return v

    def expect(self, v):
        x = self.next()
        if x != v: raise ValueError(f'expected {v!r}, got {x!r}')


def parse_type(tk):
    t = tk.next()
    if t == '[':
        n = int(tk.next()); tk.expect('x'); e = parse_type(tk); tk.expect(']')
        return ('arr', n, e)
    if t in ('{', '<{'):
        end = '}' if t == '{' else '}>'
        fs = []
        if tk.peek() != end:
            while True:
                fs.append(parse_type(tk))
                if tk.peek() == ',': tk.next(); continue
                break
        tk.expect(end)
        return ('struct', tuple(fs), t == '<{')
    if t == '<':
        n = int(tk.next()); tk.expect('x'); e = parse_type(tk); tk.expect('>')
        return ('vec', n, e)
    if t.startswith('%'): return ('named', t)
    if t == 'ptr':
        if tk.peek() == 'addrspace': tk.next(); tk.expect('('); tk.next(); tk.expect(')')
        return ('ptr',)
    if t in SCALARS: return ('int', t) if t.startswith('i') else ('fp', t)
    raise ValueError(f'type {t!r}')


class Layout:
    def __init__(self, lines):
        self.named = {}
        for ln in lines:
            m = re.match(r'^(%[\w.$-]+) = type (.*)$', ln)
            if m and m.group(2).strip() != 'opaque': self.named[m.group(1)] = m.group(2)
        self._cache = {}

    def resolve(self, ty):
        while ty[0] == 'named':
            if ty[1] not in self.named: raise ValueError(f'type {ty[1]} has no body')
            ty = parse_type(Toks(self.named[ty[1]]))
        return ty

    def size_align(self, ty):
        if isinstance(ty, str): ty = parse_type(Toks(ty))
        key = repr(ty)
        if key in self._cache: return self._cache[key]
        r = self._sa(self.resolve(ty))
        self._cache[key] = r
        return r

    def _sa(self, ty):
        k = ty[0]
        if k in ('int', 'fp'): return SCALARS[ty[1]]
        if k == 'ptr': return 4, 4
        if k == 'arr':
            s, a = self.size_align(ty[2])
            return s * ty[1], a
        if k == 'vec':
            s, a = self.size_align(ty[2])
            n = s * ty[1]
            p = 1
            while p < n: p *= 2
            return p, p
        if k == 'struct':
            off, al = 0, 1
            for f in ty[1]:
                s, a = self.size_align(f)
                if not ty[2]:
                    off = (off + a - 1) // a * a; al = max(al, a)
                off += s
            if not ty[2]: off = (off + al - 1) // al * al
            return off, (1 if ty[2] else al)
        raise ValueError(f'size of {ty}')

    def field_offsets(self, ty):
        ty = self.resolve(ty)
        offs, off = [], 0
        for f in ty[1]:
            s, a = self.size_align(f)
            if not ty[2]: off = (off + a - 1) // a * a
            offs.append(off); off += s
        return offs


def _num(s):
    if s in ('true',): return 1
    if s in ('false',): return 0
    return int(s, 0)


def _fp_bytes(kind, text):
    if text.startswith('0x') or text.startswith('0X'):
        h = text[2:]
        if h[:1] in 'KLMHR' and not all(c in '0123456789abcdefABCDEF' for c in h[:1]): raise ValueError(f'float {text}')
        bits = int(h, 16)
        v = struct.unpack('>d', struct.pack('>Q', bits))[0]       # LLVM writes a float's hex as its double
    else:
        v = float(text)
    return struct.pack('>f', v) if kind == 'float' else struct.pack('>d', v)


def data_bytes(layout, text, addr_of):
    """(type, bytes) for 'TYPE INIT' (the rest of a global's line after global/constant; trailing ', align N' etc.
    allowed)"""
    tk = Toks(text)
    ty = parse_type(tk)
    b = _value(layout, tk, ty, addr_of)
    return ty, b


def _value(layout, tk, ty, addr_of):
    rty = layout.resolve(ty)
    size, _ = layout.size_align(rty)
    t = tk.peek()
    if t in ('zeroinitializer', 'undef', 'poison'):
        tk.next(); return bytes(size)
    k = rty[0]
    if k == 'int':
        v = _int_expr(layout, tk, addr_of)
        return (v & ((1 << (8 * size)) - 1)).to_bytes(size, 'big')
    if k == 'fp':
        return _fp_bytes(rty[1], tk.next())
    if k == 'ptr':
        return (_ptr_expr(layout, tk, addr_of) & 0xFFFFFFFF).to_bytes(4, 'big')
    if k == 'arr':
        if t.startswith('c"'):
            tk.next()
            s = t[2:-1]
            out, i = bytearray(), 0
            while i < len(s):
                if s[i] == '\\':
                    if s[i + 1] == '\\': out.append(0x5C); i += 2
                    else: out.append(int(s[i + 1:i + 3], 16)); i += 3
                else: out += s[i].encode('latin-1'); i += 1
            return bytes(out)
        tk.expect('[')
        es, _ = layout.size_align(rty[2])
        out = bytearray()
        for n in range(rty[1]):
            et = parse_type(tk)
            out += _value(layout, tk, et, addr_of).ljust(es, b'\0')
            if n + 1 < rty[1]: tk.expect(',')
        tk.expect(']')
        return bytes(out)
    if k == 'vec':
        tk.expect('<')
        out = bytearray()
        for n in range(rty[1]):
            et = parse_type(tk)
            out += _value(layout, tk, et, addr_of)
            if n + 1 < rty[1]: tk.expect(',')
        tk.expect('>')
        return bytes(out).ljust(size, b'\0')
    if k == 'struct':
        open_, close = ('<{', '}>') if rty[2] else ('{', '}')
        tk.expect(open_)
        out = bytearray(size)
        offs = layout.field_offsets(rty)
        for n, f in enumerate(rty[1]):
            et = parse_type(tk)
            v = _value(layout, tk, et, addr_of)
            out[offs[n]:offs[n] + len(v)] = v
            if n + 1 < len(rty[1]): tk.expect(',')
        tk.expect(close)
        return bytes(out)
    raise ValueError(f'value of {rty}')


def _gep_offset(layout, ty, idx):
    """the byte offset of getelementptr ty, base, idx[0], idx[1], ..."""
    off = idx[0] * layout.size_align(ty)[0]
    cur = layout.resolve(ty)
    for v in idx[1:]:
        if cur[0] == 'arr' or cur[0] == 'vec':
            off += v * layout.size_align(cur[2])[0]; cur = layout.resolve(cur[2])
        elif cur[0] == 'struct':
            off += layout.field_offsets(cur)[v]; cur = layout.resolve(cur[1][v])
        else: raise ValueError(f'gep into {cur}')
    return off


def _operand(layout, tk, addr_of):
    """'TYPE VALUE' inside a constant expression: (type, value as an integer)"""
    ty = parse_type(tk)
    rty = layout.resolve(ty)
    if rty[0] == 'ptr': return ty, _ptr_expr(layout, tk, addr_of)
    return ty, _int_expr(layout, tk, addr_of)


def _ptr_expr(layout, tk, addr_of):
    t = tk.next()
    if t == 'null': return 0
    if t in ('undef', 'poison', 'zeroinitializer'): return 0
    if t.startswith('@'): return addr_of(t[1:])
    if t == 'getelementptr':
        while tk.peek() in ('inbounds', 'nuw', 'nusw', 'inrange'):
            if tk.next() == 'inrange': tk.expect('('); [tk.next() for _ in range(3)]; tk.expect(')')
        tk.expect('(')
        st = parse_type(tk); tk.expect(',')
        _, base = _operand(layout, tk, addr_of)
        idx = []
        while tk.peek() == ',':
            tk.next()
            if tk.peek() == 'inrange': tk.next(); tk.expect('('); [tk.next() for _ in range(3)]; tk.expect(')')
            _, v = _operand(layout, tk, addr_of)
            idx.append(v if v < 1 << 31 else v - (1 << 32))
        tk.expect(')')
        return base + _gep_offset(layout, st, idx)
    if t in ('inttoptr', 'bitcast', 'addrspacecast'):
        tk.expect('('); _, v = _operand(layout, tk, addr_of); tk.expect('to'); parse_type(tk); tk.expect(')')
        return v
    raise ValueError(f'pointer constant {t!r}')


def _int_expr(layout, tk, addr_of):
    t = tk.next()
    if t in ('undef', 'poison', 'zeroinitializer'): return 0
    if t == 'ptrtoint' or t in ('trunc', 'zext', 'sext', 'bitcast'):
        tk.expect('('); ty, v = _operand(layout, tk, addr_of); tk.expect('to'); rt = layout.resolve(parse_type(tk)); tk.expect(')')
        bits = 8 * layout.size_align(rt)[0]
        if t == 'sext':
            sb = 8 * layout.size_align(ty)[0]
            v &= (1 << sb) - 1
            if v >> (sb - 1): v -= 1 << sb
        return v & ((1 << bits) - 1)
    if t in ('add', 'sub', 'mul', 'and', 'or', 'xor', 'shl', 'lshr', 'ashr'):
        while tk.peek() in ('nuw', 'nsw', 'exact', 'disjoint'): tk.next()
        tk.expect('('); _, x = _operand(layout, tk, addr_of); tk.expect(','); _, y = _operand(layout, tk, addr_of); tk.expect(')')
        return {'add': x + y, 'sub': x - y, 'mul': x * y, 'and': x & y, 'or': x | y, 'xor': x ^ y, 'shl': x << y,
                'lshr': x >> y, 'ashr': x >> y}[t]
    return _num(t)
