// The headless run's outputs (P1): what a run leaves for the comparisons with the emulator (p0/tools/lockstep_pc.py).
//
// At the V-blank-in that ends frame N (the scheduler's frame count, from 1ST's entry):
// - --dump-at N[,N...] --dump PREFIX: work RAM (PREFIX_fNNNNN.l.bin / .h.bin, 1 MB each, the Saturn's byte order) and the
//   video state as a VDP snapshot (PREFIX_fNNNNN.vdps, the format of tools/vdpsnap.py that runtime/video's renderers read:
//   VDP1 VRAM, VDP2 VRAM, colour RAM, VDP2's registers, VDP1's registers in META);
// - --logic-log FILE --logic ADDR:LEN[,ADDR:LEN...]: the game-logic ranges (lockstep's LOGIC, passed by the tool)
//   whenever they changed since the last frame: records {u32 frame, u32 game frame counter, bytes of every range}, after
//   a header "SF3LOGIC", u32 range count, {u32 addr, u32 len} per range. Lockstep's rule compares the sequences of
//   distinct states.
#include "sat.h"
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <string>
#include <set>
#include <vector>

static std::set<u32> g_dump_frames;
static std::string g_dump_prefix = "pc";
static FILE *g_logic;
static std::vector<std::pair<u32, u32>> g_ranges;
static std::vector<u8> g_last;
static bool g_have_last;
struct Poke { u32 frame, addr, value; };
static std::vector<Poke> g_pokes;

// --poke FRAME:ADDR:VALUE[,...]: a 32-bit word written at the end of FRAME (a test's own change, e.g. the random seed
// the emulator had, to show what a difference comes from)
void harness_poke(const char *list)
{
    for (const char *p = list; *p;) {
        char *e;
        Poke k;
        k.frame = strtoul(p, &e, 10);
        k.addr = strtoul(e + 1, &e, 16);
        k.value = strtoul(e + 1, &e, 16);
        g_pokes.push_back(k);
        p = *e ? e + 1 : e;
    }
}

static void wr_block(FILE *f, const char *tag, const void *p, u32 n)
{
    fwrite(tag, 1, 4, f);
    u8 len[4] = {(u8)n, (u8)(n >> 8), (u8)(n >> 16), (u8)(n >> 24)};
    fwrite(len, 1, 4, f);
    fwrite(p, 1, n, f);
    static const u8 zero[4] = {};
    fwrite(zero, 1, (4 - n % 4) % 4, f);
}

void vdps_write(const char *path, u32 frame)
{
    FILE *f = fopen(path, "wb");
    if (!f) fatal("cannot write %s", path);
    fwrite("SF3VDPS1", 1, 8, f);
    u8 cnt[4] = {5, 0, 0, 0};
    fwrite(cnt, 1, 4, f);
    wr_block(f, "V1RM", sat_ptr(0x25C00000), 0x80000);
    // (no V1FB: the platform doesn't draw VDP1; the renderers draw the snapshot's command list themselves)
    wr_block(f, "V2RM", sat_ptr(0x25E00000), 0x80000);
    wr_block(f, "V2CR", sat_ptr(0x25F00000), 0x1000);
    wr_block(f, "V2RG", sat_ptr(0x25F80000), 0x200);
    char meta[512];
    int n = snprintf(meta, sizeof meta,
                     "tvmr=%u\nfbcr=%u\nptmr=%u\newdr=%u\newlr=%u\newrr=%u\nfb_draw=0\nsource=sf3pc\nframe=%u\n",
                     rd16(0x25D00000), rd16(0x25D00002), rd16(0x25D00004), rd16(0x25D00006), rd16(0x25D00008),
                     rd16(0x25D0000A), frame);
    wr_block(f, "META", meta, (u32)n);
    fclose(f);
}

void harness_dump_at(const char *list, const char *prefix)
{
    for (const char *p = list; *p;) {
        char *e;
        u32 a = strtoul(p, &e, 10), b = a;
        if (*e == '-') b = strtoul(e + 1, &e, 10);
        for (u32 k = a; k <= b; k++) g_dump_frames.insert(k);
        p = *e ? e + 1 : e;
    }
    g_dump_prefix = prefix;
}

void harness_logic(const char *path, const char *ranges)
{
    for (const char *p = ranges; *p;) {
        char *e;
        u32 a = strtoul(p, &e, 16), n = 0;
        if (*e == ':') n = strtoul(e + 1, &e, 16);
        if (n) g_ranges.push_back({a, n});
        p = *e ? e + 1 : e;
    }
    g_logic = fopen(path, "wb");
    if (!g_logic) fatal("cannot write %s", path);
    fwrite("SF3LOGIC", 1, 8, g_logic);
    u32 k = (u32)g_ranges.size();
    fwrite(&k, 4, 1, g_logic);
    for (auto &r : g_ranges) { fwrite(&r.first, 4, 1, g_logic); fwrite(&r.second, 4, 1, g_logic); }
}

// the V-blank-in that ends frame `frame` (sched.cpp)
void harness_frame(u32 frame)
{
    for (const Poke &k : g_pokes)
        if (k.frame == frame) wr32(k.addr, k.value);
    if (g_logic) {
        std::vector<u8> cur;
        for (auto &r : g_ranges) { const u8 *p = sat_ptr(r.first); cur.insert(cur.end(), p, p + r.second); }
        if (!g_have_last || cur != g_last) {
            u32 gf = rd32(0x06029A18);
            fwrite(&frame, 4, 1, g_logic);
            fwrite(&gf, 4, 1, g_logic);
            fwrite(cur.data(), 1, cur.size(), g_logic);
            fflush(g_logic);
            g_last.swap(cur);
            g_have_last = true;
        }
    }
    if (g_dump_frames.count(frame)) {
        char p[700];
        snprintf(p, sizeof p, "%s_f%05u", g_dump_prefix.c_str(), frame);
        dump_ram(p);
        snprintf(p, sizeof p, "%s_f%05u.vdps", g_dump_prefix.c_str(), frame);
        vdps_write(p, frame);
    }
}

void harness_close(void)
{
    if (g_logic) { fclose(g_logic); g_logic = 0; }
}
