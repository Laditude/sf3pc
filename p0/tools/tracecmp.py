"""The PC build's calls against the emulator's (PC P0): sf3pc --trace FILE (32-bit addresses, one per ORIG() function
entered) against pc/tools/boot_trace.py's JSON, from 1ST's main on.

    python -I pc/tools/tracecmp.py BOOT_TRACE.json PC_TRACE.bin [--context 8]

Prints how many calls agree from the start, then the first place they part with the calls around it on both sides
(interrupt handlers enter at other points on PC, so the first difference is often a handler: the tool then also tells
whether the rest agrees once handlers are left out).
"""
import json, struct, argparse

HANDLERS = {0x0600407E, 0x060041D4, 0x06004042, 0x06004060, 0x06004074, 0x0601032C, 0x06010340, 0x060103EC, 0x06010EDC}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('emu'); ap.add_argument('pc'); ap.add_argument('--context', type=int, default=8)
    a = ap.parse_args()
    d = json.load(open(a.emu, encoding='utf-8'))
    names = {int(k, 16): v for k, v in d['names'].items()}
    emu = [c[0] for f, calls in d['frames'] for c in calls]
    emu = emu[emu.index(0x0601019C):]
    raw = open(a.pc, 'rb').read()
    pc = list(struct.unpack(f'<{len(raw) // 4}I', raw))
    nm = lambda x: f'{x:08X} {names.get(x, "?")}'

    def first_diff(x, y):
        n = min(len(x), len(y))
        for i in range(n):
            if x[i] != y[i]: return i
        return n

    i = first_diff(emu, pc)
    print(f'emulator {len(emu)} calls, PC {len(pc)}; the same for the first {i}')
    if i < min(len(emu), len(pc)):
        lo = max(0, i - a.context)
        print('  emulator:', ' | '.join(nm(x) for x in emu[lo:i + a.context]))
        print('  PC:      ', ' | '.join(nm(x) for x in pc[lo:i + a.context]))
    ex = [x for x in emu if x not in HANDLERS]
    px = [x for x in pc if x not in HANDLERS]
    j = first_diff(ex, px)
    print(f'without the interrupt handlers: the same for the first {j} of {len(px)} PC calls')
    if j < min(len(ex), len(px)):
        lo = max(0, j - a.context)
        print('  emulator:', ' | '.join(nm(x) for x in ex[lo:j + a.context]))
        print('  PC:      ', ' | '.join(nm(x) for x in px[lo:j + a.context]))


if __name__ == '__main__':
    main()
