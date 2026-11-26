"""Measure the BIOS backup library's behaviour through the oracle (bios_oracle.py) and write test vectors (JSON).

    python -I tools/saves/bios_measure.py STATE OUT.json [--dates N]      (measure_internal.json for bup_check.py)

STATE: a Beetle state taken after the game's BUP_Init (beetle_drive.py --state-at N, in Gabriel's room's file menu).

Every case starts from an image we make (a formatted device, or the result of earlier steps), runs the library and
records its answer and the device image afterwards (hex of the blocks in use), so the PC's implementation can be run
over the same operations and compared (p0/tests/bup_check).
"""
import sys, os, json, struct, random, argparse, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from bios_oracle import Oracle

HEAD = b'BackUpRam Format'


def empty(block, blocks):
    img = bytearray(block * blocks)
    img[:block] = HEAD * (block // 16)
    return img


def used_blocks(img, block):
    """the blocks holding something (non-zero) after the two reserved ones"""
    return [k for k in range(2, len(img) // block) if any(img[k * block:(k + 1) * block])]


def pattern(n, seed):
    r = random.Random(seed)
    return bytes(r.randrange(256) for _ in range(n))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('state'); ap.add_argument('out')
    ap.add_argument('--dates', type=int, default=2000)
    a = ap.parse_args()
    o = Oracle(a.state)
    B, N = 64, 512
    cases = []
    t0 = time.time()

    def snap(img):
        return {str(k): img[k * B:(k + 1) * B].hex() for k in used_blocks(img, B)}

    # A. stat on an empty device for sizes; write one file of each size into an empty device
    img = empty(B, N)
    o.set_internal(bytes(img))
    for s in [0, 1, 27, 28, 29, 30, 86, 87, 88, 1000, 24344, 29548, 29549, 29550, 40000]:
        r, st, tail = o.stat(0, s)
        cases.append(dict(op='stat', image='empty', dev=0, size=s, ret=r, st=st))
    sizes = [0, 1, 2, 27, 28, 29, 30, 57, 58, 59, 85, 86, 87, 88, 89, 100, 143, 144, 145, 146, 147, 200, 1000, 3333,
             12904, 16248, 24344, 29548, 29549]
    for s in sizes:
        o.set_internal(bytes(empty(B, N)))
        data = pattern(s, s)
        r = o.write(0, b'TEST_FILE01', b'COMMENT_XYZ', 0, 0x0113C60C, data, 0)
        img = bytearray(o.internal())
        rd = o.dir(0, b'', 8)
        rs = o.stat(0, 100)
        cases.append(dict(op='write1', size=s, ret=r, image=snap(img), dir=[e.hex() for e in rd[1]], dir_ret=rd[0],
                          stat=rs[1], stat_ret=rs[0]))
        print('write', s, r, len(used_blocks(img, B)), rd[1][0][32:34].hex() if rd[1] else None, time.time() - t0, flush=True)

    # B. a sequence: writes, a delete, writes into the hole, overwrites with both modes, reads, verifies
    o.set_internal(bytes(empty(B, N)))
    seq = []
    def step(desc, fn):
        r = fn()
        img = bytearray(o.internal())
        rd = o.dir(0, b'', 16)
        rs = o.stat(0, 0)
        seq.append(dict(step=desc, ret=r if not isinstance(r, tuple) else [r[0], r[1].hex()], image=snap(img),
                        dir=[e.hex() for e in rd[1]], dir_ret=rd[0], stat=rs[1]))
        print('seq', desc, r if not isinstance(r, tuple) else r[0], flush=True)
    dA, dB, dC, dD, dE = pattern(1000, 1), pattern(2000, 2), pattern(500, 3), pattern(1500, 4), pattern(3000, 5)
    step('write A 1000', lambda: o.write(0, b'FILE_A', b'cA', 0, 100, dA, 0))
    step('write B 2000', lambda: o.write(0, b'FILE_B', b'cB', 1, 200, dB, 0))
    step('write C 500', lambda: o.write(0, b'FILE_C', b'cC', 2, 300, dC, 0))
    step('delete B', lambda: o.delete(0, b'FILE_B'))
    step('write D 1500', lambda: o.write(0, b'FILE_D', b'cD', 0, 400, dD, 0))
    step('write E 3000', lambda: o.write(0, b'FILE_E', b'cE', 0, 500, dE, 0))
    step('write A again mode 0 (1200)', lambda: o.write(0, b'FILE_A', b'cA2', 0, 600, pattern(1200, 6), 0))
    step('write A again mode 1 (900)', lambda: o.write(0, b'FILE_A', b'cA3', 0, 700, pattern(900, 7), 1))
    step('write C again mode 1 (5000)', lambda: o.write(0, b'FILE_C', b'cC2', 0, 800, pattern(5000, 8), 1))
    step('read D', lambda: o.read(0, b'FILE_D', 1500))
    step('read missing', lambda: o.read(0, b'FILE_Z', 16))
    step('read prefix FILE_', lambda: o.read(0, b'FILE_', 16))
    step('verify D same', lambda: o.verify(0, b'FILE_D', dD))
    step('verify D other', lambda: o.verify(0, b'FILE_D', pattern(1500, 99)))
    step('verify missing', lambda: o.verify(0, b'FILE_Z', dD))
    step('delete missing', lambda: o.delete(0, b'FILE_Z'))
    step('delete prefix FILE_', lambda: o.delete(0, b'FILE_'))
    step('write big no room', lambda: o.write(0, b'BIG', b'cBig', 0, 900, pattern(29000, 9), 0))
    step('dir n=0', lambda: o.dir(0, b'', 0)[0])
    step('dir n=1', lambda: o.dir(0, b'FILE', 1)[0])
    step('dir FILE_D exact', lambda: o.dir(0, b'FILE_D', 4)[0])
    step('dir FILE_D0 longer', lambda: o.dir(0, b'FILE_D0', 4)[0])
    step('write long name 12', lambda: o.write(0, b'ABCDEFGHIJKL', b'cL', 0, 950, pattern(10, 10), 0))
    step('dir ABCDEFGHIJK', lambda: o.dir(0, b'ABCDEFGHIJK', 4)[0])
    step('format', lambda: o.format(0))
    step('selpart 0 0', lambda: o.selpart(0, 0))
    step('selpart 0 1', lambda: o.selpart(0, 1))
    step('selpart 1 0', lambda: o.selpart(1, 0))
    step('stat dev 1', lambda: o.stat(1, 0)[0])
    step('read dev 1', lambda: o.read(1, b'FILE_A', 4)[0])
    step('write dev 1', lambda: o.write(1, b'FILE_X', b'x', 0, 1, b'abc', 0))
    step('delete dev 1', lambda: o.delete(1, b'FILE_X'))
    step('verify dev 1', lambda: o.verify(1, b'FILE_X', b'abc'))
    step('dir dev 2', lambda: o.dir(2, b'', 4)[0])

    # C. dates: GetDate over days 1980-2050 at a few times, and random packed values; SetDate on each result and on
    # out-of-range fields
    dates = []
    rnd = random.Random(7)
    vals = [0, 1, 59, 60, 1439, 1440, 0xFFFFFFFF, 0x7FFFFFFF, 0x80000000]
    for d in range(0, 366 * 72, 1):
        if d % 5 == 0 or (d % 365) in range(55, 62) or (d % 365) in range(360, 366) or (d % 366) in range(358, 366):
            vals.append(d * 1440 + rnd.randrange(1440))
    vals += [rnd.randrange(1 << 32) for _ in range(a.dates)]
    for v in vals:
        g = o.getdate(v)
        s = o.setdate(g[:6])
        dates.append([v, g[:6].hex(), g[6:8].hex(), s])
    print('getdate', len(vals), time.time() - t0, flush=True)
    sets = []
    for t in [(0, 1, 1, 0, 0, 0), (0, 12, 31, 23, 59, 0), (0, 12, 32, 0, 0, 0), (1, 1, 1, 0, 0, 0), (0, 2, 29, 0, 0, 0),
              (0, 3, 1, 0, 0, 0), (1, 2, 29, 0, 0, 0), (1, 3, 1, 0, 0, 0), (0, 0, 1, 0, 0, 0), (0, 13, 1, 0, 0, 0),
              (0, 1, 0, 0, 0, 0), (0, 1, 1, 24, 0, 0), (0, 1, 1, 0, 60, 0), (0, 1, 1, 25, 61, 0), (255, 12, 31, 23, 59, 6),
              (46, 11, 26, 12, 0, 4), (44, 12, 31, 12, 0, 0), (44, 2, 29, 12, 0, 0), (44, 3, 1, 12, 0, 0),
              (120, 2, 29, 0, 0, 0), (120, 3, 1, 0, 0, 0), (20, 2, 29, 0, 0, 0), (100, 1, 1, 0, 0, 0)]:
        sets.append([list(t), o.setdate(t)])
    json.dump(dict(block=B, blocks=N, cases=cases, seq=seq, dates=dates, sets=sets), open(a.out, 'w'), indent=0)
    print('done', time.time() - t0)


if __name__ == '__main__':
    main()
