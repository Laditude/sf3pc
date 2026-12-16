// The slave SH-2 (P1; inventory §8): SGL's slave code runs from the player's own 1ST.BIN (and whatever the game puts in
// the slave's mailbox) in the SH-2 interpreter (runtime/sh2), synchronously, when the master signals it.
//
// On the Saturn the slave starts when the SMPC switches it on (SSHON): the BIOS sends it to the address in 0x06000250,
// which SGL points at 0x0600FFC0 (sgl_slave_start). That code sets its status register, IPRA/IPRB 0, the FRT's
// interrupt enable (TIER 1: none), the cache (0x06016F42), its stack, then polls its FRT's input-capture flag (FTCSR
// bit 7). A master write to MINIT (0x21000000) pulses the slave's FTI pin: the FRT copies its counter into ICR and sets
// the flag. The slave clears it and runs the function in the mailbox (0x06010010) once; SGL's is the command
// dispatcher 0x060157E4, which never returns: it runs the command stream from GBR+68 up to the master's write pointer
// (GBR+72), then polls the same flag in its own idle loop (0x06015828) and starts over at each signal.
//
// On PC the slave is infinitely fast: a MINIT write runs it at once on the game thread until it polls its flag again
// with nothing pending (a poll of FTCSR that reads the flag clear halts it: the idle loops at 0x0600FFDC and
// 0x06015828 both start with that read). The master's clock doesn't move meanwhile. The slave's start is taken at the
// first signal after SSHON (its start code only sets its own registers before it waits, so the order is the Saturn's).
// Its on-chip units are its own (onchip.h: division unit, DMA controller, FRT); everything else is the platform's bus.
#include "sat.h"
#include "snapshot.h"
#include "onchip.h"
#include "sh2.h"
#include "sgltap.h"
#include <x86intrin.h>
#include <cstdio>
#include <cstdlib>
#include <cstring>

bool g_in_slave;                                 // the slave is running (io.cpp: its accesses don't move the master's clock)
extern bool g_sglcap_on, g_sglcap_trace;         // TEST HOOK (sglcap.cpp, --sgl-capture)
void sglcap_signal(void);
sh2::TraceFn sglcap_trace_fn(void);
extern bool g_slave_on;                          // io.cpp: SSHON / SSHOFF
// the native slave (SG5, sglnative.cpp): 0 the interpreter only, 1 the C did the work, 2 the check's shadow run is done
void sglnat_started(void);
int sglnat_begin(bool sgltap_on_signal);
void sglnat_end(u64 steps, u64 ticks);

// (--pc-vacated-watch, vacated.cpp, test only: while it is on, the memory accesses are noted as the slave interpreter's; an
// instruction fetch is not an access it notes)
u32 vw_sh2_ld(int cpu, u32 a, int size);
void vw_sh2_st(int cpu, u32 a, u32 v, int size);
u16 bus_fetch16(u32 a);                          // io.cpp

namespace {

struct SlaveBus : sh2::Bus {
    sh2::Cpu *cpu = nullptr;
    u8 cache_data[0x1000];                       // the cache's data array (0xC0000000): per CPU
    bool idle = false;                           // the last FTCSR poll found nothing pending

    u32 ld(u32 a, int size)
    {
        if (a >= 0xFFFFFE00) {
            u32 v = g_onchip[1].rd(a - 0xFFFFFE00, size);
            if (a == 0xFFFFFE11 && size == 1 && !(v & 0x80)) { idle = true; cpu->halt(); }   // waiting for a signal
            return v;
        }
        if ((a >> 28) == 0xC) {
            u32 o = a & 0xFFF, v = 0;
            for (int i = 0; i < size; i++) v = v << 8 | cache_data[(o + i) & 0xFFF];
            return v;
        }
        if (__builtin_expect(g_vw_on, 0)) return vw_sh2_ld(2, a, size);
        return size == 1 ? bus_rd8(a) : size == 2 ? bus_rd16(a) : bus_rd32(a);
    }
    void st(u32 a, u32 v, int size)
    {
        if (a >= 0xFFFFFE00) { g_onchip[1].wr(a - 0xFFFFFE00, v, size); return; }
        if ((a >> 28) == 0xC) {
            u32 o = a & 0xFFF;
            for (int i = 0; i < size; i++) cache_data[(o + i) & 0xFFF] = (u8)(v >> (8 * (size - 1 - i)));
            return;
        }
        if ((a & 0x1FFFFFFF) >= 0x01000000 && (a & 0x1FFFFFFF) < 0x02000000) {
            if ((a & 0x1FFFFFFF) >= 0x01800000) g_onchip[0].capture();   // SINIT: the master's FTI
            return;                                                      // (MINIT from the slave itself: nothing)
        }
        if (__builtin_expect(g_vw_on, 0)) { vw_sh2_st(2, a, v, size); return; }
        if (size == 1) bus_wr8(a, (u8)v); else if (size == 2) bus_wr16(a, (u16)v); else bus_wr32(a, v);
    }
    u32 ld8(u32 a) override { return ld(a, 1); }
    u32 ld16(u32 a) override { return ld(a, 2); }
    u32 ld32(u32 a) override { return ld(a, 4); }
    void st8(u32 a, u32 v) override { st(a, v, 1); }
    void st16(u32 a, u32 v) override { st(a, v, 2); }
    void st32(u32 a, u32 v) override { st(a, v, 4); }
    u32 fetch16(u32 a) override { return bus_fetch16(a); }
};

sh2::Memory *g_mem;
SlaveBus g_bus;
sh2::Cpu *g_cpu;
bool g_started, g_start_pending;
u32 g_irq_pending;                               // vector << 8 | level of an on-chip interrupt for the slave
u64 g_runs, g_steps;
const u64 BUDGET = 400000000ull;                 // a slave run that doesn't come back to its poll in this many
                                                 // instructions is a hang

void report_stop(sh2::Stop s)
{
    static const char *WHY[] = {"running", "returned", "ran past its budget", "slept", "an illegal opcode", "halted"};
    fatal("the slave CPU stopped (%s) at 0x%08X, PR 0x%08X, R15 0x%08X, after %llu instructions this run",
          WHY[s], g_cpu->pc, g_cpu->pr, g_cpu->r[15], (unsigned long long)g_steps);
}

// runs the slave until it polls its signal flag with nothing pending
void run(void)
{
    if (g_irq_pending) {
        if (g_cpu->interrupt((int)(g_irq_pending & 15), g_irq_pending >> 8)) g_irq_pending = 0;
    }
    g_in_slave = true;
    g_bus.idle = false;
    u64 before = g_cpu->steps;
    sh2::Stop s = g_sglcap_trace ? g_cpu->run_traced(BUDGET, sglcap_trace_fn(), nullptr) : g_cpu->run(BUDGET);   // TEST HOOK
    g_in_slave = false;
    u64 n = g_cpu->steps - before;
    g_steps = n;
    g_onchip[1].tick((u32)(n > 0xFFFFFFFFull ? 0xFFFFFFFFu : n));
    g_runs++;
    static int log = getenv("SF3PC_SLAVE") ? atoi(getenv("SF3PC_SLAVE")) : 0;
    if (log && (int)g_runs <= log)
        printf("sf3pc: slave run %llu (frame %u): %llu instructions, PC 0x%08X, read 0x%08X write 0x%08X, +168 %02X\n",
               (unsigned long long)g_runs, g_frames, (unsigned long long)n, g_cpu->pc, rd32(0x060FFC44),
               rd32(0x060FFC48), rd8(0x060FFCA8));
    if (s != sh2::HALTED || !g_bus.idle) report_stop(s);
}

bool start(void)
{
    u32 at = rd32(0x06000250);
    if (!mem_mapped(at) || (at & 1)) return false;
    g_cpu->reset();
    g_cpu->pc = at;
    g_cpu->r[15] = 0x06002000;                   // the BIOS's slave stack (the start code sets its own at once)
    g_cpu->vbr = 0x06000400;                     // the BIOS's slave vector table
    g_onchip[1].reset(1);
    g_onchip[1].r[0x1E0] = 0x80;                 // BCR1: the slave's MASTER/SLAVE bit
    g_irq_pending = 0;
    g_started = true;
    g_start_pending = false;
    run();                                       // its start code, up to its first poll
    return true;
}

} // namespace

sh2::Memory &sh2_memory(void) { return *g_mem; }

void slave_init(void)
{
    g_mem = new sh2::Memory();
    g_mem->set_memmap(pc_memmap);
    g_cpu = new sh2::Cpu(*g_mem, g_bus, 1);
    g_bus.cpu = g_cpu;
    g_onchip[1].reset(1);
}

// SMPC SSHON / SSHOFF
void sglbuf_apply(void);                         // sglbuf.cpp: --sgl-limits 1 moves SGL's buffers (before the slave's start and the screen's set-up)
void slave_power(bool on)
{
    if (on) sglbuf_apply();
    g_slave_on = on;
    g_started = false;
    g_start_pending = on;
}

// (16 Dec 2026, W0 A) SGL's fit of far points (1ST 0x06015C8C, and the original's copy for its other register pair at 0x06015BC0)
// takes its limit, 0x200, from one literal at 0x06015EB4: ten mov.l loads read it, all of them the fit's. A point beyond the limit
// is pulled back along its ray, which at 21:9 bent S1 battle 2's deck floor at the lower left. The game C's fit (decomp
// 1st_sgl7.c, the native slave) uses WIDE_FIT_LIM, 0x200 + pad x 16 / 5 (widescreen.h: 681 at 16:9, 896 at 21:9, the pad read as
// at most 120). Before each signal the literal gets the same value, so the disc's slave in the interpreter and the C fit alike at
// every shape and sgl_native keeps its meaning. At 4:3 it is 0x200, the disc's own word (a PC save made at a wider shape is put
// back). The interpreter reads the literal at each load (runtime/sh2 movl_pc), so no decoded code goes stale. Only S3's 1ST (also
// the PD's) is written: the fit's first words, the copy's load and the literal's old value are checked first.
extern "C" u32 sf3_pc_wide_pad;                  // game_abi.cpp
static void fit_limit(void)
{
    const u32 FIT_AT = 0x06015C8C, COPY_AT = 0x06015BC0, LIT_AT = 0x06015EB4, MOST = 0x200 + 120 * 16 / 5;
    u32 pad = sf3_pc_wide_pad > 120 ? 120 : sf3_pc_wide_pad;
    u32 want = 0x200 + pad * 16 / 5, cur = rd32(LIT_AT);
    if (cur == want) return;
    if (rd32(FIT_AT) != 0xD089E100 || rd32(COPY_AT) >> 16 != 0xD0BC || cur < 0x200 || cur > MOST) return;   // (another 1ST)
    wr32(LIT_AT, want);
}

// the master wrote MINIT
void slave_signal(void)
{
    if (!g_slave_on) return;
    bool fresh = !g_started;
    if (fresh && !start()) return;
    fit_limit();                                     // (W0 A) the fit's limit for the screen's shape (the interpreter and the C alike)
    if (fresh) sglnat_started();                     // (sglnative.cpp: the next signal is the first after a start)
    int nat = sglnat_begin(g_sgltap_on);             // --sgl-native 1: the slave's C runs the signal's work; 2: --sgl-native-check
    if (nat == 1) return;
    g_onchip[1].capture();
    if (g_sglcap_on) sglcap_signal();               // TEST HOOK (--sgl-capture): the stream before the slave runs
    if (g_sgltap_on) sgltap_signal();               // the SGL tap (sgltap.cpp): its watches on the dispatcher
    u64 t0 = nat ? __rdtsc() : 0;
    run();
    if (nat) sglnat_end(g_steps, __rdtsc() - t0);
}

u32 slave_sp(void) { return g_cpu ? g_cpu->r[15] : 0; }
u32 slave_cur_pc(void) { return g_cpu ? g_cpu->pc : 0; }        // (--pc-vacated-watch, vacated.cpp)

void onchip_irq_slave(int vector, int level) { g_irq_pending = (u32)vector << 8 | (u32)level; }

// something other than the slave's own stores changed memory (a file load, a DMA): its decoded code there is stale
void code_written(u32 a, u32 n)
{
    if (g_mem && n) g_mem->invalidate(a, n);
}

void code_written_all(void)
{
    if (g_mem) g_mem->invalidate_all();
}

void slave_report(void)
{
    if (g_cpu)
        printf("sf3pc: slave CPU: %llu runs, %llu instructions, PC 0x%08X\n", (unsigned long long)g_runs,
               (unsigned long long)g_cpu->steps, g_cpu->pc);
}

// (PC saves, snapshot.cpp) the slave's registers and run state, its cache's data array, its start and interrupt
void slave_snap(SnapIO &io)
{
    g_cpu->snap(io);
    io.arr(g_bus.cache_data);
    io.v(g_started); io.v(g_start_pending); io.v(g_irq_pending);
}
