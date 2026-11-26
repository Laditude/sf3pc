"""python -I p0/tools/beetle_dmac_probe.py DISC.cue OUT.json   (SF3SYNC_ROOT set)

Beetle's master DMAC (the reference of OnChip::dmac, 26 Nov 2026): run one transfer with given SAR/DAR/TCR/CHCR from a stub on the master, read back the
destination bytes and the end SAR/DAR/TCR/CHCR."""
import os, sys, struct, json
ROOT = os.environ.get('SF3SYNC_ROOT')                        # SF3Sync's emu/libretro_host.py (read only)
sys.path.insert(0, os.path.join(ROOT, 'emu'))
import ctypes as C
from libretro_host import Host
CORE = 'P:/sf3-toolchain/beetle-saturn/mednafen_saturn_poke_libretro.dll'
CUE, OUT = sys.argv[1], sys.argv[2]
AT = 0x0600E722
T = 0x002F8000
SRC, DST = 0x002F0000, 0x002F4000

code = [0x0002, 0xCBF0, 0x400E,            # mask interrupts
        'LDT', 'LDB',                       # mov.l pT,r1 ; mov.l pB,r8
        0x5210, 0x5311, 0x5412, 0x5513,     # r2..r5 = SAR, DAR, TCR, CHCR params
        0x1820, 0x1831, 0x1842,             # write SAR, DAR, TCR
        0xE601, 0x186C,                     # DMAOR = 1
        0x1853,                             # CHCR (starts)
        'LDW',                              # mov.l pW,r9
        0x4910, 0x8BFD,                     # dt r9 ; bf
        0x5280, 0x5381, 0x5482, 0x5583,     # read SAR, DAR, TCR, CHCR
        0x1124, 0x1135, 0x1146, 0x1157,     # store at T+0x10..
        'LDM', 0x1178, 0xAFFE, 0x0009]
pool_idx = len(code)
if pool_idx % 2: code.append(0x0009); pool_idx += 1
pool = [T, 0xFFFFFF80, 0x00020000, 0x0000D0DE]
BASE = 0x202F9000            # the stub proper, cache-through low work RAM; AT only jumps there


def pc_ld(i, n, pi, base=BASE):
    pc = base + 2 * i + 4
    d = ((base + 2 * pool_idx + 4 * pi) - (pc & ~3)) // 4
    assert 0 <= d < 256
    return 0xD000 | n << 8 | d
for i, w in enumerate(code):
    if w == 'LDT': code[i] = pc_ld(i, 1, 0)
    elif w == 'LDB': code[i] = pc_ld(i, 8, 1)
    elif w == 'LDW': code[i] = pc_ld(i, 9, 2)
    elif w == 'LDM': code[i] = pc_ld(i, 7, 3)
blob = b''.join(struct.pack('>H', w) for w in code) + b''.join(struct.pack('>I', p) for p in pool)
# AT: mov.l @(pool),r0 ; jmp @r0 ; nop ; (pad) ; .long BASE
j = [0xD001 | 0, 0x402B, 0x0009]          # D0dd: dd fixed below
pc0 = AT + 4
jpool = (AT + 6 + 3) & ~3
j[0] = 0xD000 | ((jpool - (pc0 & ~3)) // 4)
jblob = b''.join(struct.pack('>H', w) for w in j)
jblob += bytes(jpool - AT - len(jblob)) + struct.pack('>I', BASE)

h = Host(core=CORE)
L = h.lib; L.retro_sf3trace_captures.restype = C.c_size_t
h.load_game(CUE)
L.retro_sf3trace_watch(0x06004000, 1); L.retro_sf3trace_set(4)
for f in range(3000):
    h.run(1)
    n = L.retro_sf3trace_captures(None, 0, 0)
    if n:
        buf = (C.c_uint32 * (6 * n))(); L.retro_sf3trace_captures(buf, n, 1)
        if 0x06004000 in [buf[6 * i] & 0x1FFFFFFF for i in range(n)]: break
L.retro_sf3trace_set(0)
h.run(350)
snap = h.state_bytes()
print('entry frame', f, flush=True)
EXP = bytes((i % 251) + 1 for i in range(0x4000))


def case(sar, dar, tcr, chcr, init=0xEE):
    h.load_state(snap)
    h.write(SRC, EXP)
    h.write(DST, bytes([init]) * 0x4000)
    h.write(T, struct.pack('>IIII', sar, dar, tcr, chcr) + b'\0' * 0x30)
    h.write(BASE & 0x0FFFFFFF, blob); h.write(AT, jblob)
    for _ in range(40):
        h.run(1)
        if h.r32(T + 0x20) == 0xD0DE: break
    else:
        return dict(error='stub did not finish')
    r = struct.unpack('>IIII', h.read(T + 0x10, 16))
    d = h.read(DST, 0x4000)
    ch = [i for i in range(0x4000) if d[i] != init]
    return dict(sar=f'{r[0]:08X}', dar=f'{r[1]:08X}', tcr=f'{r[2]:X}', chcr=f'{r[3]:08X}', changed=len(ch),
                span=(f'{ch[0]:X}-{ch[-1]:X}' if ch else None))

res = []
for name, chcr, tcrs in (('1B', 0x5201, (4, 10)), ('2B', 0x5601, (4, 10)), ('4B', 0x5A01, (4, 10)),
                         ('16B', 0x5E01, (1, 2, 4, 8, 0x20, 0x80))):
    for t in tcrs:
        r = case(SRC, DST, t, chcr); r.update(unit=name, tcr_in=t); res.append(r); print(json.dumps(r), flush=True)
for name, chcr, t, s, d in (('16B src fixed', 0x4E01, 4, SRC, DST), ('16B dst fixed', 0x1E01, 4, SRC, DST),
                            ('16B src dec', 0x6E01, 4, SRC + 0x100, DST + 0x100), ('16B dst dec', 0x9E01, 4, SRC, DST + 0x100)):
    r = case(s, d, t, chcr); r.update(unit=name, tcr_in=t); res.append(r); print(json.dumps(r), flush=True)
json.dump(res, open(OUT, 'w'), indent=1)
