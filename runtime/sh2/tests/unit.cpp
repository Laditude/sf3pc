// Unit tests for what sh2emu.py has no model of, so difftest.py can't check: two CPUs on one memory, HLE hooks per
// CPU, the code cache's invalidation (CPU stores, other CPU, platform writes, cache-through addresses), interrupts,
// the step budget around delay slots, call(), halt().
#include "../sh2.h"
#include <cstdio>
#include <cstring>
#include <vector>

using namespace sh2;

static int failures = 0, checks = 0;
#define CHECK(c) do { checks++; if (!(c)) { failures++; printf("FAIL %s:%d: %s\n", __FILE__, __LINE__, #c); } } while (0)

// a platform-like setup: WRAM-H and WRAM-L in a memory table (both cached and cache-through forms, as m3's memmap),
// registers on the Bus (recorded)
struct World : Bus {
    std::vector<u8> hi = std::vector<u8>(0x100000), lo = std::vector<u8>(0x100000);
    uintptr_t table[4096];
    std::vector<std::pair<u32, u32>> io_writes;
    Memory mem;
    World() {
        for (auto &e : table) e = 1;
        table[0x060] = (uintptr_t)hi.data() - 0x06000000u;
        table[0x002] = (uintptr_t)lo.data() - 0x00200000u;
        mem.set_memmap(table);
    }
    u8 *host(u32 a) { return a >> 20 == 0x060 ? &hi[a & 0xFFFFF] : &lo[a & 0xFFFFF]; }   // the platform's sat_ptr
    void w16(u32 a, u16 v) { u8 *p = host(a); p[0] = (u8)(v >> 8); p[1] = (u8)v; }
    void w32(u32 a, u32 v) { w16(a, (u16)(v >> 16)); w16(a + 2, (u16)v); }
    u32 r32(u32 a) { u8 *p = host(a); return (u32)p[0] << 24 | p[1] << 16 | p[2] << 8 | p[3]; }
    void code(u32 a, std::initializer_list<u16> ops) { for (u16 o : ops) { w16(a, o); a += 2; } }
    u32 ld8(u32) override { return 0; }
    u32 ld16(u32) override { return 0; }
    u32 ld32(u32) override { return 0; }
    void st8(u32 a, u32 v) override { io_writes.push_back({a, v}); }
    void st16(u32 a, u32 v) override { io_writes.push_back({a, v}); }
    void st32(u32 a, u32 v) override { io_writes.push_back({a, v}); }
};

// encodings used below
static u16 MOVI(int n, int imm) { return (u16)(0xE000 | n << 8 | (imm & 0xFF)); }
static u16 ADDI(int n, int imm) { return (u16)(0x7000 | n << 8 | (imm & 0xFF)); }
static u16 MOVL_S(int m, int n) { return (u16)(0x2002 | n << 8 | m << 4); }       // mov.l Rm,@Rn
static u16 MOVW_S(int m, int n) { return (u16)(0x2001 | n << 8 | m << 4); }       // mov.w Rm,@Rn
static u16 MOVL_PC(int n, int disp) { return (u16)(0xD000 | n << 8 | disp); }
static u16 BRA(int disp) { return (u16)(0xA000 | (disp & 0xFFF)); }
static u16 DT(int n) { return (u16)(0x4010 | n << 8); }
static u16 BF(int disp) { return (u16)(0x8B00 | (disp & 0xFF)); }
static const u16 RTS = 0x000B, RTE = 0x002B, NOP = 0x0009, SLEEP_OP = 0x001B;

static void hook_set_r0(Cpu &c, void *ctx) { c.r[0] = *(u32 *)ctx; }
static void hook_halt(Cpu &c, void *) { c.halt(); }
static void watch_count(Cpu &, void *ctx) { ++*(u32 *)ctx; }

int main() {
    // --- the decoder: as many legal opcodes as sh2emu.py's table (difftest.py checks each name)
    {
        int legal = 0;
        for (u32 op = 0; op < 65536; op++) legal += Cpu::kind_of((u16)op) != 0;
        printf("legal opcodes: %d\n", legal);
        CHECK(legal == 53752);                   // difftest.py checks each opcode's kind against sh2emu.py
        CHECK(!strcmp(Cpu::kind_name(Cpu::kind_of(0x001B)), "sleep"));
        CHECK(Cpu::kind_of(0x0000) == 0);
    }
    // --- a store into code drops the decoded instruction (the same CPU, the next instruction)
    {
        World w;
        Cpu c(w.mem, w, 0);
        const u32 A = 0x06010000;
        // r1 = A+8 ; r2 = 'mov #5,r0' ; mov.w r2,@r1 ; (A+6) nop ; (A+8) mov #1,r0 ; rts ; nop ; literals at A+16
        w.code(A, {MOVL_PC(1, 3), MOVL_PC(2, 4), MOVW_S(2, 1), NOP, MOVI(0, 1), RTS, NOP, NOP});
        w.w32(A + 16, A + 8);
        w.w32(A + 20, MOVI(0, 5));
        c.pc = A; c.pr = Cpu::MAGIC_RET;
        CHECK(c.run(100) == RETURNED);
        CHECK(c.r[0] == 5);
        // the same code again: the cached page now holds mov #5 (written), and runs unchanged
        w.code(A + 8, {MOVI(0, 7)});            // a platform write, not reported...
        c.pc = A + 8; c.pr = Cpu::MAGIC_RET;
        c.run(100);
        CHECK(c.r[0] == 5);                       // ...so the stale decode runs (documented)
        w.mem.invalidate(A + 8, 2);               // reported
        c.pc = A + 8; c.pr = Cpu::MAGIC_RET;
        c.run(100);
        CHECK(c.r[0] == 7);
        w.code(A + 8, {MOVI(0, 9)});
        w.mem.invalidate_all();
        c.pc = A + 8; c.pr = Cpu::MAGIC_RET;
        c.run(100);
        CHECK(c.r[0] == 9);
    }
    // --- two CPUs on one memory: the master rewrites code the slave has run; cache-through addresses alike
    {
        World w;
        Cpu master(w.mem, w, 0), slave(w.mem, w, 1);
        const u32 S = 0x06020000;
        w.code(S, {MOVI(0, 1), RTS, NOP});
        CHECK(slave.call(S, nullptr, 0) == 1);
        CHECK(slave.call(S | 0x20000000, nullptr, 0) == 1);      // run through the cache-through address
        const u32 M = 0x06030000;
        // master: r1 = S (cache-through form) ; r2 = 'mov #2,r0' ; mov.w r2,@r1 ; rts ; nop
        w.code(M, {MOVL_PC(1, 2), MOVL_PC(2, 3), MOVW_S(2, 1), RTS, NOP, NOP});
        w.w32(M + 12, S | 0x20000000);
        w.w32(M + 16, MOVI(0, 2));
        master.call(M, nullptr, 0);
        CHECK(slave.call(S, nullptr, 0) == 2);
        CHECK(slave.call(S | 0x20000000, nullptr, 0) == 2);
        CHECK(w.mem.pages_cached() >= 2);
    }
    // --- hooks: run instead of the code, return to PR, count no steps; per CPU; not in a delay slot
    {
        World w;
        Cpu master(w.mem, w, 0), slave(w.mem, w, 1);
        const u32 F = 0x06040000;
        w.code(F, {MOVI(0, 3), RTS, NOP});
        u32 v = 42;
        w.mem.set_hook(F, hook_set_r0, &v, 1);                   // master only
        master.steps = 0;
        CHECK(master.call(F, nullptr, 0) == 42);
        CHECK(master.steps == 0);
        CHECK(slave.call(F, nullptr, 0) == 3);
        CHECK(slave.steps == 3);
        w.mem.clear_hook(F);
        CHECK(master.call(F, nullptr, 0) == 3);
        // a hook on a delay slot's address: the slot's instruction runs, not the hook
        const u32 G = 0x06041000;
        w.code(G, {BRA(2), MOVI(0, 4), NOP, NOP, RTS, NOP});      // bra G+8 ; slot mov #4,r0 ; ... G+8: rts
        w.mem.set_hook(G + 2, hook_set_r0, &v);
        CHECK(master.call(G, nullptr, 0) == 4);
        // halt() from a hook stops the run
        w.mem.set_hook(F, hook_halt, nullptr);
        master.pc = F; master.pr = 0x06000000;
        CHECK(master.run(100) == HALTED);
    }
    // --- watches (observers): run before the instruction, which then runs with its step counted; once per
    //     execution, also across a budget stop at that instruction; not on a delay slot
    {
        World w;
        Cpu c(w.mem, w, 1);
        const u32 F = 0x06042000;
        w.code(F, {MOVI(0, 3), ADDI(0, 1), RTS, NOP});
        u32 seen = 0;
        w.mem.set_watch(F + 2, watch_count, &seen, 2);            // slave only
        c.steps = 0;
        CHECK(c.call(F, nullptr, 0) == 4);
        CHECK(seen == 1 && c.steps == 4);
        Cpu m(w.mem, w, 0);
        CHECK(m.call(F, nullptr, 0) == 4 && seen == 1);
        c.pc = F; c.pr = Cpu::MAGIC_RET;
        CHECK(c.run(1) == BUDGET);                              // stops before F + 2: the watch has not run
        CHECK(seen == 1);
        CHECK(c.run(10) == RETURNED && seen == 2 && c.r[0] == 4);
        const u32 G = 0x06043000;
        w.code(G, {BRA(2), MOVI(0, 4), NOP, NOP, RTS, NOP});
        w.mem.set_watch(G + 2, watch_count, &seen, 2);
        CHECK(c.call(G, nullptr, 0) == 4 && seen == 2);
        w.mem.clear_hook(F + 2);
        CHECK(c.call(F, nullptr, 0) == 4 && seen == 2);
    }
    // --- the budget never splits a delayed branch from its slot; resuming continues exactly
    {
        World w;
        Cpu c(w.mem, w, 0);
        const u32 L = 0x06050000;
        // r0 = 10 ; loop: dt r0 ; bf loop (non-delayed) ; then bra +0 with slot add #1,r1 ; rts ; nop
        w.code(L, {MOVI(0, 10), DT(0), BF(-3), BRA(0), ADDI(1, 1), RTS, NOP});
        c.pc = L; c.pr = Cpu::MAGIC_RET;
        u64 runs = 0;
        Stop s;
        do { s = c.run(1); runs++; } while (s == BUDGET && runs < 1000);
        CHECK(s == RETURNED);
        CHECK(c.r[1] == 1);
        CHECK(c.steps == 1 + 20 + 2 + 2);
        CHECK(runs == c.steps - 2);              // one run per instruction; bra and rts each with their slot
    }
    // --- interrupts: accepted above SR.I, SR and PC pushed, RTE returns; SLEEP resumes after it
    {
        World w;
        Cpu c(w.mem, w, 0);
        const u32 MAIN = 0x06060000, ISR = 0x06061000, VBR = 0x06062000;
        w.code(MAIN, {SLEEP_OP, MOVI(1, 7), RTS, NOP});
        w.code(ISR, {MOVI(2, 9), RTE, NOP});
        w.w32(VBR + 0x40 * 4, ISR);
        c.vbr = VBR;
        c.r[15] = 0x06070000;
        c.set_sr(0xF0);
        c.pc = MAIN; c.pr = Cpu::MAGIC_RET;
        CHECK(c.run(100) == SLEEP);
        CHECK(c.pc == MAIN + 2);
        CHECK(!c.interrupt(15, 0x40));           // masked at I = 15
        c.set_sr(0x30);                          // I = 3
        CHECK(!c.interrupt(3, 0x40));
        CHECK(c.interrupt(6, 0x40));
        CHECK(c.pc == ISR);
        CHECK((c.sr() >> 4 & 15) == 6);
        CHECK(c.r[15] == 0x06070000 - 8);
        CHECK(w.r32(0x06070000 - 8) == MAIN + 2);
        CHECK(w.r32(0x06070000 - 4) == 0x30);
        CHECK(c.run(100) == RETURNED);
        CHECK(c.r[2] == 9 && c.r[1] == 7);
        CHECK(c.sr() == 0x30);
        CHECK(c.r[15] == 0x06070000);
        CHECK(c.interrupt(16, 0x40));            // NMI even at I = 15
    }
    // --- call(): R0-R14, PR and SR restored, R15 the callee's plus the stack arguments; register writes go to the Bus
    {
        World w;
        Cpu c(w.mem, w, 0);
        const u32 F = 0x06080000;
        // r0 = r4 + r5 ; r3 = 0x25F80000 region... store r0 at @r6 (a register address: the Bus) ; rts ; nop
        w.code(F, {0x6043, 0x305C, MOVL_S(0, 6), RTS, NOP});     // mov r4,r0 ; add r5,r0 ; mov.l r0,@r6
        for (int i = 0; i < 16; i++) c.r[i] = 0x100 + i;
        c.r[15] = 0x06090000;
        c.pr = 0x1234; c.set_sr(0x1F1);
        u32 args[3] = {5, 6, 0x25F80000};
        u32 st[2] = {0xAA, 0xBB};
        CHECK(c.call(F, args, 3, nullptr, st, 2) == 11);
        CHECK(c.r[4] == 0x104 && c.r[0] == 0x100 && c.pr == 0x1234 && c.sr() == 0x1F1);
        CHECK(c.r[15] == 0x06090000);
        CHECK(w.r32(0x06090000 - 8) == 0xAA && w.r32(0x06090000 - 4) == 0xBB);
        CHECK(w.io_writes.size() == 1 && w.io_writes[0].first == 0x05F80000 && w.io_writes[0].second == 11);
    }
    // --- an access that runs past a table MB's end goes to the Bus (no read beyond the host buffer)
    {
        World w;
        Cpu c(w.mem, w, 0);
        c.st32(0x060FFFFE, 0x11223344);
        CHECK(w.io_writes.size() == 1 && w.io_writes[0].first == 0x060FFFFE);
        CHECK(c.ld32(0x060FFFFC) == w.r32(0x060FFFFC));
    }
    // --- writes to the cache's purge area and address array change nothing (the SH-2 changes only its cache); with
    // sh2emu.py's compatibility switch they fold onto memory; the data array (0xC0000000) goes to the Bus as it is
    {
        World w;
        Cpu c(w.mem, w, 0);
        for (u32 o = 0; o < 0x100000; o += 4) w.w32(0x06000000 + o, 0xA5A5A5A5u ^ o);
        w.w32(0x00200010, 0x12345678);
        const u32 P = 0x06010000;
        // SGL's purge loop (0x0600F0B4's shape): r4 = 0x46000000 + 0x1000 ; r5 = 16 lines ; mov #0,r0 ;
        // L: mov.l r0,@r4 ; add #16,r4 ; dt r5 ; bf L ; rts ; nop
        w.code(P, {MOVL_PC(4, 4), MOVI(5, 16), MOVI(0, 0), MOVL_S(0, 4), ADDI(4, 16), DT(5), BF(-5), RTS, NOP});
        w.w32(P + 20, 0x46001000);
        c.pc = P; c.pr = Cpu::MAGIC_RET;
        CHECK(c.run(1000) == RETURNED);
        CHECK(c.r[4] == 0x46001100);
        bool same = true;
        for (u32 o = 0x1000; o < 0x1100; o += 4) same = same && w.r32(0x06000000 + o) == (0xA5A5A5A5u ^ o);
        CHECK(same);
        c.st32(0x56001000, 1); c.st16(0x46002000, 2); c.st8(0x40200010, 3);       // purge, all of 0x40000000-0x5FFFFFFF
        c.st32(0x60200010, 4); c.st32(0x76003000, 5);                          // address array, 0x60000000-0x7FFFFFFF
        CHECK(w.r32(0x06001000) == (0xA5A5A5A5u ^ 0x1000) && w.r32(0x06003000) == (0xA5A5A5A5u ^ 0x3000));
        CHECK(w.r32(0x06002000) == (0xA5A5A5A5u ^ 0x2000) && w.r32(0x00200010) == 0x12345678);
        CHECK(w.io_writes.empty());
        c.st32(0xC0000010, 6);                                                  // data array: the Bus's (per CPU)
        CHECK(w.io_writes.size() == 1 && w.io_writes[0].first == 0xC0000010);
        w.mem.set_sh2emu_cache_writes(true);
        c.st32(0x46001000, 7); c.st32(0x60200010, 8);
        CHECK(w.r32(0x06001000) == 7 && w.r32(0x00200010) == 8);
    }
    printf("%d checks, %d failures\n", checks, failures);
    return failures ? 1 : 0;
}
