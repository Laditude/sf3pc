// The Saturn's registers as the game's C sees them (PC P0): every access to an MB pc_memmap marks as registers comes here
// (values in the CPU's order). Registers in a mapped area keep their value there, in the Saturn's byte order; what a
// read or write sets off is done at once: the SH-2's divider and DMA controller, the SCU's DMA, interrupt mask and
// status, the SMPC's commands, the display's status bits from the clock, the SCSP's registers (runtime/audio), the SCU
// DSP's port (runtime/scu_dsp: its programs run there). VDP1 drawing is later work: its registers are kept.
#include "sat.h"
#include "snapshot.h"
#include "onchip.h"
#include "frontend.h"
#include "../../runtime/scu_dsp/scu_dsp_platform.h"
#include <cstdio>
#include <cstring>
#include <utility>
#include <cstdlib>

void (*g_fe_vdp1_write)(u32 off, u16 v);                // the front end's VDP1 latch (frontend.h): null when headless
void vdp1fb_reg_write(u32 off, u16 v);                  // vdp1fb.cpp: VDP1's frame buffers as the CPU sees them
void vdp1fb_vblank_in(void);
void io_cycles(void);                                   // sched.cpp
void irq_onchip(int vector, int level);
static u8 g_cache_data[0x1000];                         // the cache's data array (0xC0000000)
static u8 g_cart_setup[2];                              // the RAM cartridge's set-up word (0x257EFFFE)
static u32 g_ist;                                       // SCU interrupt status
bool g_slave_on;                                        // the slave CPU switched on (SMPC SSHON: slave.cpp)
extern bool g_slv_nat;                                  // sglnative.cpp: the slave's C runs
extern bool g_in_slave;                                 // slave.cpp: the slave runs (its accesses take no master time)
void slave_power(bool on);
void slave_signal(void);
void sound_power(bool on);                              // runtime/audio/sound.cpp: the sound CPU, the chip
u32 sound_reg_read(u32 off, int size);
void sound_reg_write(u32 off, u32 v, int size);
void sound_ram_write(u32 off, u32 v, int size);
void code_written(u32 a, u32 n);
u32 cd_read(u32 m, int size);                           // cdblock.cpp
void cd_write(u32 m, u32 v, int size);
bool cd_is_port(u32 a);
u32 cd_port_pos(void);
void cd_dma_landed(u32 to, u32 n, u32 port_pos_before);
static int g_unknown_logged[4096];
extern bool g_sglcap_on;                                // TEST HOOK (sglcap.cpp, --sgl-capture)
void sglcap_copy(u32 src, u32 dst);
extern bool g_sgltap_on;                                // the SGL tap (sgltap.cpp)
extern bool g_upreg_on;                                 // the upload registry (upreg.cpp, --tex-report)
void upreg_dma(int via, u32 src, u32 dst, u32 n, bool contiguous);
void sgltap_list_dma(u32 table);
bool sglbuf_dma_is_frame_table(u32 t);                 // sglbuf.cpp: --sgl-limits 1, SGL's own (moved) frame table
u32 sglbuf_dma_cap(void);
u32 sglbuf_dma_clip(u32 dst, u32 n);
void sglbuf_dma_table_done(u32 entries, bool dropped);

u32 scu_ims(void) { return rd32(0x25FE00A0); }
u32 scu_ist(void) { return g_ist; }
void scu_ist_clear(u32 bits) { g_ist &= ~bits; }
void scu_ims_set(u32 v) { wr32(0x25FE00A0, v & 0xBFFF); irq_check(); }
void irq_scu(int bit) { g_ist |= 1u << bit; }

// ---- the bus, as a CPU or DMA sees it (an address that is neither the Saturn's memory nor a register goes to the
// register path too, which reports it: a transfer set up from leftover registers must not touch host memory) ----
// --pc-vacated-watch (vacated.cpp, test only): the bus's accesses to work RAM-H are noted there (the SH-2 interpreters' buses set
// whose they are; otherwise the platform's: a DMA, a load's patch bytes). An SH-2 instruction fetch is not an access the watch notes.
static bool direct(u32 a) { return !is_io(a) && mem_mapped(a); }
void vw_bus(u32 a, int size, bool wr, u32 v);
static inline void vw_note(u32 a, int size, bool wr, u32 v) { if (__builtin_expect(g_vw_on, 0) && vw_mb(a)) vw_bus(a, size, wr, v); }
u8 bus_rd8(u32 a) { u8 v = direct(a) ? rd8(a) : pc_io_rd8(a); vw_note(a, 1, false, v); return v; }
u16 bus_rd16(u32 a) { u16 v = direct(a) ? rd16(a) : pc_io_rd16(a); vw_note(a, 2, false, v); return v; }
u32 bus_rd32(u32 a) { u32 v = direct(a) ? rd32(a) : pc_io_rd32(a); vw_note(a, 4, false, v); return v; }
void bus_wr8(u32 a, u8 v) { vw_note(a, 1, true, v); if (direct(a)) wr8(a, v); else pc_io_wr8(a, v); }
void bus_wr16(u32 a, u16 v) { vw_note(a, 2, true, v); if (direct(a)) wr16(a, v); else pc_io_wr16(a, v); }
void bus_wr32(u32 a, u32 v) { vw_note(a, 4, true, v); if (direct(a)) wr32(a, v); else pc_io_wr32(a, v); }
u16 bus_fetch16(u32 a) { return direct(a) ? rd16(a) : pc_io_rd16(a); }

// ---- SH-2 on-chip units: the master's (onchip.cpp) ----
void onchip_frc_tick(u32 cycles) { g_onchip[0].tick(cycles); }

void onchip_irq_slave(int vector, int level);           // slave.cpp
void onchip_irq(int cpu, int vector, int level)
{
    if (cpu == 0) irq_onchip(vector, level);
    else onchip_irq_slave(vector, level);
}

// ---- SCU: DMA, DSP, timers, interrupt mask and status ----

// (R8) A DMA into VDP2's colour RAM (the SCU's, or the master SH-2's own channel: onchip.cpp) lands late. The PC copies at
// the DMA's start; on the Saturn the words are written one after another while the CPU goes on, so a CPU write to a word
// the DMA has not reached yet is overwritten by it. S3's X006 (x006_backdrop_load, 0x06045A64) starts the backdrop palette's
// copy (CRAM 0x25F00A00, 512 bytes; SGL's copy 0x06016E04 takes the SH-2's channel 0 for a source in low work RAM) and at
// once writes 0x8000 to its last colour (0x25F00BFE): on the Saturn the copy's own last word lands after it, so the source's
// colour stays (S3's epilogue: the snow's white, 0x7FFF); on the PC the 0x8000 stuck and drew black holes. The time per
// 16-bit word is an estimate (4 cycles: 512 bytes in 1,024 cycles, under a display line), counted on the CPU's clock from
// the DMA's return (the PC's copy itself adds its register writes' cycles to that clock). One DMA is followed at a time; a
// new DMA into colour RAM replaces it (SGL waits for the last to end before it starts one).
static const u32 CRAM_DMA_WORD_CYC = 4;
static u32 g_cdma_dst, g_cdma_n;                         // the DMA's range in colour RAM (0x05F00000-based), bytes (0: none)
static u64 g_cdma_t0;                                    // the CPU's clock when the DMA returned
static int g_cdma_log = -1;                              // TEST HOOK: SF3PC_CRAM_DMA_LOG=1 lists each CPU write kept back
// a DMA begins: one into colour RAM before it has landed (SGL waits for the last DMA to end), so its own writes go through
void io_cram_dma_begin(void) { g_cdma_n = 0; }
void io_cram_dma_note(u32 dst, u32 n)
{
    u32 m = dst & 0x1FFFFFFF;
    if (m >= 0x05F01000 || m + n <= 0x05F00000) return;
    u32 lo = m < 0x05F00000 ? 0x05F00000 : m, hi = m + n > 0x05F01000 ? 0x05F01000 : m + n;
    g_cdma_dst = lo; g_cdma_n = hi - lo; g_cdma_t0 = sched_now();
}
// the bytes of a CPU write at m (size bytes) that the DMA lands on later: their mask (bit i: byte i of the access)
static u32 cram_dma_later(u32 m, int size)
{
    if (!g_cdma_n) return 0;
    u64 dt = sched_now() - g_cdma_t0;
    if (dt >= (u64)(g_cdma_n / 2) * CRAM_DMA_WORD_CYC) { g_cdma_n = 0; return 0; }
    u32 mask = 0;
    for (int i = 0; i < size; i++) {
        u32 o = m + i - g_cdma_dst;
        if (o < g_cdma_n && dt < (u64)(o / 2 + 1) * CRAM_DMA_WORD_CYC) mask |= 1u << i;
    }
    return mask;
}

static void scu_dma(int lv)
{
    u32 b = 0x25FE0000 + lv * 0x20;
    io_cram_dma_begin();                         // (R8: a DMA into colour RAM before this one has landed)
    u32 r = rd32(b), w = rd32(b + 4), c = rd32(b + 8), ad = rd32(b + 0xC), md = rd32(b + 0x14);
    static const u32 WADD[8] = {0, 2, 4, 8, 16, 32, 64, 128};
    u32 radd = (ad >> 8) & 1 ? 4 : 0, wadd = WADD[ad & 7];
    auto run = [&](u32 src, u32 dst, u32 n) {
        if (!n) n = lv == 0 ? 0x100000 : 0x1000;
        bool port = cd_is_port(src);
        u32 port_pos = port ? cd_port_pos() : 0, dst0 = dst, src0 = src;
        bool bbus = (dst & 0x1FFFFFFF) >= 0x05A00000 && (dst & 0x1FFFFFFF) < 0x05FF0000;
        if (!bbus) code_written(dst, n);
        // writes to the B-bus go in 16-bit units, wadd apart per unit: 2 is contiguous; elsewhere 4 is
        u32 step = bbus ? (wadd ? wadd * 2 : 0) : (wadd ? wadd : 0);
        for (u32 i = 0; i < n; i += 4) {
            u32 v = bus_rd32(src);
            bus_wr32(dst, v);
            if (g_sglcap_on) sglcap_copy(src, dst);    // TEST HOOK: the copy's provenance
            dst += bbus && wadd == 2 ? 4 : step ? step : 0;
            src += radd ? 4 : 0;
        }
        if (port) cd_dma_landed(dst0, n, port_pos);         // which file's bytes went where (residency)
        if (bbus && wadd == 2) io_cram_dma_note(dst0, n);   // (R8) a copy into colour RAM lands late (above)
        if (g_upreg_on && !port) upreg_dma(1, src0, dst0, n, bbus && wadd == 2);   // the upload registry (VDP1 VRAM writes)
        return std::pair<u32, u32>(src, dst);
    };
    if (md & 0x01000000) {                       // indirect: {count, write address, read address (bit 31: last)}
        u32 t = w;
        if (g_sgltap_on) sgltap_list_dma(t);     // SGL's list DMA: the tap's frame now in VDP1 VRAM
        // --sgl-limits 1 (sglbuf.cpp): SGL's own frame table has no 4,096-entry cap, and what would land past VDP1's command area
        // (the slave gives entry i the slot 0x25C00060 + 32 i; the Saturn's 1,506 end at 0x25C0BCA0) is dropped and counted: it would
        // write 1ST's VDP1 data (the backdrop's texels), the texture heap, then VDP1's frame buffers, registers and VDP2. Every other
        // table is as before.
        bool sgl = sglbuf_dma_is_frame_table(t), dropped = false;
        u32 cap = sgl ? sglbuf_dma_cap() : 4096, k = 0;
        for (; k < cap; k++) {
            u32 n = bus_rd32(t), dst = bus_rd32(t + 4), src = bus_rd32(t + 8);
            bool skip = false;
            if (sgl && n) {
                u32 keep = sglbuf_dma_clip(dst, n);
                if (keep != n) dropped = true;
                if (!keep) skip = true;
                n = keep;
            }
            if (!skip) run(src & 0x07FFFFFF, dst, n);
            t += 12;
            if (src & 0x80000000) { k++; break; }
        }
        if (sgl) sglbuf_dma_table_done(k, dropped);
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
    vdp1fb_vblank_in();                          // its frame-buffer change: the CPU's view of the buffers (vdp1fb.cpp)
}

static u32 scu_rd(u32 o)
{
    if (o == 0xA4) return g_ist;
    if (o == 0xC8) return 4;                     // the SCU's version
    if (o == 0x7C) return 0;                     // DMA status: idle
    if (o >= 0x80 && o <= 0x8C) return scu_dsp_read(o);    // the DSP's port (runtime/scu_dsp)
    return rd32(0x25FE0000 + o);
}

static void scu_wr(u32 o, u32 v)
{
    wr32(0x25FE0000 + o, v);
    switch (o) {
    case 0x10: case 0x30: case 0x50:
        if ((v & 0x101) == 0x101 && (rd32(0x25FE0000 + o + 4) & 7) == 7) scu_dma((int)(o >> 5));
        break;
    case 0x80: case 0x84: case 0x88: case 0x8C:
        scu_dsp_write(o, v);                            // the DSP's port (runtime/scu_dsp, the immediate mode)
        break;
    case 0xA0: wr32(0x25FE00A0, v & 0xBFFF); irq_check(); break;
    case 0xA4: g_ist &= v; break;
    }
}

// ---- SMPC ----
static u8 smpc_rd_reg(u32 o) { return rd8(0x20100000 + o); }
static void smpc_reg(u32 o, u8 v) { wr8(0x20100000 + o, v); }
static bool g_smpc_periph_pending;              // INTBACK: the status went out, the peripherals' data waits for a continue

// INTBACK's peripheral data: a digital pad on port 1 (pad.cpp's latched buttons; a pressed one reads 0: the port's
// status F1 = direct, one peripheral; the pad's id 02 = digital, 2 bytes; the two data bytes), nothing on port 2 (F0).
// SR 0xC0: peripheral data, the last of it (SGL's interrupt then parses it into its peripheral table, which 1ST's
// frame interrupt reads: id 2 and the buttons into the pad word 0x060214AC)
static void smpc_peripherals(void)
{
    u16 b = (u16)~pad_get(0);
    const u8 pd[5] = {0xF1, 0x02, (u8)(b >> 8), (u8)(b | 7), 0xF0};
    for (int i = 0; i < 5; i++) smpc_reg(0x21 + 2 * i, pd[i]);
    smpc_reg(0x61, 0xC0);
    irq_scu(7);
}

// ---- the SMPC's clock (P4: the saves' dates follow it) ----
// The time INTBACK's status reports: a start time plus the counted clock's seconds since the start, so a headless run
// with the same start repeats exactly. The start: --rtc (a date, or "now"); play takes the local time when the
// program starts (main.cpp), headless runs 2026-11-22 12:00:00 (the fixed time P1 reported).
static s64 g_rtc_start = -1;                     // seconds since 1970-01-01 00:00 of the wall-clock calendar
static s64 days_from_civil(s64 y, unsigned m, unsigned d)
{
    y -= m <= 2;
    s64 era = (y >= 0 ? y : y - 399) / 400;
    unsigned yoe = (unsigned)(y - era * 400), doy = (153 * (m > 2 ? m - 3 : m + 9) + 2) / 5 + d - 1;
    unsigned doe = yoe * 365 + yoe / 4 - yoe / 100 + doy;
    return era * 146097 + (s64)doe - 719468;
}
void rtc_set_start(int y, int mo, int d, int h, int mi, int s)
{
    g_rtc_start = days_from_civil(y, (unsigned)mo, (unsigned)d) * 86400 + h * 3600 + mi * 60 + s;
}
static u8 bcd(unsigned v) { return (u8)((v / 10) << 4 | v % 10); }
static void rtc_now(u8 t[7])
{
    if (g_rtc_start < 0) rtc_set_start(2026, 11, 22, 12, 0, 0);
    s64 now = g_rtc_start + (s64)(sched_now() / 26846600u);
    s64 z = now / 86400, sec = now % 86400;
    unsigned wd = (unsigned)((z + 4) % 7);       // 1970-01-01 was a Thursday
    z += 719468;
    s64 era = z / 146097;
    unsigned doe = (unsigned)(z - era * 146097), yoe = (doe - doe / 1460 + doe / 36524 - doe / 146096) / 365;
    s64 y = (s64)yoe + era * 400;
    unsigned doy = doe - (365 * yoe + yoe / 4 - yoe / 100), mp = (5 * doy + 2) / 153;
    unsigned d = doy - (153 * mp + 2) / 5 + 1, m = mp < 10 ? mp + 3 : mp - 9;
    y += m <= 2;
    t[0] = bcd((unsigned)(y / 100)); t[1] = bcd((unsigned)(y % 100));
    t[2] = (u8)(wd << 4 | m);
    t[3] = bcd(d); t[4] = bcd((unsigned)(sec / 3600)); t[5] = bcd((unsigned)(sec / 60 % 60)); t[6] = bcd((unsigned)(sec % 60));
}

// a write of IREG0 while INTBACK's peripheral data waits: bit 6 (break) drops it, otherwise it is the continue request
// (SGL's interrupt toggles bit 7 for each) and the data comes with another interrupt
static void smpc_ireg0(u8 v)
{
    if (!g_smpc_periph_pending) return;
    g_smpc_periph_pending = false;
    if (!(v & 0x40)) smpc_peripherals();
}

static void smpc_command(u8 c)
{
    smpc_reg(0x63, 1);                           // SF: busy
    static int shown;
    if (getenv("SF3PC_DEBUG") && c != 0x10 && shown++ < 40) printf("sf3pc: SMPC command 0x%02X (frame %u)\n", c, g_frames);
    switch (c) {
    case 0x02: slave_power(true); break;         // SSHON: the slave starts at the next signal (slave.cpp)
    case 0x03: slave_power(false); break;        // SSHOFF
    case 0x06: sound_power(true); break;         // SNDON: the sound CPU runs (runtime/audio/sound.cpp)
    case 0x07: sound_power(false); break;        // SNDOFF
    case 0x10: {                                 // INTBACK
        u8 ir0 = smpc_rd_reg(0x01), ir1 = smpc_rd_reg(0x03);
        g_smpc_periph_pending = false;
        if (ir0 & 1) {                           // the status: time, area, system status, saved settings
            u8 st[16] = {0x80, 0x20, 0x26, 0x0B, 0x22, 0x12, 0x00, 0x00, 0x00, 0x01, 0x34, 0x00, 0, 0, 0, 0};
            rtc_now(st + 1);                     // OREG1-7: the year (2 BCD bytes), weekday << 4 | month, day,
                                                 // hour, minute, second
            for (int i = 0; i < 16; i++) smpc_reg(0x21 + 2 * i, st[i]);
            smpc_reg(0x61, (ir1 & 8) ? 0x60 : 0x40);   // SR: status data, peripheral data follows when asked
            g_smpc_periph_pending = (ir1 & 8) != 0;
            irq_scu(7);
        } else if (ir1 & 8) smpc_peripherals();  // the peripherals at once
        else irq_scu(7);
        break;
    }
    case 0x08 /* CDON */: case 0x09: case 0x00: case 0x0D: case 0x0E: case 0x0F:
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
// TEST HOOK (tests/pc_funcdiff): when set, every register access goes to the test's model instead (sh2emu.py's: the
// registers as plain memory, the SH-2's divider and DMA controller at once), from the game's C and the interpreter alike
u32 (*g_test_io_rd)(u32 a, int size);
void (*g_test_io_wr)(u32 a, u32 v, int size);
// TEST HOOK (--low-read ADDR=BYTE[,...], test only): bytes answered for reads of the BIOS's area 0x00000000-0x000FFFFF,
// where the PC has no BIOS and reads 0. To show what a byte a Saturn's BIOS gives a game read there changes (M2: X012's
// AI reads 0x00000050/51 for a unit with no placement slot); the bytes come from the test's command line.
static u8 g_low_val[16];
static u32 g_low_addr[16], g_low_n;
void io_low_read(const char *spec)
{
    for (const char *p = spec; *p && g_low_n < 16;) {
        char *e;
        g_low_addr[g_low_n] = strtoul(p, &e, 16);
        g_low_val[g_low_n++] = (u8)strtoul(e + 1, &e, 16);
        p = *e ? e + 1 : e;
    }
}
// --low-log (test only; the coordinator's question after X012's null-slot fix): every read (and write) of the BIOS's
// area 0x00000000-0x0007FFFF, or of an address the Saturn's bus would decode there (A27/A28 not decoded: 0x08000000,
// 0x10000000, 0x18000000 up, when nothing on the PC answers), logged: each distinct (access, address, size, function
// entered last) once at its first frame with the last four functions entered (the ring's entries: the reader is the
// last one unless it called others before the read), then counted; the counts at the run's end (io_low_report).
static bool g_low_log;
struct LowKey { u32 a, fn; u8 size, wr; bool operator<(const LowKey &o) const {
    return a != o.a ? a < o.a : fn != o.fn ? fn < o.fn : size != o.size ? size < o.size : wr < o.wr; } };
#include <map>
static std::map<LowKey, std::pair<u32, u32>> g_low_seen;      // -> (count, first frame)
u32 sched_ring(int back);                                      // sched.cpp: the k-th function entered back (0: last)
void io_low_log(void) { g_low_log = true; }
static void low_note(u32 a, u32 m, int size, bool wr)
{
    if (!g_low_log) return;
    u32 b = m & 0x07FFFFFF;
    if (b >= 0x00080000 || (m >= 0x00080000 && m < 0x08000000)) return;
    LowKey k{a, sched_ring(0), (u8)size, (u8)wr};
    auto it = g_low_seen.find(k);
    if (it != g_low_seen.end()) { it->second.first++; return; }
    g_low_seen[k] = {1, g_frames};
    printf("sf3pc: BIOS-range %s of 0x%08X (size %d; the Saturn's BIOS byte 0x%05X) at frame %u, calls %08X %08X %08X %08X "
           "(last first)\n", wr ? "write" : "read", a, size, b, g_frames, sched_ring(0), sched_ring(1), sched_ring(2),
           sched_ring(3));
}
void io_low_report(void)
{
    if (!g_low_log) return;
    printf("sf3pc: BIOS-range accesses: %zu distinct", g_low_seen.size());
    for (auto &e : g_low_seen)
        printf("; %s 0x%08X/%u in %08X x%u from frame %u", e.first.wr ? "write" : "read", e.first.a, e.first.size,
               e.first.fn, e.second.first, e.second.second);
    printf("\n");
}

static bool low_read(u32 m, int size, u32 *v)
{
    if (!g_low_n || m >= 0x00100000) return false;
    u32 r = 0;
    for (int i = 0; i < size; i++) {
        u8 b = 0;
        for (u32 k = 0; k < g_low_n; k++) if (g_low_addr[k] == m + i) b = g_low_val[k];
        r = r << 8 | b;
    }
    *v = r;
    return true;
}

// the first access in each MB nothing answers: logged with the frame and the C's last calls (tools/m2_runs.py counts
// them as faults)
void trace_last(int n);                                    // sched.cpp
static void unmapped_log(const char *what, u32 a)
{
    printf("sf3pc: %s of 0x%08X (unmapped) at frame %u\n", what, a, g_frames);
    fflush(stdout);
    trace_last(12);
}

// (r2pc O3, 11 Dec 2026) the sound library's command slot through its queue pointer before the sound set-up. When the soft
// reset fires, 1ST's frame interrupt stops the 8 channels (s1st_frame_irq 0x06010EDC: sl_seq_stop 0x06017CA8, each through
// sl_slot_find 0x060191F8), and 1ST's restart sends the sound reset (s1st_restart 0x06011684: sl_cmd10_b 0x06017AF8). With
// all four buttons still held, the reset fires again soon after the restart (13 frames at the play budget 4, 30 at
// --cpu-budget 1; Beetle 95), before s1st_sound_init has set the queue (SL_QUEUE 0x060239C4 and SL_CUR 0x060239E0, 0 after
// main's BSS clear; Beetle 149 frames after the reset): the slot search reads bytes 0x00-0x60 and the command goes to
// 0x00-0x06. The Saturn runs the same code: its reads get the BIOS ROM's bytes, its writes are ignored. The PC has no BIOS:
// the reads get 0 (slot 0 free) and the writes are dropped. Either way the restart that follows clears SL_CUR and
// SL_QUEUE again (the BSS) before anything reads them, so no value survives. The access is noted once as the game's own,
// not as an unmapped access (tools/m2_runs.py counts those as faults). Any other access of the BIOS's area keeps the
// unmapped line: a null pointer elsewhere can change what the game does (X012's AI, docs/PC_NATIVE.md 28)
static bool sound_slot_before_setup(u32 a, u32 m, bool wr)
{
    if (m >= 0x80 || sched_ring(0) != 0x060191F8 || rd32(0x060239C4) != 0) return false;
    static bool noted = false;
    if (!noted) {
        noted = true;
        printf("sf3pc: the sound library's slot search before its set-up (a soft reset fired again while the four buttons "
               "were held): %s of 0x%08X at frame %u, the Saturn's BIOS ROM (reads answered 0, writes dropped; noted once)\n",
               wr ? "write" : "read", a, g_frames);
    }
    return true;
}

static u32 io_read(u32 a, int size)
{
    if (g_test_io_rd) return g_test_io_rd(a, size);    // TEST HOOK
    io_cycles();
    g_io_last_read = a;
    u32 m = a & 0x1FFFFFFF;
    if (a >= 0xFFFFFE00) return g_onchip[g_slv_nat].rd(a - 0xFFFFFE00, size);   // (the native slave's: its own units)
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
    if (m >= 0x05800000 && m < 0x05900000) return cd_read(m, size);   // the CD block (cdblock.cpp)
    if (m >= 0x05B00000 && m < 0x05B01000) return sound_reg_read(m & 0xFFF, size);   // the SCSP (runtime/audio)
    if (m >= 0x00100000 && m < 0x00100080) {          // SMPC
        return size == 1 ? smpc_rd_reg(m & 0x7F) : 0;
    }
    if (g_ramcart && (m >> 20) == 0x04F) {            // the cartridge's ID MB (STN-47): the ID byte 0x5C at its last byte
        u32 r = 0;
        for (int i = 0; i < size; i++) r = r << 8 | (m + i == 0x04FFFFFF ? 0x5Cu : 0u);
        return r;
    }
    if (g_ramcart && (m & ~3u) == (0x057EFFFEu & ~3u)) {   // STN-47's set-up word, kept (reads give it back)
        u32 r = 0;
        for (int i = 0; i < size; i++) r = r << 8 | ((m + i) >= 0x057EFFFE && (m + i) <= 0x057EFFFF ? g_cart_setup[(m + i) & 1] : 0u);
        return r;
    }
    if (mem_mapped(ua) || mem_mapped(m)) {
        u32 p = mem_mapped(ua) ? ua : m;
        return size == 1 ? rd8(p) : size == 2 ? rd16(p) : rd32(p);
    }
    if (m >= 0x02000000 && m < 0x05000000) return size == 1 ? 0xFF : size == 2 ? 0xFFFF : 0xFFFFFFFF;   // no cartridge
    u32 lv;
    low_note(a, m, size, false);                          // TEST HOOK (--low-log)
    if (low_read(m, size, &lv)) return lv;                // TEST HOOK
    if (sound_slot_before_setup(a, m, false)) return 0;   // (r2pc O3: the held soft reset's channel stops; above)
    if (m >= 0x01000000 && m < 0x02000000) {          // MINIT / SINIT take writes only: a Saturn read gets the open bus (the
        // data-bus latch). The original game reads here: X012's spell-target list with area 0 (its guard rejects only areas
        // above 4) indexes the 8 bytes before the area table, the pointer 0x012C0002 (docs/PC_NATIVE.md 28). The PC answers 0
        // (deterministic) and notes the first read, not as a fault (no "(unmapped)": tools/m2_runs.py counts those)
        static bool noted = false;
        if (!noted) { noted = true; printf("sf3pc: open-bus read of 0x%08X at frame %u (MINIT/SINIT: answered 0)\n", a, g_frames); }
        return 0;
    }
    if (!g_unknown_logged[a >> 20]++) unmapped_log("read", a);
    return 0;
}

static void io_write(u32 a, u32 v, int size)
{
    if (g_test_io_wr) { g_test_io_wr(a, v, size); return; }   // TEST HOOK
    io_cycles();
    u32 m = a & 0x1FFFFFFF;
    if (a >= 0xFFFFFE00) { g_onchip[g_slv_nat].wr(a - 0xFFFFFE00, v, size); return; }
    if ((a >> 28) == 0xC) {
        u32 o = a & 0xFFF;
        for (int i = 0; i < size; i++) g_cache_data[(o + i) & 0xFFF] = (u8)(v >> (8 * (size - 1 - i)));
        return;
    }
    if (a - 0x40000000u < 0x40000000u) return;        // the cache's purge area and address array (0x40000000-
                                                      // 0x7FFFFFFF): the SH-2 changes only its cache, the PC has none
    if (m >= 0x01000000 && m < 0x02000000) {          // MINIT: the slave's FTI (slave.cpp runs it); SINIT: the master's
        if (m < 0x01800000) slave_signal(); else g_onchip[0].capture();
        return;
    }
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
        else if ((m & 0x7F) == 0x01) smpc_ireg0((u8)v);
        return;
    }
    if (m >= 0x05800000 && m < 0x05900000) { cd_write(m, v, size); return; }   // the CD block (cdblock.cpp)
    if (m >= 0x05B00000 && m < 0x05B01000) { sound_reg_write(m & 0xFFF, v, size); return; }   // the SCSP
    if ((m & 0x1FF00000) == 0x05A00000) sound_ram_write(m & 0xFFFFF, v, size);   // (--sound-record only)
    if (g_ramcart && (m >> 20) == 0x04F) return;       // the cartridge's ID MB: read-only
    if (g_ramcart && (m & ~3u) == (0x057EFFFEu & ~3u)) {   // STN-47's set-up (a word 1 at 0x257EFFFE): accepted, kept
        for (int i = 0; i < size; i++)
            if ((m + i) >= 0x057EFFFE && (m + i) <= 0x057EFFFF) g_cart_setup[(m + i) & 1] = (u8)(v >> (8 * (size - 1 - i)));
        return;
    }
    // (CR1 item 6e) the mirror is the address mask: a register whose MB is memory keeps its value at one place, the cache-through
    // view (ua = m | 0x20000000) when that is mapped, else m; io_read takes the same place. So a write through 0x05..., 0x25...
    // or another mirror of the same register lands once and every view reads it back; nothing is copied
    if (mem_mapped(ua) || mem_mapped(m)) {
        u32 p = mem_mapped(ua) ? ua : m;
        if (u32 later = m < 0x05F01000 && m >= 0x05F00000 ? cram_dma_later(m, size) : 0) {   // (R8) the DMA's word lands after
            u32 old = size == 1 ? rd8(p) : size == 2 ? rd16(p) : rd32(p), keep = 0;
            for (int i = 0; i < size; i++) if (later >> i & 1) keep |= 0xFFu << (8 * (size - 1 - i));
            if (g_cdma_log < 0) g_cdma_log = getenv("SF3PC_CRAM_DMA_LOG") ? 1 : 0;
            if (g_cdma_log)
                printf("sf3pc: colour RAM write %08X = %0*X kept back by the DMA of %08X+%u (%llu cycles on), frame %u\n", a, 2 * size, v,
                       g_cdma_dst, g_cdma_n, (unsigned long long)(sched_now() - g_cdma_t0), g_frames);
            v = (v & ~keep) | (old & keep);
        }
        if (size == 1) wr8(p, (u8)v); else if (size == 2) wr16(p, (u16)v); else wr32(p, v);
        if (m >= 0x05D00000 && m < 0x05D00018) {      // VDP1's registers: its frame-buffer changes, the window's latch
            u32 o = m & 0x1E;
            for (u32 k = 0; k < (size == 4 ? 2u : 1u); k++) {
                vdp1fb_reg_write(o + 2 * k, rd16(0x25D00000 + o + 2 * k));
                if (g_fe_vdp1_write) g_fe_vdp1_write(o + 2 * k, rd16(0x25D00000 + o + 2 * k));
            }
        }
        return;
    }
    if (m >= 0x02000000 && m < 0x05000000) return;    // no cartridge
    low_note(a, m, size, true);                       // TEST HOOK (--low-log)
    if (sound_slot_before_setup(a, m, true)) return;   // (r2pc O3: the held soft reset's channel stops)
    if (!g_unknown_logged[a >> 20]++) unmapped_log("write", a);
}

// (--pc-vacated-watch, test only: the game's C reaches work RAM-H here while the watch marks it; vacated.cpp notes the access for the
// game function the host return address lies in and makes it, with no register path's time)
u32 vw_c_access(u32 a, int size, bool wr, u32 v, const void *ra);
#define VW_C(size, wr, v) if (__builtin_expect(g_vw_on, 0) && vw_mb(a)) return vw_c_access(a, size, wr, v, __builtin_return_address(0))
extern "C" u8 pc_io_rd8(u32 a) { VW_C(1, false, 0); return (u8)io_read(a, 1); }
extern "C" u16 pc_io_rd16(u32 a) { VW_C(2, false, 0); return (u16)io_read(a, 2); }
extern "C" u32 pc_io_rd32(u32 a) { VW_C(4, false, 0); return io_read(a, 4); }
extern "C" void pc_io_wr8(u32 a, u8 v) { if (__builtin_expect(g_vw_on, 0) && vw_mb(a)) { vw_c_access(a, 1, true, v, __builtin_return_address(0)); return; } io_write(a, v, 1); }
extern "C" void pc_io_wr16(u32 a, u16 v) { if (__builtin_expect(g_vw_on, 0) && vw_mb(a)) { vw_c_access(a, 2, true, v, __builtin_return_address(0)); return; } io_write(a, v, 2); }
extern "C" void pc_io_wr32(u32 a, u32 v) { if (__builtin_expect(g_vw_on, 0) && vw_mb(a)) { vw_c_access(a, 4, true, v, __builtin_return_address(0)); return; } io_write(a, v, 4); }
#undef VW_C

void io_init(void)
{
    g_onchip[0].reset(0);
    wr32(0x25FE00A0, 0xBFFF);                         // SCU: every interrupt masked
    g_ist = 0;
    smpc_reg(0x63, 0);
    smpc_reg(0x61, 0x80);
    scu_dsp_reset();
}

// --cart-check (test only; L3 ramcart, 30 Nov 2026): the RAM cartridge and the PC extension region as the game's accessors
// (bus_*: memory directly, a register MB through io.cpp) see them, with the cartridge on (default) or off (--ram-cart 0).
// Prints one line per failure and "cart-check: N checks, F failures"; returns the failure count.
int io_cart_check(void)
{
    int n = 0, f = 0;
#define CK(c) do { n++; if (!(c)) { f++; printf("cart-check FAIL line %d: %s\n", __LINE__, #c); } } while (0)
    printf("cart-check: RAM cartridge %s\n", g_ramcart ? "on" : "off");
    if (g_ramcart) {
        bus_wr16(0x257EFFFE, 1);                            // STN-47's set-up: a word 1, ASR0, AREF
        bus_wr32(0x25FE00B0, 0x23301FF0);
        bus_wr32(0x25FE00B8, 0x13);
        bus_wr32(0x22410000, 0x13572468);
        CK(bus_rd32(0x02410000) == 0x13572468 && bus_rd32(0x22410000) == 0x13572468);   // one RAM at both addresses
        bus_wr8(0x02410004, 0xA5);
        CK(bus_rd8(0x22410004) == 0xA5);
        bus_wr32(0x227FFFFC, 0xDEADBEEFu);                                              // the cartridge's last word
        CK(bus_rd32(0x027FFFFC) == 0xDEADBEEFu);
        CK(bus_rd8(0x24FFFFFF) == 0x5C && bus_rd8(0x04FFFFFF) == 0x5C);                 // the ID byte
        CK(bus_rd16(0x24FFFFFE) == 0x005C && bus_rd32(0x24FFFFFC) == 0x5C);
        CK(bus_rd8(0x24FFFFFE) == 0 && bus_rd8(0x24F00000) == 0);                       // the rest of that MB
        bus_wr8(0x24FFFFFF, 0x11);
        CK(bus_rd8(0x24FFFFFF) == 0x5C);                                                // read-only
        CK(bus_rd16(0x257EFFFE) == 1);                                                  // the set-up word is kept
        CK(bus_rd32(0x25FE00B0) == 0x23301FF0 && bus_rd32(0x25FE00B8) == 0x13);         // ASR0 / AREF: plain SCU words
        CK(bus_rd32(0x22800000) == 0 && bus_rd32(0x24EFFFFC) == 0 && bus_rd32(0x22000000) == 0);   // the region, zeroed
        bus_wr32(0x23000010, 0xC0FFEE00u);
        CK(bus_rd32(0x03000010) == 0xC0FFEE00u);
        bus_wr32(0x24EFFFFC, 0x600DF00Du);
        CK(bus_rd32(0x04EFFFFC) == 0x600DF00Du);
        bus_wr32(0x22FFFFFC, 7); bus_wr32(0x23000000, 8);                               // the platform / game border
        CK(bus_rd32(0x22FFFFFC) == 7 && bus_rd32(0x23000000) == 8);
        // the SCU's DMA, level 0 direct, work RAM-H -> the cartridge, started through the register path
        wr32(0x25FE0000, 0x06002000); wr32(0x25FE0004, 0x22420000); wr32(0x25FE0008, 16); wr32(0x25FE000C, 0x102);
        wr32(0x25FE0014, 7);
        for (int i = 0; i < 4; i++) wr32(0x06002000 + 4 * i, 0x1000 + i);
        bus_wr32(0x25FE0010, 0x101);
        CK(rd32(0x22420000) == 0x1000 && rd32(0x0242000C) == 0x1003);
        // and out of it: the cartridge -> work RAM-H
        wr32(0x25FE0000, 0x22420000); wr32(0x25FE0004, 0x06003000); wr32(0x25FE0008, 16); wr32(0x25FE000C, 0x102);
        bus_wr32(0x25FE0010, 0x101);
        CK(rd32(0x06003000) == 0x1000 && rd32(0x0600300C) == 0x1003);
    } else {
        CK(bus_rd8(0x22410000) == 0xFF && bus_rd8(0x02410000) == 0xFF && bus_rd32(0x22410000) == 0xFFFFFFFFu);
        CK(bus_rd8(0x24FFFFFF) == 0xFF && bus_rd8(0x04FFFFFF) == 0xFF);
        CK(bus_rd32(0x22800000) == 0xFFFFFFFFu);
        bus_wr32(0x22410000, 1);                                                        // dropped
        CK(bus_rd32(0x22410000) == 0xFFFFFFFFu);
    }
#undef CK
    printf("cart-check: %d checks, %d failures\n", n, f);
    return f;
}

// (PC saves, snapshot.cpp) the cache's data array, the cartridge's set-up word, the SCU's interrupt status, the slave's
// power, an INTBACK waiting for its continue, the clock's start (the registers' values are in their memory)
void io_snap(SnapIO &io)
{
    io.arr(g_cache_data); io.arr(g_cart_setup); io.v(g_ist); io.v(g_slave_on); io.v(g_smpc_periph_pending);
    io.v(g_rtc_start);
    io.v(g_cdma_dst); io.v(g_cdma_n); io.v(g_cdma_t0);   // (R8) a DMA into colour RAM still landing
}
// the clock's reading now (seconds since 1970 by its calendar), and the start that makes it read t now: a load in play
// keeps the run's own clock (the dates of the game's saves after it stay real), a test the save's
s64 io_rtc_seconds(void) { return g_rtc_start < 0 ? -1 : g_rtc_start + (s64)(sched_now() / 26846600u); }
void io_rtc_keep(s64 t) { if (t >= 0) g_rtc_start = t - (s64)(sched_now() / 26846600u); }
