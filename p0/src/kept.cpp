// Kept SH-2 code called from the game's C (P1; inventory §5.2): the small original pieces with no C (1ST's compiler
// and library helpers 0x06020C6C-0x0602118F, SGL's hand-written entries, a scene's or effect block's ENTRY marks) run
// from the player's own bytes in the SH-2 interpreter, as the master CPU: the C's arguments in R4-R7, the result from
// R0, GBR and the interrupt level shared with the C, a stack on the PC stack below the C's escaping slots. It runs in
// slices of 2,048 instructions: between them its instructions go onto the master's clock (one cycle each, as
// sh2emu.py counts them) and the master's interrupts are delivered (their handlers are the C's), so kept code may
// wait for a frame as the original does. Platform functions it calls (the BIOS's routines, the backup library) are
// hooks that call the host function (kept_hle).
//
// dispatch.cpp hands out a host thunk for any even work-RAM address that has no C (or platform) function: the call then
// runs whatever the address holds, as on the Saturn. Each distinct address is reported once (SF3PC_DEBUG) and counted
// for the run's summary, so a unit that should have been resident shows up.
//
// A routine with another calling convention (results in R4/R5, registers kept across the call) would need its own
// shim: none is reached on the way to the title (the summary lists what ran).
#include "sat.h"
#include "snapshot.h"
#include "onchip.h"
#include "sh2.h"
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <map>
#include <utility>

// m3/src/memmap.cpp: the PC stack (escaping slots of the C); M2 has none (its C uses the host stack: p0/src/memmap.cpp
// keeps the variable at 0), so its kept code takes the Saturn master stack's area, which nothing else uses there
extern "C" u32 pc_ssp;
extern "C" u32 pc_cyc_pending;                   // sched.cpp
sh2::Memory &sh2_memory(void);                   // slave.cpp: the decoded code both CPUs share
// (--pc-vacated-watch, vacated.cpp, test only: while it is on, the accesses are noted as the master interpreter's; an
// instruction fetch is not an access it notes)
u32 vw_sh2_ld(int cpu, u32 a, int size);
void vw_sh2_st(int cpu, u32 a, u32 v, int size);
u16 bus_fetch16(u32 a);                         // io.cpp

namespace {

struct MasterBus : sh2::Bus {
    u32 ld8(u32 a) override { return __builtin_expect(g_vw_on, 0) ? vw_sh2_ld(1, a, 1) : bus_rd8(a); }
    u32 ld16(u32 a) override { return __builtin_expect(g_vw_on, 0) ? vw_sh2_ld(1, a, 2) : bus_rd16(a); }
    u32 ld32(u32 a) override { return __builtin_expect(g_vw_on, 0) ? vw_sh2_ld(1, a, 4) : bus_rd32(a); }
    void st8(u32 a, u32 v) override { if (__builtin_expect(g_vw_on, 0)) vw_sh2_st(1, a, v, 1); else bus_wr8(a, (u8)v); }
    void st16(u32 a, u32 v) override { if (__builtin_expect(g_vw_on, 0)) vw_sh2_st(1, a, v, 2); else bus_wr16(a, (u16)v); }
    void st32(u32 a, u32 v) override { if (__builtin_expect(g_vw_on, 0)) vw_sh2_st(1, a, v, 4); else bus_wr32(a, v); }
    u32 fetch16(u32 a) override { return bus_fetch16(a); }
};
// (the bus routes 0xFFFFFE00 up to the master's on-chip units and 0xC0000000 to its cache data array: io.cpp)

MasterBus g_bus;
sh2::Cpu *g_cpu;
int g_depth;
const u64 BUDGET = 2000000000ull;                // a kept call that runs past this many instructions is a hang
const u64 SLICE = 2048;

struct Seen { u64 calls, steps; };
std::map<u32, Seen> g_seen;

const int NTHUNK = 4096;          // kept SH-2 entries that can be called (one host trampoline each; 512 until 30 Nov 2026)
u32 g_thunk_addr[NTHUNK];
int g_nthunk;
std::map<u32, int> g_thunk_of;
std::map<u32, hostfn> g_hle_of;                  // the platform functions hooked at their addresses (kept_hle)

// host code runs from inside kept code (a hook, an interrupt between slices): the C's escaping slots go below the
// interpreted frames (M3's PC stack), and come back after
u32 host_enter(sh2::Cpu &cpu)
{
    if (!pc_ssp) return 0;
    u32 old = pc_ssp, below = (cpu.r[15] - 256) & ~15u;
    if (below < pc_ssp) pc_ssp = below;
    return old;
}
void host_leave(u32 old) { if (pc_ssp) pc_ssp = old; }

// SF3PC_KEPT_TRACE: the last 64 instructions' addresses kept, printed when kept code stops
bool g_trace_on = getenv("SF3PC_KEPT_TRACE") != nullptr;
u32 g_pcs[64], g_npc;
void trace_pc(sh2::Cpu &, u32 pc, void *) { g_pcs[g_npc++ & 63] = pc; }

// Eight argument words: R4-R7 take the first four, the rest go on the stack as the SH-2 ABI has them (@r15 is the fifth
// at entry, @(4,r15) the sixth ...). A C call with fewer passes whatever the caller's frame holds there (harmless: the
// callee reads only the words it declares).
u32 run_at(u32 addr, u32 a, u32 b, u32 c, u32 d, u32 e, u32 f, u32 g, u32 h)
{
    if (!g_cpu) g_cpu = new sh2::Cpu(sh2_memory(), g_bus, 0);
    sh2::Cpu &cpu = *g_cpu;
    // a nested call (kept code calling C calling kept code) gets a fresh register file on the same CPU
    u32 save_r[16], save_pc = cpu.pc, save_pr = cpu.pr, save_gbr = cpu.gbr, save_sr = cpu.sr();
    u32 save_mach = cpu.mach, save_macl = cpu.macl;
    memcpy(save_r, cpu.r, sizeof save_r);
    // the stack: below the C's slots on the PC stack (M3), where host code called from here (hooks, interrupts) puts
    // its own slots below this code's frames again (host_enter); M2's C has no such slots
    u32 sp = (pc_ssp ? pc_ssp : g_depth ? cpu.r[15] : 0x060FFB00u) & ~3u;
    cpu.r[15] = sp - 64;
    // the arguments 5-8: inside the 64 bytes just reserved (this call's own frame, nothing else of the C's lives there)
    bus_wr32(cpu.r[15], e); bus_wr32(cpu.r[15] + 4, f); bus_wr32(cpu.r[15] + 8, g); bus_wr32(cpu.r[15] + 12, h);
    cpu.gbr = pc_gbr_get();
    cpu.set_sr(pc_sr_get());
    cpu.r[4] = a; cpu.r[5] = b; cpu.r[6] = c; cpu.r[7] = d;
    cpu.pr = sh2::Cpu::MAGIC_RET;
    cpu.pc = addr;
    cpu.stop_pc = sh2::Cpu::MAGIC_RET;
    u64 before = cpu.steps, done = 0;
    g_depth++;
    // in slices: between them the instructions go onto the master's clock and the master's interrupts are delivered
    // (the handlers are the C's), with the status register the kept code has set, as the CPU would take them
    sh2::Stop st;
    for (;;) {
        u64 s0 = cpu.steps;
        st = g_trace_on ? cpu.run_traced(SLICE, trace_pc, nullptr) : cpu.run(SLICE);
        u64 n = cpu.steps - s0;
        done += n;
        sched_cycles((u32)n);
        if (st == sh2::RETURNED) break;
        if (st != sh2::BUDGET || done > BUDGET) {
            if (g_trace_on) {
                fprintf(stderr, "sf3pc: the kept code's last instructions:");
                for (u32 i = 64; i > 0; i--) fprintf(stderr, " %08X", g_pcs[(g_npc - i) & 63]);
                fprintf(stderr, "\n");
            }
            fatal("kept SH-2 code at 0x%08X stopped (%d) at 0x%08X after %llu instructions", addr, (int)st, cpu.pc,
                  (unsigned long long)done);
        }
        u32 gbr = cpu.gbr, ssp = host_enter(cpu);
        pc_gbr_set(gbr);
        pc_sr_set(cpu.sr());                      // a lowered level delivers what is pending (sched.cpp)
        irq_check();
        cpu.gbr = gbr;
        host_leave(ssp);
    }
    g_depth--;
    u32 r0 = cpu.r[0];
    pc_gbr_set(cpu.gbr);
    pc_sr_set((pc_sr_get() & ~0xF0u) | (cpu.sr() & 0xF0u));   // the level it leaves, as GBR, is the caller's now
    Seen &s = g_seen[addr];
    s.calls++; s.steps += cpu.steps - before;
    memcpy(cpu.r, save_r, sizeof save_r);
    cpu.pc = save_pc; cpu.pr = save_pr; cpu.gbr = save_gbr; cpu.set_sr(save_sr);
    cpu.mach = save_mach; cpu.macl = save_macl;
    return r0;
}

template <int K> u32 thunk(u32 a, u32 b, u32 c, u32 d, u32 e, u32 f, u32 g, u32 h)
{
    return run_at(g_thunk_addr[K], a, b, c, d, e, f, g, h);
}
typedef u32 (*ThunkFn)(u32, u32, u32, u32, u32, u32, u32, u32);
template <int... K> struct Thunks { static constexpr ThunkFn t[] = {thunk<K>...}; };
template <class S> struct ThunksOf;
template <int... K> struct ThunksOf<std::integer_sequence<int, K...>> : Thunks<K...> {};
// (a library sequence, not a recursion: 4,096 levels would pass the compiler's template depth)
template <int N> struct MakeThunks : ThunksOf<std::make_integer_sequence<int, N>> {};

} // namespace

// a platform function (dispatch.cpp's disp_hle: the BIOS's routines, the backup library, GFS's watched copy, the
// runtime helpers) reached from code the interpreter runs: a hook at its address calls it with R4-R7 and puts its
// result in R0 (kept code calls the BIOS's routines through the same pointers the C uses). Arguments 5-8 are read from
// @r15 (the hook runs at the function's entry, so @r15 is the fifth word). The one hooked function with more than four
// is GFS's CPU copy (cdblock.cpp, five); the BIOS routines and the backup library take at most four.
static void hle_bridge(sh2::Cpu &cpu, void *ctx)
{
    u32 save_gbr = pc_gbr_get(), ssp = host_enter(cpu);
    pc_gbr_set(cpu.gbr);
    cpu.r[0] = ((u32 (*)(u32, u32, u32, u32, u32, u32, u32, u32))ctx)(
        cpu.r[4], cpu.r[5], cpu.r[6], cpu.r[7], bus_rd32(cpu.r[15]), bus_rd32(cpu.r[15] + 4), bus_rd32(cpu.r[15] + 8),
        bus_rd32(cpu.r[15] + 12));
    cpu.gbr = pc_gbr_get();
    pc_gbr_set(save_gbr);
    host_leave(ssp);
}

void kept_hle(u32 addr, hostfn f)
{
    sh2_memory().set_hook(addr, hle_bridge, (void *)f, 1);
    g_hle_of[addr] = f;
}

// (P6) an address SF3X's port named in cartridge RAM, reached from code the interpreter runs (a scene file's original
// code calling S1's transplanted battle functions): the call goes where the install has the function (dispatch.cpp's
// pc_fn: its C, or its own original code run here again), with R4-R7 and the stack's words as a hook passes them
extern "C" void *pc_fn(u32 a);
static void alias_bridge(sh2::Cpu &cpu, void *ctx)
{
    u32 save_gbr = pc_gbr_get(), ssp = host_enter(cpu);
    pc_gbr_set(cpu.gbr);
    void *f = pc_fn((u32)(uintptr_t)ctx);
    cpu.r[0] = ((u32 (*)(u32, u32, u32, u32, u32, u32, u32, u32))f)(
        cpu.r[4], cpu.r[5], cpu.r[6], cpu.r[7], bus_rd32(cpu.r[15]), bus_rd32(cpu.r[15] + 4), bus_rd32(cpu.r[15] + 8),
        bus_rd32(cpu.r[15] + 12));
    cpu.gbr = pc_gbr_get();
    pc_gbr_set(save_gbr);
    host_leave(ssp);
}

void kept_alias(u32 from, u32 to)
{
    sh2_memory().set_hook(from, alias_bridge, (void *)(uintptr_t)to, 1);
}

// the host function that runs the original code at addr (dispatch.cpp's last resort)
void *kept_thunk(u32 addr)
{
    addr &= 0x1FFFFFFF;
    auto i = g_thunk_of.find(addr);
    if (i != g_thunk_of.end()) return (void *)MakeThunks<NTHUNK>::t[i->second];
    if (g_nthunk == NTHUNK) fatal("more than %d kept SH-2 entries called", NTHUNK);
    int k = g_nthunk++;
    g_thunk_addr[k] = addr;
    g_thunk_of[addr] = k;
    if (getenv("SF3PC_DEBUG")) printf("sf3pc: 0x%08X runs as kept SH-2 code (the interpreter)\n", addr);
    return (void *)MakeThunks<NTHUNK>::t[k];
}

// a platform shim may run kept code too (with its arguments; words 5-8 default to 0). A platform function that hands
// its own address to the original (bios.cpp: 1ST's memory helpers on registers or overlapping ranges) has its hook
// there off meanwhile, so the original's bytes run instead of the hook calling the function again (which recursed until
// the stack ran out)
u32 kept_call(u32 addr, u32 a, u32 b, u32 c, u32 d, u32 e, u32 f, u32 g, u32 h)
{
    addr &= 0x1FFFFFFF;
    auto i = g_hle_of.find(addr);
    if (i == g_hle_of.end()) return run_at(addr, a, b, c, d, e, f, g, h);
    sh2_memory().clear_hook(addr);
    u32 r = run_at(addr, a, b, c, d, e, f, g, h);
    sh2_memory().set_hook(addr, hle_bridge, (void *)i->second, 1);
    return r;
}

// the game's soft reset (main.cpp's game_restart) left any kept code that was running, as the Saturn's jump to 1ST's
// entry leaves whatever ran: the next call starts at depth 0 again (its stack from the PC stack, or the master's area)
void kept_restart(void) { g_depth = 0; }
// (PC saves, snapshot.cpp) kept code is running: its interpreted frames are on the game thread's stack (no safe point)
bool kept_active(void) { return g_depth > 0; }

// (--pc-vacated-watch) the master interpreter's PC while kept code runs (the instruction after the one running, or the hooked
// address during a hook), 0 when none runs
u32 kept_cur_pc(void) { return g_depth && g_cpu ? g_cpu->pc : 0; }

void kept_report(FILE *f)
{
    if (g_nthunk) fprintf(f, "sf3pc: kept SH-2 entry trampolines used: %d of %d\n", g_nthunk, NTHUNK);
    if (g_seen.empty()) return;
    fprintf(f, "sf3pc: kept SH-2 code run by the interpreter (address: calls, instructions):");
    for (auto &e : g_seen) fprintf(f, " %08X: %llu, %llu;", e.first, (unsigned long long)e.second.calls,
                                   (unsigned long long)e.second.steps);
    fprintf(f, "\n");
}

// (PC saves, snapshot.cpp) the kept entries' trampolines in the order they were first called (a host address the game's
// frames hold for one must name the same entry after a load); kept code is never running at a safe point
void kept_snap(SnapIO &io)
{
    io.v(g_nthunk);
    if (g_nthunk < 0 || g_nthunk > NTHUNK) { io.bad = true; g_nthunk = 0; return; }
    io.raw(g_thunk_addr, sizeof(u32) * (size_t)g_nthunk);
    if (io.loading) {
        g_thunk_of.clear();
        for (int k = 0; k < g_nthunk; k++) g_thunk_of[g_thunk_addr[k]] = k;
        g_depth = 0;
        sh2_memory().invalidate_all();
    }
}
