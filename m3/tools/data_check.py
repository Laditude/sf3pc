"""A check of ir_m3.py's C-defined data against clang's own layout (P1): for each unit with data, the i686 front end's
IR is compiled to assembly by clang (its own type layout and initialiser encoding), the data directives of each
global (.long/.short/.byte/.ascii/.zero/.lcomm, symbols and offsets) are turned into the Saturn's bytes (each value
big-endian at its width, each symbol at the address the rewrite gave it) and compared with the rewrite's block
(@pc_data_<unit> in the unit's .m3.ll).

    python -I m3/tools/data_check.py BUILD_DIR [UNIT ...]

BUILD_DIR is m3/build.py's output (ll/<unit>.ll and .m3.ll, results.json). Prints one line a unit and the first
differing global; exit code 1 on a difference.
"""
import os, re, sys, json, subprocess, importlib.util
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import ir_m3
_s = importlib.util.spec_from_file_location('p0build', os.path.join(os.path.dirname(os.path.dirname(HERE)), 'p0', 'build.py'))
p0 = importlib.util.module_from_spec(_s); _s.loader.exec_module(p0)


def blob_of(m3):
    t = open(m3, encoding='utf-8').read()
    name = re.search(r'^@(pc_data_\w+?) = dso_local constant \[(\d+) x i8\] (c"(.*)"|zeroinitializer)', t, re.M)
    at = int(re.search(r'^@pc_data_\w+?_at = dso_local constant i32 (\d+)', t, re.M).group(1))
    pcfn = {m.group(2): int(m.group(1)) for m in re.finditer(r'\{ i32 (\d+), ptr @([\w.$-]+) \}', t.split('@pc_pcfn_', 1)[1])} \
        if '@pc_pcfn_' in t else {}
    if not name or name.group(3) == 'zeroinitializer': return b'', at, pcfn
    s, out, i = name.group(4), bytearray(), 0
    while i < len(s):
        if s[i] == '\\': out.append(int(s[i + 1:i + 3], 16)); i += 3
        else: out += s[i].encode('latin-1'); i += 1
    return bytes(out), at, pcfn


def asm_data(ll, work):
    """{IR global name: [(kind, width, value)]} from clang's i686 assembly of the unit's IR"""
    s = os.path.join(work, os.path.basename(ll)[:-3] + '.s')
    r = subprocess.run([p0.CC, '-O0', '-S', '-Wno-everything', ll, '-o', s], capture_output=True, text=True)
    if r.returncode: raise SystemExit(f'{ll}: clang -S: {r.stderr[-500:]}')
    out, cur = {}, None
    for ln in open(s, encoding='utf-8', errors='replace'):
        t = ln.split('#', 1)[0].strip() if not ln.lstrip().startswith(('.ascii', '.asciz')) else ln.strip()
        if not t: continue
        m = re.match(r'^(?:\.lcomm|\.comm)\s+([^,]+),(\d+)', t)
        if m:
            out[irname(m.group(1))] = [('zero', int(m.group(2)), 0)]; cur = None; continue
        m = re.match(r'^("?[\w.$@?-]+"?):$', t)
        if m:
            n = irname(m.group(1))
            cur = n if not n.startswith(('LBB', 'Ltmp', 'Lfunc', '.LBB', '.Ltmp', 'Lfunc')) else None
            if cur is not None: out[cur] = []
            continue
        if cur is None: continue
        m = re.match(r'^\.(long|short|byte|quad|zero|space|ascii|asciz)\b\s*(.*)$', t)
        if not m:
            cur = None; continue                       # anything else (a section, alignment, code): its data has ended
        k, v = m.groups()
        if k in ('zero', 'space'):
            n, _, fill = v.partition(',')
            out[cur].append(('bytes', int(n, 0), bytes([int(fill or '0', 0) & 0xFF]) * int(n, 0))); continue
        if k in ('ascii', 'asciz'):
            b = parse_ascii(v) + (b'\0' if k == 'asciz' else b'')
            out[cur].append(('bytes', len(b), b)); continue
        w = {'long': 4, 'short': 2, 'byte': 1, 'quad': 8}[k]
        for x in v.split(','):
            out[cur].append(('val', w, x.strip()))
    os.remove(s)
    return out


def irname(label):
    label = label.strip('"')
    if label.startswith('L_.') or label.startswith('L.'): return label[2:] if label.startswith('L_') else label[1:]
    if label.startswith('.L'): return label[2:]
    if label.startswith('_'): return label[1:]
    return label


def parse_ascii(v):
    s = v.strip()[1:-1]
    out, i = bytearray(), 0
    while i < len(s):
        if s[i] == '\\':
            c = s[i + 1]
            if c in '01234567':
                j = i + 1
                while j < len(s) and j < i + 4 and s[j] in '01234567': j += 1
                out.append(int(s[i + 1:j], 8)); i = j; continue
            out.append({'n': 10, 't': 9, 'r': 13, 'b': 8, 'f': 12, '"': 34, '\\': 92}.get(c, ord(c))); i += 2; continue
        out += s[i].encode('latin-1'); i += 1
    return bytes(out)


def check(build, unit, work):
    ll, m3 = os.path.join(build, 'll', unit + '.ll'), os.path.join(build, 'll', unit + '.m3.ll')
    blob, base, pcfn = blob_of(m3)
    lines = open(ll, encoding='utf-8').read().split('\n')
    mod = ir_m3.Module(lines)
    if not mod.data and not mod.data_at: return 0, 'no data'
    m3t = open(m3, encoding='utf-8').read()
    patches = {}
    for m in re.finditer(r'^@pc_patch_\w+?\.(\d+) = private constant \[\d+ x i8\] c"(.*)"$', m3t, re.M):
        s, out, i = m.group(2), bytearray(), 0
        while i < len(s):
            if s[i] == '\\': out.append(int(s[i + 1:i + 3], 16)); i += 3
            else: out += s[i].encode('latin-1'); i += 1
        patches[int(m.group(1))] = bytes(out)
    man = json.load(open(os.path.join(build, 'units_used.json'), encoding='utf-8')) if os.path.exists(
        os.path.join(build, 'units_used.json')) else {}
    syms = {}
    sp = man.get(unit, {}).get('syms')
    if sp: syms = {k: int(v) for k, v in json.load(open(sp, encoding='utf-8')).items()}
    bss = man.get(unit, {}).get('bss_syms') or []
    if len(bss) == 2: syms[bss[0]], syms[bss[1]] = base + mod.bss_start, base + mod.data_size

    def addr(name):
        if name in mod.places: return base + mod.places[name][0]
        if name in pcfn: return pcfn[name]
        if name in mod.fns and mod.fns[name] is not None: return mod.fns[name]
        if name in syms: return syms[name]
        raise KeyError(name)

    def value(x):
        tot = 0
        for sign, term in re.findall(r'([+-]?)\s*([^+\-\s]+)', x):
            v = int(term, 0) if re.match(r'^-?(0x[0-9a-fA-F]+|\d+)$', term) else addr(irname(term))
            tot += -v if sign == '-' else v
        return tot
    asm = asm_data(ll, work)

    def expected(name, size):
        exp = bytearray()
        for kind, w, v in asm.get(name, []):
            if kind == 'zero': exp += bytes(w)
            elif kind == 'bytes': exp += v
            else: exp += (value(v) & ((1 << 8 * w) - 1)).to_bytes(w, 'big')
        return bytes(exp[:size]).ljust(size, b'\0')
    for name, k, rest in mod.data:
        off, size = mod.places[name]
        if name not in asm: return 1, f'{name}: not in clang\'s assembly'
        exp = expected(name, size)
        if blob[off:off + size] != exp:
            i = next(j for j in range(size) if blob[off + j] != exp[j])
            return 1, f'{name} (+{off}, {size} bytes) differs at +{i}: rewrite {blob[off + i:off + i + 8].hex()} clang {exp[i:i + 8].hex()}'
    for k, (name, _, rest, a) in enumerate(mod.data_at):
        got = patches.get(k, b'')
        if name not in asm: return 1, f'{name} (DATA_AT): not in clang\'s assembly'
        if got != expected(name, len(got)) or not got:
            return 1, f'{name} (DATA_AT 0x{a:08X}) differs: rewrite {got[:8].hex()} clang {expected(name, len(got))[:8].hex()}'
    return 0, (f'{len(mod.data)} globals, {mod.data_size} bytes equal' +
               (f'; {len(mod.data_at)} DATA_AT patches equal' if mod.data_at else ''))


def main():
    build = sys.argv[1]
    res = json.load(open(os.path.join(build, 'results.json'), encoding='utf-8'))
    units = sys.argv[2:] or sorted(n for n, r in res.items() if r.get('step') == 'object')
    work = os.path.join(p0.WORK, 'tmp', 'pcp1_datacheck')
    os.makedirs(work, exist_ok=True)
    bad = 0
    for u in units:
        lines = open(os.path.join(build, 'll', u + '.ll'), encoding='utf-8').read().split('\n')
        md = ir_m3.Module(lines)
        if not md.data and not md.data_at: continue
        b, msg = check(build, u, work)
        bad += b
        print(f'{u}: {"DIFFERS " if b else ""}{msg}')
    sys.exit(1 if bad else 0)


if __name__ == '__main__':
    main()
