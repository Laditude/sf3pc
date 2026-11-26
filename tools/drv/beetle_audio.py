"""Beetle's sound for a boot from power-on, the reference for the PC's (P3): the project's libretro host (SF3Sync
emu/libretro_host.py, read-only through SF3SYNC_ROOT) with the tracing core, the frame 1ST's entry (0x06004000) runs
found as p0/tools/lockstep_pc.py finds it, and the sound kept from that frame on (the BIOS's own start-up sound before
it is dropped: the PC has no BIOS).

    python -I tools/drv/beetle_audio.py DISC.cue OUT.wav [--frames N] [--input FILE]

--frames: frames after the entry (default 3600). --input: pad presses, the same file sf3pc's --input reads
(p0/src/harness.cpp): one a line, "FRAME BUTTONS [HOLD]" with frames counted from the entry, or "@ADDR=VALUE+DELAY
BUTTONS [HOLD]": DELAY frames after the first frame (counted from the entry) at whose end the byte at ADDR (work RAM,
hex) holds VALUE (hex). BUTTONS: START, A, B, C, X, Y, Z, L, R, UP, DOWN, LEFT, RIGHT joined by '+'. HOLD: frames held
(default 4); a press starting at frame F is held from the frame after the end of frame F - 1. Writes OUT.wav
(44.1 kHz stereo) and OUT.json (the entry frame, the frames the presses began at).
"""
import os, sys, json, argparse
HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
ROOT = os.path.normpath(os.environ.get('SF3SYNC_ROOT', os.path.join(REPO, '..', 'SF3Sync', 'sf3sync')))
sys.path.insert(0, os.path.join(ROOT, 'emu'))

POKE_CORE = 'P:/sf3-toolchain/beetle-saturn/mednafen_saturn_poke_libretro.dll'
# the Saturn pad's buttons as the core maps the RetroPad (libretro_host.PAD names), as SF3Sync's scripts use them
# (emu/campsel_nav.py, alldrive.py): Saturn A = RetroPad B, B = A, C = R, X = Y, Z = L; Y, L, R as X, L2, R2
SATURN = {'A': 'B', 'B': 'A', 'C': 'R', 'X': 'Y', 'Y': 'X', 'Z': 'L', 'L': 'L2', 'R': 'R2', 'START': 'START',
          'UP': 'UP', 'DOWN': 'DOWN', 'LEFT': 'LEFT', 'RIGHT': 'RIGHT'}


def read_input(path):
    """[(frame or None, (addr, value, delay) or None, [buttons], hold)]"""
    out = []
    for ln in open(path):
        ln = ln.split('#', 1)[0].strip()
        if not ln: continue
        p = ln.split()
        hold = int(p[2]) if len(p) > 2 else 4
        if p[0].startswith('@'):
            cond, delay = p[0][1:].split('+')
            addr, val = cond.split('=')
            out.append((None, (int(addr, 16), int(val, 16), int(delay)), p[1].split('+'), hold))
        else:
            out.append((int(p[0]), None, p[1].split('+'), hold))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('disc'); ap.add_argument('out')
    ap.add_argument('--frames', type=int, default=3600)
    ap.add_argument('--input')
    ap.add_argument('--dump-at', default='', help='frames (from the entry, comma separated) at whose end work RAM-H '
                    'goes to OUT_fNNNNN.h.bin (to find the bytes an --input condition can wait for)')
    a = ap.parse_args()
    import ctypes as C, wave
    from libretro_host import Host, PAD
    presses = read_input(a.input) if a.input else []
    dumps = {int(x) for x in a.dump_at.split(',') if x}
    h = Host(core=POKE_CORE, audio=True)
    L = h.lib
    L.retro_sf3trace_captures.restype = C.c_size_t
    h.load_game(a.disc)
    L.retro_sf3trace_watch(0x06004000, 1)
    L.retro_sf3trace_set(4)
    entry, f, kept = None, 0, 0
    started = []                         # (press index, frame from entry)
    seen = {}                            # condition index -> the frame it first held
    while True:
        rel = None if entry is None else f - entry
        if rel is not None:
            if rel >= a.frames: break
            pressed = set()
            for k, (fr, cond, btn, hold) in enumerate(presses):
                at = fr if cond is None else (seen[k] + cond[2] if k in seen else None)
                if at is not None and at <= rel < at + hold:
                    pressed |= {PAD[SATURN[b]] for b in btn}
                    if at == rel: started.append((k, rel))
            h.buttons = pressed
        h.run(1)
        f += 1
        if f % 600 == 0: print(f'frame {f} (entry {entry})', file=sys.stderr, flush=True)
        if entry is None:
            k = L.retro_sf3trace_captures(None, 0, 0)
            if k:
                buf = (C.c_uint32 * (6 * k))(); L.retro_sf3trace_captures(buf, k, 1)
                if any(buf[6 * i] & 0x1FFFFFFF == 0x06004000 for i in range(k)):
                    entry = f - 1; L.retro_sf3trace_set(0)
                    h.audio = h.audio[-1:] if h.audio else []     # the sound from the entry frame on
            if entry is None:
                h.audio = []
            continue
        rel = f - 1 - entry                  # the frame just run (sf3pc's harness_frame(rel) at its end)
        for k, (fr, cond, btn, hold) in enumerate(presses):
            if cond is not None and k not in seen and h.read(cond[0], 1)[0] == cond[1]: seen[k] = rel
        if rel in dumps:
            open(os.path.splitext(a.out)[0] + '_f%05d.h.bin' % rel, 'wb').write(h.read(0x06000000, 0x100000))
    pcm = b''.join(h.audio)
    with wave.open(a.out, 'wb') as w:
        w.setnchannels(2); w.setsampwidth(2); w.setframerate(int(round(h.sample_rate))); w.writeframes(pcm)
    info = dict(entry_frame=entry, frames=a.frames, samples=len(pcm) // 4, sample_rate=h.sample_rate, fps=h.fps,
                presses=[dict(line=k, frame=r) for k, r in started])
    json.dump(info, open(os.path.splitext(a.out)[0] + '.json', 'w'), indent=1)
    print(json.dumps(info))


if __name__ == '__main__':
    main()
