// SF3PC: the SCU DSP's hook into the platform layer (scu_dsp_platform.cpp). These are the only functions the
// platform calls; README.md "Hooking it into the platform" shows the call sites (p0/src/io.cpp's SCU register
// handlers, and sched.cpp's clock for the clocked mode).
#pragma once
#include <cstdint>

namespace scudsp { class Dsp; }

// ===== PLATFORM HOOK: the SCU DSP =====
// The SCU registers 0x25FE0080-0x25FE008F (off = the register's offset in the SCU, 0x80/0x84/0x88/0x8C; 32-bit
// values). A read of 0x84 or 0x88 (write-only ports) returns 0.
uint32_t scu_dsp_read(uint32_t off);
void scu_dsp_write(uint32_t off, uint32_t v);
// Time: in the clocked mode the platform calls this as SH-2 cycles pass (the DSP runs at half the SH-2's clock);
// in the immediate mode (the default) it only lets a finished DMA's T0 run out.
void scu_dsp_clock(uint32_t sh2_cycles);
// 0 (default): a program runs to its end at the start write and its end interrupt is raised at once;
// 1: clocked by scu_dsp_clock (the end interrupt when the ENDI is reached in time).
void scu_dsp_set_clocked(int on);
void scu_dsp_reset(void);
uint32_t scu_dsp_runs(void);            // programs started so far (SF3PC_DSP_LOG=FILE logs each)
scudsp::Dsp &scu_dsp_state(void);       // the DSP itself (tools, snapshots)
