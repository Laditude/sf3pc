"""Song and effect cases for the SCSP model: the sound driver run on SF3Sync's tick bench (tools/drv68k/tickbench.py:
the original driver from a game state's sound RAM, in the project's 68000 interpreter, on a 44.1 kHz sample clock),
its register writes recorded with their sample times, and made into a test case (scsp_case.py) after the set-up.

    python tools/scsp/bench_record.py STATE NAME [--seconds 12] [--image ENV] [--cmd SECONDS:CODE:PARAMS ...]

The driver plays what the state has queued or playing; --cmd adds command blocks (hex code and parameters, at a time
in seconds), e.g. --cmd 0:02:00 --cmd 0.5:01:00030100 stops song slot 0 and starts bank 3 song 1 on it. --image runs
a driver build instead of the state's own (a C build from tools/drv68k/build_driver.py, with its .syms.json).
Kept: the slot registers and MVOL; the timers, interrupts, MIDI, monitor and DSP registers are left out (the
reference's own 68000 program uses the timers), and the effect returns (EFSDL) masked: stage 1 compares the dry mix.
Writes Work/sf3pc/scsp/cases/NAME/ and bench.json (ticks, writes, key-ons, whether FM or the DSP was used).
"""
import os, sys, json, argparse
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import scsp_case as K


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('state'); ap.add_argument('name')
    ap.add_argument('--seconds', type=float, default=12.0)
    ap.add_argument('--image'); ap.add_argument('--cmd', action='append', default=[])
    a = ap.parse_args()
    import tickbench as TB
    blob = K.state_blob(a.state)
    ram, regs = K.state_sound(blob)
    img = TB.load_image(a.image) if a.image else (None, None)
    bench = TB.Bench(ram, bytes(0x1000), *img)
    cmds = []
    for c in a.cmd:
        t, code, *p = c.split(':')
        cmds.append((int(float(t) * K.RATE), int(code, 16), bytes.fromhex(p[0] if p else '')))
    cmds.sort()
    timed, n_ticks, keyons, fm, dsp, other = [], 0, 0, 0, 0, {}
    end = int(a.seconds * K.RATE)
    while bench.clock < end:
        while cmds and cmds[0][0] <= min(bench.next_a, bench.next_b):
            _, code, p = cmds.pop(0)
            bench.command(code, p)
        writes, _, _ = bench.tick()
        n_ticks += 1
        for addr, size, v in writes:
            off = addr - 0x100000
            if off < 0x400 or off in (0x400, 0x401):
                timed.append((bench.clock, off, size, v))
                if off < 0x400 and (off & 0x1F) == 0x0E and size >= 2 and (v >> 12) & 15 >= 5: fm += 1
                if off < 0x400 and (off & 0x1F) == 0 and ((size == 2 and v & 0x1800 == 0x1800) or
                                                          (size == 1 and v & 0x18 == 0x18)): keyons += 1
            elif 0x700 <= off < 0xF00: dsp += 1
            else: other['%03X' % off] = other.get('%03X' % off, 0) + 1
    # the EFSDL mask (K.dry) and the kept registers, keeping the times
    kept = []
    for t, off, n, v in timed:
        (o2, n2, v2), = K.dry([(off, n, v)]) or [(None, None, None)]
        if o2 is not None: kept.append((t, o2, n2, v2))
    init = K.init_writes(regs)
    t0 = (len(init) + 1) * K.GAP + K.INIT_WAIT
    allw = [(i * K.GAP + 1, ad, n, v) for i, (ad, n, v) in enumerate(init)] + [(t0 + t, o, n, v) for t, o, n, v in kept]
    recs = K.spread(allw, 1)
    length = recs[-1][0] + K.RATE if recs else t0
    length = max(length, t0 + end)
    d = K.write_case(a.name, os.path.abspath(a.state), ram, regs, recs, length,
                     {'kind': 'song', 'counter': K.state_counter(blob), 'bench_start': t0, 'seconds': a.seconds,
                      'image': a.image, 'cmds': a.cmd})
    info = {'ticks': n_ticks, 'writes_kept': len(kept), 'keyons': keyons, 'fm_writes': fm, 'dsp_writes': dsp,
            'other_registers': other, 'records': len(recs), 'last_record': recs[-1][0] if recs else 0}
    json.dump(info, open(os.path.join(d, 'bench.json'), 'w'), indent=1)
    print(a.name, json.dumps(info))


if __name__ == '__main__':
    main()
