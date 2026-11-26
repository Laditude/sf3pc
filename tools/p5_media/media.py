"""P5 media runs (films, voices, effects): the same test macro on the PC program and on Beetle, so both press at the same
game moments, with the same logged RAM ranges, a WAV of each and snapshots at the macro's dump steps.

    python -I tools/p5_media/media.py pc EXE DISC.cue MACRO OUTDIR [--frames N] [--logic RANGES] [--wav]
                                      [--save IMAGE[:RECORD]]... [--seed SEED[@ADDR]] [--vol SPEC] [--pc-arg ARG]...
    python -I tools/p5_media/media.py beetle DISC.cue MACRO OUTDIR [--frames N] [--logic RANGES] [--wav]
                                      [--save IMAGE[:RECORD]]... [--exe EXE] [--states]

MACRO: p0/src/macro.cpp's language (the PC's `--macro`), run here on Beetle by the same rules: one step a line, run at
the end of each frame (counted from 1ST's entry, 0x06004000, as the PC counts), the presses read by the next frame.
RANGES: ADDR:LEN[,ADDR:LEN...] (hex) logged whenever they change (the PC's --logic-log format, SF3LOGIC: frame, game
frame counter, the bytes). Saves: an emulator backup image (Mednafen .bkr/.bcr, SSF or expanded images; the PC's
importer reads them) with an optional record kept alone (the other records dropped, as tools/m2_runs.py does), so the
PC imports it into the run's own save folder and Beetle gets it under the disc's name (internal memory .bkr, the backup
cartridge .bcr). Both sides start from power-on with those saves; the player's images are never written.

Outputs in OUTDIR: pc.log / emu.log (the macro's steps with their frames), pc.logic / emu.logic, pc.wav / emu.wav (from
1ST's entry), the PC's snapshots pc_NAME.vdps (+ RAM) and Beetle's states emu_NAME.state at "dump" steps (render them
with tools/vdpsnap.py dump STATE OUT.vdps --ref CUE).
"""
import os, re, sys, json, wave, zlib, struct, shutil, argparse, subprocess
HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
PROJECT = os.path.normpath(os.environ.get('SF3_PROJECT') or os.path.join(REPO, '..'))
WORK = os.environ.get('SF3_WORK', os.path.join(PROJECT, 'Work'))
ROOT = os.path.normpath(os.environ.get('SF3SYNC_ROOT', os.path.join(PROJECT, 'SF3Sync', 'sf3sync')))
POKE_CORE = 'P:/sf3-toolchain/beetle-saturn/mednafen_saturn_poke_libretro.dll'
STOCK_CORE = 'P:/sf3-toolchain/beetle-saturn/mednafen_saturn_libretro.dll'
S3 = os.path.join(PROJECT, 'SF3Sync', 'Shining Force III - Scenario 3 - Hyouheki no Jashinguu (Japan).cue')
# the Saturn pad's buttons as the core maps the RetroPad (the project's Beetle map: RetroPad B = Saturn A, A = B,
# R = C, Y = X, X = Y, L = Z, L2 = L, R2 = R)
RETRO = {'UP': 4, 'DOWN': 5, 'LEFT': 6, 'RIGHT': 7, 'START': 3, 'A': 0, 'B': 8, 'C': 11, 'X': 1, 'Y': 9, 'Z': 10,
         'L': 12, 'R': 13}
GFC = 0x06029A18                                   # 1ST's game-frame counter


def parse_ranges(spec):
    out = []
    for x in filter(None, (spec or '').split(',')):
        a, _, n = x.partition(':')
        out.append((int(a, 16), int(n, 16)))
    return out


def write_header(f, ranges):
    f.write(b'SF3LOGIC' + struct.pack('<I', len(ranges)))
    for a, n in ranges: f.write(struct.pack('<II', a, n))


def read_log(path):
    """(ranges, [(frame, game frame, bytes)])"""
    d = open(path, 'rb').read()
    if d[:8] != b'SF3LOGIC': raise SystemExit(f'{path}: not a logic log')
    k = struct.unpack_from('<I', d, 8)[0]
    ranges = [struct.unpack_from('<II', d, 12 + 8 * i) for i in range(k)]
    size = sum(n for _, n in ranges)
    p, recs = 12 + 8 * k, []
    while p + 8 + size <= len(d):
        fr, gf = struct.unpack_from('<II', d, p)
        recs.append((fr, gf, d[p + 8:p + 8 + size]))
        p += 8 + size
    return ranges, recs


def read_steps(path):
    out = []
    for ln in open(path, encoding='utf-8'):
        ln = ln.split('#', 1)[0].split()
        if ln: out.append((ln[0], ln[1:]))
    return out


def read_macro_log(path):
    """[(frame, text)] of a pc.log / emu.log"""
    out = []
    for ln in open(path, encoding='utf-8'):
        f, _, t = ln.rstrip('\n').partition(' ')
        if f.isdigit(): out.append((int(f), t))
    return out


def marks(path):
    return {t[5:]: f for f, t in read_macro_log(path) if t.startswith('mark ')}


def buttons(spec):
    if not spec or spec in ('-', 'none'): return set()
    return {x.upper() for x in spec.replace('+', ' ').split()}


# ---- saves -------------------------------------------------------------------------------------------------------

def one_record(exe, image, record, dest):
    """the image's record alone (all of them without RECORD) as a Mednafen image: (path, 'cartridge'|'internal')"""
    tmp = dest + '.tmp'
    shutil.rmtree(tmp, ignore_errors=True)
    r = subprocess.run([exe, '--saves', tmp, '--import-saves', image], capture_output=True, text=True)
    if r.returncode: raise SystemExit(f'import {image}: {r.stdout}{r.stderr}')
    devs = set()
    for d in ('cartridge', 'internal'):
        folder = os.path.join(tmp, d)
        if not os.path.isdir(folder): continue
        for f in os.listdir(folder):
            if record and f[:-len('.sf3sav')] != record: os.remove(os.path.join(folder, f))
            elif f.endswith('.sf3sav'): devs.add(d)
    if len(devs) != 1: raise SystemExit(f'{image} {record or "(all)"}: records on {sorted(devs) or "no device"}')
    dev = devs.pop()
    out = dest + ('.bcr' if dev == 'cartridge' else '.bkr')
    r = subprocess.run([exe, '--saves', tmp, '--export-saves', out, '--format', 'bcr' if dev == 'cartridge' else 'bkr',
                        '--from', dev], capture_output=True, text=True)
    if r.returncode: raise SystemExit(f'export {record}: {r.stdout}{r.stderr}')
    shutil.rmtree(tmp, ignore_errors=True)
    return out, dev


def prepare_saves(exe, specs, outdir):
    """[(mednafen image, device)] for the --save specs (IMAGE[:RECORD])"""
    out = []
    for i, s in enumerate(specs or []):
        m = re.match(r'^(.*?)(?::(SFORCE[0-9A-Z_]+))?$', s)
        out.append(one_record(exe, m.group(1), m.group(2), os.path.join(outdir, f'save{i}')))
    return out


# ---- the PC ------------------------------------------------------------------------------------------------------

def cmd_pc(a):
    os.makedirs(a.outdir, exist_ok=True)
    saves = prepare_saves(a.exe, a.save, a.outdir)
    folder = os.path.join(a.outdir, 'pc_saves')
    shutil.rmtree(folder, ignore_errors=True)
    for img, dev in saves:
        r = subprocess.run([a.exe, '--saves', folder, '--import-saves', img, '--to', dev], capture_output=True, text=True)
        if r.returncode: raise SystemExit(f'import {img}: {r.stdout}{r.stderr}')
    os.makedirs(folder, exist_ok=True)
    cmd = [a.exe, a.disc, '--headless', '--frames', str(a.frames), '--saves', folder,
           '--macro', a.macro, '--macro-log', os.path.join(a.outdir, 'pc.log'), '--dump', os.path.join(a.outdir, 'pc')]
    if a.logic: cmd += ['--logic-log', os.path.join(a.outdir, 'pc.logic'), '--logic', a.logic]
    if a.wav: cmd += ['--wav', os.path.join(a.outdir, 'pc.wav')]
    if a.hash: cmd += ['--hash-log', os.path.join(a.outdir, 'pc.hash'), '--hash', a.hash]
    if a.seed: cmd += ['--rng-seed', a.seed]
    if a.vol: cmd += ['--vol', a.vol]
    cmd += a.pc_arg or []
    with open(os.path.join(a.outdir, 'pc_stdout.txt'), 'w') as o:
        r = subprocess.run(cmd, stdout=o, stderr=subprocess.STDOUT)
    tail = open(os.path.join(a.outdir, 'pc_stdout.txt'), errors='replace').read().splitlines()[-3:]
    print(json.dumps(dict(exit=r.returncode, tail=tail, cmd=' '.join(cmd))))
    return r.returncode


# ---- Beetle ------------------------------------------------------------------------------------------------------

class Macro:
    """macro.cpp's rules over a libretro host (the same steps, the same order within a frame's end)"""

    def __init__(self, steps, host, log, prefix):
        self.steps, self.h, self.log, self.prefix = steps, host, log, prefix
        self.k, self.started, self.count, self.queue = 0, False, 0, []
        self.hold, self.press = [set(), set()], [set(), set()]
        self.ai, self.done, self.aimon = False, False, False
        self.states = True                                    # write a state at dump steps (--no-states: marks only)

    def rd(self, addr, size):
        return int.from_bytes(self.h.read(addr, size), 'big')

    def rs(self, addr, size):
        v = self.rd(addr, size)
        return v - (1 << (8 * size)) if v >> (8 * size - 1) else v

    def wr(self, addr, size, v):
        self.h.write(addr, (v & ((1 << (8 * size)) - 1)).to_bytes(size, 'big'))

    def cond(self, a):
        v, w, op = self.rd(int(a[0], 16), int(a[1])), int(a[3], 16), a[2]
        return {'==': v == w, '!=': v != w, '<': v < w, '>': v > w, '<=': v <= w, '>=': v >= w, '&': bool(v & w),
                '!&': not v & w}[op]

    def out(self, frame, text):
        self.log.write(f'{frame} {text}\n'); self.log.flush()

    def frame(self, frame):
        """the end of frame `frame`: returns the buttons (port 1, port 2) for the next frame"""
        self.press = [set(), set()]
        if self.aimon:                                        # macro.cpp's "aimon": the force's monster allies too
            recs = self.h.read(0x060312A0, 0x3C * 0xB0)
            for m in range(0x3C):
                o = 0xB0 * m
                if recs[o + 0x99] and recs[o + 0x97] == 0 and (recs[o + 0x82] or recs[o + 0x83]) and not recs[o + 0x96]:
                    self.h.write(0x060312A0 + o + 0x96, bytes([1]))
        guard = 0
        while self.k < len(self.steps) and guard < 1000 and not self.done:
            guard += 1
            op, a = self.steps[self.k]
            done, blocks = True, False
            if op == 'wait':
                if not self.started: self.started, self.count = True, int(a[0])
                if self.count: self.count -= 1; done = False
            elif op == 'until':
                if not self.started: self.started, self.count = True, 0
                if not self.cond(a):
                    done = False
                    self.count += 1
                    if len(a) > 4 and self.count > int(a[4]):
                        self.out(frame, 'timeout: ' + ' '.join([op] + a)); self.done = True
            elif op in ('untilcrc', 'whilecrc'):                  # ADDR LEN CRC [MAX]
                if not self.started: self.started, self.count = True, 0
                if (zlib.crc32(self.h.read(int(a[0], 16), int(a[1], 16))) == int(a[2], 16)) == (op == 'whilecrc'):
                    done = False
                    self.count += 1
                    if len(a) > 3 and self.count > int(a[3]):
                        self.out(frame, 'timeout: ' + ' '.join([op] + a)); self.done = True
            elif op == 'tapuntil':                                # BUTTONS PERIOD ADDR SIZE OP VALUE [MAX]
                if not self.started: self.started, self.count = True, 0
                if not self.cond(a[2:]):
                    done = False
                    if self.count % int(a[1]) < 3: self.press[0] = buttons(a[0])
                    self.count += 1
                    if len(a) > 6 and self.count > int(a[6]):
                        self.out(frame, 'timeout: ' + ' '.join([op] + a)); self.done = True
            elif op in ('press', 'press2'):
                port = op == 'press2'
                b = buttons(a[0] if a else '')
                n = int(a[1]) if len(a) > 1 else 4
                gap = int(a[2]) if len(a) > 2 else 4
                if not self.started: self.started, self.count = True, 0
                if self.count < n: self.press[port] = b
                self.count += 1
                if self.count < n + gap: done = False
                else: blocks = True
            elif op == 'adjust':
                i = 1 if a[0].startswith('=') else 2
                if not self.started:
                    self.started = True
                    cur = int(a[0][1:]) if i == 1 else self.rs(int(a[0], 16), int(a[1]))
                    d = int(a[i]) - cur
                    up, down = buttons(a[i + 1]), buttons(a[i + 2])
                    ten = buttons(a[i + 3]) if len(a) > i + 3 else set()
                    m = abs(d); dirb = down if d < 0 else up
                    self.queue = []
                    if ten:
                        while m >= 10: self.queue.append((dirb, ten)); m -= 10
                    self.queue += [(dirb, set())] * m
                    self.count = 0
                    self.out(frame, f'adjust from {cur}')
                n = int(a[i + 4]) if len(a) > i + 4 else 4
                gap = int(a[i + 5]) if len(a) > i + 5 else 4
                if self.queue:
                    if self.count < n: self.press[0] = self.queue[0][0] | self.queue[0][1]
                    elif self.count < n + gap: self.press[0] = set(self.queue[0][1])
                    self.count += 1
                    if self.count >= n + gap: self.queue.pop(0); self.count = 0
                    done = False
                    if not self.queue: done, blocks = True, True
            elif op in ('hold', 'hold2'): self.hold[op == 'hold2'] |= buttons(a[0])
            elif op in ('release', 'release2'):
                port = op == 'release2'
                if not a or a[0] == 'all': self.hold[port] = set()
                else: self.hold[port] -= buttons(a[0])
            elif op == 'poke': self.wr(int(a[0], 16), int(a[1]), int(a[2], 16))
            elif op == 'or': self.wr(int(a[0], 16), int(a[1]), self.rd(int(a[0], 16), int(a[1])) | int(a[2], 16))
            elif op == 'and': self.wr(int(a[0], 16), int(a[1]), self.rd(int(a[0], 16), int(a[1])) & int(a[2], 16))
            elif op == 'ai': self.ai = bool(a) and a[0] == 'on'
            elif op == 'aimon': self.aimon = bool(a) and a[0] == 'on'
            elif op == 'mark': self.out(frame, 'mark ' + (a[0] if a else '-'))
            elif op in ('dump', 'dumpv'):                        # Beetle: a state (tools/vdpsnap.py renders it)
                p = f'{self.prefix}_{a[0] if a else "dump"}'
                if self.states: open(p + '.state', 'wb').write(self.h.state_bytes())
                self.out(frame, 'dump ' + p)
            elif op == 'label': pass
            elif op in ('jump', 'jumpif'):
                if op == 'jump' or self.cond(a):
                    self.out(frame, ' '.join([op] + a))
                    self.k = next(j for j, (o, x) in enumerate(self.steps) if o == 'label' and x and x[0] == a[-1]) + 1
                    self.started = False
                    continue
            elif op == 'end':
                self.out(frame, 'end'); self.done = True
            else: raise SystemExit(f'macro: unknown step {op}')
            if not done: break
            if op not in ('mark', 'dump', 'dumpv', 'adjust', 'end', 'label'): self.out(frame, ' '.join([op] + a))
            self.k += 1; self.started = False
            if blocks: break
        return self.hold[0] | self.press[0], self.hold[1] | self.press[1]

    def ai_flags(self):
        """--ai-vs-ai's rule after each frame (harness.cpp ai_flags)"""
        recs = self.h.read(0x06033BE0, 60 * 0xB0)
        for cid in range(60):
            o = 0xB0 * cid
            if recs[o + 0x99] and recs[o + 0x97] == 0 and (recs[o + 0x82] or recs[o + 0x83]) and not recs[o + 0x96]:
                self.h.write(0x06033BE0 + o + 0x96, b'\x01')


def cmd_beetle(a):
    import ctypes as C
    sys.path.insert(0, os.path.join(ROOT, 'emu'))
    from libretro_host import Host
    os.makedirs(a.outdir, exist_ok=True)
    saves = prepare_saves(a.exe, a.save, a.outdir) if a.save else []
    bram = os.path.join(a.outdir, 'bram')
    shutil.rmtree(bram, ignore_errors=True); os.makedirs(bram)
    base = os.path.splitext(os.path.basename(a.disc))[0]
    cart = None
    for img, dev in saves:
        shutil.copyfile(img, os.path.join(bram, base + ('.bcr' if dev == 'cartridge' else '.bkr')))
        if dev == 'cartridge': cart = 'Backup Memory'
    kw = dict(saves=bram.replace('\\', '/'), audio=bool(a.wav))
    if a.cart: cart = {'4mb': 'Extended RAM (4MB)', 'backup': 'Backup Memory', 'none': 'None'}[a.cart]
    if cart: kw['options'] = {'beetle_saturn_cart': cart}
    # from a player's state: the stock core, which reads RetroArch's states (the tracing core's are its own)
    h = Host(core=STOCK_CORE if a.state else POKE_CORE, **kw)
    L = h.lib
    h.load_game(a.disc)
    if not a.state:
        L.retro_sf3trace_captures.restype = C.c_size_t
        L.retro_sf3trace_watch(0x06004000, 1)
        L.retro_sf3trace_set(4)
    ranges = parse_ranges(a.logic)
    lf = open(os.path.join(a.outdir, 'emu.logic'), 'wb') if ranges else None
    if lf: write_header(lf, ranges)
    hranges = parse_ranges(a.hash)
    hf = open(os.path.join(a.outdir, 'emu.hash'), 'w') if hranges else None
    hlast = None
    ff = open(os.path.join(a.outdir, 'emu.fhash'), 'w') if a.frame_hash else None
    flast = None
    log = open(os.path.join(a.outdir, 'emu.log'), 'w')
    m = Macro(read_steps(a.macro), h, log, os.path.join(a.outdir, 'emu'))
    m.states = not a.no_states
    entry, last, f = None, None, 0
    if a.state:                                              # a Beetle state (the player's own: read, never written):
        h.load_state(a.state)                                # its frames count from 0
        entry = 0
        if a.wav: h.audio = []
    b1, b2 = set(), set()
    while True:
        h.buttons = {RETRO[x] for x in b1}
        h.buttons2 = {RETRO[x] for x in b2}
        h.run(1)
        f += 1
        if entry is None:
            k = L.retro_sf3trace_captures(None, 0, 0)
            if k:
                buf = (C.c_uint32 * (6 * k))(); L.retro_sf3trace_captures(buf, k, 1)
                if any(buf[6 * i] & 0x1FFFFFFF == 0x06004000 for i in range(k)):
                    entry = f - 1; L.retro_sf3trace_set(0)
                    if a.wav: h.audio = h.audio[-1:] if h.audio else []
            if entry is None:
                if a.wav: h.audio = []
                continue
        rel = f - 1 - entry                                  # the frame just run (the PC's harness_frame(rel))
        if m.ai: m.ai_flags()
        if lf:
            b = b''.join(h.read(x, n) for x, n in ranges)
            if b != last:
                lf.write(struct.pack('<II', rel, h.r32(GFC)) + b); lf.flush(); last = b
        if hf:
            hs = [zlib.crc32(h.read(x, n)) for x, n in hranges]
            if hs != hlast:
                hf.write(f'{rel} {h.r32(GFC)} ' + ' '.join(f'{c:08x}' for c in hs) + '\n'); hlast = hs
        if ff and h.frame:
            data, fw, fh, pitch = h.frame
            r0, r1 = a.frame_rows
            fc = zlib.crc32(data[r0 * pitch:r1 * pitch])
            if fc != flast: ff.write(f'{rel} {fc:08x}\n'); flast = fc
        b1, b2 = m.frame(rel)
        if m.done or rel >= a.frames: break
        if rel % 3000 == 0: print(f'frame {rel}', file=sys.stderr, flush=True)
    if lf: lf.close()
    if hf: hf.close()
    if ff: ff.close()
    log.close()
    if a.wav:
        pcm = b''.join(h.audio)
        with wave.open(os.path.join(a.outdir, 'emu.wav'), 'wb') as w:
            w.setnchannels(2); w.setsampwidth(2); w.setframerate(int(round(h.sample_rate))); w.writeframes(pcm)
    print(json.dumps(dict(entry_frame=entry, frames=rel, step=m.k, of=len(m.steps), done=m.done)))
    return 0


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest='cmd', required=True)
    p = sub.add_parser('pc'); p.add_argument('exe')
    b = sub.add_parser('beetle'); b.add_argument('--exe', default=os.path.join(WORK, 'sf3pc', 'p5media', 'build',
                                                                               'sf3pc64.exe'))
    for q in (p, b):
        q.add_argument('disc'); q.add_argument('macro'); q.add_argument('outdir')
        q.add_argument('--frames', type=int, default=200000)
        q.add_argument('--logic', default='')
        q.add_argument('--hash', default='', help='ADDR:LEN,... CRC-32 per range each frame one changed (pc.hash / emu.hash)')
        q.add_argument('--wav', action='store_true')
        q.add_argument('--save', action='append')
    b.add_argument('--frame-hash', action='store_true', help="the CRC-32 of Beetle's output picture each frame it "
                   "changed (emu.fhash: what the display showed, for the PC's VRAM hashes)")
    b.add_argument('--state', help="start from this Beetle state instead of power-on (frames from 0; no saves)")
    b.add_argument('--cart', choices=['4mb', 'backup', 'none'], help="Beetle's cartridge (a state's own: 4mb)")
    b.add_argument('--no-states', action='store_true', help='dump steps only logged (no Beetle states written)')
    b.add_argument('--frame-rows', type=lambda x: tuple(int(v) for v in x.split('-')), default=(0, 1024),
                   help='the output rows hashed (A-B; default all)')
    p.add_argument('--seed'); p.add_argument('--vol'); p.add_argument('--pc-arg', action='append')
    a = ap.parse_args()
    if a.disc == 'S3': a.disc = S3
    sys.exit(cmd_pc(a) if a.cmd == 'pc' else cmd_beetle(a))


if __name__ == '__main__':
    main()
