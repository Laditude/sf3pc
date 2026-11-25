// Microbenchmark: instructions per second on a few loops, memory in a table (the platform's fast path) as in use.
//   sh2_bench [seconds-per-loop]
#include "../sh2.h"
#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <vector>

using namespace sh2;

struct NoBus : Bus {
    u32 ld8(u32) override { return 0; }
    u32 ld16(u32) override { return 0; }
    u32 ld32(u32) override { return 0; }
    void st8(u32, u32) override {}
    void st16(u32, u32) override {}
    void st32(u32, u32) override {}
};

struct Bench {
    std::vector<u8> hi = std::vector<u8>(0x100000);
    uintptr_t table[4096];
    Memory mem;
    NoBus bus;
    Bench() {
        for (auto &e : table) e = 1;
        table[0x060] = (uintptr_t)hi.data() - 0x06000000u;
        mem.set_memmap(table);
    }
    void code(u32 a, std::initializer_list<u16> ops) {
        for (u16 o : ops) { hi[a & 0xFFFFF] = (u8)(o >> 8); hi[(a + 1) & 0xFFFFF] = (u8)o; a += 2; }
    }
};

static double run_for(const char *name, Bench &b, u32 entry, void (*setup)(Cpu &), double secs) {
    Cpu c(b.mem, b.bus, 0);
    u64 total = 0;
    double t = 0;
    auto t0 = std::chrono::steady_clock::now();
    while (t < secs) {
        setup(c);
        c.r[15] = 0x060FF000;
        c.call(entry, nullptr, 0);
        total = c.steps;
        t = std::chrono::duration<double>(std::chrono::steady_clock::now() - t0).count();
    }
    double mips = total / t / 1e6;
    printf("  %-34s %8.1f M instructions/s  (%llu in %.2f s)\n", name, mips, (unsigned long long)total, t);
    return mips;
}

int main(int argc, char **argv) {
    double secs = argc > 1 ? atof(argv[1]) : 1.0;
    Bench b;
    printf("SH-2 interpreter, %d-bit build\n", (int)sizeof(void *) * 8);
    // ALU: add, xor, shll, cmp/hi, dt, bf/s with add #1 in the slot (r0 = 100000 iterations per call)
    const u32 ALU = 0x06010000;
    b.code(ALU, {0x321C, 0x232A, 0x4300, 0x3316, 0x4010, 0x8FF9, 0x7401, 0x000B, 0x0009});
    run_for("ALU loop (7 instructions)", b, ALU, [](Cpu &c) { c.r[0] = 100000; c.r[1] = 3; }, secs);
    // memory: copy 16 KB a long at a time (mov.l @r1+ ; mov.l @r3 ; add #4 ; dt ; bf), 8 times per call
    const u32 MEM = 0x06020000;
    b.code(MEM, {0x6153, 0x6363, 0x6073,                       // O: mov r5,r1 ; mov r6,r3 ; mov r7,r0
                 0x6216, 0x2322, 0x7304, 0x4010, 0x8BFA,       // L: mov.l @r1+,r2 ; mov.l r2,@r3 ; add #4,r3 ; dt r0 ; bf L
                 0x4810, 0x8BF5, 0x000B, 0x0009});             // dt r8 ; bf O ; rts ; nop
    run_for("memory copy loop (5 per long)", b, MEM, [](Cpu &c) {
        c.r[5] = 0x06040000; c.r[6] = 0x06080000; c.r[7] = 4096; c.r[8] = 8; }, secs);
    // calls: bsr to a 3-instruction leaf, loop (branch-heavy, page-local)
    const u32 CALL = 0x06030000;
    b.code(CALL, {0x4F22,                                       // sts.l pr,@-r15
                  0xB005, 0x0009, 0x4010, 0x8BFB,               // L: bsr leaf ; nop ; dt r0 ; bf L
                  0x4F26, 0x000B, 0x0009,                       // lds.l @r15+,pr ; rts ; nop
                  0x7101, 0x000B, 0x0009});                     // leaf: add #1,r1 ; rts ; nop
    run_for("call loop (bsr/rts, 7 per iteration)", b, CALL, [](Cpu &c) { c.r[0] = 100000; }, secs);
    return 0;
}
