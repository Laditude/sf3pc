// The BIOS's services the game calls, the interrupt entry, and 1ST's hand-written pieces the C calls by address (PC P0).
//
// The BIOS isn't part of the PC build (nothing of it ships). The game reaches it through the routine pointers the
// BIOS leaves in work RAM (0x06000200-0x0600037F) and through the CPU's vector table (VBR 0x06000000); the platform
// writes its own addresses there (0x06000600 + 4n for routine n, 0x06000800 + 4v as vector v's default) and registers
// a host function for each. Only what the game uses is done (docs/PC_NATIVE.md, the P0 inventory).
#include "sat.h"
#include "snapshot.h"
#include "rt_helpers.h"
#include <cstdio>
#include <cstring>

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
// the SCU mask changed (rt_helpers.h, proven against 1ST's copy 0x0602137C): its copy at 0x06000348 and the register,
// the A-bus interrupt acknowledged when the halfword (and | or) is not negative; what the new mask lets through is
// delivered after both, as the original's interrupts wait for its last instruction (the old level back)
static void sys_chgscuim(u32 andm, u32 orm)
{
    rt::ScuMask m = rt::chgscuim(rd32(0x06000348), andm, orm);
    wr32(0x06000348, m.copy);
    wr32(0x25FE00A0, m.copy & 0xBFFF);
    if (m.ack) pc_io_wr32(0x25FE00A8, 1);
    irq_check();
}
static s32 sys_tassem(u32 n) { u32 a = 0x06000B00 + (n & 0xFF); u8 v = rd8(a); wr8(a, 1); return v ? 0 : 1; }
static void sys_clrsem(u32 n) { wr8(0x06000B00 + (n & 0xFF), 0); }
// The BIOS's reset (0x0600026C): the Saturn's system menu, from which the disc boots again. 1ST calls it from its frame
// interrupt for A+B+C+Start where no scene has armed the game's own reset (0x060214C8 empty: the title, the opening
// films, and all four still held when the frame interrupt reads the pad again after a soft reset) and for the CD's
// disc-changed bit, and from main for GFS's error -23 at the boot (the lid open: no disc to read).
// The PC has no system menu. (SR1, the owner, 10 Dec 2026: "Going to BIOS screen isn't default behaviour, it should go
// to the 'Press Start' menu.") From an interrupt the PC takes the game's own soft reset as a released reset does: the
// "after a soft reset" byte 0x060214D0 set (the frame interrupt sets it before it calls the scene's function) and 1ST's
// s1st_restart (0x06011684, where this program's image has it), which ends in 1ST's entry (entry_again below): X002's
// main loop then skips the logo and the opening films and the title comes up ("Press Start"; Start still held: the
// newest save, as after any soft reset). Outside an interrupt (GFS at the boot) there is no title to go back to: a
// fatal stop, as before the soft reset was done.
void restart_from_bios(void);                            // main.cpp: counted and said
static void sys_reset(void)
{
    bool sched_in_irq(void);
    if (!sched_in_irq())
        fatal("the game called the BIOS's reset (0x0600026C) outside an interrupt (GFS: the disc could not be read, "
              "error -23)");
    restart_from_bios();
    wr8(0x060214D0, 1);
    ((void (*)(void))pc_fn(img_fn(0x06011684)))();     // 1ST's s1st_restart: never returns (1ST's entry)
    fatal("1ST's s1st_restart (0x06011684) returned");
}
// 1ST's entry (0x06004000, hand-written; the platform runs it at the start): the game's own soft reset jumps there
// (1ST's s1st_restart, 0x06011684). main.cpp leaves the running game's frames and runs the entry again
[[noreturn]] void game_restart(void);
static void entry_again(void) { game_restart(); }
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
        if (g_uint[v]) irq_call((void (*)(void))pc_fn(g_uint[v]), level);
        return;
    }
    // 1ST's interrupt stubs (hand-written, 0x060213AC-): the handler registered for the vector, at level 15
    if (h >= 0x06021364 && h < 0x06021480) {
        u32 r = rd32(0x06029CB0 + 4 * (u32)v);
        if (r) irq_call((void (*)(void))pc_fn(r), 15);
        return;
    }
    irq_call((void (*)(void))pc_fn(h), level);
}

// ---- 1ST's interrupt stubs (hand-written; the vector table points at them, and code that fetches a vector calls
// them): stub v calls the handler registered for vector v (0x06029CB0 + 4v) at level 15 ----
template <int V> static void zsys_stub(void)
{
    u32 r = rd32(0x06029CB0 + 4 * V);
    if (r) irq_call((void (*)(void))pc_fn(r), 15);
}
template <int... V> struct Stubs { static constexpr hostfn t[] = {zsys_stub<V>...}; };
template <int N, int... V> struct MakeStubs : MakeStubs<N - 1, N - 1, V...> {};
template <int... V> struct MakeStubs<0, V...> : Stubs<V...> {};

// ---- 1ST's hand-written runtime helpers the C calls by address (0x06020C6C-0x0602118F): the hot ones as host code
// proven against the original bytes (rt_helpers.h, p0/tests/rt_check.py); the rest (and the memory helpers on
// registers or overlapping ranges) run from the disc's bytes in the SH-2 interpreter (kept.cpp). Each host version
// adds about the original's instruction count to the clock. P0's versions differed at the edges (0x06020D3C logical
// with the count masked, 0x06021024 giving 0 for a zero divisor) ----
extern "C" u32 pc_cyc_pending;
u32 kept_call(u32 addr, u32 a, u32 b, u32 c, u32 d, u32 e = 0, u32 f = 0, u32 g = 0, u32 h = 0);        // kept.cpp
static u32 rt_shl(u32 v, u32 n) { pc_cyc_pending += 6; return rt::shl(v, n); }
static u32 rt_ashr(u32 v, u32 n) { pc_cyc_pending += 8; return rt::ashr(v, n); }
static u32 rt_sdiv(u32 a, u32 b) { pc_cyc_pending += 74; return rt::sdiv(a, b); }
static u32 rt_udiv(u32 a, u32 b) { pc_cyc_pending += 68; return rt::udiv(a, b); }

// [a, a + n) inside one host buffer of plain memory
static bool plain_range(u32 a, u32 n)
{
    u32 last = a + n - 1;
    if (last < a || !mem_mapped(a) || !mem_mapped(last)) return false;   // (M2 maps no table bit for unmapped MBs)
    for (u32 mb = a >> 20; mb <= last >> 20; mb++)
        if (is_io(mb << 20) || pc_memmap[mb] != pc_memmap[a >> 20]) return false;
    return true;
}

// --pc-vacated-watch (vacated.cpp, test only): the ranges a host-run memset / memcpy touches, noted for its caller (a game function
// calling 1ST's helper; from kept code the interpreter's accesses are noted instead, as the original's bytes run)
void vw_c_range(u32 a, u32 n, bool wr, const void *ra);

// 0x06020EB4 memset(dst, c, n): n taken signed (none at or below 0), the byte c; returns dst
static u32 rt_memset(u32 dst, u32 c, u32 n)
{
    if ((s32)n <= 0) { pc_cyc_pending += 8; return dst; }
    if (!plain_range(dst, n)) return kept_call(img_fn(0x06020EB4), dst, c, n, 0);
    if (g_vw_on) vw_c_range(dst, n, true, __builtin_return_address(0));
    rt::memset_host(sat_ptr(dst), dst, c, n);
    void code_written(u32 a, u32 n);                         // slave.cpp
    code_written(dst, n);
    pc_cyc_pending += 16 + n / 2;
    return dst;
}

// 0x06020F08 memcpy(dst, src, n): n signed; returns dst. Overlapping ranges (where its word steps show) run the original
static u32 rt_memcpy(u32 dst, u32 src, u32 n)
{
    if ((s32)n <= 0) { pc_cyc_pending += 10; return dst; }
    bool overlap = dst < src + n && src < dst + n;
    if (overlap || !plain_range(dst, n) || !plain_range(src, n)) return kept_call(img_fn(0x06020F08), dst, src, n, 0);
    if (g_vw_on) { vw_c_range(src, n, false, __builtin_return_address(0)); vw_c_range(dst, n, true, __builtin_return_address(0)); }
    rt::memcpy_host(sat_ptr(dst), sat_ptr(src), dst, n);
    void code_written(u32 a, u32 n);
    code_written(dst, n);
    pc_cyc_pending += 20 + n;
    return dst;
}

// (--pc-vacated-watch: dispatch.cpp's disp_where) about where the platform's code starts: this file's object is the first platform
// object in the link, after the units'; the lowest of its functions' addresses
const void *bios_first_code(void)
{
    const void *f[] = {(const void *)&rt_shl, (const void *)&rt_ashr, (const void *)&rt_sdiv, (const void *)&rt_udiv,
                       (const void *)&rt_memset, (const void *)&rt_memcpy, (const void *)&plain_range, (const void *)&bios_init,
                       (const void *)&sys_chgscuim};
    const void *lo = f[0];
    for (const void *p : f) if (p < lo) lo = p;
    return lo;
}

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
    // (P6: where the program's image has them; a built image's 1ST is laid out afresh and its old places hold other
    // code: 0x0602137C, C since SF3Sync's pc-ground-1, moved, and a hook left at the old address ran in its stead)
    disp_hle(0x06004000, (hostfn)entry_again, "1ST's entry (hand-written): the game's soft reset");
    disp_hle(img_fn(0x0602137C), (hostfn)sys_chgscuim, "1ST: SCU mask changed (hand-written)");
    disp_hle(img_fn(0x06020C6C), (hostfn)rt_shl, "1ST runtime: shift left");
    disp_hle(img_fn(0x06020D3C), (hostfn)rt_ashr, "1ST runtime: arithmetic shift right");
    disp_hle(img_fn(0x06020E14), (hostfn)rt_sdiv, "1ST runtime: signed divide");
    disp_hle(img_fn(0x06021024), (hostfn)rt_udiv, "1ST runtime: unsigned divide");
    disp_hle(img_fn(0x06020EB4), (hostfn)rt_memset, "1ST runtime: memset");
    disp_hle(img_fn(0x06020F08), (hostfn)rt_memcpy, "1ST runtime: memcpy");
    void bup_register(void);                    // bup.cpp: the backup library (BUP_Init at 0x06000358)
    bup_register();
}

// (PC saves, snapshot.cpp) the handlers given to SYS_SETUINT
void bios_snap(SnapIO &io) { io.arr(g_uint); }
