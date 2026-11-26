"""Directed SCU DSP cases for dsp_cases.py (run in Beetle and in the interpreter, compared): every instruction class,
the bus conflict rules, the flags, flow control with its delay slots, LPS/BTM, END/ENDI, the DMA's add modes on each
bus, its counts and timing, program RAM DMA, and the encodings the manual leaves unused. Our own programs.
"""
import os, sys, struct, itertools
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..', 'tools'))
from dspdis import asm

WH, CART, VDP1, WL = 0x060C0000, 0x02500000, 0x05C70000, 0x00280000
REGS = dict(ac=0x123489ABCDEF, p=0x567811111111, rx=0x11, ry=0x22, ct=[0, 0, 0, 0], z=0, s=0, c=0, v=0, e=0,
            lop=0, top=0, ra0=WH >> 2, wa0=WH >> 2)
DATA = [[((b + 1) << 28) | (i * 0x10101) for i in range(64)] for b in range(4)]
OUT = []


def P(lines):
    return [asm(x) if isinstance(x, str) else x for x in lines]


def C(name, lines, regs=None, data=None, mem=(), start=0, fill=None):
    prog = P(lines)
    if fill is not None:
        full = [fill] * 256
        for i, w in enumerate(prog): full[(start + i) & 255] = w
        prog = full
    elif start:
        full = [0xF0000000] * 256
        for i, w in enumerate(prog): full[(start + i) & 255] = w
        prog = full
    OUT.append({'name': name, 'prog': prog, 'start_pc': start, 'regs': dict(REGS, **(regs or {})),
                'data': data or DATA, 'mem': list(mem)})


def words(ws):
    return b''.join(struct.pack('>I', w & 0xFFFFFFFF) for w in ws)


def cases():
    OUT.clear()
    # ---- the ALU: every code, on values that exercise carries, signs and the halves ----
    vals = [(0x123489ABCDEF, 0x567811111111), (0x5, 0x6), (0x6, 0x6), (0xFFFFFFFF, 0x1), (0x7FFFFFFF, 0x1),
            (0x80000000, 0x80000000), (0xFFFFFFFFFFFF, 0x1), (0x7FFFFFFFFFFF, 0x1), (0x0000FFFFFFFF, 0x1),
            (0x800000000000, 0xFFFFFFFFFFFF), (0x0, 0x0), (0xFFFF00000001, 0x1)]
    for op in range(16):
        for k, (a, p) in enumerate(vals):
            if op in (0, 7, 12, 13, 14) and k > 1: continue
            w = op << 26 | asm('MOV ALU,A; MOV ALL,MC0')
            C(f'alu{op:X}_v{k}', [w, 'MOV ALH,MC0', 'MOV ALL,MC0'], regs=dict(ac=a, p=p))
        C(f'alu{op:X}_flagsin', [op << 26], regs=dict(ac=0x80000001, p=0x80000001, z=1, s=1, c=1, v=1))
    C('v_sticky', ['ADD; MOV ALU,A', 'ADD'], regs=dict(ac=0x7FFFFFFF, p=1))
    C('nop_alu_passes_a', ['MOV ALU,A; MOV ALL,MC0', 'MOV ALH,MC0'])
    C('alu_not_retained', ['OR; MOV ALL,MC0', 'MOV ALL,MC0', 'MOV ALU,A'])
    # ---- moves and sign extension ----
    for s in ('M0', 'MC1', 'M2', 'MC3'):
        C(f'mov_{s}_A', [f'MOV {s},A'], data=[[0x80000000 | b] * 64 for b in range(4)])
        C(f'mov_{s}_P', [f'MOV {s},P'], data=[[0x80000000 | b] * 64 for b in range(4)])
        C(f'mov_{s}_X_Y', [f'MOV {s},X; MOV {s},Y'])
    for imm in (-128, -5, 0, 5, 127):
        for d in ('MC0', 'MC2', 'RX', 'PL', 'RA0', 'WA0', 'LOP', 'TOP', 'CT0', 'CT3'):
            C(f'd1imm_{d}_{imm}', [f'MOV {imm},{d}'])
    C('d1_pl_no_bit23', [asm('MOV -5,PL') & ~(1 << 23)])
    C('d1_pl_no_bit23_pos', [asm('MOV 5,PL') & ~(1 << 23)])
    for s in ('M0', 'M1', 'MC2', 'MC3', 'ALL', 'ALH'):
        for d in ('MC0', 'MC1', 'RX', 'PL', 'LOP', 'TOP', 'CT2'):
            C(f'd1mov_{s}_{d}', [f'OR; MOV {s},{d}'])
    for src in (8, 11, 12, 13, 14, 15):
        C(f'd1src_unused{src}', [3 << 12 | 0 << 8 | src, 3 << 12 | 4 << 8 | src])
    for dst in (8, 9):
        C(f'd1dst_unused{dst}', [1 << 12 | dst << 8 | 0x55, 3 << 12 | dst << 8 | 1])
    C('d1_op2', [2 << 12 | 0 << 8 | 0x55, 2 << 12 | 4 << 8 | 0x01])
    C('x_field_1', [1 << 23, 1 << 23 | 3 << 20])
    for imm in (-0x1000000, -1, 0, 0x7FFFFF, 0xFFFFFF):
        for d in ('MC0', 'MC3', 'RX', 'PL', 'RA0', 'WA0', 'LOP'):
            C(f'mvi_{d}_{imm}', [f'MVI #{imm},{d}'])
    for d in (8, 9, 11, 13, 14, 15):
        C(f'mvi_unused{d}', [0x80000000 | d << 26 | 0x1234, 0x80000000 | d << 26 | 0x2000000 | 0x61 << 19 | 0x5])
    for c in ('Z', 'NZ', 'S', 'NS', 'C', 'NC', 'T0', 'NT0', 'ZS', 'NZS'):
        for fl in ((0, 0, 0), (1, 0, 0), (0, 1, 0), (0, 0, 1), (1, 1, 1)):
            C(f'mvic_{c}_{fl[0]}{fl[1]}{fl[2]}', [f'MVI #-3,MC0,{c}', f'MVI #7,PL,{c}'], regs=dict(z=fl[0], s=fl[1], c=fl[2]))
    # ---- the multiplier ----
    C('mul_timing', ['MOV M0,X; MOV M1,Y', 'MOV MUL,P; MOV M2,X', 'MOV MUL,P'], data=[[3] * 64, [5] * 64, [7] * 64, [0] * 64])
    for rx, ry in ((0xFFFFFFFE, 0x7FFFFFFF), (0x80000000, 0x80000000), (0x12345678, 0x9ABCDEF0), (0xFFFFFFFF, 0xFFFFFFFF)):
        C(f'mul_{rx:08X}_{ry:08X}', ['MOV MUL,P', 'AD2; MOV ALU,A; MOV MUL,P'], regs=dict(rx=rx, ry=ry))
    C('mul_same_insn_x', ['MOV M2,X; MOV MUL,P'])
    C('alu_old_operands', ['ADD; MOV M0,P; MOV M1,A'])
    # ---- bus conflicts (the matrix of D1 writes against reads of the same RAM) ----
    for src, x, y in itertools.product(['5', 'M1', 'MC1', 'M2', 'MC2', 'ALL'], [None, 'M1', 'MC1', 'MC2'], [None, 'M1', 'MC1', 'MC2']):
        parts = ([f'MOV {x},X'] if x else []) + ([f'MOV {y},Y'] if y else []) + [f'MOV {src},MC1']
        C(f'conf_{src}_{x}_{y}', ['; '.join(parts)], regs=dict(ct=[0, 1, 1, 0]))
    C('conf_ct_write_wins', ['MOV MC0,X; MOV M0,Y; MOV 9,CT0'])
    C('conf_ct_from_mc_same', ['MOV MC0,CT0'], regs=dict(ct=[3, 0, 0, 0]))
    C('conf_y_both_mc', ['MOV MC1,Y; MOV MC1,A'])
    C('conf_xp_ya_same', ['MOV MC0,P; MOV MC0,A'])
    C('conf_rx_d1_wins', ['MOV M1,X; MOV 9,RX'])
    C('conf_pl_d1_wins', ['MOV M1,P; MOV 9,PL'])
    C('conf_mul_d1_wins', ['MOV MUL,P; MOV 9,PL'])
    C('ct_wrap', ['MOV MC0,X', 'MOV 9,MC0'], regs=dict(ct=[63, 0, 0, 0]))
    C('mvi_ct_wrap', ['MVI #77,MC0', 'MVI #78,MC0'], regs=dict(ct=[63, 0, 0, 0]))
    # ---- flow ----
    mk = lambda k: f'MOV {k},MC0'
    z = [[0] * 64 for _ in range(4)]
    r0 = dict(ac=0, p=1, ct=[0, 0, 0, 0])
    C('jmp_slot', [mk(1), 'JMP 4', mk(2), mk(3), mk(4)], data=z, regs=r0)
    C('jmp_in_slot', [mk(1), 'JMP 5', 'JMP 7', mk(3), mk(4), mk(5), mk(6), mk(7)], data=z, regs=r0)
    for c in ('Z', 'NZ', 'S', 'NS', 'C', 'NC', 'T0', 'NT0', 'ZS', 'NZS'):
        for fl in ((0, 0, 0), (1, 0, 0), (0, 1, 0), (0, 0, 1), (1, 1, 0)):
            C(f'jmp_{c}_{fl[0]}{fl[1]}{fl[2]}', [f'JMP {c},3', mk(1), mk(2), mk(3)], data=z, regs=dict(r0, z=fl[0], s=fl[1], c=fl[2]))
    for cc in (0x40, 0x60, 0x45, 0x65, 0x4F, 0x6F, 0x50, 0x70, 0x01, 0x21):
        C(f'jmp_cond{cc:02X}', [0xD0000000 | cc << 19 | 3, mk(1), mk(2), mk(3)], data=z, regs=dict(r0, z=1, c=1))
    C('flag_then_jmp', ['SUB', 'JMP S,4', mk(2), mk(3), mk(4)], data=z, regs=r0)
    C('flag_in_slot', ['JMP S,4', 'SUB', mk(2), mk(3), mk(4)], data=z, regs=r0)
    for n in (0, 1, 2, 5):
        C(f'btm_lop{n}', [f'MOV {n},LOP', 'MOV 2,TOP', mk(1), 'BTM', mk(9)], data=z, regs=r0)
        C(f'lps_lop{n}', [f'MOV {n},LOP', 'LPS', mk(1), mk(9)], data=z, regs=r0)
    for n in (0, 1, 2, 3):
        for wv in (0, 1, 2, 7):
            C(f'lps_writes_lop_{n}_{wv}', [f'MOV {n},LOP', 'LPS', f'MOV {wv},LOP; MOV MC0,X', mk(9)], data=z, regs=r0)
            C(f'lps_mvi_lop_{n}_{wv}', [f'MOV {n},LOP', 'LPS', f'MVI #{wv},LOP', mk(9)], data=z, regs=r0)
        C(f'btm_writes_lop_{n}', [f'MOV {n},LOP', 'MOV 2,TOP', 'MOV MC0,X', 'BTM', 'MOV 0,LOP', mk(9)], data=z, regs=r0)
    C('lps_of_jmp', ['MOV 1,LOP', 'LPS', 'JMP 5', mk(3), 'END', mk(5)], data=z, regs=r0)
    C('lps_of_lps', ['MOV 2,LOP', 'LPS', 'LPS', mk(3), mk(4)], data=z, regs=r0)
    C('lps_of_btm', ['MOV 2,LOP', 'MOV 6,TOP', 'LPS', 'BTM', mk(4), 'END', mk(6)], data=z, regs=r0)
    C('lps_of_end', ['MOV 2,LOP', 'LPS', 'END', mk(3)], data=z, regs=r0)
    C('lps_of_mvi_pc', ['MOV 1,LOP', 'LPS', 'MVI #6,PC', mk(3), 'END', mk(5), mk(6)], data=z, regs=r0)
    C('btm_in_jmp_slot', ['MOV 1,LOP', 'MOV 6,TOP', 'JMP 4', 'BTM', mk(4), 'END', mk(6)], data=z, regs=r0)
    C('jmp_in_btm_slot', ['MOV 1,LOP', 'MOV 6,TOP', 'BTM', 'JMP 8', mk(4), 'END', mk(6), 'END', mk(8)], data=z, regs=r0)
    C('top_then_btm', ['MOV 1,LOP', 'MOV 5,TOP', 'BTM', mk(3), 'END', mk(5)], data=z, regs=r0)
    C('mvi_pc', [mk(1), 'MVI #5,PC', mk(2), mk(3), 'END', mk(6)], data=z, regs=r0)
    C('mvi_pc_cond_no', [mk(1), 'MVI #5,PC,Z', mk(2), mk(3), 'END', mk(6)], data=z, regs=r0)
    C('mvi_pc_cond_yes', [mk(1), 'MVI #5,PC,NZ', mk(2), mk(3), 'END', mk(6)], data=z, regs=r0)
    C('mvi_pc_return', [mk(1), 'MVI #6,PC', mk(2), mk(3), 'END', 'END', mk(6), 'MOV 1,LOP', 'BTM', 'NOP'], data=z, regs=r0)
    C('mvi_pc_in_jmp_slot', [mk(1), 'JMP 6', 'MVI #8,PC', mk(3), 'END', 'END', mk(6), 'END', mk(8)], data=z, regs=r0)
    C('end_next_not_run', [mk(1), 'END', mk(2), mk(3)], data=z, regs=r0)
    C('endi', [mk(1), 'ENDI', mk(2)], data=z, regs=r0)
    C('end_in_slot', [mk(1), 'JMP 4', 'END', mk(3), mk(4)], data=z, regs=r0)
    C('endi_in_slot', [mk(1), 'JMP 4', 'ENDI', mk(3), mk(4)], data=z, regs=r0)
    C('pc_wrap_end', ['JMP 0xFD', 'NOP'] + ['END'] * 251 + [mk(1), mk(2), 'END'], data=z, regs=r0)
    for hi in (0x4, 0x5, 0x6, 0x7):
        C(f'class{hi:X}', [hi << 28 | 0x00001234, mk(1)], data=z, regs=r0)
    # ---- DMA: add modes on each bus, both directions, hold ----
    fill = b'\xEE' * 0x2000
    pat = bytes(i & 0xFF for i in range(0x2000))
    w4 = [0x11112222, 0x33334444, 0x55556666, 0x77778888] + [0x99990000 + i for i in range(60)]
    dd = [w4, [0] * 64, [0] * 64, [0] * 64]
    for reg, addr in (('wh', WH), ('cart', CART), ('vdp1', VDP1), ('wl', WL)):
        for add in (0, 1, 2, 4, 8, 16, 32, 64):
            for hold in ('', 'H'):
                for n in (1, 3):
                    C(f'dmaw_{reg}_{hold}{add}_n{n}', [f'DMA{hold}{add} MC0,D0,{n}', 'JMP T0,1', 'ADD; MOV ALU,A'],
                      data=dd, regs=dict(ac=0, p=1, wa0=addr >> 2), mem=[(addr - 0x1000, fill)] if reg != 'wl' else [])
                C(f'dmar_{reg}_{hold}{add}', [f'DMA{hold}{add} D0,MC1,4', 'JMP T0,1', 'ADD; MOV ALU,A'],
                  data=dd, regs=dict(ac=0, p=1, ra0=addr >> 2), mem=[(addr, pat)] if reg != 'wl' else [])
    for reg, addr in (('wh', WH), ('vdp1', VDP1), ('cart', CART)):
        for n in (1, 2, 5, 16, 64, 0):
            C(f'dma_t0_{reg}_r{n}', [f'DMA2 D0,MC0,{n}', 'JMP T0,1', 'ADD; MOV ALU,A'], regs=dict(ac=0, p=1, ra0=addr >> 2), mem=[(addr, pat)])
            C(f'dma_t0_{reg}_w{n}', [f'DMA1 MC0,D0,{n}', 'JMP T0,1', 'ADD; MOV ALU,A'], regs=dict(ac=0, p=1, wa0=addr >> 2))
    C('dma_nt0_after', ['DMA2 D0,MC0,8', 'JMP NT0,1', 'ADD; MOV ALU,A', 'JMP T0,3', 'NOP'], regs=dict(ac=0, p=1), mem=[(WH, pat)])
    C('dma_long_then_short', ['DMA2 D0,MC0,40', 'DMA2 D0,MC1,2', 'JMP T0,2', 'ADD; MOV ALU,A'], regs=dict(ac=0, p=1), mem=[(WH, pat)])
    C('dma_then_dma', ['DMA2 D0,MC0,8', 'DMA2 D0,MC1,8', 'JMP T0,2', 'ADD; MOV ALU,A'], regs=dict(ac=0, p=1), mem=[(WH, pat)])
    C('dma_ct_during', ['DMA2 D0,MC0,8', 'MOV 0,CT0', 'MOV MC0,X', 'MOV MC0,Y', 'MOV M0,P'], mem=[(WH, pat)])
    for s in ('M1', 'MC1', 'M0', 'MC0'):
        for cnt in (0, 3, 300):
            C(f'dma_count_{s}_{cnt}', [f'DMA2 D0,MC0,{s}', 'JMP T0,1', 'ADD; MOV ALU,A'],
              data=[[cnt, 5] + [0] * 62, [cnt, 7] + [0] * 62, [0] * 64, [0] * 64], regs=dict(ac=0, p=1, ct=[0, 0, 0, 0]), mem=[(WH, pat)])
            C(f'dma_countw_{s}_{cnt}', [f'DMA2 MC2,D0,{s}', 'JMP T0,1', 'ADD; MOV ALU,A'],
              data=[[cnt, 5] + [0] * 62, [cnt, 7] + [0] * 62, list(range(64)), [0] * 64], regs=dict(ac=0, p=1, ct=[0, 0, 0, 0]))
    C('dma_ct_wrap', ['DMA2 D0,MC2,65'], regs=dict(ct=[0, 0, 60, 0]), mem=[(WH, pat)])
    C('dma_wr_ram_bit10', [0xC0001000 | 2 << 15 | 4 << 8 | 4, 0xC0001000 | 2 << 15 | 5 << 8 | 4], data=dd, regs=dict(wa0=WH >> 2), mem=[(WH - 0x1000, fill)])
    C('dma_rd_ram5', [0xC0000000 | 2 << 15 | 5 << 8 | 4, 0xC0000000 | 2 << 15 | 7 << 8 | 4], regs=dict(ra0=WH >> 2), mem=[(WH, pat)])
    C('dma_high_addr', ['DMA2 D0,MC0,4', 'DMA1 MC0,D0,4'], regs=dict(ra0=(0x260C0000 >> 2), wa0=(0xA5C70000 >> 2) & 0xFFFFFFFF), mem=[(WH, pat)])
    C('dma_bits_unused', [0xC0000000 | 2 << 15 | 1 << 11 | 0 << 8 | 4, 0xC0000000 | 1 << 18 | 2 << 15 | 1 << 8 | 4], regs=dict(ra0=WH >> 2), mem=[(WH, pat)])
    C('dma_while_running_reads', ['DMA2 D0,MC0,64', 'MOV MC0,X', 'MOV MC0,Y; MOV 1,MC1', 'END'], mem=[(WH, pat)])
    # ---- program RAM DMA: the loader, END and BTM after it ----
    load3 = words([asm('MOV 7,MC3'), asm('MOV 8,MC3'), asm('END')])
    E = 0xF0000000
    loader = {0xFC: 'MOV 62,CT0', 0xFD: 'MOV MC0,RA0', 0xFE: 'DMA2 D0,PRG,M0', 0xFF: 'MVI #0,PC'}
    def prog_at(d, fill=E):
        p = [fill] * 256
        for k, x in d.items(): p[k] = asm(x)
        return p
    def CP(name, d, start, mem, data=None, fill=E, regs=None):
        rr = dict(REGS, ac=0, p=1, ct=[0, 0, 0, 0], ra0=WH >> 2)
        rr.update(regs or {})
        OUT.append({'name': name, 'prog': prog_at(d, fill), 'start_pc': start, 'regs': rr,
                    'data': data or [[0] * 64 for _ in range(4)], 'mem': mem})
    for n in (1, 3, 4, 200, 252, 256):
        body = [asm('MOV 0x11,MC3'), asm('MOV 0x22,MC3'), asm('END')] + [asm('MOV 0x33,MC2')] * 253
        CP(f'prg_loader_{n}', {**loader, 0: 'MOV 0x99,MC1'}, 0xFC, [(WH, words(body[:n] if n != 256 else body))],
           data=[[0] * 62 + [WH >> 2, n & 0xFF], [0] * 64, [0] * 64, [0] * 64])
    CP('prg_loader_nop', {**loader, 0xFF: 'NOP'}, 0xFC, [(WH, load3)], data=[[0] * 62 + [WH >> 2, 3], [0] * 64, [0] * 64, [0] * 64])
    CP('prg_end', {0x10: 'DMA2 D0,PRG,3', 0x11: 'MOV 1,MC0', 0x12: 'END'}, 0x10, [(WH, load3)])
    CP('prg_endi', {0x10: 'DMA2 D0,PRG,3', 0x11: 'MOV 1,MC0', 0x12: 'ENDI'}, 0x10, [(WH, load3)])
    CP('prg_btm_then_end', {0x10: 'DMA2 D0,PRG,3', 0x11: 'MOV 1,LOP', 0x12: 'MOV 0x30,TOP', 0x13: 'BTM', 0x14: 'MOV 1,MC0', 0x30: 'MOV 0x30,MC0', 0x31: 'END'}, 0x10, [(WH, load3)])
    CP('prg_mvi_cond', {0x10: 'DMA2 D0,PRG,3', 0x11: 'MVI #0x40,PC,Z', 0x12: 'MOV 1,MC0', 0x13: 'MVI #0x40,PC', 0x14: 'MOV 2,MC0', 0x40: 'MOV 0x40,MC0', 0x41: 'END'}, 0x10, [(WH, load3)])
    CP('prg_mvi_gap', {0x10: 'DMA2 D0,PRG,3', 0x11: 'MOV 1,MC0', 0x12: 'MOV 2,MC0', 0x13: 'MOV 3,MC0', 0x14: 'MVI #0x40,PC', 0x15: 'MOV 4,MC0', 0x40: 'MOV 0x40,MC0', 0x41: 'END'}, 0x10, [(WH, load3)])
    CP('prg_jmp_then_mvi', {0x10: 'DMA2 D0,PRG,3', 0x11: 'JMP 0x20', 0x12: 'NOP', 0x20: 'MVI #0x40,PC', 0x21: 'MOV 0x21,MC0', 0x40: 'MOV 0x40,MC0', 0x41: 'END'}, 0x10, [(WH, load3)])
    CP('prg_hold', {0x10: 'DMAH2 D0,PRG,3', 0x11: 'MOV 1,MC0', 0x12: 'MVI #0x40,PC', 0x13: 'NOP'}, 0x10, [(WH, load3)])
    CP('prg_add0', {0x10: 'DMA0 D0,PRG,3', 0x11: 'MOV 1,MC0', 0x12: 'MVI #0x40,PC', 0x13: 'NOP'}, 0x10, [(WH, load3)])
    CP('prg_twice', {0x10: 'DMA2 D0,PRG,3', 0x11: 'DMA2 D0,PRG,2', 0x12: 'MVI #0x40,PC', 0x13: 'NOP'}, 0x10, [(WH, load3 + load3)])
    CP('prg_imm_count', {0x10: 'DMA2 D0,PRG,2', 0x11: 'MVI #0x40,PC', 0x12: 'MOV 3,MC0'}, 0x10, [(WH, load3)])
    CP('prg_vdp1_src', {0x10: 'DMA2 D0,PRG,3', 0x11: 'MVI #0x40,PC', 0x12: 'NOP'}, 0x10, [(VDP1, load3)], regs=dict(ra0=VDP1 >> 2))
    CP('prg_wl_src', {0x10: 'DMA2 D0,PRG,3', 0x11: 'MVI #0x40,PC', 0x12: 'NOP'}, 0x10, [], regs=dict(ra0=WL >> 2))
    return list(OUT)


if __name__ == '__main__':
    cs = cases()
    print(len(cs), 'cases')
