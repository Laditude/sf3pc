"""Random SCU DSP programs for dsp_cases.py: operation words with random ALU, X, Y and D1 fields (the unused codes
included now and then), load immediates (conditional too), forward jumps, LPS repeats, bounded BTM loops and DMA
blocks to and from test areas of work RAM-H, VDP1 VRAM and the cartridge RAM, from random registers and data RAM.
Every program ends: jumps go forward only, loops are counted and their bodies do not touch LOP or TOP.
"""
import random

E = 0xF0000000
AREAS = [0x060B0000, 0x05C50000, 0x02500000]


def rand_op(r, loop_body=False):
    alu = r.choice([0, 0, 1, 2, 3, 4, 5, 6, 8, 9, 10, 11, 15, 15, 7, 12, 13, 14] if r.random() < 0.05 else
                   [0, 0, 1, 2, 3, 4, 5, 6, 8, 9, 10, 11, 15])
    x = r.randrange(8)
    y = r.randrange(8)
    if r.random() < 0.3: x = 0
    if r.random() < 0.3: y = 0
    d1 = r.choice([0, 1, 1, 3, 3, 3] + ([2] if r.random() < 0.03 else []))
    dsts = [0, 1, 2, 3, 4, 5, 12, 13, 14, 15, 0, 1, 2, 3] + ([] if loop_body else [10, 11, 6, 7])
    if r.random() < 0.03: dsts += [8, 9]
    dst = r.choice(dsts)
    if d1 == 3:
        src = r.choice([0, 1, 2, 3, 4, 5, 6, 7, 9, 10] + ([8, 11, 12, 13, 14, 15] if r.random() < 0.03 else []))
        low = src
    else:
        low = r.randrange(256)
    w = alu << 26 | x << 23 | r.randrange(8) << 20 | y << 17 | r.randrange(8) << 14 | d1 << 12 | dst << 8 | low
    if d1 in (1, 3) and dst == 5 and r.random() < 0.8: w |= 1 << 23        # the assembler's habit (D1 -> PL)
    return w & 0x3FFFFFFF


def rand_mvi(r, loop_body=False):
    dsts = [0, 1, 2, 3, 4, 5] + ([] if loop_body else [10, 6, 7])
    if r.random() < 0.03: dsts += [8, 9, 11, 13, 14, 15]
    d = r.choice(dsts)
    if r.random() < 0.4:
        c = r.choice([0x41, 0x42, 0x43, 0x44, 0x48, 0x61, 0x62, 0x63, 0x64, 0x68])
        return 0x80000000 | d << 26 | c << 19 | r.randrange(1 << 19)
    return 0x80000000 | d << 26 | r.randrange(1 << 25)


def dma_block(r):
    area = r.choice(AREAS)
    addr = area + r.randrange(0x4000) & ~3
    to_d0 = r.random() < 0.5
    field = r.randrange(8)
    hold = r.random() < 0.2
    out = [0x80000000 | (7 if to_d0 else 6) << 26 | ((addr >> 2) & 0x1FFFFFF)]        # MVI #addr,WA0/RA0
    if r.random() < 0.3:
        s = r.randrange(8)
        w = 0xC0000000 | field << 15 | hold << 14 | 1 << 13 | to_d0 << 12 | r.randrange(4) << 8 | s
    else:
        n = r.choice([1, 2, 3, 4, 7, 16, 33, 64, 0, r.randrange(256)])
        w = 0xC0000000 | field << 15 | hold << 14 | to_d0 << 12 | r.randrange(4) << 8 | n
    out.append(w)
    if r.random() < 0.7:                                                          # wait for T0, counting in A
        out += [('wait',), 0x10040000]                                            # JMP T0,self; ADD; MOV ALU,A
    return out


def program(r):
    words = []
    safe = []                                                                    # where a jump may land
    n = r.randrange(8, 48)
    while len(words) < n:
        safe.append(len(words))
        k = r.random()
        if k < 0.62:
            words.append(rand_op(r))
        elif k < 0.75:
            words.append(rand_mvi(r))
        elif k < 0.80:
            words.append(('jmp', r.choice([0, 0x41, 0x42, 0x43, 0x44, 0x48, 0x61, 0x62, 0x63, 0x64, 0x68]), r.random()))
        elif k < 0.85:
            words += [0x00001A00 | r.randrange(6), 0xE8000000, rand_op(r) if r.random() < 0.8 else rand_mvi(r)]
        elif k < 0.90:
            body = [rand_op(r, True) for _ in range(r.randrange(1, 4))]
            words += [0x00001A00 | r.randrange(5), ('top',)] + body + [0xE0000000, rand_op(r, True)]
        else:
            words += dma_block(r)
    safe.append(len(words))
    words.append(r.choice([0xF0000000, 0xF8000000]))
    # resolve: forward jumps (to the start of a later piece), loop tops, T0 waits
    out = []
    for i, w in enumerate(words):
        if isinstance(w, tuple):
            if w[0] == 'jmp':
                later = [t for t in safe if t > i + 1] or [len(words) - 1]
                out.append(0xD0000000 | w[1] << 19 | later[int(w[2] * min(len(later), 4))])
            elif w[0] == 'top':
                out.append(0x00001B00 | (i + 1))                                   # MOV i+1,TOP
            elif w[0] == 'wait':
                out.append(0xD3400000 | i)                                         # JMP T0,self (NOP slot next)
        else:
            out.append(w)
    return out


def cases(count, seed=1):
    r = random.Random(seed)
    out = []
    for k in range(count):
        prog = program(r)
        regs = dict(ac=r.getrandbits(48), p=r.getrandbits(48), rx=r.getrandbits(32), ry=r.getrandbits(32),
                    ct=[r.randrange(64) for _ in range(4)], z=r.randrange(2), s=r.randrange(2), c=r.randrange(2),
                    v=r.randrange(2), e=0, lop=r.randrange(4096), top=r.randrange(256),
                    ra0=AREAS[0] >> 2, wa0=AREAS[0] >> 2)
        data = [[r.getrandbits(32) for _ in range(64)] for _ in range(4)]
        if r.random() < 0.5:                                                        # small counts for DMAs from RAM
            for b in range(4):
                for i in range(64):
                    if r.random() < 0.5: data[b][i] &= 0x3F
        mem = [(a, bytes(r.getrandbits(8) for _ in range(0x100))) for a in AREAS]
        out.append({'name': f'rnd{seed}_{k:04d}', 'prog': prog, 'start_pc': 0, 'regs': regs, 'data': data, 'mem': mem})
    return out
