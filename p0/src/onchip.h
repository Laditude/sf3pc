// The SH-2's on-chip units (SH7604), one set per CPU (P1): the free-running timer, the division unit, the DMA
// controller, the interrupt controller's priority and vector registers, the cache control register. The master's set
// serves the game's C (io.cpp sends 0xFFFFFE00-0xFFFFFFFF here); the slave's serves the SH-2 interpreter running SGL's
// slave code (slave.cpp). Values are kept in the Saturn's byte order, as the CPU reads them; writes act at once (a
// division, a DMA transfer), as P0's io.cpp did for the master.
//
// From the SH7604 hardware manual (the register map and each unit's rules). The division unit's overflow results and
// the DMA controller's "done at once" follow SF3Sync's tools/sh2emu.py, the model the decomp's tests trust. Nothing is
// taken from an emulator.
#pragma once
#include "sat.h"

struct OnChip {
    u8 r[0x200];                 // 0xFFFFFE00-0xFFFFFFFF
    u16 ocra, ocrb;              // the FRT's output compare registers (one address, chosen by TOCR's OCRS)
    u32 frc_cyc;                 // CPU cycles not yet counted into the FRC
    u8 frc_temp;                 // the FRC's and ICR's low-byte buffer (TEMP)
    int cpu;                     // 0 master, 1 slave
    u64 dma_units;               // units moved by the DMA controller (reports)

    void reset(int which);
    u32 rd(u32 o, int size);     // o = address - 0xFFFFFE00
    void wr(u32 o, u32 v, int size);
    void tick(u32 cycles);       // the FRC from the CPU's clock (phi / 8, 32, 128)
    void capture(void);          // the FTI input (the other CPU's MINIT/SINIT write): FRC into ICR, ICF set
    bool icf(void) const { return r[0x11] & 0x80; }

    u32 g32(u32 o) const { return (u32)r[o] << 24 | (u32)r[o + 1] << 16 | (u32)r[o + 2] << 8 | r[o + 3]; }
    void p32(u32 o, u32 v) { r[o] = (u8)(v >> 24); r[o + 1] = (u8)(v >> 16); r[o + 2] = (u8)(v >> 8); r[o + 3] = (u8)v; }

private:
    void divide(bool wide);
    void dmac(int ch);
    void frt_flag(u8 bit);
};

extern OnChip g_onchip[2];       // [0] the master's, [1] the slave's

// an on-chip interrupt request (the DMA controller's end, the FRT): delivered to that CPU (sched.cpp for the master,
// slave.cpp for the slave)
void onchip_irq(int cpu, int vector, int level);
