// p0/tests/cache_areas.py's program: the platform layer (p0/src with M3's or M2's memmap.cpp) and cache_areas.c (game
// side, through the IR rewrite). Writes to the SH-2's cache purge area (0x40000000-0x5FFFFFFF) and address array
// (0x60000000-0x7FFFFFFF) must change no memory: the SH-2 changes only its cache there, and the PC has none. The data
// array (0xC0000000) is its own 4 KB. Ordinary stores still land, through both address forms.
#include "sat.h"
#include <cstdio>

struct Ent { u32 addr; void *fn; };                       // no game module linked: empty dispatch tables
extern "C" const Ent pc_disp_1st[1] = {{0, nullptr}}, pc_disp_x001[1] = {{0, nullptr}}, pc_disp_x002[1] = {{0, nullptr}};
extern "C" const int pc_disp_1st_n = 0, pc_disp_x001_n = 0, pc_disp_x002_n = 0;

extern "C" void ct_store32(u32 a, u32 v);
extern "C" void ct_store16(u32 a, u32 v);
extern "C" void ct_store8(u32 a, u32 v);
extern "C" u32 ct_load32(u32 a);
extern "C" void ct_purge(u32 addr, u32 len);

static int checks, failures;
#define CHECK(c) do { checks++; if (!(c)) { failures++; printf("FAIL line %d: %s\n", __LINE__, #c); } } while (0)

struct Area { const char *name; u32 base, size; };
static const Area AREAS[] = {
    {"work RAM-H", 0x26000000, 0x100000}, {"work RAM-L", 0x20200000, 0x100000}, {"VDP1 VRAM", 0x25C00000, 0x80000},
    {"VDP2 VRAM", 0x25E00000, 0x80000}, {"sound RAM", 0x25A00000, 0x80000},
};

static u32 pattern(u32 a) { return a * 2654435761u ^ 0x5A5AA5A5u; }
static bool intact(const Area &r) {
    for (u32 o = 0; o < r.size; o += 4)
        if (rd32(r.base + o) != pattern(r.base + o)) { printf("  %s changed at 0x%08X\n", r.name, r.base + o); return false; }
    return true;
}

int main() {
    char why[256];
    if (!mem_init(why, sizeof why)) { printf("mem_init: %s\n", why); return 2; }
    io_init();
    sched_init();
    for (const Area &r : AREAS)
        for (u32 o = 0; o < r.size; o += 4) wr32(r.base + o, pattern(r.base + o));

    // SGL's purge over each area, in the forms the game passes (cached and cache-through)
    ct_purge(0x06000000, 0x100000);
    ct_purge(0x26008000, 0x1000);
    ct_purge(0x00200000, 0x100000);
    ct_purge(0x25C00000, 0x80000);
    ct_purge(0x05E00000, 0x80000);
    ct_purge(0x25A00000, 0x1000);
    // the rest of the purge area and the address array: words, halfwords, bytes
    ct_store32(0x56000000, 1);
    ct_store32(0x5FFFFFFC, 1);
    ct_store16(0x46000010, 2);
    ct_store8(0x40200020, 3);
    ct_store32(0x60200010, 4);
    ct_store32(0x66000010, 5);
    ct_store32(0x7E000000, 6);
    ct_store32(0x7FFFFFFC, 7);
    for (const Area &r : AREAS) CHECK(intact(r));

    // ordinary stores land, seen through both forms
    ct_store32(0x06001000, 0x11223344);
    CHECK(rd32(0x26001000) == 0x11223344 && ct_load32(0x06001000) == 0x11223344);
    ct_store16(0x26001004, 0x5566);
    CHECK(rd16(0x06001004) == 0x5566);
    ct_store8(0x00200008, 0x77);
    CHECK(rd8(0x20200008) == 0x77);
    // the data array keeps its own bytes
    ct_store32(0xC0000010, 0xCAFEF00Du);
    CHECK(ct_load32(0xC0000010) == 0xCAFEF00Du);

    printf("%d checks, %d failures\n", checks, failures);
    return failures ? 1 : 0;
}
