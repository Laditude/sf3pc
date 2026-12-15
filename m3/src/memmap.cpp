// The Saturn's address space in a 64-bit process (route M3, docs/PC_NATIVE.md section 9): the same accessors as M2, at a base.
//
// Nothing is mapped at a fixed host address. Each Saturn range is one host buffer, put wherever the system gives it;
// pc_memmap holds, per MB of Saturn address, the host buffer's address minus the MB's Saturn address (a 64-bit word),
// so host = pc_memmap[a >> 20] + a for every access of the game's C (m3/tools/ir_m3.py's helpers) and the platform
// (sat_ptr). Bit 0 marks the Saturn's registers (accesses go to io.cpp). The cached address and the cache-through
// mirror (0x2xxxxxxx) of a RAM are two table words pointing at the same buffer, so they are one RAM, as on the Saturn
// (M2 needed two views of a page-file section for this, and lost RAM-L's cached address to WOW64).
//
// Every MB that isn't the Saturn's memory is marked as registers: a stray access is reported by io.cpp instead of
// reaching host memory.
//
// The PC stack: the game's C keeps its stack slots that escape (their address is taken: arrays, structures, locals
// passed by pointer) in Saturn address space, because a game pointer is a 32-bit Saturn address. ir_m3.py gives them
// a frame on this stack (pc_ssp, growing down) at the function's entry and frees it at each return. Its range,
// 0x0F000000-0x0F0FFFFF (and the mirror 0x2F000000), is outside the SH-2's external space (0x00000000-0x07FFFFFF), so
// it can't clash with anything the game addresses. (M2 used the host stack: its addresses were 32-bit too.)
#include "sat.h"
#include "addrplan.h"
#include <vector>
#include <cstdio>
#include <cstdlib>
#include <cstring>

extern "C" uintptr_t pc_memmap[4096];
uintptr_t pc_memmap[4096];
extern "C" u32 pc_ssp;
u32 pc_ssp;                                   // the PC stack's pointer (a Saturn address)

bool g_ramcart = true;                        // --ram-cart 0|1 (test): the 4 MB RAM cartridge and the PC extension region

// The PC stack: 16 MB (was 1 MB), 0x0F000000-0x0FFFFFFF. Its lowest 64 KB are a guard, inaccessible, so an overflow
// faults at once (with a message from the handler below) and costs nothing per call.
// (CR1 item 6f) the stack grows down from 0x10000000, where the PC function addresses start (m3/build.py PCFN_REGION): those are
// dispatch values (p0/src/dispatch.cpp), never memory, so the stack's top and the function space don't overlap
#define PC_STACK_BASE  0x0F000000u
#define PC_STACK_SIZE  0x01000000u
#define PC_STACK_GUARD 0x10000u
#ifdef _WIN32
#include <windows.h>
#else
#include <sys/mman.h>
#endif

static u8 *g_stack_host;                       // the stack's host buffer (its lowest PC_STACK_GUARD bytes are inaccessible)

// (13 Dec 2026, PC saves: p0/src/snapshot.cpp) Fixed addresses. A whole-game save copies the game thread's own stack, and
// the game's C keeps host addresses there and in its registers (pc_memmap's words plus a Saturn address, hoisted out of
// loops), so a save made in one run is right in the next only if every host buffer is where it was: each Saturn range's
// buffer at FIXED_BASE + its Saturn address (cached form; the cartridge and the extension region at their cached aliases,
// the units' data blocks at their own), the game thread's native stack above them (mem_game_stack), all in one
// reservation of 1 GB of addresses. Refused (taken: never seen), the old way: each buffer wherever the system puts it,
// and no PC saves this run (mem_fixed false).
static const uintptr_t FIXED_BASE = 0x00003A0000000000ull;
static const size_t FIXED_SIZE = 0x40000000u;
static const u32 GAME_STACK_AT = 0x30000000u;  // the native stack: 1 MB the restore's own (snapshot.cpp), then the game's 32 MB
static const u32 GAME_STACK_SIZE = 0x02100000u;
static u8 *g_fixed;

static void fixed_reserve(void)
{
#ifdef _WIN32
    void *p = VirtualAlloc((void *)FIXED_BASE, FIXED_SIZE, MEM_RESERVE, PAGE_NOACCESS);
    if (p && p != (void *)FIXED_BASE) { VirtualFree(p, 0, MEM_RELEASE); p = 0; }
    g_fixed = (u8 *)p;
#else
    void *p = mmap((void *)FIXED_BASE, FIXED_SIZE, PROT_NONE, MAP_PRIVATE | MAP_ANONYMOUS | MAP_NORESERVE, -1, 0);
    if (p == MAP_FAILED) p = 0;
    if (p && p != (void *)FIXED_BASE) { munmap(p, FIXED_SIZE); p = 0; }
    g_fixed = (u8 *)p;
#endif
    if (!g_fixed) fprintf(stderr, "sf3pc: the fixed address range (0x%llX) is taken: PC saves are off this run\n", (unsigned long long)FIXED_BASE);
}

// a range of the reservation made memory (zeroed), or null
static u8 *fixed_commit(u32 at, u32 size)
{
    if (!g_fixed || (u64)at + size > FIXED_SIZE) return 0;
#ifdef _WIN32
    return (u8 *)VirtualAlloc(g_fixed + at, size, MEM_COMMIT, PAGE_READWRITE);
#else
    return mprotect(g_fixed + at, size, PROT_READ | PROT_WRITE) == 0 ? g_fixed + at : 0;
#endif
}

bool mem_fixed(void) { return g_fixed != 0; }
uintptr_t mem_fixed_base(void) { return (uintptr_t)g_fixed; }

void *mem_game_stack(size_t *size)
{
    static u8 *s;
    if (!s && g_fixed) s = fixed_commit(GAME_STACK_AT, GAME_STACK_SIZE);
    *size = s ? GAME_STACK_SIZE : 0;
    return s;
}

static void *stack_alloc(u32 size)             // zeroed, page-aligned
{
#ifdef _WIN32
    return VirtualAlloc(0, size, MEM_RESERVE | MEM_COMMIT, PAGE_READWRITE);
#else
    void *p = mmap(0, size, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
    return p == MAP_FAILED ? 0 : p;
#endif
}

static bool stack_guard(u8 *host)
{
#ifdef _WIN32
    DWORD old;
    return VirtualProtect(host, PC_STACK_GUARD, PAGE_NOACCESS, &old) != 0;
#else
    return mprotect(host, PC_STACK_GUARD, PROT_NONE) == 0;
#endif
}

static bool in_guard(const void *a)
{
    return g_stack_host && (const u8 *)a >= g_stack_host && (const u8 *)a < g_stack_host + PC_STACK_GUARD;
}

// the lowest word the game touched (the stack starts zeroed): bytes used of the usable size
static void stack_report(void)
{
    if (!g_stack_host) return;
    const u32 *w = (const u32 *)(g_stack_host + PC_STACK_GUARD);
    u32 n = (PC_STACK_SIZE - PC_STACK_GUARD) / 4, i = 0;
    while (i < n && !w[i]) i++;
    u32 used = (n - i) * 4, tot = PC_STACK_SIZE - PC_STACK_GUARD;
    fprintf(stderr, "pc stack: %u KB used of %u KB (high-water mark; guard %u KB below)\n", (used + 1023) >> 10, tot >> 10,
            PC_STACK_GUARD >> 10);
}

#ifdef _WIN32
static LONG WINAPI stack_fault(EXCEPTION_POINTERS *e)
{
    if (e->ExceptionRecord->ExceptionCode == EXCEPTION_ACCESS_VIOLATION && e->ExceptionRecord->NumberParameters >= 2 &&
        in_guard((const void *)e->ExceptionRecord->ExceptionInformation[1]))
        fprintf(stderr, "sf3pc: PC STACK OVERFLOW: the game's escaping stack slots passed the bottom of the %u MB PC stack "
                "(0x%08X); memmap.cpp PC_STACK_SIZE\n", PC_STACK_SIZE >> 20, PC_STACK_BASE);
    return EXCEPTION_CONTINUE_SEARCH;
}
#endif

struct Region { const char *name; u32 cached, uncached, size; bool io; u8 *host; bool cart; };
static Region REGIONS[] = {
    {"work RAM-L", 0x00200000, 0x20200000, 0x100000, false, 0, false},
    {"work RAM-H", 0x06000000, 0x26000000, 0x100000, false, 0, false},
    {"sound RAM", 0x05A00000, 0x25A00000, 0x100000, false, 0, false},
    {"VDP1 VRAM + frame buffer", 0x05C00000, 0x25C00000, 0x100000, false, 0, false},
    {"VDP2 VRAM", 0x05E00000, 0x25E00000, 0x100000, false, 0, false},
    {"CD block registers", 0x05800000, 0x25800000, 0x100000, true, 0, false},
    {"SCSP registers", 0x05B00000, 0x25B00000, 0x100000, true, 0, false},
    {"VDP1 registers", 0x05D00000, 0x25D00000, 0x100000, true, 0, false},
    {"colour RAM, VDP2 and SCU registers", 0x05F00000, 0x25F00000, 0x100000, true, 0, false},
    {"SMPC, backup RAM", 0x00100000, 0x20100000, 0x100000, true, 0, false},
    {"PC stack (escaping stack slots)", 0x0F000000, 0x2F000000, PC_STACK_SIZE, false, 0, false},
    // with the RAM cartridge (g_ramcart): the cartridge, one buffer at both addresses, and the extension region (addrplan.h)
    {"RAM cartridge (4 MB)", PC_CART_AT - 0x20000000, PC_CART_AT, PC_CART_SIZE, false, 0, true},
    {"PC extension: spare", PC_EXT_SPARE_AT - 0x20000000, PC_EXT_SPARE_AT, PC_EXT_SPARE_SIZE, false, 0, true},
    {"PC extension: the platform's", PC_EXT_PLATFORM_AT - 0x20000000, PC_EXT_PLATFORM_AT, PC_EXT_PLATFORM_SIZE, false, 0, true},
    {"PC extension: the game's tables", PC_EXT_GAME_AT - 0x20000000, PC_EXT_GAME_AT, PC_EXT_GAME_SIZE, false, 0, true},
};
static const u32 PC_STACK_TOP = PC_STACK_BASE + PC_STACK_SIZE;

bool mem_init(char *why, size_t n)
{
    for (int i = 0; i < 4096; i++) pc_memmap[i] = 1;      // not memory: the register path (io.cpp reports it)
    fixed_reserve();
    for (Region &r : REGIONS) {
        if (r.cart && !g_ramcart) continue;
        bool stk = r.cached == PC_STACK_BASE;
        r.host = g_fixed ? fixed_commit(r.cached, r.size) : stk ? (u8 *)stack_alloc(r.size) : (u8 *)calloc(1, r.size);
        if (stk && r.host) {
            g_stack_host = r.host;
            if (!stack_guard(r.host)) fprintf(stderr, "sf3pc: the PC stack's guard could not be set (no overflow check)\n");
#ifdef _WIN32
            AddVectoredExceptionHandler(1, stack_fault);
#endif
            atexit(stack_report);
        }
        if (!r.host) { snprintf(why, n, "%s: no memory", r.name); return false; }
        for (u32 a = 0; a < r.size; a += 0x100000) {
            pc_memmap[(r.cached + a) >> 20] = ((uintptr_t)r.host - r.cached) | (uintptr_t)r.io;
            pc_memmap[(r.uncached + a) >> 20] = ((uintptr_t)r.host - r.uncached) | (uintptr_t)r.io;
        }
    }
    pc_ssp = PC_STACK_TOP;
    return true;
}

// PC ranges added after the start (the units' C-defined data, P1): one host buffer each, zeroed, wherever the system
// puts it
struct Added { u32 at, size; u8 *host; const char *name; };
static std::vector<Added> g_added;                  // no fixed count (was 8)

bool mem_add(u32 at, u32 size, const char *name)
{
    u32 lo = at & ~0xFFFFFu, hi = (at + size + 0xFFFFF) & ~0xFFFFFu;
    // (CR1 item 6c, the outside review 14 Dec 2026) refused when one of its MBs is already mapped (memory, or a range added
    // before): it would have taken that MB from its range silently. Unmapped MBs hold 1, the register path (mem_init)
    for (u32 m = lo >> 20; m < hi >> 20; m++)
        if (pc_memmap[m] != 1) {
            printf("sf3pc: %s: 0x%08X-0x%08X overlaps a range already mapped (MB 0x%03X): not added\n", name, lo, hi - 1, m);
            return false;
        }
    u8 *h = g_fixed && hi <= GAME_STACK_AT ? fixed_commit(lo, hi - lo) : (u8 *)calloc(1, hi - lo);
    if (!h) return false;
    for (u32 m = lo >> 20; m < hi >> 20; m++) pc_memmap[m] = (uintptr_t)h - lo;
    g_added.push_back({lo, hi - lo, h, name});
    return true;
}

#ifdef SF3PC_MEM_CHECKS
// (CR1 6a, 6b; test programs only, sat.h mem_check) the access named, then the program stops
void mem_check_fail(u32 a, unsigned n, const char *why)
{
    fprintf(stderr, "sf3pc: memory check: a %u-byte access at 0x%08X: %s (MB 0x%03X holds %p)\n", n, a, why, a >> 20, (void *)pc_memmap[a >> 20]);
    fflush(stdout); fflush(stderr);
    abort();
}
#endif

bool mem_mapped(u32 a)
{
    for (const Region &r : REGIONS)
        if (r.host && (a - r.cached < r.size || a - r.uncached < r.size)) return true;
    for (const Added &d : g_added)
        if (a - d.at < d.size) return true;
    return false;
}

void mem_report(void)
{
    if (g_fixed) printf("Saturn ranges and their host buffers (64-bit, at fixed addresses from %p):\n", (void *)g_fixed);
    else printf("Saturn ranges and their host buffers (64-bit, no fixed addresses):\n");
    for (const Region &r : REGIONS) {
        if (r.cart && !g_ramcart) continue;
        printf("  %08X / %08X  %-38s host %p%s\n", r.cached, r.uncached, r.name, (void *)r.host, r.io ? "  (registers)" : "");
    }
    if (g_ramcart) printf("  04F00000 / 24F00000  RAM cartridge ID MB (register path): 0x%02X at 0x%08X, other bytes 0\n", PC_CART_ID_4MB, PC_CART_ID_ADDR);
    else printf("  RAM cartridge absent (--ram-cart 0): 0x02000000-0x04FFFFFF reads 0xFF, writes dropped\n");
    for (const Added &d : g_added)
        printf("  %08X             %-38s host %p\n", d.at, d.name, (void *)d.host);
    printf("  program image at %p\n", (void *)&mem_report);
}

// (PC saves, snapshot.cpp) every Saturn range with memory: its Saturn address (cached form), host buffer, size, and
// whether it is a register area; false past the last
bool mem_range(int i, u32 *at, u8 **host, u32 *size, bool *io)
{
    int n = 0;
    for (const Region &r : REGIONS) {
        if (!r.host) continue;
        if (n++ != i) continue;
        *at = r.cached; *host = r.host; *size = r.size; *io = r.io;
        if (r.host == g_stack_host) { *at += PC_STACK_GUARD; *host += PC_STACK_GUARD; *size -= PC_STACK_GUARD; }   // (its guard: no access)
        return true;
    }
    for (const Added &d : g_added)
        if (n++ == i) { *at = d.at; *host = d.host; *size = d.size; *io = false; return true; }
    return false;
}

// (PC saves, snapshot.cpp) the PC stack's pointer (the escaping slots of the game's C: the stack's bytes are memory)
#include "snapshot.h"
void mem_snap(SnapIO &io) { io.v(pc_ssp); }
