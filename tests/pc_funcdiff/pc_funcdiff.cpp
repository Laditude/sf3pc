// PC funcdiff (SF3PC P1; docs/ARCHITECTURE.md "Parity testing", item 1): SF3Sync's captured calls replayed on the
// 64-bit program. Each case runs one function twice from the same memory (the capture's state from the start of the
// frame the call was made in): the original SH-2 code in the interpreter (runtime/sh2, sh2emu.py's semantics), then
// the PC's compile of its C (the unit's dispatch table). The outcomes are compared as SF3Sync's emu/funcdiff.py
// compares the original with the Saturn build: r0 (not for a void function), the memory written, the hardware writes
// in order, and every call out of the module (its target, the registers and stack words the callee reads).
//
//   sf3pc64.exe --funcdiff JOB OUT DISC.cue [--from N]
//
// JOB (tools/pc_funcdiff.py writes it), one item a line:
//   unit NAME                         the unit under test (its C; it alone is resident)
//   helpers LO HI                     calls into [LO, HI) aren't compared (1ST's compiler helpers)
//   stub ADDR                         answers 0 at once, except as the function under test (funcdiff's COMMON_STUBS)
//   nargs ADDR REGS STACK             a callee's compared registers (0-4) and stack words (funcdiff's ARGS_READ,
//                                     STK_N); nargs_default N for any other callee
//   stackfill WORD                    the original's stack window filled with that 16-bit word (funcdiff --stack-fill)
//   set ADDR HEX                      those bytes written before both runs (funcdiff --set with --set-captured)
//   cd_answers                        (a check of a cause) the CD block answers every command at once
//   image OFFSET SIZE | FILE          the unit's original file (SIZE bytes from OFFSET), written at its base before both
//                                     runs, code and data, as funcdiff writes the module before each run: the original
//                                     runs its own code even from a state another build saved
//   fn ADDR RET NPARAMS ORIG16 EXT    a function: its return (v, i32, u8, s8, u16, s16), its parameter count, the
//                                     original's first 16 bytes (a state holding other code there: FOREIGN), its
//                                     parameters' widths (w 32-bit, b/B u8/s8, h/H u16/s16; - none)
//   case ID ADDR N A0 .. A(N-1) | STATE   a call: the arguments (r4-r7, then stack words), the state file
//   swap ADDR OTHER                   (the sensitivity self-test) ADDR's cases run OTHER's C: they must differ
// OUT (appended, one line a case, flushed): ID STATUS DETAIL, STATUS one of SAME, DIFF, FOREIGN, NOFN, ORIG_NORET
// (the original stopped without returning: the step limit, an illegal instruction; the C isn't run), PC_ABORT (the C
// was stopped: a step limit, a direct call of a stubbed function, a fatal stop), PC_DIED (written by the watchdog or
// the exception filter before the process ends; tools/pc_funcdiff.py starts it again after that case).
//
// The runs are funcdiff's (emu/funcdiff.py Runner.run):
// - no time and no interrupts (sched.cpp's frozen clock); registers are plain memory, with the SH-2's divider and DMA
//   controller done at once (sh2emu.py's model; io.cpp's test hook), so neither side meets the platform's hardware;
// - the original's stack at 0x060FF400 (lower when an argument points into the master stack); its frames (down to the
//   lowest r15 it reached) and the 1 KB above aren't compared. funcdiff leaves the whole 16 KB window below out, which
//   holds live data too (X005's object pool from 0x060FB400): compared here. The C's frames are on the host stack
//   and the PC stack (0x0F000000); a word that is a stack address on both sides counts as equal;
// - only the unit under test is resident (dispatch.cpp's test hook): a call out of it runs the original code in the
//   interpreter on both sides;
// - calls out are those that leave the module's range from its own code (nested calls inside a callee, which run as
//   the original on both sides, aren't recorded on either), export slots followed to their code.
// PC rules (where this differs from funcdiff, because the PC compile differs from the Saturn's):
// - VDP1/VDP2 VRAM and sound RAM are memory on the PC: compared by their final bytes, not as hardware writes in order;
// - calls into 1ST's compiler helpers (shifts, divisions, memset/memcpy) aren't compared: the PC's compiler does those
//   in line; their results show in what follows;
// - an 8- or 16-bit return is compared in that width (x86-64 leaves the upper bits to the caller); the arguments come
//   extended as the C declares them (the job's values), as a PC caller passes them;
// - writes to the BIOS range and the cartridge (unmapped on the PC) count by their final bytes, as funcdiff's RAM list
//   has them; the module's own image is written before both runs (funcdiff's module write);
// - with stackfill, the PC stack's top holds the word too (the Saturn build's frames lay in the filled window);
// - a kept-code callee (the interpreter) gets the C's 5th argument on at the r15 kept.cpp gives it (its thunks pass
//   r4-r7 only: a platform bug the test works around, reported).
// Debugging: SF3PC_FD_VERBOSE (both sides' calls out and hardware writes per case, stderr), SF3PC_FD_TRACE=LO-HI (the
// original's registers at each instruction in [LO, HI)), SF3PC_FD_WATCH=ADDR (the original's instruction before each
// change of the byte at ADDR).
#include "sat.h"
#include "units.h"
#include "sh2.h"
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <string>
#include <vector>
#include <map>
#include <set>
#include <unordered_map>
#include <array>
#include <setjmp.h>
#include <utility>
#include <windows.h>

// the platform's test hooks
extern u32 (*g_test_io_rd)(u32 a, int size);              // io.cpp
extern void (*g_test_io_wr)(u32 a, u32 v, int size);
extern bool g_test_frozen;                                // sched.cpp
extern void (*g_test_enter)(u32 addr);
extern void (*g_test_fatal)(const char *msg);             // dispatch.cpp
extern void *(*g_test_pcfn)(u32 addr, void *f);
void disp_test_resident_only(int k);
extern int (*g_test_main)(int argc, char **argv);         // main.cpp
sh2::Memory &sh2_memory(void);                            // slave.cpp
void slave_init(void);
extern "C" u32 pc_ssp;                                    // m3/src/memmap.cpp

namespace {

const u32 M32 = 0xFFFFFFFFu;
const u32 STACK_LO = 0x060FE000, STACK_HI = 0x060FFC00;   // the master's frames in play (funcdiff MASTER_STACK)
const u32 PCSTACK = 0x0F000000, PCSTACK_TOP = 0x0F100000;
const u64 ORIG_STEPS = 20000000;                          // funcdiff's retry limit (2,000,000, then ten times it)

// ---------------------------------------------------------------------------------------------------------------
// the job

struct Fn { u32 addr; std::string ret; int nparams; u8 orig[16]; std::string ext; };
struct Case { std::string id; u32 fn; std::vector<u32> args; std::string state; };
struct Nargs { int regs, stack; };

std::string g_unit_name;
int g_unit = -1;
u32 g_lo, g_hi;                                           // the module's range
u32 g_help_lo = 1, g_help_hi = 0;
std::set<u32> g_stubs;
std::unordered_map<u32, Nargs> g_nargs;
int g_nargs_default = 4;
int g_stack_fill = -1;
bool g_cd_answers;                                        // cd_answers: a check of a cause (see t_io_rd)
std::vector<u8> g_image;                                  // image: the unit's original bytes, at its base each run
std::vector<std::pair<u32, u8>> g_sets;
std::vector<std::pair<u32, u32>> g_swap;
std::map<u32, Fn> g_fns;
std::vector<Case> g_cases;
std::unordered_map<u32, void *> g_cfn;                    // the unit's C by address

bool inside(u32 a) { a &= 0x1FFFFFFF; return a >= g_lo && a < g_hi; }
bool helper(u32 a) { a &= 0x1FFFFFFF; return a >= g_help_lo && a < g_help_hi; }

// ---------------------------------------------------------------------------------------------------------------
// a capture's state (Beetle's own format, MDFNSVST, uncompressed: what emu/capture.py keeps)

struct State {
    std::string path;
    std::vector<u8> ram_l, ram_h, vdp1, vdp2, cram;       // the Saturn's byte order
    u32 r[16] = {}, sr = 0xF0, gbr = 0x060FFC00, vbr = 0x06000000, mach = 0, macl = 0;
};

bool load_state(const std::string &path, State &s, std::string &why)
{
    FILE *f = fopen(path.c_str(), "rb");
    if (!f) { why = "cannot open"; return false; }
    std::vector<u8> d;
    fseek(f, 0, SEEK_END);
    long n = ftell(f);
    fseek(f, 0, SEEK_SET);
    d.resize((size_t)n);
    size_t got = fread(d.data(), 1, d.size(), f);
    fclose(f);
    if (got != d.size() || d.size() < 32 || memcmp(d.data(), "MDFNSVST", 8)) { why = "not an uncompressed Beetle state"; return false; }
    auto le32 = [&](size_t p) { return (u32)d[p] | (u32)d[p + 1] << 8 | (u32)d[p + 2] << 16 | (u32)d[p + 3] << 24; };
    auto swap16 = [](const u8 *p, size_t n) { std::vector<u8> o(n); for (size_t i = 0; i + 1 < n; i += 2) { o[i] = p[i + 1]; o[i + 1] = p[i]; } return o; };
    s = State();
    s.path = path;
    size_t p = 32;
    while (p + 36 <= d.size()) {
        std::string name((const char *)&d[p], strnlen((const char *)&d[p], 32));
        u32 ln = le32(p + 32);
        size_t b = p + 36, e = b + ln;
        if (e > d.size()) break;
        for (size_t q = b; q < e;) {
            u8 nl = d[q];
            std::string vn((const char *)&d[q + 1], nl);
            u32 vs = le32(q + 1 + nl);
            const u8 *v = &d[q + 5 + nl];
            if (name == "MAIN" && vn == "WorkRAML") s.ram_l = swap16(v, vs);
            else if (name == "MAIN" && vn == "WorkRAMH") s.ram_h = swap16(v, vs);
            else if (name == "VDP1" && vn == "VRAM") s.vdp1 = swap16(v, vs);
            else if (name == "VDP2" && vn == "VRAM") s.vdp2 = swap16(v, vs);
            else if (name == "VDP2" && vn == "CRAM") s.cram = swap16(v, vs);
            else if (name == "SH2-M" && vn == "R") for (int i = 0; i < 16 && 4 * i + 3 < (int)vs; i++) s.r[i] = (u32)v[4 * i] | (u32)v[4 * i + 1] << 8 | (u32)v[4 * i + 2] << 16 | (u32)v[4 * i + 3] << 24;
            else if (name == "SH2-M" && vn == "CtrlRegs" && vs >= 12) {
                s.sr = (u32)v[0] | (u32)v[1] << 8 | (u32)v[2] << 16 | (u32)v[3] << 24;
                s.gbr = (u32)v[4] | (u32)v[5] << 8 | (u32)v[6] << 16 | (u32)v[7] << 24;
                s.vbr = (u32)v[8] | (u32)v[9] << 8 | (u32)v[10] << 16 | (u32)v[11] << 24;
            } else if (name == "SH2-M" && vn == "SysRegs" && vs >= 8) {
                s.mach = (u32)v[0] | (u32)v[1] << 8 | (u32)v[2] << 16 | (u32)v[3] << 24;
                s.macl = (u32)v[4] | (u32)v[5] << 8 | (u32)v[6] << 16 | (u32)v[7] << 24;
            }
            q += 5 + nl + vs;
        }
        p = e;
    }
    if (s.ram_l.size() != 0x100000 || s.ram_h.size() != 0x100000) { why = "no work RAM in the state"; return false; }
    s.vdp1.resize(0x80000); s.vdp2.resize(0x80000); s.cram.resize(0x1000);
    return true;
}

// ---------------------------------------------------------------------------------------------------------------
// registers as sh2emu.py has them: plain memory (reads of what nothing wrote are 0), colour RAM from the state, the
// SH-2's divider and DMA controller at once; every write in order (the hardware writes funcdiff compares)

struct IoW { u32 a; int n; u32 v; };
u8 g_cram[0x1000];
std::unordered_map<u32, u8> g_sparse;
std::vector<IoW> *g_iolog;
const size_t IO_MAX = 1000000;

u32 norm(u32 a) { return a >= 0x20000000u && a < 0xC0000000u ? a & 0x1FFFFFFFu : a; }
// funcdiff's RAM list beyond work RAM: the cartridge and the BIOS ROM's range (reached through invalid pointers); their
// writes count by their final bytes, as work RAM's do (unmapped on the PC: kept in the sparse memory here)
bool ramlike(u32 a) { return a < 0x00100000u || (a >= 0x02400000u && a < 0x02800000u); }
u8 sp_rd(u32 a)
{
    if (a - 0x05F00000u < 0x1000u) return g_cram[a - 0x05F00000u];
    auto i = g_sparse.find(a);
    return i == g_sparse.end() ? 0 : i->second;
}
void sp_wr(u32 a, u8 v)
{
    if (a - 0x05F00000u < 0x1000u) g_cram[a - 0x05F00000u] = v;
    else g_sparse[a] = v;
}
u32 reg(u32 a) { return (u32)sp_rd(a) << 24 | (u32)sp_rd(a + 1) << 16 | (u32)sp_rd(a + 2) << 8 | sp_rd(a + 3); }
void setreg(u32 a, u32 v) { for (int i = 0; i < 4; i++) sp_wr(a + i, (u8)(v >> (24 - 8 * i))); }

void onchip(u32 a)
{
    if (a == 0xFFFFFF04 || a == 0xFFFFFF14) {             // DVDNT 32 / 32, DVDNTL 64 / 32
        s64 d = (s32)reg(0xFFFFFF00);
        s64 n = a == 0xFFFFFF04 ? (s64)(s32)reg(a) : (s64)((u64)reg(0xFFFFFF10) << 32 | reg(0xFFFFFF14));
        s64 q = 0, rem = 0;
        bool ovf = d == 0;
        if (!ovf) {
            // sh2emu.py: abs(n) // abs(d), the sign of n * d
            u64 un = n < 0 ? (u64)0 - (u64)n : (u64)n, ud = d < 0 ? (u64)0 - (u64)d : (u64)d;
            u64 uq = un / ud;
            bool neg = (n < 0) != (d < 0);
            if (!neg && uq > 0x7FFFFFFFull) ovf = true;
            else if (neg && uq > 0x80000000ull) ovf = true;
            else { q = neg ? -(s64)uq : (s64)uq; rem = n - q * d; }
        }
        if (ovf) {
            setreg(0xFFFFFF08, reg(0xFFFFFF08) | 1);
            q = (n < 0) == (d < 0) ? 0x7FFFFFFF : (s64)(s32)0x80000000u;
            rem = 0;
        }
        const u32 ks[5] = {0x04, 0x14, 0x1C, 0x10, 0x18};
        for (int i = 0; i < 5; i++) setreg(0xFFFFFF00 + ks[i], (u32)(i < 3 ? q : rem));
    } else if (a >= 0xFFFFFF80 && a < 0xFFFFFFB4 && (reg(0xFFFFFFB0) & 1)) {   // DMAOR's DME
        for (u32 ch : {0xFFFFFF80u, 0xFFFFFF90u}) {
            u32 chcr = reg(ch + 12);
            if ((chcr & 3) != 1) continue;
            u32 src = reg(ch), dst = reg(ch + 4), cnt = reg(ch + 8) & 0xFFFFFF;
            if (!cnt) cnt = 0x1000000;
            static const u32 SZ[4] = {1, 2, 4, 16};
            u32 size = SZ[chcr >> 10 & 3];
            auto inc = [&](u32 m) -> s32 { return m == 1 ? (s32)size : m == 2 ? -(s32)size : 0; };
            s32 ds = inc(chcr >> 14 & 3), ss = inc(chcr >> 12 & 3);
            for (u32 i = 0; i < cnt; i++) {
                for (u32 k = 0; k < (size == 16 ? 16u : 1u); k += 4) {
                    u32 w = size < 4 ? size : 4;
                    if (norm(dst + k) < 0xFFFFFE00u) {
                        if (w == 1) bus_wr8(dst + k, bus_rd8(src + k));
                        else if (w == 2) bus_wr16(dst + k, bus_rd16(src + k));
                        else bus_wr32(dst + k, bus_rd32(src + k));
                    }
                }
                src += (u32)ss; dst += (u32)ds;
            }
            setreg(ch, src); setreg(ch + 4, dst); setreg(ch + 8, 0); setreg(ch + 12, chcr | 2);
        }
    }
}

u32 t_io_rd(u32 a, int size)
{
    a = norm(a);
    // cd_answers (job): the CD block's interrupt flags (HIRQ, 0x25890008) read all set, so a command is answered at
    // once and its reply registers hold what was written; funcdiff's model never answers. Only for checking that a
    // difference comes from an error path reading a reply never written
    if (g_cd_answers && (a & ~1u) == 0x05890008u) return size == 1 ? 0xFF : 0xFFFF;
    u32 v = 0;
    for (int i = 0; i < size; i++) v = v << 8 | sp_rd(a + i);
    return v;
}

void t_io_wr(u32 a, u32 v, int size)
{
    if (a - 0x40000000u < 0x40000000u) return;            // the cache's purge area and address array: no change
    a = norm(a);
    if (size < 4) v &= (1u << (8 * size)) - 1;
    if (g_iolog && g_iolog->size() < IO_MAX && !ramlike(a)) g_iolog->push_back({a, size, v});
    for (int i = 0; i < size; i++) sp_wr(a + i, (u8)(v >> (8 * (size - 1 - i))));
    if (a >= 0xFFFFFF00u) onchip(a & ~3u);
}

// ---------------------------------------------------------------------------------------------------------------
// recording

struct Call { u32 target; std::vector<u32> v; };          // the compared values (stack addresses folded to 1)
u32 g_sp;                                                 // the original's stack (this case)
u32 g_sp_low;                                             // the lowest r15 the original reached (its frames go down to it)
bool in_frames(u32 a) { return a >= (g_sp_low & ~3u) && a < g_sp + 0x400; }
bool is_stack(u32 v)
{
    v &= M32;
    return (v >= g_sp - 0x4000 && v < g_sp + 0x400) || (v - PCSTACK < 0x100000u) || (v - (PCSTACK | 0x20000000u) < 0x100000u);
}
const u32 STACKVAL = 0xFFFFFFFE;                          // a folded stack address (shown as "stack")
u32 fold(u32 v) { return is_stack(v) ? STACKVAL : v; }

u32 slot_target(u32 pc)
{
    u32 w = bus_rd16(pc);
    if ((w & 0xFF00) == 0xD000 && bus_rd16(pc + 2) == 0x402B) return bus_rd32(((pc + 4) & ~3u) + (w & 0xFF) * 4);
    return pc;
}

// funcdiff's nargs(): the slot's code first, then the address, else the default; stack words by the target, then pc
Nargs nargs_of(u32 pc, u32 tgt, bool stubbed)
{
    Nargs n{g_nargs_default, 0};
    if (stubbed) {
        auto i = g_nargs.find(pc);
        if (i != g_nargs.end()) n = i->second; else n.regs = 4;
        return n;
    }
    auto i = g_nargs.find(tgt);
    if (i == g_nargs.end()) i = g_nargs.find(pc);
    if (i != g_nargs.end()) n.regs = i->second.regs;
    auto j = g_nargs.find(tgt);
    if (j == g_nargs.end() || !j->second.stack) j = g_nargs.find(pc);
    n.stack = j != g_nargs.end() ? j->second.stack : 0;
    return n;
}

std::vector<Call> g_ocalls, g_pcalls;
std::vector<IoW> g_oio, g_pio;

// ---------------------------------------------------------------------------------------------------------------
// the original's run: the interpreter with a trace of where the code goes

struct TBus : sh2::Bus {
    u32 ld8(u32 a) override { return bus_rd8(a); }
    u32 ld16(u32 a) override { return bus_rd16(a); }
    u32 ld32(u32 a) override { return bus_rd32(a); }
    void st8(u32 a, u32 v) override { bus_wr8(a, (u8)v); }
    void st16(u32 a, u32 v) override { bus_wr16(a, (u16)v); }
    void st32(u32 a, u32 v) override { bus_wr32(a, v); }
};
TBus g_tbus;
sh2::Cpu *g_ocpu;
enum Side { NONE, ORIG, PC } g_side;
u32 g_last; bool g_have_last; u32 g_out_ret;              // the trace: last pc, the return point of a call out
u32 g_fn;                                                 // the function under test

u32 g_dbg_lo = 1, g_dbg_hi, g_watch;                                // SF3PC_FD_TRACE=LO-HI: the original's registers there

void otrace(sh2::Cpu &c, u32 pc, void *)
{
    if (pc >= g_dbg_lo && pc < g_dbg_hi)
        fprintf(stderr, "  %08X r0-7 %08X %08X %08X %08X %08X %08X %08X %08X r8-15 %08X %08X %08X %08X %08X %08X %08X %08X macl %08X sr %03X\n",
                pc, c.r[0], c.r[1], c.r[2], c.r[3], c.r[4], c.r[5], c.r[6], c.r[7], c.r[8], c.r[9], c.r[10], c.r[11],
                c.r[12], c.r[13], c.r[14], c.r[15], c.macl, c.sr());
    if (c.r[15] < g_sp_low) g_sp_low = c.r[15];
    if (g_watch) {                                        // SF3PC_FD_WATCH=ADDR: the instruction before a change there
        static u32 last_pc, last_v = 0x100;
        u32 v = rd8(g_watch);
        if (last_v != 0x100 && v != last_v) fprintf(stderr, "  watch %08X: %02X -> %02X after %08X\n", g_watch, last_v, v, last_pc);
        last_v = v; last_pc = pc;
    }
    u32 lp = g_last;
    bool had = g_have_last;
    g_last = pc; g_have_last = true;
    if (g_out_ret) { if (pc == g_out_ret) g_out_ret = 0; return; }
    if (!had || !inside(lp) || inside(pc) || pc == c.pr) return;
    g_out_ret = c.pr ? c.pr : 1;                          // outside until the code comes back there
    if (helper(pc)) return;
    u32 tg = slot_target(pc);
    Nargs n = nargs_of(pc, tg, false);
    Call k{tg, {}};
    for (int i = 0; i < n.regs; i++) k.v.push_back(fold(c.r[4 + i]));
    for (int i = 0; i < n.stack; i++) k.v.push_back(fold(bus_rd32(c.r[15] + 4 * i)));
    g_ocalls.push_back(k);
}

// a stub (the original's side; on the PC's side the interpreter runs only the callees, whose calls aren't recorded)
void stub_hook(sh2::Cpu &c, void *ctx)
{
    u32 addr = (u32)(uintptr_t)ctx;
    if (g_side == ORIG && !g_out_ret && g_have_last && inside(g_last)) {
        Nargs n = nargs_of(addr, addr, true);
        Call k{addr, {}};
        for (int i = 0; i < n.regs; i++) k.v.push_back(fold(c.r[4 + i]));
        for (int i = 0; i < n.stack; i++) k.v.push_back(fold(bus_rd32(c.r[15] + 4 * i)));
        g_ocalls.push_back(k);
    }
    c.r[0] = 0;
}

// ---------------------------------------------------------------------------------------------------------------
// the PC's run: calls by address of the C go through recording thunks; a step budget; aborts

jmp_buf g_jb;
bool g_running_pc;
int g_in_kept;
u64 g_pc_ticks, g_pc_budget;
std::string g_abort;

[[noreturn]] void abort_case(const std::string &why)
{
    g_abort = why;
    longjmp(g_jb, 1);
}

typedef u64 (*F12)(u64, u64, u64, u64, u64, u64, u64, u64, u64, u64, u64, u64);
struct Th { u32 addr; void *real; bool stub; };
const int NTH = 2048;
Th g_th[NTH];
int g_nth;
std::unordered_map<u64, int> g_th_of;                     // (addr, stub) -> index

u64 th_run(int K, u64 a, u64 b, u64 c, u64 d, u64 e, u64 f, u64 g, u64 h, u64 i, u64 j, u64 k, u64 l)
{
    Th &t = g_th[K];
    u64 v[12] = {a, b, c, d, e, f, g, h, i, j, k, l};
    if (g_running_pc && !helper(t.addr)) {
        u32 tg = t.stub ? t.addr : slot_target(t.addr);
        Nargs n = nargs_of(t.addr, tg, t.stub);
        Call r{t.stub ? t.addr : tg, {}};
        for (int x = 0; x < n.regs; x++) r.v.push_back(fold((u32)v[x]));
        for (int x = 0; x < n.stack && x < 8; x++) r.v.push_back(fold((u32)v[4 + x]));
        g_pcalls.push_back(r);
    }
    if (t.stub) return 0;
    if (!t.real) abort_case("a call to 0x" + [&] { char s[16]; snprintf(s, sizeof s, "%08X", t.addr); return std::string(s); }() + ", which has no host function");
    // the 5th argument on, where kept.cpp's run_at puts the interpreted code's r15 (pc_ssp - 64): its thunks take r4-r7
    // only, so kept code called with more arguments reads an empty frame there (a platform bug, reported in
    // Work/sf3pc/pc_tests_report.md); placed here so that the test measures the C
    u32 ksp = (pc_ssp & ~3u) - 64;
    for (int x = 0; x < 8; x++) wr32(ksp + 4 * x, (u32)v[4 + x]);
    g_in_kept++;
    u64 r = ((F12)t.real)(a, b, c, d, e, f, g, h, i, j, k, l);
    g_in_kept--;
    return r;
}
template <int K> u64 th(u64 a, u64 b, u64 c, u64 d, u64 e, u64 f, u64 g, u64 h, u64 i, u64 j, u64 k, u64 l)
{
    return th_run(K, a, b, c, d, e, f, g, h, i, j, k, l);
}
template <int... K> std::array<F12, sizeof...(K)> make_ths(std::integer_sequence<int, K...>) { return {{th<K>...}}; }
const std::array<F12, NTH> g_ths = make_ths(std::make_integer_sequence<int, NTH>{});

void *thunk_for(u32 addr, void *real, bool stub)
{
    u64 key = (u64)addr << 1 | (stub ? 1 : 0);
    auto it = g_th_of.find(key);
    int k;
    if (it != g_th_of.end()) k = it->second;
    else {
        if (g_nth == NTH) abort_case("more than 2048 call targets");
        k = g_nth++;
        g_th_of[key] = k;
        g_th[k] = {addr, real, stub};
    }
    g_th[k].real = real;
    return (void *)g_ths[k];
}

void *t_pcfn(u32 a, void *f)
{
    if (!g_running_pc) return f;
    u32 m = a & 0x1FFFFFFF, tg = slot_target(m) & 0x1FFFFFFF;
    if ((g_stubs.count(m) && m != g_fn) || (g_stubs.count(tg) && tg != g_fn)) return thunk_for(m, nullptr, true);
    if (inside(m)) return f;
    return thunk_for(m, f, false);
}

void t_enter(u32 addr)
{
    if (!g_running_pc) return;
    if (++g_pc_ticks > g_pc_budget) abort_case("step limit (C entries and loop passes)");
    if (addr && addr != g_fn && g_stubs.count(addr)) {
        char s[96];
        snprintf(s, sizeof s, "direct call of stubbed 0x%08X (no stub point in the unit's own C)", addr);
        abort_case(s);
    }
}

FILE *g_out;
const Case *g_cur;
volatile ULONGLONG g_case_t0;

void t_fatal(const char *msg)
{
    if (g_running_pc && !g_in_kept) abort_case(std::string("fatal: ") + msg);
    if (g_out && g_cur) { fprintf(g_out, "%s\tPC_DIED\tfatal: %s\n", g_cur->id.c_str(), msg); fflush(g_out); }
}

LONG WINAPI t_exception(EXCEPTION_POINTERS *e)
{
    if (g_out && g_cur) {
        fprintf(g_out, "%s\tPC_DIED\texception %08lX at %p (%s side)\n", g_cur->id.c_str(),
                (unsigned long)e->ExceptionRecord->ExceptionCode, e->ExceptionRecord->ExceptionAddress,
                g_side == ORIG ? "original" : g_side == PC ? "PC" : "test");
        fflush(g_out);
    }
    ExitProcess(4);
}

DWORD WINAPI watchdog(void *)
{
    for (;;) {
        Sleep(1000);
        ULONGLONG t0 = g_case_t0;
        if (t0 && GetTickCount64() - t0 > 60000 && g_out && g_cur) {
            fprintf(g_out, "%s\tPC_DIED\thang: no end after 60 s (%s side)\n", g_cur->id.c_str(),
                    g_side == ORIG ? "original" : g_side == PC ? "PC" : "test");
            fflush(g_out);
            ExitProcess(3);
        }
    }
}

// ---------------------------------------------------------------------------------------------------------------
// memory: the state's, back before each run

const State *g_st;
std::vector<u8> g_after[5];                               // the original's final bytes (the regions below)
std::map<u32, u8> g_after_sparse;                         // and in the RAM-like unmapped ranges (ramlike())
const u32 REG_AT[5] = {0x00200000, 0x06000000, 0x05C00000, 0x05E00000, 0x05A00000};
const u32 REG_N = 0x100000;

void restore(bool fresh)
{
    sh2::Memory &mem = sh2_memory();
    const std::vector<u8> *rams[2] = {&g_st->ram_l, &g_st->ram_h};
    for (int r = 0; r < 2; r++) {                         // page by page: the interpreter's decoded code follows
        u8 *h = sat_ptr(REG_AT[r]);
        const u8 *s = rams[r]->data();
        for (u32 o = 0; o < REG_N; o += 4096)
            if (fresh || memcmp(h + o, s + o, 4096)) { memcpy(h + o, s + o, 4096); mem.invalidate(REG_AT[r] + o, 4096); }
    }
    u8 *v1 = sat_ptr(0x05C00000), *v2 = sat_ptr(0x05E00000);
    memcpy(v1, g_st->vdp1.data(), 0x80000); memset(v1 + 0x80000, 0, 0x80000);
    memcpy(v2, g_st->vdp2.data(), 0x80000); memset(v2 + 0x80000, 0, 0x80000);
    memset(sat_ptr(0x05A00000), 0, REG_N);
    memcpy(g_cram, g_st->cram.data(), 0x1000);
    g_sparse.clear();
    memset(sat_ptr(PCSTACK_TOP - 0x10000), 0, 0x10000);
    pc_ssp = PCSTACK_TOP;
    if (fresh) mem.invalidate_all();
    if (!g_image.empty()) {
        memcpy(sat_ptr(g_lo), g_image.data(), g_image.size());
        mem.invalidate(g_lo, (u32)g_image.size());
    }
}

std::string hex(u32 v) { char s[16]; snprintf(s, sizeof s, "0x%X", v); return s; }
std::string val(u32 v) { return v == STACKVAL ? "stack" : hex(v); }
std::string call_str(const std::vector<Call> &cs, size_t k)
{
    if (k >= cs.size()) return "-";
    char s[16];
    snprintf(s, sizeof s, "%08X(", cs[k].target);
    std::string o = s;
    for (size_t i = 0; i < cs[k].v.size(); i++) o += (i ? ", " : "") + val(cs[k].v[i]);
    return o + ")";
}

// the first difference (funcdiff's detail()), or "" when the outcomes agree
std::string compare(bool void_, u32 mask, u32 r_o, u32 r_p)
{
    if (!void_ && (r_o & mask) != (r_p & mask)) return "result " + hex(r_o & mask) + " vs " + hex(r_p & mask);
    for (int r = 0; r < 5; r++) {
        const u8 *o = g_after[r].data(), *p = sat_ptr(REG_AT[r]);
        if (!memcmp(o, p, REG_N)) continue;
        u32 nbo = 0, nbp = 0, first = M32;
        for (u32 x = 0; x < REG_N; x++) {
            if (o[x] == p[x]) continue;
            u32 a = REG_AT[r] + x;
            if (in_frames(a)) continue;
            u32 w = x & ~3u;
            if (w + 4 <= REG_N) {
                u32 wo = (u32)o[w] << 24 | o[w + 1] << 16 | o[w + 2] << 8 | o[w + 3];
                u32 wp = (u32)p[w] << 24 | p[w + 1] << 16 | p[w + 2] << 8 | p[w + 3];
                if (is_stack(wo) && is_stack(wp)) continue;
            }
            if (first == M32) first = x;
            nbo++;
        }
        (void)nbp;
        if (first != M32) {
            char s[160];
            snprintf(s, sizeof s, "byte %08X: %u vs %u (%u bytes differ in this region)", REG_AT[r] + first, o[first],
                     sat_ptr(REG_AT[r])[first], nbo);
            return s;
        }
    }
    {
        std::map<u32, u8> pc;
        for (auto &e : g_sparse)
            if (ramlike(e.first)) pc[e.first] = e.second;
        std::set<u32> keys;
        for (auto &e : pc) keys.insert(e.first);
        for (auto &e : g_after_sparse) keys.insert(e.first);
        for (u32 a : keys) {
            u8 o = g_after_sparse.count(a) ? g_after_sparse[a] : 0, q = pc.count(a) ? pc[a] : 0;
            if (o == q) continue;
            char s[120];
            snprintf(s, sizeof s, "byte %08X: %u vs %u (outside the Saturn's memory: an invalid pointer's write)", a, o, q);
            return s;
        }
    }
    size_t n = g_oio.size() < g_pio.size() ? g_oio.size() : g_pio.size();
    for (size_t k = 0; k <= n; k++) {
        if (k == n) { if (g_oio.size() == g_pio.size()) break; }
        else if (g_oio[k].a == g_pio[k].a && g_oio[k].n == g_pio[k].n && fold(g_oio[k].v) == fold(g_pio[k].v)) continue;
        char s[200];
        auto w = [&](const std::vector<IoW> &v) {
            if (k >= v.size()) return std::string("-");
            char b[48]; snprintf(b, sizeof b, "%08X/%d=%s", v[k].a, v[k].n, val(fold(v[k].v)).c_str()); return std::string(b);
        };
        snprintf(s, sizeof s, "hardware write %zu: %s vs %s (%zu vs %zu writes)", k, w(g_oio).c_str(), w(g_pio).c_str(),
                 g_oio.size(), g_pio.size());
        return s;
    }
    size_t m = g_ocalls.size() < g_pcalls.size() ? g_ocalls.size() : g_pcalls.size();
    for (size_t k = 0; k <= m; k++) {
        if (k == m) { if (g_ocalls.size() == g_pcalls.size()) break; }
        else if (g_ocalls[k].target == g_pcalls[k].target && g_ocalls[k].v == g_pcalls[k].v) continue;
        return "call " + std::to_string(k) + ": " + call_str(g_ocalls, k) + " vs " + call_str(g_pcalls, k) + " (" +
               std::to_string(g_ocalls.size()) + " vs " + std::to_string(g_pcalls.size()) + " calls)";
    }
    return "";
}

// the C under test, ended early by abort_case(): the CRT's _setjmp with no frame, whose longjmp restores every callee-saved
// register (rbx, rsi, rdi, r12-r15, xmm6-xmm15) without unwinding the game's C frames (__builtin_longjmp restores only
// the frame and stack pointers: the registers run_case kept across the call came back as the aborted C left them)
F12 g_call_f;
u64 g_call_args[12];
volatile u64 g_call_ret;
__attribute__((noinline)) int call_guarded(void)
{
    if (_setjmp(g_jb, NULL) == 0) {
        g_call_ret = g_call_f(g_call_args[0], g_call_args[1], g_call_args[2], g_call_args[3], g_call_args[4],
                              g_call_args[5], g_call_args[6], g_call_args[7], g_call_args[8], g_call_args[9],
                              g_call_args[10], g_call_args[11]);
        return 0;
    }
    return 1;
}

// funcdiff --stack-fill: the 16 KB below the original's stack hold one 16-bit word, before both runs (what the
// original reads from slots it never set; the C has a fixed stand-in for those)
void stack_fill(void)
{
    if (g_stack_fill < 0) return;
    for (u32 a = g_sp - 0x4000; a < g_sp; a += 2) wr16(a, (u16)g_stack_fill);
    // the PC stack's top too: the Saturn build's frames lay in that window, so a local the C leaves unset (X005's
    // screen points behind the near plane) read the word there as the original's stale slot did; the PC's frames are
    // here (without the fill they read 0: reported as a PC issue, the C relying on unset locals)
    for (u32 a = PCSTACK_TOP - 0x10000; a < PCSTACK_TOP; a += 2) wr16(a, (u16)g_stack_fill);
}

void run_case(const Case &c, State &st, std::string &cur_state)
{
    g_cur = &c;
    g_case_t0 = GetTickCount64();
    auto out = [&](const char *status, const std::string &detail) {
        fprintf(g_out, "%s\t%s\t%s\n", c.id.c_str(), status, detail.c_str());
        fflush(g_out);
    };
    auto fit = g_fns.find(c.fn);
    auto cit = g_cfn.find(c.fn);
    if (fit == g_fns.end() || cit == g_cfn.end()) { out("NOFN", "no C for this address in the unit"); return; }
    const Fn &fn = fit->second;
    bool fresh = false;
    if (c.state != cur_state) {
        std::string why;
        if (!load_state(c.state, st, why)) { out("FOREIGN", "state: " + why); return; }
        cur_state = c.state;
        fresh = true;
        g_case_t0 = GetTickCount64();                     // the watchdog counts the runs, not the state's read
    }
    g_st = &st;
    const std::vector<u8> &ram = (c.fn >> 20) == 0x060 ? st.ram_h : st.ram_l;
    u32 off = c.fn & 0xFFFFF;
    if (off + 16 > ram.size() || memcmp(&ram[off], fn.orig, 16)) { out("FOREIGN", "another module's code at the address"); return; }

    // the stack (funcdiff): 0x060FF400, or below a buffer an argument points to in the master stack
    g_sp = 0x060FF400;
    for (size_t i = 0; i < c.args.size() && i < 4; i++)
        if (c.args[i] >= STACK_LO && c.args[i] < STACK_HI && ((c.args[i] - 0x420) & ~3u) < g_sp) g_sp = (c.args[i] - 0x420) & ~3u;
    bool is_stub = g_stubs.count(c.fn) != 0;
    bool void_ = fn.ret == "v";
    u32 mask = fn.ret == "u8" || fn.ret == "s8" ? 0xFF : fn.ret == "u16" || fn.ret == "s16" ? 0xFFFF : M32;
    u32 a4[4] = {0, 0, 0, 0}, stk[16];
    int nst = 0;
    for (size_t i = 0; i < c.args.size(); i++) {
        if (i < 4) a4[i] = c.args[i];
        else if (nst < 16) stk[nst++] = c.args[i];
    }

    // the original
    restore(fresh);
    for (auto &w : g_sets) bus_wr8(w.first, w.second);
    stack_fill();
    if (is_stub) sh2_memory().clear_hook(c.fn);
    sh2::Cpu &cpu = *g_ocpu;
    for (int i = 0; i < 16; i++) cpu.r[i] = st.r[i];
    cpu.gbr = st.gbr; cpu.vbr = st.vbr; cpu.mach = st.mach; cpu.macl = st.macl; cpu.set_sr(st.sr);
    pc_gbr_set(st.gbr);
    g_ocalls.clear(); g_oio.clear(); g_iolog = &g_oio;
    g_have_last = false; g_out_ret = 0; g_fn = c.fn; g_side = ORIG;
    // sh2emu.py's call(), traced
    for (int i = 0; i < 4; i++) cpu.r[4 + i] = a4[i];
    cpu.r[15] = g_sp;
    for (int i = nst - 1; i >= 0; i--) { cpu.r[15] -= 4; bus_wr32(cpu.r[15], stk[i]); }
    g_sp_low = cpu.r[15];
    cpu.pr = sh2::Cpu::MAGIC_RET;
    cpu.pc = c.fn;
    cpu.stop_pc = sh2::Cpu::MAGIC_RET;
    u64 s0 = cpu.steps;
    sh2::Stop stop = cpu.run_traced(ORIG_STEPS, otrace, nullptr);
    u64 osteps = cpu.steps - s0;
    u32 r_o = cpu.r[0];
    g_iolog = nullptr; g_side = NONE;
    if (stop != sh2::RETURNED) {
        if (is_stub) sh2_memory().set_hook(c.fn, stub_hook, (void *)(uintptr_t)c.fn, 1);
        out("ORIG_NORET", stop == sh2::BUDGET ? "step limit" : stop == sh2::ILLEGAL ? "illegal instruction" : stop == sh2::SLEEP ? "sleep" : "halted");
        g_case_t0 = 0;
        return;
    }
    for (int r = 0; r < 5; r++) memcpy(g_after[r].data(), sat_ptr(REG_AT[r]), REG_N);
    g_after_sparse.clear();
    for (auto &e : g_sparse)
        if (ramlike(e.first)) g_after_sparse[e.first] = e.second;
    // what the original did (shown with SAME: the runs did work): bytes of work RAM it changed
    u32 changed = 0;
    for (int r = 0; r < 2; r++) {
        const u8 *a = g_after[r].data(), *b = (r ? st.ram_h : st.ram_l).data();
        for (u32 o = 0; o < REG_N; o += 4096)
            if (memcmp(a + o, b + o, 4096))
                for (u32 x = o; x < o + 4096; x++) {
                    u32 ad = REG_AT[r] + x;
                    if (a[x] != b[x] && !in_frames(ad) && !(g_stack_fill >= 0 && ad >= g_sp - 0x4000 && ad < g_sp)) changed++;
                }
    }
    char work[160];
    snprintf(work, sizeof work, "steps=%llu calls=%zu io=%zu ram=%u", (unsigned long long)osteps, g_ocalls.size(),
             g_oio.size(), changed);

    // the PC's C (the function under test stays unstubbed, as in the original's run)
    restore(false);
    for (auto &w : g_sets) bus_wr8(w.first, w.second);
    stack_fill();
    pc_gbr_set(st.gbr);
    pc_sr_set(st.sr);
    unit_data_reset(g_unit);
    g_pcalls.clear(); g_pio.clear(); g_iolog = &g_pio;
    g_pc_ticks = 0;
    g_pc_budget = osteps * 4 + 1000000;
    g_in_kept = 0;
    u64 args[12] = {};
    for (size_t i = 0; i < c.args.size() && i < 12; i++) {
        u32 v = c.args[i];                                // extended as the C declares the parameter (a PC caller's way)
        char e = i < fn.ext.size() ? fn.ext[i] : 'w';
        args[i] = e == 'b' ? (v & 0xFF) : e == 'B' ? (u32)(s32)(s8)v : e == 'h' ? (v & 0xFFFF) : e == 'H' ? (u32)(s32)(s16)v : v;
    }
    g_call_f = (F12)cit->second;
    memcpy(g_call_args, args, sizeof args);
    g_call_ret = 0;
    g_side = PC;
    g_running_pc = true;
    if (call_guarded() == 0) {
        u64 r_p = g_call_ret;
        g_running_pc = false;
        g_side = NONE;
        g_iolog = nullptr;
        std::string d = compare(void_, mask, r_o, (u32)r_p);
        if (getenv("SF3PC_FD_VERBOSE")) {               // both sides' calls out and hardware writes (stderr)
            fprintf(stderr, "case %s: r0 %08X / %08X\n", c.id.c_str(), r_o, (u32)r_p);
            for (size_t k = 0; k < g_ocalls.size() || k < g_pcalls.size(); k++)
                fprintf(stderr, "  call %zu: %s | %s\n", k, call_str(g_ocalls, k).c_str(), call_str(g_pcalls, k).c_str());
            for (size_t k = 0; (k < g_oio.size() || k < g_pio.size()) && k < 64; k++) {
                auto w = [&](const std::vector<IoW> &v) {
                    if (k >= v.size()) return std::string("-");
                    char b[48]; snprintf(b, sizeof b, "%08X/%d=%08X", v[k].a, v[k].n, v[k].v); return std::string(b);
                };
                fprintf(stderr, "  io %zu: %s | %s\n", k, w(g_oio).c_str(), w(g_pio).c_str());
            }
        }
        if (d.empty()) out("SAME", work);
        else out("DIFF", d);
    } else {
        g_running_pc = false;
        g_side = NONE;
        g_iolog = nullptr;
        out("PC_ABORT", g_abort);
    }
    if (is_stub) sh2_memory().set_hook(c.fn, stub_hook, (void *)(uintptr_t)c.fn, 1);
    g_case_t0 = 0;
}

std::vector<std::string> split(const std::string &s)
{
    std::vector<std::string> o;
    size_t i = 0;
    while (i < s.size()) {
        while (i < s.size() && (s[i] == ' ' || s[i] == '\t')) i++;
        size_t j = i;
        while (j < s.size() && s[j] != ' ' && s[j] != '\t') j++;
        if (j > i) o.push_back(s.substr(i, j - i));
        i = j;
    }
    return o;
}

int g_argc;
char **g_argv;
int g_rc;

int fd_run(void)
{
    const char *job = g_argv[2], *outp = g_argv[3], *disc = g_argv[4];
    size_t from = 0;
    for (int i = 5; i + 1 < g_argc; i++)
        if (!strcmp(g_argv[i], "--from")) from = strtoul(g_argv[i + 1], 0, 10);
    FILE *jf = fopen(job, "r");
    if (!jf) { fprintf(stderr, "funcdiff: cannot read %s\n", job); return 2; }
    char line[8192];
    while (fgets(line, sizeof line, jf)) {
        std::string ln(line);
        while (!ln.empty() && (ln.back() == '\n' || ln.back() == '\r')) ln.pop_back();
        std::string path;
        size_t bar = ln.find(" | ");
        if (bar != std::string::npos) { path = ln.substr(bar + 3); ln = ln.substr(0, bar); }
        std::vector<std::string> t = split(ln);
        if (t.empty() || t[0][0] == '#') continue;
        auto H = [](const std::string &x) { return (u32)strtoul(x.c_str(), 0, 16); };
        if (t[0] == "unit") g_unit_name = t[1];
        else if (t[0] == "helpers") { g_help_lo = H(t[1]); g_help_hi = H(t[2]); }
        else if (t[0] == "stub") g_stubs.insert(H(t[1]));
        else if (t[0] == "nargs") g_nargs[H(t[1])] = {atoi(t[2].c_str()), atoi(t[3].c_str())};
        else if (t[0] == "swap") g_swap.push_back({H(t[1]), H(t[2])});
        else if (t[0] == "nargs_default") g_nargs_default = atoi(t[1].c_str());
        else if (t[0] == "stackfill") g_stack_fill = (int)H(t[1]);
        else if (t[0] == "cd_answers") g_cd_answers = true;
        else if (t[0] == "image") {
            FILE *imf = fopen(path.c_str(), "rb");
            if (!imf) { fprintf(stderr, "funcdiff: cannot read %s\n", path.c_str()); return 2; }
            u32 off = H(t[1]), n = H(t[2]);
            g_image.resize(n);
            fseek(imf, (long)off, SEEK_SET);
            if (fread(g_image.data(), 1, n, imf) != n) { fprintf(stderr, "funcdiff: %s is short\n", path.c_str()); return 2; }
            fclose(imf);
        }
        else if (t[0] == "set")
            for (size_t i = 0; 2 * i + 1 < t[2].size(); i++) g_sets.push_back({H(t[1]) + (u32)i, (u8)strtoul(t[2].substr(2 * i, 2).c_str(), 0, 16)});
        else if (t[0] == "fn") {
            Fn f{H(t[1]), t[2], atoi(t[3].c_str()), {}, t.size() > 5 && t[5] != "-" ? t[5] : ""};
            for (int i = 0; i < 16; i++) f.orig[i] = (u8)strtoul(t[4].substr(2 * i, 2).c_str(), 0, 16);
            g_fns[f.addr] = f;
        } else if (t[0] == "case") {
            Case c{t[1], H(t[2]), {}, path};
            int n = atoi(t[3].c_str());
            for (int i = 0; i < n; i++) c.args.push_back(H(t[4 + i]));
            g_cases.push_back(c);
        }
    }
    fclose(jf);
    char why[512];
    if (!mem_init(why, sizeof why)) { fprintf(stderr, "funcdiff: %s\n", why); return 2; }
    if (!disc_open(disc, why, sizeof why)) { fprintf(stderr, "funcdiff: %s\n", why); return 2; }
    slave_init();
    sched_init();
    disp_init();
    for (int k = 0; k < pc_units_n; k++)
        if (g_unit_name == pc_units[k].name) g_unit = k;
    if (g_unit < 0) { fprintf(stderr, "funcdiff: no unit %s in this build\n", g_unit_name.c_str()); return 2; }
    const PcUnit &u = pc_units[g_unit];
    g_lo = u.base & 0x1FFFFFFF;
    g_hi = g_lo + (u.size ? u.size : 0x100000);
    for (int i = 0; i < *u.disp_n; i++) g_cfn[u.disp[i].a & 0x1FFFFFFF] = u.disp[i].f;
    {
        std::unordered_map<u32, void *> orig_c = g_cfn;
        for (auto &sw : g_swap)
            if (orig_c.count(sw.second)) g_cfn[sw.first] = orig_c[sw.second];
    }
    disp_test_resident_only(g_unit);
    g_test_io_rd = t_io_rd;
    g_test_io_wr = t_io_wr;
    g_test_frozen = true;
    g_test_enter = t_enter;
    g_test_fatal = t_fatal;
    g_test_pcfn = t_pcfn;
    for (u32 s : g_stubs) sh2_memory().set_hook(s, stub_hook, (void *)(uintptr_t)s, 1);
    g_ocpu = new sh2::Cpu(sh2_memory(), g_tbus, 0);
    if (const char *t = getenv("SF3PC_FD_WATCH")) g_watch = (u32)strtoul(t, 0, 16);
    if (const char *t = getenv("SF3PC_FD_TRACE")) {
        g_dbg_lo = (u32)strtoul(t, 0, 16);
        const char *d = strchr(t, '-');
        g_dbg_hi = d ? (u32)strtoul(d + 1, 0, 16) : g_dbg_lo + 2;
    }
    for (auto &v : g_after) v.resize(REG_N);
    g_out = fopen(outp, "a");
    if (!g_out) { fprintf(stderr, "funcdiff: cannot write %s\n", outp); return 2; }
    SetUnhandledExceptionFilter(t_exception);
    CreateThread(NULL, 0, watchdog, NULL, 0, NULL);
    State st;
    std::string cur_state;
    for (size_t i = from; i < g_cases.size(); i++) run_case(g_cases[i], st, cur_state);
    g_cur = nullptr;
    fclose(g_out);
    return 0;
}

DWORD WINAPI fd_thread(void *) { g_rc = fd_run(); return 0; }

int (*g_prev_main)(int, char **);

int fd_main(int argc, char **argv)
{
    if (argc < 2 || strcmp(argv[1], "--funcdiff")) return g_prev_main ? g_prev_main(argc, argv) : -1;
    if (argc < 5) { fprintf(stderr, "usage: sf3pc64 --funcdiff JOB OUT DISC.cue [--from N]\n"); return 2; }
    g_argc = argc; g_argv = argv;
    setvbuf(stdout, NULL, _IONBF, 0);
    // the game's C and the interpreter nest deeply: a large stack, as main.cpp's game thread has
    HANDLE t = CreateThread(NULL, 32u << 20, fd_thread, NULL, STACK_SIZE_PARAM_IS_A_RESERVATION, NULL);
    if (!t) { fprintf(stderr, "funcdiff: no thread\n"); return 2; }
    WaitForSingleObject(t, INFINITE);
    return g_rc;
}

struct Reg { Reg() { g_prev_main = g_test_main; g_test_main = fd_main; } } g_reg;

} // namespace
