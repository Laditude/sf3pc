// The Saturn's registers as the game's C sees them (PC P0): every access to an MB pc_memmap marks as registers comes here
// (values in the CPU's order). Registers in a mapped area keep their value there, in the Saturn's byte order; what a
// read or write sets off is done at once: the SH-2's divider and DMA controller, the SCU's DMA, interrupt mask and
// status, the SMPC's commands, the display's status bits from the clock. The DSP programs, VDP1 drawing and sound are
// P1 work: their registers are kept, nothing runs.
#include "sat.h"
#include <cstdio>
#include <cstring>
#include <utility>
#include <cstdlib>

void io_cycles(void);                                   // sched.cpp
void irq_onchip(int vector, int level);
static u8 g_oc[0x200];                                  // on-chip registers 0xFFFFFE00-0xFFFFFFFF (big-endian)
static u8 g_cache_data[0x1000];                         // the cache's data array (0xC0000000)
static u32 g_frc_cyc;                                   // cycles not yet counted into the free-running timer
static u8 g_frc_temp;
static u32 g_ist;                                       // SCU interrupt status
static u32 g_dsp_prog[256], g_dsp_pc, g_dsp_data[4][64], g_dsp_da;
bool g_slave_on;                                 // the slave CPU switched on (SMPC SSHON; P1 runs its jobs)
static int g_unknown_logged[4096];

u32 scu_ims(void) { return rd32(0x25FE00A0); }
u32 scu_ist(void) { return g_ist; }
void scu_ist_clear(u32 bits) { g_ist &= ~bits; }
void scu_ims_set(u32 v) { wr32(0x25FE00A0, v & 0xBFFF); irq_check(); }
void irq_scu(int bit) { g_ist |= 1u << bit; }

// ---- the bus, as a CPU or DMA sees it (an address that is neither the Saturn's memory nor a register goes to the
// register path too, which reports it: a transfer set up from leftover registers must not touch host memory) ----
static bool direct(u32 a) { return !is_io(a) && mem_mapped(a); }
u8 bus_rd8(u32 a) { return direct(a) ? rd8(a) : pc_io_rd8(a); }
u16 bus_rd16(u32 a) { return direct(a) ? rd16(a) : pc_io_rd16(a); }
u32 bus_rd32(u32 a) { return direct(a) ? rd32(a) : pc_io_rd32(a); }
void bus_wr8(u32 a, u8 v) { if (direct(a)) wr8(a, v); else pc_io_wr8(a, v); }
void bus_wr16(u32 a, u16 v) { if (direct(a)) wr16(a, v); else pc_io_wr16(a, v); }
void bus_wr32(u32 a, u32 v) { if (direct(a)) wr32(a, v); else pc_io_wr32(a, v); }

// ---- SH-2 on-chip: free-running timer, divider, DMA controller ----
static u32 oc32(u32 o) { return (u32)g_oc[o] << 24 | (u32)g_oc[o + 1] << 16 | (u32)g_oc[o + 2] << 8 | g_oc[o + 3]; }
static void oc32w(u32 o, u32 v) { g_oc[o] = (u8)(v >> 24); g_oc[o + 1] = (u8)(v >> 16); g_oc[o + 2] = (u8)(v >> 8); g_oc[o + 3] = (u8)v; }

void onchip_frc_tick(u32 cycles)
{
    static const u32 DIV[4] = {8, 32, 128, 1};
    u32 d = DIV[g_oc[0x16] & 3];
    g_frc_cyc += cycles;
    if (g_frc_cyc >= d) {
        u32 frc = ((u32)g_oc[0x12] << 8 | g_oc[0x13]) + g_frc_cyc / d;
        g_frc_cyc %= d;
        g_oc[0x12] = (u8)(frc >> 8); g_oc[0x13] = (u8)frc;
    }
}

static void divide32(void)
{
    s32 n = (s32)oc32(0x104), d = (s32)oc32(0x100);
    if (d == 0) { oc32w(0x108, oc32(0x108) | 1); return; }
    s32 q = (n == (s32)0x80000000 && d == -1) ? n : n / d, r = (n == (s32)0x80000000 && d == -1) ? 0 : n % d;
    oc32w(0x104, (u32)q); oc32w(0x114, (u32)q); oc32w(0x110, (u32)r);
    oc32w(0x11C, (u32)q); oc32w(0x118, (u32)r);
}

static void divide64(void)
{
    s64 n = (s64)((u64)oc32(0x110) << 32 | oc32(0x114));
    s32 d = (s32)oc32(0x100);
    if (d == 0) { oc32w(0x108, oc32(0x108) | 1); return; }
    s64 q = n / d, r = n % d;
    if (q > 0x7FFFFFFF || q < -(s64)0x80000000) { oc32w(0x108, oc32(0x108) | 1); return; }
    oc32w(0x114, (u32)q); oc32w(0x110, (u32)r); oc32w(0x104, (u32)q);
    oc32w(0x11C, (u32)q); oc32w(0x118, (u32)r);
}

static void dmac(int ch)
{
    u32 b = 0x180 + ch * 0x10;
    u32 chcr = oc32(b + 0xC), dmaor = oc32(0x1B0);
    if (!(chcr & 1) || (chcr & 2) || !(dmaor & 1)) return;
    u32 sar = oc32(b), dar = oc32(b + 4), n = oc32(b + 8) & 0xFFFFFF;
    if (!n) n = 0x1000000;
    static int shown;
    if (getenv("SF3PC_DEBUG") && shown++ < 12)
        printf("sf3pc: SH-2 DMA %d: %08X -> %08X, %u units, CHCR %08X\n", ch, sar, dar, n, chcr);
    static const u32 SIZE[4] = {1, 2, 4, 16};
    u32 ts = SIZE[(chcr >> 10) & 3], sm = (chcr >> 12) & 3, dm = (chcr >> 14) & 3;
    for (u32 i = 0; i < n; i++) {
        for (u32 k = 0; k < ts; k += (ts == 16 ? 4 : ts)) {
            u32 u = ts == 16 ? 4 : ts;
            if (u == 1) bus_wr8(dar + k, bus_rd8(sar + k));
            else if (u == 2) bus_wr16(dar + k, bus_rd16(sar + k));
            else bus_wr32(dar + k, bus_rd32(sar + k));
        }
        if (sm == 1) sar += ts; else if (sm == 2) sar -= ts;
        if (dm == 1) dar += ts; else if (dm == 2) dar -= ts;
    }
    oc32w(b, sar); oc32w(b + 4, dar); oc32w(b + 8, 0);
    oc32w(b + 0xC, chcr | 2);
    if (chcr & 4) irq_onchip((int)(oc32(0x1A0 + ch * 8) & 0x7F), g_oc[0xE2] & 0xF);   // IPRA bits 8-11: the DMAC's level
}

static u32 onchip_rd(u32 o, int size)
{
    if (o == 0x12 && size == 1) { g_frc_temp = g_oc[0x13]; return g_oc[0x12]; }
    if (o == 0x13 && size == 1) return g_frc_temp;
    if (size == 1) return g_oc[o];
    if (size == 2) return (u32)g_oc[o] << 8 | g_oc[o + 1];
    return oc32(o);
}

static void onchip_wr(u32 o, u32 v, int size)
{
    if (size == 1) g_oc[o] = (u8)v;
    else if (size == 2) { g_oc[o] = (u8)(v >> 8); g_oc[o + 1] = (u8)v; }
    else oc32w(o, v);
    if (o == 0x104 && size == 4) divide32();
    else if (o == 0x114 && size == 4) divide64();
    else if (o == 0x18C) dmac(0);
    else if (o == 0x19C) dmac(1);
    else if (o == 0x1B0) { dmac(0); dmac(1); }
    else if (o == 0x92 && (v & 0x10)) g_oc[0x92] &= ~0x10;     // the cache purge bit reads back 0
}

// ---- SCU: DMA, DSP, timers, interrupt mask and status ----
static void scu_dma(int lv)
{
    u32 b = 0x25FE0000 + lv * 0x20;
    u32 r = rd32(b), w = rd32(b + 4), c = rd32(b + 8), ad = rd32(b + 0xC), md = rd32(b + 0x14);
    static const u32 WADD[8] = {0, 2, 4, 8, 16, 32, 64, 128};
    u32 radd = (ad >> 8) & 1 ? 4 : 0, wadd = WADD[ad & 7];
    auto run = [&](u32 src, u32 dst, u32 n) {
        if (!n) n = lv == 0 ? 0x100000 : 0x1000;
        bool bbus = (dst & 0x1FFFFFFF) >= 0x05A00000 && (dst & 0x1FFFFFFF) < 0x05FF0000;
        // writes to the B-bus go in 16-bit units, wadd apart per unit: 2 is contiguous; elsewhere 4 is
        u32 step = bbus ? (wadd ? wadd * 2 : 0) : (wadd ? wadd : 0);
        for (u32 i = 0; i < n; i += 4) {
            u32 v = bus_rd32(src);
            if (bbus && wadd == 2) bus_wr32(dst, v), dst += 4;
            else bus_wr32(dst, v), dst += step ? step : 0;
            src += radd ? 4 : 0;
        }
        return std::pair<u32, u32>(src, dst);
    };
    if (md & 0x01000000) {                       // indirect: {count, write address, read address (bit 31: last)}
        u32 t = w;
        for (int k = 0; k < 4096; k++) {
            u32 n = bus_rd32(t), dst = bus_rd32(t + 4), src = bus_rd32(t + 8);
            run(src & 0x07FFFFFF, dst, n);
            t += 12;
            if (src & 0x80000000) break;
        }
        if (md & 0x100) wr32(b + 4, t);
    } else {
        auto e = run(r, w, c);
        if (md & 0x10000) wr32(b, e.first);
        if (md & 0x100) wr32(b + 4, e.second);
    }
    irq_scu(11 - lv);                            // level 0 end: bit 11, level 1: 10, level 2: 9
    static int shown;
    if (getenv("SF3PC_DEBUG") && shown++ < 8)
        printf("sf3pc: SCU DMA level %d (mode %08X, table/write %08X) done, IST %04X IMS %04X\n", lv, md, w, g_ist, scu_ims());
}

void io_scu_dma_event(int factor)
{
    for (int lv = 0; lv < 3; lv++) {
        u32 b = 0x25FE0000 + lv * 0x20;
        if ((rd32(b + 0x10) & 0x100) && (int)(rd32(b + 0x14) & 7) == factor) scu_dma(lv);
    }
}

void io_frame_end(void)
{
    wr16(0x25D00010, 3);                         // VDP1: drawing ended (nothing is drawn in P0)
}

static u32 scu_rd(u32 o)
{
    if (o == 0xA4) return g_ist;
    if (o == 0xC8) return 4;                     // the SCU's version
    if (o == 0x7C) return 0;                     // DMA status: idle
    if (o == 0x80) return rd32(0x25FE0080) & ~0x10000u;
    if (o == 0x8C) return g_dsp_data[(g_dsp_da >> 6) & 3][g_dsp_da++ & 63];
    return rd32(0x25FE0000 + o);
}

static void scu_wr(u32 o, u32 v)
{
    wr32(0x25FE0000 + o, v);
    switch (o) {
    case 0x10: case 0x30: case 0x50:
        if ((v & 0x101) == 0x101 && (rd32(0x25FE0000 + o + 4) & 7) == 7) scu_dma((int)(o >> 5));
        break;
    case 0x80:
        if (v & 0x8000) g_dsp_pc = v & 0xFF;
        if (v & 0x10000) wr32(0x25FE0080, (v & ~0x10000u) | 0x40000);   // "ran": the end flag (P1 runs the program)
        break;
    case 0x84: g_dsp_prog[g_dsp_pc++ & 255] = v; break;
    case 0x88: g_dsp_da = v & 0xFF; break;
    case 0x8C: g_dsp_data[(g_dsp_da >> 6) & 3][g_dsp_da & 63] = v; g_dsp_da++; break;
    case 0xA0: wr32(0x25FE00A0, v & 0xBFFF); irq_check(); break;
    case 0xA4: g_ist &= v; break;
    }
}

// ---- SMPC ----
static u8 smpc_rd_reg(u32 o) { return rd8(0x20100000 + o); }
static void smpc_reg(u32 o, u8 v) { wr8(0x20100000 + o, v); }
static void smpc_command(u8 c)
{
    smpc_reg(0x63, 1);                           // SF: busy
    switch (c) {
    case 0x02: g_slave_on = true; break;         // SSHON (P1: the slave's jobs)
    case 0x03: g_slave_on = false; break;        // SSHOFF
    case 0x10: {                                 // INTBACK
        u8 ir0 = smpc_rd_reg(0x01), ir1 = smpc_rd_reg(0x03);
        u32 k = 0x21;
        if (ir0 & 1) {                           // the status: time, area, system status, saved settings
            static const u8 st[16] = {0x80, 0x20, 0x26, 0x0B, 0x22, 0x12, 0x00, 0x00, 0x00, 0x01, 0x34, 0x00, 0, 0, 0, 0};
            for (int i = 0; i < 16; i++) smpc_reg(0x21 + 2 * i, st[i]);
            k = 0x21 + 32;
            smpc_reg(0x61, (ir1 & 8) ? 0x60 : 0x40);   // SR: status data, peripheral data follows when asked
        } else if (ir1 & 8) {                    // the peripherals: a digital pad on port 1, nothing on port 2
            static const u8 pd[5] = {0xF1, 0x02, 0xFF, 0xFF, 0xF0};
            for (int i = 0; i < 5; i++) smpc_reg(0x21 + 2 * i, pd[i]);
            smpc_reg(0x61, 0xC0);
            (void)k;
        }
        irq_scu(7);
        break;
    }
    case 0x08 /* SSHON? CDON */: case 0x09: case 0x06: case 0x07: case 0x00: case 0x0D: case 0x0E: case 0x0F:
    case 0x16: case 0x17: case 0x18: case 0x19: case 0x1A:
        break;
    default:
        printf("sf3pc: SMPC command 0x%02X\n", c);
    }
    smpc_reg(0x5F, c);                           // OREG31: the command done
    smpc_reg(0x63, 0);                           // SF: free
}

// ---- dispatch by area ----
u32 g_io_last_read;                                     // the register read last (the stall report, sched.cpp)
static u32 io_read(u32 a, int size)
{
    io_cycles();
    g_io_last_read = a;
    u32 m = a & 0x1FFFFFFF;
    if (a >= 0xFFFFFE00) return onchip_rd(a - 0xFFFFFE00, size);
    if ((a >> 28) == 0xC) {
        u32 o = a & 0xFFF;
        if (size == 1) return g_cache_data[o];
        if (size == 2) return (u32)g_cache_data[o] << 8 | g_cache_data[o + 1];
        return (u32)g_cache_data[o] << 24 | (u32)g_cache_data[o + 1] << 16 | (u32)g_cache_data[o + 2] << 8 | g_cache_data[o + 3];
    }
    u32 ua = m | 0x20000000;
    if (m >= 0x05FE0000 && m < 0x05FE0100) {
        u32 v = scu_rd(m & 0xFC);
        return size == 4 ? v : size == 2 ? (v >> (16 - 8 * (m & 2))) & 0xFFFF : (v >> (24 - 8 * (m & 3))) & 0xFF;
    }
    if (m >= 0x05F80000 && m < 0x05F80200) {          // VDP2: the status from the clock
        if ((m & ~1u) == 0x05F80004) {
            u16 st = (u16)((sched_vblank() ? 8 : 0) | 2);
            return size == 2 ? st : (m & 1) ? (st & 0xFF) : st >> 8;
        }
        if ((m & ~1u) == 0x05F8000A) return size == 2 ? (u16)sched_line() : 0;
    }
    if (m >= 0x05D00000 && m < 0x05D00020) {          // VDP1's status: drawing ended
        if ((m & ~1u) == 0x05D00010) return size == 2 ? 3 : 0;
    }
    if (m >= 0x05890000 && m < 0x058A0000) {          // CD block: no disc change, idle (the file layer is GFS's)
        if ((m & 0xFFFF) == 0x0008) return 0x0BC1;
    }
    if (m >= 0x00100000 && m < 0x00100080) {          // SMPC
        return size == 1 ? smpc_rd_reg(m & 0x7F) : 0;
    }
    if (mem_mapped(ua) || mem_mapped(m)) {
        u32 p = mem_mapped(ua) ? ua : m;
        return size == 1 ? rd8(p) : size == 2 ? rd16(p) : rd32(p);
    }
    if (m >= 0x02000000 && m < 0x05000000) return size == 1 ? 0xFF : size == 2 ? 0xFFFF : 0xFFFFFFFF;   // no cartridge
    if (!g_unknown_logged[a >> 20]++) printf("sf3pc: read of 0x%08X (unmapped)\n", a);
    return 0;
}

static void io_write(u32 a, u32 v, int size)
{
    io_cycles();
    u32 m = a & 0x1FFFFFFF;
    if (a >= 0xFFFFFE00) { onchip_wr(a - 0xFFFFFE00, v, size); return; }
    if ((a >> 28) == 0xC) {
        u32 o = a & 0xFFF;
        for (int i = 0; i < size; i++) g_cache_data[(o + i) & 0xFFF] = (u8)(v >> (8 * (size - 1 - i)));
        return;
    }
    if (a - 0x40000000u < 0x40000000u) return;        // the cache's purge area and address array (0x40000000-
                                                      // 0x7FFFFFFF): the SH-2 changes only its cache, the PC has none
    if (m >= 0x01000000 && m < 0x02000000) return;    // MINIT / SINIT: the other CPU signalled (P1: the slave's jobs)
    u32 ua = m | 0x20000000;
    if (m >= 0x05FE0000 && m < 0x05FE0100) {
        if (size == 4) scu_wr(m & 0xFC, v);
        else {
            u32 o = m & 0xFC, cur = rd32(0x25FE0000 + o), sh = size == 2 ? 16 - 8 * (m & 2) : 24 - 8 * (m & 3);
            u32 msk = (size == 2 ? 0xFFFFu : 0xFFu) << sh;
            scu_wr(o, (cur & ~msk) | (v << sh & msk));
        }
        return;
    }
    if (m >= 0x00100000 && m < 0x00100080) {          // SMPC
        smpc_reg(m & 0x7F, (u8)v);
        if ((m & 0x7F) == 0x1F) smpc_command((u8)v);
        return;
    }
    if (m >= 0x05890000 && m < 0x058A0000) {          // CD block: kept (GFS's layer is replaced, cdfile.cpp)
        if (mem_mapped(ua)) { if (size == 2) wr16(ua, (u16)v); else if (size == 4) wr32(ua, v); else wr8(ua, (u8)v); }
        return;
    }
    if (mem_mapped(ua) || mem_mapped(m)) {
        u32 p = mem_mapped(ua) ? ua : m;
        if (size == 1) wr8(p, (u8)v); else if (size == 2) wr16(p, (u16)v); else wr32(p, v);
        return;
    }
    if (m >= 0x02000000 && m < 0x05000000) return;    // no cartridge
    if (!g_unknown_logged[a >> 20]++) printf("sf3pc: write of 0x%08X (unmapped)\n", a);
}

extern "C" u8 pc_io_rd8(u32 a) { return (u8)io_read(a, 1); }
extern "C" u16 pc_io_rd16(u32 a) { return (u16)io_read(a, 2); }
extern "C" u32 pc_io_rd32(u32 a) { return io_read(a, 4); }
extern "C" void pc_io_wr8(u32 a, u8 v) { io_write(a, v, 1); }
extern "C" void pc_io_wr16(u32 a, u16 v) { io_write(a, v, 2); }
extern "C" void pc_io_wr32(u32 a, u32 v) { io_write(a, v, 4); }

void io_init(void)
{
    memset(g_oc, 0, sizeof g_oc);
    wr32(0x25FE00A0, 0xBFFF);                         // SCU: every interrupt masked
    g_ist = 0;
    smpc_reg(0x63, 0);
    smpc_reg(0x61, 0x80);
}
