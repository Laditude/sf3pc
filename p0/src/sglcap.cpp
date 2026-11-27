// SGL-level capture (TEST HOOKS, docs/SGL_PATH.md section 6): the master's command stream to SGL's slave dispatcher,
// recorded at the hand-over point the SGL-level 3D path takes, and every VDP1 command drawn traced back to it.
//
// The hand-over: 1ST's C (sgl_cmd_queue_obj, sgl_cmd_polygon, sgl_cmd_sprite, sgl_cmd_quad, sgl_cmd_dma, the light,
// projection and state setters, sgl_slave_call, sgl_frame_synch) writes typed commands at GBR+72 (0x060FFC48) and
// signals the slave (MINIT); the slave's dispatcher (kept SH-2, 0x060157E4) runs each from GBR+68: the type word picks
// a handler from the table at 0x06015854 (type & 124), whose 36-byte records (a VDP1 command with its depth in the
// unused last halfword, a link) are pushed onto 128 depth buckets; SGL's SCU DMA (indirect, the table at 0x06021488)
// gathers them into VDP1 VRAM from 0x25C00060 at the V-blank-out. On the PC the slave runs at each signal
// (slave.cpp), so the stream is complete and in order there.
//
//   --sgl-capture PREFIX  [--sgl-mode trace|stream]  [--sgl-frames A-B[,C-D...]]
//
// trace (default): inside the frame ranges (from 4 frames before each, so the lists drawn first are covered) the slave
//   runs traced (runtime/sh2 run_traced): each command is recorded where the dispatcher reads it (0x060157FC: R4 at
//   its type word) to where the loop takes R4 back (0x0601580C), so the lengths are the dispatcher's own; every store
//   the slave makes meanwhile tags its 4-byte word with the command's sequence number (decoded from the opcode before
//   it runs; the cache's purge and address areas write nothing on the PC and are skipped); the 36-byte records a type
//   40 command links (the master built them) get its number. DMA copies (SCU, SH-2) carry tags, source addresses and
//   the written value into a VRAM shadow. Where VDP1 starts drawing (a frame-buffer change with PTMR 2, as the
//   window's latch), the list in VRAM is walked as VDP1 walks it and each drawn command is traced: the tags of its
//   words (a word the CPU wrote since its DMA, seen by the value, has none), else its DMA source, else "cpu".
//   PREFIX.cap: per range frame the commands (C) and the drawn VDP1 commands (D), with the models type 20 names (M);
//   PREFIX.sum: one line per drawing start in the ranges.
// stream: no tracing; at each signal the new part of the stream ([GBR+68, GBR+72), or from the buffer's base after
//   the master restarted it) is copied as a production capture would, and each type 20 model's tables hashed (FNV-1a
//   over points, polygons and attributes: an upper bound for keying models by content). Timed per frame (steady
//   clock); PREFIX.sum: per frame signals, commands, bytes, models, unparsed commands, microseconds (all; hashing),
//   the commands per type (type / 4), the signals by submitting unit (the latest non-1ST function entered); the
//   totals at exit.
// The addresses are those of S3's 1ST from the original disc (a builder image's relinked 1ST: not checked). Nothing here
// changes the game: the hooks only read memory and the run's own shadow arrays.
#include "sat.h"
#include "sh2.h"
#include "frontend.h"
#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <string>
#include <vector>
#include <map>
#include <algorithm>

bool g_sglcap_on;                       // any capture (slave.cpp, io.cpp, onchip.cpp, sched.cpp test it)
bool g_sglcap_trace;                    // the slave runs traced now
u32 sched_ring(int back);               // sched.cpp
const char *unit_resident_at(u32 a);    // dispatch.cpp

namespace {

const u32 DISP_READ = 0x060157FC;       // the dispatcher's loop: R4 at the command's type word
const u32 DISP_BACK = 0x0601580C;       // after the handler: R4 at the next command
const u32 STREAM_READ = 0x060FFC44;     // GBR+68: the slave's read pointer
const u32 STREAM_WRITE = 0x060FFC48;    // GBR+72: the master's write pointer
const u32 STREAM_BASE = 0x0602149C;     // the stream buffer's base (or 0x20000000)
const u32 SLAVE_STORE = 0xFFFFFFFF;     // a VRAM word's source: the slave's own store

int g_mode;                             // 1 trace, 2 stream
FILE *g_cap, *g_sum;
std::vector<std::pair<u32, u32>> g_ranges;      // frames to trace and report
std::vector<u32> g_tag_h, g_tag_l, g_tag_v, g_src_v, g_val_v;
u32 g_seq, g_cur;                       // the last command's number; the command running (0: none)
u32 g_cur_start;
u32 g_submit_fn;                        // the latest game function entered before the signal (not SGL's own)

struct Cmd { u32 frame, type, addr, len, fn; };
std::map<u32, Cmd> g_cmds;              // by number (trace mode, inside the ranges)

static inline u32 fold(u32 a) { return sh2::fold(a); }

u32 *tag_slot(u32 a)
{
    if (a - 0x06000000u < 0x00100000u) return &g_tag_h[(a - 0x06000000u) >> 2];
    if (a - 0x00200000u < 0x00100000u) return &g_tag_l[(a - 0x00200000u) >> 2];
    if (a - 0x05C00000u < 0x00080000u) return &g_tag_v[(a - 0x05C00000u) >> 2];
    return nullptr;
}

bool in_ranges(u32 f, u32 before)
{
    for (auto &r : g_ranges)
        if (f + before >= r.first && f <= r.second) return true;
    return false;
}

void tag(u32 ea, int size, u32 seq)
{
    if (sh2::cache_control(ea)) return;
    u32 a = fold(ea);
    if (u32 *t = tag_slot(a & ~3u)) *t = seq;
    if (((a & 3) + (u32)size) > 4)
        if (u32 *t = tag_slot((a & ~3u) + 4)) *t = seq;
    if (a - 0x05C00000u < 0x00080000u) g_src_v[(a - 0x05C00000u) >> 2] = SLAVE_STORE;   // the slave wrote VRAM itself
}

// the store the instruction at pc is about to make (before it runs): its address and size, or size 0
int store_of(sh2::Cpu &c, u32 op, u32 *ea)
{
    u32 n = op >> 8 & 15, m = op >> 4 & 15;
    switch (op >> 12) {
    case 0x0:
        if ((op & 0xF) >= 4 && (op & 0xF) <= 6) { *ea = c.r[0] + c.r[n]; return 1 << ((op & 0xF) - 4); }
        return 0;
    case 0x1: *ea = c.r[n] + (op & 15) * 4; return 4;
    case 0x2:
        if ((op & 0xF) <= 2) { *ea = c.r[n]; return 1 << (op & 0xF); }
        if ((op & 0xF) >= 4 && (op & 0xF) <= 6) { int s = 1 << ((op & 0xF) - 4); *ea = c.r[n] - s; return s; }
        return 0;
    case 0x4:
        if ((op & 0xFF) == 0x1B) { *ea = c.r[n]; return 1; }                                    // tas.b @Rn
        if ((op & 0xF) == 2 || (op & 0xF) == 3) { *ea = c.r[n] - 4; return 4; }                 // sts.l / stc.l @-Rn
        return 0;
    case 0x8:
        if ((op & 0xF00) == 0x000) { *ea = c.r[m] + (op & 15); return 1; }                       // mov.b R0,@(d,Rn)
        if ((op & 0xF00) == 0x100) { *ea = c.r[m] + (op & 15) * 2; return 2; }                   // mov.w R0,@(d,Rn)
        return 0;
    case 0xC:
        switch (op >> 8 & 15) {
        case 0: *ea = c.gbr + (op & 0xFF); return 1;
        case 1: *ea = c.gbr + (op & 0xFF) * 2; return 2;
        case 2: *ea = c.gbr + (op & 0xFF) * 4; return 4;
        case 0xD: case 0xE: case 0xF: *ea = c.gbr + c.r[0]; return 1;                           // and/xor/or.b @(R0,GBR)
        }
        return 0;
    }
    return 0;
}

void cmd_begin(u32 r4)
{
    u32 a = fold(r4);
    g_cur = ++g_seq;
    g_cur_start = a;
    u32 type = rd32(a);
    g_cmds[g_cur] = Cmd{g_frames, type, a, 0, g_submit_fn};
    if ((type & 124) == 40) {                   // records the master built, linked in place: p[1], downward by 36
        u32 rec = fold(rd32(a + 4)), cnt = rd32(a + 8);
        for (u32 k = 0; k < cnt && k < 64; k++)
            for (u32 w = 0; w < 36; w += 4)
                if (u32 *t = tag_slot(rec - 36 * k + w)) *t = g_cur;
    }
}

void cmd_end(u32 r4)
{
    if (!g_cur) return;
    u32 a = fold(r4);
    Cmd &c = g_cmds[g_cur];
    c.len = a > g_cur_start && a - g_cur_start < 4096 ? (a - g_cur_start) / 4 : 0;
    if (g_cap) {
        fprintf(g_cap, "C %u %u %u %08X %u %08X %s", g_cur, c.frame, c.type, c.addr, c.len, c.fn,
                c.fn ? (unit_resident_at(c.fn) ? unit_resident_at(c.fn) : "?") : "-");
        for (u32 k = 0; k < c.len && k < 24; k++) fprintf(g_cap, " %08X", rd32(c.addr + 4 * k));
        fputc('\n', g_cap);
        if ((c.type & 124) == 20 && c.len >= 6) {   // the model: points, polygons, attributes (SGL's object layout)
            u32 npts = rd32(c.addr + 4), pts = fold(rd32(c.addr + 8)), npol = rd32(c.addr + 12),
                pol = fold(rd32(c.addr + 16)), att = fold(rd32(c.addr + 20));
            if (npts < 4096 && npol < 4096 && mem_mapped(pts) && mem_mapped(pol) && mem_mapped(att)) {
                // the slave's state it draws with: the projection (GBR+108), the light (+88, +92, +96), the depth
                // shift (+173), the texture table (+60), the screen window (+140, +156)
                fprintf(g_cap, "M %u S %X %X %X %X %X %X %X %X\n", g_cur, rd32(0x060FFC6C), rd32(0x060FFC58),
                        rd32(0x060FFC5C), rd32(0x060FFC60), rd8(0x060FFCAD), rd32(0x060FFC3C), rd32(0x060FFC8C),
                        rd32(0x060FFC9C));
                fprintf(g_cap, "M %u P", g_cur);
                for (u32 k = 0; k < npts * 3; k++) fprintf(g_cap, " %X", rd32(pts + 4 * k));
                fprintf(g_cap, "\nM %u Q", g_cur);          // polygons: normal (3 longs), 4 vertex numbers (halfwords)
                for (u32 k = 0; k < npol * 5; k++) fprintf(g_cap, " %X", rd32(pol + 4 * k));
                fprintf(g_cap, "\nM %u A", g_cur);          // attributes: 12 bytes each
                for (u32 k = 0; k < npol * 3; k++) fprintf(g_cap, " %X", rd32(att + 4 * k));
                fputc('\n', g_cap);
            }
        }
    }
    g_cur = 0;
}

void trace_fn(sh2::Cpu &c, u32 pc, void *)
{
    if (pc == DISP_READ) cmd_begin(c.r[4]);
    else if (pc == DISP_BACK) cmd_end(c.r[4]);
    u32 ea, op = c.ld16(pc);
    if (int s = store_of(c, op, &ea)) tag(ea, s, g_cur);
}

// ---- stream mode ----
struct FrameCost { u32 signals, cmds, bytes, models, unparsed; u64 ns, ns_hash; u32 bytypes[32]; };
FrameCost g_fc;
std::map<std::string, u32> g_units;      // the frame's submitters by unit (not timed)
std::vector<u32> g_slice;
u64 g_tot_ns, g_max_ns, g_frames_n, g_tot_bytes, g_tot_cmds;
std::vector<u64> g_ns_list;
// command lengths in words by type (type & 124) / 4, measured by trace mode (the dispatcher's own walk); 0 unknown
const u8 LEN[18] = {1, 1, 2, 2, 7, 18, 9, 7, 0, 4, 4, 1, 3, 2, 2, 2, 2, 2};

u32 fnv(u32 h, u32 a, u32 n)
{
    for (u32 i = 0; i < n; i++) h = (h ^ rd8(a + i)) * 16777619u;
    return h;
}

void stream_signal(void)
{
    auto t0 = std::chrono::steady_clock::now();
    u32 rd = fold(rd32(STREAM_READ)), wr = fold(rd32(STREAM_WRITE));
    if (wr < rd) rd = fold(rd32(STREAM_BASE) | 0x20000000);
    g_fc.signals++;
    if (wr > rd && wr - rd < 0x10000) {
        u32 n = (wr - rd) / 4;
        size_t at = g_slice.size();
        g_slice.resize(at + n);
        memcpy(&g_slice[at], sat_ptr(rd), n * 4);          // the capture: the words as they are (Saturn order)
        g_fc.bytes += n * 4;
        for (u32 p = rd; p < wr;) {
            u32 type = rd32(p), k = (type & 124) / 4, len = k < 18 ? LEN[k] : 0;
            if (!len) { g_fc.unparsed++; break; }
            g_fc.cmds++;
            g_fc.bytypes[k]++;
            if (k == 5) {
                u32 npts = rd32(p + 4), pts = fold(rd32(p + 8)), npol = rd32(p + 12), pol = fold(rd32(p + 16)),
                    att = fold(rd32(p + 20));
                if (npts < 4096 && npol < 4096 && mem_mapped(pts) && mem_mapped(pol) && mem_mapped(att)) {
                    auto th = std::chrono::steady_clock::now();
                    u32 h = fnv(2166136261u, pts, npts * 12);
                    h = fnv(h, pol, npol * 20);
                    h = fnv(h, att, npol * 12);
                    g_slice.push_back(h);
                    g_fc.ns_hash += (u64)std::chrono::duration_cast<std::chrono::nanoseconds>(
                        std::chrono::steady_clock::now() - th).count();
                    g_fc.models++;
                }
            }
            p += len * 4;
        }
    }
    g_fc.ns += (u64)std::chrono::duration_cast<std::chrono::nanoseconds>(std::chrono::steady_clock::now() - t0).count();
}

void stream_frame(u32 frame)
{
    if (g_sum) {
        fprintf(g_sum, "%u %u %u %u %u %u %llu %llu", frame, g_fc.signals, g_fc.cmds, g_fc.bytes, g_fc.models,
                g_fc.unparsed, (unsigned long long)(g_fc.ns / 1000), (unsigned long long)(g_fc.ns_hash / 1000));
        for (int k = 0; k < 18; k++) fprintf(g_sum, " %u", g_fc.bytypes[k]);
        for (auto &u : g_units) fprintf(g_sum, " %s=%u", u.first.c_str(), u.second);
        fputc('\n', g_sum);
    }
    g_units.clear();
    g_tot_ns += g_fc.ns;
    g_ns_list.push_back(g_fc.ns);
    if (g_fc.ns > g_max_ns) g_max_ns = g_fc.ns;
    g_frames_n++;
    g_tot_bytes += g_fc.bytes;
    g_tot_cmds += g_fc.cmds;
    memset(&g_fc, 0, sizeof g_fc);
    g_slice.clear();
}

// ---- the drawn list ----
const char *kind_of(u16 ctrl)
{
    static const char *K[16] = {"sprite", "scaled", "distorted", "?3", "polygon", "polyline", "line", "?7", "userclip",
                                "sysclip", "local", "?11", "?12", "?13", "?14", "?15"};
    return K[ctrl & 15];
}

void drawn_list(u32 frame)
{
    bool detail = g_cap && in_ranges(frame, 0);
    u32 at = 0, ret = 0, n = 0;
    bool have_ret = false;
    std::map<std::string, u32> cnt;
    while (n < 20000) {
        u32 a = 0x05C00000 + at;
        u16 ctrl = rd16(a);
        if (ctrl & 0x8000) break;
        u32 link = (u32)rd16(a + 2) * 8, jp = ctrl >> 12 & 7, next = at + 32;
        if (!(jp & 4)) {                         // not skipped: drawn (or a clip / local coordinate command)
            n++;
            // the owner: the commonest valid tag over words 0-6 (word 7 holds the depth)
            std::map<u32, int> tags;
            u32 src = 0;
            for (u32 w = 0; w < 7; w++) {
                u32 i = (at >> 2) + w;
                if (g_tag_v[i] && (g_src_v[i] == SLAVE_STORE || rd32(a + 4 * w) == g_val_v[i])) tags[g_tag_v[i]]++;
                if (!src) src = g_src_v[i];
            }
            u32 owner = 0; int best = 0;
            for (auto &t : tags) if (t.second > best) { best = t.second; owner = t.first; }
            std::string cls;
            auto ci = g_cmds.find(owner);
            if (owner && ci != g_cmds.end()) cls = "type" + std::to_string(ci->second.type & 124);
            else if (owner) cls = "stale";
            else if (src >= 0x060FFE1C && src < 0x060FFF00) cls = "header";
            else if (src) cls = "dma_untagged";
            else cls = "cpu";
            cnt[std::string(kind_of(ctrl)) + ":" + cls]++;
            if (detail) {
                fprintf(g_cap, "D %u %05X %s %u %s %u %08X", frame, at, kind_of(ctrl), owner, cls.c_str(),
                        (u32)tags.size(), src);
                for (u32 k = 0; k < 16; k++) fprintf(g_cap, " %04X", rd16(a + 2 * k));
                fputc('\n', g_cap);
            }
        }
        switch (jp & 3) {
        case 1: next = link; break;
        case 2: if (!have_ret) { ret = next; have_ret = true; } next = link; break;
        case 3: if (have_ret) { next = ret; have_ret = false; } break;
        }
        at = next & 0x7FFFF;
    }
    if (g_sum) {
        fprintf(g_sum, "%u %u", frame, n);
        for (auto &c : cnt) fprintf(g_sum, " %s=%u", c.first.c_str(), c.second);
        fputc('\n', g_sum);
    }
}

void at_exit(void)
{
    if (g_mode == 2 && g_frames_n) {
        std::vector<u64> v = g_ns_list;
        std::sort(v.begin(), v.end());
        u64 p50 = v[v.size() / 2], p99 = v[std::min(v.size() - 1, v.size() * 99 / 100)];
        char line[400];
        snprintf(line, sizeof line,
                 "sf3pc: SGL capture (stream): %llu frames, %llu commands, %.1f KB/frame, mean %.1f us, median %.1f us, "
                 "p99 %.1f us, max %.1f us per frame\n",
                 (unsigned long long)g_frames_n, (unsigned long long)g_tot_cmds, g_tot_bytes / 1024.0 / g_frames_n,
                 g_tot_ns / 1000.0 / g_frames_n, p50 / 1000.0, p99 / 1000.0, g_max_ns / 1000.0);
        fputs(line, stdout);
        if (g_sum) fprintf(g_sum, "# %s", line + 7);
    }
    if (g_cap) fclose(g_cap);
    if (g_sum) fclose(g_sum);
    g_cap = g_sum = nullptr;
}

} // namespace

// --sgl-capture PREFIX, --sgl-mode, --sgl-frames (main.cpp)
void sglcap_open(const char *prefix, const char *mode, const char *frames)
{
    g_mode = mode && !strcmp(mode, "stream") ? 2 : 1;
    for (const char *p = frames ? frames : ""; *p;) {
        char *e;
        u32 a = strtoul(p, &e, 10), b = a;
        if (*e == '-') b = strtoul(e + 1, &e, 10);
        g_ranges.push_back({a, b});
        p = *e ? e + 1 : e;
    }
    std::string pre = prefix;
    g_sum = fopen((pre + ".sum").c_str(), "w");
    if (!g_sum) fatal("--sgl-capture: cannot write %s.sum", prefix);
    if (g_mode == 1) {
        if (g_ranges.empty()) fatal("--sgl-capture: trace mode needs --sgl-frames");
        g_cap = fopen((pre + ".cap").c_str(), "w");
        if (!g_cap) fatal("--sgl-capture: cannot write %s.cap", prefix);
        g_tag_h.assign(0x40000, 0); g_tag_l.assign(0x40000, 0);
        g_tag_v.assign(0x20000, 0); g_src_v.assign(0x20000, 0); g_val_v.assign(0x20000, 0);
    }
    g_sglcap_on = true;
    atexit(at_exit);
}

sh2::TraceFn sglcap_trace_fn(void) { return trace_fn; }

// slave.cpp: the master signalled; before the slave runs
void sglcap_signal(void)
{
    g_submit_fn = 0;                             // the submitter: the latest entry outside 1ST (its builders, helpers)
    for (int b = 0; b < 64; b++) {
        u32 f = sched_ring(b);
        if (!f) break;
        const char *u = unit_resident_at(f);
        if (!u || strcmp(u, "s3_1st")) { g_submit_fn = f; break; }
    }
    if (g_mode == 2) {
        stream_signal();
        const char *u = g_submit_fn ? unit_resident_at(g_submit_fn) : nullptr;
        g_units[u ? u : "-"]++;
    }
}

// a DMA's write of one unit (io.cpp: the SCU's; onchip.cpp: the SH-2's), after it is made
void sglcap_copy(u32 src, u32 dst)
{
    if (g_mode != 1) return;
    u32 d = fold(dst), s = fold(src);
    u32 *td = tag_slot(d & ~3u);
    if (!td) return;
    u32 *ts = tag_slot(s & ~3u);
    *td = ts ? *ts : 0;
    if (d - 0x05C00000u < 0x00080000u) {
        u32 i = (d - 0x05C00000u) >> 2;
        g_src_v[i] = s;
        g_val_v[i] = rd32(0x25C00000 + (d & 0x7FFFC));
    }
}

// sched.cpp: each V-blank-in, after the frame-buffer decision (io_frame_end)
void sglcap_vblank_in(u32 frame)
{
    if (g_mode == 2) { stream_frame(frame); return; }
    g_sglcap_trace = in_ranges(frame + 1, 4);    // the next frame's slave runs
    if (in_ranges(frame, 0) && vdp1fb_changed() && (rd16(0x25D00004) & 3) == 2) drawn_list(frame);
    if (!g_sglcap_trace) {                       // outside the ranges: forget the commands (the tags stay)
        if (!g_cmds.empty() && !in_ranges(frame, 8)) g_cmds.clear();
    }
}
