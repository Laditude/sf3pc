"""The effect DSP against the reference, state against state: a DSP program, its constants and starting values put
into a Beetle state (the 68000 parked in a loop of its own, every slot's registers 0 so nothing reaches the mix
stack), one frame run, and the DSP's state and ring buffer read back; the model (dsp_run.exe, runtime/audio/scsp's
EffectDsp alone) runs the same number of samples from the same start, and the two are compared.

    python tools/scsp/dsp_ref.py fuzz [--n 50] [--seed 1] [--kind arith|mem|all]
    python tools/scsp/dsp_ref.py probe NAME           (one of the targeted programs in PROBES)

The library part (Ref, Model, Test, ins) is what the other DSP tools use. Beetle's state names its DSP variables
(DSP.MPROG, DSP.TEMP, ...): read and written here as data, the way beetle_ref.py patches sound RAM.
"""
import os, sys, struct, random, argparse, subprocess, tempfile
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import scsp_case as K

EXE = os.path.join(K.WORK, 'sf3pc', 'scsp2', 'build', 'dsp_run.exe')
STATE = r'E:\RetroArch-Win64\states\Beetle Saturn\GS-9203_V1.001.state13'
PARK = 0x1000                     # the 68000's loop (bra.s to itself)

FIELDS = {  # name: (word, shift, bits)
    'tra': (0, 8, 7), 'twt': (0, 7, 1), 'twa': (0, 0, 7),
    'xsel': (1, 15, 1), 'ysel': (1, 13, 2), 'ira': (1, 6, 6), 'iwt': (1, 5, 1), 'iwa': (1, 0, 5),
    'table': (2, 15, 1), 'mwt': (2, 14, 1), 'mrd': (2, 13, 1), 'ewt': (2, 12, 1), 'ewa': (2, 8, 4), 'adrl': (2, 7, 1),
    'frcl': (2, 6, 1), 'shift': (2, 4, 2), 'yrl': (2, 3, 1), 'negb': (2, 2, 1), 'zero': (2, 1, 1), 'bsel': (2, 0, 1),
    'nofl': (3, 8, 1), 'coef': (3, 9, 6), 'masa': (3, 2, 5), 'adreb': (3, 1, 1), 'nxadr': (3, 0, 1)}


def ins(**f):
    """one 64-bit step from field values (word 0 in the high 16 bits)"""
    w = [0, 0, 0, 0]
    for k, v in f.items():
        wd, sh, n = FIELDS[k]
        if v >> n: raise ValueError(f'{k}={v} does not fit {n} bits')
        w[wd] |= v << sh
    return w[0] << 48 | w[1] << 32 | w[2] << 16 | w[3]


def fields(x):
    w = [(x >> 48) & 0xFFFF, (x >> 32) & 0xFFFF, (x >> 16) & 0xFFFF, x & 0xFFFF]
    return {k: (w[wd] >> sh) & ((1 << n) - 1) for k, (wd, sh, n) in FIELDS.items()}


def s24(v):
    v &= 0xFFFFFF
    return v - 0x1000000 if v & 0x800000 else v


class Test:
    """a starting state: program, constants, TEMP, MEMS, MDEC_CT, the ring (RBP in 8 KB units, RBL 0-3), EXTS, and
    sound RAM patches [(address, bytes)]"""
    def __init__(self, mpro=None, coef=None, madrs=None, temp=None, mems=None, mdec=0, rbp=0x1F, rbl=2, exts=(0, 0),
                 ram=None, frames=1):
        self.mpro = list(mpro or []) + [0] * (128 - len(mpro or []))
        self.coef = list(coef or []) + [0] * (64 - len(coef or []))           # 13-bit values
        self.madrs = list(madrs or []) + [0] * (32 - len(madrs or []))
        self.temp = list(temp or []) + [0] * (128 - len(temp or []))           # 24-bit signed
        self.mems = list(mems or []) + [0] * (32 - len(mems or []))
        self.mdec, self.rbp, self.rbl, self.exts = mdec, rbp, rbl, exts
        self.ram = ram or []
        self.frames = frames

    @property
    def ring(self):
        return self.rbp << 13, 0x4000 << self.rbl            # byte address and byte length


def put(b, offs, name, data):
    o, n = offs[('SCSP', name)]
    if len(data) != n: raise ValueError(f'{name}: {len(data)} bytes for {n}')
    b[o:o + n] = data


def get(b, offs, name):
    o, n = offs[('SCSP', name)]
    return bytes(b[o:o + n])


class Ref:
    """Beetle with the game loaded once; run(test) -> the state after test.frames frames"""
    def __init__(self, state=STATE):
        import state_patch
        from render_music import AudioHost
        self.sp = state_patch
        blob = bytearray(K.state_blob(state))
        self.offs = offs = state_patch.offsets(blob)
        blob = bytearray(state_patch.patch(bytes(blob), [(K.SND_RAM + PARK, b'\x60\xfe')]))
        o = offs[('M68K', 'PC')][0]; blob[o:o + 4] = struct.pack('<I', PARK)
        o = offs[('M68K', 'SRHB')][0]; blob[o] = 0x27
        o = offs[('M68K', 'XPending')][0]; blob[o:o + 4] = bytes(4)
        put(blob, offs, 'SlotRegs', bytes(1024))
        self.base = bytes(blob)
        self.h = AudioHost()
        self.h.load_game(K.CUE)

    def run(self, t):
        offs, b = self.offs, bytearray(self.base)
        put(b, offs, 'DSP.MPROG', struct.pack('<128Q', *t.mpro))
        put(b, offs, 'DSP.COEF', struct.pack('<64H', *[c & 0x1FFF for c in t.coef]))
        put(b, offs, 'DSP.MADRS', struct.pack('<32H', *t.madrs))
        put(b, offs, 'DSP.TEMP', struct.pack('<128I', *[v & 0xFFFFFF for v in t.temp]))
        put(b, offs, 'DSP.MEMS', struct.pack('<32I', *[v & 0xFFFFFF for v in t.mems]))
        for n in ('DSP.MIXS', 'DSP.EFREG', 'DSP.INPUTS', 'DSP.SFT_REG', 'DSP.FRC_REG', 'DSP.Y_REG', 'DSP.ADRS_REG',
                  'DSP.RWAddr', 'DSP.WritePending', 'DSP.WriteValue', 'DSP.ReadPending', 'DSP.ReadValue'):
            put(b, offs, n, bytes(offs[('SCSP', n)][1]))
        put(b, offs, 'DSP.MDEC_CT', struct.pack('<H', t.mdec))
        put(b, offs, 'RBP', bytes([t.rbp])); put(b, offs, 'RBL', bytes([t.rbl]))
        put(b, offs, 'EXTS', struct.pack('<2h', *t.exts))
        if t.ram: b = bytearray(self.sp.patch(bytes(b), [(K.SND_RAM + a, d) for a, d in t.ram]))
        gc0 = struct.unpack('<I', get(b, offs, 'GlobalCounter'))[0]
        self.h.load_state(bytes(b))
        self.h.run(t.frames)
        sb = self.h.state_bytes()
        so = self.sp.offsets(sb)
        g = lambda n: get(sb, so, n)
        out = {'samples': ((struct.unpack('<I', g('GlobalCounter'))[0] - gc0) & 0xFFFFFFFF) // 32,
               'mdec': struct.unpack('<H', g('DSP.MDEC_CT'))[0],
               'temp': [s24(v) for v in struct.unpack('<128I', g('DSP.TEMP'))],
               'mems': [s24(v) for v in struct.unpack('<32I', g('DSP.MEMS'))],
               'efreg': list(struct.unpack('<16h', g('DSP.EFREG'))),
               'acc': struct.unpack('<i', g('DSP.SFT_REG'))[0], 'frc': struct.unpack('<H', g('DSP.FRC_REG'))[0],
               'yreg': struct.unpack('<i', g('DSP.Y_REG'))[0], 'adrs': struct.unpack('<H', g('DSP.ADRS_REG'))[0],
               'exts': list(struct.unpack('<2h', g('EXTS'))),
               'ram': self.sp.read(sb, K.SND_RAM, K.RAM_SIZE, so)}
        return out

    def ram0(self):
        return self.sp.read(self.base, K.SND_RAM, K.RAM_SIZE, self.offs)


class Model:
    def __init__(self, exe=EXE):
        self.exe = exe
        self.tmp = tempfile.mkdtemp(prefix='dsp_run_')

    def run(self, t, samples, ram):
        """ram: the 512 KB the reference started with (its patches applied here too)"""
        ram = bytearray(ram)
        for a, d in t.ram: ram[a:a + len(d)] = d
        rb, rl = t.ring
        inp = struct.pack('<4I2i', samples, rb >> 1, rl >> 1, t.mdec, *t.exts)
        inp += struct.pack('<128Q', *t.mpro) + struct.pack('<64H', *[c & 0x1FFF for c in t.coef])
        inp += struct.pack('<32H', *t.madrs) + struct.pack('<128i', *t.temp) + struct.pack('<32i', *t.mems)
        inp += struct.pack('<16i', *[0] * 16) + bytes(ram)
        pi, po = os.path.join(self.tmp, 'in.bin'), os.path.join(self.tmp, 'out.bin')
        open(pi, 'wb').write(inp)
        subprocess.run([self.exe, pi, po], check=True)
        d = open(po, 'rb').read()
        mdec, acc, frc, yreg, adrs = struct.unpack_from('<5i', d, 0)
        p = 20
        temp = list(struct.unpack_from('<128i', d, p)); p += 512
        mems = list(struct.unpack_from('<32i', d, p)); p += 128
        efreg = list(struct.unpack_from('<16h', d, p)); p += 32
        return {'mdec': mdec, 'acc': acc, 'frc': frc, 'yreg': yreg, 'adrs': adrs, 'temp': temp, 'mems': mems,
                'efreg': efreg, 'ram': d[p:p + K.RAM_SIZE]}


def diff(r, m, t, verbose=True, limit=8):
    """the differences between the reference's state r and the model's m: a list of strings (empty: equal)"""
    out = []
    if r['mdec'] != m['mdec']: out.append(f"MDEC_CT ref {r['mdec']:#x} model {m['mdec']:#x}")
    for name in ('temp', 'mems', 'efreg'):
        bad = [i for i in range(len(r[name])) if r[name][i] != m[name][i]]
        if bad:
            out.append(f"{name}: {len(bad)} differ: " + ', '.join(
                f"[{i}] ref {r[name][i]:#x} model {m[name][i]:#x}" for i in bad[:limit]))
    rb, rl = t.ring
    a, b = r['ram'], m['ram']
    bad = [i for i in range(0, K.RAM_SIZE, 2) if a[i:i + 2] != b[i:i + 2]] if a != b else []
    if bad:
        inring = sum(1 for i in bad if rb <= i < rb + rl)
        out.append(f"ram: {len(bad)} words differ ({inring} in the ring): " + ', '.join(
            f"{i:#x} ref {a[i:i + 2].hex()} model {b[i:i + 2].hex()}" for i in bad[:limit]))
    return out


# ---------------------------------------------------------------------------------------------------- random tests
def rand_test(rng, kind, conflicts=False):
    """a random program: arith (no memory), mem (memory and pipeline), all"""
    steps = []
    n = rng.choice([8, 32, 128])
    for i in range(128):
        if i >= n: steps.append(0); continue
        f = {'tra': rng.randrange(128), 'twt': rng.random() < 0.4, 'twa': rng.randrange(128),
             'xsel': rng.randrange(2), 'ysel': rng.randrange(4), 'ira': rng.choice([rng.randrange(32), rng.randrange(64)]),
             'iwt': rng.random() < (0.3 if kind != 'arith' else 0), 'iwa': rng.randrange(32),
             'ewt': rng.random() < 0.2, 'ewa': rng.randrange(16), 'adrl': rng.random() < 0.2,
             'frcl': rng.random() < 0.2, 'shift': rng.randrange(4), 'yrl': rng.random() < 0.2,
             'negb': rng.randrange(2), 'zero': rng.random() < 0.3, 'bsel': rng.randrange(2),
             'coef': rng.randrange(64)}
        if kind != 'arith':
            f.update({'table': rng.randrange(2), 'mwt': rng.random() < 0.25, 'mrd': rng.random() < 0.3,
                      'nofl': rng.randrange(2), 'masa': rng.randrange(32), 'adreb': rng.randrange(2),
                      'nxadr': rng.randrange(2)})
        f = {k: int(v) for k, v in f.items()}
        if 0x32 <= f['ira'] and rng.random() < 0.5: f['ira'] = rng.randrange(0x20, 0x30)
        # a step that both reads and writes memory: the reference's handling is only partly modelled (dsp_run.cpp,
        # scsp_dsp.cpp); left out unless asked for
        if not conflicts and f.get('mrd') and f.get('mwt'): f[rng.choice(['mrd', 'mwt'])] = 0
        steps.append(ins(**f))
    coef = [rng.randrange(8192) for _ in range(64)]
    madrs = [rng.randrange(65536) for _ in range(32)]
    temp = [rng.randrange(-0x800000, 0x800000) >> rng.choice([0, 0, 4, 12]) for _ in range(128)]
    mems = [rng.randrange(-0x800000, 0x800000) >> rng.choice([0, 0, 4, 12]) for _ in range(32)]
    rbl = rng.randrange(4)
    rbp = rng.choice([0x10, 0x18, 0x1F])
    rl = 0x4000 << rbl
    if (rbp << 13) + rl > 0x80000: rbp = (0x80000 - rl) >> 13
    ram = []
    if kind != 'arith':
        ring = bytes(rng.randrange(256) for _ in range(min(rl, 0x10000)))
        ram = [(rbp << 13, ring)]
    return Test(steps, coef, madrs, temp, mems, mdec=rng.randrange(0x2000 << rbl), rbp=rbp, rbl=rbl, ram=ram)


def fuzz(a):
    rng = random.Random(a.seed)
    ref, mod = Ref(), Model()
    ram0 = ref.ram0()
    good = 0
    for k in range(a.n):
        kind = a.kind if a.kind != 'all' else rng.choice(['arith', 'mem'])
        t = rand_test(rng, kind, a.conflicts)
        r = ref.run(t)
        m = mod.run(t, r['samples'], ram0)
        d = diff(r, m, t)
        if d:
            print(f'test {k} ({kind}, {r["samples"]} samples): DIFFERENT')
            for x in d: print('   ', x)
        else: good += 1
    print(f'{good} of {a.n} equal')


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest='cmd')
    f = sub.add_parser('fuzz'); f.add_argument('--n', type=int, default=20); f.add_argument('--seed', type=int, default=1)
    f.add_argument('--kind', default='all')
    f.add_argument('--conflicts', action='store_true', help='steps that both read and write memory too')
    a = ap.parse_args()
    if a.cmd == 'fuzz': fuzz(a)


if __name__ == '__main__':
    main()
