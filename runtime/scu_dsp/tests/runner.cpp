// SF3PC SCU DSP: the interpreter's side of a state-level test (tests/README.md). Reads a case directory written by
// dsp_cases.py (the DSP's state and the memory it can reach, taken from a Beetle state), runs the program to its end
// (or for a number of cycles) and writes the DSP's state after it and the memory words it changed.
//
//   scu_dsp_runner CASE_DIR [--cycles N] [--max N] [--regions DIR]
//
// CASE_DIR/dsp_in.txt   "name value ..." lines, hex: prog (256), data (256), pc, next, looped, ct (4), rx, ry, a, p,
//                       ra0, wa0, lop, top, z, s, c, v, e, ex, t0 (cycles left), prg (count, pending, 256 words)
// CASE_DIR/<region>.bin wramh (0x06000000, 1 MB), cart (0x02400000, 4 MB), vdp1 (0x05C00000, 512 KB),
//                       sndram (0x05A00000, 512 KB), vdp2 (0x05E00000, 512 KB): Saturn byte order; missing = absent
//                       (--regions DIR: the region files from DIR instead, shared by many cases)
// CASE_DIR/patch.txt    optional "ADDRESS HEXBYTES" lines written over the regions first
// writes CASE_DIR/dsp_out.txt (the same names, plus cycles, instructions, irq) and CASE_DIR/mem_out.txt
// ("region offset old new" per changed 32-bit word) and lists bus accesses outside the regions in dsp_out.txt (stray).
#include "../scu_dsp.h"
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <string>
#include <vector>
#include <map>

using namespace scudsp;

struct Region {
    const char *name;
    u32 base, size;
    std::vector<u8> mem, orig;
};

static Region g_regions[] = {
    {"wramh", 0x06000000, 0x100000, {}, {}}, {"cart", 0x02400000, 0x400000, {}, {}},
    {"vdp1", 0x05C00000, 0x80000, {}, {}}, {"sndram", 0x05A00000, 0x80000, {}, {}},
    {"vdp2", 0x05E00000, 0x80000, {}, {}},
};

struct TestBus : Bus {
    u32 stray = 0;
    u8 *at(u32 a, u32 n)
    {
        if (a >= 0x06000000) a = 0x06000000 | (a & 0xFFFFF);             // work RAM-H's mirrors
        for (auto &r : g_regions)
            if (!r.mem.empty() && a >= r.base && a + n <= r.base + r.size) return &r.mem[a - r.base];
        stray++;
        return nullptr;
    }
    u32 rd32(u32 a) override
    {
        u8 *p = at(a, 4);
        return p ? (u32)p[0] << 24 | (u32)p[1] << 16 | (u32)p[2] << 8 | p[3] : 0;
    }
    void wr32(u32 a, u32 v) override
    {
        u8 *p = at(a, 4);
        if (p) { p[0] = (u8)(v >> 24); p[1] = (u8)(v >> 16); p[2] = (u8)(v >> 8); p[3] = (u8)v; }
    }
    void wr16(u32 a, u16 v) override
    {
        u8 *p = at(a, 2);
        if (p) { p[0] = (u8)(v >> 8); p[1] = (u8)v; }
    }
};

static std::map<std::string, std::vector<u64>> read_kv(const std::string &path)
{
    std::map<std::string, std::vector<u64>> kv;
    FILE *f = fopen(path.c_str(), "r");
    if (!f) { fprintf(stderr, "cannot open %s\n", path.c_str()); exit(2); }
    char line[1 << 16];
    while (fgets(line, sizeof line, f)) {
        char *tok = strtok(line, " \t\r\n");
        if (!tok) continue;
        std::string key = tok;
        std::vector<u64> v;
        while ((tok = strtok(nullptr, " \t\r\n"))) v.push_back(strtoull(tok, nullptr, 16));
        kv[key] = v;
    }
    fclose(f);
    return kv;
}

static void put(FILE *f, const char *k, const u32 *v, int n)
{
    fprintf(f, "%s", k);
    for (int i = 0; i < n; i++) fprintf(f, " %X", v[i]);
    fprintf(f, "\n");
}

static int g_irqs;
static void on_irq(void *) { g_irqs++; }

int main(int argc, char **argv)
{
    if (argc < 2) { fprintf(stderr, "usage: scu_dsp_runner CASE_DIR [--cycles N] [--max N]\n"); return 2; }
    std::string dir = argv[1];
    u64 cycles = 0, maxc = 0x4000000;
    std::string rdir = dir;
    for (int i = 2; i + 1 < argc; i++) {
        if (!strcmp(argv[i], "--cycles")) cycles = strtoull(argv[++i], nullptr, 0);
        else if (!strcmp(argv[i], "--max")) maxc = strtoull(argv[++i], nullptr, 0);
        else if (!strcmp(argv[i], "--regions")) rdir = argv[++i];
    }
    for (auto &r : g_regions) {
        std::string p = rdir + "/" + r.name + ".bin";
        FILE *f = fopen(p.c_str(), "rb");
        if (!f) continue;
        r.mem.resize(r.size);
        size_t got = fread(r.mem.data(), 1, r.size, f);
        fclose(f);
        if (got != r.size) { fprintf(stderr, "%s: short\n", p.c_str()); return 2; }
    }
    TestBus bus;
    if (FILE *pf = fopen((dir + "/patch.txt").c_str(), "r")) {
        char line[1 << 16];
        while (fgets(line, sizeof line, pf)) {
            char *tok = strtok(line, " \t\r\n");
            if (!tok) continue;
            u32 a = (u32)strtoul(tok, nullptr, 16);
            char *hex = strtok(nullptr, " \t\r\n");
            for (size_t i = 0; hex && hex[2 * i] && hex[2 * i + 1]; i++) {
                char b[3] = {hex[2 * i], hex[2 * i + 1], 0};
                u8 *q = bus.at((a + (u32)i) & 0x07FFFFFF, 1);
                if (q) *q = (u8)strtoul(b, nullptr, 16);
            }
        }
        fclose(pf);
        bus.stray = 0;
    }
    for (auto &r : g_regions) r.orig = r.mem;
    auto kv = read_kv(dir + "/dsp_in.txt");
    Dsp d(&bus);
    d.on_end_irq = on_irq;
    auto g = [&](const char *k, size_t i = 0) -> u64 {
        auto it = kv.find(k);
        if (it == kv.end() || it->second.size() <= i) { fprintf(stderr, "missing %s[%zu]\n", k, i); exit(2); }
        return it->second[i];
    };
    for (int i = 0; i < 256; i++) d.prog[i] = (u32)g("prog", i);
    for (int i = 0; i < 256; i++) d.data[i >> 6][i & 63] = (u32)g("data", i);
    d.pc = (u8)g("pc"); d.next = (u32)g("next"); d.looped = g("looped") != 0;
    for (int i = 0; i < 4; i++) d.ct[i] = (u8)g("ct", i);
    d.rx = (u32)g("rx"); d.ry = (u32)g("ry"); d.a = g("a") & M48; d.p = g("p") & M48;
    d.ra0 = (u32)g("ra0"); d.wa0 = (u32)g("wa0"); d.lop = (u16)g("lop"); d.top = (u8)g("top");
    d.fz = g("z"); d.fs = g("s"); d.fc = g("c"); d.fv = g("v"); d.fe = g("e");
    d.ex = g("ex") != 0;
    d.t0_until = d.cycle + g("t0");
    if (kv.count("prg")) {
        d.prg_count = (u32)g("prg", 0); d.prg_pending = g("prg", 1) != 0;
        for (int i = 0; i < 256; i++) d.prg_buf[i] = (u32)g("prg", 2 + i);
    }
    u64 ran = cycles ? (d.run((u32)cycles), cycles) : d.run_to_end((u32)maxc);

    std::string op = dir + "/dsp_out.txt";
    FILE *f = fopen(op.c_str(), "w");
    put(f, "prog", d.prog, 256);
    put(f, "data", &d.data[0][0], 256);
    u32 ct[4] = {d.ct[0], d.ct[1], d.ct[2], d.ct[3]};
    fprintf(f, "pc %X\nnext %X\nlooped %X\n", d.pc, d.next, d.looped);
    put(f, "ct", ct, 4);
    fprintf(f, "rx %X\nry %X\na %llX\np %llX\nra0 %X\nwa0 %X\nlop %X\ntop %X\n", d.rx, d.ry,
            (unsigned long long)d.a, (unsigned long long)d.p, d.ra0, d.wa0, d.lop, d.top);
    fprintf(f, "z %X\ns %X\nc %X\nv %X\ne %X\nex %X\n", d.fz, d.fs, d.fc, d.fv, d.fe, d.ex);
    fprintf(f, "t0 %llX\n", (unsigned long long)(d.t0() ? d.t0_until - d.cycle : 0));
    fprintf(f, "prgpending %X\nprgcount %X\n", d.prg_pending, d.prg_count);
    fprintf(f, "cycles %llX\ninstructions %llX\nirq %X\nstray %X\ndmas %X\n", (unsigned long long)ran,
            (unsigned long long)d.instructions, g_irqs, bus.stray, d.dma_count);
    fclose(f);

    op = dir + "/mem_out.txt";
    f = fopen(op.c_str(), "w");
    for (auto &r : g_regions) {
        if (r.mem.empty()) continue;
        for (u32 o = 0; o < r.size; o += 4)
            if (memcmp(&r.mem[o], &r.orig[o], 4)) {
                const u8 *x = &r.orig[o], *y = &r.mem[o];
                fprintf(f, "%s %X %08X %08X\n", r.name, o, (u32)x[0] << 24 | x[1] << 16 | x[2] << 8 | x[3],
                        (u32)y[0] << 24 | y[1] << 16 | y[2] << 8 | y[3]);
            }
    }
    fclose(f);
    return 0;
}
