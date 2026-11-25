// The BIOS's services the game calls, the interrupt entry, and 1ST's hand-written pieces the C calls by address (PC P0).
//
// The BIOS isn't part of the PC build (nothing of it ships). The game reaches it through the routine pointers the
// BIOS leaves in work RAM (0x06000200-0x0600037F) and through the CPU's vector table (VBR 0x06000000); the platform
// writes its own addresses there (0x06000600 + 4n for routine n, 0x06000800 + 4v as vector v's default) and registers
// a host function for each. Only what the game uses is done (docs/PC_NATIVE.md, the P0 inventory).
#include "sat.h"
#include <cstdio>

void irq_call(void (*h)(void), int level);              // sched.cpp
static u32 g_uint[128];                                  // handlers given to SYS_SETUINT, per vector

#define VEC(v)       (0x06000000u + 4u * (u32)(v))
#define DEFAULT(v)   (0x06000800u + 4u * (u32)(v))

// ---- the routines ----
static void sys_setsint(s32 n, u32 h) { wr32(VEC(n & 127), h ? h : DEFAULT(n & 127)); }
static u32 sys_getsint(s32 n) { return rd32(VEC(n & 127)); }
static void sys_setuint(s32 n, u32 h) { g_uint[n & 127] = h; wr32(VEC(n & 127), DEFAULT(n & 127)); }
static u32 sys_getuint(s32 n) { return g_uint[n & 127]; }
static void sys_chgsysck(u32 mode) { wr32(0x06000324, mode); }
static void sys_setscuim(u32 m) { wr32(0x06000348, m); scu_ims_set(m); }
// the SCU mask changed: its copy at 0x06000348 and the register; the A-bus interrupt acknowledged when the
// halfword (and | or) is not negative (as 1ST's own copy of this routine, 0x0602137C, does it)
static void sys_chgscuim(u32 andm, u32 orm)
{
    sys_setscuim((rd32(0x06000348) & andm) | orm);
    if ((s16)(andm | orm) >= 0) pc_io_wr32(0x25FE00A8, 1);
}
static s32 sys_tassem(u32 n) { u32 a = 0x06000B00 + (n & 0xFF); u8 v = rd8(a); wr8(a, 1); return v ? 0 : 1; }
static void sys_clrsem(u32 n) { wr8(0x06000B00 + (n & 0xFF), 0); }
static void sys_reset(void) { fatal("the game called the BIOS's reset (back to the system menu)"); }
static void sys_unknown_280(u32 a) { printf("sf3pc: BIOS routine 0x06000280 (0x%08X): not done\n", a); }

struct Routine { u32 slot; hostfn f; const char *name; };
static const Routine ROUTINES[] = {
    {0x06000300, (hostfn)sys_setsint, "SYS_SETSINT"},
    {0x06000304, (hostfn)sys_getsint, "SYS_GETSINT"},
    {0x06000310, (hostfn)sys_setuint, "SYS_SETUINT"},
    {0x06000314, (hostfn)sys_getuint, "SYS_GETUINT"},
    {0x06000320, (hostfn)sys_chgsysck, "SYS_CHGSYSCK"},
    {0x06000330, (hostfn)sys_tassem, "SYS_TASSEM"},
    {0x06000334, (hostfn)sys_clrsem, "SYS_CLRSEM"},
    {0x06000340, (hostfn)sys_setscuim, "SYS_SETSCUIM"},
    {0x06000344, (hostfn)sys_chgscuim, "SYS_CHGSCUIM"},
    {0x0600026C, (hostfn)sys_reset, "BIOS reset"},
    {0x06000280, (hostfn)sys_unknown_280, "BIOS 0x280"},
};

// ---- the interrupt entry: vector v's handler as the vector table has it ----
static int g_default_v;
static void default_irq(void) { /* a vector the game never set: the BIOS's handler returns */ }

void deliver(int v, int level)
{
    u32 h = rd32(VEC(v));
    if (h == DEFAULT(v)) {
        if (g_uint[v]) irq_call((void (*)(void))pc_fn((void *)(uintptr_t)g_uint[v]), level);
        return;
    }
    // 1ST's interrupt stubs (hand-written, 0x060213AC-): the handler registered for the vector, at level 15
    if (h >= 0x06021364 && h < 0x06021480) {
        u32 r = rd32(0x06029CB0 + 4 * (u32)v);
        if (r) irq_call((void (*)(void))pc_fn((void *)(uintptr_t)r), 15);
        return;
    }
    irq_call((void (*)(void))pc_fn((void *)(uintptr_t)h), level);
}

// ---- 1ST's interrupt stubs (hand-written; the vector table points at them, and code that fetches a vector calls
// them): stub v calls the handler registered for vector v (0x06029CB0 + 4v) at level 15 ----
template <int V> static void zsys_stub(void)
{
    u32 r = rd32(0x06029CB0 + 4 * V);
    if (r) irq_call((void (*)(void))pc_fn((void *)(uintptr_t)r), 15);
}
template <int... V> struct Stubs { static constexpr hostfn t[] = {zsys_stub<V>...}; };
template <int N, int... V> struct MakeStubs : MakeStubs<N - 1, N - 1, V...> {};
template <int... V> struct MakeStubs<0, V...> : Stubs<V...> {};

// ---- 1ST's hand-written helpers the C calls by address (the compiler's runtime) ----
static u32 shr_u(u32 v, s32 n) { return v >> (n & 31); }
static s32 div_s(s32 a, s32 b) { return b ? (a == (s32)0x80000000 && b == -1 ? a : a / b) : 0; }
static u32 div_u(u32 a, u32 b) { return b ? a / b : 0; }

void bios_init(void)
{
    for (int i = 0; i < (int)(sizeof ROUTINES / sizeof ROUTINES[0]); i++) {
        u32 host = 0x06000600 + 4 * (u32)i;
        wr32(ROUTINES[i].slot, host);
        disp_hle(host, ROUTINES[i].f, ROUTINES[i].name);
    }
    wr32(0x06000348, 0xFFFFFFFF);                // the SCU mask's copy: everything masked
    for (int v = 0; v < 128; v++) {
        wr32(VEC(v), DEFAULT(v));
        disp_hle(DEFAULT(v), default_irq, "BIOS default interrupt");
    }
    (void)g_default_v;
    for (int v = 0; v < 128; v++) {                  // 1ST's stub per vector (its table at 0x0602101C; 1ST is loaded)
        u32 st = rd32(0x0602101C + 4 * (u32)v);
        if (st >= 0x06021364 && st < 0x06021480) disp_hle(st, MakeStubs<128>::t[v], "1ST interrupt stub");
    }
    disp_hle(0x0602137C, (hostfn)sys_chgscuim, "1ST: SCU mask changed (hand-written)");
    disp_hle(0x06020D3C, (hostfn)shr_u, "compiler: unsigned shift right");
    disp_hle(0x06020E14, (hostfn)div_s, "compiler: signed divide");
    disp_hle(0x06021024, (hostfn)div_u, "compiler: unsigned divide");
}
