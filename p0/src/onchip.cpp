// The SH-2's on-chip units, one set per CPU (onchip.h).
#include "onchip.h"
#include "snapshot.h"
extern bool g_sglcap_on;                         // TEST HOOK (sglcap.cpp, --sgl-capture)
void sglcap_copy(u32 src, u32 dst);
#include <cstdio>
#include <cstdlib>
#include <cstring>

OnChip g_onchip[2];

void OnChip::reset(int which)
{
    memset(r, 0, sizeof r);
    cpu = which;
    frc_cyc = 0; frc_temp = 0; dma_units = 0;
    r[0x10] = 0x01;                              // TIER (bit 0 reads 1)
    r[0x17] = 0xE0;                              // TOCR
    ocra = ocrb = 0xFFFF;
    r[0x14] = r[0x15] = 0xFF;
}

// ---- free-running timer (0x10-0x19) ----
void OnChip::frt_flag(u8 bit)
{
    r[0x11] |= bit;
    // an enabled flag requests the FRT's interrupt: input capture (TIER bit 7), compare A/B (bits 3, 2), overflow (1);
    // vectors in VCRC (input capture, compare) and VCRD (overflow), the level in IPRB bits 8-11
    u8 tier = r[0x10];
    int vec = -1;
    if (bit == 0x80 && (tier & 0x80)) vec = r[0x66] & 0x7F;
    else if ((bit == 0x08 && (tier & 0x08)) || (bit == 0x04 && (tier & 0x04))) vec = r[0x67] & 0x7F;
    else if (bit == 0x02 && (tier & 0x02)) vec = r[0x68] & 0x7F;
    if (vec >= 0) onchip_irq(cpu, vec, r[0x60] & 0x0F);
}

void OnChip::tick(u32 cycles)
{
    static const u32 DIV[4] = {8, 32, 128, 1};
    if ((r[0x16] & 3) == 3) return;              // external clock: not on the Saturn
    u32 d = DIV[r[0x16] & 3];
    frc_cyc += cycles;
    if (frc_cyc < d) return;
    u32 n = frc_cyc / d;
    frc_cyc %= d;
    u32 frc = (u32)r[0x12] << 8 | r[0x13];
    // compare matches and the overflow on the way (each counted once per pass, as the counter steps through them)
    while (n) {
        u32 to_a = (u32)(ocra - frc) & 0xFFFF, to_b = (u32)(ocrb - frc) & 0xFFFF, to_ov = 0x10000 - frc;
        if (!to_a) to_a = 0x10000;
        if (!to_b) to_b = 0x10000;
        u32 step = to_a < to_b ? to_a : to_b;
        if (to_ov < step) step = to_ov;
        if (step > n) { frc = (frc + n) & 0xFFFF; break; }
        n -= step;
        frc = (frc + step) & 0xFFFF;
        if (frc == 0 && step == to_ov) frt_flag(0x02);
        if (frc == ocrb) frt_flag(0x04);
        if (frc == ocra) { frt_flag(0x08); if (r[0x11] & 1) frc = 0; }
    }
    r[0x12] = (u8)(frc >> 8); r[0x13] = (u8)frc;
}

void OnChip::capture(void)
{
    r[0x18] = r[0x12]; r[0x19] = r[0x13];        // ICR <- FRC
    frt_flag(0x80);
}

// ---- division unit (0x100-0x11F, mirrored at 0x120) ----
// sh2emu.py's rules: DVDNT (32 / 32) or DVDNTL (DVDNTH:DVDNTL / 32) by DVSR; the quotient into DVDNT, DVDNTL and its
// mirror, the remainder into DVDNTH and its mirror; on a zero divisor or a quotient past 32 bits the overflow flag
// (DVCR bit 0) and a saturated quotient, remainder 0
void OnChip::divide(bool wide)
{
    s64 d = (s32)g32(0x100);
    s64 n = wide ? (s64)((u64)g32(0x110) << 32 | g32(0x114)) : (s64)(s32)g32(0x104);
    bool same = (n < 0) == (d < 0);
    u64 un = n < 0 ? 0 - (u64)n : (u64)n, ud = d < 0 ? 0 - (u64)d : (u64)d;
    u64 uq = d ? un / ud : 0;
    u32 q, rem;
    if (d == 0 || uq > (same ? 0x7FFFFFFFull : 0x80000000ull)) {
        p32(0x108, g32(0x108) | 1);
        q = same ? 0x7FFFFFFF : 0x80000000; rem = 0;
    } else {
        u64 sq = same ? uq : 0 - uq;
        q = (u32)sq;
        rem = (u32)((u64)n - sq * (u64)d);
    }
    p32(0x104, q); p32(0x114, q); p32(0x11C, q);
    p32(0x110, rem); p32(0x118, rem);
}

// ---- DMA controller (0x180-0x1B3; DRCR0/1 at 0x71/0x72): a channel with DE set and TE clear, DMAOR's DME on and no
// NMI or address error, copies at once (auto request; the Saturn's games never use the external request lines) ----
void OnChip::dmac(int ch)
{
    u32 b = 0x180 + ch * 0x10;
    u32 chcr = g32(b + 0xC), dmaor = g32(0x1B0);
    if ((chcr & 3) != 1 || (dmaor & 7) != 1) return;
    u32 sar = g32(b), dar = g32(b + 4), n = g32(b + 8) & 0xFFFFFF;
    if (!n) n = 0x1000000;
    static int shown;
    if (getenv("SF3PC_DEBUG") && shown++ < 12)
        printf("sf3pc: SH-2 DMA %d (%s): %08X -> %08X, %u units, CHCR %08X\n", ch, cpu ? "slave" : "master", sar, dar, n, chcr);
    static const u32 SIZE[4] = {1, 2, 4, 16};
    u32 ts = SIZE[(chcr >> 10) & 3], sm = (chcr >> 12) & 3, dm = (chcr >> 14) & 3;
    u32 u = ts == 16 ? 4 : ts;
    bool cd_is_port(u32 a);                      // cdblock.cpp: a transfer out of the CD block's data port
    u32 cd_port_pos(void);
    void cd_dma_landed(u32 to, u32 n, u32 port_pos_before);
    bool port = cd_is_port(sar) && dm == 1;
    u32 port_pos = port ? cd_port_pos() : 0, dar0 = dar, sar0 = sar;
    u32 bytes = n * ts;
    void io_cram_dma_begin(void);                // io.cpp: (R8) a DMA into colour RAM before this one has landed
    if (!cpu) io_cram_dma_begin();
    if (ts == 16) {
        // 16-byte mode (measured against Beetle, 26 Nov 2026): TCR counts longwords, not 16-byte transfers (SGL sets
        // TCR = bytes / 4). A transfer moves 4 longwords: read from SAR upward, written at DAR (+4 each, -4 if DM is
        // decrement, in place if DM is fixed); the source then moves on 16 (always; a fixed or decrementing SM is not
        // honoured). A TCR that is no multiple of 4 ends the last transfer early (SAR still moves 16). TCR runs to 0.
        bytes = n * 4;
        for (u32 left = n; left; ) {
            u32 k = left < 4 ? left : 4;
            for (u32 j = 0; j < k; j++) {
                bus_wr32(dar, bus_rd32(sar + j * 4));
                if (g_sglcap_on) sglcap_copy(sar + j * 4, dar);       // TEST HOOK: the copy's provenance
                if (dm == 1) dar += 4; else if (dm == 2) dar -= 4;
            }
            sar += 16; left -= k;
        }
    } else {
        for (u32 i = 0; i < n; i++) {
            if (u == 1) bus_wr8(dar, bus_rd8(sar));
            else if (u == 2) bus_wr16(dar, bus_rd16(sar));
            else bus_wr32(dar, bus_rd32(sar));
            if (g_sglcap_on) sglcap_copy(sar, dar);                   // TEST HOOK: the copy's provenance
            if (sm == 1) sar += ts; else if (sm == 2) sar -= ts;
            if (dm == 1) dar += ts; else if (dm == 2) dar -= ts;
        }
    }
    dma_units += n;
    void code_written(u32 a, u32 n);             // slave.cpp: the interpreter's decoded code there is stale
    if (port) cd_dma_landed(dar0, bytes, port_pos);
    else code_written(dm == 2 ? dar : g32(b + 4), bytes);
    void io_cram_dma_note(u32 dst, u32 n);       // io.cpp: (R8) the master's copy into colour RAM lands late
    if (!cpu && dm == 1 && !port) io_cram_dma_note(dar0, bytes);
    { extern bool g_upreg_on; void upreg_dma(int, u32, u32, u32, bool);
      if (g_upreg_on && !port) upreg_dma(2, sar0, dar0, bytes, dm == 1); }     // the upload registry (VDP1 VRAM writes)
    p32(b, sar); p32(b + 4, dar); p32(b + 8, 0);
    p32(b + 0xC, chcr | 2);
    if (chcr & 4) onchip_irq(cpu, (int)(g32(0x1A0 + ch * 8) & 0x7F), r[0xE2] & 0x0F);   // VCRDMA, IPRA bits 8-11
}

// ---- access ----
u32 OnChip::rd(u32 o, int size)
{
    if (o >= 0x120 && o < 0x140) o -= 0x20;      // the division unit's mirror
    if (size == 1) {
        if (o == 0x12) { frc_temp = r[0x13]; return r[0x12]; }
        if (o == 0x13) return frc_temp;
        if (o == 0x18) { frc_temp = r[0x19]; return r[0x18]; }
        if (o == 0x19) return frc_temp;
        if (o == 0x14 || o == 0x15) {
            u16 v = (r[0x17] & 0x10) ? ocrb : ocra;
            return o == 0x14 ? v >> 8 : v & 0xFF;
        }
        return r[o];
    }
    if (size == 2) return (u32)r[o] << 8 | r[o + 1];
    return g32(o);
}

void OnChip::wr(u32 o, u32 v, int size)
{
    if (o >= 0x120 && o < 0x140) o -= 0x20;
    if (size == 1) {
        switch (o) {
        case 0x10: r[o] = (u8)(v | 1); return;   // TIER: bit 0 stays 1
        case 0x11: r[o] = (u8)((r[o] & v & 0x8E) | (v & 1)); return;   // FTCSR: flags only cleared, CCLRA written
        case 0x12: frc_temp = (u8)v; return;     // FRC high: into TEMP
        case 0x13: r[0x12] = frc_temp; r[0x13] = (u8)v; return;
        case 0x14: frc_temp = (u8)v; return;     // OCR high: into TEMP
        case 0x15: {
            u16 w = (u16)(frc_temp << 8 | (v & 0xFF));
            if (r[0x17] & 0x10) ocrb = w; else ocra = w;
            return;
        }
        case 0x18: case 0x19: return;            // ICR: read only
        }
        r[o] = (u8)v;
    } else if (size == 2) {
        r[o] = (u8)(v >> 8); r[o + 1] = (u8)v;
    } else {
        p32(o, v);
    }
    u32 end = o + (u32)size;
    if (end == 0x108 && (o & ~3u) == 0x104) divide(false);
    else if (end == 0x118 && (o & ~3u) == 0x114) divide(true);
    else if ((o & ~3u) == 0x18C) dmac(0);
    else if ((o & ~3u) == 0x19C) dmac(1);
    else if ((o & ~3u) == 0x1B0) { dmac(0); dmac(1); }
    else if (o == 0x92 && (v & 0x10)) r[0x92] &= ~0x10;   // CCR: the purge bit reads back 0
}

// (PC saves, snapshot.cpp) both CPUs' on-chip registers and the FRT's own state
void onchip_snap(SnapIO &io)
{
    for (OnChip &c : g_onchip) { io.arr(c.r); io.v(c.ocra); io.v(c.ocrb); io.v(c.frc_cyc); io.v(c.frc_temp); io.v(c.dma_units); }
}
