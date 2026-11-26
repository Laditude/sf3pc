// Kept SH-2 code called from the game's C (P1; inventory §5.2): the small original pieces with no C (1ST's compiler
// and library helpers 0x06020C6C-0x0602118F, SGL's hand-written entries, a scene's or effect block's ENTRY marks) run
// from the player's own bytes in the SH-2 interpreter, as the master CPU: the C's arguments in R4-R7, the result from
// R0, GBR shared with the C, a stack on the PC stack below the C's escaping slots. The interpreter's instructions go
// onto the master's clock (one cycle each, as sh2emu.py counts them).
//
// dispatch.cpp hands out a host thunk for any even work-RAM address that has no C (or platform) function: the call then
// runs whatever the address holds, as on the Saturn. Each distinct address is reported once (SF3PC_DEBUG) and counted
// for the run's summary, so a unit that should have been resident shows up.
//
// A routine with another calling convention (results in R4/R5, registers kept across the call) would need its own
// shim: none is reached on the way to the title (the summary lists what ran).
#include "sat.h"
#include "onchip.h"
#include "sh2.h"
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <map>

// m3/src/memmap.cpp: the PC stack (escaping slots of the C); M2 has none (its C uses the host stack), so its kept code
// takes the Saturn master stack's area, which nothing else uses there
extern "C" u32 pc_ssp __attribute__((weak));
extern "C" u32 pc_cyc_pending;                   // sched.cpp
sh2::Memory &sh2_memory(void);                   // slave.cpp: the decoded code both CPUs share

namespace {

struct MasterBus : sh2::Bus {
    u32 ld8(u32 a) override { return bus_rd8(a); }
    u32 ld16(u32 a) override { return bus_rd16(a); }
    u32 ld32(u32 a) override { return bus_rd32(a); }
    void st8(u32 a, u32 v) override { bus_wr8(a, (u8)v); }
    void st16(u32 a, u32 v) override { bus_wr16(a, (u16)v); }
    void st32(u32 a, u32 v) override { bus_wr32(a, v); }
};
// (the bus routes 0xFFFFFE00 up to the master's on-chip units and 0xC0000000 to its cache data array: io.cpp)

MasterBus g_bus;
sh2::Cpu *g_cpu;
int g_depth;
const u64 BUDGET = 200000000ull;

struct Seen { u64 calls, steps; };
std::map<u32, Seen> g_seen;

const int NTHUNK = 512;
u32 g_thunk_addr[NTHUNK];
int g_nthunk;
std::map<u32, int> g_thunk_of;

u32 run_at(u32 addr, u32 a, u32 b, u32 c, u32 d)
{
    if (!g_cpu) g_cpu = new sh2::Cpu(sh2_memory(), g_bus, 0);
    sh2::Cpu &cpu = *g_cpu;
    // a nested call (kept code calling C calling kept code) gets a fresh register file on the same CPU
    u32 save_r[16], save_pc = cpu.pc, save_pr = cpu.pr, save_gbr = cpu.gbr, save_sr = cpu.sr();
    u32 save_mach = cpu.mach, save_macl = cpu.macl;
    memcpy(save_r, cpu.r, sizeof save_r);
    u32 sp = (g_depth ? cpu.r[15] : (&pc_ssp ? pc_ssp : 0x060FFB00u)) & ~3u;
    cpu.r[15] = sp - 64;                         // below the C's slots (and the caller's frame when nested)
    cpu.gbr = pc_gbr_get();
    cpu.set_sr(pc_sr_get());
    u32 args[4] = {a, b, c, d};
    u64 before = cpu.steps;
    g_depth++;
    u32 r0 = cpu.call(addr, args, 4, nullptr, nullptr, 0, BUDGET);
    g_depth--;
    u64 n = cpu.steps - before;
    if (cpu.last_stop() != sh2::RETURNED)
        fatal("kept SH-2 code at 0x%08X stopped (%d) at 0x%08X after %llu instructions", addr, (int)cpu.last_stop(),
              cpu.pc, (unsigned long long)n);
    pc_gbr_set(cpu.gbr);
    Seen &s = g_seen[addr];
    s.calls++; s.steps += n;
    memcpy(cpu.r, save_r, sizeof save_r);
    cpu.pc = save_pc; cpu.pr = save_pr; cpu.gbr = save_gbr; cpu.set_sr(save_sr);
    cpu.mach = save_mach; cpu.macl = save_macl;
    pc_cyc_pending += (u32)(n > 0xFFFFFFFull ? 0xFFFFFFFu : n);
    return r0;
}

template <int K> u32 thunk(u32 a, u32 b, u32 c, u32 d) { return run_at(g_thunk_addr[K], a, b, c, d); }
typedef u32 (*ThunkFn)(u32, u32, u32, u32);
template <int... K> struct Thunks { static constexpr ThunkFn t[] = {thunk<K>...}; };
template <int N, int... K> struct MakeThunks : MakeThunks<N - 1, N - 1, K...> {};
template <int... K> struct MakeThunks<0, K...> : Thunks<K...> {};

} // namespace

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

// a platform shim may run kept code too (with its arguments)
u32 kept_call(u32 addr, u32 a, u32 b, u32 c, u32 d) { return run_at(addr & 0x1FFFFFFF, a, b, c, d); }

void kept_report(FILE *f)
{
    if (g_seen.empty()) return;
    fprintf(f, "sf3pc: kept SH-2 code run by the interpreter (address: calls, instructions):");
    for (auto &e : g_seen) fprintf(f, " %08X: %llu, %llu;", e.first, (unsigned long long)e.second.calls,
                                   (unsigned long long)e.second.steps);
    fprintf(f, "\n");
}
