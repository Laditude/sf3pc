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
#include "scu_dsp_platform.h"
#include "scu_dsp.h"
#include "sat.h"                                    // p0/src: bus_rd32/bus_wr32/bus_wr16, irq_scu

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

struct Init {
    Init() { g_dsp.on_end_irq = end_irq; }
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
        if (!g_clocked && !was && g_dsp.executing()) {                   // the immediate mode: to the end, and
            g_dsp.run_to_end();                                          // the last DMA's T0 run out too
            if (g_dsp.t0()) g_dsp.run((u32)(g_dsp.t0_until - g_dsp.cycle));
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

scudsp::Dsp &scu_dsp_state(void) { return g_dsp; }
