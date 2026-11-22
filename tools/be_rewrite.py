"""Byte order by source rewrite: option (b) of PC_NATIVE.md's P0, measured (22 Nov 2026).

    python -I pc/tools/be_rewrite.py OUT_DIR FILE.c... [--check]

Each typed access to memory the C writes at a fixed or computed address becomes an accessor macro that compiles to
the same C on the Saturn (pc/tools/be_sat.h) and to a big-endian access on PC:
- MEM8/16/32 and MEMS8/16/32 (sf3.h), `*(T *)X` casts and `((T *)X)[I]`, and every macro whose body is one of those
  (`#define JOB_FN(i) MEM32(JOBS + (i) * 8)`: the tool adds JOB_FN__A(i), its address);
- a read becomes LD(T, A); `X = v` ST(T, A, v); `X op= v` ST(T, A, LD(T, A) op (v)); `X++` / `X--` as a statement
  ST(T, A, LD(T, A) + 1); `&X` stays (an address, not an access).
What it can't convert is counted by reason: a store or update inside a larger expression (its value used), an
address with side effects that an update would evaluate twice, chained assignments; and what it doesn't see at all
is the accesses through typed pointer variables (`u16 *p; *p`, `p[i]`, `q->f`), which need the C's types: the IR
measure (pc/tools/ir_be.py --stats) counts every access, so the difference is what a source rewrite misses.
--check: each file and its rewrite compiled for the Saturn (sh2eb-elf-gcc, hybrid.py's flags, the original's include
paths) and their code compared (objdump -d -r, file names dropped): byte-identical or not, per file.
"""
import os, re, sys, json, argparse, subprocess, collections
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.normpath(os.path.join(HERE, '..', '..'))
SIZE = {'MEM8': 'volatile u8', 'MEM16': 'volatile u16', 'MEM32': 'volatile u32', 'MEMS8': 'volatile s8', 'MEMS16': 'volatile s16',
        'MEMS32': 'volatile s32'}                          # sf3.h's MEM macros are volatile accesses
TYPE = r'(?:const\s+)?(?:volatile\s+)?(?:u8|s8|u16|s16|u32|s32|int|unsigned|short|char|long)(?:\s+volatile)?(?:\s*\*)?'
CAST_DEREF = re.compile(r'\*\s*\(\s*(' + TYPE + r')\s*\*\s*\)')
CAST_INDEX = re.compile(r'\(\s*\(\s*(' + TYPE + r')\s*\*\s*\)')
DEFINE = re.compile(r'^#define\s+(\w+)(\([^)]*\))?\s+(.*?)\s*(?:/\*.*)?$')
IDENT = re.compile(r'[A-Za-z_]\w*')


def balanced(s, i):
    """index after the parenthesised group starting at s[i] == '('"""
    d = 0
    for j in range(i, len(s)):
        if s[j] == '(': d += 1
        elif s[j] == ')':
            d -= 1
            if d == 0: return j + 1
    raise ValueError('unbalanced')


def operand_end(s, i):
    """end of the unary operand starting at s[i]: a parenthesised group, a number or a name (with calls/indexes)"""
    while i < len(s) and s[i] in ' \n\t': i += 1
    if i >= len(s): return None
    if s[i] == '(':
        try: return balanced(s, i)
        except ValueError: return None
    if s[i] in '*&-~!': return operand_end(s, i + 1)
    m = re.match(r'0[xX][0-9A-Fa-f]+[uUlL]*|\d+[uUlL]*|[A-Za-z_]\w*', s[i:])
    if not m: return None
    j = i + m.end()
    while j < len(s) and s[j] == '(': j = balanced(s, j)
    return j


def value_end(s, i):
    """end of an assigned value starting at s[i]: up to ; , or an unmatched ) at depth 0"""
    d = 0
    for j in range(i, len(s)):
        c = s[j]
        if c in '([{': d += 1
        elif c in ')]}':
            if d == 0: return j
            d -= 1
        elif c in ';,' and d == 0: return j
        elif c == '?' and d == 0: return None
    return len(s)


class Rewriter:
    def __init__(self):
        self.macros = {}                 # name -> (params, type, address body)
        self.stats = collections.Counter()

    def learn(self, text):
        for line in text.split('\n'):
            m = DEFINE.match(line.strip())
            if not m: continue
            name, body = m.group(1), m.group(3).strip()
            params = None if m.group(2) is None else [p.strip() for p in m.group(2)[1:-1].split(',') if p.strip()]
            while body.startswith('(') and balanced(body, 0) == len(body): body = body[1:-1].strip()
            if not body: continue
            site = self.site_at(body, 0, top=True)
            if site and site[1] == len(body) and name not in SIZE:
                self.macros[name] = (params, site[2], site[3])

    def site_at(self, s, i, top=False):
        """(start, end, type, address) of a deref form at s[i], or None"""
        m = re.match(r'(MEMS?(?:8|16|32))\s*\(', s[i:])
        if m and (i == 0 or not (s[i - 1].isalnum() or s[i - 1] == '_')):
            j = i + m.end() - 1
            e = balanced(s, j)
            return (i, e, SIZE[m.group(1)], s[j + 1:e - 1])
        m = CAST_DEREF.match(s, i)
        if m:
            e = operand_end(s, m.end())
            if e is None: return None
            return (i, e, m.group(1), s[m.end():e].strip())
        m = CAST_INDEX.match(s, i)
        if m:
            k = m.end()
            e0 = operand_end(s, k)
            if e0 is not None and e0 < len(s) and s[e0] == ')' and e0 + 1 < len(s) and s[e0 + 1] == '[':
                e1 = s.index(']', e0 + 1)
                return (i, e1 + 1, m.group(1), f'(({m.group(1)} *){s[k:e0].strip()} + ({s[e0 + 2:e1]}))')
        m = IDENT.match(s, i)
        if m and m.group(0) in self.macros and (i == 0 or not (s[i - 1].isalnum() or s[i - 1] == '_')):
            params, t, _ = self.macros[m.group(0)]
            j = m.end()
            if params is not None:
                if j >= len(s) or s[j] != '(': return None
                e = balanced(s, j)
                return (i, e, t, f'{m.group(0)}__A{s[j:e]}')
            return (i, j, t, f'{m.group(0)}__A')
        return None

    def rewrite_code(self, s):
        out, i, n = [], 0, len(s)
        while i < n:
            if s[i] == '"':
                j = i + 1
                while s[j] != '"': j += 2 if s[j] == '\\' else 1
                out.append(s[i:j + 1]); i = j + 1; continue
            site = self.site_at(s, i)
            if not site:
                out.append(s[i]); i += 1; continue
            st, en, t, addr = site
            prev = ''.join(out).rstrip()
            addr_rw = self.rewrite_code(addr)          # nested accesses inside the address
            rest = s[en:]
            r = rest.lstrip()
            sp = len(rest) - len(r)
            if prev.endswith('&') and not prev.endswith('&&'):
                self.stats['address taken (left)'] += 1
                out.append(s[st:en]); i = en; continue
            m = re.match(r'(\+|-|\*|/|%|&|\||\^|<<|>>)?=(?!=)', r)
            if m:
                vs = en + sp + m.end()
                ve = value_end(s, vs)
                stmt = prev.endswith((';', '{', '}', ')', ':')) or prev == '' or prev.endswith('else')
                if ve is None or not stmt or re.search(r'(?<![=!<>])=(?!=)', s[vs:ve]):
                    self.stats['store inside an expression (not converted)'] += 1
                    out.append(s[st:en]); i = en; continue
                val = self.rewrite_code(s[vs:ve].strip())
                if m.group(1):
                    if re.search(r'\+\+|--|\w\s*\(', addr):
                        self.stats['update with side effects in the address (not converted)'] += 1
                        out.append(s[st:en]); i = en; continue
                    out.append(f'ST({t}, {addr_rw}, LD({t}, {addr_rw}) {m.group(1)} ({val}))')
                    self.stats['update'] += 1
                else:
                    out.append(f'ST({t}, {addr_rw}, {val})')
                    self.stats['store'] += 1
                i = ve; continue
            if re.match(r'(\+\+|--)', r):
                self.stats['increment (not converted)'] += 1
                out.append(s[st:en]); i = en; continue
            out.append(f'LD({t}, {addr_rw})')
            self.stats['load'] += 1
            i = en
        return ''.join(out)

    def rewrite_file(self, text):
        lines, out, k = text.split('\n'), [], 0
        while k < len(lines):
            line = lines[k]
            m = DEFINE.match(line.strip())
            if m and m.group(1) in self.macros:
                params, t, addr = self.macros[m.group(1)]
                out.append(line)
                out.append(f'#define {m.group(1)}__A({", ".join(params)}) ({self.rewrite_code(addr)})'
                           if params is not None else f'#define {m.group(1)}__A ({self.rewrite_code(addr)})')
                k += 1; continue
            if line.lstrip().startswith('#'):
                out.append(line); k += 1; continue
            out.append(line); k += 1
        body = '\n'.join(out)
        # code outside preprocessor lines and comments
        parts, res, pos = re.split(r'(/\*.*?\*/|//[^\n]*|^[ \t]*#[^\n]*(?:\\\n[^\n]*)*)', body, flags=re.S | re.M), [], 0
        for p in parts:
            res.append(p if (p.startswith('/*') or p.startswith('//') or p.lstrip().startswith('#')) else self.rewrite_code(p))
        return '#include "be_sat.h"\n' + ''.join(res)


BE_SAT = """/* the Saturn's side of the byte-order accessors (pc/tools/be_rewrite.py): the same C as before the rewrite */
#ifndef BE_SAT_H
#define BE_SAT_H
#define LD(T, a)     (*(T *)(a))
#define ST(T, a, v)  (*(T *)(a) = (v))
#endif
"""
SH = os.path.normpath(os.path.join(ROOT, '..', '..', 'Toolchain', 'sh-gcc-14.2.0', 'sh2eb-elf', 'bin'))
CFLAGS = ['-Os', '-m2', '-mb', '-ffreestanding', '-fno-builtin', '-nostdlib', '-fomit-frame-pointer', '-fno-pic',
          '-fno-tree-loop-distribute-patterns', '-fno-ipa-icf', '-w', '-fno-strict-aliasing', '-fwrapv', '-mtas']


def sh_code(c, inc, out):
    o = out + '.o'
    env = dict(os.environ, PATH=os.pathsep.join([SH, os.path.join(SH, '..', '..', 'msys2', 'usr', 'bin'),
                                                  os.environ.get('PATH', '')]))
    r = subprocess.run([os.path.join(SH, 'sh2eb-elf-gcc.exe'), *CFLAGS, *sum((['-I', d] for d in inc), []), '-c', c, '-o', o],
                       capture_output=True, text=True, env=env)
    if r.returncode: return None, r.stderr[-1500:]
    d = subprocess.run([os.path.join(SH, 'sh2eb-elf-objdump.exe'), '-d', '-r', o], capture_output=True, text=True, env=env).stdout
    return '\n'.join(l for l in d.split('\n') if 'file format' not in l), None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('out'); ap.add_argument('files', nargs='+'); ap.add_argument('--check', action='store_true')
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    open(os.path.join(a.out, 'be_sat.h'), 'w', newline='\n').write(BE_SAT)
    report = {}
    # every header the files include (their own folder, then decomp/include), learned first: their deref macros get
    # address forms (NAME__A) in rewritten copies beside the files, which shadow the originals on the include path
    inc_dirs = sorted({os.path.dirname(os.path.abspath(f)) for f in a.files}) + [os.path.join(ROOT, 'decomp', 'include')]
    headers, todo = {}, list(a.files)
    while todo:
        t = open(todo.pop(), encoding='utf-8').read()
        for x in re.findall(r'#include "([^"]+\.h)"', t):
            for d in inc_dirs:
                hp = os.path.join(d, x)
                if os.path.exists(hp) and x not in headers:
                    headers[x] = hp; todo.append(hp); break
    rw = Rewriter()
    for h in headers.values(): rw.learn(open(h, encoding='utf-8').read())
    for f in a.files: rw.learn(open(f, encoding='utf-8').read())
    for x, hp in headers.items():
        new = rw.rewrite_file(open(hp, encoding='utf-8').read())[len('#include "be_sat.h"\n'):]
        open(os.path.join(a.out, x), 'w', encoding='utf-8', newline='\n').write(new)
    total = collections.Counter(rw.stats)
    for f in a.files:
        rw.stats = collections.Counter()
        new = rw.rewrite_file(open(f, encoding='utf-8').read())
        dst = os.path.join(a.out, os.path.basename(f))
        open(dst, 'w', encoding='utf-8', newline='\n').write(new)
        report[os.path.basename(f)] = dict(rw.stats)
        total.update(rw.stats)
    report['(headers)'] = {k: v for k, v in total.items() if v > sum(r.get(k, 0) for r in report.values())}
    report['macros with an address form'] = len(rw.macros)
    for f in a.files:
        b = os.path.basename(f)
        if a.check and not b.startswith('1st_'):           # 1ST's parts are compiled inside 1st.c
            c0, e0 = sh_code(f, inc_dirs, os.path.join(a.out, b + '.orig'))
            c1, e1 = sh_code(os.path.join(a.out, b), [a.out] + inc_dirs, os.path.join(a.out, b + '.be'))
            report[b]['saturn'] = ('identical' if c0 == c1 else 'DIFFERENT') if c0 and c1 else f'build failed: {(e0 or e1)[:600]}'
        print(b, json.dumps(report[b]))
    print('total', json.dumps(dict(total)), 'macros', len(rw.macros))
    json.dump(report, open(os.path.join(a.out, 'report.json'), 'w'), indent=1)


if __name__ == '__main__':
    main()
