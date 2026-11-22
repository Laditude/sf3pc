"""The boot's calls in the emulator, from power-on: which of 1ST's functions run, in order, up to a chosen point
(PC P0, 22 Nov 2026). The reference for the PC build's boot (pc/README.md): the same calls should come in the same
order there.

    python -I pc/tools/boot_trace.py DISC.cue OUT.json [--frames 1500] [--after 12]

Every C function of 1ST (its ORIG() marks in decomp/s3/1st*.c) and the entry 0x06004000 is watched with the tracing
core's argument capture (pc, r4-r7, pr at the function's first instruction). The trace runs from power-on until
--after frames past the frame in which 1ST's main (0x0601019C) first ran. OUT.json: {"main_frame", "frames":
[[frame, [[pc, r4, r5, r6, r7, pr], ...]], ...]} for the frames with calls; the summary prints the first call of each
interesting function (the frame wait, SGL's synch, the frame interrupt) and the first frames' call counts.
"""
import os, re, sys, json, glob, argparse, ctypes as C
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.normpath(os.path.join(HERE, '..', '..'))
sys.path.insert(0, os.path.join(ROOT, 'emu'))
from libretro_host import Host

CORE = 'P:/sf3-toolchain/beetle-saturn/mednafen_saturn_poke_libretro.dll'   # tracing core with captures and poke
MAIN = 0x0601019C


def orig_marks(pattern):
    out = {}
    for p in sorted(glob.glob(os.path.join(ROOT, 'decomp', 's3', pattern))):
        for m in re.finditer(r'^ORIG\((0x[0-9A-Fa-f]+)\)[^;{]*?(\w+)\s*\(', open(p, encoding='utf-8').read(), re.M):
            out.setdefault(int(m.group(1), 16), m.group(2))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('cue'); ap.add_argument('out')
    ap.add_argument('--frames', type=int, default=1500); ap.add_argument('--after', type=int, default=12)
    a = ap.parse_args()
    names = orig_marks('1st*.c')
    names[0x06004000] = 'entry'
    sys.path.insert(0, os.path.join(ROOT, 'tools', 'disc'))
    from iso import Iso
    iso = Iso(a.cue[:-4] + ' (Track 1).bin' if a.cue.endswith('.cue') and not os.path.exists(a.cue[:-4] + '.bin')
              else a.cue[:-4] + '.bin')
    e = {x['name']: x for x in iso.walk()}['1ST.BIN']
    first = iso.read(e['lba'], e['size'])
    h = Host(core=CORE)
    L = h.lib; L.retro_sf3trace_captures.restype = C.c_size_t
    h.load_game(a.cue)
    for w in names: L.retro_sf3trace_watch(w, 1)
    L.retro_sf3trace_set(4)
    frames, main_frame = [], None
    for f in range(a.frames):
        h.run(1)
        n = L.retro_sf3trace_captures(None, 0, 0)
        if not n: continue
        buf = (C.c_uint32 * (6 * n))(); L.retro_sf3trace_captures(buf, n, 1)
        calls = [list(buf[6 * i:6 * i + 6]) for i in range(n)]
        for c in calls: c[0] &= 0x1FFFFFFF
        # before 1ST is loaded the watched addresses hold the BIOS's code and data: keep from 1ST's entry, with 1ST's
        # bytes in place at the frame's end (the entry jumps to main: PR 0 there)
        if main_frame is None:
            k = [i for i, c in enumerate(calls) if c[0] == 0x06004000]
            if not k or h.read(0x06010000, 0x400) != first[0xC000:0xC400]: continue
            main_frame, calls = f, calls[k[0]:]
        frames.append([f, calls])
        if f >= main_frame + a.after: break
    L.retro_sf3trace_set(0)
    json.dump(dict(main_frame=main_frame, names={f'{k:08X}': v for k, v in names.items()}, frames=frames),
              open(a.out, 'w', encoding='utf-8'), indent=0)
    print(f'1ST main first ran in frame {main_frame}')
    first = {}
    for f, calls in frames:
        for i, c in enumerate(calls):
            first.setdefault(c[0], (f, i))
    for addr in (0x06004000, MAIN, 0x06010758, 0x06010844, 0x06011B54, 0x060111C0, 0x0600E722, 0x06010EDC,
                 0x06011CA0, 0x060124F4, 0x0601252C):
        if addr in first: print(f'  {addr:08X} {names.get(addr, "?"):24} first in frame {first[addr][0]}, call {first[addr][1]}')
        else: print(f'  {addr:08X} {names.get(addr, "?"):24} not called')
    for f, calls in frames[:a.after + 1]:
        print(f'frame {f}: {len(calls)} calls')


if __name__ == '__main__':
    main()
