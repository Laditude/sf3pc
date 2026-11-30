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
    {"PC stack (escaping stack slots)", 0x0F000000, 0x2F000000, 0x100000, false, 0, false},
    // with the RAM cartridge (g_ramcart): the cartridge, one buffer at both addresses, and the extension region (addrplan.h)
    {"RAM cartridge (4 MB)", PC_CART_AT - 0x20000000, PC_CART_AT, PC_CART_SIZE, false, 0, true},
    {"PC extension: spare", PC_EXT_SPARE_AT - 0x20000000, PC_EXT_SPARE_AT, PC_EXT_SPARE_SIZE, false, 0, true},
    {"PC extension: the platform's", PC_EXT_PLATFORM_AT - 0x20000000, PC_EXT_PLATFORM_AT, PC_EXT_PLATFORM_SIZE, false, 0, true},
    {"PC extension: the game's tables", PC_EXT_GAME_AT - 0x20000000, PC_EXT_GAME_AT, PC_EXT_GAME_SIZE, false, 0, true},
};
static const u32 PC_STACK_TOP = 0x0F100000;

bool mem_init(char *why, size_t n)
{
    for (int i = 0; i < 4096; i++) pc_memmap[i] = 1;      // not memory: the register path (io.cpp reports it)
    for (Region &r : REGIONS) {
        if (r.cart && !g_ramcart) continue;
        r.host = (u8 *)calloc(1, r.size);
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
    u8 *h = (u8 *)calloc(1, hi - lo);
    if (!h) return false;
    for (u32 m = lo >> 20; m < hi >> 20; m++) pc_memmap[m] = (uintptr_t)h - lo;
    g_added.push_back({lo, hi - lo, h, name});
    return true;
}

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
    printf("Saturn ranges and their host buffers (64-bit, no fixed addresses):\n");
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
