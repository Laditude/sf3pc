// SF3PC: the SCU DSP (the Saturn's System Control Unit's fixed-point DSP), an interpreter of its programs.
//
// What it models: the 256-word program RAM and the four 64-word data RAMs with their counters CT0-CT3; the
// operation instructions (the ALU with its flags, the multiplier, the X, Y and D1 buses with their conflict rules),
// the load-immediate instructions (conditional too), the D0-bus DMA to and from the Saturn's buses (CPU bus/work
// RAM-H, A-bus, B-bus; the program RAM as a target), jumps with their delay slot, the loop instructions (BTM, LPS),
// END and ENDI with the end interrupt, and the control port the SH-2 uses (0x25FE0080-0x25FE008F).
//
// Sources: Sega's SCU user's manual, chapter 4 (read as a lead only) for the instruction set and the port; every
// behaviour the manual leaves open or that differs from it was measured against the reference emulator (Beetle
// Saturn, as a black box: its save states edited so that only the DSP runs, tests/README.md). README.md lists the
// measured rules and every difference from the manual. Names are ours.
//
// Memory: the DSP reaches the Saturn's memory only through a Bus (the platform's accessors on Saturn addresses,
// scu_dsp_platform.cpp), never through a host pointer.
//
// Time: one instruction is one DSP cycle (the DSP runs at half the SH-2's clock). A DMA moves its data at once and
// keeps the T0 flag set for its measured duration (count x 1 cycle on the CPU bus and the B-bus, count x 20 on the
// A-bus). run(n) is n cycles of time; the platform either clocks the DSP with its scheduler or runs a program to its
// end at once (scu_dsp_platform.cpp).
#pragma once
#include <cstdint>

namespace scudsp {

typedef uint8_t u8;
typedef uint16_t u16;
typedef uint32_t u32;
typedef uint64_t u64;
typedef int32_t s32;
typedef int64_t s64;

// The D0 bus as the SCU sees it. Addresses are the SCU's 27-bit bus addresses ((RA0 or WA0) << 2, masked with
// 0x07FFFFFF): 0x06000000- work RAM-H (CPU bus), 0x02000000-0x058FFFFF the A-bus, 0x05A00000-0x05FBFFFF the B-bus.
// The DSP never asks for an address outside those (the DMA does nothing there, as measured).
struct Bus {
    virtual ~Bus() {}
    virtual u32 rd32(u32 a) = 0;              // a 32-bit read (a is a multiple of 4)
    virtual void wr32(u32 a, u32 v) = 0;      // a 32-bit write (a is a multiple of 4)
    virtual void wr16(u32 a, u16 v) = 0;      // a 16-bit write (B-bus halves, the A-bus quirk; a is even)
};

enum BusKind { BUS_NONE = 0, BUS_CPU, BUS_A, BUS_B };
BusKind bus_kind(u32 a);                      // which bus a 27-bit address is on (BUS_NONE: the DMA skips it)

static const u64 M48 = 0xFFFFFFFFFFFFull;

class Dsp {
public:
    explicit Dsp(Bus *bus = nullptr) : bus(bus) { reset(); }
    void reset();                             // everything 0, stopped (the game clears the DSP itself at start)

    // ---- the SH-2's control port: 0x25FE0080 (PPAF), 0x84 (PPD), 0x88 (PDA), 0x8C (PDD) ----
    void write_ppaf(u32 v);                   // LE (bit 15) loads the PC when stopped; EX (16) starts or stops;
                                              // ES (17) steps when stopped; EP (25) pauses, PR (26) resumes
    u32 read_ppaf();                          // PC, EX, E, V, C, Z, S, T0; reading clears E and V
    u32 peek_ppaf() const;                    // the same value without clearing anything (tools)
    void write_ppd(u32 v);                    // program RAM at PC, PC + 1
    void write_pda(u32 v);                    // the data RAM address (bits 7-6 the RAM, 5-0 the word)
    void write_pdd(u32 v);                    // data RAM at the address, address + 1
    u32 read_pdd();

    // ---- time ----
    // n cycles pass: instructions run while the DSP executes (and is not paused); the clock (and so T0) moves on
    // either way. Returns the instructions executed.
    u32 run(u32 n);
    // runs until the DSP stops (END or ENDI) or max cycles have run; returns the cycles run
    u32 run_to_end(u32 max = 0x1000000);
    bool executing() const { return ex; }
    bool t0() const { return cycle < t0_until; }

    // the end interrupt: called when ENDI executes (the platform raises the SCU's DSP-end interrupt, bit 5)
    void (*on_end_irq)(void *ctx) = nullptr;
    void *irq_ctx = nullptr;
    Bus *bus;

    // ---- the state (public: the tests and tools set and compare it) ----
    u32 prog[256];
    u32 data[4][64];
    u8 pc;                                    // the next fetch address (the port's program RAM address)
    u32 next;                                 // the fetched instruction, executed next (the delay slot after a jump)
    bool looped;                              // `next` is repeated under LPS
    u8 ct[4];                                 // CT0-CT3, 6 bits
    u32 rx, ry;
    u64 a, p;                                 // ACH:ACL and PH:PL, 48 bits
    u32 ra0, wa0;                             // the DMA's addresses in longwords
    u16 lop;                                  // 12 bits
    u8 top;
    bool fz, fs, fc, fv, fe;                  // Z, S, C, V (sticky until the port is read), E (ENDI)
    bool ex, paused;
    bool repeating;                           // the word running is an LPS repeat that is not its last pass
    u8 ra;                                    // the data RAM address port
    u64 cycle;                                // cycles executed
    u64 t0_until;                             // T0 is set while cycle < t0_until
    // a DMA into program RAM is held here until the next MVI to PC or END commits it (README "program RAM DMA")
    u32 prg_buf[256];
    u32 prg_count;
    bool prg_pending;

    // statistics for tools
    u64 instructions;                         // executed
    u32 dma_count;                            // DMA instructions executed

    void step();                              // one instruction (public for tools; run() is the normal way)

private:
    void exec(u32 w);
    void op(u32 w);
    void mvi(u32 w);
    void dma(u32 w);
    void end(bool irq);
    void prg_commit();
    bool cond(u32 c) const;
    void raise_end();
};

}  // namespace scudsp
