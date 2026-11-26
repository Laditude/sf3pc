"""The BIOS's backup library on a 4 Mbit backup cartridge (device 1), through the oracle (bios_oracle.py): Stat over
sizes on the state's cartridge and an empty one, and one write of each of a set of sizes into an empty cartridge
(the result, the directory entry, Stat after, the image's blocks). Writes OUT.json (measure_cart.json for
p0/tests/bup_check.py).

    python -I tools/saves/bios_measure_cart.py STATE OUT.json

STATE: a Beetle state with the core option beetle_saturn_cart = "Backup Memory", taken after the game's BUP_Init
(beetle_drive.py --cart backup --state-at N, in Gabriel's room's file menu).
"""
import sys, os, json
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from bios_oracle import Oracle

o = Oracle(sys.argv[1])
for s in (0, 1, 476, 477, 24344):
    print('stat1', s, o.stat(1, s))
print('dir1', o.dir(1, b'', 4))
img = bytearray(b'BackUpRam Format' * 32 + bytes(0x80000 - 512))
o.set_cart(bytes(img))
for s in (0, 476, 477, 982, 983, 984, 24344):
    print('empty stat1', s, o.stat(1, s))
out = []
for s in (0, 1, 476, 477, 478, 982, 983, 984, 1000, 12904, 16248, 24344):
    o.set_cart(bytes(img))
    r = o.write(1, b'CART_T', b'cmt', 0, 1234, bytes((i * 7) & 255 for i in range(s)), 0)
    d = o.dir(1, b'', 4)
    st = o.stat(1, 0)
    ci = o.cartimg()
    used = [k for k in range(2, 1024) if any(ci[k * 512:(k + 1) * 512])]
    print('write1', s, r, 'blocks', d[1][0][32:34].hex() if d[1] else None, 'nonzero', len(used), 'stat', st[1])
    out.append(dict(size=s, ret=r, dir=[e.hex() for e in d[1]], stat=st[1],
                    image={str(k): ci[k * 512:(k + 1) * 512].hex() for k in used}))
json.dump(out, open(sys.argv[2], 'w'))
