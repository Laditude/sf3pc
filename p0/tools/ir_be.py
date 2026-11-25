"""The PC build's IR rewrite (PC P0, 22 Nov 2026): the byte-order pass of PC_NATIVE.md §2.1 done on clang's textual
IR, so it needs no LLVM development libraries (no C++ pass plugin): clang writes the game C's unoptimised IR
(-O2 -Xclang -disable-llvm-passes), this rewrites it, and clang optimises and compiles the result (-O2 -c FILE.ll).

    python -I pc/tools/ir_be.py IN.ll OUT.ll --module 1ST [--stats]

What it does, per function of the game's C (functions named pc_* are the platform's and left alone):
- **Byte order.** Every load and store of i8/i16/i32/i64/ptr becomes a call of an inline helper (pc_ld.T / pc_st.T,
  appended to the module): the Saturn's memory holds big-endian values, so 16/32/64-bit values and pointers are byte
  swapped (llvm.bswap); every access checks the address's MB first (pc_memmap, one word per MB): mapped memory
  (work RAM, VRAM, host memory) is read and written directly (at the address plus pc_memmap's offset for its MB: 0,
  or where a RAM had to live elsewhere), the Saturn's registers go to the platform (pc_io_rd/wr8/16/32). Stack slots the function never lets out (an alloca used only as the address of its own loads
  and stores) stay native: they are host values only this function sees.
- **Calls by address.** A call through a pointer (CALLF, a function word from a table, a BIOS vector) calls
  pc_fn(address) first, which gives the host function the dispatch table has for that Saturn address now
  (pc/src/dispatch.cpp).
- **Inline assembly.** stc sr / ldc sr become pc_sr_get / pc_sr_set (the platform's status register: the interrupt
  mask); a register-saving wrapper that calls a C body (`.long _name`) becomes the call.
- **Loops.** Each loop's back edge calls pc_tick(): the clock moves and interrupts are delivered there too, as on the
  Saturn an interrupt reaches a CPU that waits in a loop on memory an interrupt handler changes.
- **Probes.** Each function marked ORIG(addr) calls pc_enter(addr) first: the platform's clock (interrupts are delivered
  there) and the call trace compared with the emulator's (pc/tools/boot_trace.py).
- **Dispatch table.** @pc_disp_<module> = [{addr, function}] of every ORIG() function, with @pc_disp_<module>_n.
--stats prints the counts (the byte-order measure of PC_NATIVE.md's P0 section).
"""
import re, sys, argparse, collections

TYPES = ('i8', 'i16', 'i32', 'i64', 'ptr')
LOAD = re.compile(r'^(\s*)(%[\w.$-]+) = load (volatile )?(i8|i16|i32|i64|ptr), ptr (.*)$')
STORE = re.compile(r'^(\s*)store (volatile )?(i8|i16|i32|i64|ptr) (.*)$')
DEFINE = re.compile(r'^define (.*?)@([\w.$-]+)\((.*)$')
SECTION = re.compile(r'section "\.orig\.(0x[0-9A-Fa-f]+)"')
ALLOCA = re.compile(r'^\s*(%[\w.$-]+) = alloca ')
CALL = re.compile(r'^(\s*(?:%[\w.$-]+ = )?(?:tail |musttail |notail )?call )(.*)$')
ASM_GET = re.compile(r'call i32 asm sideeffect "stc sr,\$0", "[^"]*"\(\)')
ASM_SET = re.compile(r'call void asm sideeffect "ldc \$0,sr", "[^"]*"\(i32 (?:noundef )?(%[\w.$-]+|-?\d+)\)')
ASM_WRAP = re.compile(r'call void asm sideeffect "[^"]*jsr @r0[^"]*\.long _([\w$]+)[^"]*", "[^"]*"\(\)')
ASM_ANY = re.compile(r'\basm\b (sideeffect )?"')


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
    if j < len(s) and s[j] == ' ' and s[i:j] in ('getelementptr',): pass
    return j


# every access counts 4 cycles into pc_cyc_pending (sched.cpp adds them to the clock at the next call or register
# access); the address check every helper starts with: pc_memmap's word for the address's MB is the offset to the host address
# (0 where the Saturn's memory is mapped at its own address, another where it lives elsewhere), or 1: a register
MAP = ['  %t0 = load i32, ptr @pc_cyc_pending, align 4', '  %t1 = add i32 %t0, 4',
       '  store i32 %t1, ptr @pc_cyc_pending, align 4', '  %a = ptrtoint ptr %p0 to i32', '  %m = lshr i32 %a, 20', '  %dp = getelementptr i32, ptr @pc_memmap, i32 %m',
       '  %d = load i32, ptr %dp, align 4', '  %io = and i32 %d, 1', '  %f = icmp eq i32 %io, 0',
       '  %h = add i32 %a, %d', '  %p = inttoptr i32 %h to ptr', '  br i1 %f, label %fast, label %slow']


def helpers():
    """the inline load/store helpers (IR), plain and volatile"""
    out = ['', '; ---- PC P0: big-endian access helpers (pc/tools/ir_be.py) ----',
           '@pc_memmap = external global [4096 x i32]', '@pc_cyc_pending = external global i32',
           'declare ptr @pc_fn(ptr)', 'declare void @pc_enter(i32)', 'declare void @pc_tick()', 'declare i32 @pc_sr_get()',
           'declare void @pc_sr_set(i32)',
           'declare i8 @pc_io_rd8(i32)', 'declare i16 @pc_io_rd16(i32)', 'declare i32 @pc_io_rd32(i32)',
           'declare void @pc_io_wr8(i32, i8)', 'declare void @pc_io_wr16(i32, i16)', 'declare void @pc_io_wr32(i32, i32)',
           'declare i16 @llvm.bswap.i16(i16)', 'declare i32 @llvm.bswap.i32(i32)', 'declare i64 @llvm.bswap.i64(i64)']
    for vol in ('', 'v'):
        V = 'volatile ' if vol else ''
        for t in TYPES:
            it = 'i32' if t == 'ptr' else t
            fast_ld = [f'  %v = load {V}{it}, ptr %p, align 1']
            if it != 'i8': fast_ld.append(f'  %s = call {it} @llvm.bswap.{it}({it} %v)')
            else: fast_ld.append('  %s = add i8 %v, 0')
            if t == 'ptr':
                fast_ld.append('  %r = inttoptr i32 %s to ptr'); fast_ret = 'ret ptr %r'
            else: fast_ret = f'ret {t} %s'
            if it == 'i64':
                slow_ld = ['  %h0 = call i32 @pc_io_rd32(i32 %a)', '  %a4 = add i32 %a, 4', '  %l0 = call i32 @pc_io_rd32(i32 %a4)',
                           '  %hh = zext i32 %h0 to i64', '  %h1 = shl i64 %hh, 32', '  %ll = zext i32 %l0 to i64',
                           '  %y = or i64 %h1, %ll', '  ret i64 %y']
            else:
                slow_ld = [f'  %y = call {it} @pc_io_rd{it[1:]}(i32 %a)']
                slow_ld += ['  %yp = inttoptr i32 %y to ptr', '  ret ptr %yp'] if t == 'ptr' else [f'  ret {t} %y']
            out += [f'define internal {t} @pc_ld{vol}.{t}(ptr %p0) alwaysinline {{', *MAP, 'fast:', *fast_ld, '  ' + fast_ret,
                    'slow:', *slow_ld, '}']
            conv = ['  %x = ptrtoint ptr %x0 to i32'] if t == 'ptr' else []
            xv = '%x' if t == 'ptr' else '%x0'
            sw = [f'  %s = call {it} @llvm.bswap.{it}({it} {xv})'] if it != 'i8' else [f'  %s = add i8 {xv}, 0']
            if it == 'i64':
                slow_st = ['  %hs = lshr i64 %x0, 32', '  %h0 = trunc i64 %hs to i32', '  %l0 = trunc i64 %x0 to i32',
                           '  call void @pc_io_wr32(i32 %a, i32 %h0)', '  %a4 = add i32 %a, 4',
                           '  call void @pc_io_wr32(i32 %a4, i32 %l0)']
            else:
                slow_st = [f'  call void @pc_io_wr{it[1:]}(i32 %a, {it} {xv})']
            out += [f'define internal void @pc_st{vol}.{t}(ptr %p0, {t} %x0) alwaysinline {{', *conv, *MAP, 'fast:', *sw,
                    f'  store {V}{it} %s, ptr %p, align 1', '  ret void', 'slow:', *slow_st, '  ret void', '}']
    return out


def rewrite(lines, module, stats):
    out, i, n = [], 0, len(lines)
    table, uid = [], 0
    while i < n:
        ln = lines[i]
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
        if name.startswith('pc_'):
            out += lines[i:j + 1]; i = j + 1; continue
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
                          or 'llvm.lifetime.' in s)
                    if not ok: escaped.add(v)
        local = allocas - escaped
        stats['locals_kept'] += len(local); stats['locals_escaping'] += len(escaped)
        nb = [ln]
        seen_labels = set()
        if sec and not internal:
            nb.append(f'  call void @pc_enter(i32 {int(sec.group(1), 16)})')
            stats['probes'] += 1
        for b in body:
            lab = re.match(r'^([\w.$-]+):', b)
            if lab: seen_labels.add('%' + lab.group(1))
            if b.lstrip().startswith('br ') and any(t in seen_labels for t in re.findall(r'label (%[\w.$-]+)', b)):
                nb.append('  call void @pc_tick()')          # a loop's back edge: time passes, interrupts come
                stats['loop_ticks'] += 1
            lm = LOAD.match(b)
            if lm:
                ind, res, vol, t, rest = lm.groups()
                e = operand(rest, 0)
                p = rest[:e]
                if p in local:
                    stats['native_' + t] += 1; nb.append(b); continue
                stats[('vload_' if vol else 'load_') + t] += 1
                nb.append(f'{ind}{res} = call {t} @pc_ld{"v" if vol else ""}.{t}(ptr {p})'); continue
            sm = STORE.match(b)
            if sm:
                ind, vol, t, rest = sm.groups()
                e = operand(rest, 0)
                val = rest[:e]
                assert rest[e:e + 6] == ', ptr ', b
                e2 = operand(rest, e + 6)
                p = rest[e + 6:e2]
                if p in local:
                    stats['native_' + t] += 1; nb.append(b); continue
                stats[('vstore_' if vol else 'store_') + t] += 1
                nb.append(f'{ind}call void @pc_st{"v" if vol else ""}.{t}(ptr {p}, {t} {val})'); continue
            if ' asm ' in b and ASM_ANY.search(b):
                c = ASM_GET.sub('call i32 @pc_sr_get()', b)
                c = ASM_SET.sub(lambda x: f'call void @pc_sr_set(i32 {x.group(1)})', c)
                c = ASM_WRAP.sub(lambda x: f'call void @{x.group(1)}()', c)
                if ASM_ANY.search(c):
                    raise SystemExit(f'{module}: inline assembly the rewrite does not know, in {name}: {b.strip()[:200]}')
                stats['asm'] += 1; nb.append(c); continue
            cm = CALL.match(b)
            if cm and ' asm ' not in b:
                head, rest = cm.groups()
                # the return type (and its attributes) then the callee: an indirect callee is a value, not @name
                k = 0
                parts = rest
                # find the callee: the first token starting with % or a constant expression, before '('
                mm = re.match(r'((?:[\w]+ )*?(?:void|i1|i8|i16|i32|i64|ptr|float|double)(?: (?:signext|zeroext|noundef|nonnull|noalias|align \d+))* )'
                              r'(%[\w.$-]+|inttoptr \(.*?to ptr\))\(', parts)
                if mm:
                    callee = mm.group(2)
                    uid += 1
                    v = f'%pcf.{uid}'
                    nb.append(f'  {v} = call ptr @pc_fn(ptr {callee})')
                    nb.append(head + mm.group(1) + v + parts[mm.end(2):])
                    stats['indirect_calls'] += 1
                    continue
            nb.append(b)
        nb.append('}')
        out += nb
        i = j + 1
    # the dispatch table: every ORIG() function by its address (a global function first, else a static one)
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
