// The clock, the status register and interrupts (PC P0).
//
// The game's C runs on the main thread. Time is counted, not measured: every ORIG() function's entry (pc_enter) and
// every memory and register access adds cycles, and the display's lines, blanks and the SCU's timers follow from that count, as
// on the Saturn they follow the CPU's progress. An interrupt is delivered at the next function entry, register access
// or status-register write once the masks allow it (the SCU's mask, then the CPU's level), as a nested call of the
// handler the vector table holds: so a loop waiting for an interrupt's work (SGL's frame synch polls its countdown and
// calls a function each pass) ends, and the run is deterministic.
//
// pc_enter also keeps the call trace (compared with the emulator's: pc/tools/boot_trace.py) and stops the run at a
// chosen function's n-th entry with work RAM dumped (pc/tools/ramcmp.py).
#include "sat.h"
#include "frontend.h"
#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <cstring>

u32 g_sr = 0xF0;
u32 g_frames = 0;
static u32 g_gbr = 0x060FFC00;
static u64 g_cyc = 0;
static u32 g_line = 0;
static const u32 CYC_LINE = 1707;            // 26.8466 MHz (320 pixels wide, NTSC) / 15.734 kHz
static const u32 LINES = 263, VBLANK_LINE = 224;
static const u32 COST_CALL = 24, COST_IO = 8;

static FILE *g_trace;
static u32 g_ring[64];
static u32 g_ring_n;
static u32 g_stop_addr, g_stop_nth, g_stop_seen;
static char g_dump[512];
static u32 g_max_frames;
static std::chrono::steady_clock::time_point g_t0;          // the run's wall-clock start (the end report's seconds)
static const char *g_vdp2_dir;
static int g_irq_depth;
void (*g_fe_vblank_in)(u32 frame);            // the front end's hooks (frontend.h): null when headless
void (*g_fe_finish)(const char *why);
extern u32 g_seed_addr;                       // harness.cpp: --rng-seed's function (0: none)
void harness_seed_entry(void);
extern u32 g_seed2_addr;                      // harness.cpp: --rng-seed-at's function (0: none)
void harness_seed2_entry(void);
// TEST HOOK (tests/pc_funcdiff): with g_test_frozen the clock moves no lines and delivers no interrupts (functions run
// as sh2emu.py runs them: no time, no interrupts); g_test_enter sees every C function's entry (its address) and every
// loop back edge (0)
bool g_test_frozen;
void (*g_test_enter)(u32 addr);

extern "C" u32 pc_gbr_get(void) { return g_gbr; }
extern "C" void pc_gbr_set(u32 gbr) { g_gbr = gbr; }
extern "C" u32 pc_sr_get(void) { return g_sr; }
extern "C" void pc_sr_set(u32 sr)
{
    u32 old = g_sr;
    g_sr = sr & 0x3F3;
    if ((g_sr & 0xF0) < (old & 0xF0)) { sched_cycles(0); irq_check(); }
}

u64 sched_now(void) { return g_cyc; }
double sched_frame_seconds(void) { return (double)LINES * CYC_LINE / 26846600.0; }
u32 sched_line(void) { return g_line; }
bool sched_vblank(void) { return g_line >= VBLANK_LINE; }

void trace_open(const char *path)
{
    g_trace = fopen(path, "wb");
    if (!g_trace) fatal("cannot write %s", path);
}

void trace_last(int n)
{
    fprintf(stderr, "last calls (oldest first):");
    for (int i = n; i > 0; i--)
        if (g_ring_n >= (u32)i) fprintf(stderr, " %08X", g_ring[(g_ring_n - i) & 63]);
    fprintf(stderr, "\n  at frame %u, line %u, SR %03X, SCU IST %04X IMS %04X\n", g_frames, g_line, g_sr, scu_ist(),
            scu_ims());
}

void stop_at(u32 addr, u32 nth, const char *prefix)
{
    g_stop_addr = addr; g_stop_nth = nth;
    snprintf(g_dump, sizeof g_dump, "%s", prefix);
}

void sched_frames(u32 n, const char *vdp2_dir) { g_max_frames = n; g_vdp2_dir = vdp2_dir; }
void sched_quit_at(u32 frame) { g_max_frames = frame; }
u32 sched_ring(int back) { return g_ring_n > (u32)back ? g_ring[(g_ring_n - 1 - back) & 63] : 0; }   // io.cpp --low-log      // harness.cpp --control: the run ends at this frame

void dump_ram(const char *prefix)
{
    char p[600];
    snprintf(p, sizeof p, "%s.l.bin", prefix);
    FILE *f = fopen(p, "wb");
    if (!f) fatal("cannot write %s", p);
    fwrite(sat_ptr(0x00200000), 1, 0x100000, f); fclose(f);
    snprintf(p, sizeof p, "%s.h.bin", prefix);
    f = fopen(p, "wb");
    if (!f) fatal("cannot write %s", p);
    fwrite(sat_ptr(0x06000000), 1, 0x100000, f); fclose(f);
}

void slave_report(void);                                      // slave.cpp
void kept_report(FILE *f);                                    // kept.cpp
void harness_frame(u32 frame);                                // harness.cpp
void sound_line(u32 cycles);                                  // runtime/audio/sound.cpp
void sound_report(void);
void cd_tick(u32 cycles);                                     // cdblock.cpp
void cd_frame(void);
void cd_report(void);
void disc_report(void);                                       // cdfile.cpp
void harness_close(void);

// what the run's parts did (at the end, and with a fatal stop)
void run_report(void)
{
    void residency_report(FILE *f);                           // dispatch.cpp
    void io_low_report(void);                                 // io.cpp (--low-log)
    fflush(stderr);
    io_low_report();
    residency_report(stdout);
    sound_report();
    cd_report();
    disc_report();
    slave_report();
    kept_report(stdout);
}

static void finish(const char *why)
{
    harness_close();
    run_report();
    printf("sf3pc: %s (frame %u, line %u, %llu cycles; %.2f s)\n", why, g_frames, g_line, (unsigned long long)g_cyc,
           std::chrono::duration<double>(std::chrono::steady_clock::now() - g_t0).count());
    if (g_trace) fclose(g_trace);
    fflush(stdout);
    if (g_fe_finish) g_fe_finish(why);                        // a window: it ends the process from its own thread
    exit(0);
}
void sched_finish(const char *why) { finish(why); }           // --macro's "end" (macro.cpp)

void io_scu_dma_event(int factor);                            // io.cpp: DMA started by a display event
void io_frame_end(void);                                      // io.cpp: VDP1's end of drawing at the frame change
void code_written_all(void);                                  // slave.cpp

static void line_start(void)
{
    u32 t0c = rd32(0x25FE0090) & 0x3FF, t1md = rd32(0x25FE0098);
    if (g_line == 0) {                                        // V-blank out: the display starts
        // (the emulator has no V-blank-out pending when the boot first unmasks, at its first frame synch, though the
        // boot ran masked for 16 frames: something clears or holds it there that isn't known yet. Latching it only
        // with the display on matched that point but then stopped every frame synch: P0 section of PC_NATIVE.md)
        irq_scu(1);
        io_scu_dma_event(1);
    }
    if (g_line == VBLANK_LINE) {                              // V-blank in
        g_frames++;
        static u32 calls_then, still;
        extern u32 g_io_last_read;
        if (g_ring_n == calls_then && ++still >= 120)             // two seconds without a call: a poll that never ends
            fatal("no function entered for 120 frames (the last register read 0x%08X)", g_io_last_read);
        if (g_ring_n != calls_then) still = 0;
        calls_then = g_ring_n;
        irq_scu(0);
        code_written_all();                                   // the slave's decoded code: anything the game's C wrote
        io_scu_dma_event(0);
        io_frame_end();
        cd_frame();                                           // the CD block's periodic status report
        harness_frame(g_frames);
        if (g_vdp2_dir) vdp2_dump(g_vdp2_dir, g_frames);
        pad_latch(g_frames);                                  // the pad the next frame's INTBACK answers report
        audio_frame(g_frames);                                // the sound's one call per frame (runtime/audio)
        if (g_fe_vblank_in) g_fe_vblank_in(g_frames);         // the window: the frame's snapshot, pacing
        if (g_max_frames && g_frames >= g_max_frames) finish("frames done");
    }
    sound_line(CYC_LINE);                                     // the sound: the line's samples, the driver's work
    cd_tick(CYC_LINE);                                        // the CD drive reads on
    irq_scu(2);                                               // H-blank in (the SCU mask holds it back)
    if ((t1md & 1) && g_line == t0c) irq_scu(3);              // timer 0: the line counter matches
    if ((t1md & 1) && !(t1md & 0x100)) irq_scu(4);            // timer 1: every line
}

extern "C" u32 pc_cyc_pending;
u32 pc_cyc_pending;                           // cycles of memory accesses not yet on the clock (the IR helpers count)

void sched_cycles(u32 n)
{
    n += pc_cyc_pending;
    pc_cyc_pending = 0;
    g_cyc += n;
    if (g_test_frozen) return;                                // TEST HOOK
    onchip_frc_tick(n);
    u32 line = (u32)((g_cyc / CYC_LINE) % LINES);
    while (g_line != line) {
        g_line = (g_line + 1) % LINES;
        line_start();
    }
}

// ---- interrupts ----
// SCU status bit -> vector 0x40 + bit, level
static const u8 SCU_LEVEL[16] = {15, 14, 13, 12, 11, 10, 9, 8, 8, 6, 6, 5, 3, 2, 0, 0};
static u32 g_onchip_pending;            // vector << 8 | level of one pending on-chip interrupt (the DMA controller)
void irq_onchip(int vector, int level) { g_onchip_pending = (u32)vector << 8 | (u32)level; }

void deliver(int vector, int level);    // bios.cpp: through the vector table

extern bool g_in_slave;                                       // slave.cpp

void irq_check(void)
{
    if (g_in_slave) return;                                   // the master's interrupts wait for the slave's run's end
    if (g_test_frozen) return;                                // TEST HOOK
    for (;;) {
        u32 mask = (g_sr >> 4) & 15;
        u32 pend = scu_ist() & ~scu_ims() & 0x3FFF;
        int best = -1, lvl = -1;
        for (int b = 0; b < 14; b++)
            if (pend >> b & 1 && SCU_LEVEL[b] > mask && SCU_LEVEL[b] > lvl) { best = b; lvl = SCU_LEVEL[b]; }
        int ol = g_onchip_pending ? (int)(g_onchip_pending & 15) : -1;
        if (ol > (int)mask && ol > lvl) {
            int v = (int)(g_onchip_pending >> 8);
            g_onchip_pending = 0;
            deliver(v, ol);
            continue;
        }
        if (best < 0) return;
        scu_ist_clear(1u << best);                            // acknowledged by the vector fetch
        deliver(0x40 + best, lvl);
    }
}

// the handler as the CPU runs it: the level raised to the interrupt's, then restored
void irq_call(void (*h)(void), int level)
{
    u32 sr = g_sr;
    g_sr = (g_sr & ~0xF0u) | (u32)level << 4;
    g_irq_depth++;
    h();
    g_irq_depth--;
    g_sr = sr;
}

extern "C" void pc_enter(u32 addr)
{
    if (addr == g_seed_addr) harness_seed_entry();
    if (addr == g_seed2_addr) harness_seed2_entry();
    if (g_test_enter) g_test_enter(addr);                     // TEST HOOK
    if (addr == g_stop_addr && ++g_stop_seen == g_stop_nth) {
        dump_ram(g_dump);
        if (g_trace) fwrite(&addr, 4, 1, g_trace);
        char why[96];
        snprintf(why, sizeof why, "stopped at entry %u of 0x%08X, RAM dumped", g_stop_nth, addr);
        finish(why);
    }
    g_ring[g_ring_n++ & 63] = addr;
    if (g_trace) fwrite(&addr, 4, 1, g_trace);
    sched_cycles(COST_CALL);
    irq_check();
}

void io_cycles(void) { if (!g_in_slave) sched_cycles(COST_IO); }   // (the slave's accesses take no master time)

void sched_init(void) { g_cyc = 0; g_line = 0; g_t0 = std::chrono::steady_clock::now(); }

// a loop's back edge in the game's C (pc/tools/ir_be.py): the memory accesses' cycles onto the clock, interrupts
extern "C" void pc_tick(void)
{
    if (g_test_enter) g_test_enter(0);                        // TEST HOOK
    sched_cycles(4);
    irq_check();
}
