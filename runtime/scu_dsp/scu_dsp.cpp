// SF3PC: the SCU DSP interpreter (scu_dsp.h says what is modelled; README.md lists the rules and how each was
// measured against the reference emulator, and where they differ from Sega's manual).
#include "scu_dsp.h"
#include <cstring>

namespace scudsp {

static inline u64 sext32(u32 v) { return (u64)(s64)(s32)v & M48; }
static inline u32 sext8(u32 v) { return (u32)(s32)(int8_t)(u8)v; }

BusKind bus_kind(u32 a)
{
    a &= 0x07FFFFFF;
    if (a >= 0x06000000) return BUS_CPU;                        // work RAM-H and its mirrors
    if (a >= 0x02000000 && a < 0x05900000) return BUS_A;        // the cartridge, the CD block
    if (a >= 0x05A00000 && a < 0x05FC0000) return BUS_B;        // sound RAM, VDP1, VDP2
    return BUS_NONE;                                             // BIOS, SMPC, backup RAM, work RAM-L, SCU registers
}

void Dsp::reset()
{
    memset(prog, 0, sizeof prog);
    memset(data, 0, sizeof data);
    pc = 0; next = 0; looped = false;
    memset(ct, 0, sizeof ct);
    rx = ry = 0; a = p = 0; ra0 = wa0 = 0; lop = 0; top = 0;
    fz = fs = fc = fv = fe = false;
    ex = paused = repeating = false;
    ra = 0;
    cycle = 0; t0_until = 0;
    memset(prg_buf, 0, sizeof prg_buf);
    prg_count = 0; prg_pending = false;
    instructions = 0; dma_count = 0;
}

// ---- the control port ----
void Dsp::write_ppaf(u32 v)
{
    if (!ex && (v & 0x8000)) pc = (u8)v;                         // LE: only while stopped (manual)
    if (v & 0x02000000) paused = true;                          // EP
    if (v & 0x04000000) paused = false;                         // PR
    if (v & 0x10000) {
        if (!ex) {                                              // a start fetches at PC (Beetle's running states
            ex = true;                                          // hold the fetched word and PC + 1)
            next = prog[pc++];
            looped = false;
        }
    } else {
        ex = false;
        if (v & 0x20000) {                                      // ES: the word at PC runs, PC + 1 (debug only; the
            u32 w = prog[pc++];                                 // game never steps, and no reference run covers it)
            looped = false;
            exec(w);
            cycle++;
            instructions++;
        }
    }
}

u32 Dsp::peek_ppaf() const
{
    return (u32)pc | (ex ? 1u << 16 : 0) | (fe ? 1u << 18 : 0) | (fv ? 1u << 19 : 0) | (fc ? 1u << 20 : 0) |
           (fz ? 1u << 21 : 0) | (fs ? 1u << 22 : 0) | (t0() ? 1u << 23 : 0);
}

u32 Dsp::read_ppaf()
{
    u32 v = peek_ppaf();
    fe = false;                                                 // E and V clear on a read (manual)
    fv = false;
    return v;
}

void Dsp::write_ppd(u32 v) { prog[pc++] = v; }
void Dsp::write_pda(u32 v) { ra = (u8)v; }
void Dsp::write_pdd(u32 v) { data[ra >> 6][ra & 63] = v; ra++; }
u32 Dsp::read_pdd() { u32 v = data[ra >> 6][ra & 63]; ra++; return v; }

// ---- time ----
u32 Dsp::run(u32 n)
{
    u32 done = 0;
    u64 stop = cycle + n;
    while (cycle < stop) {
        if (!ex || paused) { cycle = stop; break; }             // time passes; a DMA's T0 runs out
        step();
        done++;
    }
    return done;
}

u32 Dsp::run_to_end(u32 max)
{
    u64 start = cycle;
    while (ex && !paused && cycle - start < max) step();
    return (u32)(cycle - start);
}

// one instruction: the fetched word runs; the next is fetched first (so a jump's target comes after the word
// already fetched: the delay slot), except while LPS repeats the word (no fetch, LOP counts down; a write to LOP by
// the repeated word itself counts only in its last pass, measured: the repeat count is LOP + 1 as LPS found it)
void Dsp::step()
{
    u32 w = next;
    if (looped && lop) {
        lop--;
        repeating = true;
    } else {
        if (looped) { lop = (lop - 1) & 0xFFF; looped = false; }   // the repeat's last pass leaves LOP at 0xFFF
        next = prog[pc++];
        repeating = false;
    }
    exec(w);
    repeating = false;
    cycle++;
    instructions++;
}

bool Dsp::cond(u32 c) const
{
    if (!(c & 0x40)) return true;                               // unconditional
    u32 f = (fz ? 1 : 0) | (fs ? 2 : 0) | (fc ? 4 : 0) | (t0() ? 8 : 0);
    u32 m = c & 15;
    return (c & 0x20) ? (f & m) != 0 : (f & m) == 0;            // Z, S, C, T0, ZS; NZ, NS, NC, NT0, NZS
}

void Dsp::raise_end()
{
    fe = true;
    if (on_end_irq) on_end_irq(irq_ctx);
}

// a pending program RAM DMA: its words written at PC on, then execution goes on at TOP (the fetched word dropped)
void Dsp::prg_commit()
{
    for (u32 i = 0; i < prg_count; i++) prog[(u8)(pc + i)] = prg_buf[i];
    prg_pending = false;
    pc = top;
    next = prog[pc++];
    looped = false;
}

void Dsp::end(bool irq)
{
    if (irq) raise_end();
    if (prg_pending) { prg_commit(); return; }                  // measured: the DSP goes on (README)
    ex = false;
}

void Dsp::exec(u32 w)
{
    switch (w >> 28) {
    case 0x0: case 0x1: case 0x2: case 0x3:
        op(w);
        break;
    case 0x4: case 0x5: case 0x6: case 0x7:
        break;                                                  // undefined class: nothing (README)
    case 0x8: case 0x9: case 0xA: case 0xB:
        mvi(w);
        break;
    case 0xC:
        dma(w);
        break;
    case 0xD:
        if (cond((w >> 19) & 0x7F)) pc = (u8)w;
        break;
    case 0xE:
        if (w & 0x08000000) {                                   // LPS: the next word repeats LOP + 1 times
            looped = true;
        } else {                                                // BTM: to TOP while LOP != 0; LOP always counts
            if (lop) pc = top;
            lop = (lop - 1) & 0xFFF;
        }
        break;
    case 0xF:
        end((w & 0x08000000) != 0);
        break;
    }
}

// ---- operation instructions ----
void Dsp::op(u32 w)
{
    const u32 acl = (u32)a, pl = (u32)p;
    // the ALU, on A and P as they are at the instruction's start; its 48-bit result is ACH : the 32-bit result for
    // the 32-bit operations, the sum for AD2, A itself for NOP (measured: MOV ALU,A and ALL/ALH read it)
    u64 alu = a;
    u32 r;
    switch ((w >> 26) & 15) {
    case 1: r = acl & pl; goto logic;
    case 2: r = acl | pl; goto logic;
    case 3: r = acl ^ pl;
    logic:
        fc = false;
    set32:
        alu = (a & ~0xFFFFFFFFull) | r;
        fz = r == 0;
        fs = (r >> 31) != 0;
        break;
    case 4: {
        u64 s = (u64)acl + pl;
        r = (u32)s;
        fc = (s >> 32) != 0;
        if ((~(acl ^ pl) & (acl ^ r)) >> 31) fv = true;
        goto set32;
    }
    case 5:
        r = acl - pl;
        fc = acl < pl;                                          // C is the borrow (measured)
        if (((acl ^ pl) & (acl ^ r)) >> 31) fv = true;
        goto set32;
    case 6: {
        u64 s = (a & M48) + (p & M48);
        u64 r48 = s & M48;
        fc = (s >> 48) != 0;
        if (((~(a ^ p) & (a ^ r48)) >> 47) & 1) fv = true;
        alu = r48;
        fz = r48 == 0;
        fs = (r48 >> 47) != 0;
        break;
    }
    case 8: r = (u32)((s32)acl >> 1); fc = acl & 1; goto set32;
    case 9: r = acl >> 1 | acl << 31; fc = acl & 1; goto set32;
    case 10: r = acl << 1; fc = acl >> 31; goto set32;
    case 11: r = acl << 1 | acl >> 31; fc = acl >> 31; goto set32;
    case 15: r = acl << 8 | acl >> 24; fc = (acl >> 24) & 1; goto set32;
    default: break;                                             // NOP and the unused codes: A passes through
    }

    // the buses' reads, all with the counters as they are at the start
    u32 xop = (w >> 23) & 7, yop = (w >> 17) & 7, d1 = (w >> 12) & 3;
    u32 xs = (w >> 20) & 7, ys = (w >> 14) & 7, ds = w & 15, dd = (w >> 8) & 15;
    u32 xv = 0, yv = 0, dv = 0;
    u32 rd_xy = 0, inc_xy = 0, inc_d1 = 0, d1_ram = 4;
    if ((xop & 4) || (xop & 3) == 3) {
        xv = data[xs & 3][ct[xs & 3]];
        rd_xy |= 1u << (xs & 3);
        if (xs & 4) inc_xy |= 1u << (xs & 3);
    }
    if ((yop & 4) || (yop & 3) == 3) {
        yv = data[ys & 3][ct[ys & 3]];
        rd_xy |= 1u << (ys & 3);
        if (ys & 4) inc_xy |= 1u << (ys & 3);
    }
    if (d1 == 1) {
        dv = sext8(w);
    } else if (d1 == 3) {
        if (ds < 8) {
            d1_ram = ds & 3;
            dv = data[d1_ram][ct[d1_ram]];
            if (ds & 4) inc_d1 = 1u << d1_ram;
        } else if (ds == 9) {
            dv = (u32)alu;                                      // ALL
        } else if (ds == 10) {
            dv = (u32)(alu >> 16);                              // ALH: bits 47-16
        } else {
            dv = 0xFFFFFFFF;                                    // unused sources read as all ones (measured)
        }
    }

    // the X bus: RX, then P (MUL: RX x RY as they were at the start, signed, the low 48 bits)
    u32 rx0 = rx, ry0 = ry;
    if (xop & 4) rx = xv;
    if ((xop & 3) == 2) p = (u64)((s64)(s32)rx0 * (s64)(s32)ry0) & M48;
    else if ((xop & 3) == 3) p = sext32(xv);
    // the Y bus: RY, then A
    if (yop & 4) ry = yv;
    switch (yop & 3) {
    case 1: a = 0; break;
    case 2: a = alu; break;
    case 3: a = sext32(yv); break;
    }

    // the D1 bus (wins over the X bus for RX and P); a write to MCn is dropped when RAM n is read by the same
    // instruction, and does nothing at all (no write, no count of its own read) when its source is RAM n (measured)
    u32 inc = 0, ct_set = 0, inc_wr = 0;
    if (d1 & 1) {
        switch (dd) {
        case 0: case 1: case 2: case 3:
            if (d1_ram == dd) inc_d1 = 0;
            else if (!(rd_xy & (1u << dd))) {
                data[dd][ct[dd]] = dv;
                inc_wr = 1u << dd;
            }
            break;
        case 4: rx = dv; break;
        case 5: p = sext32(dv); break;
        case 6: ra0 = dv; break;
        case 7: wa0 = dv; break;
        case 10: if (!repeating) lop = dv & 0xFFF; break;
        case 11: top = (u8)dv; break;
        case 12: case 13: case 14: case 15:
            ct[dd & 3] = dv & 63;
            ct_set = 1u << (dd & 3);
            break;
        default: break;                                         // 8, 9: unused
        }
    }
    // the counters: one step per RAM whatever the number of reads; a CT write wins
    inc = (inc_xy | inc_d1 | inc_wr) & ~ct_set;
    for (int n = 0; n < 4; n++)
        if (inc & (1u << n)) ct[n] = (ct[n] + 1) & 63;
}

// ---- load immediate ----
void Dsp::mvi(u32 w)
{
    u32 imm;
    if (w & 0x02000000) {
        if (!cond((w >> 19) & 0x7F)) return;
        imm = (u32)((s32)(w << 13) >> 13);                      // 19 bits, signed
    } else {
        imm = (u32)((s32)(w << 7) >> 7);                        // 25 bits, signed
    }
    u32 d = (w >> 26) & 15;
    switch (d) {
    case 0: case 1: case 2: case 3:
        data[d][ct[d]] = imm;
        ct[d] = (ct[d] + 1) & 63;
        break;
    case 4: rx = imm; break;
    case 5: p = sext32(imm); break;
    case 6: ra0 = imm; break;
    case 7: wa0 = imm; break;
    case 10: if (!repeating) lop = imm & 0xFFF; break;
    case 12:                                                    // a call: TOP = the delay slot's address
        top = (u8)(pc - 1);
        pc = (u8)imm;
        if (prg_pending) prg_commit();
        break;
    default: break;                                             // unused destinations
    }
}

// ---- DMA ----
// Measured (README "DMA"): the transfer happens at once; T0 stays set for count x 1 cycle (CPU bus, B-bus) or
// count x 20 (A-bus); count 0 is 256. Reads take 4 bytes a word, stepping 4 when the add field's bit 1 is set (always on
// the B-bus), else not at all; RA0 then moves by the count. Writes step 2 x add bytes (add = 0, 1, 2, 4 ... 64): a
// 32-bit write per word (aligned down on the CPU bus; on the A-bus a word at 2 mod 4 writes only its low half), on the
// B-bus two 16-bit writes each stepping 2 x add; WA0 moves by count x add (B-bus) or by count x add / 2 rounded up.
// Hold (H) leaves RA0/WA0. An address on no bus (work RAM-L, ...) makes the DMA do nothing.
void Dsp::dma(u32 w)
{
    static const u32 ADD[8] = {0, 1, 2, 4, 8, 16, 32, 64};
    bool hold = (w >> 14) & 1, to_d0 = (w >> 12) & 1;
    u32 field = (w >> 15) & 7;
    u32 n;
    if (w & 0x2000) {                                           // the count from data RAM
        u32 s = w & 7;
        n = data[s & 3][ct[s & 3]] & 0xFF;
        if (s & 4) ct[s & 3] = (ct[s & 3] + 1) & 63;
    } else {
        n = w & 0xFF;
    }
    if (!n) n = 256;
    dma_count++;
    if (!to_d0) {
        u32 addr = (ra0 << 2) & 0x07FFFFFF;
        BusKind k = bus_kind(addr);
        if (k == BUS_NONE || !bus) return;
        u32 step = (k == BUS_B || (field & 2)) ? 4 : 0;
        u32 ram = (w >> 8) & 7;
        if (ram == 4) {                                         // into program RAM: held until committed
            for (u32 i = 0; i < n; i++) prg_buf[i & 255] = bus->rd32(((addr + i * step) & 0x07FFFFFF) & ~3u);
            prg_count = n > 256 ? 256 : n;
            prg_pending = true;
        } else if (ram < 4) {
            for (u32 i = 0; i < n; i++) {
                data[ram][ct[ram]] = bus->rd32(((addr + i * step) & 0x07FFFFFF) & ~3u);
                ct[ram] = (ct[ram] + 1) & 63;
            }
        }                                                       // 5-7: read, kept nowhere (measured)
        if (!hold) ra0 = ((ra0 & 0x1FFFFFF) + (step ? n : 0)) & 0x1FFFFFF;   // back as 25 bits, moved or not
        t0_until = cycle + (u64)n * (k == BUS_A ? 20 : 1);
    } else {
        u32 addr = (wa0 << 2) & 0x07FFFFFF;
        BusKind k = bus_kind(addr);
        if (k == BUS_NONE || !bus) return;
        u32 ram = (w >> 8) & 7;
        u32 stride = 2 * ADD[field];
        for (u32 i = 0; i < n; i++) {
            u32 v = 0xFFFFFFFF;                                 // RAM codes 4-7: all ones, no counter (measured)
            if (ram < 4) {
                v = data[ram][ct[ram]];
                ct[ram] = (ct[ram] + 1) & 63;
            }
            if (k == BUS_B) {
                bus->wr16(addr & 0x07FFFFFE, (u16)(v >> 16));
                addr += stride;
                bus->wr16(addr & 0x07FFFFFE, (u16)v);
                addr += stride;
            } else {
                u32 at = addr & 0x07FFFFFF;
                if (k == BUS_A && (at & 2)) bus->wr16(at & ~1u, (u16)v);
                else bus->wr32(at & ~3u, v);
                addr += stride;
            }
        }
        if (!hold) wa0 = ((wa0 & 0x1FFFFFF) + (k == BUS_B ? n * ADD[field] : (n * ADD[field] + 1) / 2)) & 0x1FFFFFF;
        t0_until = cycle + (u64)n * (k == BUS_A ? 20 : 1);
    }
}

}  // namespace scudsp
