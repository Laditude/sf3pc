"""The reference side of the SCU DSP tests: a DSP program run in Beetle Saturn (headless, SF3Sync's libretro host,
used read-only) from a save state edited so that only the DSP runs.

    ref = Ref(BASE_STATE)                       # a state whose master SH-2 waits in a polling loop
    out = ref.run(prog, start_pc=0, data=..., regs=..., mem=[(addr, bytes)], frames=1)
    out['dsp'], out['mem']                      # the DSP's variables after the run; {region: {offset: word}} changed

The state edits (no emulator code is used or copied; the state is data):
- both SH-2s get SR.I = 15: the master stays in the polling loop it was saved in (a frame wait), the slave in its idle
  loop, so neither touches memory or the DSP (Ref.check() proves it: a control run changes no memory);
- the DSP's variables (program RAM, data RAM, registers, flags) are written in the SCU section, the DSP made running
  from start_pc (Beetle keeps the fetched instruction in DSP_NextInstr and the next fetch address in DSP.PC, as states
  saved mid-program show), and the scheduler's DSP event (MAIN event_times[3], idle = INT_MAX, 64 in running states)
  set so the run starts at once;
- memory the case needs is written into work RAM-H/L, the cartridge RAM or VDP1 VRAM.
"""
import os, sys, struct
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import beetle_dsp as B

PROJECT = os.path.normpath(os.path.join(HERE, '..', '..', '..', '..'))
SF3SYNC = os.environ.get('SF3SYNC_ROOT', os.path.join(PROJECT, 'SF3Sync', 'sf3sync'))
sys.path.insert(0, os.path.join(SF3SYNC, 'emu'))
CUE_S3JP = os.path.join(PROJECT, 'SF3Sync', 'Shining Force III - Scenario 3 - Hyouheki no Jashinguu (Japan).cue')
CUE_S3 = os.path.join(PROJECT, 'SF3Sync', 'GS-9203_V1.001.cue')
DSP_EVENT = 3                                   # MAIN event_times index of the DSP (idle INT_MAX, running 64)
REGIONS = ('wramh', 'wraml', 'cart', 'vdp1')
REGION_BASE = {'wramh': 0x06000000, 'wraml': 0x00200000, 'cart': 0x02400000, 'vdp1': 0x05C00000}

REG_VARS = {  # case register names -> the state's variables
    'ac': 'DSP.AC.T', 'p': 'DSP.P.T', 'rx': 'DSP.RX', 'ry': 'DSP.RY', 'ra0': 'DSP.RAO', 'wa0': 'DSP.WAO',
    'lop': 'DSP.LOP', 'top': 'DSP.TOP', 'ct': 'DSP.CT', 'z': 'DSP.FlagZ', 's': 'DSP.FlagS', 'v': 'DSP.FlagV',
    'c': 'DSP.FlagC', 'e': 'DSP.FlagEnd', 'ra': 'DSP.RA'}


def _g(blob, secs, sec, var, fmt):
    return struct.unpack_from(fmt, blob, secs[sec][var][0])


def _s(blob, secs, sec, var, fmt, *v):
    struct.pack_into(fmt, blob, secs[sec][var][0], *v)


def freeze_cpus(blob, secs):
    for cpu in ('SH2-M', 'SH2-S'):
        sr = _g(blob, secs, cpu, 'CtrlRegs', '<I')[0]
        _s(blob, secs, cpu, 'CtrlRegs', '<I', sr | 0xF0)


def set_dsp_event(blob, secs, t):
    et = list(_g(blob, secs, 'MAIN', 'event_times', '<11i'))
    et[DSP_EVENT] = t
    order = sorted(range(11), key=lambda i: (et[i], i))
    _s(blob, secs, 'MAIN', 'event_times', '<11i', *et)
    o = secs['MAIN']['event_order'][0]
    blob[o:o + 11] = bytes(i + 1 for i in order)
    _s(blob, secs, 'MAIN', 'next_event_ts', '<i', min(et))


def start_dsp(blob, secs, start_pc, prog=None):
    prog = prog if prog is not None else B.dsp_vars(blob, secs)['DSP_ProgRAM']
    B.set_dsp_vars(blob, {'DSP.State': 1, 'DSP.PC': (start_pc + 1) & 0xFF, 'DSP_NextInstr': prog[start_pc & 0xFF],
                          'DSP_NextInstrLooped': 0, 'DSP.CycleCounter': 0, 'DSP.T0_Until': 0}, secs)
    set_dsp_event(blob, secs, 64)


def regions(blob, secs=None):
    secs = secs or B.sections(blob)
    return {r: B.region_bytes(blob, r, secs) for r in REGIONS if r != 'cart' or 'CART_EXTRAM' in secs}


def mem_diff(before, after):
    """{region: {byte offset: (old word, new word)}} for the 32-bit words that changed"""
    out = {}
    for r in REGIONS:
        if r not in before or r not in after: continue
        a, b = before[r], after[r]
        if a == b: continue
        m = {}
        for blk in range(0, len(a), 4096):
            if a[blk:blk + 4096] == b[blk:blk + 4096]: continue
            for o in range(blk, min(blk + 4096, len(a)), 4):
                if a[o:o + 4] != b[o:o + 4]:
                    m[o] = (int.from_bytes(a[o:o + 4], 'big'), int.from_bytes(b[o:o + 4], 'big'))
        out[r] = m
    return out


class Ref:
    def __init__(self, base_state, cue=CUE_S3JP, core=None, cart=True):
        import libretro_host as LH
        self.base = bytearray(B.read_state(base_state))
        self.secs = B.sections(self.base)
        freeze_cpus(self.base, self.secs)
        opts = None if cart else {'beetle_saturn_cart': 'None'}       # for states saved without the RAM cartridge
        self.h = LH.Host(core, options=opts) if core else LH.Host(options=opts)
        self.h.load_game(cue)

    def check(self, frames=2):
        """a control run: the frozen CPUs change no memory (returns the changed words, which should be none)"""
        before = regions(self.base, self.secs)
        self.h.load_state(bytes(self.base))
        self.h.run(frames)
        out = self.h.state_bytes()
        return mem_diff(before, regions(out))

    def prepare(self, prog, start_pc=0, data=None, regs=None, mem=(), blob=None):
        blob = bytearray(blob if blob is not None else self.base)
        secs = B.sections(blob)
        vals = {}
        if prog is not None:
            prog = list(prog) + [0xF0000000] * (256 - len(prog))
            vals['DSP_ProgRAM'] = prog
            vals['DSP.PRAMDMABuf'] = [0] * 256
            vals['DSP.PRAMDMABufCount'] = 0
        if data is not None:
            vals['&DSP.DataRAM[0][0]'] = [w for bank in data for w in bank]
        for k, v in (regs or {}).items():
            vals[REG_VARS[k]] = v
        B.set_dsp_vars(blob, vals, secs)
        for addr, b in mem:
            B.mem_write(blob, addr, b, secs)
        start_dsp(blob, secs, start_pc, prog)
        return blob

    def run_blob(self, blob, frames=1, until_stopped=False, max_frames=8):
        secs = B.sections(blob)
        before = regions(blob, secs)
        self.h.load_state(bytes(blob))
        n = 0
        while True:
            self.h.run(1); n += 1
            out = self.h.state_bytes()
            so = B.sections(out)
            v = B.dsp_vars(out, so)
            if n >= frames and (not until_stopped or not v['DSP.State'] or n >= max_frames): break
        return {'dsp': v, 'mem': mem_diff(before, regions(out, so)), 'frames': n, 'blob': out}

    def run(self, prog, start_pc=0, data=None, regs=None, mem=(), frames=1):
        return self.run_blob(self.prepare(prog, start_pc, data, regs, mem), frames)
