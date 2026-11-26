"""The reference side of an SCSP model test: a case's register writes played in Beetle (headless, the project's
libretro host) by our own 68000 program instead of the sound driver, and the output recorded.

    python -I tools/scsp/beetle_ref.py CASE_DIR [--refill 30] [--core DLL]

The case's Beetle state is loaded with: its sound RAM replaced by the case's ram.bin; tools/scsp/player68k.S
(assembled here with the project's m68k-elf toolchain) at 0x1000; the write stream in the ring 0x2000-0x9FFF; the
68000 at the program's start with interrupts masked. Every --refill frames the state is taken, the player's read
pointer (A0) read from it, the ring refilled behind it, and the state put back (seamless: the emulator's state is
complete at a frame's end). Writes CASE_DIR/beetle.wav (44.1 kHz stereo, from the state's load) and
CASE_DIR/beetle.json (ticks the player counted against samples recorded, so a lost tick would show).
"""
import os, sys, json, math, struct, argparse, subprocess, tempfile
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import scsp_case as K

TOOLBIN = os.environ.get('SF3_M68K_BIN', r'P:\sf3-toolchain\m68k-elf-14.2.0\bin')
MINGW_BIN = os.environ.get('SF3_MINGW_BIN', r'P:\sf3-toolchain\msys64\mingw64\bin')
PLAYER_AT, RING_LO, RING_HI = 0x1000, 0x2000, 0xA000
SAMPLES_PER_FRAME = 735.0                       # about: the run is sized from it, then trimmed to the case's length


def player_bin():
    env = dict(os.environ); env['PATH'] = MINGW_BIN + os.pathsep + TOOLBIN + os.pathsep + env['PATH']
    tmp = tempfile.mkdtemp(prefix='scsp_p68_')
    o, e, b = (os.path.join(tmp, x) for x in ('p.o', 'p.elf', 'p.bin'))
    for cmd in ([os.path.join(TOOLBIN, 'm68k-elf-as.exe'), '-m68000', os.path.join(HERE, 'player68k.S'), '-o', o],
                [os.path.join(TOOLBIN, 'm68k-elf-ld.exe'), f'-Ttext=0x{PLAYER_AT:X}', '-e', '_start', o, '-o', e],
                [os.path.join(TOOLBIN, 'm68k-elf-objcopy.exe'), '-O', 'binary', e, b]):
        r = subprocess.run(cmd, capture_output=True, text=True, env=env)
        if r.returncode: raise SystemExit(r.stdout + r.stderr)
    return open(b, 'rb').read()


def units(recs, length):
    """the stream as units: ('w', addr|flags, value) and ('t', ticks) (a wait); the last waits up to length"""
    out, cur = [], 0
    for t, a, n, v in recs:
        d = t - cur
        if d < 0: raise SystemExit('the timeline is not increasing')
        while d > 0:
            k = min(d, 0x7FFE); out.append(('t', k)); d -= k     # 0x7FFF would read as the end marker
        cur = t
        out.append(('w', a | (0x1000 if n == 1 else 0), v))
    d = length - cur
    while d > 0:
        k = min(d, 0x7FFE); out.append(('t', k)); d -= k
    return out


class Ring:
    """the stream's placement in the ring; addr[i] is unit i's ring address"""
    def __init__(self, us):
        self.us, self.addr, self.pos, self.n = us, [], RING_LO, 0

    def fill(self, limit_bytes):
        """place units while they fit in limit_bytes (plus the end marker); returns [(address, bytes)]"""
        out, used = [], 0
        while self.n < len(self.us):
            u = self.us[self.n]
            data = struct.pack('>H', 0x8000 | u[1]) if u[0] == 't' else struct.pack('>HH', u[1], u[2])
            pad = b''
            if self.pos + len(data) > RING_HI: pad = struct.pack('>H', 0x8000) if self.pos < RING_HI else b''
            need = len(pad) + len(data) + 2
            if used + need > limit_bytes: break
            if pad or self.pos >= RING_HI:
                if pad: out.append((self.pos, pad))
                self.pos = RING_LO
            self.addr.append(self.pos)
            out.append((self.pos, data))
            self.pos += len(data); used += len(pad) + len(data); self.n += 1
        if self.pos >= RING_HI: self.pos = RING_LO
        out.append((self.pos, b'\xff\xff'))                  # the end marker (the next fill writes over it)
        return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('case'); ap.add_argument('--refill', type=int, default=30)
    ap.add_argument('--core', default=None)
    ap.add_argument('--dump', type=int, action='append', default=[],
                    help="print slot 1's envelope state (Beetle's) at the frame holding this sample")
    ap.add_argument('--dsp-trace', action='store_true',
                    help='write CASE_DIR/ref_dsp.jsonl: the effect DSP at every frame end (samples recorded, MDEC_CT, '
                         "TEMP, MEMS, EFREG, the ring buffer's SHA-1) for scsp_replay's SCSP_DSP_AT")
    ap.add_argument('--state-trace', action='store_true',
                    help='write CASE_DIR/ref_state.jsonl: at every frame end the samples recorded, the sound stack and '
                         "every slot's envelope level and phase, read point and its fraction, for scsp_replay's "
                         'SCSP_STATE_AT')
    a = ap.parse_args()
    import numpy as np
    import state_patch
    from render_music import AudioHost
    meta, recs = K.read_case(a.case)
    length = meta['length']
    ram = open(os.path.join(a.case, 'ram.bin'), 'rb').read()
    us = units(recs, length)
    ring = Ring(us)
    blob = bytearray(K.state_blob(meta['state']))
    offs = state_patch.offsets(blob)
    first = ring.fill(RING_HI - RING_LO - 64)
    writes = [(K.SND_RAM, ram), (K.SND_RAM + PLAYER_AT, player_bin())]
    writes += [(K.SND_RAM + ad, d) for ad, d in first]
    blob = bytearray(state_patch.patch(bytes(blob), writes))
    if 'dsp' in meta:                    # an effect case: the DSP starts cleared (scsp_case.py "dsp")
        for n in K.DSP_CLEAR + (() if meta['dsp'].get('keep_program') else K.DSP_PROGRAM):
            o, ln = offs[('SCSP', n)]; blob[o:o + ln] = bytes(ln)
        o, ln = offs[('SCSP', 'DSP.MDEC_CT')]; blob[o:o + 2] = struct.pack('<H', meta['dsp'].get('mdec', 0))
        if meta['dsp'].get('imxl_off'):  # no slot reaches the DSP's input until the set-up puts IMXL back
            o, ln = offs[('SCSP', 'SlotRegs')]
            for s in range(32):
                w = struct.unpack_from('<H', blob, o + 2 * (16 * s + 10))[0]
                struct.pack_into('<H', blob, o + 2 * (16 * s + 10), w & ~7)
    o = offs[('M68K', 'PC')][0]; blob[o:o + 4] = struct.pack('<I', PLAYER_AT)
    o = offs[('M68K', 'SRHB')][0]; blob[o] = 0x27
    o = offs[('M68K', 'XPending')][0]; blob[o:o + 4] = bytes(4)
    da = offs[('M68K', 'DA')][0]
    struct.pack_into('<I', blob, da + 15 * 4, 0x9FF0)
    kw = {'core': a.core} if a.core else {}
    h = AudioHost(**kw)
    h.load_game(K.CUE)
    h.load_state(bytes(blob))
    h.capture = True
    frames = int(math.ceil(length / SAMPLES_PER_FRAME)) + 2
    rd, underrun = 0, 0
    dumps = sorted(a.dump)
    trace = open(os.path.join(a.case, 'ref_dsp.jsonl'), 'w') if a.dsp_trace else None
    strace = open(os.path.join(a.case, 'ref_state.jsonl'), 'w') if a.state_trace else None
    for f in range(frames):
        h.run(1)
        if trace:
            import hashlib
            sb = h.state_bytes(); so = state_patch.offsets(sb)
            gv = lambda v: sb[so[('SCSP', v)][0]:so[('SCSP', v)][0] + so[('SCSP', v)][1]]
            rv = struct.unpack('<BB', gv('RBP') + gv('RBL'))
            ring_b = state_patch.read(sb, K.SND_RAM + (rv[0] << 13), 0x4000 << rv[1], so)
            trace.write(json.dumps({'samples': len(b''.join(h.pcm)) // 4, 'mdec': struct.unpack('<H', gv('DSP.MDEC_CT'))[0],
                                    'temp': [x & 0xFFFFFF for x in struct.unpack('<128I', gv('DSP.TEMP'))],
                                    'mems': [x & 0xFFFFFF for x in struct.unpack('<32I', gv('DSP.MEMS'))],
                                    'efreg': list(struct.unpack('<16H', gv('DSP.EFREG'))),
                                    'ring': hashlib.sha1(ring_b).hexdigest()}) + '\n')
        if strace:
            sb = h.state_bytes(); so = state_patch.offsets(sb)
            gv = lambda v: sb[so[('SCSP', v)][0]:so[('SCSP', v)][0] + so[('SCSP', v)][1]]
            strace.write(json.dumps({'samples': len(b''.join(h.pcm)) // 4, 'stack': list(struct.unpack('<64h', gv('SoundStack'))),
                                     'delayer': gv('SoundStackDelayer').hex(), 'gc': struct.unpack('<I', gv('GlobalCounter'))[0],
                                     'eg': list(struct.unpack('<32I', gv('Slots->EnvLevel'))), 'phase': list(gv('Slots->EnvPhase')),
                                     'pos': list(struct.unpack('<32H', gv('Slots->CurrentAddr'))),
                                     'frac': list(struct.unpack('<32I', gv('Slots->PhaseWhacker'))),
                                     'on': list(gv('Slots->WFAllowAccess'))}) + '\n')
        while dumps and len(b''.join(h.pcm)) // 4 >= dumps[0]:
            sb = h.state_bytes(); so = state_patch.offsets(sb)
            gv = lambda v: sb[so[('SCSP', v)][0]:so[('SCSP', v)][0] + so[('SCSP', v)][1]]
            lv = struct.unpack('<32I', gv('Slots->EnvLevel')); ph = gv('Slots->EnvPhase')
            regs = struct.unpack('<512H', gv('SlotRegs'))
            print(f'sample {dumps[0]} (recorded {len(b"".join(h.pcm)) // 4}): slot 1 phase {ph[1]} level {lv[1]:X} '
                  f'regs {" ".join("%04X" % x for x in regs[16:28])}; key exec {gv("KeyExecute").hex()}')
            dumps.pop(0)
        if (f + 1) % a.refill == 0 and ring.n < len(us):
            sb = bytearray(h.state_bytes())
            so = state_patch.offsets(sb)
            a0 = struct.unpack_from('<I', sb, so[('M68K', 'DA')][0] + 8 * 4)[0] & 0xFFFFFF
            # the unit the player is at: the first placed one at or past rd that holds a0
            while rd < len(ring.addr) and not (ring.addr[rd] <= a0 < ring.addr[rd] + (2 if us[rd][0] == 't' else 4)):
                rd += 1
            if rd >= len(ring.addr): underrun += 1; rd = len(ring.addr) - 1
            free = (ring.addr[rd] - ring.pos) % (RING_HI - RING_LO) or (RING_HI - RING_LO)
            more = ring.fill(free - 64)
            sb = state_patch.patch(bytes(sb), [(K.SND_RAM + ad, d) for ad, d in more])
            h.load_state(sb)
    sb = h.state_bytes(); so = state_patch.offsets(sb)
    regs = struct.unpack_from('<16I', sb, so[('M68K', 'DA')][0])
    pcm = np.frombuffer(b''.join(h.pcm), dtype='<i2').reshape(-1, 2)
    K.write_wav(os.path.join(a.case, 'beetle.wav'), pcm[:length + 2048].tobytes())
    # the player must have read the whole stream: it waits at the end marker, where the last fill left it
    done = (regs[8] & 0xFFFFFF) in (ring.pos, ring.pos + 2) and ring.n == len(us)   # at the marker, or just read it
    info = {'complete': done, 'ticks': regs[7], 'samples': int(len(pcm)), 'a0': '%X' % regs[8], 'units': len(us),
            'placed': ring.n, 'underruns': underrun, 'peak': int(np.abs(pcm).max()) if len(pcm) else 0}
    json.dump(info, open(os.path.join(a.case, 'beetle.json'), 'w'), indent=1)
    print(json.dumps(info))
    if not done: raise SystemExit('the player did not reach the end of the stream')


if __name__ == '__main__':
    main()
