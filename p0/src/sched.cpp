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
#include "snapshot.h"
#include "frontend.h"
#include <algorithm>
#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <string>
#include <unordered_map>
#include <vector>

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
static u32 g_stall_calls, g_stall_still;     // the stall check at each V-blank-in: the ring's count then, frames since it moved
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

// ---- the play-time CPU budget (--cpu-budget N, sf3pc.ini [run] cpu_budget; PC_NATIVE.md 17) ----
// Everything that comes through sched_cycles is the master's counted work: the C's function entries, memory and
// register accesses and loop back edges, the runtime helpers' cycles, kept SH-2 code's instructions (kept.cpp). With a
// budget of N that work goes onto the clock at 1/N (the remainder carried, so nothing is lost to rounding). The clock's
// own units stay the Saturn's: a line is 1,707 cycles, so the display's lines and blanks, the SCU's timers, the
// free-running timer, the sound (sound_line, per line) and the CD drive (cd_tick, per line) keep real time; the slave,
// DMA and the SCU DSP take no master time at any budget. 1: the Saturn's budget (tests, the nightly, parity runs).
static u32 g_budget = 1, g_budget_rem;
void sched_budget_set(u32 n) { g_budget = n ? n : 1; g_budget_rem = 0; }
u32 sched_budget(void) { return g_budget; }

// TEST HOOK (--profile FILE[@ADDR:MASK], test only; PC_NATIVE.md 17): the master's counted work in Saturn cycles
// (before the budget) by the function entered last, a flat profile (a caller's own work after a callee returned counts
// to that callee), while the byte at ADDR has a bit of MASK set (always without @); FILE at the end of the run.
static FILE *g_prof_f;
static bool g_prof_on;
static u32 g_prof_addr, g_prof_mask;
static std::unordered_map<u32, std::pair<u64, u64>> g_prof;    // address -> cycles, entries
static bool prof_active(void) { return !g_prof_addr || (rd8(g_prof_addr) & g_prof_mask); }
void sched_profile(const char *spec)
{
    std::string s = spec;
    size_t at = s.rfind('@');
    if (at != std::string::npos) {
        char *e;
        g_prof_addr = strtoul(s.c_str() + at + 1, &e, 16);
        g_prof_mask = *e == ':' ? strtoul(e + 1, 0, 16) : 0xFF;
        s.resize(at);
    }
    g_prof_f = fopen(s.c_str(), "w");
    if (!g_prof_f) fatal("cannot write %s", s.c_str());
    g_prof_on = true;
}
static void prof_write(void)
{
    if (!g_prof_f) return;
    std::vector<std::pair<u32, std::pair<u64, u64>>> v(g_prof.begin(), g_prof.end());
    std::sort(v.begin(), v.end(), [](const auto &a, const auto &b) { return a.second.first > b.second.first; });
    u64 all = 0;
    for (auto &e : v) all += e.second.first;
    fprintf(g_prof_f, "# cycles (Saturn's, before the budget), entries, address; %llu cycles in all\n",
            (unsigned long long)all);
    for (auto &e : v)
        fprintf(g_prof_f, "%llu %llu %08X\n", (unsigned long long)e.second.first, (unsigned long long)e.second.second,
                e.first);
    fclose(g_prof_f);
    g_prof_f = nullptr;
}

// TEST HOOK (--fn-log FILE --fn ADDR[,ADDR...], test only; PC_NATIVE.md 17): a line "frame line address" at each entry
// of the listed functions (32 at most)
static FILE *g_fn_f;
static u32 g_fn[32], g_fn_n;
void sched_fn_log(const char *path)
{
    g_fn_f = fopen(path, "w");
    if (!g_fn_f) fatal("cannot write %s", path);
}
void sched_fn_list(const char *list)
{
    for (const char *p = list; *p && g_fn_n < 32;) {
        char *e;
        u32 a = strtoul(p, &e, 16);
        if (e == p) break;
        g_fn[g_fn_n++] = a;
        p = *e == ',' ? e + 1 : e;
    }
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
void quick_turns_report(void);                                // quickturns.cpp
void backdrop_pal_report(void);                               // bdpal.cpp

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
    quick_turns_report();
    backdrop_pal_report();
    void restart_report(void);                                // main.cpp: the soft resets
    restart_report();
    void vw_report(void);                                     // vacated.cpp (--pc-vacated-watch)
    vw_report();
}

static void finish(const char *why)
{
    harness_close();
    prof_write();
    if (g_fn_f) { fclose(g_fn_f); g_fn_f = nullptr; }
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
extern bool g_sglcap_on;                                      // TEST HOOK (sglcap.cpp, --sgl-capture)
void sglcap_vblank_in(u32 frame);
extern bool g_sgltap_on;                                      // the SGL tap (sgltap.cpp)
void sgltap_vblank_in(u32 frame);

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
        u32 &calls_then = g_stall_calls, &still = g_stall_still;
        extern u32 g_io_last_read;
        if (g_ring_n == calls_then && ++still >= 120)             // two seconds without a call: a poll that never ends
            fatal("no function entered for 120 frames (the last register read 0x%08X)", g_io_last_read);
        if (g_ring_n != calls_then) still = 0;
        calls_then = g_ring_n;
        irq_scu(0);
        code_written_all();                                   // the slave's decoded code: anything the game's C wrote
        io_scu_dma_event(0);
        io_frame_end();
        if (g_sglcap_on) sglcap_vblank_in(g_frames);         // TEST HOOK: where VDP1 starts drawing, the list traced
        if (g_sgltap_on) sgltap_vblank_in(g_frames);         // the SGL tap: gate E0 (--sgl-check), its bookkeeping
        { extern bool g_texrep_on; void texrep_vblank_in(u32); if (g_texrep_on) texrep_vblank_in(g_frames); }   // --tex-report (texrep.cpp)
        cd_frame();                                           // the CD block's periodic status report
        { void trv_frame(void); trv_frame(); }                 // the active scenario's translation values (transl_values.cpp)
        harness_frame(g_frames);
        { void snap_frame(u32); snap_frame(g_frames); }         // (PC saves, snapshot.cpp) its test's frames
        if (g_vdp2_dir) vdp2_dump(g_vdp2_dir, g_frames);
        { void gamecopy_frame(u32); gamecopy_frame(g_frames); }   // (SL6) the restart that loads a game save: its buttons, its time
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

static void clock_add(u32 n);

extern bool g_slv_nat;                        // sglnative.cpp: the slave's C runs: its counted work is the slave's own
extern u64 g_slv_nat_cyc;

void sched_cycles(u32 n)
{
    n += pc_cyc_pending;
    pc_cyc_pending = 0;
    if (g_slv_nat) { g_slv_nat_cyc += n; return; }
    if (g_prof_on && prof_active()) g_prof[g_ring[(g_ring_n - 1) & 63]].first += n;   // TEST HOOK
    if (g_budget > 1) {
        n += g_budget_rem;
        g_budget_rem = n % g_budget;
        n /= g_budget;
    }
    clock_add(n);
}

// With a budget over 1, SGL's frame wait goes to the next line's start at each pass: 1ST's sgl_frame_synch
// (0x0600E722) calls the callback at GBR+972 until the V-blank-out handler takes the frame countdown (GBR+19) below 0,
// and that callback is SGL's empty function (0x0600443C) unless a game sets its own. At 1/N a pass costs a few counted
// cycles, so the wait spun N times as many passes for the same displayed time (16: 27 ms of host time a V-blank in S3's
// first battle, slower than the display; PC_NATIVE.md 17). The interrupts the wait waits for are raised at line starts
// and delivered at the next entry, so the wait ends at the same line as without the skip (at most one pass's cycles
// sooner). Two entries of the empty function in a row (no other entry between) are the loop; any other caller loses at
// most a line. Budget 1 never skips: the Saturn's count, as the tests and the nightly compare it.
// (P6: the entry probes name functions by their ORIG() address in a program built for an image too, m3/build.py
// --image, where the image lays 1ST out afresh: the address holds there)
static const u32 SGL_EMPTY_FN = 0x0600443C;
static void idle_skip(void)
{
    sched_cycles(0);                                          // what the pass counted, then the rest of the line
    if (u32 r = (u32)(g_cyc % CYC_LINE)) clock_add(CYC_LINE - r);
}

static void clock_add(u32 n)
{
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

// the game's soft reset (main.cpp's game_restart): the handlers it left never return; 1ST's entry sets the level
void sched_restart(void) { g_irq_depth = 0; }
// an interrupt's handler is running (bios.cpp sys_reset: the frame interrupt's reset, not GFS's at the boot)
bool sched_in_irq(void) { return g_irq_depth > 0; }

extern "C" void pc_enter(u32 addr)
{
    if (g_slv_nat) { pc_cyc_pending += COST_CALL; return; }   // (the slave's C: counted to the slave, no trace or hooks)
    if (g_snap_req) snap_point();                             // (PC saves: the window's or the test's request, snapshot.cpp)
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
    if (g_fn_n)                                               // TEST HOOK (--fn-log)
        for (u32 i = 0; i < g_fn_n; i++)
            if (g_fn[i] == addr) { if (g_fn_f) fprintf(g_fn_f, "%u %u %08X\n", g_frames, g_line, addr); break; }
    if (g_prof_on && prof_active()) g_prof[addr].second++;    // TEST HOOK (--profile)
    if (g_budget > 1 && addr == SGL_EMPTY_FN && g_ring[(g_ring_n - 2) & 63] == SGL_EMPTY_FN) idle_skip();
    sched_cycles(COST_CALL);
    irq_check();
}

void io_cycles(void) { if (!g_in_slave) sched_cycles(COST_IO); }   // (the slave's accesses take no master time)

void sched_init(void) { g_cyc = 0; g_line = 0; g_t0 = std::chrono::steady_clock::now(); }

// a loop's back edge in the game's C (pc/tools/ir_be.py): the memory accesses' cycles onto the clock, interrupts
extern "C" void pc_tick(void)
{
    if (g_slv_nat) { pc_cyc_pending += 4; return; }
    if (g_snap_req) snap_point();                             // (PC saves, snapshot.cpp)
    if (g_test_enter) g_test_enter(0);                        // TEST HOOK
    sched_cycles(4);
    irq_check();
}

// (PC saves, snapshot.cpp) the clock, the master's status register and GBR, the call ring (idle_skip, the stall check),
// the interrupts' state, the counted work not yet on the clock and the budget's remainder
void sched_snap(SnapIO &io)
{
    io.v(g_sr); io.v(g_frames); io.v(g_gbr); io.v(g_cyc); io.v(g_line);
    io.arr(g_ring); io.v(g_ring_n); io.v(g_stall_calls); io.v(g_stall_still);
    io.v(g_irq_depth); io.v(g_onchip_pending); io.v(pc_cyc_pending); io.v(g_budget_rem);
}
