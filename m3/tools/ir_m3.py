"""The 64-bit build's IR rewrite (route M3, route (a): an ILP32 IR rewrite retargeted to x86-64; docs/PC_NATIVE.md section 9).

    python -I m3/tools/ir_m3.py IN.ll OUT.ll --module NAME [--syms FILE] [--data-base ADDR] [--pcfn-base ADDR] [--stats]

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
  (SGL's test-and-set locks) becomes pc_xchg.T (one game thread: a load and a store). llvm.memcpy / memmove / memset
  (structure copies) become the platform's pc_memcpy / pc_memmove / pc_memset on Saturn addresses.
- **Host values stay host:** stack slots the function never lets out (P0's rule: used only as the address of its own
  loads and stores) stay native allocas (64-bit host pointers, `ptr`); so do the return address, the host function
  pc_fn gives, and the platform's variables the game C reads by name (`sf3_opt_<NAME>`, the switches; `sf3_pc_*`; `sf3_trv`, the translation's engine values; `sgl_cap_points` / `sgl_cap_polys`, SGL's two caps, `pc_model_polys`, a combat model's polygons (p0/src/sglbuf.cpp), and `pc_objects` / `pc_view_blocks` / `pc_fx_slots_own`, the table sizes of wide ids phase 4, p0/src/game_abi.cpp).
  Every other stack slot (an array, a structure, a local passed by pointer) needs a Saturn address: it gets a frame on
  the PC stack (pc_ssp, in Saturn address space) at the function's entry, freed before each return.
- **Symbols used as addresses (P1).** Every symbol the C names gets a Saturn address: a function by its ORIG()
  address (a function with none, whose address the C takes, by a PC function address from --pcfn-base, listed in
  @pc_pcfn_<NAME>); a variable or function the unit only declares by the unit's symbol-address table (--syms, from
  m3/tools/units.py: what the Saturn link gets as PROVIDE()s); data the C defines (tables, strings, an overlay's state)
  by its place in the unit's block of the PC data region (--data-base), whose bytes, big-endian with every pointer a
  Saturn address, are @pc_data_<NAME> for the platform to put there. A call to a declared function goes through pc_fn
  by its address. Every defined symbol becomes internal, so units with the same names link into one program.
- **Calls by address** go through pc_fn(Saturn address) as in P0 (the host function it returns is called).
- **Inline assembly:** `stc sr` / `ldc sr` (any clobbers) are the platform's status register, 1ST's DSP-interrupt
  wrapper a plain call (as P0); the empty statements Ghidra's C and the decomp keep for the SH compiler (barriers, a
  value passed through a register) become nothing, a compiler fence (with a memory clobber) or the value itself.
- **Frame builtins:** __builtin_stack_address() is the PC stack's pointer; __builtin_dwarf_cfa() the top of the
  function's PC-stack frame (the r15 its caller called it with: X012's frame records sit under it). The return and
  frame addresses stay host values.
- **Loop ticks, entry probes, the dispatch table:** as P0 (@pc_disp_<NAME>).
- **Target:** the data layout and triple become x86-64 Windows; the i686 CPU attributes are dropped.

It stops on anything it doesn't know: another memory operation still on a game pointer (a vector load, any other
atomic), unknown inline assembly, a symbol with no address. --stats prints the counts.
"""
import os, re, sys, json, argparse, collections
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ir_data

import importlib.util
_ts = importlib.util.spec_from_file_location('sf3pc_targets', os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', 'p0', 'targets.py'))
_targets = importlib.util.module_from_spec(_ts)
_ts.loader.exec_module(_targets)
_T = _targets.TARGETS[_targets.name()]         # the platform table (p0/targets.py; SF3PC_TARGET, default windows)
DL = _T['datalayout']
TRIPLE = _T['triple']
G = 'ptr addrspace(271)'                                   # a game pointer: a 32-bit Saturn address
TYPES = ('i8', 'i16', 'i32', 'i64', 'ptr')
NAME = r'%[\w.$-]+'
LOAD = re.compile(r'^(\s*)(%[\w.$-]+) = load (volatile )?(i8|i16|i32|i64|ptr), ptr (.*)$')
STORE = re.compile(r'^(\s*)store (volatile )?(i8|i16|i32|i64|ptr) (.*)$')
XCHG = re.compile(r'^(\s*)(%[\w.$-]+) = atomicrmw (volatile )?xchg ptr (.*)$')
DEFINE = re.compile(r'^define (.*?)@([\w.$-]+)\((.*)$')
SECTION = re.compile(r'section "\.orig\.(0x[0-9A-Fa-f]+)(?:\.g(\d+))?"')      # (P8: .g<N>, gated by runtime switches)
ALLOCA = re.compile(r'^\s*(%[\w.$-]+) = alloca ')
ALLOCA_FULL = re.compile(r'^(\s*)(%[\w.$-]+) = alloca (.*), align (\d+)$')
ASM_GET = re.compile(r'call i32 asm sideeffect "stc sr,\$0", "[^"]*"\(\)')
ASM_SET = re.compile(r'call void asm sideeffect "ldc \$0,sr", "[^"]*"\(i32 (?:noundef )?(%[\w.$-]+|-?\d+)\)')
ASM_WRAP = re.compile(r'call void asm sideeffect "[^"]*jsr @r0[^"]*\.long _([\w$]+)[^"]*", "[^"]*"\(\)')
ASM_ANY = re.compile(r'\basm\b (sideeffect )?"')
ASM_EMPTY = re.compile(r'^(\s*)(?:(%[\w.$-]+) = )?call (.*?) asm (?:sideeffect )?(?:alignstack )?"", "([^"]*)"\((.*)\)'
                       r'((?: #\d+)?(?:, ![\w.]+ ![0-9]+)*)\s*$')
PTR = re.compile(r'(?<![\w.$@%"-])ptr(?![\w.$-])')
DBG = re.compile(r'(, !dbg ![0-9]+)\s*$')
LIFETIME = re.compile(r'call void @llvm\.lifetime\.(start|end)\.p0\((?:i64 \d+, )?ptr (%[\w.$-]+)\)')
DBG_DECLARE = re.compile(r'^\s*#dbg_declare\(ptr (%[\w.$-]+),')
RET_ADDR = re.compile(r'^\s*(%[\w.$-]+) = call ptr @llvm\.(returnaddress|frameaddress)\.p0\(')
MEMCALL = re.compile(r'^(\s*)call void @llvm\.(memcpy|memmove|memset)\.[\w.]+\((.*)\)((?:, ![\w.]+ ![0-9]+)*)\s*$')
PTR_ATTRS = re.compile(r'^ptr((?: (?:noundef|nonnull|noalias|readonly|writeonly|nocapture|captures\(none\)|align \d+|'
                       r'dereferenceable\(\d+\)))*) ')
STACKADDR = re.compile(r'^(\s*)(%[\w.$-]+) = call ptr @llvm\.stackaddress\.p0\(\)(.*)$')
DWARF_CFA = re.compile(r'^(\s*)(%[\w.$-]+) = call ptr @llvm\.eh\.dwarf\.cfa\(i32 0\)(.*)$')
GLOBAL_DEF = re.compile(r'^@([\w.$-]+) = (?!external\b)((?:[\w()]+ )*?)(global|constant) (.*)$')
GLOBAL_EXT = re.compile(r'^@([\w.$-]+) = external (?:[\w()]+ )*?(?:global|constant) ')
DECLARE = re.compile(r'^declare [^@]*@([\w.$-]+)\(')
# the platform's own: variables the game C reads by name (host memory, no byte swap), functions it calls by name
HOST_VAR = re.compile(r'^(sf3_opt_\w+|sf3_pc_\w+|sf3_trv|sgl_cap_(?:points|polys)|pc_model_polys|pc_objects|pc_view_blocks|pc_fx_slots_own)$')
PLATFORM_FN = re.compile(r'^(pc_\w+|sf3_pc_\w+)$')
VALUE_REF = re.compile(r'(?<![\w.$-])@([\w.$-]+)(?![\w.$-]|\()')     # a symbol as a value (not a callee)
CALLEE = re.compile(r'(\bcall [^@]*?)@([\w.$-]+)\(')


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


def split_args(s):
    """'i32 %a, ptr %b' -> ['i32 %a', 'ptr %b'] (commas inside parentheses, brackets, braces kept)"""
    out, depth, cur = [], 0, ''
    for ch in s:
        if ch in '([{<': depth += 1
        elif ch in ')]}>': depth -= 1
        if ch == ',' and depth == 0: out.append(cur.strip()); cur = ''
        else: cur += ch
    if cur.strip(): out.append(cur.strip())
    return out


def ren(s):
    """every `ptr` type of the game's C becomes a 32-bit game pointer"""
    return PTR.sub(G, s)


def host_back(s, host):
    """operands that are host pointers (native stack slots, the return address, the platform's variables) keep `ptr`"""
    if not host: return s
    return re.sub(r'ptr addrspace\(271\)( (?:noundef |nonnull |captures\(none\) |align \d+ )*)([%@][\w.$-]+)(?![\w.$-])',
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
           f'declare void @pc_memcpy({G}, {G}, i32)', f'declare void @pc_memmove({G}, {G}, i32)',
           f'declare void @pc_memset({G}, i8, i32)',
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


# ---- the module's symbols ------------------------------------------------------------------------------------------
class Module:
    """what the unit defines and declares, and where its data goes. LINKED_DATA: names of data the C defines that a
    built image holds at linked addresses of its own (an overlay linked normally: the scenario layer); they are left
    out of the PC data region and named by their address, as declared data is (their lines in self.linked_lines)"""

    def __init__(self, lines, linked_data=()):
        self.layout = ir_data.Layout(lines)
        self.fns, self.decl_fns, self.data, self.ext = {}, set(), [], set()
        self.linked_lines = set()
        self.data_at = []                    # DATA_AT() (sf3.h): (name, line, rest, address) of bytes over the module's own
        for k, ln in enumerate(lines):
            m = DEFINE.match(ln)
            if m:
                s = SECTION.search(ln)
                self.fns[m.group(2)] = int(s.group(1), 16) if s else None
                continue
            m = DECLARE.match(ln)
            if m:
                if not m.group(1).startswith('llvm.'): self.decl_fns.add(m.group(1))
                continue
            m = GLOBAL_DEF.match(ln)
            if m and m.group(1) in linked_data:
                self.ext.add(m.group(1)); self.linked_lines.add(k)
                continue
            if m and not m.group(1).startswith('llvm.'):
                at = re.search(r'section "\.data_at\.(0x[0-9A-Fa-f]+)(?:\.g(\d+))?"', ln)
                if at: self.data_at.append((m.group(1), k, m.group(4), int(at.group(1), 16), int(at.group(2) or 0)))
                else: self.data.append((m.group(1), k, m.group(4)))
                continue
            m = GLOBAL_EXT.match(ln)
            if m: self.ext.add(m.group(1))
        self.decl_fns -= set(self.fns)
        # the data's places: in the order the IR defines it, each at its alignment; the zero-initialised (the Saturn
        # link's .bss) after the rest, from bss_start to the end, as an overlay's linker script brackets it
        self.places, off = {}, 0
        def zero(rest):
            tk = ir_data.Toks(rest)
            ir_data.parse_type(tk)
            return tk.peek() in ('zeroinitializer', 'null', '0', 'false')
        order = [d for d in self.data if not zero(d[2])] + [d for d in self.data if zero(d[2])]
        self.bss_start = None
        for name, k, rest in order:
            tk = ir_data.Toks(rest)
            ty = ir_data.parse_type(tk)
            size, al = self.layout.size_align(ty)
            am = re.search(r', align (\d+)', rest)
            al = max(al, int(am.group(1)) if am else 1)
            off = (off + al - 1) // al * al
            if self.bss_start is None and zero(rest): self.bss_start = off
            self.places[name] = (off, size)
            off += size
        self.data_size = (off + 3) & ~3
        if self.bss_start is None: self.bss_start = self.data_size


def data_size(lines):
    """the bytes of C-defined data the unit needs in the PC data region (m3/build.py places the blocks)"""
    return Module(lines).data_size


def rewrite(lines, module, stats, syms=None, data_base=None, pcfn_base=None, bss_syms=(), layout=None, pcfn_end=None, dsyms_out=None):
    """LAYOUT (--layout, P6: a unit of a built image, m3/tools/image_units.py): where the image has the unit's code.
    remap {ORIG address: the image's address} (a relinked file: its functions laid out afresh), pins [ORIG addresses
    the image keeps callable too: a function or a jump there], fn_at {name: address} (an overlay linked normally: its
    functions with no ORIG()), data_at {name: address} (its data the C defines, held by the file at those addresses).
    The dispatch table and every value naming a function then follow the image; the entry probes keep the ORIG
    address (the tools' traces, --stop and the seed points name functions by it)"""
    syms = dict(syms or {})
    lay = layout or {}
    remap = {int(k): int(v) for k, v in (lay.get('remap') or {}).items()}
    pins = {int(p) for p in lay.get('pins') or ()}
    fn_at = {k: int(v) for k, v in (lay.get('fn_at') or {}).items()}
    data_link = {k: int(v) for k, v in (lay.get('data_at') or {}).items()}
    syms.update(data_link)
    mod = Module(lines, set(data_link))
    for nm, a in list(mod.fns.items()):
        if a is not None: mod.fns[nm] = remap.get(a, a)
        elif nm in fn_at: mod.fns[nm] = fn_at[nm]
    if remap: stats['layout_moved'] += sum(1 for a in remap if remap[a] != a)
    if lay.get('funcs') is not None:            # the image's own list of the unit's functions: the C must have the same
        have = {int(SECTION.search(ln).group(1), 16) for ln in lines if DEFINE.match(ln) and SECTION.search(ln)}
        want = {int(x) for x in lay['funcs']}
        stats['layout_c_not_in_image'] += len(have - want)
        stats['layout_image_not_in_c'] += len(want - have)
        if have != want:
            sys.stderr.write(f'LAYOUT {module}: C functions the image lacks: '
                             f'{" ".join(f"{x:08X}" for x in sorted(have - want)[:8])}; image functions the C lacks: '
                             f'{" ".join(f"{x:08X}" for x in sorted(want - have)[:8])}\n')
    if mod.data and data_base is None: raise SystemExit(f'{module}: C-defined data ({len(mod.data)} items) and no --data-base')
    if dsyms_out:                       # (SG5) where each C-defined variable is in the PC data region, for the platform
        json.dump({nm: (data_base or 0) + off for nm, (off, _) in mod.places.items()}, open(dsyms_out, 'w', encoding='utf-8'))
    if bss_syms:                        # an overlay's linker-script bounds of its zero-initialised data
        start, end = bss_syms
        syms[start] = (data_base or 0) + mod.bss_start
        syms[end] = (data_base or 0) + mod.data_size
    pcfn, pcfn_next = {}, [pcfn_base]
    # (P6, the scenario layer as a unit of the generic program) pcfn_at {name: PC address}: functions with no ORIG()
    # that other units call by a fixed PC address (the build's banks_map.h): always in the unit's PC function table
    for nm, a in (lay.get('pcfn_at') or {}).items():
        if nm not in mod.fns: raise SystemExit(f'{module}: pcfn_at names {nm}, which the unit does not define')
        if mod.fns[nm] is not None: raise SystemExit(f'{module}: pcfn_at names {nm}, which has an ORIG() address')
        pcfn[nm] = int(a)
    data_at = {nm: a for nm, _, _, a, _ in mod.data_at}
    host_vars = {n for n in mod.ext if HOST_VAR.match(n)}

    def addr_of(name):
        """a symbol's Saturn address (raises for one the unit can't give)"""
        if name in mod.fns:
            a = mod.fns[name]
            if a is not None: return a
            if name not in pcfn:
                if pcfn_next[0] is None: raise SystemExit(f'{module}: {name} (no ORIG) is used as an address and no --pcfn-base')
                if pcfn_end is not None and pcfn_next[0] + 4 > pcfn_end:
                    raise SystemExit(f'{module}: more PC function addresses than the unit window holds ({(pcfn_end - pcfn_base) // 4} '
                                     f'from 0x{pcfn_base:08X}): {name} would pass 0x{pcfn_end:08X} into the next window (build.py PCFN_STEP)')
                pcfn[name] = pcfn_next[0]; pcfn_next[0] += 4
            return pcfn[name]
        if name in mod.places: return data_base + mod.places[name][0]
        if name in data_at: return data_at[name]
        if name in syms: return syms[name]
        raise SystemExit(f'{module}: no address for {name} (not defined here, not in the symbol table)')

    # every declared symbol must be resolvable: a platform name, or the symbol table's
    for n in sorted(mod.decl_fns):
        if not PLATFORM_FN.match(n) and n not in syms:
            raise SystemExit(f'{module}: no address for the function {n} (declared, not defined here, not in the symbol table)')
    for n in sorted(mod.ext):
        if n not in host_vars and n not in syms:
            raise SystemExit(f'{module}: no address for the variable {n} (declared, not defined here, not in the symbol table)')
    # declared functions called by their address (and declared variables called as functions: a LIBSYM'd address cast)
    call_subst = {n for n in mod.decl_fns | mod.ext if n in syms}
    value_names = set(mod.fns) | set(mod.places) | set(data_at) | call_subst | {n for n in mod.ext if n in syms}

    def subst(s):
        """symbols as values: their Saturn addresses; calls of declared functions: by address"""
        def val(m):
            n = m.group(1)
            if n not in value_names: return m.group(0)
            stats['symbol_refs'] += 1
            return f'inttoptr (i32 {addr_of(n)} to ptr)'
        s = VALUE_REF.sub(val, s)

        def callee(m):
            n = m.group(2)
            if n not in call_subst: return m.group(0)
            stats['calls_by_symbol'] += 1
            return f'{m.group(1)}inttoptr (i32 {syms[n]} to ptr)('
        return CALLEE.sub(callee, s)

    out, i, n = [], 0, len(lines)
    table, uid, gated = [], 0, []
    data_lines = {k for _, k, _ in mod.data} | {k for _, k, _, _, _ in mod.data_at} | mod.linked_lines
    while i < n:
        ln = lines[i]
        if ln.startswith('target datalayout'):
            out.append(f'target datalayout = "{DL}"'); i += 1; continue
        if ln.startswith('target triple'):
            out.append(f'target triple = "{TRIPLE}"'); i += 1; continue
        if ln.startswith('attributes #'):
            out.append(re.sub(r' "(target-cpu|target-features|tune-cpu)"="[^"]*"', '', ln)); i += 1; continue
        if re.match(r'^%[\w.$-]+ = type ', ln):           # structure types: pointer fields are 32-bit game pointers
            # (a 64-bit or floating field: the i686 front end aligns it to 8, SH-2 GCC to 4; counted, none so far)
            if re.search(r'\b(i64|double)\b', ln.split(' = type ', 1)[1]): stats['struct_64bit_fields'] += 1
            out.append(ren(ln)); i += 1; continue
        if ln.startswith('declare '):
            out.append(ln if '@llvm.' in ln else ren(ln)); i += 1; continue
        if i in data_lines:                                # C-defined data: in the PC data region (below)
            i += 1; continue
        um = re.match(r'^(@llvm\.(?:compiler\.)?used = appending global )\[\d+ x ptr\] \[(.*)\](, section "llvm\.metadata")?$', ln)
        if um:                                             # data moved out of the module leaves the used list
            keep = [e for e in split_args(um.group(2)) if e.split('@')[-1] not in mod.places and e.split('@')[-1] not in data_at
                    and e.split('@')[-1] not in data_link]
            if keep: out.append(f'{um.group(1)}[{len(keep)} x ptr] [{", ".join(keep)}]{um.group(3) or ""}')
            i += 1; continue
        if GLOBAL_EXT.match(ln):                           # an extern: the platform's (kept) or at its address (gone)
            if GLOBAL_EXT.match(ln).group(1) in host_vars: out.append(ln)
            i += 1; continue
        m = DEFINE.match(ln)
        if not m:
            out.append(ln); i += 1; continue
        name = m.group(2)
        j = i + 1
        while lines[j] != '}': j += 1
        body = lines[i + 1:j]
        sec = SECTION.search(ln)
        internal = ' internal ' in ' ' + m.group(1)
        if sec and sec.group(2):                          # (P8) gated: used only while its switches' condition holds
            a0 = int(sec.group(1), 16)
            gated.append((remap.get(a0, a0), name, int(sec.group(2)), internal))
        elif sec:
            a0 = int(sec.group(1), 16)
            table.append((remap.get(a0, a0), name, internal))
            if a0 in pins and remap.get(a0, a0) != a0: table.append((a0, name, internal))
        elif name in fn_at:
            table.append((fn_at[name], name, internal))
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
        local = (allocas - escaped) | {'@' + h for h in host_vars}
        host = set(local)
        for b in body:
            r = RET_ADDR.match(b)
            if r: host.add(r.group(1))
        stats['locals_kept'] += len(allocas - escaped); stats['locals_pc_stack'] += len(escaped)
        uses_cfa = any(DWARF_CFA.match(b) for b in body)
        # the ORIG() address is in the dispatch table; the code itself goes to .text (lldb doesn't place breakpoints
        # in lld's merged .orig section). Every definition is internal: units sharing names link into one program
        head = SECTION.sub('', ren(ln)).replace('  ', ' ')
        head = re.sub(r'^define (?:(?:dso_local|internal|private|external|hidden|protected|default|linkonce_odr|weak_odr|'
                      r'weak|linkonce|common|available_externally)\s+)*', 'define internal ', head)
        nb = [head]
        seen_labels = set()
        if sec and not internal:
            nb.append(f'  call void @pc_enter(i32 {int(sec.group(1), 16)})')
            stats['probes'] += 1
        if escaped or uses_cfa:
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
            if (escaped or uses_cfa) and b.lstrip().startswith('ret '):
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
            # the frame builtins (on the PC stack) and the memory intrinsics (the platform's, on Saturn addresses)
            fm = STACKADDR.match(b)
            if fm:
                uid += 1
                nb += [f'{fm.group(1)}%pc.sa.{uid} = load i32, ptr @pc_ssp, align 4',
                       f'{fm.group(1)}{fm.group(2)} = inttoptr i32 %pc.sa.{uid} to {G}{fm.group(3)}']
                stats['stack_address'] += 1; continue
            fm = DWARF_CFA.match(b)
            if fm:
                nb.append(f'{fm.group(1)}{fm.group(2)} = inttoptr i32 %pc.fp to {G}{fm.group(3)}')
                stats['dwarf_cfa'] += 1; continue
            b = subst(b)
            mm = MEMCALL.match(b)
            if mm:
                ind, kind, args, tail = mm.groups()
                av = split_args(args)
                d = PTR_ATTRS.sub('', av[0])
                if d in host: raise SystemExit(f'{module}: {kind} on a host pointer in {name}: {b.strip()}')
                if kind == 'memset':
                    nb.append(f'{ind}call void @pc_memset({G} {ren(d)}, {av[1]}, {av[2]}){tail}')
                else:
                    s_ = PTR_ATTRS.sub('', av[1])
                    if s_ in host: raise SystemExit(f'{module}: {kind} from a host pointer in {name}: {b.strip()}')
                    nb.append(f'{ind}call void @pc_{kind}({G} {ren(d)}, {G} {ren(s_)}, {av[2]}){tail}')
                stats[kind] += 1; continue
            lm = LOAD.match(b)
            if lm:
                ind, res, vol, t, rest = lm.groups()
                e = operand(rest, 0)
                p = rest[:e]
                if p in local:
                    stats['native_' + t] += 1; nb.append(host_back(ren(b), host)); continue
                if p.startswith('getelementptr') and any(re.search(r'ptr @' + re.escape(h) + r'[,)]', p) for h in host_vars):
                    # a constant offset into a platform array (sf3_trv[k]): a native load
                    stats['native_' + t] += 1
                    nb.append(host_back(ren(b), host).replace('ptr addrspace(271) getelementptr', 'ptr getelementptr', 1)); continue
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
                em = ASM_EMPTY.match(b)
                if em:
                    nb += empty_asm(em, module, name, stats, host); continue
                c = ASM_GET.sub('call i32 @pc_sr_get()', b)
                c = ASM_SET.sub(lambda x: f'call void @pc_sr_set(i32 {x.group(1)})', c)
                c = ASM_WRAP.sub(lambda x: f'call void @{x.group(1)}()', c)
                if ASM_ANY.search(c):
                    raise SystemExit(f'{module}: inline assembly the rewrite does not know, in {name}: {b.strip()[:200]}')
                stats['asm'] += 1; nb.append(host_back(ren(c), host)); continue
            c = host_back(ren(b), host)
            cm = re.match(r'^(\s*(?:%[\w.$-]+ = )?(?:tail |musttail |notail )?call )(.*)$', c)
            if cm:
                head_, rest = cm.groups()
                mm = re.match(r'((?:[\w]+ )*?(?:void|i1|i8|i16|i32|i64|ptr addrspace\(271\)|ptr|float|double|\{[^}]*\})'
                              r'(?: (?:signext|zeroext|noundef|nonnull|noalias|align \d+))* )'
                              r'(%[\w.$-]+|inttoptr \(.*?to ptr addrspace\(271\)\))\(', rest)
                if mm and mm.group(2) not in host:
                    uid += 1
                    v = f'%pcf.{uid}'
                    nb.append(f'  {v} = call ptr @pc_fn({G} {mm.group(2)}){dbg}')
                    nb.append(head_ + mm.group(1) + v + rest[mm.end(2):])
                    stats['indirect_calls'] += 1
                    continue
            nb.append(c)
        nb.append('}')
        # nothing may still touch memory through a game pointer directly (it would read the host's low 4 GB)
        for b in nb:
            s = b.strip()
            if left_on_game_pointer(s):
                raise SystemExit(f'{module}: a memory access left on a game pointer, in {name}: {s[:200]}')
            if re.search(r'@llvm\.mem(cpy|move|set)', s):
                raise SystemExit(f'{module}: a memory intrinsic on game memory, in {name}: {s[:200]}')
        out += nb
        i = j + 1
    best = {}
    for a, nm, internal in table:
        if a not in best or (best[a][1] and not internal): best[a] = (nm, internal)
    mod_ = module.lower()
    ent = ', '.join(f'{{ i32, ptr }} {{ i32 {a}, ptr @{nm} }}' for a, (nm, _) in sorted(best.items()))
    out += ['', f'@pc_disp_{mod_} = dso_local constant [{len(best)} x {{ i32, ptr }}] [{ent}]',
            f'@pc_disp_{mod_}_n = dso_local constant i32 {len(best)}']
    stats['dispatch_entries'] = len(best)
    # (P8) gated ORIG() functions: {address, function, gate} (dispatch.cpp: before the unit's own entry at that address).
    # As for the table above, a static function never takes an address from one that isn't (a helper placed in another
    # function's slot names that slot's address: 1ST's Unbroken Music helpers in s1st_sound_pump's): it gets no entry
    gated = [(a, nm, gt) for a, nm, gt, internal in gated if not (internal and a in best and not best[a][1])]
    ent = ', '.join(f'{{ i32, ptr, i32 }} {{ i32 {a}, ptr @{nm}, i32 {gt} }}' for a, nm, gt in sorted(gated))
    out += [f'@pc_gate_{mod_} = dso_local constant [{len(gated)} x {{ i32, ptr, i32 }}] ' + (f'[{ent}]' if gated else 'zeroinitializer'),
            f'@pc_gate_{mod_}_n = dso_local constant i32 {len(gated)}']
    stats['gated_functions'] = len(gated)
    # the C-defined data: big-endian bytes, every pointer a Saturn address (addr_of may add PC functions, so first)
    blob = bytearray(mod.data_size)
    for nm, k, rest in mod.data:
        try:
            _, b = ir_data.data_bytes(mod.layout, rest, addr_of)
        except ValueError as e:
            raise SystemExit(f'{module}: the initialiser of @{nm}: {e}')
        off, size = mod.places[nm]
        blob[off:off + len(b)] = b[:size]
    stats['data_items'] = len(mod.data); stats['data_bytes'] = mod.data_size
    if blob:
        txt = ''.join(chr(x) if 32 <= x < 127 and x not in (34, 92) else '\\%02X' % x for x in blob)
        out += [f'@pc_data_{mod_} = dso_local constant [{len(blob)} x i8] c"{txt}", align 16']
    else:
        out += [f'@pc_data_{mod_} = dso_local constant [1 x i8] zeroinitializer, align 16']
    out += [f'@pc_data_{mod_}_n = dso_local constant i32 {len(blob)}',
            f'@pc_data_{mod_}_at = dso_local constant i32 {data_base if blob else 0}']
    ent = ', '.join(f'{{ i32, ptr }} {{ i32 {a}, ptr @{nm} }}' for nm, a in sorted(pcfn.items(), key=lambda x: x[1]))
    out += [f'@pc_pcfn_{mod_} = dso_local constant [{len(pcfn)} x {{ i32, ptr }}] ' + (f'[{ent}]' if pcfn else 'zeroinitializer'),
            f'@pc_pcfn_{mod_}_n = dso_local constant i32 {len(pcfn)}']
    stats['pc_functions'] = len(pcfn)
    # DATA_AT() bytes: written over the module's own at their address when its file is loaded (the Saturn build writes
    # them into the file); the symbol is that address
    ents = []
    for k, (nm, _, rest, a, gt) in enumerate(mod.data_at):
        try:
            _, b = ir_data.data_bytes(mod.layout, rest, addr_of)
        except ValueError as e:
            raise SystemExit(f'{module}: the initialiser of @{nm}: {e}')
        txt = ''.join(chr(x) if 32 <= x < 127 and x not in (34, 92) else '\\%02X' % x for x in b)
        out.append(f'@pc_patch_{mod_}.{k} = private constant [{len(b)} x i8] c"{txt}"')
        ents.append(f'{{ i32, i32, ptr, i32 }} {{ i32 {a}, i32 {len(b)}, ptr @pc_patch_{mod_}.{k}, i32 {gt} }}')
        if gt: stats['data_at_gated'] += 1
    out += [f'@pc_patch_{mod_} = dso_local constant [{len(ents)} x {{ i32, i32, ptr, i32 }}] '
            + (f'[{", ".join(ents)}]' if ents else 'zeroinitializer'), f'@pc_patch_{mod_}_n = dso_local constant i32 {len(ents)}']
    stats['data_at'] = len(ents)
    have = {d.group(1) for d in map(re.compile(r'^declare [^@]*@([\w.$-]+)\(').match, out) if d}
    return out + [h for h in helpers() if not (h.startswith('declare ') and re.search(r'@([\w.$-]+)\(', h).group(1) in have)]


def left_on_game_pointer(s):
    """a load, store or atomic whose ADDRESS is still a game pointer (the value may be one: a native slot holding a game
    pointer is fine)"""
    m = re.match(r'^%[\w.$-]+ = load (?:volatile )?(?:ptr addrspace\(271\)|[^,]+), (.*)$', s)
    if m: return m.group(1).startswith(G)
    m = re.match(r'^store (?:volatile )?(?:ptr addrspace\(271\)|\S+) (.*)$', s)
    if m:
        rest = m.group(1)
        return rest[operand(rest, 0):].startswith(', ' + G)
    if re.match(r'^(%[\w.$-]+ = )?(atomicrmw|cmpxchg|va_arg)\b', s): return 'addrspace(271)' in s.split('!', 1)[0]
    return False


def empty_asm(em, module, name, stats, host):
    """an empty asm statement: a barrier (nothing; a compiler fence with a memory clobber) or values passed through
    (each output its tied input)"""
    ind, res, rty, cons, args, tail = em.groups()
    cs = [c for c in cons.split(',')]
    outs = [c for c in cs if c.startswith('=')]
    ins = [c for c in cs if not c.startswith('=') and not c.startswith('~')]
    vals = split_args(args)
    if not outs:
        stats['asm_barrier'] += 1
        return [f'{ind}fence syncscope("singlethread") seq_cst'] if '~{memory}' in cons else []
    tied = {}
    for k, c in enumerate(ins):
        if c.isdigit(): tied[int(c)] = vals[k]
    if any(o not in ('=r', '=&r') for o in outs) or set(tied) != set(range(len(outs))):
        raise SystemExit(f'{module}: an empty asm with outputs not tied to inputs, in {name}: {cons}')
    stats['asm_pass_through'] += 1
    if len(outs) == 1:
        t, v = tied[0].rsplit(' ', 1)
        return [host_back(ren(f'{ind}{res} = select i1 true, {t} {v}, {t} {v}'), host)]
    lines, cur = [], 'undef'
    for k in range(len(outs)):
        t, v = tied[k].rsplit(' ', 1)
        nm = res if k == len(outs) - 1 else f'%pc.asm.{res[1:].replace(".", "_")}.{k}'
        lines.append(host_back(ren(f'{ind}{nm} = insertvalue {rty} {cur}, {t} {v}, {k}'), host))
        cur = nm
    return lines


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('inp'); ap.add_argument('out'); ap.add_argument('--module', required=True)
    ap.add_argument('--syms', help='the unit\'s symbol-address table (JSON {name: address})')
    ap.add_argument('--data-base', type=lambda x: int(x, 0))
    ap.add_argument('--pcfn-base', type=lambda x: int(x, 0))
    ap.add_argument('--pcfn-end', type=lambda x: int(x, 0), help='the end of the unit PC function window (an error past it)')
    ap.add_argument('--bss-syms', help='START,END: the names an overlay\'s linker script gives its .bss bounds')
    ap.add_argument('--layout', help='a built image\'s layout of the unit (JSON: remap, pins, fn_at, data_at; rewrite()), '
                    'or the generic program\'s fixed PC addresses of a unit\'s functions (pcfn_at: the scenario layer)')
    ap.add_argument('--dsyms', help='writes {name: address} of the unit C-defined variables (JSON)')
    ap.add_argument('--stats', action='store_true')
    a = ap.parse_args()
    lines = open(a.inp, encoding='utf-8').read().split('\n')
    syms = {k: int(v) for k, v in json.load(open(a.syms, encoding='utf-8')).items()} if a.syms else {}
    stats = collections.Counter()
    lay = json.load(open(a.layout, encoding='utf-8')) if a.layout else None
    out = rewrite(lines, a.module, stats, syms, a.data_base, a.pcfn_base, a.bss_syms.split(',') if a.bss_syms else (), lay, pcfn_end=a.pcfn_end, dsyms_out=a.dsyms)
    open(a.out, 'w', encoding='utf-8', newline='\n').write('\n'.join(out) + '\n')
    if a.stats:
        print(a.module + ': ' + ', '.join(f'{k} {v}' for k, v in sorted(stats.items())))


if __name__ == '__main__':
    main()
