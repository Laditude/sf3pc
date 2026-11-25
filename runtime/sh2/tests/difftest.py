"""Differential test of runtime/sh2 (the C++ SH-2 interpreter) against SF3Sync's tools/sh2emu.py.

    python -I runtime/sh2/tests/difftest.py [--quick] [--families LIST] [--jobs N] [--seed S] [--exe PATH] [--cache-writes]

Families (default: all):
  table    each of the 65536 opcodes decodes to sh2emu.py's handler (by name), illegal ones alike
  single   one instruction per case for every kind (a random slot after a delayed branch), random registers, SR and
           memory; whatever the instruction leads to runs on until a stop
  stream   random legal instruction streams in random memory
  arith    streams of the flag, shift, multiply and divide instructions only
  idioms   DIV0U/DIV0S + 32 x (ROTCL; DIV1), runs of MAC.L / MAC.W with S random
  real     the game's functions (FUNC lists of 1ST and the resident modules, Work/S3/*.setup) called on S3 states' RAM
  slave    SGL's slave dispatcher (0x060157E4) on each state's command stream, to its idle loop (0x06015824)

Each case runs on sh2emu.py (in-process, unchanged) and on sh2_runner (runtime/sh2/build.py), the latter with
cache purge and address-array writes no-ops on both sides by default (sh2emu.py's PURGE_WRITES_RAM False; its hook still
sees them, the compared log leaves them out as the C++ never passes them to its Bus); --cache-writes sets PURGE_WRITES_RAM
and the runner's Memory::set_sh2emu_cache_writes together (folded onto memory). Compared: the stop, R0-R15,
PC, PR, SR, GBR, VBR, MACH, MACL, the step count, every memory access in order (size, address, value; instruction
fetches excluded, as the C++ decodes an instruction once), sh2emu.py's sparse memory, and call()'s result. The runner
also checks a second run with the memory in a table (the platform's fast path) against its first. Game data is read
locally from Work; nothing from it is written to the repository.
"""
import os, sys, re, glob, json, time, struct, random, argparse, subprocess
from array import array
from multiprocessing import Pool

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.normpath(os.path.join(HERE, '..', '..', '..'))
PROJECT = os.path.normpath(os.path.join(REPO, '..'))
SF3SYNC = os.path.normpath(os.environ.get('SF3SYNC_ROOT', os.path.join(PROJECT, 'SF3Sync', 'sf3sync')))
WORK = os.path.normpath(os.environ.get('SF3_WORK', os.path.join(PROJECT, 'Work')))
S3 = os.path.join(WORK, 'S3')
STATES = os.path.join(WORK, 'states', 's3jp')
OUT = os.path.join(WORK, 'sf3pc', 'sh2_difftest')
sys.path.insert(0, os.path.join(SF3SYNC, 'tools'))
import sh2emu                                     # noqa: E402  (read only; the semantics under test)

M32 = 0xFFFFFFFF
MAGIC = sh2emu.MAGIC_RET
MB = 0x100000
HI, LO = 0x06000000, 0x00200000
DISPATCH, DISPATCH_IDLE = 0x060157E4, 0x06015824
STOPS = {1: 'returned', 2: 'budget', 3: 'sleep', 4: 'illegal', 5: 'halted', -1: 'other'}
REGN = [f'r{i}' for i in range(16)] + ['pc', 'pr', 'sr', 'gbr', 'vbr', 'mach', 'macl']
DELAYED = {'rts', 'rte', 'bsrf', 'braf', 'jsr', 'jmp', 'bts', 'bfs', 'bra', 'bsr'}
ARITH = ['addc', 'subc', 'negc', 'addv', 'subv', 'add', 'sub', 'neg', 'div0s', 'div0u', 'div1', 'rotcl', 'rotcr',
         'rotl', 'rotr', 'shll', 'shlr', 'shal', 'shar', 'shll2', 'shlr2', 'shll8', 'shlr8', 'shll16', 'shlr16', 'dmuls',
         'dmulu', 'mull', 'muls', 'mulu', 'macl_', 'macw', 'clrmac', 'sts_mach', 'sts_macl', 'lds_mach', 'lds_macl',
         'movt', 'sett', 'clrt', 'cmpeq', 'cmphs', 'cmpge', 'cmphi', 'cmpgt', 'cmppz', 'cmppl', 'cmpstr', 'tst', 'xtrct',
         'swapb', 'swapw', 'extsb', 'extsw', 'extub', 'extuw', 'dt', 'addi', 'movi', 'mov', 'and_', 'or_', 'xor_', 'not_',
         'tsti', 'andi', 'ori', 'xori', 'cmpeqi', 'stc_sr', 'ldc_sr']
SPECIAL = [0, 1, 2, 3, 4, 0x7F, 0x80, 0xFF, 0x7FFF, 0x8000, 0xFFFF, 0x10000, 0x00010001, 0x7FFFFFFF, 0x80000000,
           0xFFFFFFFF, 0xFFFFFFFE, 0xFFFF8000, 0x0FFFFFF0]


class StopAt(sh2emu.StopEmu):
    pass


class BigDMA(Exception):
    pass


DMA_LIMIT = 0x10000          # as runner.cpp: a larger DMAC transfer (random code can ask for 16M units) skips the case


class Ref(sh2emu.SH2):
    """sh2emu.py's SH2 as it is, observed: every data access logged (fetches left out), stops inside slots noted."""

    def __init__(self):
        super().__init__()
        self.log = array('I')
        self.fetching = False
        self.slot_stop = False
        self.purge_now = False
        self.read_hook = self._rh
        self.write_hook = self._wh

    def _rh(self, a, n, v):
        if not self.fetching: self.log.extend((n, a, v))

    def _wh(self, a, n, v):
        if not self.purge_now: self.log.extend((0x100 | n, a, v))

    def wr(self, a, n, v):
        # sh2emu.py's hook still sees a purge / address-array write (it changes no memory unless PURGE_WRITES_RAM); the
        # C++ interpreter never passes it to its Bus, so the reference leaves it out of the compared log as well
        self.purge_now = 0x40000000 <= (a & 0xFFFFFFFF) < 0x80000000 and not self.PURGE_WRITES_RAM
        try: super().wr(a, n, v)
        finally: self.purge_now = False

    def rw(self, a):
        if sys._getframe(1).f_code.co_name == 'step':          # an instruction fetch outside a region
            self.fetching = True
            try: return self.rd(a, 2)
            finally: self.fetching = False
        return self.rd(a, 2)

    def _onchip(self, a):
        if 0xFFFFFF80 <= a < 0xFFFFFFB4 and self._reg(0xFFFFFFB0) & 1:
            for ch in (0xFFFFFF80, 0xFFFFFF90):
                if self._reg(ch + 12) & 3 == 1 and ((self._reg(ch + 8) & 0xFFFFFF) or 0x1000000) > DMA_LIMIT:
                    raise BigDMA()
        sh2emu.SH2._onchip(self, a)

    def _delay(self, target):
        try: sh2emu.SH2._delay(self, target)
        except sh2emu.StopEmu:
            self.slot_stop = True
            raise


def _stop_stub(cpu):
    raise StopAt('stop_pc')


# ---- per process ----
G = {}


def CW():
    return ['--cache-writes'] if os.environ.get('SH2_DIFFTEST_CACHE_WRITES') else []


def init():
    if G: return
    ref = Ref()
    ref.PURGE_WRITES_RAM = bool(os.environ.get('SH2_DIFFTEST_CACHE_WRITES'))   # set by --cache-writes (workers inherit it)
    by_kind = {}
    names = []
    for op in range(65536):
        h = ref._decode[op]
        names.append(h.__name__ if h else '')
        if h: by_kind.setdefault(h.__name__, []).append(op)
    kinds = sorted(by_kind)
    G.update(ref=ref, names=names, by_kind=by_kind, kinds=kinds, states={})
    for key, ks in (('all', [k for k in kinds if k != 'sleep']), ('arith', ARITH)):
        ops, cum, t = [], [], 0.0
        for k in ks:
            w = 1.0 / len(by_kind[k])
            for op in by_kind[k]:
                t += w; ops.append(op); cum.append(t)
        G[key] = (ops, cum)


class Case:
    __slots__ = ('flags', 'regs', 'max_steps', 'stop_pc', 'call', 'regions', 'sparse', 'tag')

    def __init__(self, regs, regions, max_steps, tag, stop_pc=MAGIC, call=None, sparse=()):
        self.flags = 1 if call else 0
        self.regs = [v & M32 for v in regs]
        self.max_steps = max_steps; self.stop_pc = stop_pc; self.call = call
        self.regions = regions; self.sparse = list(sparse); self.tag = tag


def encode(cases, blobs):
    out = bytearray(struct.pack('<4I', 0x43324853, 1, len(blobs), len(cases)))
    for b in blobs:
        out += struct.pack('<I', len(b)); out += b; out += b'\0' * (-len(b) % 4)
    for c in cases:
        out += struct.pack('<I23IQI', c.flags, *c.regs, c.max_steps, c.stop_pc)
        addr, args, sp, stack = c.call or (0, (), None, ())
        out += struct.pack('<6I2II', addr, len(args), *(list(args) + [0] * (4 - len(args))),
                           sp is not None, sp or 0, len(stack))
        out += struct.pack(f'<{len(stack)}I', *stack)
        out += struct.pack('<I', len(c.regions))
        for base, size, fills in c.regions:
            out += struct.pack('<3I', base, size, len(fills))
            for f in fills: out += struct.pack('<4I', *f)
        out += struct.pack('<I', len(c.sparse))
        for a, v in c.sparse: out += struct.pack('<3I', a & M32, a >> 32, v)
    return out


def decode(path):
    arr = array('I')
    with open(path, 'rb') as f: arr.frombytes(f.read())
    if arr[0] != 0x52324853: raise SystemExit('not a result file')
    i = 2
    for _ in range(arr[1]):                                   # one case at a time (logs stay packed: 3 words each)
        stop, ret = arr[i], arr[i + 1]; i += 2
        regs = arr[i:i + 23].tolist(); i += 23
        steps = arr[i] | arr[i + 1] << 32; i += 2
        n = arr[i]; i += 1
        log = arr[i:i + 3 * n]; i += 3 * n
        n = arr[i]; i += 1
        S = arr[i:i + 3 * n]; sparse = [(lo | hi << 32, v) for lo, hi, v in zip(S[0::3], S[1::3], S[2::3])]; i += 3 * n
        yield (stop, ret, regs, steps, log, sparse, arr[i]); i += 1


def ref_run(c, blobs, more=0):
    ref = G['ref']
    ref.regions = []
    for base, size, fills in c.regions:
        r = sh2emu.Region(base, size)
        for off, bid, boff, ln in fills: r.b[off:off + ln] = blobs[bid][boff:boff + ln]
        ref.regions.append(r)
    ref.sparse = dict(c.sparse); ref.unmapped = {}; ref.log = array('I'); ref.steps = 0
    ref.max_steps = c.max_steps + more; ref.slot_stop = False; ref._dly = False
    ref.r[:] = c.regs[:16]
    ref.pc, ref.pr, ref.sr, ref.gbr, ref.vbr, ref.mach, ref.macl = c.regs[16:]
    ref.stubs = {} if c.stop_pc == MAGIC else {c.stop_pc: _stop_stub}
    ret = 0
    try:
        if c.call:
            addr, args, sp, stack = c.call
            ret = ref.call(addr, *args, sp=sp, stack_args=tuple(stack))
        else:
            ref.run()
        stop = 1
    except StopAt:
        stop = 1
    except sh2emu.StopEmu as e:
        m = str(e)
        stop = 3 if m == 'sleep' else 2 if m.startswith('step limit') else 4 if m.startswith('illegal') else -1
    except (IndexError, RecursionError) as e:               # sh2emu.py itself fails (e.g. an odd PC at a region's end)
        return ('error', type(e).__name__)
    except BigDMA:
        return ('error', 'DMA over the test limit')
    regs = [v & M32 for v in ref.r] + [ref.pc & M32, ref.pr, ref.sr, ref.gbr, ref.vbr, ref.mach, ref.macl]
    return (stop, ret & M32, regs, ref.steps, ref.log, sorted(ref.sparse.items()), ref.slot_stop)


def compare(c, exp, got):
    """None when equal, 'skip:...' when not comparable, else a description of the first differences."""
    if exp[0] == 'error': return 'skip:sh2emu ' + exp[1]
    stop, ret, regs, steps, log, sparse, slot_stop = exp
    gstop, gret, gregs, gsteps, glog, gsparse, tab = got
    if tab & 4: return 'skip:DMA over the test limit'
    if stop == 2:
        if slot_stop: return 'skip:budget between a branch and its slot'
        steps -= 1                                            # sh2emu.py counts the step it refuses
    p = []
    if gstop != stop: p.append(f'stop {STOPS.get(gstop, gstop)} (sh2emu {STOPS.get(stop, stop)})')
    if c.call and stop == 1 and gret != ret: p.append(f'return {gret:08X} (sh2emu {ret:08X})')
    if gregs != regs:
        p.append('regs ' + ', '.join(f'{REGN[i]} {gregs[i]:08X} (sh2emu {regs[i]:08X})'
                                     for i in range(23) if gregs[i] != regs[i]))
    if gsteps != steps: p.append(f'steps {gsteps} (sh2emu {steps})')
    if glog != log:
        n = min(len(log), len(glog)) // 3
        i = next((k for k in range(n) if log[3 * k:3 * k + 3] != glog[3 * k:3 * k + 3]), n)
        def f(L):
            if 3 * i >= len(L): return 'none'
            return f"{'W' if L[3 * i] & 0x100 else 'R'}{L[3 * i] & 0xFF} {L[3 * i + 1]:08X}={L[3 * i + 2]:X}"
        p.append(f'access {i} of {len(glog) // 3}/{len(log) // 3}: {f(glog)} (sh2emu {f(log)})')
    if gsparse != sparse: p.append(f'sparse memory ({len(gsparse)} bytes, sh2emu {len(sparse)})')
    if tab & 3 == 0: p.append('the memory-table run differs from the Bus run')
    return '; '.join(p) or None


# ---- case generators: (rng, n, extra) -> cases, blobs ----

def rand_reg(rng):
    k = rng.random()
    if k < 0.40: return HI + (rng.randrange(MB) & ~3)
    if k < 0.47: return HI + rng.randrange(MB)
    if k < 0.56: return LO + (rng.randrange(MB) & ~3)
    if k < 0.61: return 0x20000000 | HI + (rng.randrange(MB) & ~3)
    if k < 0.65:                                          # the cache's purge area and address array
        return rng.choice((0x40000000, 0x50000000, 0x60000000, 0x70000000)) | rng.choice((HI, LO)) + (rng.randrange(MB) & ~3)
    if k < 0.75: return rng.choice(SPECIAL)
    if k < 0.88: return rng.randrange(-64, 512) & M32
    return rng.getrandbits(32)


def rand_state(rng, pc):
    regs = [rand_reg(rng) for _ in range(16)]
    pr = MAGIC if rng.random() < 0.15 else rand_reg(rng)
    vbr = HI + (rng.randrange(MB) & ~3) if rng.random() < 0.8 else rand_reg(rng)
    mac = lambda: rng.choice(SPECIAL) if rng.random() < 0.3 else rng.getrandbits(32)
    return regs + [pc, pr, rng.getrandbits(10) & 0x3F3, rand_reg(rng), vbr, mac(), mac()]


def stream_blob(rng, key, n=MB // 2):
    ops, cum = G[key]
    return struct.pack(f'>{n}H', *rng.choices(ops, cum_weights=cum, k=n))


def base_blobs(rng, arith=False):
    blobs = [rng.randbytes(MB), stream_blob(rng, 'all'), rng.randbytes(MB)]
    if arith: blobs.append(stream_blob(rng, 'arith'))
    return blobs


def regions(hi_blob, lo_blob, patches=()):
    return [(HI, MB, [(0, hi_blob, 0, MB)] + [(a - HI, b, 0, n) for a, b, n in patches]), (LO, MB, [(0, lo_blob, 0, MB)])]


def gen_single(rng, n, start):
    blobs = base_blobs(rng)
    kinds, by_kind = G['kinds'], G['by_kind']
    cases = []
    for i in range(n):
        kind = kinds[(start + i) % len(kinds)]
        pc = HI + (rng.randrange(0x400, MB - 0x800) & ~1)
        ops = [rng.choice(by_kind[kind])]
        if kind in DELAYED:                                 # the slot: any kind; sometimes any opcode at all
            ops.append(rng.getrandbits(16) if rng.random() < 0.1 else rng.choice(by_kind[rng.choice(kinds)]))
        ops.append(0)                                       # falling through stops at an illegal opcode
        blobs.append(struct.pack(f'>{len(ops)}H', *ops))
        cases.append(Case(rand_state(rng, pc), regions(rng.randrange(2), 2, [(pc, len(blobs) - 1, 2 * len(ops))]),
                          2000, kind))
    return cases, blobs


def gen_stream(rng, n, extra, key=1):
    blobs = base_blobs(rng, arith=key == 3)
    cases = []
    for i in range(n):
        pc = HI + (rng.randrange(0x400, MB - 0x800) & ~1)
        cases.append(Case(rand_state(rng, pc), regions(key, 2), rng.choice((300, 3000, 20000)), 'stream'))
    return cases, blobs


def gen_arith(rng, n, extra):
    return gen_stream(rng, n, extra, key=3)


def gen_idioms(rng, n, extra):
    blobs = base_blobs(rng)
    cases = []
    for i in range(n):
        t = i % 4
        pc = HI + (rng.randrange(0x400, MB - 0x800) & ~1)
        st = rand_state(rng, pc)
        if t < 2:                                           # r0 / r1 (r2: the remainder, or the dividend's high word)
            ops = [0x0019 if t == 0 else 0x2217] + [0x4024, 0x3214] * 32 + [0x4024]
            st[0] = rng.choice((rng.getrandbits(32), rng.randrange(1 << 16), rng.choice(SPECIAL)))
            st[1] = rng.choice((rng.getrandbits(32), rng.randrange(1, 1 << 12), rng.choice(SPECIAL))) or 3
            st[2] = 0 if rng.random() < 0.5 else rng.choice((rng.getrandbits(32), rng.randrange(-8, 8) & M32))
            tag = ('div32u', 'div0s')[t]
        else:                                               # MAC.L / MAC.W runs on r4-r7 pointers
            for r in range(4, 8): st[r] = rng.choice((HI, LO)) + (rng.randrange(MB - 0x100) & ~(3 if t == 2 else 1))
            ops = [0x0028] if rng.random() < 0.5 else []
            for _ in range(rng.randrange(1, 17)):
                nn, mm = rng.randrange(4, 8), rng.randrange(4, 8)
                ops.append((0x000F if t == 2 else 0x400F) | nn << 8 | mm << 4)
            tag = ('macl', 'macw')[t - 2]
        ops.append(0)
        blobs.append(struct.pack(f'>{len(ops)}H', *ops))
        cases.append(Case(st, regions(0, 2, [(pc, len(blobs) - 1, 2 * len(ops))]), 1000, tag))
    return cases, blobs


def load_state(path):
    st = G['states']
    if path not in st:
        hi, lo, _ = sh2emu.wram_from_state(path)
        if len(st) > 2: st.clear()
        st[path] = (bytes(hi), bytes(lo))
    return st[path]


def resident_funcs(hi):
    """FUNC addresses of 1ST and of every module whose bytes are in this RAM (Work/S3/*.setup)."""
    funcs = []
    for setup in sorted(glob.glob(os.path.join(S3, '*.BIN.setup'))):
        lines = open(setup, encoding='utf-8', errors='replace').read().split('\n')
        m = re.match(r'BASE ([0-9A-Fa-f]+)', lines[0])
        if not m: continue
        base = int(m.group(1), 16)
        data = open(setup[:-6], 'rb').read()
        if not HI <= base < HI + MB or base - HI + len(data) > MB: continue
        ram = hi[base - HI:base - HI + len(data)]
        same = sum(1 for k in range(0, len(data), 64) if ram[k:k + 64] == data[k:k + 64])
        if same < 0.8 * (len(data) + 63) // 64: continue
        for ln in lines:
            m = re.match(r'FUNC ([0-9A-Fa-f]{8})', ln)
            if m: funcs.append((os.path.basename(setup)[:-10], int(m.group(1), 16)))
    return funcs


def be32(b, a): return int.from_bytes(b[a - HI:a - HI + 4], 'big')


def gen_real(rng, n, extra):
    path, part, parts = extra
    hi, lo = load_state(path)
    blobs = [hi, lo]
    funcs = resident_funcs(hi)[part::parts]
    sp = be32(hi, 0x06021480) - 0x200                     # below the master's stack top
    cases = []
    for mod, f in funcs:
        for k in range(n):
            args = []
            for _ in range(4):
                x = rng.random()
                args.append(0x060A0000 + (rng.randrange(0x50000) & ~3) if x < 0.45 else
                            rng.randrange(32) if x < 0.8 else rng.choice(SPECIAL))
            regs = [rng.randrange(256) for _ in range(16)] + [0, 0, 0xF0, 0x060FFC00, 0x06000000, 0, 0]
            cases.append(Case(regs, [(HI, MB, [(0, 0, 0, MB)]), (LO, MB, [(0, 1, 0, MB)])], 20000,
                              f'{mod} {f:08X}', call=(f, args, sp, ())))
    return cases, blobs


def gen_slave(rng, n, path):
    hi, lo = load_state(path)
    regs = [0] * 15 + [be32(hi, 0x06021484), DISPATCH, MAGIC, 0xF0, 0x060FFC00, 0x06000000, 0, 0]
    c = Case(regs, [(HI, MB, [(0, 0, 0, MB)]), (LO, MB, [(0, 1, 0, MB)])], 5_000_000,
             f'dispatcher {os.path.relpath(path, STATES)}', stop_pc=DISPATCH_IDLE)
    return [c], [hi, lo]


GEN = {'single': gen_single, 'stream': gen_stream, 'arith': gen_arith, 'idioms': gen_idioms, 'real': gen_real,
       'slave': gen_slave}


def work(item):
    fam, idx, n, seed, extra, exe = item
    init()
    rng = random.Random(seed)
    cases, blobs = GEN[fam](rng, n, extra)
    os.makedirs(OUT, exist_ok=True)
    cpath = os.path.join(OUT, f'{fam}_{idx}_{os.getpid()}.cases')
    rpath = cpath[:-6] + '.results'
    with open(cpath, 'wb') as f: f.write(encode(cases, blobs))
    t0 = time.perf_counter()
    r = subprocess.run([exe, *CW(), cpath, rpath], capture_output=True, text=True)
    cpp_wall = time.perf_counter() - t0
    if r.returncode: return {'fam': fam, 'idx': idx, 'error': f'runner failed: {r.stderr.strip()}'}
    got = decode(rpath)
    timing = dict((k, float(v)) for k, v in re.findall(r'(\w+)=([\d.]+)', r.stderr.split('timing', 1)[-1]))
    os.remove(cpath)
    res = {'fam': fam, 'idx': idx, 'cases': len(cases), 'ok': 0, 'skips': {}, 'fails': [], 'nfail': 0,
           'py_steps': 0, 'py_secs': 0.0, 'cpp_wall': cpp_wall, 'accesses': 0, **timing}
    for c, g in zip(cases, got):
        t0 = time.perf_counter()
        e = ref_run(c, blobs)
        if e[0] == 2 and e[6]:                               # sh2emu.py stopped between a branch and its slot, which
            e = ref_run(c, blobs, 1)                          # the C++ never does: one more step lets it run the slot
            res['slot_reruns'] = res.get('slot_reruns', 0) + 1
        res['py_secs'] += time.perf_counter() - t0
        if e[0] != 'error':
            res['py_steps'] += e[3]; res['accesses'] += len(e[4]) // 3
        d = compare(c, e, g)
        if d is None: res['ok'] += 1
        elif d.startswith('skip:'): res['skips'][d[5:]] = res['skips'].get(d[5:], 0) + 1
        else:
            res['nfail'] += 1
            if len(res['fails']) < 5:
                pc = c.call[0] if c.call else c.regs[16]
                res['fails'].append(f'{c.tag} at {pc:08X} (sr {c.regs[18]:03X}): {d}')
    os.remove(rpath)
    return res


def check_table(exe):
    init()
    path = os.path.join(OUT, 'kinds.txt')
    os.makedirs(OUT, exist_ok=True)
    subprocess.run([exe.replace('sh2_runner', 'sh2_runner'), '--table', path], check=True)
    cpp = open(path, encoding='utf-8').read().split('\n')[:65536]
    os.remove(path)
    bad = [op for op in range(65536) if cpp[op] != G['names'][op]]
    legal = sum(1 for x in G['names'] if x)
    return {'opcodes': 65536, 'legal': legal, 'kinds': len(G['kinds']), 'mismatches': len(bad),
            'first': [f'{op:04X}: {cpp[op] or "illegal"} (sh2emu {G["names"][op] or "illegal"})' for op in bad[:10]]}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--quick', action='store_true')
    ap.add_argument('--cache-writes', action='store_true', help='compat pair: SH2.PURGE_WRITES_RAM = True and the runner flag --cache-writes '
                    '(purge / address-array writes folded onto memory); default: no-ops on both')
    ap.add_argument('--families', default='table,single,stream,arith,idioms,real,slave')
    ap.add_argument('--jobs', type=int, default=max(1, (os.cpu_count() or 2) - 1))
    ap.add_argument('--seed', type=int, default=20261125)
    ap.add_argument('--exe', default=os.path.join(WORK, 'sf3pc', 'sh2_build', 'x86_64', 'sh2_runner.exe'))
    ap.add_argument('--states', type=int, help='S3 states for real/slave (default 2/3 quick, 12/40 full)')
    ap.add_argument('--json', default=os.path.join(OUT, 'last.json'))
    ap.add_argument('--bench', type=int, metavar='N', help='instead: time the slave dispatcher on N states (warm)')
    ap.add_argument('--bench-vram', action='store_true', help='--bench with VDP1/VDP2 VRAM as table memory')
    a = ap.parse_args()
    if a.cache_writes: os.environ['SH2_DIFFTEST_CACHE_WRITES'] = '1'
    fams = a.families.split(',')
    q = a.quick
    rng = random.Random(a.seed)
    states = sorted(p for p in glob.glob(os.path.join(STATES, '**', '*.state*'), recursive=True) if not p.endswith('.png'))
    rng.shuffle(states)
    items = []
    sizes = {'single': (142 * 30 if q else 142 * 400, 500), 'stream': (300 if q else 6000, 100),
             'arith': (200 if q else 3000, 100), 'idioms': (200 if q else 4000, 500)}
    for fam in ('single', 'stream', 'arith', 'idioms'):
        if fam not in fams: continue
        total, chunk = sizes[fam]
        for k, s in enumerate(range(0, total, chunk)):
            n = min(chunk, total - s)
            items.append((fam, k, n, rng.getrandbits(32), s, a.exe))
    for fam, default in (('real', 2 if q else 12), ('slave', 3 if q else 40)):
        if fam not in fams: continue
        for k, p in enumerate(states[:a.states or default]):
            if fam == 'slave': items.append((fam, k, 1, rng.getrandbits(32), p, a.exe))
            else:
                for part in range(8):
                    items.append((fam, k * 8 + part, 1 if q else 2, rng.getrandbits(32), (p, part, 8), a.exe))
    if a.bench:                                               # speed on real code: the slave dispatcher, warm
        init()
        cases, blobs = [], []
        for p in states[:a.bench]:
            cs, bs = gen_slave(None, 1, p)
            for c in cs:
                c.regions = [(b, s, [(o, k + len(blobs), bo, n) for o, k, bo, n in fl]) for b, s, fl in c.regions]
                if a.bench_vram:                              # VDP1 and VDP2 VRAM in the table, as on the platform
                    c.regions += [(0x05C00000, MB, []), (0x05E00000, MB, [])]
            cases += cs; blobs += bs
        os.makedirs(OUT, exist_ok=True)
        path = os.path.join(OUT, 'bench.cases')
        with open(path, 'wb') as f: f.write(encode(cases, blobs))
        r = subprocess.run([a.exe, path, path + '.r', '--bench', '21'], capture_output=True, text=True)
        os.remove(path)
        print(r.stdout.strip() or r.stderr)
        return r.returncode
    report = {'when': time.strftime('%Y-%m-%d %H:%M'), 'exe': a.exe, 'quick': q, 'seed': a.seed, 'families': {}}
    t0 = time.time()
    if 'table' in fams:
        report['table'] = t = check_table(a.exe)
        print(f"table: {t['opcodes']} opcodes, {t['legal']} legal in {t['kinds']} kinds, mismatches {t['mismatches']}")
        for x in t['first']: print('   ', x)
    items.sort(key=lambda it: it[0] not in ('slave', 'real'))   # the long ones first
    with Pool(a.jobs) as pool:
        for r in pool.imap_unordered(work, items):
            f = report['families'].setdefault(r['fam'], {'cases': 0, 'ok': 0, 'nfail': 0, 'skips': {}, 'fails': [],
                                                         'py_steps': 0, 'py_secs': 0.0, 'accesses': 0, 'errors': [],
                                                         'table_steps': 0, 'table_secs': 0.0, 'bus_steps': 0,
                                                         'bus_secs': 0.0})
            if 'error' in r:
                f['errors'].append(r['error']); print(r['fam'], r['idx'], r['error']); continue
            for k in ('cases', 'ok', 'nfail', 'py_steps', 'py_secs', 'accesses', 'table_steps', 'table_secs',
                      'bus_steps', 'bus_secs', 'slot_reruns'):
                f.setdefault(k, 0)
                f[k] += r.get(k, 0)
            for k, v in r['skips'].items(): f['skips'][k] = f['skips'].get(k, 0) + v
            f['fails'] += r['fails'][:5 - len(f['fails'])] if len(f['fails']) < 5 else []
            if r['nfail']:
                print(f"{r['fam']} {r['idx']}: {r['nfail']} differ")
                for x in r['fails'][:3]: print('   ', x)
    report['secs'] = round(time.time() - t0, 1)
    print()
    allok = not report.get('table', {}).get('mismatches')
    for fam, f in report['families'].items():
        sk = sum(f['skips'].values())
        rate = lambda s, t: f'{s / t / 1e6:.1f} M/s' if t else '-'
        print(f"{fam:7s} {f['cases']:7d} cases  {f['ok']:7d} equal  {f['nfail']:5d} differ  {sk:5d} skipped  "
              f"{f['py_steps']:11d} steps  {f['accesses']:11d} accesses  "
              f"C++ {rate(f['table_steps'], f['table_secs'])} (table), {rate(f['bus_steps'], f['bus_secs'])} (Bus); "
              f"sh2emu {rate(f['py_steps'], f['py_secs'])}")
        for k, v in f['skips'].items(): print(f'          skipped {v}: {k}')
        if f.get('slot_reruns'): print(f"          {f['slot_reruns']} budget stops between a branch and its slot compared "
                                       f"one step later")
        allok = allok and not f['nfail'] and not f['errors']
    print(f"{'ALL EQUAL' if allok else 'DIFFERENCES'} ({report['secs']} s)")
    report['all_equal'] = allok
    os.makedirs(os.path.dirname(a.json), exist_ok=True)
    with open(a.json, 'w', encoding='utf-8') as fh: json.dump(report, fh, indent=1)
    return 0 if allok else 1


if __name__ == '__main__':
    sys.exit(main())
