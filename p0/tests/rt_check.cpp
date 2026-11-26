// The platform's host versions of 1ST's runtime helpers (p0/src/rt_helpers.h) against the original bytes of the
// player's 1ST.BIN, run in runtime/sh2's interpreter (p0/tests/rt_check.py builds and runs this).
//
//   rt_check DISC.cue
//
// Cases: the shifts (0x06020C6C, 0x06020D3C) for every count 0-63 and counts far past it (2^31, all ones, ...) on edge
// and random values; the divisions (0x06020E14 signed, 0x06021024 unsigned) on every pair of edge values (0, +-1,
// +-2, +-3, +-7, 0x7FFFFFFF, 0x80000000, 0x80000001 ...) and random pairs, zero divisors and 0x80000000 / -1 among them;
// memset (0x06020EB4) and memcpy (0x06020F08, ranges that don't overlap) for sizes -5..70 and larger, every alignment,
// fill bytes past 0xFF: the return value and the memory around the range. Prints each helper's count and the first
// differences; exit code 1 if any.
#include "sat.h"
#include "rt_helpers.h"
#include "sh2.h"
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <vector>

extern "C" uintptr_t pc_memmap[4096];
uintptr_t pc_memmap[4096];
bool disc_open(const char *path, char *why, size_t n);
bool disc_file(const char *name, u32 *lba, u32 *size, int *id);
int disc_read(u32 lba, u32 count, u8 *out);
void fatal(const char *fmt, ...) { fprintf(stderr, "fatal: %s\n", fmt); exit(2); }

struct NoBus : sh2::Bus {
    u32 ld8(u32 a) override { bad(a); return 0; }
    u32 ld16(u32 a) override { bad(a); return 0; }
    u32 ld32(u32 a) override { bad(a); return 0; }
    void st8(u32 a, u32) override { bad(a); }
    void st16(u32 a, u32) override { bad(a); }
    void st32(u32 a, u32 v) override {           // the SCU's IMS and A-bus acknowledge: recorded (0x0602137C)
        if (a == 0x05FE00A0) { ims = v; ims_n++; return; }
        if (a == 0x05FE00A8) { ack = v; ack_n++; return; }
        bad(a);
    }
    u32 ims = 0, ims_n = 0, ack = 0, ack_n = 0;
    void bad(u32 a) { fprintf(stderr, "the original touched 0x%08X (outside work RAM-H)\n", a); exit(2); }
};

static u8 *g_ram;
static sh2::Memory *g_mem;
static sh2::Cpu *g_cpu;
static u64 g_rng = 0x9E3779B97F4A7C15ull;
static u32 rnd() { g_rng ^= g_rng << 13; g_rng ^= g_rng >> 7; g_rng ^= g_rng << 17; return (u32)g_rng; }

static u32 orig(u32 addr, u32 a, u32 b, u32 c)
{
    u32 args[3] = {a, b, c};
    u32 sp = 0x060F0000;
    u32 r = g_cpu->call(addr, args, 3, &sp, nullptr, 0, 100000000ull);
    if (g_cpu->last_stop() != sh2::RETURNED) { fprintf(stderr, "0x%08X didn't return\n", addr); exit(2); }
    return r;
}

struct Tally { const char *name; u64 cases, bad; };

int main(int argc, char **argv)
{
    if (argc < 2) { fprintf(stderr, "usage: rt_check DISC.cue\n"); return 2; }
    char why[512];
    if (!disc_open(argv[1], why, sizeof why)) { fprintf(stderr, "%s\n", why); return 2; }
    g_ram = (u8 *)calloc(1, 0x100000);
    for (int i = 0; i < 4096; i++) pc_memmap[i] = 1;
    pc_memmap[0x060] = (uintptr_t)g_ram - 0x06000000;
    pc_memmap[0x260] = (uintptr_t)g_ram - 0x26000000;
    u32 lba, size; int id;
    if (!disc_file("1ST.BIN", &lba, &size, &id)) { fprintf(stderr, "no 1ST.BIN\n"); return 2; }
    std::vector<u8> f((size + 2047) & ~2047u);
    disc_read(lba, (u32)f.size() / 2048, f.data());
    memcpy(g_ram + 0x4000, f.data(), size);
    NoBus bus;
    g_mem = new sh2::Memory();
    g_mem->set_memmap(pc_memmap);
    g_cpu = new sh2::Cpu(*g_mem, bus, 0);

    Tally t[7] = {{"0x06020C6C shift left", 0, 0}, {"0x06020D3C arithmetic shift right", 0, 0},
                  {"0x06020E14 signed divide", 0, 0}, {"0x06021024 unsigned divide", 0, 0},
                  {"0x06020EB4 memset", 0, 0}, {"0x06020F08 memcpy", 0, 0}, {"0x0602137C SCU mask change", 0, 0}};
    int shown = 0;
    auto check = [&](Tally &x, bool ok, const char *fmt, u32 a, u32 b, u32 c, u32 want, u32 got) {
        x.cases++;
        if (ok) return;
        x.bad++;
        if (shown++ < 30) { printf("  %s: ", x.name); printf(fmt, a, b, c); printf(" original 0x%08X host 0x%08X\n", want, got); }
    };

    // shifts
    std::vector<u32> vals = {0, 1, 2, 3, 0x7FFFFFFF, 0x80000000, 0xFFFFFFFF, 0x12345678, 0xFEDCBA98, 0x80000001, 0x40000000,
                             0xC0000000, 0x0000FFFF, 0xFFFF0000};
    for (int i = 0; i < 24; i++) vals.push_back(rnd());
    std::vector<u32> counts;
    for (u32 n = 0; n < 64; n++) counts.push_back(n);
    for (u32 n : {64u, 65u, 100u, 127u, 128u, 255u, 256u, 0x7FFFFFFFu, 0x80000000u, 0xFFFFFFFFu, 0xFFFFFFE0u, 0xFFFFFFFEu,
                  0x120u})
        counts.push_back(n);
    for (u32 v : vals)
        for (u32 n : counts) {
            u32 w = orig(0x06020C6C, v, n, 0), g = rt::shl(v, n);
            check(t[0], w == g, "(0x%08X, %u)%.0u", v, n, 0, w, g);
            w = orig(0x06020D3C, v, n, 0); g = rt::ashr(v, n);
            check(t[1], w == g, "(0x%08X, %u)%.0u", v, n, 0, w, g);
        }
    // divisions
    std::vector<u32> as = {0, 1, 0xFFFFFFFF, 2, 0xFFFFFFFE, 3, 0xFFFFFFFD, 7, 0xFFFFFFF9, 100, 0xFFFFFF9C, 0x7FFFFFFF,
                           0x80000000, 0x80000001, 0x7FFFFFFE, 0x10000, 0xFFFF0000, 0x12345678, 0xEDCBA988};
    std::vector<u32> bs = {0, 1, 0xFFFFFFFF, 2, 0xFFFFFFFE, 3, 0xFFFFFFFD, 7, 0xFFFFFFF9, 0x7FFFFFFF, 0x80000000,
                           0x80000001, 0x10000, 0xFFFF0000, 0x100, 0x1000, 360, 0xFFFFFE98};
    for (int i = 0; i < 60; i++) as.push_back(i % 3 ? rnd() : rnd() >> (rnd() % 31));
    for (int i = 0; i < 30; i++) bs.push_back(i % 3 ? rnd() : rnd() >> (rnd() % 31));
    for (u32 a : as)
        for (u32 b : bs) {
            u32 w = orig(0x06020E14, a, b, 0), g = rt::sdiv(a, b);
            check(t[2], w == g, "(0x%08X, 0x%08X)%.0u", a, b, 0, w, g);
            w = orig(0x06021024, a, b, 0); g = rt::udiv(a, b);
            check(t[3], w == g, "(0x%08X, 0x%08X)%.0u", a, b, 0, w, g);
        }
    for (int i = 0; i < 20000; i++) {
        u32 a = rnd() >> (rnd() % 32), b = rnd() >> (rnd() % 32);
        if (rnd() & 1) a = (u32)-(s32)a;
        if (rnd() & 1) b = (u32)-(s32)b;
        u32 w = orig(0x06020E14, a, b, 0), g = rt::sdiv(a, b);
        check(t[2], w == g, "(0x%08X, 0x%08X)%.0u", a, b, 0, w, g);
        w = orig(0x06021024, a, b, 0); g = rt::udiv(a, b);
        check(t[3], w == g, "(0x%08X, 0x%08X)%.0u", a, b, 0, w, g);
    }
    // memset and memcpy: a 6 KB window at 0x06080000 (dst) and 0x06090000 (src), filled with a pattern each case
    std::vector<s32> sizes;
    for (s32 n = -5; n <= 70; n++) sizes.push_back(n);
    for (s32 n : {100, 255, 256, 1000, 4097}) sizes.push_back(n);
    std::vector<u8> before(0x1800), host(0x1800);
    const u32 D = 0x06080000, S = 0x06090000;
    auto pattern = [&]() {
        for (u32 i = 0; i < 0x1800; i++) { g_ram[(D - 0x06000000) + i] = (u8)(i * 7 + 3); g_ram[(S - 0x06000000) + i] = (u8)(rnd()); }
    };
    for (u32 c : {0u, 0x5Au, 0xFFu, 0x1A5u, 0xFFFFFF80u})
        for (s32 n : sizes)
            for (u32 off = 0; off < 4; off++) {
                pattern();
                memcpy(host.data(), g_ram + (D - 0x06000000), 0x1800);
                u32 w = orig(0x06020EB4, D + 16 + off, c, (u32)n);
                u32 g = rt::memset_host(host.data() + 16 + off, D + 16 + off, c, (u32)n);
                bool same = w == g && !memcmp(host.data(), g_ram + (D - 0x06000000), 0x1800);
                check(t[4], same, "(dst+%u, 0x%X, %d)", off, c, (u32)n, w, g);
            }
    for (s32 n : sizes)
        for (u32 so = 0; so < 4; so++)
            for (u32 doff = 0; doff < 4; doff++) {
                pattern();
                memcpy(host.data(), g_ram + (D - 0x06000000), 0x1800);
                u32 w = orig(0x06020F08, D + 16 + doff, S + 16 + so, (u32)n);
                u32 g = rt::memcpy_host(host.data() + 16 + doff, g_ram + (S - 0x06000000) + 16 + so, D + 16 + doff, (u32)n);
                bool same = w == g && !memcmp(host.data(), g_ram + (D - 0x06000000), 0x1800);
                check(t[5], same, "(dst+%u, src+%u, %d)", doff, so, (u32)n, w, g);
            }
    // the SCU mask change: the copy at 0x06000348, IMS as written, the acknowledge
    std::vector<u32> ms = {0, 0xFFFFFFFF, 0xBFFF, 0xF17C, 0xFFFFF17C, 0x7FFF, 0x8000, 0xFFFF7FFF, 0x0000FFFF, 0xFFFF0000,
                           0xFFFFF7FF, 0x00008000, 0x80000000};
    for (int i = 0; i < 12; i++) ms.push_back(rnd());
    for (u32 copy : ms)
        for (u32 andm : ms)
            for (u32 orm : ms) {
                bus.ims_n = bus.ack_n = 0;
                memcpy(g_ram + 0x348, (u8[]){(u8)(copy >> 24), (u8)(copy >> 16), (u8)(copy >> 8), (u8)copy}, 4);
                orig(0x0602137C, andm, orm, 0);
                u32 got_copy = (u32)g_ram[0x348] << 24 | (u32)g_ram[0x349] << 16 | (u32)g_ram[0x34A] << 8 | g_ram[0x34B];
                rt::ScuMask m = rt::chgscuim(copy, andm, orm);
                bool same = got_copy == m.copy && bus.ims_n == 1 && bus.ims == m.copy && bus.ack_n == (m.ack ? 1u : 0u) &&
                            (!m.ack || bus.ack == 1);
                check(t[6], same, "(copy 0x%08X, and 0x%08X, or 0x%08X)", copy, andm, orm, got_copy, m.copy);
            }
    int bad = 0;
    for (auto &x : t) {
        printf("%-36s %7llu cases, %llu differ\n", x.name, (unsigned long long)x.cases, (unsigned long long)x.bad);
        bad += x.bad != 0;
    }
    // the edges the Saturn session named, as the original gives them (and what P0's shims gave)
    printf("original: 0x06021024(5, 0) = 0x%08X (P0: 0); 0x06020E14(5, 0) = 0x%08X; 0x06020E14(0x80000000, -1) = 0x%08X;\n"
           "          0x06020D3C(0x80000000, 4) = 0x%08X (P0: 0x08000000); 0x06020D3C(-1, 32) = 0x%08X (P0: 0xFFFFFFFF);"
           " 0x06020C6C(1, 32) = 0x%08X\n",
           orig(0x06021024, 5, 0, 0), orig(0x06020E14, 5, 0, 0), orig(0x06020E14, 0x80000000, 0xFFFFFFFF, 0),
           orig(0x06020D3C, 0x80000000, 4, 0), orig(0x06020D3C, 0xFFFFFFFF, 32, 0), orig(0x06020C6C, 1, 32, 0));
    printf("%s\n", bad ? "DIFFERS" : "ALL EQUAL to the original bytes");
    return bad ? 1 : 0;
}
