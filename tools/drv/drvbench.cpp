// drvbench: the native sound driver on SF3Sync's tick bench (tools/drv68k/tickbench.py, its method in C++), for the
// comparison with the original driver run in tools/m68kemu.py (tools/drv/drv_bench.py runs both and compares).
//
//   drvbench RAM.bin [--boot] [--ticks N] [--sched FILE] [--out LOG] [--dump-at T --dump PREFIX]
//
// RAM.bin: sound RAM (512 KB) as the bench starts from: a game state's (the driver resumes where the original left
// it), or, with --boot, the RAM the host had made when it started the sound CPU (the driver's reset runs first).
// The chip is plain registers (0x1000 bytes, zero at the start), as on the bench: both drivers see the same chip.
// A tick: the next timer event on a 44.1 kHz sample clock (timer B: the interrupt, level 2; timer A: its pending bit
// 0x421.6 set), then one main-loop pass; after the pass the driver's write of 0x422 bit 6 resets 0x421.6. Periods
// from the timer registers as the driver last wrote them ((256 - count) << prescale).
// --sched: what the host does before a tick, one event a line: "T cmd CODE PARAMS" (hex; a command block in the first
// free slot at 0x700, parameters first, then the code), "T w ADDR BYTES" (hex; bytes into sound RAM) or "T pass 0 -"
// (a main-loop pass with no timer event, its line "pT ...").
// LOG, a line per tick: "T CLOCK HOSTCRC WORKCRC RAWCRC ADDR/SIZE=VALUE ..." (the chip writes in order; CRC-32 of the
// host interface 0x400-0xFFF and the work area 0x7000-0x9DFF with --mask ADDR:BITS's bits left out, then both areas'
// whole CRCs XORed); with --boot first "boot WRITES HOSTCRC WORKCRC CHIPCRC ...":
// the reset's writes, the host interface, the work area to 0x9FC3 and the chip's registers.
#include "drv_native.h"
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <string>
#include <vector>
#include <map>

using namespace drv;

namespace {
struct Write { u32 a; u8 n; u32 v; };

struct BenchChip : Chip {
    u8 r[0x1000] = {};
    std::vector<Write> log;
    u8 rd8(u32 o) override { return r[o]; }
    u16 rd16(u32 o) override { return (u16)(r[o] << 8 | r[o + 1]); }
    u32 rd32(u32 o) override { return (u32)r[o] << 24 | r[o + 1] << 16 | r[o + 2] << 8 | r[o + 3]; }
    void wr8(u32 o, u8 v) override { r[o] = v; log.push_back({CHIP + o, 1, v}); }
    void wr16(u32 o, u16 v) override { r[o] = (u8)(v >> 8); r[o + 1] = (u8)v; log.push_back({CHIP + o, 2, v}); }
    void wr32(u32 o, u32 v) override
    {
        r[o] = (u8)(v >> 24); r[o + 1] = (u8)(v >> 16); r[o + 2] = (u8)(v >> 8); r[o + 3] = (u8)v;
        log.push_back({CHIP + o, 4, v});
    }
};

u32 crc32(const u8 *p, size_t n)
{
    static u32 t[256];
    if (!t[1])
        for (u32 i = 0; i < 256; i++) {
            u32 c = i;
            for (int k = 0; k < 8; k++) c = c & 1 ? 0xEDB88320u ^ (c >> 1) : c >> 1;
            t[i] = c;
        }
    u32 c = 0xFFFFFFFF;
    for (size_t i = 0; i < n; i++) c = t[(c ^ p[i]) & 0xFF] ^ (c >> 8);
    return c ^ 0xFFFFFFFF;
}

struct Event { std::string kind; u32 a; std::vector<u8> bytes; };

std::vector<u8> hex(const char *s)
{
    std::vector<u8> out;
    for (; s[0] && s[1]; s += 2) {
        unsigned v;
        if (sscanf(s, "%2x", &v) != 1) break;
        out.push_back((u8)v);
    }
    return out;
}

void dump(const char *prefix, const char *what, const u8 *p, size_t n)
{
    std::string path = std::string(prefix) + what;
    FILE *f = fopen(path.c_str(), "wb");
    if (!f) { fprintf(stderr, "drvbench: cannot write %s\n", path.c_str()); exit(1); }
    fwrite(p, 1, n, f);
    fclose(f);
}
}  // namespace

int main(int argc, char **argv)
{
    const char *ram_path = 0, *sched = 0, *out = 0, *dump_prefix = "drvbench";
    struct Mask { u32 a; u8 bits; };
    std::vector<Mask> masks;
    bool boot = false;
    long ticks = 600, dump_at = -1;
    for (int i = 1; i < argc; i++) {
        if (!strcmp(argv[i], "--boot")) boot = true;
        else if (!strcmp(argv[i], "--ticks") && i + 1 < argc) ticks = atol(argv[++i]);
        else if (!strcmp(argv[i], "--sched") && i + 1 < argc) sched = argv[++i];
        else if (!strcmp(argv[i], "--out") && i + 1 < argc) out = argv[++i];
        else if (!strcmp(argv[i], "--dump-at") && i + 1 < argc) dump_at = atol(argv[++i]);
        else if (!strcmp(argv[i], "--dump") && i + 1 < argc) dump_prefix = argv[++i];
        else if (!strcmp(argv[i], "--mask") && i + 1 < argc) {
            unsigned a, b;
            if (sscanf(argv[++i], "%x:%x", &a, &b) == 2) masks.push_back({a, (u8)b});
        }
        else ram_path = argv[i];
    }
    if (!ram_path) { fprintf(stderr, "usage: drvbench RAM.bin [--boot] [--ticks N] [--sched FILE] [--out LOG]\n"); return 1; }
    static u8 ram[0x100000];
    FILE *f = fopen(ram_path, "rb");
    if (!f) { fprintf(stderr, "drvbench: cannot read %s\n", ram_path); return 1; }
    size_t got = fread(ram, 1, 0x80000, f);
    fclose(f);
    if (got != 0x80000) { fprintf(stderr, "drvbench: %s is not 512 KB\n", ram_path); return 1; }
    std::map<long, std::vector<Event>> ev;
    if (sched) {
        FILE *s = fopen(sched, "r");
        if (!s) { fprintf(stderr, "drvbench: cannot read %s\n", sched); return 1; }
        static char line[1 << 20];
        while (fgets(line, sizeof line, s)) {
            static char b[1 << 20];
            long t; char kind[8]; char a[32];
            b[0] = 0;
            int k = sscanf(line, "%ld %7s %31s %s", &t, kind, a, b);
            if (k < 3) continue;
            Event e{kind, (u32)strtoul(a, 0, 16), hex(b)};
            ev[t].push_back(e);
        }
        fclose(s);
    }
    BenchChip chip;
    init(ram, &chip);
    char why[256];
    if (!image_ok(why, sizeof why)) { fprintf(stderr, "drvbench: %s\n", why); return 1; }
    FILE *o = out ? fopen(out, "w") : stdout;
    if (!o) { fprintf(stderr, "drvbench: cannot write %s\n", out); return 1; }
    auto put_writes = [&](const std::vector<Write> &w) {
        for (const Write &x : w) fprintf(o, " %06X/%u=%X", x.a, x.n, x.v);
        fprintf(o, "\n");
    };
    if (boot) {
        reset();
        fprintf(o, "boot %zu %08X %08X %08X", chip.log.size(), crc32(ram + 0x400, 0xC00), crc32(ram + 0x7000, 0x2FC4),
                crc32(chip.r, 0x1000));
        put_writes(chip.log);
    } else {
        resume();
    }
    u64 clock = 0, next_a = 0, next_b = 0;
    // a tick's (or an extra pass's) line: the CRCs with --mask's bits left out, both areas' whole CRCs (a tick that
    // differs in masked bits only), the chip writes
    auto put_line = [&](long t, u64 clk) {
        static u8 hw[0xC00 + 0x2E00];
        memcpy(hw, ram + 0x400, 0xC00);
        memcpy(hw + 0xC00, ram + 0x7000, 0x2E00);
        for (const Mask &m : masks) {
            if (m.a >= 0x400 && m.a < 0x1000) hw[m.a - 0x400] &= (u8)~m.bits;
            if (m.a >= 0x7000 && m.a < 0x9E00) hw[0xC00 + m.a - 0x7000] &= (u8)~m.bits;
        }
        fprintf(o, "%ld %llu %08X %08X %08X", t, (unsigned long long)clk, crc32(hw, 0xC00), crc32(hw + 0xC00, 0x2E00),
                crc32(ram + 0x400, 0xC00) ^ crc32(ram + 0x7000, 0x2E00));
        put_writes(chip.log);
    };
    auto period = [&](u32 reg) {
        u32 v = (u32)chip.r[reg] << 8 | chip.r[reg + 1];
        u32 p = (256 - (v & 0xFF)) << ((v >> 8) & 7);
        return p ? p : 1u;
    };
    for (long t = 0; t < ticks; t++) {
        auto it = ev.find(t);
        if (it != ev.end())
            for (const Event &e : it->second) {
                if (e.kind == "w") {
                    for (size_t i = 0; i < e.bytes.size(); i++) ram[(e.a + i) & 0x7FFFF] = e.bytes[i];
                } else if (e.kind == "pass") {             // a main-loop pass with no timer event: its line "p T ..."
                    chip.log.clear();
                    pass();
                    if (chip.r[0x423] & 0x40) chip.r[0x421] &= ~0x40;
                    fprintf(o, "p");
                    put_line(t, clock);
                } else if (e.kind == "cmd") {
                    int k = 0;
                    for (; k < 8; k++) if (!ram[0x700 + 16 * k]) break;
                    if (k == 8) { fprintf(stderr, "drvbench: tick %ld: no free command block\n", t); return 1; }
                    u32 b = 0x700 + 16 * k;
                    for (size_t i = 0; i < e.bytes.size() && i < 14; i++) ram[b + 2 + i] = e.bytes[i];
                    ram[b] = (u8)e.a; ram[b + 1] = 0;
                }
            }
        chip.log.clear();
        if (next_b <= next_a) {
            clock = next_b;
            interrupt(2);
            next_b = clock + period(0x41A);
        } else {
            clock = next_a;
            chip.r[0x421] |= 0x40;
            next_a = clock + period(0x418);
        }
        pass();
        if (chip.r[0x423] & 0x40) chip.r[0x421] &= ~0x40;
        put_line(t, clock);
        if (t == dump_at) {
            dump(dump_prefix, ".ram.bin", ram, 0x80000);
            dump(dump_prefix, ".chip.bin", chip.r, 0x1000);
        }
    }
    if (out) fclose(o);
    const Stats &st = stats();
    fprintf(stderr, "drvbench: %ld ticks, %llu passes, %llu interrupts, %llu cross-file calls, %llu chip writes\n", ticks,
            (unsigned long long)st.passes, (unsigned long long)st.interrupts, (unsigned long long)st.calls,
            (unsigned long long)st.chip_writes);
    return 0;
}
