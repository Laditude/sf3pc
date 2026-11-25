"""The 64-bit build's IR rewrite (route M3, route (a): an ILP32 IR rewrite retargeted to x86-64; docs/PC_NATIVE.md section 9).

    python -I m3/tools/ir_m3.py IN.ll OUT.ll --module 1ST [--stats]

IN.ll is the same IR P0 starts from (clang's unoptimised i686 IR of the game's C: ILP32, so every structure layout,
sizeof and pointer step is the Saturn's 32-bit one). The output is x86-64 IR (Windows, the platform's ABI) in which
every game pointer is a 32-bit Saturn address:

- **Game pointers are `ptr addrspace(271)`.** x86's address space 271 is a 32-bit pointer (MSVC's `__ptr32 __uptr`)
  that the x86-64 back end knows; the data layout already sizes it 32 bits, so structures, GEP steps, pointer
  arithmetic and comparisons stay the ILP32 ones. Every `ptr` of the game's C is renamed to it: types, parameters,
  returns, GEPs, phis, selects, casts, structure types.
- **Byte order and the address**, as P0's ir_be.py: every i8/i16/i32/i64/ptr load and store becomes an inline helper
  (pc_ld.T / pc_st.T, volatile kept), which turns the Saturn address into the host's with pc_memmap's 64-bit word
  for its MB (host = word + address; m3/src/memmap.cpp), byte-swaps, or calls io.cpp for a register. `atomicrmw xchg`
  (SGL's test-and-set locks) becomes pc_xchg.T (one game thread: a load and a store).
- **Host values stay host:** stack slots the function never lets out (P0's rule: used only as the address of its own
  loads and stores) stay native allocas (64-bit host pointers, `ptr`); so do the return address and the host function
  pc_fn gives. Every other stack slot (an array, a structure, a local passed by pointer) needs a Saturn address: it
  gets a frame on the PC stack (pc_ssp, in Saturn address space) at the function's entry, freed before each return.
- **Calls by address** go through pc_fn(Saturn address) as in P0 (the host function it returns is called).
- **Inline assembly, loop ticks, entry probes, the dispatch table:** as P0.
- **Target:** the data layout and triple become x86-64 Windows; the i686 CPU attributes are dropped.

It stops on anything it doesn't know: another memory operation still on a game pointer (a vector load, memcpy, any
other atomic), unknown inline assembly.
--stats prints the counts.
"""
import os, re, sys, argparse, collections

DL = 'e-m:w-p270:32:32-p271:32:32-p272:64:64-i64:64-i128:128-f80:128-n8:16:32:64-S128'
TRIPLE = 'x86_64-w64-windows-gnu'
G = 'ptr addrspace(271)'                                   # a game pointer: a 32-bit Saturn address
TYPES = ('i8', 'i16', 'i32', 'i64', 'ptr')
NAME = r'%[\w.$-]+'
LOAD = re.compile(r'^(\s*)(%[\w.$-]+) = load (volatile )?(i8|i16|i32|i64|ptr), ptr (.*)$')
STORE = re.compile(r'^(\s*)store (volatile )?(i8|i16|i32|i64|ptr) (.*)$')
XCHG = re.compile(r'^(\s*)(%[\w.$-]+) = atomicrmw (volatile )?xchg ptr (.*)$')
DEFINE = re.compile(r'^define (.*?)@([\w.$-]+)\((.*)$')
SECTION = re.compile(r'section "\.orig\.(0x[0-9A-Fa-f]+)"')
ALLOCA = re.compile(r'^\s*(%[\w.$-]+) = alloca ')
ALLOCA_FULL = re.compile(r'^(\s*)(%[\w.$-]+) = alloca (.*), align (\d+)$')
ASM_GET = re.compile(r'call i32 asm sideeffect "stc sr,\$0", "[^"]*"\(\)')
ASM_SET = re.compile(r'call void asm sideeffect "ldc \$0,sr", "[^"]*"\(i32 (?:noundef )?(%[\w.$-]+|-?\d+)\)')
ASM_WRAP = re.compile(r'call void asm sideeffect "[^"]*jsr @r0[^"]*\.long _([\w$]+)[^"]*", "[^"]*"\(\)')
ASM_ANY = re.compile(r'\basm\b (sideeffect )?"')
PTR = re.compile(r'(?<![\w.$@%"-])ptr(?![\w.$-])')
DBG = re.compile(r'(, !dbg ![0-9]+)\s*$')
LIFETIME = re.compile(r'call void @llvm\.lifetime\.(start|end)\.p0\((?:i64 \d+, )?ptr (%[\w.$-]+)\)')
DBG_DECLARE = re.compile(r'^\s*#dbg_declare\(ptr (%[\w.$-]+),')
RET_ADDR = re.compile(r'^\s*(%[\w.$-]+) = call ptr @llvm\.(returnaddress|frameaddress)\.p0\(')


def operand(s, i):
    """the end of the IR value starting at s[i]: a name, a constant expression (balanced parentheses) or a literal"""
    if s[i] in '%@':
        j = i + 1
        while j < len(s) and (s[j].isalnum() or s[j] in '._$-'): j += 1
        return j
    j = i
    while j < len(s) and s[j] not in ',() ': j += 1
    if j < len(s) and s[j] == ' ' and s[i:j] in ('inttoptr', 'getelementptr', 'bitcast', 'ptrtoint', 'add', 'sub',
                                                  'or', 'and', 'xor', 'mul', 'shl', 'trunc', 'zext', 'sext'):
        k = s.index('(', j)
        depth = 0
        while True:
            if s[k] == '(': depth += 1
            elif s[k] == ')':
                depth -= 1
                if depth == 0: return k + 1
            k += 1
    return j


def ren(s):
    """every `ptr` type of the game's C becomes a 32-bit game pointer"""
    return PTR.sub(G, s)


def host_back(s, host):
    """operands that are host pointers (native stack slots, the return address) keep the host's `ptr`"""
    if not host: return s
    return re.sub(r'ptr addrspace\(271\)( (?:noundef |nonnull |captures\(none\) )*)(%[\w.$-]+)(?![\w.$-])',
                  lambda m: ('ptr' + m.group(1) + m.group(2)) if m.group(2) in host else m.group(0), s)


# the helpers' address step: count the access's cycles (as P0), then the MB's word: host address or a register
MAP = ['  %t0 = load i32, ptr @pc_cyc_pending, align 4', '  %t1 = add i32 %t0, 4',
       '  store i32 %t1, ptr @pc_cyc_pending, align 4', f'  %a = ptrtoint {G} %p0 to i32', '  %m = lshr i32 %a, 20',
       '  %dp = getelementptr inbounds i64, ptr @pc_memmap, i32 %m', '  %d = load i64, ptr %dp, align 8',
       '  %io = and i64 %d, 1', '  %f = icmp eq i64 %io, 0', '  %az = zext i32 %a to i64', '  %h = add i64 %d, %az',
       '  %p = inttoptr i64 %h to ptr', '  br i1 %f, label %fast, label %slow']


def helpers():
    out = ['', '; ---- M3: big-endian access helpers at a base (m3/tools/ir_m3.py) ----',
           '@pc_memmap = external global [4096 x i64]', '@pc_cyc_pending = external global i32',
           '@pc_ssp = external global i32',
           f'declare ptr @pc_fn({G})', 'declare void @pc_enter(i32)', 'declare void @pc_tick()', 'declare i32 @pc_sr_get()',
           'declare void @pc_sr_set(i32)',
           'declare i8 @pc_io_rd8(i32)', 'declare i16 @pc_io_rd16(i32)', 'declare i32 @pc_io_rd32(i32)',
           'declare void @pc_io_wr8(i32, i8)', 'declare void @pc_io_wr16(i32, i16)', 'declare void @pc_io_wr32(i32, i32)',
           'declare i16 @llvm.bswap.i16(i16)', 'declare i32 @llvm.bswap.i32(i32)', 'declare i64 @llvm.bswap.i64(i64)']
    for vol in ('', 'v'):
        V = 'volatile ' if vol else ''
        for t in TYPES:
            it = 'i32' if t == 'ptr' else t
            rt = G if t == 'ptr' else t
            fast_ld = [f'  %v = load {V}{it}, ptr %p, align 1']
            fast_ld.append(f'  %s = call {it} @llvm.bswap.{it}({it} %v)' if it != 'i8' else '  %s = add i8 %v, 0')
            if t == 'ptr':
                fast_ld.append(f'  %r = inttoptr i32 %s to {G}'); fast_ret = f'ret {G} %r'
            else: fast_ret = f'ret {t} %s'
            if it == 'i64':
                slow_ld = ['  %h0 = call i32 @pc_io_rd32(i32 %a)', '  %a4 = add i32 %a, 4', '  %l0 = call i32 @pc_io_rd32(i32 %a4)',
                           '  %hh = zext i32 %h0 to i64', '  %h1 = shl i64 %hh, 32', '  %ll = zext i32 %l0 to i64',
                           '  %y = or i64 %h1, %ll', '  ret i64 %y']
            else:
                slow_ld = [f'  %y = call {it} @pc_io_rd{it[1:]}(i32 %a)']
                slow_ld += [f'  %yp = inttoptr i32 %y to {G}', f'  ret {G} %yp'] if t == 'ptr' else [f'  ret {t} %y']
            out += [f'define internal {rt} @pc_ld{vol}.{t}({G} %p0) alwaysinline {{', *MAP, 'fast:', *fast_ld,
                    '  ' + fast_ret, 'slow:', *slow_ld, '}']
            conv = [f'  %x = ptrtoint {G} %x0 to i32'] if t == 'ptr' else []
            xv = '%x' if t == 'ptr' else '%x0'
            sw = [f'  %s = call {it} @llvm.bswap.{it}({it} {xv})'] if it != 'i8' else [f'  %s = add i8 {xv}, 0']
            if it == 'i64':
                slow_st = ['  %hs = lshr i64 %x0, 32', '  %h0 = trunc i64 %hs to i32', '  %l0 = trunc i64 %x0 to i32',
                           '  call void @pc_io_wr32(i32 %a, i32 %h0)', '  %a4 = add i32 %a, 4',
                           '  call void @pc_io_wr32(i32 %a4, i32 %l0)']
            else:
                slow_st = [f'  call void @pc_io_wr{it[1:]}(i32 %a, {it} {xv})']
            out += [f'define internal void @pc_st{vol}.{t}({G} %p0, {rt} %x0) alwaysinline {{', *conv, *MAP, 'fast:', *sw,
                    f'  store {V}{it} %s, ptr %p, align 1', '  ret void', 'slow:', *slow_st, '  ret void', '}']
    for t in ('i8', 'i16', 'i32'):         # test-and-set and friends: one game thread, so a load then a store
        out += [f'define internal {t} @pc_xchg.{t}({G} %p, {t} %x) alwaysinline {{',
                f'  %o = call {t} @pc_ldv.{t}({G} %p)', f'  call void @pc_stv.{t}({G} %p, {t} %x)', f'  ret {t} %o', '}']
    return out


def rewrite(lines, module, stats):
    out, i, n = [], 0, len(lines)
    table, uid = [], 0
    while i < n:
        ln = lines[i]
        if ln.startswith('target datalayout'):
            out.append(f'target datalayout = "{DL}"'); i += 1; continue
        if ln.startswith('target triple'):
            out.append(f'target triple = "{TRIPLE}"'); i += 1; continue
        if ln.startswith('attributes #'):
            out.append(re.sub(r' "(target-cpu|target-features|tune-cpu)"="[^"]*"', '', ln)); i += 1; continue
        if re.match(r'^%[\w.$-]+ = type ', ln):           # structure types: pointer fields are 32-bit game pointers
            out.append(ren(ln)); i += 1; continue
        if ln.startswith('declare '):
            out.append(ln if '@llvm.' in ln else ren(ln)); i += 1; continue
        m = DEFINE.match(ln)
        if not m:
            out.append(ln); i += 1; continue
        name = m.group(2)
        j = i + 1
        while lines[j] != '}': j += 1
        body = lines[i + 1:j]
        sec = SECTION.search(ln)
        internal = ' internal ' in ' ' + m.group(1)
        if sec:
            table.append((int(sec.group(1), 16), name, internal))
        # stack slots that never leave the function: every use the address of a load or store, or a lifetime mark
        allocas = {a.group(1) for a in map(ALLOCA.match, body) if a}
        escaped = set()
        if allocas:
            pat = re.compile(r'(%[\w.$-]+)(?![\w.$-])')
            for b in body:
                if ALLOCA.match(b): continue
                for u in pat.finditer(b):
                    v = u.group(1)
                    if v not in allocas or v in escaped: continue
                    s = b.strip()
                    ok = (re.search(r'= load (volatile )?[\w]+, ptr ' + re.escape(v) + r'(,|$)', s)
                          or (s.startswith('store ') and re.search(r', ptr ' + re.escape(v) + r'(,|$)', s)
                              and not re.search(r'^store (volatile )?\w+ ' + re.escape(v) + ',', s))
                          or 'llvm.lifetime.' in s or s.startswith('#dbg_declare('))
                    if not ok: escaped.add(v)
        local = allocas - escaped
        host = set(local)
        for b in body:
            r = RET_ADDR.match(b)
            if r: host.add(r.group(1))
        stats['locals_kept'] += len(local); stats['locals_pc_stack'] += len(escaped)
        # the ORIG() address is in the dispatch table; the code itself goes to .text (lldb doesn't place breakpoints
        # in lld's merged .orig section)
        nb = [SECTION.sub('', ren(ln)).replace('  ', ' ')]
        seen_labels = set()
        if sec and not internal:
            nb.append(f'  call void @pc_enter(i32 {int(sec.group(1), 16)})')
            stats['probes'] += 1
        if escaped:
            nb.append('  %pc.fp = load i32, ptr @pc_ssp, align 4')
            stats['pc_stack_frames'] += 1
        for b in body:
            dbg = DBG.search(b)
            dbg = dbg.group(1) if dbg else ''
            lab = re.match(r'^([\w.$-]+):', b)
            if lab: seen_labels.add('%' + lab.group(1))
            if b.lstrip().startswith('br ') and any(t in seen_labels for t in re.findall(r'label (%[\w.$-]+)', b)):
                nb.append('  call void @pc_tick()')          # a loop's back edge: time passes, interrupts come
                stats['loop_ticks'] += 1
            if escaped and b.lstrip().startswith('ret '):
                nb.append('  store i32 %pc.fp, ptr @pc_ssp, align 4')
            am = ALLOCA_FULL.match(b)
            if am and am.group(2) in escaped:
                ind, res, ty, al = am.groups()
                if ',' in ty and not ty.startswith(('{', '<{', '[')): raise SystemExit(f'{module}: alloca form in {name}: {b}')
                uid += 1
                k = uid
                align = max(int(al), 4)
                nb += [f'{ind}%pc.g.{k} = getelementptr {ren(ty)}, {G} null, i32 1',
                       f'{ind}%pc.z.{k} = ptrtoint {G} %pc.g.{k} to i32',
                       f'{ind}%pc.s.{k} = load i32, ptr @pc_ssp, align 4',
                       f'{ind}%pc.t.{k} = sub i32 %pc.s.{k}, %pc.z.{k}',
                       f'{ind}%pc.u.{k} = and i32 %pc.t.{k}, {-align}',
                       f'{ind}store i32 %pc.u.{k}, ptr @pc_ssp, align 4',
                       f'{ind}{res} = inttoptr i32 %pc.u.{k} to {G}']
                stats['pc_stack_slots'] += 1
                continue
            lt = LIFETIME.search(b)
            if lt:
                if lt.group(2) in escaped: continue          # its slot is on the PC stack now
                nb.append(b); continue
            dd = DBG_DECLARE.match(b)
            if dd:
                if dd.group(1) in local: nb.append(b)       # a native slot keeps its variable; a PC-stack one is dropped
                continue
            if RET_ADDR.match(b):
                nb.append(b); continue
            lm = LOAD.match(b)
            if lm:
                ind, res, vol, t, rest = lm.groups()
                e = operand(rest, 0)
                p = rest[:e]
                if p in local:
                    stats['native_' + t] += 1; nb.append(host_back(ren(b), host)); continue
                stats[('vload_' if vol else 'load_') + t] += 1
                rt = G if t == 'ptr' else t
                nb.append(f'{ind}{res} = call {rt} @pc_ld{"v" if vol else ""}.{t}({G} {ren(p)}){dbg}'); continue
            sm = STORE.match(b)
            if sm:
                ind, vol, t, rest = sm.groups()
                e = operand(rest, 0)
                val = rest[:e]
                assert rest[e:e + 6] == ', ptr ', b
                e2 = operand(rest, e + 6)
                p = rest[e + 6:e2]
                if p in local:
                    stats['native_' + t] += 1; nb.append(host_back(ren(b), host)); continue
                stats[('vstore_' if vol else 'store_') + t] += 1
                vt = G if t == 'ptr' else t
                nb.append(f'{ind}call void @pc_st{"v" if vol else ""}.{t}({G} {ren(p)}, {vt} {ren(val)}){dbg}'); continue
            xm = XCHG.match(b)
            if xm:
                ind, res, vol, rest = xm.groups()
                e = operand(rest, 0)
                p = rest[:e]
                tm = re.match(r', (i8|i16|i32) ([^ ,]+) ', rest[e:])
                if not tm or p in local: raise SystemExit(f'{module}: atomicrmw form in {name}: {b.strip()}')
                stats['xchg'] += 1
                nb.append(f'{ind}{res} = call {tm.group(1)} @pc_xchg.{tm.group(1)}({G} {ren(p)}, {tm.group(1)} {tm.group(2)}){dbg}')
                continue
            if ' asm ' in b and ASM_ANY.search(b):
                c = ASM_GET.sub('call i32 @pc_sr_get()', b)
                c = ASM_SET.sub(lambda x: f'call void @pc_sr_set(i32 {x.group(1)})', c)
                c = ASM_WRAP.sub(lambda x: f'call void @{x.group(1)}()', c)
                if ASM_ANY.search(c):
                    raise SystemExit(f'{module}: inline assembly the rewrite does not know, in {name}: {b.strip()[:200]}')
                stats['asm'] += 1; nb.append(host_back(ren(c), host)); continue
            c = host_back(ren(b), host)
            cm = re.match(r'^(\s*(?:%[\w.$-]+ = )?(?:tail |musttail |notail )?call )(.*)$', c)
            if cm:
                head, rest = cm.groups()
                mm = re.match(r'((?:[\w]+ )*?(?:void|i1|i8|i16|i32|i64|ptr addrspace\(271\)|ptr|float|double)'
                              r'(?: (?:signext|zeroext|noundef|nonnull|noalias|align \d+))* )'
                              r'(%[\w.$-]+|inttoptr \(.*?to ptr addrspace\(271\)\))\(', rest)
                if mm:
                    uid += 1
                    v = f'%pcf.{uid}'
                    nb.append(f'  {v} = call ptr @pc_fn({G} {mm.group(2)}){dbg}')
                    nb.append(head + mm.group(1) + v + rest[mm.end(2):])
                    stats['indirect_calls'] += 1
                    continue
            nb.append(c)
        nb.append('}')
        # nothing may still touch memory through a game pointer directly (it would read the host's low 4 GB)
        for b in nb:
            s = b.strip()
            if re.match(r'^(%[\w.$-]+ = )?(load|store|atomicrmw|cmpxchg|va_arg)\b', s) and 'addrspace(271)' in s.split(' = ', 1)[-1].split('!', 1)[0] \
                    and not re.match(r'^%[\w.$-]+ = load ptr addrspace\(271\), ptr %', s) \
                    and not re.match(r'^store (volatile )?ptr addrspace\(271\) [^,]+, ptr %', s):
                raise SystemExit(f'{module}: a memory access left on a game pointer, in {name}: {s[:200]}')
            if re.search(r'@llvm\.mem(cpy|move|set)', s):
                raise SystemExit(f'{module}: a memory intrinsic on game memory, in {name}: {s[:200]}')
        out += nb
        i = j + 1
    best = {}
    for a, nm, internal in table:
        if a not in best or (best[a][1] and not internal): best[a] = (nm, internal)
    mod = module.lower()
    ent = ', '.join(f'{{ i32, ptr }} {{ i32 {a}, ptr @{nm} }}' for a, (nm, _) in sorted(best.items()))
    out += ['', f'@pc_disp_{mod} = dso_local constant [{len(best)} x {{ i32, ptr }}] [{ent}]',
            f'@pc_disp_{mod}_n = dso_local constant i32 {len(best)}']
    stats['dispatch_entries'] = len(best)
    have = {d.group(1) for d in map(re.compile(r'^declare [^@]*@([\w.$-]+)\(').match, out) if d}
    return out + [h for h in helpers() if not (h.startswith('declare ') and re.search(r'@([\w.$-]+)\(', h).group(1) in have)]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('inp'); ap.add_argument('out'); ap.add_argument('--module', required=True)
    ap.add_argument('--stats', action='store_true')
    a = ap.parse_args()
    lines = open(a.inp, encoding='utf-8').read().split('\n')
    stats = collections.Counter()
    out = rewrite(lines, a.module, stats)
    open(a.out, 'w', encoding='utf-8', newline='\n').write('\n'.join(out) + '\n')
    if a.stats:
        print(a.module + ': ' + ', '.join(f'{k} {v}' for k, v in sorted(stats.items())))


if __name__ == '__main__':
    main()
