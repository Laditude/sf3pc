"""The PC program as a test's host (P5): the run driven frame by frame through sf3pc64's --control channel
(p0/src/harness.cpp), with the small interface SF3Sync's emulator host has (run, read, write, the pad), so a test's
rules (tools/p5_story.py) drive the PC and Beetle alike.

    from pc_host import PcHost, BeetleHost
    h = PcHost(EXE, DISC, OUT_DIR, args=['--saves', DIR, '--hang-frames', '3600'], watch=[(0x06023B04, 4), ...])
    while h.alive:
        h.buttons = {'A'} if h.frame % 40 < 4 else set()
        h.run(1)
        if h.r32(0x06023B04) == ...: ...
    h.close()

PcHost: sf3pc64 DISC --headless --control OUT_DIR/pc_stdout.txt (the program's own output), its errors in
OUT_DIR/pc_stderr.txt. `frame` is the program's frame count (from 1ST's entry), `gf` 1ST's game-frame counter.
Reads inside the watched ranges come from the stop's report (no round trip); others ask the program. When the program
ends (a fatal stop, a crash, the frames done) `alive` turns False, `exit` holds its exit code and run() returns
False.

BeetleHost: Beetle (SF3Sync's emu/libretro_host.py, POKE_CORE; only through the project's own host) from power-on,
`frame` counted from 1ST's entry as the PC counts it (frames before it run on their own).
"""
import os, sys, struct, subprocess

SATURN_BITS = {'RIGHT': 0x8000, 'LEFT': 0x4000, 'DOWN': 0x2000, 'UP': 0x1000, 'START': 0x0800, 'A': 0x0400,
               'C': 0x0200, 'B': 0x0100, 'R': 0x0080, 'X': 0x0040, 'Y': 0x0020, 'Z': 0x0010, 'L': 0x0008}
# Saturn buttons -> the libretro pad (the project's Beetle map, as lockstep_input.py's)
RETRO = {'UP': 4, 'DOWN': 5, 'LEFT': 6, 'RIGHT': 7, 'START': 3, 'A': 0, 'B': 8, 'C': 11, 'X': 1, 'Y': 9, 'Z': 10,
         'L': 12, 'R': 13}


def bits_of(names):
    b = 0
    for n in names: b |= SATURN_BITS[n]
    return b


class PcEnded(Exception):
    pass


class PcHost:
    def __init__(self, exe, disc, out, args=(), watch=(), env=None):
        os.makedirs(out, exist_ok=True)
        self.out = out
        self.log = os.path.join(out, 'pc_stdout.txt')
        self.errf = os.path.join(out, 'pc_stderr.txt')
        self._err = open(self.errf, 'wb')
        self.watch = list(watch)
        cmd = [exe, disc, '--headless', '--control', self.log]
        if self.watch: cmd += ['--control-watch', ','.join(f'{a:08X}:{n:X}' for a, n in self.watch)]
        cmd += list(args)
        self.cmd = cmd
        self.p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=self._err, bufsize=0,
                                  env=env)
        self.alive, self.exit = True, None
        self.frame, self.gf, self.snap = 0, 0, b''
        self._buttons, self._sent = frozenset(), 0
        self._buttons2, self._sent2 = frozenset(), 0
        self._offs = []
        o = 0
        for a, n in self.watch: self._offs.append((a, n, o)); o += n
        self._report()

    # the channel
    def _readn(self, n):
        b = bytearray()
        while len(b) < n:
            c = self.p.stdout.read(n - len(b))
            if not c: raise PcEnded()
            b += c
        return bytes(b)

    def _report(self):
        try:
            tag, fr, gf, n = struct.unpack('<4I', self._readn(16))
            if tag != 0x4C544346: raise RuntimeError(f'--control: bad report {tag:#x}')
            self.frame, self.gf, self.snap = fr, gf, self._readn(n)
        except (PcEnded, OSError):
            self._ended()

    def _ended(self):
        self.alive = False
        try: self.p.stdin.close()
        except OSError: pass
        self.exit = self.p.wait()
        self._err.close()

    def _cmd(self, line):
        if not self.alive: return False
        try:
            self.p.stdin.write((line + '\n').encode())
            return True
        except OSError:
            self._ended()
            return False

    # the host's interface
    def run(self, n=1):
        if not self.alive: return False
        if self._buttons != self._sent:
            self._cmd(f'b 1 {bits_of(self._buttons):X}'); self._sent = self._buttons
        if self._buttons2 != self._sent2:
            self._cmd(f'b 2 {bits_of(self._buttons2):X}'); self._sent2 = self._buttons2
        if not self._cmd(f'c {n}'): return False
        self._report()
        return self.alive

    def read(self, addr, n):
        for a, ln, o in self._offs:
            if a <= addr and addr + n <= a + ln: return self.snap[o + addr - a:o + addr - a + n]
        if not self._cmd(f'r {addr:X} {n:X}'): return bytes(n)
        try:
            tag, ln = struct.unpack('<2I', self._readn(8))
            return self._readn(ln)
        except PcEnded:
            self._ended()
            return bytes(n)

    def call(self, addr, *args):
        """(SYNTHETIC, test only) the game's function at ADDR (an ORIG address of a resident module) called between frames with up to
        four arguments (harness.cpp's `f`): its result (s32), or None when it is not resident"""
        if not self._cmd('f %X %s' % (addr, ' '.join('%X' % (a & 0xFFFFFFFF) for a in (list(args) + [0, 0, 0, 0])[:4]))): return None
        try:
            tag, ln = struct.unpack('<2I', self._readn(8))
            found, r = struct.unpack('<Ii', self._readn(ln))
            return r if found else None
        except PcEnded:
            self._ended()
            return None

    def write(self, addr, data):
        self._cmd(f'w {addr:X} {bytes(data).hex()}')
        for a, ln, o in self._offs:                          # the snapshot follows the write
            lo, hi = max(a, addr), min(a + ln, addr + len(data))
            if lo < hi:
                s = bytearray(self.snap)
                s[o + lo - a:o + hi - a] = data[lo - addr:hi - addr]
                self.snap = bytes(s)

    def r8(self, a): return self.read(a, 1)[0]
    def r16(self, a): return struct.unpack('>H', self.read(a, 2))[0]
    def r32(self, a): return struct.unpack('>I', self.read(a, 4))[0]

    @property
    def buttons(self): return set(self._buttons)
    @buttons.setter
    def buttons(self, names): self._buttons = frozenset(names)
    @property
    def buttons2(self): return set(self._buttons2)
    @buttons2.setter
    def buttons2(self, names): self._buttons2 = frozenset(names)

    def dump(self, prefix):
        """work RAM and the VDP snapshot now (prefix.l.bin, .h.bin, .vdps)"""
        self._cmd(f'd {prefix}')

    def close(self):
        if self.alive:
            self._cmd('q')
            try: self.p.stdin.close()
            except OSError: pass
            self.exit = self.p.wait()
            self.alive = False
            self._err.close()

    def text(self):
        """the program's output so far (its log and its errors)"""
        t = ''
        for f in (self.log, self.errf):
            if os.path.exists(f): t += open(f, errors='replace').read()
        return t


class BeetleHost:
    """Beetle from power-on with the PC host's interface; frame counts from 1ST's entry as the PC's"""
    def __init__(self, disc, sf3sync_root, saves=None, cart=None, frames_cap=None, wav=None):
        sys.path.insert(0, os.path.join(sf3sync_root, 'emu'))
        sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'p0', 'tools'))
        import ctypes as C
        from libretro_host import Host
        import lockstep_pc as LP
        kw = {}
        if saves: kw['saves'] = saves.replace('\\', '/')
        if cart: kw['options'] = {'beetle_saturn_cart': {'none': 'None', 'backup': 'Backup Memory',
                                                         '4mb': 'Extended RAM (4MB)'}[cart]}
        self.wav = wav                                       # (a WAV of the sound from 1ST's entry on, written at close)
        if wav: kw['audio'] = True
        self.h = Host(core=LP.POKE_CORE, **kw)
        self.C = C
        L = self.h.lib
        L.retro_sf3trace_captures.restype = C.c_size_t
        self.h.load_game(disc)
        self.watched = set()
        self.watch_fn(0x06004000)
        self.alive, self.exit = True, None
        self.frame, self.hits, self.frame_hook = 0, set(), None
        self._buttons, self._buttons2 = frozenset(), frozenset()
        for f in range(3000):                                # to 1ST's entry: frame 0 there, as the PC's count
            self.h.run(1)
            if 0x06004000 in self._captures(): break
            if wav: self.h.audio = []
        if wav: self.h.audio = self.h.audio[-1:]          # (the entry frame's sound on, as the PC's WAV)
        self.gf = self.r32(0x06029A18)

    def watch_fn(self, addr):
        self.watched.add(addr)
        self.h.lib.retro_sf3trace_watch(addr, 1)
        self.h.lib.retro_sf3trace_set(4)

    def _captures(self):
        C, L = self.C, self.h.lib
        k = L.retro_sf3trace_captures(None, 0, 0)
        if not k: return set()
        buf = (C.c_uint32 * (6 * k))(); L.retro_sf3trace_captures(buf, k, 1)
        return {buf[6 * i] & 0x1FFFFFFF for i in range(k)}

    def run(self, n=1):
        self.h.buttons = {RETRO[b] for b in self._buttons}
        self.h.buttons2 = {RETRO[b] for b in self._buttons2}
        hits = set()
        for _ in range(n):
            self.h.run(1)
            self.frame_hits = self._captures()               # (the frame's own: the hook may look at them)
            hits |= self.frame_hits
            self.frame += 1
            self.gf = self.r32(0x06029A18)
            if self.frame_hook: self.frame_hook()            # the test's own work after each frame (the PC's harness
                                                             # does its --ai-vs-ai flags at the same point)
        self.hits = hits                                      # watched functions entered in those frames
        return True

    def read(self, a, n): return bytes(self.h.read(a, n))
    def write(self, a, data): self.h.write(a, bytes(data))
    def r8(self, a): return self.read(a, 1)[0]
    def r16(self, a): return struct.unpack('>H', self.read(a, 2))[0]
    def r32(self, a): return struct.unpack('>I', self.read(a, 4))[0]

    @property
    def buttons(self): return set(self._buttons)
    @buttons.setter
    def buttons(self, names): self._buttons = frozenset(names)
    @property
    def buttons2(self): return set(self._buttons2)
    @buttons2.setter
    def buttons2(self, names): self._buttons2 = frozenset(names)

    def close(self):
        if self.wav and self.alive:
            import wave
            with wave.open(self.wav, 'wb') as w:
                w.setnchannels(2); w.setsampwidth(2); w.setframerate(int(round(self.h.sample_rate)))
                w.writeframes(b''.join(self.h.audio))
        self.alive = False
