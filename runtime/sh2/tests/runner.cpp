// The C++ side of difftest.py: runs each case of a case file on the interpreter and writes what happened.
//
//   sh2_runner CASES RESULTS        run the cases
//   sh2_runner --table OUT          the decoder's kind name for each of the 65536 opcodes (one per line)
//
// TestBus reproduces sh2emu.py's memory: flat regions, a sparse byte map for everything else (reads of unwritten bytes
// are 0), its division unit and DMA controller (sh2emu.py's _onchip) on writes at 0xFFFFFF00 and up. Each case runs
// twice: with every access on the Bus (each access logged, the log compared with sh2emu.py's) and with the regions that
// cover whole MBs in a memory table (the fast path the platform uses), whose final state must equal the first run's.
#include "../sh2.h"
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <vector>
#include <unordered_map>
#include <map>
#include <algorithm>
#include <chrono>

using namespace sh2;

struct Access { u32 kind_n, a, v; };     // kind_n: bit 8 write, low byte the size

struct TestBus : Bus {
    struct Region { u32 base, size; std::vector<u8> b; };
    std::vector<Region> regions;
    std::unordered_map<u64, u8> sparse;     // keys as sh2emu.py's: a + i does not wrap at 2^32
    std::vector<Access> log;
    bool logging = true;
    bool dma_refused = false;
    static const u32 DMA_LIMIT = 0x10000;   // transfers random code sets up can be 16M units: not run, case skipped
    Memory *mem = nullptr;

    Region *find(u32 a) {
        for (Region &r : regions)
            if (a - r.base < r.size) return &r;
        return nullptr;
    }
    u32 rd(u32 a, u32 n, bool fetch = false) {
        u32 v = 0;
        Region *r = find(a);
        if (r && a - r->base + n <= r->size) {
            const u8 *p = r->b.data() + (a - r->base);
            for (u32 i = 0; i < n; i++) v = v << 8 | p[i];
        } else {
            for (u32 i = 0; i < n; i++) {
                auto it = sparse.find((u64)a + i);
                v = v << 8 | (it == sparse.end() ? 0 : it->second);
            }
        }
        if (logging && !fetch) log.push_back({n, a, v});
        return v;
    }
    void wr(u32 a, u32 n, u32 v) {
        if (n < 4) v &= (1u << (8 * n)) - 1;
        if (logging) log.push_back({0x100 | n, a, v});
        Region *r = find(a);
        if (r && a - r->base + n <= r->size) {
            u8 *p = r->b.data() + (a - r->base);
            for (u32 i = 0; i < n; i++) p[i] = (u8)(v >> (8 * (n - 1 - i)));
        } else {
            for (u32 i = 0; i < n; i++) sparse[(u64)a + i] = (u8)(v >> (8 * (n - 1 - i)));
            if (a >= 0xFFFFFF00) onchip(a & ~3u);
        }
    }
    u32 reg(u32 a) {
        u32 v = 0;
        for (u32 i = 0; i < 4; i++) { auto it = sparse.find((u64)a + i); v = v << 8 | (it == sparse.end() ? 0 : it->second); }
        return v;
    }
    void setreg(u32 a, u32 v) { for (u32 i = 0; i < 4; i++) sparse[(u64)a + i] = (u8)(v >> (24 - 8 * i)); }

    // sh2emu.py's _onchip: the division unit (32/32 at DVDNT, 64/32 at DVDNTL) and the DMAC, both done at once
    void onchip(u32 a) {
        if (a == 0xFFFFFF04 || a == 0xFFFFFF14) {
            s64 d = (s32)reg(0xFFFFFF00);
            s64 n = a == 0xFFFFFF04 ? (s64)(s32)reg(a) : (s64)((u64)reg(0xFFFFFF10) << 32 | reg(0xFFFFFF14));
            bool same = (n < 0) == (d < 0);
            u64 un = n < 0 ? 0 - (u64)n : (u64)n, ud = d < 0 ? 0 - (u64)d : (u64)d;
            u32 q, rem;
            u64 uq = d ? un / ud : 0;
            if (d == 0 || uq > (same ? 0x7FFFFFFFull : 0x80000000ull)) {
                setreg(0xFFFFFF08, reg(0xFFFFFF08) | 1);
                q = same ? 0x7FFFFFFF : 0x80000000; rem = 0;
            } else {
                u64 sq = same ? uq : 0 - uq;
                q = (u32)sq;
                rem = (u32)((u64)n - sq * (u64)d);
            }
            setreg(0xFFFFFF04, q); setreg(0xFFFFFF14, q); setreg(0xFFFFFF1C, q);
            setreg(0xFFFFFF10, rem); setreg(0xFFFFFF18, rem);
        } else if (a >= 0xFFFFFF80 && a < 0xFFFFFFB4 && (reg(0xFFFFFFB0) & 1)) {
            for (u32 ch : {0xFFFFFF80u, 0xFFFFFF90u}) {
                u32 chcr = reg(ch + 12);
                if ((chcr & 3) != 1) continue;
                u32 src = reg(ch), dst = reg(ch + 4), cnt = reg(ch + 8) & 0xFFFFFF;
                if (!cnt) cnt = 0x1000000;
                if (cnt > DMA_LIMIT) { dma_refused = true; return; }   // the case is skipped (difftest.py alike)
                u32 size = (u32[]){1, 2, 4, 16}[chcr >> 10 & 3];
                auto inc = [&](u32 m) -> u32 { return m == 1 ? size : m == 2 ? 0 - size : 0; };
                u32 ds = inc(chcr >> 14 & 3), ss = inc(chcr >> 12 & 3);
                u32 w = size < 4 ? size : 4;
                for (u32 i = 0; i < cnt; i++) {
                    for (u32 k = 0; k < (size == 16 ? 16u : 1u); k += 4) {
                        if (fold(dst + k) < 0xFFFFFE00) {
                            u32 v = rd(fold(src + k), w);
                            wr(fold(dst + k), w, v);
                            if (mem) mem->invalidate(fold(dst + k), w);
                        }
                    }
                    src += ss; dst += ds;
                }
                setreg(ch, src); setreg(ch + 4, dst); setreg(ch + 8, 0); setreg(ch + 12, chcr | 2);
            }
        }
    }

    u32 ld8(u32 a) override { return rd(a, 1); }
    u32 ld16(u32 a) override { return rd(a, 2); }
    u32 ld32(u32 a) override { return rd(a, 4); }
    void st8(u32 a, u32 v) override { wr(a, 1, v); }
    void st16(u32 a, u32 v) override { wr(a, 2, v); }
    void st32(u32 a, u32 v) override { wr(a, 4, v); }
    u32 fetch16(u32 a) override { return rd(a, 2, true); }
};

// ---- files ----
struct Reader {
    std::vector<u8> d; size_t p = 0;
    u32 u() { u32 v; if (p + 4 > d.size()) { fprintf(stderr, "case file too short\n"); exit(2); } memcpy(&v, &d[p], 4); p += 4; return v; }
};
static std::vector<u8> slurp(const char *path) {
    FILE *f = fopen(path, "rb");
    if (!f) { perror(path); exit(2); }
    std::vector<u8> d;
    u8 buf[1 << 16];
    size_t n;
    while ((n = fread(buf, 1, sizeof buf, f)) > 0) d.insert(d.end(), buf, buf + n);
    fclose(f);
    return d;
}
struct Writer {
    std::vector<u8> d;
    void u(u32 v) { u8 b[4]; memcpy(b, &v, 4); d.insert(d.end(), b, b + 4); }
};

struct Fill { u32 off, blob, blob_off, len; };
struct RegionDesc { u32 base, size; std::vector<Fill> fills; };
struct Case {
    u32 flags;
    u32 regs[23];
    u64 max_steps;
    u32 stop_pc;
    u32 call_addr, nargs, args[4], has_sp, sp;
    std::vector<u32> stack;
    std::vector<RegionDesc> regions;
    std::vector<std::pair<u64, u8>> sparse;
};

struct Outcome {
    u32 stop, ret;
    u32 regs[23];
    u64 steps;
};

static void setup(TestBus &bus, const Case &c, const std::vector<std::vector<u8>> &blobs) {
    bus.regions.clear();
    for (const RegionDesc &rd : c.regions) {
        TestBus::Region r{rd.base, rd.size, std::vector<u8>(rd.size)};
        for (const Fill &f : rd.fills) memcpy(r.b.data() + f.off, blobs[f.blob].data() + f.blob_off, f.len);
        bus.regions.push_back(std::move(r));
    }
    bus.sparse.clear();
    for (auto &s : c.sparse) bus.sparse[s.first] = s.second;
    bus.log.clear();
}

static bool g_cache_writes = false;                    // --cache-writes: sh2emu.py's PURGE_WRITES_RAM = True

static Outcome run_case(const Case &c, TestBus &bus, Memory &mem, const uintptr_t *table) {
    mem.set_memmap(table);
    mem.set_sh2emu_cache_writes(g_cache_writes);       // off: no-ops, as sh2emu.py now; on: folded (PURGE_WRITES_RAM)
    Cpu cpu(mem, bus, 0);
    for (int i = 0; i < 16; i++) cpu.r[i] = c.regs[i];
    cpu.pc = c.regs[16]; cpu.pr = c.regs[17]; cpu.set_sr(c.regs[18]); cpu.gbr = c.regs[19]; cpu.vbr = c.regs[20];
    cpu.mach = c.regs[21]; cpu.macl = c.regs[22];
    Outcome o{};
    if (c.flags & 1) {
        o.ret = cpu.call(c.call_addr, c.args, (int)c.nargs, c.has_sp ? &c.sp : nullptr, c.stack.data(),
                         (int)c.stack.size(), c.max_steps);
    } else {
        o.ret = 0;
        cpu.stop_pc = c.stop_pc;
        cpu.run(c.max_steps);
    }
    o.stop = cpu.last_stop();
    for (int i = 0; i < 16; i++) o.regs[i] = cpu.r[i];
    o.regs[16] = cpu.pc; o.regs[17] = cpu.pr; o.regs[18] = cpu.sr(); o.regs[19] = cpu.gbr; o.regs[20] = cpu.vbr;
    o.regs[21] = cpu.mach; o.regs[22] = cpu.macl;
    o.steps = cpu.steps;
    return o;
}

int main(int argc, char **argv) {
    for (int i = 1; i < argc; i++)                      // --cache-writes anywhere: removed before the positional parse
        if (!strcmp(argv[i], "--cache-writes")) { g_cache_writes = true; memmove(argv + i, argv + i + 1, (argc - i) * sizeof *argv); argc--; i--; }
    if (argc == 3 && !strcmp(argv[1], "--table")) {
        FILE *f = fopen(argv[2], "w");
        for (u32 op = 0; op < 65536; op++) fprintf(f, "%s\n", Cpu::kind_name(Cpu::kind_of((u16)op)));
        fclose(f);
        return 0;
    }
    // --bench N: each case's memory-table run repeated N times on one Memory (the decode cache warm, as in use; the
    // memory restored before each run), timed; no results written
    int bench = argc == 5 && !strcmp(argv[3], "--bench") ? atoi(argv[4]) : 0;
    if (argc != 3 && !bench) {
        fprintf(stderr, "usage: sh2_runner [--cache-writes] CASES RESULTS [--bench N] | --table OUT\n");
        return 2;
    }
    Reader in; in.d = slurp(argv[1]);
    if (in.u() != 0x43324853 || in.u() != 1) { fprintf(stderr, "not a case file (version 1)\n"); return 2; }
    u32 nblobs = in.u(), ncases = in.u();
    std::vector<std::vector<u8>> blobs(nblobs);
    for (auto &b : blobs) {
        u32 n = in.u();
        b.assign(in.d.begin() + in.p, in.d.begin() + in.p + n);
        in.p += (n + 3) & ~3u;
    }
    Writer out;
    out.u(0x52324853); out.u(ncases);
    u32 table_mismatch = 0, table_used = 0;
    u64 bus_steps = 0, table_steps = 0;
    double bus_secs = 0, table_secs = 0;
    typedef std::chrono::steady_clock clk;
    for (u32 ci = 0; ci < ncases; ci++) {
        Case c;
        c.flags = in.u();
        for (u32 &v : c.regs) v = in.u();
        c.max_steps = in.u(); c.max_steps |= (u64)in.u() << 32;
        c.stop_pc = in.u();
        c.call_addr = in.u(); c.nargs = in.u();
        for (u32 &v : c.args) v = in.u();
        c.has_sp = in.u(); c.sp = in.u();
        c.stack.resize(in.u());
        for (u32 &v : c.stack) v = in.u();
        c.regions.resize(in.u());
        for (RegionDesc &r : c.regions) {
            r.base = in.u(); r.size = in.u();
            r.fills.resize(in.u());
            for (Fill &f : r.fills) { f.off = in.u(); f.blob = in.u(); f.blob_off = in.u(); f.len = in.u(); }
        }
        c.sparse.resize(in.u());
        for (auto &s : c.sparse) { s.first = in.u(); s.first |= (u64)in.u() << 32; s.second = (u8)in.u(); }

        if (bench) {
            TestBus bb;
            Memory mb;
            bb.mem = &mb;
            bb.logging = false;
            static uintptr_t table[4096];
            u64 steps = 0;
            double secs = 0;
            for (int k = 0; k < bench; k++) {
                setup(bb, c, blobs);                       // fresh memory contents; the decoded code stays
                for (int i = 0; i < 4096; i++) table[i] = 1;
                for (TestBus::Region &r : bb.regions)
                    if (!(r.base & 0xFFFFF) && !(r.size & 0xFFFFF))
                        for (u32 o = 0; o < r.size; o += 0x100000)
                            table[(r.base + o) >> 20] = (uintptr_t)(r.b.data() + o) - (uintptr_t)(r.base + o);
                auto t0 = clk::now();
                Outcome o = run_case(c, bb, mb, table);
                double dt = std::chrono::duration<double>(clk::now() - t0).count();
                if (k) { steps += o.steps; secs += dt; }  // the first run decodes: not counted
            }
            table_steps += steps; table_secs += secs;
            printf("case %u: %llu instructions per run, %.1f M instructions/s (warm, %d runs)\n", ci,
                   (unsigned long long)(steps / (bench > 1 ? bench - 1 : 1)), secs ? steps / secs / 1e6 : 0.0, bench - 1);
            continue;
        }

        // run 1: everything on the Bus, logged
        TestBus bus;
        Memory mem;
        bus.mem = &mem;
        setup(bus, c, blobs);
        auto t0 = clk::now();
        Outcome a = run_case(c, bus, mem, nullptr);
        bus_secs += std::chrono::duration<double>(clk::now() - t0).count();
        bus_steps += a.steps;

        // run 2: whole-MB regions in a memory table (the platform's fast path), the rest on the Bus
        TestBus bus2;
        Memory mem2;
        bus2.mem = &mem2;
        bus2.logging = false;
        setup(bus2, c, blobs);
        static uintptr_t table[4096];
        bool any = false;
        for (int i = 0; i < 4096; i++) table[i] = 1;
        for (TestBus::Region &r : bus2.regions)
            if (!(r.base & 0xFFFFF) && !(r.size & 0xFFFFF) && r.size)
                for (u32 o = 0; o < r.size; o += 0x100000) {
                    u32 mb = (r.base + o) >> 20;
                    if (table[mb] == 1) { table[mb] = (uintptr_t)(r.b.data() + o) - (uintptr_t)(r.base + o); any = true; }
                }
        u32 table_ok = 2;                                  // 2: no region fit the table
        if (any) {
            table_used++;
            auto t1 = clk::now();
            Outcome b = run_case(c, bus2, mem2, table);
            table_secs += std::chrono::duration<double>(clk::now() - t1).count();
            table_steps += b.steps;
            bool same = a.stop == b.stop && a.ret == b.ret && a.steps == b.steps && !memcmp(a.regs, b.regs, sizeof a.regs);
            for (size_t i = 0; same && i < bus.regions.size(); i++) same = bus.regions[i].b == bus2.regions[i].b;
            same = same && bus.sparse == bus2.sparse;
            table_ok = same;
            if (!same) table_mismatch++;
        }

        out.u(a.stop); out.u(a.ret);
        for (u32 v : a.regs) out.u(v);
        out.u((u32)a.steps); out.u((u32)(a.steps >> 32));
        out.u((u32)bus.log.size());
        for (const Access &x : bus.log) { out.u(x.kind_n); out.u(x.a); out.u(x.v); }
        std::vector<std::pair<u64, u8>> sp(bus.sparse.begin(), bus.sparse.end());
        std::sort(sp.begin(), sp.end());
        out.u((u32)sp.size());
        for (auto &s : sp) { out.u((u32)s.first); out.u((u32)(s.first >> 32)); out.u(s.second); }
        out.u(table_ok | (bus.dma_refused || bus2.dma_refused ? 4 : 0));
    }
    if (bench) {
        printf("all: %.1f M instructions/s\n", table_secs ? table_steps / table_secs / 1e6 : 0.0);
        return 0;
    }
    FILE *f = fopen(argv[2], "wb");
    if (!f) { perror(argv[2]); return 2; }
    fwrite(out.d.data(), 1, out.d.size(), f);
    fclose(f);
    fprintf(stderr, "%u cases; table runs %u, table mismatches %u\n", ncases, table_used, table_mismatch);
    fprintf(stderr, "timing bus_steps=%llu bus_secs=%.6f table_steps=%llu table_secs=%.6f\n",
            (unsigned long long)bus_steps, bus_secs, (unsigned long long)table_steps, table_secs);
    return 0;
}
