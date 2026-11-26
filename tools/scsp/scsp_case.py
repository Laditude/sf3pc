"""SCSP model tests (runtime/audio/scsp, docs in the module's header): what the tools share.

A test case is a folder (under Work/sf3pc/scsp/cases, never in the repository: it holds sound RAM from the player's
own disc) with:
  meta.json      the Beetle state it starts from, its length in samples, notes
  ram.bin        sound RAM at the start (512 KB, Saturn byte order): the state's, plus the case's patches
  regs.bin       the chip's registers at the start (0x1000 bytes, big-endian words): the state's slot registers and
                 the common ones the slots use (MVOL, MEM4MB, DAC18B, RBP, RBL), and the effect DSP's program and
                 constants (COEF, MADRS, MPRO at 0x700-0xBFF, from the state's DSP)
  meta.json "dsp" (effect cases, stage 2): {"mdec": MDEC_CT at the start, "keep_program": the state's DSP program
                 runs from the start (else COEF, MADRS and MPRO start cleared)}; both sides start with TEMP, MEMS,
                 MIXS, EFREG and the DSP's pipeline cleared (beetle_ref.py patches the state, scsp_replay starts so)
  meta.json "slots", "lfsr", "counter": the reference's slots' running state, its noise generator and its sample
                 count at the state (scsp_replay starts the model from them and makes one sample of its own first: the
                 model's sample 0 is the reference's sample 1)
  timeline.bin   the register writes, one per record: <u32 sample> <u16 address | 0x1000 for a byte write> <u16 value>
                 (little-endian), samples strictly increasing; both the reference (tools/scsp/beetle_ref.py) and the
                 model (scsp_replay) apply record k during sample tick t_k
The reference is Beetle's output for the same writes, played by our own 68000 program (player68k.S) in place of the
sound driver; the model's output comes from scsp_replay. tools/scsp/compare.py measures the difference.
"""
import os, sys, json, struct

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
ROOT = os.path.normpath(os.environ.get('SF3SYNC_ROOT', os.path.join(REPO, '..', 'SF3Sync', 'sf3sync')))
PROJECT = os.path.normpath(os.path.join(ROOT, '..', '..'))
WORK = os.environ.get('SF3_WORK', os.path.join(PROJECT, 'Work'))
CASES = os.environ.get('SCSP_CASES', os.path.join(WORK, 'sf3pc', 'scsp', 'cases'))     # SCSP_CASES: another folder
BUILD = os.environ.get('SCSP_BUILD', os.path.join(WORK, 'sf3pc', 'scsp', 'build'))      # build.py's output
CUE = os.path.join(PROJECT, 'SF3Sync', 'GS-9203_V1.001.cue')            # Scenario 3, the states' disc
sys.path.insert(0, os.path.join(ROOT, 'emu'))
sys.path.insert(0, os.path.join(ROOT, 'tools'))
sys.path.insert(0, os.path.join(ROOT, 'tools', 'drv68k'))

SND_RAM = 0x25A00000
RAM_SIZE = 0x80000
RATE = 44100
INIT_WAIT = 11025            # samples of silence after the set-up writes, before the case's own writes


def state_blob(path):
    import state_patch
    return state_patch.load_blob(path)


def state_sound(blob):
    """(sound RAM 512 KB, the register image 0x1000 bytes big-endian) from a Beetle state"""
    import state_patch
    offs = state_patch.offsets(blob)
    ram = state_patch.read(blob, SND_RAM, RAM_SIZE, offs)
    regs = bytearray(0x1000)
    o, n = offs[('SCSP', 'SlotRegs')]
    w = struct.unpack('<512H', blob[o:o + 1024])
    for s in range(32):
        for k in range(12):
            struct.pack_into('>H', regs, s * 0x20 + 2 * k, w[s * 16 + k])
    g = lambda v: blob[offs[('SCSP', v)][0]:offs[('SCSP', v)][0] + offs[('SCSP', v)][1]]
    mvol, dac18, mem4 = g('MVOL')[0], g('DAC18bit')[0], g('Mem4Mb')[0]
    struct.pack_into('>H', regs, 0x400, (mem4 & 1) << 9 | (dac18 & 1) << 8 | (mvol & 15))
    struct.pack_into('>H', regs, 0x402, (g('RBL')[0] & 3) << 7 | (g('RBP')[0] & 0x7F))
    # the effect DSP's program and constants (Beetle keeps COEF as its 13 bits, MPRO as 64-bit words)
    coef = struct.unpack('<64H', g('DSP.COEF'))
    for i, c in enumerate(coef): struct.pack_into('>H', regs, 0x700 + 2 * i, (c << 3) & 0xFFF8)
    madrs = struct.unpack('<32H', g('DSP.MADRS'))
    for i, m in enumerate(madrs): struct.pack_into('>H', regs, 0x780 + 2 * i, m)
    mpro = struct.unpack('<128Q', g('DSP.MPROG'))
    for i, x in enumerate(mpro): struct.pack_into('>Q', regs, 0x800 + 8 * i, x)
    return bytes(ram), bytes(regs)


# the effect DSP's variables in a Beetle state cleared for an effect case (beetle_ref.py); MDEC_CT set
DSP_CLEAR = ('DSP.TEMP', 'DSP.MEMS', 'DSP.MIXS', 'DSP.EFREG', 'DSP.INPUTS', 'DSP.SFT_REG', 'DSP.FRC_REG', 'DSP.Y_REG',
             'DSP.ADRS_REG', 'DSP.RWAddr', 'DSP.WritePending', 'DSP.WriteValue', 'DSP.ReadPending', 'DSP.ReadValue')
DSP_PROGRAM = ('DSP.MPROG', 'DSP.COEF', 'DSP.MADRS')


def ring_fill(ram, regs, word=0x6000):
    """sound RAM with the DSP's ring buffer (RBP, RBL in regs) filled with `word` (0x6000: zero in the ring's
    floating point, as the sound driver fills it), so neither side hears the state's old echoes"""
    v = reg16(regs, 0x402)
    base, n = (v & 0x7F) << 13, 0x4000 << ((v >> 7) & 3)
    ram = bytearray(ram)
    ram[base:base + n] = struct.pack('>H', word) * (n // 2)
    return bytes(ram)


def state_slots(blob):
    """the slots' running state in a Beetle state, for the model's start (scsp_replay: meta "slots"): per slot
    [playing, envelope phase, attenuation, read point, its 14-bit fraction, backwards, past the loop start, LFO step,
    LFO countdown]"""
    import state_patch
    offs = state_patch.offsets(blob)
    g = lambda v: blob[offs[('SCSP', v)][0]:offs[('SCSP', v)][0] + offs[('SCSP', v)][1]]
    pw = struct.unpack('<32I', g('Slots->PhaseWhacker')); ca = struct.unpack('<32H', g('Slots->CurrentAddr'))
    ph, il, ls, wf, lc = g('Slots->EnvPhase'), g('Slots->InLoop'), g('Slots->LoopSub'), g('Slots->WFAllowAccess'), g('Slots->LFOCounter')
    lv = struct.unpack('<32I', g('Slots->EnvLevel')); lt = struct.unpack('<32H', g('Slots->LFOTimeCounter'))
    return [[wf[s], ph[s], lv[s], ca[s], pw[s], ls[s], il[s], lc[s], lt[s]] for s in range(32)]


def state_counter(blob):
    """the reference's own sample counter at the state (its envelope steps follow it)"""
    import state_patch
    o, n = state_patch.offsets(blob)[('SCSP', 'GlobalCounter')]
    return struct.unpack('<I', blob[o:o + 4])[0]


def state_lfsr(blob):
    """the reference's noise generator at the state (scsp_replay starts the model's there: meta "lfsr")"""
    import state_patch
    o, n = state_patch.offsets(blob)[('SCSP', 'LFSR')]
    return struct.unpack('<I', blob[o:o + 4])[0]


def reg16(regs, a):
    return struct.unpack_from('>H', regs, a)[0]


def init_writes(regs):
    """the set-up both sides get first: every slot keyed off with the fastest release, the effect returns (EFSDL)
    off, the DSP's program cleared (stage 1 has no DSP: the reference's effect path is silenced instead) and its
    outputs zeroed, and every slot's LFO brought to one phase (its step countdown and position are the state's in
    the reference, 0 in the model): the fastest LFO frequency (period 1) for a while, so every countdown is at 1,
    then LFORE, then the state's LFO register again. Returns [(addr, size, value, extra wait after)]"""
    w = []
    for s in range(32):
        w.append((s * 0x20 + 0x12, 2, 0x7C00, 0))
    for s in range(32):
        b = s * 0x20
        w.append((b + 0x0A, 2, reg16(regs, b + 0x0A) | 0x1F, 0))
        w.append((b + 0x00, 2, reg16(regs, b + 0x00) & ~0x1800 & 0xFFFF, 0))
    w.append((0x000, 2, (reg16(regs, 0) & ~0x0800 & 0xFFFF) | 0x1000, 0))
    for s in range(32):
        w.append((s * 0x20 + 0x16, 2, reg16(regs, s * 0x20 + 0x16) & ~0x00E0 & 0xFFFF, 0))
    for a in range(0x800, 0xC00, 2): w.append((a, 2, 0, 0))
    for a in range(0xEC0, 0xEE0, 2): w.append((a, 2, 0, 0))
    for s in range(32):
        w.append((s * 0x20 + 0x12, 2, 0xFC00, 0))
    for s in range(32):
        w.append((s * 0x20 + 0x12, 2, reg16(regs, s * 0x20 + 0x12) & 0x7FFF, 0))
    return [x[:3] for x in w]


def init_writes_dsp(regs, keep_program):
    """the set-up for an effect case: as init_writes, but with keep_program the DSP's program is written as the state
    has it (regs.bin) instead of cleared, and at the end every slot's ISEL/IMXL is put back as the state has it: an
    effect case starts with IMXL 0 on every slot (imxl_off), so the state's own notes, playing in the reference until
    the set-up's key-offs end them, never reach the DSP's input (the model doesn't have them); the effect returns stay
    off until the case sets them. A dry case and an effect case of one song made the same way (bench_record.py --dsp,
    --muted) share one timeline"""
    out = []
    for a, n, v in init_writes(regs):
        if keep_program and 0x800 <= a < 0xC00: v = reg16(regs, a)
        out.append((a, n, v))
    for s in range(32):
        out.append((s * 0x20 + 0x14, 2, reg16(regs, s * 0x20 + 0x14)))
    return out


def imxl_off(regs):
    """regs.bin for an effect case: every slot's IMXL 0 (init_writes_dsp puts them back)"""
    r = bytearray(regs)
    for s in range(32):
        struct.pack_into('>H', r, s * 0x20 + 0x14, reg16(regs, s * 0x20 + 0x14) & ~7 & 0xFFFF)
    return bytes(r)


def init_count(meta):
    """how many of a case's first records are the set-up (init_writes, or init_writes_dsp)"""
    return len(init_writes(bytes(0x1000))) + (32 if meta.get('dsp', {}).get('imxl_off') else 0)


def dry(writes):
    """stage 1 compares the dry sound: writes that would turn an effect return on (EFSDL, slot +0x16 bits 7-5) are
    masked; the DSP's own registers (0x700-0xEFF) are left out"""
    out = []
    for a, n, v in writes:
        if 0x700 <= a < 0xF00: continue
        if a < 0x400 and (a & 0x1F) == 0x16 and n == 2: v &= ~0xE0
        if a < 0x400 and (a & 0x1F) == 0x17 and n == 1: v &= ~0xE0
        out.append((a, n, v))
    return out


GAP = 2      # samples between two writes: the 68000 program's write and its wait loop take more than one sample's
             # 256 cycles now and then (Beetle lost about one tick in 3,000 at one write a sample)


def spread(timed, start):
    """[(sample, addr, size, value)] -> records GAP samples apart at least: each write at its own sample or the first
    free one after, in order; long writes as two words"""
    recs, t_last = [], start - 1
    for t, a, n, v in timed:
        parts = [(a, 2, v >> 16), (a + 2, 2, v & 0xFFFF)] if n == 4 else [(a, n, v)]
        for pa, pn, pv in parts:
            t_last = max(t_last + GAP, t)
            recs.append((t_last, pa & 0xFFF, pn, pv & (0xFF if pn == 1 else 0xFFFF)))
    return recs


def write_case(name, state, ram, regs, recs, length, meta=None):
    d = os.path.join(CASES, name)
    os.makedirs(d, exist_ok=True)
    open(os.path.join(d, 'ram.bin'), 'wb').write(ram)
    open(os.path.join(d, 'regs.bin'), 'wb').write(regs)
    with open(os.path.join(d, 'timeline.bin'), 'wb') as f:
        for t, a, n, v in recs:
            f.write(struct.pack('<IHH', t, a | (0x1000 if n == 1 else 0), v))
    m = {'state': state, 'length': length, 'records': len(recs)}
    m.update(meta or {})
    if 'slots' not in m: m['slots'] = state_slots(state_blob(state))
    if 'lfsr' not in m: m['lfsr'] = state_lfsr(state_blob(state))
    json.dump(m, open(os.path.join(d, 'meta.json'), 'w'), indent=1)
    return d


def read_case(d):
    meta = json.load(open(os.path.join(d, 'meta.json')))
    raw = open(os.path.join(d, 'timeline.bin'), 'rb').read()
    recs = []
    for i in range(0, len(raw), 8):
        t, a, v = struct.unpack_from('<IHH', raw, i)
        recs.append((t, a & 0xFFF, 1 if a & 0x1000 else 2, v))
    return meta, recs


def read_wav(path):
    """(int16 stereo samples as a numpy array [n, 2], rate)"""
    import wave, numpy as np
    with wave.open(path, 'rb') as w:
        n, ch, rate = w.getnframes(), w.getnchannels(), w.getframerate()
        a = np.frombuffer(w.readframes(n), dtype='<i2').reshape(-1, ch)
    return a, rate


def write_wav(path, pcm_bytes, rate=RATE):
    import wave
    with wave.open(path, 'wb') as w:
        w.setnchannels(2); w.setsampwidth(2); w.setframerate(rate)
        w.writeframes(pcm_bytes)
