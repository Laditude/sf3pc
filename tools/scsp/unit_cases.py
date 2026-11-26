"""Unit cases for the SCSP model: our own waveforms (sine, ramp, DC, 8-bit) written into sound RAM and played note by
note with chosen registers, one feature at a time (level, pan, pitch, loops, envelope rates, key scaling, LFO, FM),
each note alone with silence around it, so the comparison can measure each note.

    python -I tools/scsp/unit_cases.py STATE [--only NAME,...]

STATE: any Beetle state of the game (its sound RAM is kept; the waveforms go to 0x50000-0x5FFFF, a tone bank the
cases don't use). Writes Work/sf3pc/scsp/cases/u_<name>/ for each case (see scsp_case.py), and notes.json there:
per note its start, key-off and end sample and the registers that differ.
"""
import os, sys, math, json, struct, argparse
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import scsp_case as K

WAVE_AT = 0x50000
SIN64 = WAVE_AT                  # 16-bit sine, 64 samples a cycle, 3 copies (FM margin), loop = the middle one
SIN1K = WAVE_AT + 0x400          # 16-bit sine, 1024 samples a cycle (FM's reference length), 3 copies
RAMP = WAVE_AT + 0x2000          # 16-bit rising ramp, 256 samples, -32768..32512 (loop modes and interpolation)
DC = WAVE_AT + 0x2400            # 16-bit constant 0x4000, 256 samples (envelopes, levels, AM: the output is the gain)
SIN8 = WAVE_AT + 0x2800          # 8-bit sine, 64 samples
NOISE = WAVE_AT + 0x2900         # 16-bit noise, 4096 samples (a deterministic generator of ours)
DCT = WAVE_AT + 0x8000           # 16-bit constants, 16 blocks of 16 samples: DC_VALUES
DC_VALUES = [32767, 16384, 8192, 4096, 1024, 256, 64, 16, 4, 1, 0, -1, -4, -256, -16384, -32768]
DC3_STEPS = [32 * k for k in range(2, 33)] + [-32 * k for k in range(2, 33)] + [32 * k + d for k in (7, 8, 15, 16, 23, 24)
                                                                                for d in (-1, 1)]
DC3_STEPS += [-v for v in DC3_STEPS[-12:]]
DC3_VALUES = sorted(set(DC3_STEPS + [v // 4 for v in DC3_STEPS] + [480, 481, 482, -512, -513, -511, 16, 17, -1, 0]))
DCT3 = WAVE_AT + 0xA000          # 16-bit constants for fm4: 16 samples each, DC3_VALUES (up to 192 of them)
DCT2 = WAVE_AT + 0x9000          # 16-bit constants for FM's precision (fm3): 64 blocks of 16 samples, DC2_VALUES
DC2_VALUES = [1, 2, 15, 16, 17, 31, 32, 33, 63, 64, 65, 511, 512, 513, 1000, 1008, 1023, 1024, 1025, 1040, 2047, 2048,
              3000, 4095, 4096, 8191, 12345, 16383, 20000, 32767, -1, -2, -15, -16, -17, -32, -33, -64, -65, -512, -513,
              -1000, -1023, -1024, -1025, -2048, -3000, -4096, -12345, -16384, -32767, -32768]


def waves():
    out = bytearray(0x10000)
    def put16(at, vals):
        for i, v in enumerate(vals): struct.pack_into('>h', out, at - WAVE_AT + 2 * i, max(-32768, min(32767, v)))
    s64 = [int(round(32000 * math.sin(2 * math.pi * i / 64))) for i in range(64)]
    put16(SIN64, s64 * 3)
    s1k = [int(round(32000 * math.sin(2 * math.pi * i / 1024))) for i in range(1024)]
    put16(SIN1K, s1k * 3)
    put16(RAMP, [-32768 + 256 * i for i in range(256)])
    put16(DC, [0x4000] * 256)
    for i in range(64): out[SIN8 - WAVE_AT + i] = int(round(120 * math.sin(2 * math.pi * i / 64))) & 0xFF
    x = 12345
    vals = []
    for i in range(4096):
        x = (x * 1103515245 + 12345) & 0x7FFFFFFF
        vals.append((x >> 15) - 32768 >> 1)
    put16(NOISE, vals)
    for k, v in enumerate(DC_VALUES): put16(DCT + 32 * k, [v] * 16)
    for k, v in enumerate(DC2_VALUES): put16(DCT2 + 32 * k, [v] * 16)
    assert len(DC3_VALUES) <= 192
    for k, v in enumerate(DC3_VALUES): put16(DCT3 + 32 * k, [v] * 16)
    return bytes(out)


def slot_regs(sa, lsa, lea, pcm8=0, loop=1, ar=31, d1r=0, d2r=0, rr=31, dl=0, krs=15, hold=0, lpslnk=0, tl=0,
              oct_=0, fns=0, lfore=0, lfof=0, plfows=0, plfos=0, alfows=0, alfos=0, disdl=7, dipan=0, mdl=0,
              mdxsl=0, mdysl=0, sbctl=0, ssctl=0, sdir=0, stwinh=0, isel=0, imxl=0):
    return {
        0x00: (sbctl & 3) << 9 | (ssctl & 3) << 7 | (loop & 3) << 5 | (pcm8 & 1) << 4 | (sa >> 16) & 15,
        0x02: sa & 0xFFFF, 0x04: lsa & 0xFFFF, 0x06: lea & 0xFFFF,
        0x08: (d2r & 31) << 11 | (d1r & 31) << 6 | (hold & 1) << 5 | (ar & 31),
        0x0A: (lpslnk & 1) << 14 | (krs & 15) << 10 | (dl & 31) << 5 | (rr & 31),
        0x0C: (stwinh & 1) << 9 | (sdir & 1) << 8 | (tl & 255),
        0x0E: (mdl & 15) << 12 | (mdxsl & 63) << 6 | (mdysl & 63),
        0x10: (oct_ & 15) << 11 | (fns & 0x3FF),
        0x12: (lfore & 1) << 15 | (lfof & 31) << 10 | (plfows & 3) << 8 | (plfos & 7) << 5 | (alfows & 3) << 3 | (alfos & 7),
        0x14: (isel & 15) << 3 | (imxl & 7),
        0x16: (disdl & 7) << 13 | (dipan & 31) << 8,
    }


class Builder:
    """notes one after another: each sets its slots' registers, keys them on, keys off after `hold` samples, and
    leaves `gap` samples after that"""
    def __init__(self):
        self.t = (len(K.init_writes(bytes(0x1000))) + 1) * K.GAP + K.INIT_WAIT
        self.timed, self.notes = [], []

    def note(self, slots, hold, gap, label, **info):
        """slots: {slot: regs dict}; the first listed is the note's own (the others: its modulators)"""
        t = self.t
        for s, r in slots.items():
            for off in sorted(r):
                if off == 0: continue
                self.timed.append((t, s * 0x20 + off, 2, r[off])); t += K.GAP
        for s, r in slots.items():
            self.timed.append((t, s * 0x20, 2, r[0] | 0x0800)); t += K.GAP
        first = next(iter(slots))
        # the key-on: KYONEX (it acts on every slot by its KYONB) in the note's own slot's word
        self.timed.append((t, first * 0x20, 2, slots[first][0] | 0x1800))
        on = t
        t += hold
        for s, r in slots.items():
            self.timed.append((t, s * 0x20, 2, r[0])); t += K.GAP
        self.timed.append((t, first * 0x20, 2, slots[first][0] | 0x1000))
        off = t
        t += gap
        self.notes.append(dict(label=label, on=on, off=off, end=t, slot=first, **info))
        self.t = t

    def write(self, addr, value):
        self.timed.append((self.t, addr, 2, value)); self.t += K.GAP


CASES = {}


def case(f):
    CASES[f.__name__] = f
    return f


@case
def level(b):
    """TL steps, DISDL steps, pan both ways, MVOL left at the state's: a DC wave, so the output is the gain"""
    for tl in (0, 1, 2, 4, 8, 16, 32, 64, 128):
        b.note({1: slot_regs(DC, 0, 256, tl=tl)}, 4410, 2205, f'TL={tl}', tl=tl)
    for sdl in range(1, 8):
        b.note({1: slot_regs(DC, 0, 256, disdl=sdl)}, 4410, 2205, f'DISDL={sdl}', disdl=sdl)
    for pan in list(range(0, 16)) + list(range(16, 32)):
        b.note({1: slot_regs(DC, 0, 256, dipan=pan)}, 2205, 2205, f'DIPAN={pan:02X}', dipan=pan)
    b.note({1: slot_regs(DC, 0, 256, sdir=1)}, 4410, 2205, 'SDIR=1')


@case
def gain(b, regs=None):
    """the output's gain: MVOL 15..0, constant samples through the level path and SDIR's bypass, every TL"""
    m4 = 0x200
    for mv in range(15, -1, -1):
        b.write(0x400, m4 | mv)
        b.note({1: slot_regs(DC, 0, 256)}, 1102, 1102, f'MVOL={mv}', mvol=mv)
    b.write(0x400, m4 | 15)
    for k, v in enumerate(DC_VALUES):
        b.note({1: slot_regs(DCT + 32 * k, 0, 16)}, 882, 882, f'DC {v}', dc=v)
        b.note({1: slot_regs(DCT + 32 * k, 0, 16, sdir=1)}, 882, 882, f'DC {v} SDIR', dc=v, sdir=1)
    for tl in range(256):
        b.note({1: slot_regs(DCT, 0, 16, tl=tl)}, 441, 441, f'TL={tl}', tl=tl)


@case
def pitch(b):
    """OCT and FNS: a 64-sample sine at octaves -3..+3 and FNS steps"""
    for o in (-3, -2, -1, 0, 1, 2, 3):
        b.note({1: slot_regs(SIN64, 64, 128, oct_=o & 15)}, 8820, 2205, f'OCT={o}', oct=o)
    for fns in (1, 61, 194, 512, 800, 1023):
        b.note({1: slot_regs(SIN64, 64, 128, fns=fns)}, 8820, 2205, f'FNS={fns}', fns=fns)
    b.note({1: slot_regs(SIN64, 64, 128, oct_=7)}, 4410, 2205, 'OCT=7')
    b.note({1: slot_regs(SIN8, 0, 64, pcm8=1)}, 8820, 2205, '8-bit sine')
    b.note({1: slot_regs(SIN8, 0, 64, pcm8=1, sbctl=1)}, 4410, 2205, '8-bit SBCTL=1')
    b.note({1: slot_regs(SIN8, 0, 64, pcm8=1, sbctl=2)}, 4410, 2205, '8-bit SBCTL=2')
    b.note({1: slot_regs(RAMP, 0, 256, fns=300, oct_=15)}, 8820, 2205, 'ramp, interpolation')


@case
def loops(b):
    """loop off and the three loop modes on a ramp, at two speeds"""
    for lp in (0, 1, 2, 3):
        for o in (0, 1):
            b.note({1: slot_regs(RAMP, 64, 200, loop=lp, oct_=o)}, 4410, 1102, f'LPCTL={lp} OCT={o}', loop=lp)
    b.note({1: slot_regs(RAMP, 0, 256, loop=0, fns=0x200, oct_=15)}, 4410, 1102, 'loop off, slow')


@case
def loopinterp(b):
    """the interpolation across the loop's ends at fractional pitches (which sample is the next one at LEA, and
    backwards at LSA)"""
    for lp in (1, 2, 3, 0):
        for fns, o in ((300, 0), (700, 15), (77, 1)):
            b.note({1: slot_regs(RAMP, 64, 200, loop=lp, fns=fns, oct_=o)}, 4410, 441, f'LPCTL={lp} FNS={fns} OCT={o}')
    b.note({1: slot_regs(SIN8, 0, 64, pcm8=1, fns=300)}, 4410, 441, '8-bit loop FNS=300')


@case
def egslots(b):
    """the envelope's slow steps on different slots (whether the step count is one for all slots)"""
    for slot in (1, 0, 5, 13, 20, 31):
        b.note({slot: slot_regs(DC, 0, 256, d1r=12, dl=31)}, 6000, 441, f'slot {slot} D1R=12')
        b.note({slot: slot_regs(DC, 0, 256, d1r=6, dl=31)}, 9000, 441, f'slot {slot} D1R=6')


@case
def bytes8(b):
    """byte writes, as the driver makes them: TL (+0x0D), DISDL/DIPAN (+0x16), RR (+0x0B), the key bits (+0x00's
    high byte), the LFO's high byte (+0x12), during and between notes"""
    for k in range(6):
        r = slot_regs(SIN64, 64, 128, d1r=10, dl=31, fns=97 * k)
        t = b.t
        b.note({1: r}, 6615, 2205, f'bytes {k}')
        on = b.notes[-1]['on']
        b.timed += [(on + 1500, 0x2D, 1, 8 * k + 4), (on + 2500, 0x36, 1, 0xE0 | (k * 3)), (on + 3500, 0x2B, 1, 0x10 + k),
                    (on + 4000, 0x32, 1, 0x50 | k), (on + 4500, 0x20, 1, 0x10)]
        b.timed.sort(key=lambda x: x[0])


@case
def pitch2(b):
    """odd FNS at low and high octaves on the ramp (the step's precision)"""
    for o in (-7, -5, -3, -1, 1, 2):
        for fns in (1, 333, 555, 1023):
            b.note({1: slot_regs(RAMP, 0, 256, fns=fns, oct_=o & 15)}, 4410, 441, f'OCT={o} FNS={fns}')


@case
def envelope(b):
    """attack, decay 1 and 2, decay level, release rates on the DC wave; EGHOLD; LPSLNK"""
    for ar in (31, 28, 24, 20, 16, 12, 10):
        b.note({1: slot_regs(DC, 0, 256, ar=ar)}, 22050, 2205, f'AR={ar}', ar=ar)
    for d1r in (31, 28, 24, 20, 16, 12, 8):
        b.note({1: slot_regs(DC, 0, 256, d1r=d1r, dl=31)}, 22050, 2205, f'D1R={d1r}', d1r=d1r)
    for dl in (4, 8, 16, 24):
        b.note({1: slot_regs(DC, 0, 256, d1r=20, dl=dl, d2r=10)}, 22050, 2205, f'DL={dl} D2R=10', dl=dl)
    for rr in (31, 26, 22, 18, 14, 10):
        b.note({1: slot_regs(DC, 0, 256, rr=rr)}, 4410, 44100 if rr < 14 else 13230, f'RR={rr}', rr=rr)
    b.note({1: slot_regs(DC, 0, 256, ar=14, hold=1, d1r=20, dl=31)}, 22050, 2205, 'EGHOLD AR=14', eghold=1)
    b.note({1: slot_regs(RAMP, 128, 256, ar=31, lpslnk=1, d1r=22, dl=31, fns=0, oct_=12)}, 22050, 2205, 'LPSLNK')


@case
def oddrates(b):
    """the rates between the multiples of 4 (odd register values, and key scaling's +1 and +3), fast and slow, for
    attack, decay and release, on the DC wave"""
    for d1r in (30, 29, 27, 26, 25, 23, 22, 21, 19, 17, 15, 13, 11):
        b.note({1: slot_regs(DC, 0, 256, d1r=d1r, dl=31)}, 11025, 1102, f'D1R={d1r}', d1r=d1r)
    for o, fns in ((0, 512), (1, 0), (1, 512), (-1, 512)):
        b.note({1: slot_regs(DC, 0, 256, d1r=14, dl=31, krs=0, oct_=o & 15, fns=fns)}, 11025, 1102,
               f'D1R=14 KRS=0 OCT={o} FNS={fns}')
    for ar in (30, 29, 27, 26, 25, 23, 22, 21, 19, 17, 15, 13):
        b.note({1: slot_regs(DC, 0, 256, ar=ar)}, 11025, 1102, f'AR={ar}', ar=ar)
    for rr in (30, 29, 27, 25, 23, 21, 19, 17):
        b.note({1: slot_regs(DC, 0, 256, rr=rr)}, 2205, 11025, f'RR={rr}', rr=rr)
    for d1r in (6, 4, 2, 1):
        b.note({1: slot_regs(DC, 0, 256, d1r=d1r, dl=31)}, 30000, 1102, f'D1R={d1r}', d1r=d1r)


@case
def keyscale(b):
    """key rate scaling: one decay rate at KRS 0, 4, 8, 14 and off, at octaves -2..2"""
    for krs in (15, 0, 4, 8, 14):
        for o in (-2, 0, 2):
            for fns in (0, 0x200):
                b.note({1: slot_regs(SIN64, 64, 128, d1r=16, dl=31, krs=krs, oct_=o & 15, fns=fns)}, 13230, 1102,
                       f'KRS={krs} OCT={o} FNS={fns}', krs=krs)


@case
def lfo(b):
    """amplitude LFO (DC wave) and pitch LFO (sine) by wave and depth, two speeds"""
    for ws in (0, 1, 2):
        for s in (7, 4, 1):
            for f in (0x10, 0x18):
                b.note({1: slot_regs(DC, 0, 256, lfof=f, alfows=ws, alfos=s)}, 22050, 1102, f'ALFO ws={ws} s={s} f={f}')
    for ws in (0, 1, 2):
        for s in (7, 5, 3, 1):
            for f in (0x10, 0x18):
                b.note({1: slot_regs(SIN64, 64, 128, lfof=f, plfows=ws, plfos=s)}, 22050, 1102,
                       f'PLFO ws={ws} s={s} f={f}')


@case
def plfo3(b):
    """the pitch LFO at the depths and pitches the game's effects use (PLFOS 1-3 on FNS 0x1A6 and 0x1AF at octave 2,
    and octave -2 and 0 with odd FNS): the ramp with SDIR, long notes"""
    for o, fns in ((2, 0x1AF), (2, 0x1A6), (0, 0x1AF), (-2, 0x155), (0, 0x3FF)):
        for sv in (1, 2, 3):
            b.note({1: slot_regs(RAMP, 0, 256, lfof=17, plfows=0, plfos=sv, oct_=o & 15, fns=fns, sdir=1)}, 6000, 300,
                   f'PLFO saw s={sv} OCT={o} FNS={fns:X}')


@case
def plfo2(b):
    """the pitch LFO measured on the ramp (its read point can be read back from the output): every wave and depth"""
    for ws in (0, 1, 2):
        for sv in range(1, 8):
            b.note({1: slot_regs(RAMP, 0, 256, lfof=20, plfows=ws, plfos=sv)}, 9216 + 200, 1102, f'PLFO ws={ws} s={sv}')
    for o, fns in ((2, 0), (-2, 0), (0, 700)):
        b.note({1: slot_regs(RAMP, 0, 256, lfof=20, plfows=0, plfos=7, oct_=o & 15, fns=fns)}, 9416, 1102,
               f'PLFO ws=0 s=7 OCT={o} FNS={fns}')


@case
def fm2(b):
    """FM measured on the ramp: a modulator holding a constant offsets the carrier's read point; constants, MDL, the
    two inputs and their generations"""
    for k in (0, 1, 3, 14, 15):           # DC_VALUES: 32767, 16384, 4096, -16384, -32768
        for mdl in (5, 8, 10, 12, 15):
            mod = slot_regs(DCT + 32 * k, 0, 16, disdl=0)
            car = slot_regs(RAMP, 0, 256, mdl=mdl, mdxsl=0x1F, mdysl=0x1F, fns=0, oct_=12)
            b.note({1: mod, 2: car}, 2205, 441, f'FM dc={DC_VALUES[k]} MDL={mdl}')
    for xs, ys in ((0x1F, 0x00), (0x3F, 0x3F), (0x1F, 0x3F), (0x1E, 0x1E)):
        mod = slot_regs(DCT + 32 * 1, 0, 16, disdl=0)
        car = slot_regs(RAMP, 0, 256, mdl=10, mdxsl=xs, mdysl=ys, fns=0, oct_=12)
        b.note({1: mod, 2: car}, 2205, 441, f'FM X={xs:02X} Y={ys:02X}')
    for gap in (2, 5, 6, 7):              # how far ahead a modulator's output of the same sample is seen
        m = 10 - gap
        mod = slot_regs(SIN64, 64, 128, disdl=0)
        car = slot_regs(RAMP, 0, 256, mdl=9, mdxsl=(m - 10) & 0x1F, mdysl=(m - 10) & 0x1F, oct_=12)
        b.note({m: mod, 10: car}, 2205, 441, f'FM modulator {gap} slots ahead')


@case
def fm3(b):
    """FM's precision: a constant modulator (SDIR, so the stack holds the constant itself) offsets a ramp carrier
    (SDIR, so the output is the interpolated sample: its read point can be read back) that moves 1/64 of a sample a
    sample, so every carrier fraction meets the modulator's fraction; constants across the fraction's range at
    MDL 5 (1/1024 of a sample a unit), a few at MDL 6-9 and 11; the stack's two inputs apart"""
    def fmnote(k, mdl, xs=0x1F, ys=0x1F, label=None):
        mod = slot_regs(DCT2 + 32 * k, 0, 16, disdl=0, sdir=1)
        car = slot_regs(RAMP, 0, 256, mdl=mdl, mdxsl=xs, mdysl=ys, fns=0, oct_=10, sdir=1)
        b.note({1: mod, 2: car}, 600, 200, label or f'FM3 dc={DC2_VALUES[k]} MDL={mdl}', dc=DC2_VALUES[k], mdl=mdl)
    for k in range(len(DC2_VALUES)):
        fmnote(k, 5)
    for k in (DC2_VALUES.index(1000), DC2_VALUES.index(-1000), DC2_VALUES.index(4095), DC2_VALUES.index(-3000)):
        for mdl in (6, 7, 8, 9, 11):
            fmnote(k, mdl)
    k1 = DC2_VALUES.index(1000)
    fmnote(k1, 5, 0x1F, 0x00, 'FM3 X=prev Y=slot 0')      # y: slot 2 + 0 = itself (its own output)
    fmnote(k1, 5, 0x3F, 0x1F, 'FM3 X=slot 1 now Y=prev')


@case
def fm4(b):
    """FM's second read point: constants from 1/16 to 1 sample (MDL 5) in 1/32 steps and their negatives, the
    same offsets at MDL 7 (a quarter of the constant), the stack's two inputs unequal (their sum odd)"""
    def fmnote(dcx, dcy, mdl, label):
        mx = slot_regs(DCT3 + 32 * DC3_VALUES.index(dcx), 0, 16, disdl=0, sdir=1)
        my = slot_regs(DCT3 + 32 * DC3_VALUES.index(dcy), 0, 16, disdl=0, sdir=1)
        car = slot_regs(RAMP, 0, 256, mdl=mdl, mdxsl=0x1F, mdysl=0x21, fns=0, oct_=10, sdir=1)
        b.note({1: mx, 3: my, 2: car}, 600, 200, label, dcx=dcx, dcy=dcy, mdl=mdl)
    for v in DC3_STEPS:
        fmnote(v, v, 5, f'FM4 dc={v} MDL=5')
    for v in DC3_STEPS[::3]:
        fmnote(v // 4, v // 4, 7, f'FM4 dc={v // 4} MDL=7')
    for vx, vy in ((480, 481), (481, 482), (-512, -513), (-511, -512), (16, 17), (-1, 0)):
        fmnote(vx, vy, 5, f'FM4 x={vx} y={vy} MDL=5')


@case
def fm5(b):
    """FM's second read point against the stack inputs: one constant on slots 1, 3 and 4, the carrier (slot 2)
    taking X and Y from each pair of them, and from a silent slot (5)"""
    sels = {'s1': 0x1F, 's3': 0x21, 's4': 0x22, 'z5': 0x23, 's1now': 0x3F}
    for v in (512, 480, -512, 64, 992):
        for xs, ys in (('s1', 's1'), ('s1', 's3'), ('s3', 's1'), ('s3', 's3'), ('s3', 's4'), ('s1', 'z5'), ('z5', 's1'),
                       ('s1now', 's1now'), ('s1now', 's1')):
            k = DC3_VALUES.index(v)
            mods = {sl: slot_regs(DCT3 + 32 * k, 0, 16, disdl=0, sdir=1) for sl in (1, 3, 4)}
            car = slot_regs(RAMP, 0, 256, mdl=5, mdxsl=sels[xs], mdysl=sels[ys], fns=0, oct_=10, sdir=1)
            b.note({**mods, 2: car}, 600, 200, f'FM5 dc={v} X={xs} Y={ys}', dcx=v if xs != 'z5' else 0,
                   dcy=v if ys != 'z5' else 0, mdl=5)


@case
def fm6(b):
    """FM's second read point against what the carrier slot did before: a plain note on slot 2 (1/64 of a sample a
    sample, for 600 + L samples, or 8-bit, or none) before each FM note (constant 512, MDL 5: half a sample)"""
    k = DC3_VALUES.index(512)
    for prep in ('none', 0, 16, 32, 48, 63, 'pcm8', 'slot3'):
        if prep == 'pcm8':
            b.note({2: slot_regs(SIN8, 0, 64, pcm8=1, fns=300, disdl=0)}, 300, 100, 'FM6 prep 8-bit')
        elif prep == 'slot3':
            b.note({3: slot_regs(RAMP, 0, 256, fns=0, oct_=10, disdl=0)}, 632, 100, 'FM6 prep slot 3')
        elif prep != 'none':
            b.note({2: slot_regs(RAMP, 0, 256, fns=0, oct_=10, disdl=0)}, 600 + prep, 100, f'FM6 prep {prep}')
        mod = slot_regs(DCT3 + 32 * k, 0, 16, disdl=0, sdir=1)
        car = slot_regs(RAMP, 0, 256, mdl=5, mdxsl=0x1F, mdysl=0x1F, fns=0, oct_=10, sdir=1)
        b.note({1: mod, 2: car}, 600, 200, f'FM6 dc=512 after {prep}', dc=512, mdl=5)


@case
def fm7(b):
    """FM's second read point against the next slot (3) playing alongside the carrier (2): its pitch (and so its
    read point's fraction) chosen: still (OCT 0, FNS 0), half a sample a sample, 1/64 as the carrier, 3/64, an
    8-bit sine; and the next slot keyed on earlier than the carrier"""
    k = DC3_VALUES.index(512)
    mod = slot_regs(DCT3 + 32 * k, 0, 16, disdl=0, sdir=1)
    car = slot_regs(RAMP, 0, 256, mdl=5, mdxsl=0x1F, mdysl=0x1F, fns=0, oct_=10, sdir=1)
    for label, nxt in (('still', dict(fns=0, oct_=0)), ('half', dict(fns=0, oct_=15)), ('1/64', dict(fns=0, oct_=10)),
                       ('3/64', dict(fns=512, oct_=11)), ('fns 300', dict(fns=300, oct_=12))):
        n3 = slot_regs(RAMP, 0, 256, disdl=0, **nxt)
        b.note({1: mod, 3: n3, 2: car}, 600, 200, f'FM7 next {label}', dc=512, mdl=5)
    # the next slot keyed on 21 samples before the carrier (its fraction ahead)
    n3 = slot_regs(RAMP, 0, 256, disdl=0, fns=0, oct_=10)
    t = b.t
    for off in sorted(n3):
        if off: b.timed.append((t, 3 * 0x20 + off, 2, n3[off])); t += K.GAP
    b.timed.append((t, 3 * 0x20, 2, n3[0] | 0x1800)); t += 21
    b.t = t
    b.note({1: mod, 2: car}, 600, 200, 'FM7 next 1/64 keyed 21 earlier', dc=512, mdl=5)


@case
def fm9(b):
    """FM's second read point when the next slot (3) is itself modulated: the carrier (2) as fm7 (a 512 constant, MDL 5:
    half a sample), the next slot reading a ramp at 1/64 or 3/64 of a sample a sample with its own constant
    modulator (slot 4) worth 0, 1/4, 1/2, 3/4 or 1/8 of a sample (MDL 5); and the next slot fed back on itself"""
    k = DC3_VALUES.index(512)
    mod = slot_regs(DCT3 + 32 * k, 0, 16, disdl=0, sdir=1)
    car = slot_regs(RAMP, 0, 256, mdl=5, mdxsl=0x1F, mdysl=0x1F, fns=0, oct_=10, sdir=1)
    for pitch, nxt in (('1/64', dict(fns=0, oct_=10)), ('3/64', dict(fns=512, oct_=11))):
        for v in (0, 256, 512, 768, 128):
            m4 = slot_regs(DCT3 + 32 * DC3_VALUES.index(v), 0, 16, disdl=0, sdir=1) if v in DC3_VALUES else None
            if m4 is None: continue
            n3 = slot_regs(RAMP, 0, 256, disdl=0, mdl=5, mdxsl=0x01, mdysl=0x01, **nxt)
            b.note({1: mod, 4: m4, 3: n3, 2: car}, 600, 200, f'FM9 next {pitch} mod {v}', dc=512, mdl=5)
    for mdl in (6, 8):
        n3 = slot_regs(SIN1K, 1024, 2048, disdl=0, oct_=1, mdl=mdl, mdxsl=0x20, mdysl=0x00)
        b.note({1: mod, 3: n3, 2: car}, 1500, 200, f'FM9 next fed back MDL {mdl}', dc=512, mdl=5)


@case
def fm10(b):
    """FM's second read point when the next slot starts or stops during the carrier's note: the carrier as fm7, the
    next slot (3, a ramp at 3/64 of a sample a sample) keyed on 0-20 samples after the carrier, and keyed off (fastest
    release) halfway"""
    k = DC3_VALUES.index(512)
    regs = {1: slot_regs(DCT3 + 32 * k, 0, 16, disdl=0, sdir=1),
            2: slot_regs(RAMP, 0, 256, mdl=5, mdxsl=0x1F, mdysl=0x1F, fns=0, oct_=10, sdir=1),
            3: slot_regs(RAMP, 0, 256, disdl=0, fns=512, oct_=11)}
    for lag in (0, 2, 4, 6, 8, 20):
        t = b.t
        for sl, r in regs.items():
            for off in sorted(r):
                if off: b.timed.append((t, sl * 0x20 + off, 2, r[off])); t += K.GAP
        b.timed.append((t, 0x20, 2, regs[1][0] | 0x0800)); t += K.GAP
        if lag == 0: b.timed.append((t, 0x60, 2, regs[3][0] | 0x0800)); t += K.GAP
        on = t
        b.timed.append((t, 0x40, 2, regs[2][0] | 0x1800))
        if lag: b.timed.append((on + lag, 0x60, 2, regs[3][0] | 0x1800))
        b.timed.append((on + 450, 0x60, 2, regs[3][0] | 0x1000))
        b.timed.append((on + 900, 0x20, 2, regs[1][0])); b.timed.append((on + 902, 0x40, 2, regs[2][0] | 0x1000))
        b.notes.append(dict(label=f'FM10 next keyed {lag} after', on=on, off=on + 900, end=on + 1200, slot=2, lag=lag))
        b.t = on + 1200


@case
def lfore(b):
    """the LFO reset (LFORE) as the driver uses it: the LFO register written with LFORE set, then its high byte without
    it just before the key-on, at different phases of the LFO's step countdown; the pitch LFO (saw, PLFOS 7) on the
    ramp with SDIR shows the LFO's steps; LFO frequencies 17 (52 samples a step) and 25 (10)"""
    for lfof, hold in ((17, 40), (25, 40), (17, 10), (17, 2)):
        for extra in ((0, 7, 13, 26, 39, 45, 51, 100) if hold == 40 else range(0, 54, 3)):
            r = slot_regs(RAMP, 0, 256, lfof=lfof, plfows=0, plfos=7, sdir=1)
            lfo = r[0x12]
            b.t += extra
            b.write(0x20 + 0x12, lfo | 0x8000)
            b.t += hold
            r2 = dict(r); r2[0x12] = lfo | 0x8000
            t0 = len(b.timed)
            b.note({1: r2}, 2000, 300, f'LFORE f={lfof} hold {hold} +{extra}')
            on = b.notes[-1]['on']
            b.timed.append((on - 1, 0x20 + 0x12, 1, lfo >> 8))
            b.timed.sort(key=lambda x: x[0])


@case
def fm11(b):
    """FM inputs from a modulator keyed on after its carrier (the driver keys a voice's layers one after another): the
    ramp carrier (2, SDIR, MDL 5) reads slot 3 (X: 2 samples ago, Y: 1 sample ago), a constant keyed on 1-10 samples
    later, with SDIR (the constant at once) and with its attack; and the modulator keyed off while the carrier plays"""
    k = DC3_VALUES.index(992)
    car = slot_regs(RAMP, 0, 256, mdl=5, mdxsl=0x01, mdysl=0x21, fns=0, oct_=10, sdir=1)
    for sdir in (1, 0):
        mod = slot_regs(DCT3 + 32 * k, 0, 16, disdl=0, sdir=sdir)
        for lag in (1, 2, 3, 4, 5, 6, 8, 10):
            t = b.t
            for sl, r in ((2, car), (3, mod)):
                for off in sorted(r):
                    if off: b.timed.append((t, sl * 0x20 + off, 2, r[off])); t += K.GAP
            on = t
            b.timed.append((t, 0x40, 2, car[0] | 0x1800))
            b.timed.append((on + lag, 0x60, 2, mod[0] | 0x1800))
            b.timed.append((on + 400, 0x60, 2, mod[0] | 0x1000))        # the modulator off (fastest release)
            b.timed.append((on + 800, 0x40, 2, car[0] | 0x1000))
            b.notes.append(dict(label=f'FM11 modulator {lag} later, SDIR {sdir}', on=on, off=on + 800, end=on + 1000,
                                slot=2))
            b.t = on + 1000


@case
def ar63(b):
    """key-ons whose attack rate key scaling takes to 63 (no attack: decay 1 from the top), as the effects' FM voices
    have it, with fast decays (the DC wave shows the level), keyed 0-3 samples off the envelope clock; and re-keyed
    while releasing"""
    for d1r in (24, 20, 31, 12, 0):
        for extra in (0, 1):
            b.t += extra
            b.note({1: slot_regs(DC, 0, 256, ar=31, krs=0, oct_=4, d1r=d1r, dl=1, d2r=12, rr=31)}, 1500, 300,
                   f'AR 63 D1R={d1r} +{extra}')
    for extra in (0, 1, 2, 3):
        r = slot_regs(DC, 0, 256, ar=31, krs=0, oct_=4, d1r=24, dl=1, d2r=12, rr=14)
        b.note({1: r}, 1000, 0, f'AR 63 release +{extra}')
        b.t += 60 + extra
        b.note({1: r}, 1000, 300, f'AR 63 re-keyed while releasing +{extra}')


@case
def keyclock(b):
    """key-ons and key-offs on both sides of the envelope clock (it moves every second sample): the attack (AR 31,
    rate 62), no attack (rate 63 by key scaling), decays and releases that step on every clock, the key-on and the
    key-off each one sample later in turn"""
    sets = [('AR 31 D1R 24', dict(ar=31, d1r=24, dl=1, d2r=12, rr=26)),
            ('AR 63 D1R 24', dict(ar=31, krs=0, oct_=4, d1r=24, dl=1, d2r=12, rr=26)),
            ('AR 28 D1R 28 RR 31', dict(ar=28, d1r=28, dl=4, d2r=20, rr=31)),
            ('AR 63 D2R 24 RR 14', dict(ar=31, krs=0, oct_=4, d1r=31, dl=0, d2r=24, rr=14))]
    for label, kw in sets:
        for on_extra in (0, 1):
            for hold in (300, 301):
                b.t += on_extra
                b.note({1: slot_regs(DC, 0, 256, **kw)}, hold, 600, f'{label} on +{on_extra} hold {hold}')


@case
def fm8(b):
    """FM read points far from the sample (stage 2 saw the reference stop the slot there): constant modulators that put
    the ramp carrier's read point up to 1,024 samples before SA or past LEA (MDL 15: the offset is the constant
    itself, wrapping at 11 bits; MDL 12 and 13 a fraction of it), on a carrier with the normal loop and without one"""
    for mdl, vals in ((15, (-1000, -1023, -1024, -1025, -512, 512, 1000, 1023, 1024, -2048, 2047, -3000, 3000)),
                      (13, (-4096, -3000, 4095, 3000)), (12, (-8191, 8191, -12345, 12345))):
        for v in vals:
            for loop in (1, 0):
                mod = slot_regs(DCT2 + 32 * DC2_VALUES.index(v), 0, 16, disdl=0, sdir=1) if v in DC2_VALUES else None
                if mod is None: continue
                car = slot_regs(RAMP, 0, 256, loop=loop, mdl=mdl, mdxsl=0x1F, mdysl=0x1F, fns=0, oct_=10, sdir=1)
                b.note({1: mod, 2: car}, 600, 200, f'FM8 dc={v} MDL={mdl} loop {loop}', dc=v, mdl=mdl)


@case
def latch(b):
    """registers written while a note plays: which take effect at once and which wait for the next key-on (the ramp
    shows the read point)"""
    def mid(label, changes, hold=2205):
        r = slot_regs(RAMP, 0, 256)
        t0 = b.t
        b.note({1: r}, hold * 2, 1102, label)
        # the changes go in at the middle of the note: the builder's writes for this note are moved after
        on = b.notes[-1]['on']
        for k, (off, v) in enumerate(changes):
            b.timed.append((on + hold + 2 * k, 0x20 + off, 2, v))
        b.timed.sort(key=lambda x: x[0])
    mid('SA to DC', [(0x00, (slot_regs(DC, 0, 256)[0])), (0x02, DC & 0xFFFF)])
    mid('SA low word only', [(0x02, (RAMP + 0x40) & 0xFFFF)])
    mid('LEA 256 to 128', [(0x06, 128)])
    mid('LSA 0 to 100', [(0x04, 100)])
    mid('PCM8B on', [(0x00, slot_regs(RAMP, 0, 256, pcm8=1)[0])])
    mid('LPCTL to alternating', [(0x00, slot_regs(RAMP, 0, 256, loop=3)[0])])
    mid('LPCTL off', [(0x00, slot_regs(RAMP, 0, 256, loop=0)[0])])


@case
def fm(b):
    """modulation: slot 2 modulated by slot 1 (both 1K sines) at MDL 5..11, both inputs, newest and previous
    generation; slot 3 fed back on itself"""
    for mdl in (6, 8, 9, 10, 11):
        for gen in (0x1F, 0x3F):
            mod = slot_regs(SIN1K, 1024, 2048, oct_=2, disdl=0)
            car = slot_regs(SIN1K, 1024, 2048, oct_=1, mdl=mdl, mdxsl=gen, mdysl=gen)
            b.note({1: mod, 2: car}, 13230, 2205, f'FM MDL={mdl} gen={gen:02X}', mdl=mdl)
    for mdl in (6, 8, 10):
        b.note({3: slot_regs(SIN1K, 1024, 2048, oct_=1, mdl=mdl, mdxsl=0x20, mdysl=0x00)}, 13230, 2205,
               f'feedback MDL={mdl}', mdl=mdl)


@case
def noise(b):
    """the noise generator: SSCTL 1 with SDIR (the output is the noise word itself) on slots 1, 2, 17 and 31, with the
    level path (TL 0, TL 40) and 8-bit; the amplitude LFO's noise (DC wave, ALFOS 7) at LFO frequencies 31, 28, 16, 0;
    the pitch LFO's noise on the ramp (SDIR: the read point shows), PLFOS 7 and 3. A stopped slot with SSCTL 1 keeps
    putting out noise at the lowest level (with SDIR: the noise itself): after each such note SSCTL goes back to 0, the
    first one after a wait of 1,500 samples (what a stopped slot does)"""
    def off(s, r, wait=0):
        b.t += wait
        b.write(s * 0x20, r[0] & ~0x0180 & 0xFFFF)
    for s in (1, 2, 17, 31):
        r = slot_regs(DC, 0, 256, ssctl=1, sdir=1)
        b.note({s: r}, 2048, 441, f'SSCTL=1 SDIR slot {s}')
        off(s, r, 1500 if s == 1 else 0)
    for tl in (0, 40):
        r = slot_regs(DC, 0, 256, ssctl=1, tl=tl)
        b.note({1: r}, 2048, 441, f'SSCTL=1 TL {tl}')
        off(1, r, 1500 if tl == 0 else 0)
    r = slot_regs(SIN8, 0, 64, pcm8=1, ssctl=1, sdir=1)
    b.note({1: r}, 2048, 441, 'SSCTL=1 8-bit SDIR')
    off(1, r)
    b.t += 441
    for f in (31, 28, 16, 0):
        b.note({1: slot_regs(DC, 0, 256, lfof=f, alfows=3, alfos=7)}, 4410, 441, f'ALFO noise f={f}')
    b.note({1: slot_regs(DC, 0, 256, lfof=28, alfows=3, alfos=4)}, 4410, 441, 'ALFO noise f=28 s=4')
    for f, sv in ((31, 7), (28, 7), (16, 7), (28, 3)):
        b.note({1: slot_regs(RAMP, 0, 256, lfof=f, plfows=3, plfos=sv, sdir=1)}, 4410, 441, f'PLFO noise f={f} s={sv}')


@case
def loopend(b):
    """a sample without a loop (LPCTL 0) running out while the slot is keyed on: what the slot puts out after its end,
    through SBCTL (0-3), with the amplitude LFO's noise, with SDIR, and on through the release; and an end long before
    the key-off with a decay running"""
    for sb in (0, 1, 2, 3):
        b.note({1: slot_regs(DC, 0, 256, loop=0, sbctl=sb)}, 2000, 1500, f'loop off SBCTL={sb}')
    b.note({1: slot_regs(DC, 0, 256, loop=0, sbctl=1, tl=40)}, 2000, 1500, 'loop off SBCTL=1 TL 40')
    b.note({1: slot_regs(DC, 0, 256, loop=0, sbctl=1, lfof=0, alfows=3, alfos=7)}, 2000, 1500, 'loop off SBCTL=1 ALFO noise')
    b.note({1: slot_regs(DC, 0, 256, loop=0, sbctl=1, d1r=14, dl=31, rr=14)}, 4000, 4000, 'loop off SBCTL=1 decay, slow release')
    b.note({1: slot_regs(DC, 0, 256, loop=0, sbctl=1, sdir=1)}, 2000, 1500, 'loop off SBCTL=1 SDIR')
    b.note({1: slot_regs(RAMP, 0, 256, loop=0, sbctl=0, oct_=3)}, 2000, 1500, 'loop off ramp OCT 3')


FRAMES = os.environ.get('SCSP_FRAMES')      # a JSON list of the reference's frame ends (samples) for the state: fb


@case
def fb(b):
    """FM's inputs as the chip holds them, seen through the reference's state at its frame ends (beetle_ref.py
    --state-trace: the sound stack, the slots' envelopes and read points; SCSP_FRAMES lists where the frames end for
    the state, from an earlier run): each set-up keyed on 48 times, each time k samples (k = -1..46) before a frame
    end, so the state shows the note's first samples one by one. A sine modulating a ramp carrier (SDIR: its read point
    shows); a slot fed back on itself (sine, MDL 6 and 10; ramp with SDIR, MDL 5)"""
    ends = json.load(open(FRAMES))
    mod = slot_regs(SIN1K, 1024, 2048, oct_=2, disdl=0)
    sets = [('sine mod MDL 6 on ramp', {1: mod, 2: slot_regs(RAMP, 0, 256, fns=0, oct_=10, mdl=6, mdxsl=0x1F, mdysl=0x1F,
                                                                sdir=1)}),
            ('feedback MDL 6 sine', {3: slot_regs(SIN1K, 1024, 2048, oct_=1, mdl=6, mdxsl=0x20, mdysl=0x00)}),
            ('feedback MDL 10 sine', {3: slot_regs(SIN1K, 1024, 2048, oct_=1, mdl=10, mdxsl=0x20, mdysl=0x00)}),
            ('feedback MDL 5 ramp SDIR', {3: slot_regs(RAMP, 0, 256, fns=0, oct_=10, mdl=5, mdxsl=0x20, mdysl=0x00,
                                                       sdir=1)})]
    e = 0
    for label, slots in sets:
        for k in range(-1, 47):
            # the key-on at model time T affects model sample T; the reference's state after S samples is the
            # model's after S - 1: k samples into the note when T = S - 1 - k
            while True:
                S = ends[e]; e += 2
                T = S - 1 - k
                if T - 24 * len(slots) >= b.t + 4: break
            b.t = T - 24 * len(slots)
            b.note(slots, 400, 0, f'{label} k={k}', k=k, frame_end=S)
            assert b.notes[-1]['on'] == T, (b.notes[-1]['on'], T)


@case
def stop(b):
    """where a slot's read point stops when its release ends: a ramp moving 1/64 of a sample a sample on slots 4-31,
    held 100-106 samples, released at rates 31, 30, 28 and 24; the stopped read points are compared in the frame-end
    states (beetle_ref.py --state-trace), after the last note"""
    sl = 4
    for rr in (31, 30, 28, 24):
        for h in range(100, 107):
            b.note({sl: slot_regs(RAMP, 0, 256, fns=0, oct_=10, rr=rr)}, h, 2100, f'stop RR={rr} hold {h} slot {sl}',
                   rr=rr, held=h)
            sl += 1
    b.t += 2000


@case
def polyphony(b):
    """several slots together: 8 sines at different pitches, pans and levels, staggered"""
    slots = {}
    for i in range(8):
        slots[4 + i] = slot_regs(SIN64, 64, 128, oct_=(i % 3) - 1 & 15, fns=97 * i, tl=8 * i, dipan=(3 * i) & 31,
                                 ar=31 - i, d1r=8 + i, dl=20)
    b.note(slots, 44100, 4410, '8 slots')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('state'); ap.add_argument('--only')
    a = ap.parse_args()
    blob = K.state_blob(a.state)
    ram, regs = K.state_sound(blob)
    ram = bytearray(ram)
    ram[WAVE_AT:WAVE_AT + 0x10000] = waves()
    names = a.only.split(',') if a.only else [n for n in CASES if n != 'fb' or FRAMES]   # fb needs SCSP_FRAMES
    for name in names:
        b = Builder()
        CASES[name](b)
        timed = [(i + 1, ad, n, v) for i, (ad, n, v) in enumerate(K.init_writes(regs))] + b.timed
        recs = K.spread(timed, 1)
        d = K.write_case('u_' + name, os.path.abspath(a.state), bytes(ram), regs, recs, b.t,
                         {'kind': 'unit', 'doc': CASES[name].__doc__, 'counter': K.state_counter(blob),
                          'lfsr': K.state_lfsr(blob)})
        json.dump(b.notes, open(os.path.join(d, 'notes.json'), 'w'), indent=1)
        print(f'u_{name}: {len(b.notes)} notes, {b.t / K.RATE:.1f} s, {len(recs)} writes -> {d}')


if __name__ == '__main__':
    main()
