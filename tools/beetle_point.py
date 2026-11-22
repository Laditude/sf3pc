"""The emulator's work RAM at a chosen point of the boot (PC P0, 22 Nov 2026): the reference the PC build's RAM is
compared with (pc/tools/ramcmp.py).

    python -I pc/tools/beetle_point.py DISC.cue OUT_PREFIX [--at 0x0600E722] [--nth 1] [--entry]

From power-on, once 1ST is running (its entry 0x06004000 seen), the function at --at gets a trap written over its first
instructions (stc sr,r0; or #0xF0,r0; ldc r0,sr; bra .; nop): the master CPU, on its --nth entry, masks its
interrupts and stops there, so at the end of that frame work RAM is as it was when the function was entered (the slave
CPU and transfers already under way can still write: the next frame's dump shows which bytes still move, saved as
OUT_PREFIX.moving.json). --nth N lets the first N-1 entries pass (the trap goes in at the end of the frame of the
(N-1)th: for a function entered at most once a frame, such as SGL's frame synch). --entry: no trap, the RAM at the
end of the frame in which 1ST's entry ran (the BIOS's values the game reads). --who: from 1ST's entry to the stop, every
write into work RAM-H is logged by writer (the tracing core's write log), and the bytes written by anything but the
master CPU (the slave CPU, DMA, the SCU DSP) are saved as OUT_PREFIX.others.json: {writer: [addresses]}.

Writes OUT_PREFIX.l.bin (work RAM-L, 0x00200000, 1 MB) and OUT_PREFIX.h.bin (work RAM-H, 0x06000000, 1 MB), both in
the Saturn's byte order, and OUT_PREFIX.json (the frames, the trap's address and bytes).
"""
import os, sys, json, argparse, ctypes as C
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.normpath(os.path.join(HERE, '..', '..'))
sys.path.insert(0, os.path.join(ROOT, 'emu'))
from libretro_host import Host

CORE = 'P:/sf3-toolchain/beetle-saturn/mednafen_saturn_poke_libretro.dll'
WRITES = 'P:/sf3-toolchain/beetle-saturn-writes/mednafen_saturn_writes_libretro.dll'   # with the write log (--who)
TRAP = bytes.fromhex('0002' 'CBF0' '400E' 'AFFE' '0009')    # stc sr,r0; or #0xF0,r0; ldc r0,sr; bra .; nop


def dump(h, prefix):
    open(prefix + '.l.bin', 'wb').write(h.read(0x00200000, 0x100000))
    open(prefix + '.h.bin', 'wb').write(h.read(0x06000000, 0x100000))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('cue'); ap.add_argument('out')
    ap.add_argument('--at', default='0x0600E722'); ap.add_argument('--nth', type=int, default=1)
    ap.add_argument('--entry', action='store_true'); ap.add_argument('--frames', type=int, default=3000)
    ap.add_argument('--who', action='store_true')
    a = ap.parse_args()
    at = int(a.at, 16)
    h = Host(core=WRITES if a.who else CORE)
    L = h.lib; L.retro_sf3trace_captures.restype = C.c_size_t; L.retro_sf3trace_writelog.restype = C.c_size_t
    WHO = {1: 'slave CPU', 2: 'SH-2 DMA', 4: 'SCU DMA', 5: 'SCU DSP'}
    others = {}

    def drain():
        n = L.retro_sf3trace_writelog(None, 0, 0)
        if not n: return
        buf = (C.c_uint32 * (5 * n))(); L.retro_sf3trace_writelog(buf, n, 1)
        for i in range(n):
            who, size, addr = buf[5 * i] & 0xFF, (buf[5 * i] >> 8) & 0xFF, buf[5 * i + 2]
            if who in WHO:
                others.setdefault(WHO[who], set()).update(range(addr | 0x06000000, (addr | 0x06000000) + max(size, 1)))
    h.load_game(a.cue)
    L.retro_sf3trace_watch(0x06004000, 1); L.retro_sf3trace_watch(at, 1); L.retro_sf3trace_set(4)
    started, seen, trapped, info = None, 0, False, {}
    for f in range(a.frames):
        h.run(1)
        n = L.retro_sf3trace_captures(None, 0, 0)
        calls = []
        if n:
            buf = (C.c_uint32 * (6 * n))(); L.retro_sf3trace_captures(buf, n, 1)
            calls = [buf[6 * i] & 0x1FFFFFFF for i in range(n)]
        if started is None:
            if 0x06004000 not in calls: continue
            started = f; info['entry_frame'] = f
            calls = calls[calls.index(0x06004000):]
            if a.who:
                L.retro_sf3trace_writelog_window(0x06000000, 0x06100000); L.retro_sf3trace_set(4 | 64)
            if a.entry:
                dump(h, a.out); break
        hits = calls.count(at)
        if a.who: drain()
        if trapped and hits:
            info['stop_frame'] = f
            dump(h, a.out)
            l0, h0 = h.read(0x00200000, 0x100000), h.read(0x06000000, 0x100000)
            h.run(1)
            l1, h1 = h.read(0x00200000, 0x100000), h.read(0x06000000, 0x100000)
            moving = [0x00200000 + i for i in range(len(l0)) if l0[i] != l1[i]] + \
                     [0x06000000 + i for i in range(len(h0)) if h0[i] != h1[i]]
            json.dump(moving, open(a.out + '.moving.json', 'w'))
            info['moving_bytes'] = len(moving)
            break
        seen += hits
        if not trapped and seen >= a.nth - 1:
            info['trap'] = dict(addr=f'{at:08X}', original=h.read(at, len(TRAP)).hex(), frame=f)
            h.write(at, TRAP)
            trapped = True
    L.retro_sf3trace_set(0)
    if a.who:
        json.dump({k: sorted(v) for k, v in others.items()}, open(a.out + '.others.json', 'w'))
        info['others'] = {k: len(v) for k, v in others.items()}
    json.dump(info, open(a.out + '.json', 'w'), indent=1)
    print(json.dumps(info))


if __name__ == '__main__':
    main()
