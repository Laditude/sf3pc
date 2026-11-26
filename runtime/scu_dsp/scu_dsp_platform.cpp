// SF3PC: the SCU DSP in the platform layer. The interpreter (scu_dsp.cpp) knows nothing of the platform; this file
// gives it the platform's bus (Saturn addresses through p0/src/sat.h's accessors, never host pointers) and its end
// interrupt (the SCU's interrupt status bit 5, vector 0x45), and is what the platform's SCU register handlers call.
//
// ===== PLATFORM HOOK =====  (README.md "Hooking it into the platform")
//   p0/src/io.cpp scu_rd():  case 0x80: case 0x84: case 0x88: case 0x8C: return scu_dsp_read(o);
//   p0/src/io.cpp scu_wr():  case 0x80: case 0x84: case 0x88: case 0x8C: scu_dsp_write(o, v); break;
//                            (replacing io.cpp's stub: its g_dsp_* arrays and the "ran" end flag)
//   io_init():               scu_dsp_reset();
//   clocked mode only:       scu_dsp_set_clocked(1) once, and scu_dsp_clock(n) wherever sched.cpp lets n SH-2
//                            cycles pass (sched_cycles).
// (Done 26 Nov 2026: p0/src/io.cpp routes the port here, immediate mode; p0/src/scu_dsp_unit.cpp compiles these files.)
//
// SF3PC_DSP_LOG=FILE (or "-" for stdout): a line per program run (the frame, the start address, the word at program
// address 0 after it, which names the program, its cycles, instructions and DMAs) and a summary at exit.
#include "scu_dsp_platform.h"
#include "scu_dsp.h"
#include "sat.h"                                    // p0/src: bus_rd32/bus_wr32/bus_wr16, irq_scu, g_frames
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <map>

void code_written(u32 a, u32 n);                    // p0/src/slave.cpp: the SH-2 interpreter's decoded code is stale there

namespace {

struct PlatformBus : scudsp::Bus {
    static u32 fold(u32 a)                          // work RAM-H's mirrors (the platform maps its first MB only)
    {
        return a >= 0x06000000 ? 0x06000000 | (a & 0xFFFFF) : a;
    }
    u32 rd32(u32 a) override { return bus_rd32(fold(a)); }
    void wr32(u32 a, u32 v) override
    {
        a = fold(a);
        bus_wr32(a, v);
        if (a >= 0x06000000) code_written(a, 4);
    }
    void wr16(u32 a, u16 v) override
    {
        a = fold(a);
        bus_wr16(a, v);
        if (a >= 0x06000000) code_written(a, 2);
    }
};

PlatformBus g_bus;
scudsp::Dsp g_dsp(&g_bus);
bool g_clocked;
u32 g_half;                                         // an odd SH-2 cycle carried to the next call

void end_irq(void *) { irq_scu(5); }                // the SCU's DSP-end interrupt (status bit 5, vector 0x45)

// the run log
FILE *g_log;
u32 g_starts, g_run_frame, g_run_pc, g_run_dmas;
u64 g_run_cycle0, g_run_instr0, g_total_cycles;
bool g_running_logged;
std::map<u32, std::pair<u32, u64>> g_by_prog;       // the word at program address 0 -> (runs, cycles)

void log_summary()
{
    if (!g_log) return;
    fprintf(g_log, "scu_dsp: %u program runs, %llu DSP cycles\n", g_starts, (unsigned long long)g_total_cycles);
    for (auto &kv : g_by_prog)
        fprintf(g_log, "scu_dsp:   program word0 %08X: %u runs, %llu cycles\n", kv.first, kv.second.first,
                (unsigned long long)kv.second.second);
    fflush(g_log);
}

void log_start()
{
    g_starts++;
    g_run_frame = g_frames;
    g_run_pc = (u32)(u8)(g_dsp.pc - 1);
    g_run_cycle0 = g_dsp.cycle;
    g_run_instr0 = g_dsp.instructions;
    g_run_dmas = g_dsp.dma_count;
    g_running_logged = true;
}

void log_end()
{
    if (!g_running_logged) return;
    g_running_logged = false;
    u64 cyc = g_dsp.cycle - g_run_cycle0;
    g_total_cycles += cyc;
    auto &e = g_by_prog[g_dsp.prog[0]];
    e.first++;
    e.second += cyc;
    if (g_log)
        fprintf(g_log, "dsp run %u: frame %u start %02X word0 %08X cycles %llu instructions %llu dmas %u e %d\n",
                g_starts, g_run_frame, g_run_pc, g_dsp.prog[0], (unsigned long long)cyc,
                (unsigned long long)(g_dsp.instructions - g_run_instr0), g_dsp.dma_count - g_run_dmas, g_dsp.fe);
}

void end_irq_logged(void *ctx)
{
    end_irq(ctx);
    if (g_clocked) log_end();
}

struct Init {
    Init()
    {
        g_dsp.on_end_irq = end_irq_logged;
        const char *p = getenv("SF3PC_DSP_LOG");
        if (p && *p) {
            g_log = strcmp(p, "-") ? fopen(p, "w") : stdout;
            if (g_log) atexit(log_summary);
        }
    }
} g_init;

}  // namespace

u32 scu_dsp_read(u32 off)
{
    switch (off & 0xFC) {
    case 0x80: return g_dsp.read_ppaf();
    case 0x8C: return g_dsp.read_pdd();
    default: return 0;
    }
}

void scu_dsp_write(u32 off, u32 v)
{
    switch (off & 0xFC) {
    case 0x80: {
        bool was = g_dsp.executing();
        g_dsp.write_ppaf(v);
        if (!was && g_dsp.executing()) {
            log_start();
            if (!g_clocked) {                                            // the immediate mode: to the end, and
                g_dsp.run_to_end();                                      // the last DMA's T0 run out too
                log_end();
                if (g_dsp.t0()) g_dsp.run((u32)(g_dsp.t0_until - g_dsp.cycle));
            }
        }
        break;
    }
    case 0x84: g_dsp.write_ppd(v); break;
    case 0x88: g_dsp.write_pda(v); break;
    case 0x8C: g_dsp.write_pdd(v); break;
    }
}

void scu_dsp_clock(u32 sh2_cycles)
{
    u32 n = sh2_cycles + g_half;
    g_half = n & 1;
    g_dsp.run(n >> 1);
}

void scu_dsp_set_clocked(int on) { g_clocked = on != 0; }

void scu_dsp_reset(void)
{
    g_dsp.reset();
    g_half = 0;
}

uint32_t scu_dsp_runs(void) { return g_starts; }

scudsp::Dsp &scu_dsp_state(void) { return g_dsp; }
