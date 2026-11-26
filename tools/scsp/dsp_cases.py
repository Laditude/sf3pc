"""Effect cases for the SCSP model (stage 2): the effect DSP in the chip, heard through the effect returns. Our own
waveforms (unit_cases.py) go through the input mixer (ISEL, IMXL) into small programs of ours (pass-through, delay
line, coefficients) and the game's own DSP program (DELAY.EXB from SOUND.DAT, as the state's sound RAM holds it),
and come back through EFSDL/EFPAN; the direct sends are off unless a note says otherwise.

    python tools/scsp/dsp_cases.py STATE [--only NAME,...]

Writes Work/sf3pc/scsp/cases/e_<name>/ (scsp_case.py; meta "dsp": the DSP starts cleared on both sides, MDEC_CT 0) and
notes.json. The DSP's state-level tests are dsp_ref.py's.
"""
import os, sys, json, struct, argparse
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import scsp_case as K
import unit_cases as U
from dsp_ref import ins

RING_RBP, RING_RBL = 0x20, 2            # the ring for our programs: 0x40000, 32K words (below the test waveforms)
GAME_EXB = 0x4E040                      # DELAY.EXB in sound RAM (SOUND.DAT's first area, S3)
GAME_RBP, GAME_RBL = 0x1F, 2            # where the driver puts its ring (SOUND.ENV's work area 0x3E000, header RBL 2)


class Builder(U.Builder):
    def __init__(self):
        U.Builder.__init__(self)
        self.t += 32 * K.GAP                    # init_writes_dsp's IMXL writes
        self.ring = (RING_RBP, RING_RBL)

    def program(self, steps, coef=(), madrs=(), rbp=RING_RBP, rbl=RING_RBL):
        """the DSP's ring, constants and program by register writes (13-bit COEF values); zero steps are not written
        (the program area starts cleared)"""
        self.write(0x402, (rbl & 3) << 7 | (rbp & 0x7F))
        self.ring = (rbp, rbl)
        for i, c in enumerate(coef):
            if c: self.write(0x700 + 2 * i, (c << 3) & 0xFFF8)
        for i, m in enumerate(madrs):
            if m: self.write(0x780 + 2 * i, m)
        for i, x in enumerate(steps):
            for k in range(4):
                w = (x >> (48 - 16 * k)) & 0xFFFF
                if w: self.write(0x800 + 8 * i + 2 * k, w)

    def returns(self, efsdl, efpan, n=16):
        """EFSDL/EFPAN for EFREG 0..n-1 (slot i's +0x17), as byte writes (the direct send's byte untouched)"""
        for i in range(n):
            self.timed.append((self.t, i * 0x20 + 0x17, 1, (efsdl[i] & 7) << 5 | (efpan[i] & 31))); self.t += K.GAP


def sr(**k):
    """a slot's registers for an effect note: direct send off unless given"""
    k.setdefault('disdl', 0)
    return U.slot_regs(**k)


# pass-through: INPUTS (MIXS k) times -4096 is -INPUTS exactly; TEMP keeps it; B = -TEMP gives INPUTS back; EFREG = its
# top 16 bits (MIXS k >> 4: the slot's output when IMXL is 7)
def pass_steps(mixs, efreg, temp):
    return [ins(xsel=1, ira=0x20 + mixs, ysel=1, coef=0, zero=1),
            ins(twt=1, twa=temp),
            ins(tra=temp, negb=1),
            ins(ewt=1, ewa=efreg)]


CASES = {}


def case(f):
    CASES[f.__name__] = f
    return f


@case
def pass_(b):
    """the input mixer and the returns: a slot into MIXS 0 (ISEL 0) at IMXL 7..1, through the pass-through program
    to EFREG 0, back through slot 0's EFSDL/EFPAN; MIXS 1 to EFREG 1 through slot 1's; two slots summed; the direct
    send and the effect path together (their relative timing)"""
    b.program(pass_steps(0, 0, 0) + pass_steps(1, 1, 1), coef=[0x1000])
    b.returns([7] * 16, [0] * 16)
    for imxl in (7, 6, 5, 3, 1):
        b.note({20: sr(sa=U.SIN64, lsa=64, lea=128, isel=0, imxl=imxl)}, 4410, 1102, f'IMXL={imxl} sine', imxl=imxl)
        b.note({20: sr(sa=U.DC, lsa=0, lea=256, isel=0, imxl=imxl)}, 2205, 1102, f'IMXL={imxl} DC', imxl=imxl)
    b.note({20: sr(sa=U.SIN64, lsa=64, lea=128, isel=1, imxl=7)}, 4410, 1102, 'ISEL=1 (EFREG 1)')
    b.note({20: sr(sa=U.DC, lsa=0, lea=256, isel=0, imxl=7), 21: sr(sa=U.DC, lsa=0, lea=256, isel=0, imxl=7)}, 2205, 1102,
           'two slots into MIXS 0 (sum past 16 bits)')
    b.note({20: sr(sa=U.SIN64, lsa=64, lea=128, isel=0, imxl=7, disdl=7)}, 4410, 1102, 'direct + effect')
    b.note({20: sr(sa=U.RAMP, lsa=0, lea=256, isel=0, imxl=7, fns=300, oct_=15)}, 4410, 1102, 'ramp, interpolated')
    for sdl, pan in ((7, 0x1F), (7, 0x0F), (5, 0), (3, 0x14), (1, 0)):
        b.returns([sdl] * 16, [pan] * 16)
        b.note({20: sr(sa=U.SIN64, lsa=64, lea=128, isel=0, imxl=7)}, 2205, 1102, f'EFSDL={sdl} EFPAN={pan:02X}')


@case
def delay(b):
    """a delay line through the ring buffer: MIXS 0 written each sample (floating point, and NOFL), read back 1000
    samples later to EFREG 0 (and 1); an echo with feedback 1/2 on EFREG 2"""
    st = [ins(xsel=1, ira=0x20, ysel=1, coef=0, zero=1),      # ACC = -in
          ins(twt=1, twa=0),
          ins(tra=0, negb=1),                                  # ACC = in
          ins(mwt=1, masa=0),                                  # ring[MADRS 0 + MDEC] = in (float)
          ins(mrd=1, masa=1),                                  # read MADRS 1 + MDEC: written 1000 samples ago
          ins(),
          ins(iwt=1, iwa=0),
          ins(xsel=1, ira=0, ysel=1, coef=0, zero=1),          # ACC = -MEMS 0
          ins(twt=1, twa=1),
          ins(tra=1, negb=1),
          ins(ewt=1, ewa=0),                                   # EFREG 0 = the delayed input
          # the same with NOFL, MADRS 2 / 3
          ins(tra=0, negb=1),
          ins(mwt=1, masa=2, nofl=1),
          ins(mrd=1, masa=3, nofl=1),
          ins(),
          ins(iwt=1, iwa=1),
          ins(xsel=1, ira=1, ysel=1, coef=0, zero=1),
          ins(twt=1, twa=2),
          ins(tra=2, negb=1),
          ins(ewt=1, ewa=1),
          # echo: out = in + 1/2 * ring[d]; ring[0] = out
          ins(mrd=1, masa=5),
          ins(),
          ins(iwt=1, iwa=2),
          ins(xsel=1, ira=2, ysel=1, coef=1, tra=0, negb=1),   # ACC = MEMS 2 * 1/2 + in
          ins(mwt=1, masa=4, shift=0),
          ins(ewt=1, ewa=2)]
    b.program(st, coef=[0x1000, 0x0800], madrs=[0, 1000, 0x4000, 0x4000 + 700, 0x2000, 0x2000 + 1500])
    b.returns([7, 7, 7] + [0] * 13, [0x1F, 0x0F, 0] + [0] * 13)
    b.note({20: sr(sa=U.SIN64, lsa=64, lea=128, isel=0, imxl=7)}, 4410, 3308, 'sine')
    b.note({20: sr(sa=U.SIN64, lsa=64, lea=128, isel=0, imxl=7, tl=40)}, 4410, 3308, 'sine TL 40 (float steps)')
    b.note({20: sr(sa=U.NOISE, lsa=0, lea=4096, isel=0, imxl=7)}, 4410, 3308, 'noise')
    b.note({20: sr(sa=U.RAMP, lsa=0, lea=256, isel=0, imxl=7, fns=100, oct_=14)}, 4410, 3308, 'slow ramp')
    b.note({20: sr(sa=U.DC, lsa=0, lea=256, isel=0, imxl=7, ar=31, rr=14)}, 2205, 22050, 'DC with a slow release')


@case
def arith(b):
    """coefficients and the shifter on the effect path: Y from COEF (positive, negative, small), the doubled and
    saturated shifts, Y_REG and FRC_REG as multipliers, a loud input"""
    st = []
    # EFREG 0: in * COEF 2 (0.7), EFREG 1: in * COEF 3 (-0.3), shift 1 (doubled, saturated)
    st += [ins(xsel=1, ira=0x20, ysel=1, coef=2, zero=1), ins(ewt=1, ewa=0)]
    st += [ins(xsel=1, ira=0x20, ysel=1, coef=3, zero=1), ins(ewt=1, ewa=1, shift=1)]
    # EFREG 2: in * Y_REG[23:11] of itself (a square), EFREG 3: in * FRC_REG (in's bits 23-11, from the shifter)
    st += [ins(ira=0x20, yrl=1), ins(xsel=1, ira=0x20, ysel=2, zero=1), ins(ewt=1, ewa=2, shift=1)]
    st += [ins(xsel=1, ira=0x20, ysel=1, coef=4, zero=1), ins(frcl=1), ins(xsel=1, ira=0x20, ysel=0, zero=1),
           ins(ewt=1, ewa=3, shift=2)]
    b.program(st, coef=[0, 0, 0x0B33, 0x1B33, 0x0FFF])
    b.returns([7, 7, 7, 7] + [0] * 12, [0x1F, 0x0F, 0x1F, 0x0F] + [0] * 12)
    b.note({20: sr(sa=U.SIN64, lsa=64, lea=128, isel=0, imxl=7)}, 4410, 1102, 'sine')
    b.note({20: sr(sa=U.SIN64, lsa=64, lea=128, isel=0, imxl=7, tl=24)}, 4410, 1102, 'sine TL 24')
    b.note({20: sr(sa=U.NOISE, lsa=0, lea=4096, isel=0, imxl=7)}, 4410, 1102, 'noise')
    b.note({20: sr(sa=U.DC, lsa=0, lea=256, isel=0, imxl=7)}, 2205, 1102, 'DC')


def game_program(ram):
    """DELAY.EXB from the state's sound RAM: (COEF 13-bit, MADRS, MPRO as 64-bit steps)"""
    body = ram[GAME_EXB + 0x40:GAME_EXB + 0x540]
    coef = [c >> 3 for c in struct.unpack('>64H', body[0:0x80])]
    madrs = list(struct.unpack('>32H', body[0x80:0xC0]))
    mpro = list(struct.unpack('>128Q', body[0x100:0x500]))
    return coef, madrs, mpro


GAME = {}


@case
def game(b):
    """the game's DSP program (DELAY.EXB, the one effect program of S1-S3 and the PD) on our waveforms: tones into
    MIXS 0 and 1 (its two inputs), its outputs EFREG 0 and 1 back left and right; the bank's coefficients, then
    COEF 20 and 22 (0 in the bank, the driver's levels) set"""
    coef, madrs, mpro = GAME['program']
    b.program(mpro, coef=coef, madrs=madrs, rbp=GAME_RBP, rbl=GAME_RBL)
    b.returns([7, 7] + [0] * 14, [0x1F, 0x0F] + [0] * 14)
    def notes(tag):
        b.note({20: sr(sa=U.SIN64, lsa=64, lea=128, isel=0, imxl=7)}, 4410, 26460, f'{tag} sine into MIXS 0')
        b.note({20: sr(sa=U.NOISE, lsa=0, lea=4096, isel=1, imxl=6)}, 2205, 26460, f'{tag} noise into MIXS 1')
        b.note({20: sr(sa=U.SIN64, lsa=64, lea=128, isel=0, imxl=5, fns=300), 21: sr(sa=U.RAMP, lsa=0, lea=256, isel=1,
               imxl=7, fns=500, oct_=15, disdl=5)}, 8820, 26460, f'{tag} both, direct too')
    notes('bank')
    for i, v in ((20, 0x0C00), (22, 0x0A00)):
        b.write(0x700 + 2 * i, v << 3)
    notes('COEF 20/22 set')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('state'); ap.add_argument('--only')
    a = ap.parse_args()
    blob = K.state_blob(a.state)
    ram, regs = K.state_sound(blob)
    GAME['program'] = game_program(ram)
    ram = bytearray(ram)
    ram[U.WAVE_AT:U.WAVE_AT + 0x10000] = U.waves()
    names = a.only.split(',') if a.only else list(CASES)
    for name in names:
        b = Builder()
        CASES[name](b)
        rbp, rbl = b.ring
        r2 = bytearray(regs); struct.pack_into('>H', r2, 0x402, rbl << 7 | rbp)
        case_ram = K.ring_fill(bytes(ram), bytes(r2))
        timed = [(i + 1, ad, n, v) for i, (ad, n, v) in enumerate(K.init_writes_dsp(regs, False))] + sorted(b.timed, key=lambda x: x[0])
        recs = K.spread(timed, 1)
        d = K.write_case('e_' + name.rstrip('_'), os.path.abspath(a.state), case_ram, K.imxl_off(regs), recs, b.t,
                         {'kind': 'unit', 'doc': CASES[name].__doc__, 'counter': K.state_counter(blob),
                          'dsp': {'mdec': 0, 'keep_program': False, 'imxl_off': True}})
        json.dump(b.notes, open(os.path.join(d, 'notes.json'), 'w'), indent=1)
        print(f'e_{name}: {len(b.notes)} notes, {b.t / K.RATE:.1f} s, {len(recs)} writes -> {d}')


if __name__ == '__main__':
    main()
