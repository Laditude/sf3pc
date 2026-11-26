"""The Saturn BIOS's backup library as an oracle (local test only; nothing of it is kept or committed).

A Beetle state taken after the game's BUP_Init holds the library the BIOS copied into the game's buffer (0x0609B4F0)
and its work area with the function table (*0x06000354). Its functions are called here in SF3Sync's SH-2 interpreter
(tools/sh2emu.py, read-only) over a backup memory image of our own: what the real library answers for Stat, Dir,
Write, Read, Delete, Verify, GetDate and SetDate, and what it writes.

    from bios_oracle import Oracle
    o = Oracle(STATE)                 # internal memory from the state, or o.set_internal(img32k)
    o.stat(0, size) -> (ret, [6 words]);  o.dir(0, b'NAME', n) -> (ret, [entries]); o.write(...); ...
"""
import os, sys, struct
SF3 = os.environ.get('SF3SYNC_ROOT', os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', '..', 'SF3Sync', 'sf3sync'))
sys.path.insert(0, os.path.join(SF3, 'emu')); sys.path.insert(0, os.path.join(SF3, 'tools'))
from beetle import load, sections
import sh2emu

SCRATCH = 0x00300000          # buffers and a stack of our own (outside the Saturn's mapped ranges)


class Oracle:
    def __init__(self, state, cart_base=None, cart_img=None):
        self.c, self.s = load(state)
        c = self.c
        c.max_steps = 200_000_000
        self.work = c.rl(0x06000354)
        self.fn = [c.rl(self.work + 4 * k) for k in range(11)]
        self.scr = c.map(SCRATCH, 0x80000)
        self.bram = c._find(0x00180000)
        cart = self.s.get('CART_BACKUP')
        self.cart = None
        if cart:
            b = bytearray(bytes([255]) * 0x100000); b[1::2] = cart['ExtBackupRAM']
            self.cart = c.map(0x04000000, 0x100000, b)
        c.sr = 0xF0

    def set_cart(self, img):
        assert len(img) == 0x80000
        b = bytearray(bytes([255]) * 0x100000); b[1::2] = img
        self.cart.b[:] = b

    def cartimg(self):
        return bytes(self.cart.b[1::2])

    # the internal memory: 32 KB on the odd bytes of 0x00180000-0x0018FFFF
    def set_internal(self, img):
        assert len(img) == 0x8000
        b = bytearray(b'\xff' * 0x10000); b[1::2] = img
        self.bram.b[:] = b

    def internal(self):
        return bytes(self.bram.b[1::2])

    def call(self, k, *args):
        self.c.unmapped.clear()
        r = self.c.call(self.fn[k], *args, sp=SCRATCH + 0x80000 - 16)
        return r

    def put(self, off, data):
        self.scr.b[off:off + len(data)] = data
        return SCRATCH + off

    def get(self, off, n):
        return bytes(self.scr.b[off:off + n])

    def stat(self, dev, size):
        self.put(0x1000, b'\xAA' * 64)
        r = self.call(3, dev, size, SCRATCH + 0x1000)
        return sh2emu.s32(r), struct.unpack('>6I', self.get(0x1000, 24)), self.get(0x1000 + 24, 8)

    def dir(self, dev, name, n):
        nm = self.put(0x2000, name.ljust(12, b'\0'))
        self.put(0x3000, b'\xAA' * 36 * 32)
        r = self.call(7, dev, nm, n, SCRATCH + 0x3000)
        out = []
        for i in range(min(abs(sh2emu.s32(r)), 32)):
            out.append(self.get(0x3000 + 36 * i, 36))
        return sh2emu.s32(r), out

    def write(self, dev, name, comment, lang, date, data, mode):
        d = name.ljust(12, b'\0')[:12] + comment.ljust(11, b'\0')[:11] + bytes([lang]) + struct.pack('>II', date, len(data)) + b'\0\0\0\0'
        dp = self.put(0x2000, d)
        bp = self.put(0x10000, data)
        return sh2emu.s32(self.call(4, dev, dp, bp, mode))

    def read(self, dev, name, n):
        nm = self.put(0x2000, name.ljust(12, b'\0'))
        self.put(0x10000, b'\xAA' * (n + 16))
        r = self.call(5, dev, nm, SCRATCH + 0x10000)
        return sh2emu.s32(r), self.get(0x10000, n + 16)

    def delete(self, dev, name):
        nm = self.put(0x2000, name.ljust(12, b'\0'))
        return sh2emu.s32(self.call(6, dev, nm))

    def verify(self, dev, name, data):
        nm = self.put(0x2000, name.ljust(12, b'\0'))
        bp = self.put(0x10000, data)
        return sh2emu.s32(self.call(8, dev, nm, bp))

    def getdate(self, packed):
        self.put(0x4000, b'\xAA' * 8)
        self.call(9, packed, SCRATCH + 0x4000)
        return self.get(0x4000, 8)

    def setdate(self, t6):
        tp = self.put(0x4000, bytes(t6) + b'\0\0')
        return self.call(10, tp) & 0xFFFFFFFF

    def selpart(self, dev, part):
        return sh2emu.s32(self.call(1, dev, part))

    def format(self, dev):
        return sh2emu.s32(self.call(2, dev))


if __name__ == '__main__':
    o = Oracle(sys.argv[1])
    print('work', hex(o.work), 'fns', [hex(x) for x in o.fn])
    for dev in (0, 1, 2):
        r = o.stat(dev, 24344)
        print('stat', dev, r, 'unmapped', sorted(hex(a) for a in o.c.unmapped)[:12])
    print('dir', o.dir(0, b'SFORCE33', 4))
    print('dir1', o.dir(1, b'SFORCE33', 4))
