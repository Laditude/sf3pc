"""Beetle Saturn (black box, SF3Sync's libretro host, read-only) driven by a pad script, for the saves work.

    python -I beetle_drive.py CUE OUT --frames N [--bkr FILE] [--bcr FILE] [--cart none|backup|4mb]
                              [--script FILE] [--shots-every N] [--shots-at N,...] [--state-at N,...]
                              [--auto-title] [--dump-dir]

The saves folder is OUT/bram (the .bkr / .bcr copied in under the disc's name, as Beetle names them). The script:
lines "FRAME[-LAST] BUTTONS" (Saturn names: A B C X Y Z L R START UP DOWN LEFT RIGHT), frames from the load. With
--auto-title, Start is tapped while the title / attract runs (scene 0.x), until X1DREAM (scene 1.1) starts; the
script's frames then count from the frame X1DREAM first showed (written to the log). Scene changes, the file menu's
state and X032's directory read (0x06096BBC) are logged; at the end the backup RAM as Beetle holds it is written to
OUT/end.bkr (and OUT/end.bcr with a backup cart).
"""
import os, sys, struct, shutil, argparse, json
ROOT = os.environ.get('SF3SYNC_ROOT', os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', '..', 'SF3Sync', 'sf3sync'))
sys.path.insert(0, os.path.join(ROOT, 'emu'))
from libretro_host import Host, PAD, POKE_CORE
import ctypes as C

GS, TABLE = 0x0602A054, 0x06030260
DIR = 0x06096BBC
RECS, FILES = 0x06099CE0, 0x0609F9F0
CARTS = {'none': 'None', 'backup': 'Backup Memory', '4mb': 'Extended RAM (4MB)'}
SAT = {'A': 'B', 'B': 'A', 'C': 'R', 'X': 'Y', 'Y': 'X', 'Z': 'L', 'L': 'L2', 'R': 'R2', 'START': 'START',
       'UP': 'UP', 'DOWN': 'DOWN', 'LEFT': 'LEFT', 'RIGHT': 'RIGHT'}


def parse_script(path):
    steps = []
    if not path: return steps
    for ln in open(path):
        ln = ln.split('#', 1)[0].strip()
        if not ln: continue
        fr, _, b = ln.partition(' ')
        a, _, z = fr.partition('-')
        a = int(a); z = int(z) if z else a
        bs = {PAD[SAT[t.upper()]] for t in b.replace('+', ' ').split() if t.upper() in SAT}
        steps.append((a, z, bs))
    return steps


def where(h):
    gs = h.r32(GS)
    if not 0x06000000 <= gs < 0x06100000: return None
    return h.r16(gs + 0x10), h.r16(gs + 0x12)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('cue'); ap.add_argument('out')
    ap.add_argument('--frames', type=int, default=6000)
    ap.add_argument('--bkr'); ap.add_argument('--bcr')
    ap.add_argument('--cart', default='none')
    ap.add_argument('--script')
    ap.add_argument('--shots-every', type=int, default=0)
    ap.add_argument('--shots-at', default='')
    ap.add_argument('--state-at', default='')
    ap.add_argument('--auto-title', action='store_true')
    ap.add_argument('--logic-at', default='')
    ap.add_argument('--core', default=POKE_CORE)
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    bram = os.path.join(a.out, 'bram')
    if os.path.isdir(bram): shutil.rmtree(bram)
    os.makedirs(bram)
    base = os.path.splitext(os.path.basename(a.cue))[0]
    if a.bkr: shutil.copyfile(a.bkr, os.path.join(bram, base + '.bkr'))
    if a.bcr: shutil.copyfile(a.bcr, os.path.join(bram, base + '.bcr'))
    h = Host(core=a.core, options={'beetle_saturn_cart': CARTS[a.cart]}, saves=bram.replace('\\', '/'))
    h.load_game(a.cue)
    steps = parse_script(a.script)
    shots_at = {int(x) for x in a.shots_at.split(',') if x}
    state_at = {int(x) for x in a.state_at.split(',') if x}
    logic_at = {int(x) for x in a.logic_at.split(',') if x}
    LOGIC = [(0x06033BE0, 0x2940), (0x060312A0, 0x2940), (0x06030C50, 0x350), (0x06030FA0, 0x200)]
    log = open(os.path.join(a.out, 'log.txt'), 'w')
    def say(t):
        log.write(t + '\n'); log.flush(); print(t, flush=True)
    zero = 0 if not a.auto_title else None
    last = None
    lastdir = None
    for f in range(a.frames):
        w = where(h)
        if zero is None and w == (1, 1):
            zero = f; say(f'frame {f}: X1DREAM: the script counts from here')
        b = set()
        if zero is None:
            if w and w[0] == 0 and f % 120 in range(60, 63): b = {PAD['START']}
        else:
            rel = f - zero
            for s0, s1, bs in steps:
                if s0 <= rel <= s1: b |= bs
        h.buttons = b
        h.run(1)
        rel = f - (zero or 0)
        if w != last:
            say(f'frame {f} (rel {rel}): scene {w}'); last = w
        d = h.read(DIR, 36)
        if d != lastdir and d[0]:
            lastdir = d
            say(f'frame {f} (rel {rel}): DIR[0] {d.hex()}')
        if (a.shots_every and f % a.shots_every == 0) or (zero is not None and rel in shots_at):
            try: h.screenshot(os.path.join(a.out, f'shot_{f:06d}_r{rel}.png'))
            except Exception as e: say(f'shot failed {e}')
        if zero is not None and rel in logic_at:
            open(os.path.join(a.out, f'logic_r{rel}.bin'), 'wb').write(b''.join(h.read(x, n) for x, n in LOGIC))
            say(f'logic at rel {rel}: scene {where(h)}')
        if zero is not None and rel in state_at:
            h.save_state(os.path.join(a.out, f'state_r{rel}.state')); say(f'state saved at rel {rel}')
    # what Beetle keeps as backup RAM
    L = h.lib
    L.retro_get_memory_data.restype = C.c_void_p; L.retro_get_memory_size.restype = C.c_size_t
    n = L.retro_get_memory_size(0)
    raw = C.string_at(L.retro_get_memory_data(0), n) if n else b''
    open(os.path.join(a.out, 'end_savemem.bin'), 'wb').write(raw)
    say(f'save memory {n} bytes; files counted {list(h.read(FILES, 3))}')
    for i in range(6):
        r = h.read(RECS + 76 * i, 76)
        if not r[0]: break
        say(f'record {i}: {r.hex()}')
    for i in range(6):
        d = h.read(DIR + 36 * i, 36)
        if not d[0]: break
        say(f'DIR {i}: name {d[:12]!r} comment {d[12:23]!r} lang {d[23]} date {struct.unpack(">I", d[24:28])[0]} '
            f'size {struct.unpack(">I", d[28:32])[0]} blocks {struct.unpack(">H", d[32:34])[0]} pad {d[34:36].hex()}')
    h.save_state(os.path.join(a.out, 'end.state'))
    h.screenshot(os.path.join(a.out, 'end.png'))
    say('done')


if __name__ == '__main__':
    main()
