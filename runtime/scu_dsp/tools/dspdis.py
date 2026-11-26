"""SCU DSP disassembler and assembler (runtime/scu_dsp). Our own tables, from the SCU manual's chapter 4 (read as a lead)
and the encodings the game's three programs use.

    python -I dspdis.py FILE [--base ADDR] [--at ADDR] [--count N] [--org PC]   disassemble big-endian words from a file
    python -I dspdis.py --hex WORD [WORD ...]                                    disassemble words given in hex

    from dspdis import dis, asm
    dis(0x00001C3E) -> 'MOV 62,CT0'
    asm('MVI #5,MC0') -> 0x80000005

The assembler takes this disassembler's own syntax (one instruction per call; the parallel parts of an operation
separated by spaces or ';'), so programs in the tests read as listings. Fields the mnemonic does not name are 0, except
that a D1-bus write to PL also sets X-bus bit 23, as Sega's assembler does in the game's programs.
"""
import sys, struct, argparse, re

ALU = {0: None, 1: 'AND', 2: 'OR', 3: 'XOR', 4: 'ADD', 5: 'SUB', 6: 'AD2', 8: 'SR', 9: 'RR', 10: 'SL', 11: 'RL',
       15: 'RL8'}
SRC = ['M0', 'M1', 'M2', 'M3', 'MC0', 'MC1', 'MC2', 'MC3']
D1SRC = {0: 'M0', 1: 'M1', 2: 'M2', 3: 'M3', 4: 'MC0', 5: 'MC1', 6: 'MC2', 7: 'MC3', 9: 'ALL', 10: 'ALH'}
D1DST = {0: 'MC0', 1: 'MC1', 2: 'MC2', 3: 'MC3', 4: 'RX', 5: 'PL', 6: 'RA0', 7: 'WA0', 10: 'LOP', 11: 'TOP',
         12: 'CT0', 13: 'CT1', 14: 'CT2', 15: 'CT3'}
MVIDST = {0: 'MC0', 1: 'MC1', 2: 'MC2', 3: 'MC3', 4: 'RX', 5: 'PL', 6: 'RA0', 7: 'WA0', 10: 'LOP', 12: 'PC'}
COND = {0x41: 'NZ', 0x42: 'NS', 0x43: 'NZS', 0x44: 'NC', 0x48: 'NT0',
        0x61: 'Z', 0x62: 'S', 0x63: 'ZS', 0x64: 'C', 0x68: 'T0'}
DMAADD = [0, 1, 2, 4, 8, 16, 32, 64]
DMARAM = ['MC0', 'MC1', 'MC2', 'MC3', 'PRG', 'RAM5?', 'RAM6?', 'RAM7?']


def sext(v, bits):
    v &= (1 << bits) - 1
    return v - (1 << bits) if v >> (bits - 1) else v


def dis(w):
    """one instruction word -> text"""
    top = w >> 30
    if top == 0:
        parts = []
        a = (w >> 26) & 15
        if a in ALU:
            if ALU[a]: parts.append(ALU[a])
        else:
            parts.append(f'ALU?{a}')
        x = (w >> 23) & 7
        xs = SRC[(w >> 20) & 7]
        if x & 4: parts.append(f'MOV {xs},X')
        if (x & 3) == 2: parts.append('MOV MUL,P')
        elif (x & 3) == 3: parts.append(f'MOV {xs},P')
        elif (x & 3) == 1 and not ((w >> 12) & 3 and ((w >> 8) & 15) == 5): parts.append('X?1')
        y = (w >> 17) & 7
        ys = SRC[(w >> 14) & 7]
        if y & 4: parts.append(f'MOV {ys},Y')
        if (y & 3) == 1: parts.append('CLR A')
        elif (y & 3) == 2: parts.append('MOV ALU,A')
        elif (y & 3) == 3: parts.append(f'MOV {ys},A')
        d1 = (w >> 12) & 3
        dst = D1DST.get((w >> 8) & 15, f'D?{(w >> 8) & 15}')
        if d1 == 1: parts.append(f'MOV {sext(w, 8)},{dst}')
        elif d1 == 3: parts.append(f'MOV {D1SRC.get(w & 15, "S?%d" % (w & 15))},{dst}')
        elif d1 == 2: parts.append('D1?2')
        return '; '.join(parts) if parts else 'NOP'
    if top == 2:
        dst = MVIDST.get((w >> 26) & 15, f'D?{(w >> 26) & 15}')
        if w & (1 << 25):
            c = COND.get((w >> 19) & 0x7F, 'C?%02X' % ((w >> 19) & 0x7F))
            return f'MVI #{sext(w, 19)},{dst},{c}'
        return f'MVI #{sext(w, 25)},{dst}'
    kind = (w >> 28) & 15
    if kind == 0xC:
        hold = 'H' if w & (1 << 14) else ''
        add = DMAADD[(w >> 15) & 7]
        ram = DMARAM[(w >> 8) & 7]
        cnt = SRC[w & 7] if w & (1 << 13) else f'{w & 0xFF}'
        if w & (1 << 12): return f'DMA{hold}{add} {ram},D0,{cnt}'
        return f'DMA{hold}{add} D0,{ram},{cnt}'
    if kind == 0xD:
        c = (w >> 19) & 0x7F
        if c == 0: return f'JMP {w & 0xFF}'
        return f'JMP {COND.get(c, "C?%02X" % c)},{w & 0xFF}'
    if kind == 0xE:
        return 'LPS' if w & (1 << 27) else 'BTM'
    if kind == 0xF:
        return 'ENDI' if w & (1 << 27) else 'END'
    return f'?{w:08X}'


def _num(s):
    s = s.strip().lstrip('#')
    return int(s, 0)


def asm(text):
    """this disassembler's syntax -> one instruction word"""
    t = text.strip()
    u = t.upper()
    if u in ('NOP', ''): return 0
    if u == 'END': return 0xF0000000
    if u == 'ENDI': return 0xF8000000
    if u == 'BTM': return 0xE0000000
    if u == 'LPS': return 0xE8000000
    m = re.match(r'MVI\s+([^,]+),(\w+)(?:,(\w+))?$', t, re.I)
    if m:
        dst = {v: k for k, v in MVIDST.items()}[m.group(2).upper()]
        imm = _num(m.group(1))
        w = 0x80000000 | dst << 26
        if m.group(3):
            c = {v: k for k, v in COND.items()}[m.group(3).upper()]
            return w | c << 19 | (imm & 0x7FFFF)
        return w | (imm & 0x1FFFFFF)
    m = re.match(r'JMP\s+(?:(\w+),)?(\S+)$', t, re.I)
    if m:
        c = {v: k for k, v in COND.items()}[m.group(1).upper()] if m.group(1) else 0
        return 0xD0000000 | c << 19 | (_num(m.group(2)) & 0xFF)
    m = re.match(r'DMA(H?)(\d*)\s+(\w+),(\w+),(\w+)$', t, re.I)
    if m:
        hold, add = m.group(1), int(m.group(2) or 1)
        a, b, c = m.group(3).upper(), m.group(4).upper(), m.group(5).upper()
        w = 0xC0000000 | (1 << 14 if hold else 0) | DMAADD.index(add) << 15
        if a == 'D0': ram = b
        else: ram = a; w |= 1 << 12
        w |= DMARAM.index(ram) << 8
        if c in SRC: w |= 1 << 13 | SRC.index(c)
        else: w |= _num(c) & 0xFF
        return w
    w = 0
    for part in [p.strip() for p in re.split(r';', t) if p.strip()]:
        pu = part.upper()
        if pu in [v for v in ALU.values() if v]:
            w |= {v: k for k, v in ALU.items() if v}[pu] << 26; continue
        if pu == 'CLR A': w |= 1 << 17; continue
        if pu == 'MOV ALU,A': w |= 2 << 17; continue
        if pu == 'MOV MUL,P': w |= 2 << 23; continue
        m = re.match(r'MOV\s+([^,]+),(\w+)$', part, re.I)
        if not m: raise ValueError(f'cannot assemble {part!r}')
        s, d = m.group(1).strip().upper(), m.group(2).upper()
        if d == 'X' and s in SRC: w |= 1 << 25 | SRC.index(s) << 20; continue
        if d == 'P' and s in SRC: w |= 3 << 23 | SRC.index(s) << 20; continue
        if d == 'Y' and s in SRC: w |= 1 << 19 | SRC.index(s) << 14; continue
        if d == 'A' and s in SRC: w |= 3 << 17 | SRC.index(s) << 14; continue
        dd = {v: k for k, v in D1DST.items()}[d]
        if s in {v: k for k, v in D1SRC.items()}:
            w |= 3 << 12 | dd << 8 | {v: k for k, v in D1SRC.items()}[s]
        else:
            w |= 1 << 12 | dd << 8 | (_num(s) & 0xFF)
        if dd == 5: w |= 1 << 23                    # D1 -> PL: X-bus bit 23 too (Sega's assembler)
    return w


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('file', nargs='?')
    ap.add_argument('--hex', nargs='+')
    ap.add_argument('--base', type=lambda s: int(s, 0), default=0)
    ap.add_argument('--at', type=lambda s: int(s, 0))
    ap.add_argument('--count', type=lambda s: int(s, 0), default=256)
    ap.add_argument('--org', type=lambda s: int(s, 0), default=0)
    a = ap.parse_args()
    if a.hex:
        ws = [int(x, 16) for x in a.hex]
    else:
        d = open(a.file, 'rb').read()
        o = (a.at - a.base) if a.at is not None else 0
        ws = struct.unpack('>%dI' % a.count, d[o:o + 4 * a.count])
    for i, w in enumerate(ws):
        print(f'{a.org + i:02X}  {w:08X}  {dis(w)}')


if __name__ == '__main__':
    main()
