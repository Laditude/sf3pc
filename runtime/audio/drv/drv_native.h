// SF3PC: the 68000 sound driver's C (SF3Sync decomp/drv68k) run natively (P3, docs/ARCHITECTURE.md "Audio").
//
// The driver's C is compiled by runtime/audio/drv/build_drv.py through the game C's pipeline (m3/tools/ir_m3.py) over
// the 68000's own address space: every pointer of the driver is a 24-bit 68000 address, every load and store goes
// big-endian through drv_memmap (this file's runtime: sound RAM at 0x000000 is the Saturn's sound RAM buffer, the
// chip's registers at 0x100000 go to a Chip, the driver's C data and its escaping stack slots have regions of their
// own). The 68000's interrupts are calls made by the platform between main-loop passes (pass(), interrupt()); the
// timers that raise them are the SCSP model's (runtime/audio/sound.cpp) or the tick bench's (tools/drv).
#pragma once
#include <cstdint>
#include <cstddef>
#include "units.h"                       // PcDispEnt (p0/src)

extern "C" {
// what build_drv.py's registry (drv_reg.cpp) lists: the driver's files and its names
struct DrvFile {
    const char *name;
    const PcDispEnt *disp; const int *disp_n;     // the functions the file defines for the others, by driver address
    const PcDispEnt *pcfn; const int *pcfn_n;     // its static functions whose address the C takes
    const unsigned char *data; const unsigned *data_n; const unsigned *data_at;   // its C-defined data, and where
};
struct DrvName { const char *name; uint32_t a; };  // every function and variable the files share, with its address
extern const DrvFile drv_files[];
extern const int drv_files_n;
// what build the driver is (generated): 0 the original's (recognised by its version string, its tables at the original's
// addresses), 1 an image's (the SF3Sync builder's build of the C with its FIX_SND switches: sound RAM [lo, hi) from
// SOUND.ENV has this CRC, the 'SEGA' tag at tag)
struct DrvProfile { unsigned image, lo, hi, crc, tag; };
extern const DrvProfile drv_profile;
extern const DrvName drv_names[];
extern const int drv_names_n;
}

namespace drv {

typedef uint8_t u8;
typedef uint16_t u16;
typedef uint32_t u32;
typedef uint64_t u64;

// the driver's address space (build_drv.py has the same numbers)
const u32 CHIP = 0x100000;               // the chip's registers (0x100000-0x100FFF)
const u32 DATA_BASE = 0x200000;          // the driver's C-defined data (1 MB)
const u32 STACK_BASE = 0x300000, STACK_TOP = 0x310000;   // its stack slots that escape
const u32 FN_BASE = 0x400000;            // its functions by address; FN_BASE + 0 is drv_start (start.S)
const u32 PCFN_BASE = 0x500000;

// the chip as the driver sees it: offsets 0x000-0xFFF; the 68000 makes a long access two word accesses, high first
struct Chip {
    virtual ~Chip() {}
    virtual u8 rd8(u32 off) = 0;
    virtual u16 rd16(u32 off) = 0;
    virtual u32 rd32(u32 off) { return (u32)rd16(off) << 16 | rd16(off + 2); }
    virtual void wr8(u32 off, u8 v) = 0;
    virtual void wr16(u32 off, u16 v) = 0;
    virtual void wr32(u32 off, u32 v) { wr16(off, (u16)(v >> 16)); wr16(off + 2, (u16)v); }
};

void init(u8 *sound_ram, Chip *chip);    // the address space over sound RAM's host buffer (1 MB), and the chip
// the driver sound RAM holds is the one the C is (2.2.0: its reset vector 0x1000, 'Ver-2.2.0' at 0x1020, 'SEGA' at
// 0x6252); why not, in `why`
bool image_ok(char *why, size_t n);
// the 68000's reset (top.c drv_reset up to its main loop: the chip's and the work area's set-up, the 'SEGA' check,
// chip byte 0x400 = 2, the start-up decisions, interrupts on), the C's data fresh
void reset();
// the driver resumed in a state the original left (the tick bench from a game's sound RAM): the C's data fresh, its
// MIDI-log switch from whether the original nopped its call at 0x29DC, interrupts on
void resume();
void pass();                             // one pass of the main loop (top.c main_loop_pass)
int sr_mask();                           // the interrupt mask (SR bits 8-10)
// an autovectored interrupt at `level` (the chip's timer B: level 2), through the C's own vector table, with the
// mask raised to the level meanwhile; ignored when the mask holds it back
void interrupt(int level);
u32 addr(const char *name);              // a driver function's or variable's address (0: no such name)
u8 *ptr(u32 a);                          // a driver address's byte in this process (sound RAM, data, stack)
struct Stats { u64 passes, interrupts, calls, chip_reads, chip_writes; };
const Stats &stats();

// A second driver (runtime/audio/sound.cpp's music copy for fast forward): the code is shared, the state is its own.
// The state is where its sound RAM (1 MB), data region (1 MB) and stack region (64 KB) are, the chip it drives, its
// status register, its escaping stack pointer and its counts. state_get reads the active one's; state_set makes
// another active (nothing is copied: the caller owns the buffers)
struct State { u8 *ram, *data, *stack; Chip *chip; u16 sr; u32 ssp; Stats stats; };
void state_get(State &s);
void state_set(const State &s);
const u32 DATA_SIZE = 0x100000, STACK_SIZE = STACK_TOP - STACK_BASE;

}  // namespace drv
