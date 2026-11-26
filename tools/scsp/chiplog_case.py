"""A test case from the PC's own chip writes (sf3pc64 --sound-chiplog DIR@FROM-TO, runtime/audio/sound.cpp): the native
driver's register writes over a stretch of the game, played into Beetle by our 68000 player and into the model, so the
two chips are compared on exactly what the PC's driver did (the driver's timing then plays no part).

    python -I tools/scsp/chiplog_case.py LOG_DIR NAME --state STATE [--dsp] [--seconds N]

LOG_DIR holds ram.bin (sound RAM at FROM), regs.bin (the chip's registers at FROM) and writes.txt (sample, offset,
size, value). The case (scsp_case.py) starts from STATE (any Beetle state of the same disc: only its CPU and chip
timing are used; sound RAM is the log's), then writes every slot's registers as the log's snapshot has them (keys off),
then the usual set-up (init_writes), then the log's writes from FROM on, at their samples. Kept: the slot registers and
MVOL; without --dsp the effect returns (EFSDL) are masked as in bench_record.py; with --dsp the effect DSP's registers
and RBP/RBL are kept, the snapshot's DSP program runs from the start and its ring buffer is cleared.
"""
import os, sys, json, struct, argparse
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import scsp_case as K


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('log'); ap.add_argument('name')
    ap.add_argument('--state', required=True); ap.add_argument('--dsp', action='store_true')
    ap.add_argument('--seconds', type=float, default=0, help='only the first N seconds of the log')
    a = ap.parse_args()
    ram = open(os.path.join(a.log, 'ram.bin'), 'rb').read()
    regs = bytearray(open(os.path.join(a.log, 'regs.bin'), 'rb').read())
    lines = [l.split() for l in open(os.path.join(a.log, 'writes.txt')) if l.strip() and not l.startswith('#')]
    t0 = int(open(os.path.join(a.log, 'writes.txt')).readline().split()[-1])
    writes = [(int(t) - t0, int(o, 16), int(n), int(v, 16)) for t, o, n, v in lines]
    if a.seconds: writes = [w for w in writes if w[0] < a.seconds * K.RATE]
    blob = K.state_blob(a.state)
    # the snapshot's slot registers, keys off (KYONEX, KYONB clear), for both sides
    pre = []
    for s in range(32):
        for k in range(1, 12):
            pre.append((s * 0x20 + 2 * k, 2, K.reg16(regs, s * 0x20 + 2 * k)))
        pre.append((s * 0x20, 2, K.reg16(regs, s * 0x20) & 0x07FF))
    pre.append((0x400, 2, K.reg16(regs, 0x400)))
    for s in range(32):                   # the model starts from regs.bin: no key bits there either
        struct.pack_into('>H', regs, s * 0x20, K.reg16(regs, s * 0x20) & 0x07FF)
    if a.dsp:
        pre.append((0x402, 2, K.reg16(regs, 0x402)))
        pre += [(ad, 2, K.reg16(regs, ad)) for ad in range(0x700, 0xC00, 2)]
        init = K.init_writes_dsp(bytes(regs), True)
    else:
        init = K.init_writes(bytes(regs))
    timed = [(i + 1, ad, n, v) for i, (ad, n, v) in enumerate(pre + init)]
    start = (len(timed) + 1) * K.GAP + K.INIT_WAIT
    kept = 0
    for t, o, n, v in writes:
        effect = 0x700 <= o < 0xF00 or o in (0x402, 0x403)
        if not (o < 0x402 or (a.dsp and effect)): continue
        if not a.dsp:
            if o < 0x400 and (o & 0x1F) == 0x16 and n == 2: v &= ~0xE0
            if o < 0x400 and (o & 0x1F) == 0x17 and n == 1: v &= ~0xE0
        timed.append((start + t, o, n, v)); kept += 1
    recs = K.spread(timed, 1)
    length = recs[-1][0] + 4410
    meta = {'kind': 'chiplog', 'log': os.path.abspath(a.log), 'from': t0, 'start': start, 'writes_kept': kept,
            'counter': K.state_counter(blob)}
    if a.dsp:
        ram = K.ring_fill(ram, regs)
        meta['dsp'] = {'mdec': 0, 'keep_program': True, 'imxl_off': False}
    d = K.write_case(a.name, os.path.abspath(a.state), bytes(ram), bytes(regs), recs, length, meta)
    print(f'{a.name}: {kept} writes kept of {len(writes)}, {length / K.RATE:.1f} s -> {d}')


if __name__ == '__main__':
    main()
