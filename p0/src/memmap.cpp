// The Saturn's address map inside this 32-bit process (PC_NATIVE.md §2.1, route A).
//
// How the process gets the addresses (Windows):
// - the program is 32-bit (i686) and large-address-aware, its image based at 0x10000000 with no relocation
//   (--image-base, --disable-dynamicbase), outside every Saturn range;
// - each RAM is one page-file section (CreateFileMapping) mapped twice with MapViewOfFileEx at fixed addresses: the
//   cached address (0x0xxxxxxx) and the cache-through mirror (0x2xxxxxxx) are two views of the same pages, so a write
//   through one is seen through the other, as on the Saturn;
// - the register areas get a section too (their values live there, in the Saturn's byte order), but their MBs are
//   marked in pc_memmap (bit 0): the rewritten C sends those accesses to io.cpp, which acts on them;
// - areas the game only signals through (the slave/master interrupt addresses, the cartridge, the cache purge areas)
//   are reserved so nothing of the host lands there, and are marked too;
// - the on-chip registers (0xFFFFFE00-) can't be mapped in a Windows process: marked, kept by io.cpp.
// - work RAM-L's cached address (0x00200000) is low: in a 32-bit process under WOW64 the kernel puts the first thread's
//   other stack there when the process is made (before any of its code runs; measured 22 Nov 2026: a 1-2 MB
//   reservation from 0x00200000, its size varying run to run). When that range is taken, RAM-L is mapped at its
//   cache-through address only and pc_memmap sends the cached alias there (offset 0x20000000): every access of the
//   game's C goes through the helpers, which add the offset, so the game sees one RAM at both addresses as before.
#include "sat.h"
#include <windows.h>
#include <cstdio>

extern "C" uintptr_t pc_memmap[4096];
uintptr_t pc_memmap[4096];                    // 32-bit here (this file is M2's: an i686 program)
extern "C" u32 pc_ssp;
u32 pc_ssp = 0;                               // M3's PC stack pointer; M2's C keeps its stack slots on the host stack

struct Region { const char *name; u32 cached, uncached, size; bool io; };
static const Region REGIONS[] = {
    {"work RAM-L", 0x00200000, 0x20200000, 0x100000, false},
    {"work RAM-H", 0x06000000, 0x26000000, 0x100000, false},
    {"sound RAM", 0x05A00000, 0x25A00000, 0x100000, false},
    {"VDP1 VRAM + frame buffer", 0x05C00000, 0x25C00000, 0x100000, false},
    {"VDP2 VRAM", 0x05E00000, 0x25E00000, 0x100000, false},
    {"CD block registers", 0x05800000, 0x25800000, 0x100000, true},
    {"SCSP registers", 0x05B00000, 0x25B00000, 0x100000, true},
    {"VDP1 registers", 0x05D00000, 0x25D00000, 0x100000, true},
    {"colour RAM, VDP2 and SCU registers", 0x05F00000, 0x25F00000, 0x100000, true},
    {"SMPC, backup RAM", 0, 0x20100000, 0x100000, true},
};
// reserved only (no pages): writes there are signals io.cpp acts on, reads its values
struct Reserve { const char *name; u32 base, size; };
static const Reserve RESERVES[] = {
    {"master/slave interrupt (MINIT, SINIT)", 0x21000000, 0x01000000},
    {"cartridge (A-bus CS0/CS1)", 0x22000000, 0x03000000},
    {"cache purge (work RAM-L)", 0x40200000, 0x00100000},
    {"cache purge (work RAM-H)", 0x46000000, 0x00100000},
    {"cache address array", 0x60000000, 0x00100000},
};

static bool view(HANDLE h, u32 base, u32 size, char *why, size_t n, const char *name)
{
    void *p = MapViewOfFileEx(h, FILE_MAP_ALL_ACCESS, 0, 0, size, (void *)(uintptr_t)base);
    if (p != (void *)(uintptr_t)base) {
        snprintf(why, n, "%s: the view at 0x%08X could not be mapped (error %lu)", name, base, GetLastError());
        return false;
    }
    return true;
}

bool mem_init(char *why, size_t n)
{
    for (int i = 0; i < 4096; i++) pc_memmap[i] = 0;
    for (const Region &r : REGIONS) {
        HANDLE h = CreateFileMappingW(INVALID_HANDLE_VALUE, NULL, PAGE_READWRITE, 0, r.size, NULL);
        if (!h) { snprintf(why, n, "%s: no section (error %lu)", r.name, GetLastError()); return false; }
        if (!view(h, r.uncached, r.size, why, n, r.name)) return false;
        bool cached = r.cached && view(h, r.cached, r.size, why, n, r.name);
        if (r.cached && !cached && r.cached != 0x00200000) return false;
        for (u32 a = 0; a < r.size; a += 0x100000) {
            if (r.cached) pc_memmap[(r.cached + a) >> 20] = (cached ? 0 : r.uncached - r.cached) | r.io;
            pc_memmap[(r.uncached + a) >> 20] = r.io;
        }
        if (r.cached && !cached) printf("sf3pc: %s at 0x%08X only (0x%08X is the system's): its cached address is "
                                        "redirected\n", r.name, r.uncached, r.cached);
    }
    for (const Reserve &r : RESERVES) {
        void *p = VirtualAlloc((void *)(uintptr_t)r.base, r.size, MEM_RESERVE, PAGE_NOACCESS);
        if (p != (void *)(uintptr_t)r.base) {
            snprintf(why, n, "%s: 0x%08X could not be reserved (error %lu)", r.name, r.base, GetLastError());
            return false;
        }
        for (u32 a = 0; a < r.size; a += 0x100000) pc_memmap[(r.base + a) >> 20] = 1;
    }
    // the cached aliases of the signal areas, the cartridge and the on-chip registers / cache data array: no host
    // memory can be there (checked by mem_report) or the game never uses that alias
    for (u32 m = 0x010; m <= 0x04F; m++) pc_memmap[m] = 1;
    // the cache's purge area and address array (0x40000000-0x7FFFFFFF), all of it: SGL purges any area (VRAM too)
    // through 0x40000000 | address and io.cpp drops those writes (an unmarked MB would be host memory at that address)
    for (u32 m = 0x400; m <= 0x7FF; m++) pc_memmap[m] = 1;
    pc_memmap[0xC00] = 1;
    for (u32 m = 0xFF0; m <= 0xFFF; m++) pc_memmap[m] = 1;
    return true;
}

bool g_ramcart = false;                        // M2 keeps no cartridge (io.cpp: reads 0xFF; M3 maps it, m3/src/memmap.cpp)

bool mem_mapped(u32 a)
{
    for (const Region &r : REGIONS)
        if ((r.cached && a - r.cached < r.size) || a - r.uncached < r.size) return true;
    return false;
}

// a PC range more (the units' C-defined data, P1): committed at its own address, as the Saturn's ranges are here
bool mem_add(u32 at, u32 size, const char *name)
{
    u32 lo = at & ~0xFFFFFu, hi = (at + size + 0xFFFFF) & ~0xFFFFFu;
    void *p = VirtualAlloc((void *)(uintptr_t)lo, hi - lo, MEM_RESERVE | MEM_COMMIT, PAGE_READWRITE);
    if (p != (void *)(uintptr_t)lo) { printf("sf3pc: %s: 0x%08X could not be committed\n", name, lo); return false; }
    for (u32 m = lo >> 20; m < hi >> 20; m++) pc_memmap[m] = 0;
    return true;
}

void mem_report(void)
{
    MEMORY_BASIC_INFORMATION mi;
    u32 a = 0x10000;
    printf("process layout (committed or reserved regions):\n");
    while (a < 0xFFFF0000u && VirtualQuery((void *)(uintptr_t)a, &mi, sizeof mi)) {
        u32 base = (u32)(uintptr_t)mi.BaseAddress, size = (u32)mi.RegionSize;
        if (mi.State != MEM_FREE) {
            const char *what = "";
            for (const Region &r : REGIONS)
                if (base == r.cached || base == r.uncached) what = r.name;
            for (const Reserve &r : RESERVES)
                if (base == r.base) what = r.name;
            printf("  %08X-%08X %s %s%s%s\n", base, base + size - 1, mi.State == MEM_COMMIT ? "commit " : "reserve",
                   mi.Type == MEM_IMAGE ? "image " : mi.Type == MEM_MAPPED ? "mapped" : "private", *what ? "  " : "", what);
            for (u32 m = base >> 20; m <= (base + size - 1) >> 20 && m < 4096; m++)
                if ((pc_memmap[m] & 1) && !mem_mapped(m << 20) && !*what && !(m >= 0x400 && m <= 0x7FF))
                    printf("    ! host memory in register MB %03X\n", m);
        }
        if ((u64)base + size >= 0xFFFF0000u) break;
        a = base + size;
    }
}

// (PC saves: 64-bit only, m3/src/memmap.cpp) M2 has no fixed-address layout of its own making: no PC saves
bool mem_fixed(void) { return false; }
uintptr_t mem_fixed_base(void) { return 0; }
void *mem_game_stack(size_t *size) { *size = 0; return 0; }
bool mem_range(int, u32 *, u8 **, u32 *, bool *) { return false; }
