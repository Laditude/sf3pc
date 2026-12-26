// vdpgpu: the GPU renderer against the CPU reference on VDP snapshots (tools/vdpsnap.py), the GPU path's gate:
// GPU = CPU at 1x, dot for dot. Also timings per frame and pictures at higher internal resolutions.
//
//   vdpgpu SNAP.vdps... | --dir DIR  [--pick-vram] [--pick-fb] [--pick-vram-split] [--pick-vram-cmd] [--vram K]
//          [--long-list K]  (SYNTHETIC: each snapshot's commands repeated K times, 0 = enough for 16,384 commands and
//          1,500 polygons, from a host command array past VDP1's room; see long_list_job)
//          [--max-cmds N] [--driver direct3d12|vulkan] [--debug] [--fuzz N [--seed S] [--fuzz-cmds K]]
//          [--out DIR] [--scales 2,4,8] [--time N] [--csv FILE] [--verbose] [--filter] [--mesh]
//
// Per snapshot, the inputs are prepared as vdpreplay prepares them (its test oracles --pick-vram, --pick-fb,
// --pick-vram-split, --pick-vram-cmd: the VDP1 VRAM copies and displayed buffer the emulator's frame was made from, chosen
// with the CPU reference), then both renderers run on the same inputs:
//   fb    the GPU's VDP1 framebuffer against the CPU's (all 512 x 256 dots)
//   vdp2  the GPU's VDP2 composing the CPU's framebuffer against the CPU's composition (VDP2 alone)
//   full  the GPU frame (its own VDP1 + VDP2) against the CPU frame
// One CSV line per snapshot on stdout; a summary on stderr. --out writes NAME_gpu1x.png (and NAME_gpuSx.png for
// --scales, NAME_diff.png where the 1x frames differ). --time N renders each snapshot N times at 1x, 4x, 8x and 2x.
#include "gpu_renderer.h"
#include "gpu_selftest.h"
#include "../ref/png_write.h"
#include "../ref/vdp1_ref.h"
#include "../ref/vdp2_ref.h"
#include <algorithm>
#include <array>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <filesystem>
#include <map>
#include <set>
#include <string>
#include <vector>

using namespace vdpref;
using namespace vdpgpu;

static double now_ms() { return (double)SDL_GetPerformanceCounter() * 1000.0 / (double)SDL_GetPerformanceFrequency(); }

// Nx check: VDP1's Nx framebuffer box-reduced to 1x against the 1x framebuffer (VDP2 is left out on purpose: its Nx detail is
// the point of Nx). The 16-bit words are taken as 3 channels of 5 bits (x 8). A reduced dot is "odd" when a channel lies
// outside the range of that channel over the 3 x 3 dots around it in the 1x framebuffer by more than `thresh` (an edge that
// moved by a dot, or was drawn finer, blends colours that are all in the neighbourhood; a crack showing what lies below, or
// a dot of a colour the 1x frame has nowhere near, is not). The first w x h dots (the display) are compared. Returns the
// count; `mark` (w * h, optional) gets 1 for odd dots.
static void fb_rgb(const std::vector<u16> &fb, int stride, int x, int y, int rgb[3])
{
    u16 v = fb[(size_t)y * stride + x];
    rgb[0] = (v & 31) << 3; rgb[1] = ((v >> 5) & 31) << 3; rgb[2] = ((v >> 10) & 31) << 3;
}

static long nx_odd_dots(const std::vector<u16> &f1, int w, int h, const std::vector<u16> &fn, int fnw, int S, int thresh, std::vector<u8> *mark)
{
    long odd = 0;
    if (mark) mark->assign((size_t)w * h, 0);
    for (int y = 0; y < h; y++)
        for (int x = 0; x < w; x++) {
            int avg[3] = {0, 0, 0};
            for (int dy = 0; dy < S; dy++)
                for (int dx = 0; dx < S; dx++) {
                    int q[3];
                    fb_rgb(fn, fnw, x * S + dx, y * S + dy, q);
                    for (int c = 0; c < 3; c++) avg[c] += q[c];
                }
            int lo[3] = {255, 255, 255}, hi[3] = {0, 0, 0};
            for (int dy = -1; dy <= 1; dy++)
                for (int dx = -1; dx <= 1; dx++) {
                    int q[3];
                    fb_rgb(f1, 512, std::min(std::max(x + dx, 0), w - 1), std::min(std::max(y + dy, 0), h - 1), q);
                    for (int c = 0; c < 3; c++) { lo[c] = std::min(lo[c], q[c]); hi[c] = std::max(hi[c], q[c]); }
                }
            bool bad = false;
            for (int c = 0; c < 3; c++) {
                int a = (avg[c] + S * S / 2) / (S * S);
                if (a < lo[c] - thresh || a > hi[c] + thresh) bad = true;
            }
            if (bad) { odd++; if (mark) (*mark)[(size_t)y * w + x] = 1; }
        }
    return odd;
}

static long count_rgb_diff(const std::vector<u8> &a, const std::vector<u8> &b)
{
    if (a.size() != b.size()) return -1;
    long d = 0;
    for (size_t i = 0; i < a.size(); i += 3) d += a[i] != b[i] || a[i + 1] != b[i + 1] || a[i + 2] != b[i + 2];
    return d;
}

// vdpreplay's input preparation and test oracles (runtime/video/ref/replay.cpp, same order and choices): they decide
// which of the emulator's buffers and which VDP1 VRAM copies (whole, split in list order, per command) the CPU
// reference draws from; the GPU then draws from exactly the same inputs. They measure the emulator's timing only.
struct Oracle {
    std::vector<u8> snap_vram;                  // the snapshot's own VDP1 VRAM (before --pick-vram)
    std::map<u32, const u8 *> cmd_vram;         // per command address: the copy its words and data come from
    std::map<u32, bool> cmd_vram_data;          // ... only its data
    int max_cmds = 1 << 30;
    int lag = 0, split = -100000, picks = 0;
};

struct PrepOpts {
    bool pick_vram = false, pick_fb = false, split = false, cmd = false;
    int force_vram = 2, max_cmds = 1 << 30;
};

static void prepare(VdpSnapshot &s, const PrepOpts &po, Oracle &orc)
{
    int w, h;
    Vdp2Ref::frame_size(s, w, h);
    if (po.pick_fb && !s.vdp1_fb.empty() && s.ref_w > 0) {
        long best = -1;
        int pick = -1;
        for (int k = 0; k < 2; k++) {
            std::vector<u16> e(512 * 256);
            for (int i = 0; i < 512 * 256; i++) e[i] = be16(&s.vdp1_fb[(size_t)k * 0x40000 + 2 * i]);
            std::vector<u8> pic;
            Vdp2Ref t;
            t.compose(s, e.data(), pic);
            int ox = std::max(0, (s.ref_w - w) / 2), oy = std::max(0, (s.ref_h - h) / 2);
            long d = 0;
            for (int y = 0; y < h; y++)
                for (int x = 0; x < w; x++) {
                    int bx = x + ox, by = y + oy;
                    if (bx >= s.ref_w || by >= s.ref_h) continue;
                    const u8 *p = &pic[((size_t)y * w + x) * 3], *q = &s.ref_rgb[((size_t)by * s.ref_w + bx) * 3];
                    d += p[0] != q[0] || p[1] != q[1] || p[2] != q[2];
                }
            if (best < 0 || d < best) { best = d; pick = k; }
        }
        s.display_override = pick;
    }
    Vdp1Ref v1;
    v1.max_cmds = orc.max_cmds = po.max_cmds;
    std::vector<u16> fb(512 * 256);
    int lag = 0;
    orc.snap_vram = s.vdp1_vram;
    const std::vector<u8> &snap_vram = orc.snap_vram;
    if (po.pick_vram && s.display_fb()) {
        long best = -1;
        std::vector<u8> base = s.vdp1_vram;
        const u8 *dfb = s.display_fb();
        for (int k = -1; k <= 1; k++) {
            const std::vector<u8> &cand = k == 0 ? base : s.vdp1_vram_alt[k < 0 ? 0 : 1];
            if (cand.size() != 0x80000) continue;
            s.vdp1_vram = cand;
            v1.draw_frame(s, fb.data());
            long d = 0;
            for (int y = 0; y < std::min(h, 256); y++)
                for (int x = 0; x < std::min(w, 512); x++) d += fb[y * 512 + x] != be16(dfb + 2 * (y * 512 + x));
            if (best < 0 || d < best) { best = d; lag = k; }
        }
        s.vdp1_vram = lag == 0 ? base : s.vdp1_vram_alt[lag < 0 ? 0 : 1];
    }
    if (po.force_vram >= -1 && po.force_vram <= 1) {
        if (po.force_vram && s.vdp1_vram_alt[po.force_vram < 0 ? 0 : 1].size() == 0x80000)
            s.vdp1_vram = s.vdp1_vram_alt[po.force_vram < 0 ? 0 : 1];
        lag = po.force_vram;
    }
    orc.lag = lag;
    struct OracleTry { long d; std::map<u32, const u8 *> cv; std::map<u32, bool> cvd; int split, picks; };
    std::vector<OracleTry> tries;
    int attempts = (po.split && po.cmd) ? 2 : 1;
    int vram_split = -100000, vram_cmd_picks = 0;
    for (int attempt = 0; attempt < attempts; attempt++) {
        bool use_split = po.split && attempt == 0, use_cmd = po.cmd;
        v1.cmd_vram.clear(); v1.cmd_vram_data.clear(); vram_split = -100000; vram_cmd_picks = 0;
        if (use_split && s.display_fb()) {
            const u8 *dfb = s.display_fb();
            auto diff_now = [&]() {
                v1.draw_frame(s, fb.data());
                long d = 0;
                for (int y = 0; y < std::min(h, 256); y++)
                    for (int x = 0; x < std::min(w, 512); x++) d += fb[y * 512 + x] != be16(dfb + 2 * (y * 512 + x));
                return d;
            };
            long best = diff_now();
            std::vector<u32> addrs = v1.cmd_addr;
            int nc = (int)addrs.size();
            std::vector<const u8 *> cands;
            for (int k = -1; k <= 1; k++) {
                if (k == lag) continue;
                const std::vector<u8> &c = k == 0 ? snap_vram : s.vdp1_vram_alt[k < 0 ? 0 : 1];
                if (c.size() == 0x80000) cands.push_back(c.data());
            }
            auto apply = [&](const u8 *cv, int S, bool tail) {
                v1.cmd_vram.clear(); v1.cmd_vram_data.clear();
                if (cv) for (int i = 0; i < nc; i++) if ((i >= S) == tail) v1.cmd_vram[addrs[i]] = cv;
            };
            const u8 *bcv = nullptr; int bS = 0; bool btail = true;
            for (const u8 *cv : cands)
                for (int tail = 0; tail < 2; tail++) {
                    long lb = -1; int lS = 0;
                    for (int S = 0; S <= nc; S += 8) { apply(cv, S, tail); long d = diff_now(); if (lb < 0 || d < lb) { lb = d; lS = S; } }
                    for (int S = std::max(0, lS - 7); S <= std::min(nc, lS + 7); S++) {
                        apply(cv, S, tail); long d = diff_now(); if (d < lb) { lb = d; lS = S; }
                    }
                    if (lb < best) { best = lb; bcv = cv; bS = lS; btail = tail; }
                }
            apply(bcv, bS, btail);
            vram_split = bcv ? (btail ? bS : -bS - 1) : -100000;
        }
        if (use_cmd && s.display_fb()) {
            const u8 *dfb = s.display_fb();
            auto frame_diff = [&](long *per_cmd_bad, std::vector<int> *own) {
                v1.owner = own;
                v1.draw_frame(s, fb.data());
                long d = 0;
                for (int y = 0; y < std::min(h, 256); y++)
                    for (int x = 0; x < std::min(w, 512); x++) {
                        bool bad = fb[y * 512 + x] != be16(dfb + 2 * (y * 512 + x));
                        d += bad;
                        if (bad && own && per_cmd_bad && (*own)[y * 512 + x] >= 0) per_cmd_bad[(*own)[y * 512 + x]]++;
                    }
                v1.owner = nullptr;
                return d;
            };
            std::vector<const u8 *> cands;
            for (int k = -1; k <= 1; k++) {
                if (k == lag) continue;
                const std::vector<u8> &c = k == 0 ? snap_vram : s.vdp1_vram_alt[k < 0 ? 0 : 1];
                if (c.size() == 0x80000) cands.push_back(c.data());
            }
            std::vector<int> own;
            std::set<u32> picked_cmds;
            for (int pass = 0; pass < 4; pass++) {
                std::vector<long> bad(v1.cmd_addr.size() + 20000, 0);
                long best = frame_diff(bad.data(), &own);
                std::vector<std::pair<long, u32>> todo;
                for (size_t i = 0; i < v1.cmd_addr.size(); i++)
                    if (bad[i]) todo.push_back({bad[i], v1.cmd_addr[i]});
                std::sort(todo.rbegin(), todo.rend());
                bool changed = false;
                for (auto &t : todo) {
                    bool done = false;
                    auto had = v1.cmd_vram.find(t.second);
                    const u8 *prev = had == v1.cmd_vram.end() ? nullptr : had->second;
                    bool prev_data = v1.cmd_vram_data.count(t.second) != 0;
                    std::vector<const u8 *> opts = cands;
                    opts.push_back(s.vdp1_vram.data());
                    for (int data_only = 0; data_only < 2 && !done; data_only++)
                        for (const u8 *cv : opts) {
                            if (cv == prev && data_only == (int)prev_data) continue;
                            v1.cmd_vram[t.second] = cv;
                            v1.cmd_vram_data.erase(t.second);
                            if (data_only) v1.cmd_vram_data[t.second] = true;
                            long d = frame_diff(nullptr, nullptr);
                            if (d < best) { best = d; done = changed = true; picked_cmds.insert(t.second); break; }
                            if (prev) v1.cmd_vram[t.second] = prev; else v1.cmd_vram.erase(t.second);
                            v1.cmd_vram_data.erase(t.second);
                            if (prev_data) v1.cmd_vram_data[t.second] = true;
                        }
                }
                if (!changed) break;
            }
            vram_cmd_picks = (int)picked_cmds.size();
        }
        if (attempts > 1 && s.display_fb()) {
            const u8 *dfb = s.display_fb();
            v1.draw_frame(s, fb.data());
            long d = 0;
            for (int y = 0; y < std::min(h, 256); y++)
                for (int x = 0; x < std::min(w, 512); x++) d += fb[y * 512 + x] != be16(dfb + 2 * (y * 512 + x));
            tries.push_back({d, v1.cmd_vram, v1.cmd_vram_data, vram_split, vram_cmd_picks});
        }
    }
    if (tries.size() == 2) {
        const OracleTry &t = tries[1].d < tries[0].d ? tries[1] : tries[0];
        v1.cmd_vram = t.cv; v1.cmd_vram_data = t.cvd; vram_split = t.split; vram_cmd_picks = t.picks;
    }
    orc.cmd_vram = v1.cmd_vram;
    orc.cmd_vram_data = v1.cmd_vram_data;
    orc.split = vram_split;
    orc.picks = vram_cmd_picks;
}

// the oracle's choices as the GPU renderer's inputs: the copies other than the VRAM drawn from, per command its copy
static void oracle_gpu(const VdpSnapshot &s, const Oracle &orc, RenderOptions &o)
{
    o.vram_copies.clear();
    o.cmd_copy.clear();
    o.max_cmds = orc.max_cmds;
    for (auto &e : orc.cmd_vram) {
        if (e.second == s.vdp1_vram.data()) continue;       // the copy drawn from anyway
        int idx = -1;
        for (size_t i = 0; i < o.vram_copies.size(); i++) if (o.vram_copies[i] == e.second) idx = (int)i;
        if (idx < 0) { o.vram_copies.push_back(e.second); idx = (int)o.vram_copies.size() - 1; }
        o.cmd_copy[e.first] = {idx + 1, orc.cmd_vram_data.count(e.first) != 0};
    }
}

// Synthetic VDP1 lists (labelled fuzz_N; not states the game made): a random command list over random textures, for
// paths the game's frames rarely reach (half transparency over overlapping lines, shadow, MSB on, mesh, user clipping
// both ways, end codes, high-speed shrink, flips, zoom points, lines, skips, huge coordinates). Only the GPU = CPU
// comparison of the VDP1 framebuffer means anything here.
struct Rng {
    uint32_t s;
    uint32_t next() { s ^= s << 13; s ^= s >> 17; s ^= s << 5; return s; }
    int range(int lo, int hi) { return lo + (int)(next() % (uint32_t)(hi - lo + 1)); }
    bool chance(int pct) { return (int)(next() % 100) < pct; }
};

static void put16(std::vector<u8> &m, u32 a, u16 v) { m[a & 0x7FFFF] = (u8)(v >> 8); m[(a + 1) & 0x7FFFF] = (u8)v; }

static void fuzz_vram(VdpSnapshot &s, uint32_t seed, int ncmds)
{
    Rng r{seed * 2654435761u + 12345u};
    std::vector<u8> &m = s.vdp1_vram;
    // textures and tables from 0x10000: mostly opaque, some transparent dots and end codes
    for (u32 a = 0x10000; a < 0x80000; a += 2) {
        u16 v = (u16)r.next();
        int k = r.range(0, 99);
        if (k < 3) v = 0x7FFF;                                  // RGB end code
        else if (k < 6) v = 0;                                  // transparent
        else if (k < 9) v = (u16)(v | 0xF0F0);                  // 4- and 8-bit end codes
        else if (k < 80) v |= 0x8000;                           // opaque RGB
        put16(m, a, v);
    }
    // Gouraud tables at 0x8000
    for (u32 a = 0x8000; a < 0x9000; a += 2) put16(m, a, (u16)(r.next() & 0x7FFF));
    u32 a = 0;
    auto cmd = [&](u16 ctrl, u16 link, u16 pmod, u16 colr, u16 srca, u16 size, const s32 *v, u16 grda) {
        put16(m, a, ctrl); put16(m, a + 2, link); put16(m, a + 4, pmod); put16(m, a + 6, colr); put16(m, a + 8, srca);
        put16(m, a + 10, size);
        for (int i = 0; i < 8; i++) put16(m, a + 12 + 2 * i, (u16)v[i]);
        put16(m, a + 0x1C, grda); put16(m, a + 0x1E, 0);
        a += 32;
    };
    s32 v[8] = {0, 0, 0, 0, r.range(200, 352), r.range(150, 255), 0, 0};
    cmd(9, 0, 0, 0, 0, 0, v, 0);                                // system clip
    for (int k = 0; k < ncmds && a < 0x7FE0; k++) {
        int t = r.range(0, 99);
        if (t < 5) {                                            // user clip
            s32 u[8] = {0, 0, 0, 0, 0, 0, 0, 0};
            u[0] = r.range(0, 200); u[1] = r.range(0, 150); u[4] = u[0] + r.range(0, 200); u[5] = u[1] + r.range(0, 120);
            cmd(8, 0, 0, 0, 0, 0, u, 0);
            continue;
        }
        if (t < 8) {                                            // local coordinates
            s32 u[8] = {r.range(-40, 40), r.range(-40, 40), 0, 0, 0, 0, 0, 0};
            cmd(10, 0, 0, 0, 0, 0, u, 0);
            continue;
        }
        int type = r.range(0, 99) < 60 ? r.range(2, 4) : r.range(0, 99) < 50 ? r.range(0, 1) : r.range(5, 6);
        u16 ctrl = (u16)(type | (r.chance(40) ? 0x10 : 0) | (r.chance(40) ? 0x20 : 0));
        if (type == 1) ctrl |= (u16)(r.range(0, 15) << 8);
        if (r.chance(3)) ctrl |= 0x4000;                        // skip
        int mode = r.range(0, 5);
        u16 pmod = (u16)(r.range(0, 7) | mode << 3);
        if (r.chance(15)) pmod |= 0x40;                         // transparent dots drawn
        if (r.chance(30)) pmod |= 0x80;                         // end codes off
        if (r.chance(15)) pmod |= 0x100;                        // mesh
        if (r.chance(15)) pmod |= (u16)(r.chance(50) ? 0x400 : 0x600);   // user clip in / out
        if (r.chance(25)) pmod |= 0x1000;                       // high-speed shrink
        if (r.chance(3)) pmod |= 0x8000;                        // MSB on
        u16 colr = mode == 1 ? (u16)(0x8000 / 8 + r.range(0, 0x100)) : (u16)r.next();
        u16 srca = (u16)(0x10000 / 8 + r.range(0, 0xD000));
        u16 size = (u16)(r.range(1, 8) << 8 | r.range(1, r.chance(20) ? 255 : 48));
        bool huge = r.chance(4);
        int span = huge ? 3000 : r.chance(50) ? 40 : 160;
        int cx = r.range(-20, 340), cy = r.range(-20, 250);
        s32 q[8];
        for (int i = 0; i < 8; i += 2) { q[i] = cx + r.range(-span, span); q[i + 1] = cy + r.range(-span, span); }
        if (type == 1 && (ctrl & 0xF00)) { q[2] = r.range(-60, 120); q[3] = r.range(-60, 120); }   // width, height
        cmd(ctrl, 0, pmod, colr, srca, size, q, (u16)(0x8000 / 8 + r.range(0, 0x1F0)));
    }
    put16(m, a, 0x8000);                                        // end
}

static bool gpu_frame(GpuRenderer &g, const VdpSnapshot &s, const RenderOptions &o, FrameInfo *fi, double *total_ms)
{
    double t0 = now_ms();
    SDL_GPUCommandBuffer *cmd = SDL_AcquireGPUCommandBuffer(g.device());
    if (!cmd) return false;
    if (!g.render(cmd, s, o, fi)) { SDL_CancelGPUCommandBuffer(cmd); return false; }
    SDL_GPUFence *f = SDL_SubmitGPUCommandBufferAndAcquireFence(cmd);
    if (!f) return false;
    SDL_WaitForGPUFences(g.device(), true, &f, 1);
    SDL_ReleaseGPUFence(g.device(), f);
    if (total_ms) *total_ms = now_ms() - t0;
    return true;
}

// SYNTHETIC long command list (--long-list K): a real frame's commands repeated K times with screen offsets, drawn
// from a host command array (VdpSnapshot::host_cmds), past 1,500 polygons and past the 16,384 commands that VDP1's
// 512 KB could hold at all. Not a state the game made (the original game cannot make a list this long): the renderers
// only have to agree with each other and draw every command. Each copy is the snapshot's executed commands with the
// jump bits cleared and its own offset (local coordinates, system clip and user clips move with it); after each copy
// come a system clip over the whole frame buffer, local coordinates 0,0 and one marker polygon of a unique colour in
// its own cell right of the copies' area (x 320..511). Checks: CPU reference = GPU (frame buffer and picture), every
// marker found with its colour, the commands counted (CPU and GPU) as built, and, for the copies that fit before the
// first byte of data in VRAM, the same list drawn from VDP1 VRAM instead of the array equal to the array.
struct LongList {
    std::vector<u8> bytes;
    u32 slots = 0, copies = 0, per_copy = 0, polys = 0, polys_per_copy = 0;
    std::vector<u32> copy_first;        // first slot of each copy
};

static void put16b(u8 *p, u16 v) { p[0] = (u8)(v >> 8); p[1] = (u8)v; }

static s32 sx13(u16 v) { return (s32)((u32)(int16_t)v << 19) >> 19; }

static LongList build_long_list(const std::vector<std::array<u8, 32>> &orig, u32 copies)
{
    LongList L;
    L.copies = copies;
    L.per_copy = (u32)orig.size();
    for (const auto &c : orig) { int t = be16(c.data()) & 15; L.polys_per_copy += t >= 2 && t <= 4; }
    auto add = [&](const std::array<u8, 32> &c) { L.bytes.insert(L.bytes.end(), c.begin(), c.end()); L.slots++; };
    for (u32 i = 0; i < copies; i++) {
        L.copy_first.push_back(L.slots);
        s32 dx = -(s32)((i * 7) % 49), dy = -(s32)((i * 3) % 9);
        std::array<u8, 32> z{};
        std::array<u8, 32> loc = z;
        put16b(&loc[0], 10); put16b(&loc[0x0C], (u16)dx); put16b(&loc[0x0E], (u16)dy);
        add(loc);
        for (std::array<u8, 32> c : orig) {
            int t = be16(c.data()) & 15;
            put16b(&c[0], (u16)(be16(c.data()) & 0x8FFF)); put16b(&c[2], 0);       // linear
            if (t == 10) {
                put16b(&c[0x0C], (u16)(sx13(be16(&c[0x0C])) + dx)); put16b(&c[0x0E], (u16)(sx13(be16(&c[0x0E])) + dy));
            } else if (t == 9) {
                put16b(&c[0x14], (u16)std::max(0, (int)(be16(&c[0x14]) & 0x3FF) + dx));
                put16b(&c[0x16], (u16)std::max(0, (int)(be16(&c[0x16]) & 0x1FF) + dy));
            } else if (t == 8 || t == 11) {
                for (int o : {0x0C, 0x14}) put16b(&c[o], (u16)std::max(0, (int)(be16(&c[o]) & 0x3FF) + dx));
                for (int o : {0x0E, 0x16}) put16b(&c[o], (u16)std::max(0, (int)(be16(&c[o]) & 0x1FF) + dy));
            }
            add(c);
        }
        L.polys += L.polys_per_copy;
        std::array<u8, 32> sc = z;                              // marker: whole-buffer clip, no local offset, a polygon
        put16b(&sc[0], 9); put16b(&sc[0x14], 511); put16b(&sc[0x16], 255);
        add(sc);
        loc = z; put16b(&loc[0], 10);
        add(loc);
        std::array<u8, 32> mk = z;
        int x = 320 + (int)(i % 24) * 8, y = (int)(i / 24) * 8;
        put16b(&mk[0], 4); put16b(&mk[6], (u16)(0x8000 | (i + 1)));
        put16b(&mk[0x0C], (u16)x);       put16b(&mk[0x0E], (u16)y);
        put16b(&mk[0x10], (u16)(x + 6)); put16b(&mk[0x12], (u16)y);
        put16b(&mk[0x14], (u16)(x + 6)); put16b(&mk[0x16], (u16)(y + 6));
        put16b(&mk[0x18], (u16)x);       put16b(&mk[0x1A], (u16)(y + 6));
        add(mk);
        L.polys++;
    }
    std::array<u8, 32> end{};
    end[0] = 0x80;
    add(end);
    return L;
}

// the lowest VRAM byte the commands read as data (textures, colour tables, Gouraud tables)
static u32 data_floor(const std::vector<std::array<u8, 32>> &orig)
{
    u32 lo = 0x80000;
    for (const auto &c : orig) {
        int t = be16(c.data()) & 15;
        if (t >= 8) continue;
        u16 pmod = be16(&c[4]);
        if (t <= 3) lo = std::min<u32>(lo, (u32)be16(&c[8]) * 8);
        if ((pmod & 7) >= 4) lo = std::min<u32>(lo, (u32)be16(&c[0x1C]) * 8);
        if (t <= 3 && (pmod & 0x38) == 8) lo = std::min<u32>(lo, (u32)be16(&c[6]) * 8);
    }
    return lo;
}

static double median(std::vector<double> v);

static int long_list_job(GpuRenderer &g, const std::string &path, u32 copies_arg)
{
    VdpSnapshot s;
    std::string err;
    if (!load_snapshot(path.c_str(), s, err)) { fprintf(stderr, "%s: %s\n", path.c_str(), err.c_str()); return 1; }
    std::string name = "SYNTHETIC_long_list_" + std::filesystem::path(path).stem().string();
    // the snapshot's executed commands
    std::vector<u16> tmp(512 * 256);
    Vdp1Ref r0;
    r0.draw_frame(s, tmp.data());
    std::vector<std::array<u8, 32>> orig;
    for (u32 a : r0.cmd_addr) { std::array<u8, 32> c; memcpy(c.data(), &s.vdp1_vram[a], 32); orig.push_back(c); }
    u32 polys = 0;
    for (const auto &c : orig) { int t = be16(c.data()) & 15; polys += t >= 2 && t <= 4; }
    if (orig.empty()) { fprintf(stderr, "%s: no commands\n", name.c_str()); return 1; }
    u32 copies = copies_arg;
    if (!copies) {
        u32 per = (u32)orig.size() + 3;
        copies = std::max<u32>((16384 + per) / per + 1, polys ? (1500 + polys) / polys + 1 : 1);
    }
    if (copies > 768) { fprintf(stderr, "%s: %u copies would need more than the 768 marker cells: 768 used\n", name.c_str(), copies); copies = 768; }
    LongList L = build_long_list(orig, copies);
    printf("%s: %zu commands (%u polygons: types 2-4) a copy x %u copies = %u commands (%u bytes; VDP1 VRAM holds 16,384 "
           "commands in all), %u polygons\n", name.c_str(), orig.size(), polys, copies, L.slots, L.slots * 32, L.polys);
    // CPU reference from the array
    VdpSnapshot h = s;
    h.host_cmds = L.bytes.data();
    h.host_slots = L.slots;
    std::vector<u16> cfb(512 * 256);
    std::vector<int> owner;
    Vdp1Ref r1;
    r1.owner = &owner;
    double t0 = now_ms();
    r1.draw_frame(h, cfb.data());
    double cpu_ms = now_ms() - t0;
    Vdp2Ref r2;
    std::vector<u8> crgb;
    r2.compose(h, cfb.data(), crgb);
    // GPU from the array
    RenderOptions o;
    FrameInfo fi;
    double gpu_ms = 0;
    if (!gpu_frame(g, h, o, &fi, &gpu_ms)) { fprintf(stderr, "%s: GPU frame failed: %s\n", name.c_str(), SDL_GetError()); return 1; }
    std::vector<u16> gfb;
    int fw, fh;
    std::vector<u8> grgb;
    g.read_fb(gfb, fw, fh);
    g.read_output(grgb);
    long fb_diff = 0;
    for (int i = 0; i < 512 * 256; i++) fb_diff += (fw == 512 && fh == 256) ? cfb[i] != gfb[i] : 1;
    long full_diff = count_rgb_diff(crgb, grgb);
    // every marker found with its colour (CPU and GPU), every command counted
    u32 mk_cpu = 0, mk_gpu = 0;
    for (u32 i = 0; i < copies; i++) {
        int x = 320 + (int)(i % 24) * 8 + 3, y = (int)(i / 24) * 8 + 3;
        u16 want = (u16)(0x8000 | (i + 1));
        mk_cpu += cfb[y * 512 + x] == want;
        mk_gpu += (fw == 512 && fh == 256 && gfb[y * 512 + x] == want);
    }
    bool cmds_ok = (u32)r1.stats.commands == L.slots - 1 && (u32)fi.commands == L.slots - 1;
    // copies that own at least one dot of the final picture (later copies cover earlier ones: information only)
    std::vector<u8> owns(copies, 0);
    for (int p = 0; p < 512 * 256; p++) {
        int oi = owner[p];
        if (oi < 0) continue;
        u32 c = (u32)(std::upper_bound(L.copy_first.begin(), L.copy_first.end(), (u32)oi) - L.copy_first.begin()) - 1;
        if (c < copies) owns[c] = 1;
    }
    u32 owning = 0;
    for (u8 v : owns) owning += v;
    // the same list from VDP1 VRAM where it fits before the data: the first copies
    u32 floor_ = data_floor(orig);
    u32 fit = floor_ / 32 > 2 ? (floor_ / 32 - 2) / ((u32)orig.size() + 4) : 0;
    long vram_diff = -1, vram_cpu_diff = -1;
    if (fit >= 1) {
        LongList F = build_long_list(orig, std::min(fit, copies));
        VdpSnapshot v = s;
        memcpy(&v.vdp1_vram[0], F.bytes.data(), (size_t)F.slots * 32);
        VdpSnapshot hf = s;
        hf.host_cmds = F.bytes.data();
        hf.host_slots = F.slots;
        std::vector<u16> a(512 * 256), b(512 * 256), ga, gb;
        std::vector<u8> pa, pb;
        Vdp1Ref ra, rb;
        ra.draw_frame(v, a.data());
        rb.draw_frame(hf, b.data());
        vram_cpu_diff = 0;
        for (int i = 0; i < 512 * 256; i++) vram_cpu_diff += a[i] != b[i];
        if (gpu_frame(g, v, o, nullptr, nullptr)) {
            g.read_fb(ga, fw, fh);
            g.read_output(pa);
            if (gpu_frame(g, hf, o, nullptr, nullptr)) {
                g.read_fb(gb, fw, fh);
                g.read_output(pb);
                vram_diff = 0;
                for (int i = 0; i < 512 * 256; i++) vram_diff += ga[i] != gb[i];
                vram_diff += count_rgb_diff(pa, pb);
            }
        }
        printf("%s: %u copies (%u commands, below VRAM %05X) from VRAM vs from the array: CPU %ld dots differ, GPU %ld\n",
               name.c_str(), F.copies, F.slots, floor_, vram_cpu_diff, vram_diff);
        // cost of the walk and setup (FrameInfo::cpu_ms) and of the whole GPU frame, the same list from VRAM and from the
        // array, medians of 30 frames, the two alternating
        std::vector<double> sv, sh, tv, th;
        for (int it = 0; it < 32; it++) {
            FrameInfo f1, f2;
            double t1 = 0, t2 = 0;
            bool a1 = gpu_frame(g, v, o, &f1, &t1), a2 = gpu_frame(g, hf, o, &f2, &t2);
            if (it >= 2 && a1 && a2) { sv.push_back(f1.cpu_ms); sh.push_back(f2.cpu_ms); tv.push_back(t1); th.push_back(t2); }
        }
        printf("%s: the same %u commands, median of %zu frames: setup %.3f ms from VRAM, %.3f ms from the array; "
               "whole GPU frame %.3f ms from VRAM, %.3f ms from the array\n", name.c_str(), F.slots, sv.size(), median(sv),
               median(sh), median(tv), median(th));
    } else printf("%s: no copy fits before the first data byte (VRAM %05X): VRAM-vs-array check skipped\n", name.c_str(), floor_);
    bool ok = fb_diff == 0 && full_diff == 0 && mk_cpu == copies && mk_gpu == copies && cmds_ok &&
              (fit < 1 || (vram_cpu_diff == 0 && vram_diff == 0));
    printf("%s: GPU vs CPU: frame buffer %ld dots differ, picture %ld; markers found CPU %u GPU %u of %u; commands run "
           "CPU %d GPU %d of %u; copies owning a dot %u of %u; CPU draw %.1f ms, GPU frame %.1f ms (setup %.1f) -> %s\n",
           name.c_str(), fb_diff, full_diff, mk_cpu, mk_gpu, copies, r1.stats.commands, fi.commands, L.slots - 1, owning,
           copies, cpu_ms, gpu_ms, fi.cpu_ms, ok ? "PASS" : "FAIL");
    fflush(stdout);
    return ok ? 0 : 3;
}

static double median(std::vector<double> v)
{
    if (v.empty()) return 0;
    std::sort(v.begin(), v.end());
    return v[v.size() / 2];
}

int main(int argc, char **argv)
{
    std::vector<std::string> snaps;
    std::string out, csv, driver;
    PrepOpts po;
    bool debug = false, verbose = false, filter = false, mesh = false;
    std::vector<int> scales;
    bool nx = false;
    int nx_thresh = 16;
    bool nx_fb = false;
    int time_n = 0, fuzz = 0, fuzz_cmds = 200, long_list = -1;
    bool selftest = false;
    uint32_t seed = 1;
    for (int i = 1; i < argc; i++) {
        std::string a = argv[i];
        if (a == "--out" && i + 1 < argc) out = argv[++i];
        else if (a == "--csv" && i + 1 < argc) csv = argv[++i];
        else if (a == "--driver" && i + 1 < argc) driver = argv[++i];
        else if (a == "--pick-vram") po.pick_vram = true;
        else if (a == "--pick-fb") po.pick_fb = true;
        else if (a == "--pick-vram-split") po.split = true;
        else if (a == "--pick-vram-cmd") po.cmd = true;
        else if (a == "--vram" && i + 1 < argc) po.force_vram = atoi(argv[++i]);
        else if (a == "--max-cmds" && i + 1 < argc) po.max_cmds = atoi(argv[++i]);
        else if (a == "--debug") debug = true;
        else if (a == "--selftest") selftest = true;                    // (26 Dec 2026) the game's check of the renderer (gpu_selftest.cpp) at --scales (default 1,2,4,8)
        else if (a == "--verbose") verbose = true;
        else if (a == "--filter") filter = true;
        else if (a == "--mesh") mesh = true;
        else if (a == "--nx") nx = true;                                // the Nx check (see nx_odd_dots)
        else if (a == "--nx-thresh" && i + 1 < argc) nx_thresh = atoi(argv[++i]);
        else if (a == "--nx-fb") nx_fb = true;                          // with --nx --out: the VDP1 framebuffers themselves (NAME_fb1x.png, NAME_fbNx.png)
        else if (a == "--time" && i + 1 < argc) time_n = atoi(argv[++i]);
        else if (a == "--fuzz" && i + 1 < argc) fuzz = atoi(argv[++i]);
        else if (a == "--long-list" && i + 1 < argc) long_list = atoi(argv[++i]);
        else if (a == "--fuzz-cmds" && i + 1 < argc) fuzz_cmds = atoi(argv[++i]);
        else if (a == "--seed" && i + 1 < argc) seed = (uint32_t)strtoul(argv[++i], nullptr, 0);
        else if (a == "--scales" && i + 1 < argc) {
            std::string v = argv[++i];
            size_t p = 0;
            while (p < v.size()) { scales.push_back(atoi(v.c_str() + p)); size_t c = v.find(',', p); if (c == std::string::npos) break; p = c + 1; }
        } else if (a == "--dir" && i + 1 < argc) {
            std::vector<std::string> v;
            for (auto &e : std::filesystem::directory_iterator(argv[++i]))
                if (e.path().extension() == ".vdps") v.push_back(e.path().string());
            std::sort(v.begin(), v.end());
            snaps.insert(snaps.end(), v.begin(), v.end());
        } else snaps.push_back(a);
    }
    if (snaps.empty() && !selftest) { fprintf(stderr, "usage: vdpgpu SNAP.vdps... | --dir DIR [options] | --selftest\n"); return 2; }
    if (!SDL_Init(SDL_INIT_VIDEO)) { fprintf(stderr, "SDL_Init: %s\n", SDL_GetError()); return 1; }
    GpuRenderer g;
    std::string err;
    if (!g.init(driver.empty() ? nullptr : driver.c_str(), debug, err)) { fprintf(stderr, "%s\n", err.c_str()); return 1; }
    SDL_PropertiesID props = SDL_GetGPUDeviceProperties(g.device());
    const char *gpu_name = props ? SDL_GetStringProperty(props, SDL_PROP_GPU_DEVICE_NAME_STRING, "?") : "?";
    fprintf(stderr, "device: %s (%s)\n", gpu_name, g.driver_name());
    if (!out.empty()) std::filesystem::create_directories(out);
    if (selftest) {
        int bad = 0;
        for (int sc : scales.empty() ? std::vector<int>{1, 2, 4, 8} : scales) {
            gpucheck::Result r = gpucheck::run(g, sc);
            printf("selftest %dx: %s: %s\n", sc, r.ok ? "PASS" : "FAIL", r.report.c_str());
            bad += !r.ok;
            if (!out.empty()) {
                if (sc == 1 && !r.cpu_pic.empty()) write_png((out + "/selftest_cpu1x.png").c_str(), r.w, r.h, r.cpu_pic.data());
                if (sc == 1 && !r.gpu_pic.empty()) write_png((out + "/selftest_gpu1x.png").c_str(), r.w, r.h, r.gpu_pic.data());
                if (sc > 1 && !r.gpu_nx.empty()) write_png((out + "/selftest_gpu" + std::to_string(sc) + "x.png").c_str(), r.nx_w, r.nx_h, r.gpu_nx.data());
            }
        }
        g.shutdown();
        SDL_Quit();
        return bad ? 3 : 0;
    }
    FILE *cf = csv.empty() ? nullptr : fopen(csv.c_str(), "w");
    const char *hdr = "name,w,h,fb_diff,fb_area,vdp2_diff,full_diff,area,commands,records,ec_lines,cpu_ms_1x,total_ms_1x,"
                      "cpu_ms_4x,total_ms_4x,cpu_ms_8x,total_ms_8x,vram_lag,vram_split,vram_cmd,vram_copies,min_ms_1x,min_ms_4x,min_ms_8x,"
                      "cpu_ms_2x,total_ms_2x,min_ms_2x";
    printf("%s\n", hdr);
    if (cf) fprintf(cf, "%s\n", hdr);
    int pass = 0, n = 0;
    if (long_list >= 0) {                   // the SYNTHETIC long-list test on each snapshot, nothing else
        int bad = 0;
        for (const std::string &p : snaps) bad += long_list_job(g, p, (u32)long_list) != 0;
        g.shutdown();
        SDL_Quit();
        return bad ? 3 : 0;
    }
    // jobs: the snapshots, or (--fuzz N) N synthetic VDP1 lists over the first snapshot's VDP2 state
    std::vector<std::pair<std::string, int>> jobs;
    if (fuzz > 0) for (int k = 0; k < fuzz; k++) jobs.push_back({snaps[0], k});
    else for (const std::string &p : snaps) jobs.push_back({p, -1});
    for (const auto &job : jobs) {
        const std::string &path = job.first;
        VdpSnapshot s;
        if (!load_snapshot(path.c_str(), s, err)) { fprintf(stderr, "%s: %s\n", path.c_str(), err.c_str()); continue; }
        std::string name = std::filesystem::path(path).stem().string();
        // r23: the command classes beside the snapshot (NAME.cls, one byte per list slot: 1 = 2D, 2 = SGL 3D; sf3pc's --dump-frames)
        std::vector<u8> cls;
        if (job.second < 0) {
            FILE *cf = fopen(std::filesystem::path(path).replace_extension(".cls").string().c_str(), "rb");
            if (cf) {
                u8 buf[4096];
                size_t got;
                while ((got = fread(buf, 1, sizeof buf, cf)) > 0) cls.insert(cls.end(), buf, buf + got);
                fclose(cf);
                s.cmd_cls = cls.data(); s.cmd_cls_slots = (u32)cls.size();
            }
        }
        if (job.second >= 0) {
            name = "fuzz_" + std::to_string(seed + (uint32_t)job.second);
            fuzz_vram(s, seed + (uint32_t)job.second, fuzz_cmds);
        }
        Oracle orc;
        if (job.second < 0) prepare(s, po, orc);
        // CPU reference
        std::vector<u16> cfb(512 * 256);
        Vdp1Ref r1;
        r1.cmd_vram = orc.cmd_vram; r1.cmd_vram_data = orc.cmd_vram_data; r1.max_cmds = orc.max_cmds;
        std::vector<int> owner;
        if (verbose) r1.owner = &owner;
        r1.draw_frame(s, cfb.data());
        Vdp2Ref r2;
        std::vector<u8> crgb;
        r2.compose(s, cfb.data(), crgb);
        int w = r2.width, h = r2.height;
        // GPU at 1x
        RenderOptions o;
        oracle_gpu(s, orc, o);
        o.texture_filter = filter;
        o.mesh_transparency = mesh;
        FrameInfo fi;
        if (!gpu_frame(g, s, o, &fi, nullptr)) { fprintf(stderr, "%s: GPU frame failed: %s\n", name.c_str(), SDL_GetError()); continue; }
        std::vector<u16> gfb;
        int fw, fh;
        std::vector<u8> grgb;
        std::vector<u16> gdbg;
        g.read_fb(gfb, fw, fh, &gdbg);
        g.read_output(grgb);
        if (const char *dump = getenv("VDPGPU_DUMP_EC")) {
            std::vector<uint32_t> ec;
            g.read_ec(ec);
            FILE *df = fopen((std::string(dump) + "_" + name + ".txt").c_str(), "w");
            if (df) { for (size_t i = 0; i < ec.size(); i++) fprintf(df, "%zu %u\n", i, ec[i]); fclose(df); }
        }
        if (const char *pr = getenv("VDPGPU_PROBE")) {     // debugging: the GPU's dot values at x,y[;x,y...]
            for (const char *q = pr; *q;) {
                int px = 0, py = 0;
                if (sscanf(q, "%d,%d", &px, &py) == 2 && px >= 0 && px < 512 && py >= 0 && py < 256)
                    fprintf(stderr, "  probe %d,%d cpu %04X gpu %04X hi %04X\n", px, py, cfb[py * 512 + px], gfb[py * 512 + px],
                            gdbg[py * 512 + px]);
                const char *sc = strchr(q, ';');
                if (!sc) break;
                q = sc + 1;
            }
        }
        long fb_diff = 0;
        int shown = 0;
        for (int y = 0; y < 256; y++)
            for (int x = 0; x < 512; x++) {
                u16 a = cfb[y * 512 + x], b = (fw == 512 && fh == 256) ? gfb[y * 512 + x] : 0xFFFF;
                if (a != b) {
                    fb_diff++;
                    if (verbose && shown++ < 12) {
                        int oi = owner.empty() ? -1 : owner[y * 512 + x];
                        u32 ca = oi >= 0 ? r1.cmd_addr[oi] : 0;
                        const u8 *cc = &s.vdp1_vram[ca];
                        fprintf(stderr, "  fb %d,%d cpu %04X gpu %04X  cmd #%d @%05X ctrl %04X pmod %04X size %04X\n", x, y, a, b,
                                oi, ca, be16(cc), be16(cc + 4), be16(cc + 10));
                        if (getenv("VDPGPU_DEBUG")) fprintf(stderr, "     gpu debug %u\n", gdbg[y * 512 + x]);
                    }
                }
            }
        long full_diff = count_rgb_diff(crgb, grgb);
        // VDP2 alone: the GPU composing the CPU's framebuffer
        RenderOptions o2;
        o2.fb_override = cfb.data();
        std::vector<u8> g2;
        long vdp2_diff = -1;
        if (gpu_frame(g, s, o2, nullptr, nullptr) && g.read_output(g2)) vdp2_diff = count_rgb_diff(crgb, g2);
        if (verbose && full_diff) {
            shown = 0;
            for (int i = 0; i < w * h && shown < 12; i++)
                if (crgb[3 * i] != grgb[3 * i] || crgb[3 * i + 1] != grgb[3 * i + 1] || crgb[3 * i + 2] != grgb[3 * i + 2]) {
                    fprintf(stderr, "  rgb %d,%d cpu %02X%02X%02X gpu %02X%02X%02X\n", i % w, i / w, crgb[3 * i], crgb[3 * i + 1],
                            crgb[3 * i + 2], grgb[3 * i], grgb[3 * i + 1], grgb[3 * i + 2]);
                    shown++;
                }
        }
        bool ok = fb_diff == 0 && full_diff == 0 && vdp2_diff == 0;
        pass += ok;
        n++;
        if (!out.empty()) {
            write_png((out + "/" + name + "_gpu1x.png").c_str(), w, h, grgb.data());
            if (full_diff) {
                std::vector<u8> pic((size_t)w * h * 3);
                for (int i = 0; i < w * h; i++) {
                    bool d = crgb[3 * i] != grgb[3 * i] || crgb[3 * i + 1] != grgb[3 * i + 1] || crgb[3 * i + 2] != grgb[3 * i + 2];
                    pic[3 * i] = d ? 255 : crgb[3 * i] / 3; pic[3 * i + 1] = d ? 0 : crgb[3 * i + 1] / 3; pic[3 * i + 2] = d ? 0 : crgb[3 * i + 2] / 3;
                }
                write_png((out + "/" + name + "_diff.png").c_str(), w, h, pic.data());
            }
            for (int sc : scales) {
                RenderOptions oh = o;
                oh.scale = sc;
                std::vector<u8> hr;
                if (gpu_frame(g, s, oh, nullptr, nullptr) && g.read_output(hr))
                    write_png((out + "/" + name + "_gpu" + std::to_string(sc) + "x.png").c_str(), g.out_w, g.out_h, hr.data());
            }
        }
        if (nx) {
            std::vector<int> sl = scales.empty() ? std::vector<int>{2, 4} : scales;
            for (int sc : sl) {
                RenderOptions oh = o;
                oh.scale = sc;
                std::vector<u16> fn, fnhi;
                int nfw = 0, nfh = 0;
                if (!gpu_frame(g, s, oh, nullptr, nullptr) || !g.read_fb(fn, nfw, nfh, &fnhi) || nfw < w * sc || nfh < h * sc) {
                    fprintf(stderr, "%s: Nx frame at %dx failed or has an unexpected size\n", name.c_str(), sc);
                    continue;
                }
                if (const char *pr = getenv("VDPGPU_NXPROBE")) {     // debugging: the Nx dots x0..x1,y0..y1 (1x dots, all their Nx dots): value and writer (VDPGPU_DEBUG=1: record + 1)
                    int px0, px1, py0, py1;
                    if (sscanf(pr, "%d,%d,%d,%d", &px0, &px1, &py0, &py1) == 4)
                        for (int y = py0 * sc; y < (py1 + 1) * sc; y++) {
                            fprintf(stderr, "  nx %d y %d:", sc, y);
                            for (int x = px0 * sc; x < (px1 + 1) * sc; x++) fprintf(stderr, " %04X/%u", fn[(size_t)y * nfw + x], fnhi[(size_t)y * nfw + x]);
                            fprintf(stderr, "\n");
                        }
                }
                std::vector<u8> mark;
                long odd = nx_odd_dots(gfb, w, h, fn, nfw, sc, nx_thresh, &mark);
                printf("NX,%s,%d,%ld,%d\n", name.c_str(), sc, odd, w * h);
                if (!out.empty() && nx_fb) {
                    auto dump = [&](const std::vector<u16> &fbv, int stride, int pw, int ph, const std::string &fn_) {
                        std::vector<u8> pc((size_t)pw * ph * 3);
                        for (int y = 0; y < ph; y++)
                            for (int x = 0; x < pw; x++) { int q[3]; fb_rgb(fbv, stride, x, y, q); for (int c = 0; c < 3; c++) pc[((size_t)y * pw + x) * 3 + c] = (u8)q[c]; }
                        write_png(fn_.c_str(), pw, ph, pc.data());
                    };
                    dump(gfb, 512, w, h, out + "/" + name + "_fb1x.png");
                    dump(fn, nfw, w * sc, h * sc, out + "/" + name + "_fb" + std::to_string(sc) + "x.png");
                }
                if (!out.empty() && odd) {
                    std::vector<u8> pic((size_t)w * h * 3);
                    for (int i = 0; i < w * h; i++) {
                        pic[3 * i] = mark[i] ? 255 : grgb[3 * i] / 3; pic[3 * i + 1] = mark[i] ? 0 : grgb[3 * i + 1] / 3; pic[3 * i + 2] = mark[i] ? 0 : grgb[3 * i + 2] / 3;
                    }
                    write_png((out + "/" + name + "_nx" + std::to_string(sc) + ".png").c_str(), w, h, pic.data());
                }
            }
        }
        double tm[4][3] = {{0, 0, 0}, {0, 0, 0}, {0, 0, 0}, {0, 0, 0}};   // setup median, frame median, frame minimum (ms)
        if (time_n > 0) {
            const int sc[4] = {1, 4, 8, 2};
            for (int k = 0; k < 4; k++) {
                std::vector<double> cpu, tot;
                RenderOptions ot = o;
                ot.scale = sc[k];
                for (int it = 0; it < time_n + 2; it++) {
                    FrameInfo f2;
                    double t;
                    if (!gpu_frame(g, s, ot, &f2, &t)) break;
                    if (it >= 2) { cpu.push_back(f2.cpu_ms); tot.push_back(t); }
                }
                tm[k][0] = median(cpu); tm[k][1] = median(tot); tm[k][2] = tot.empty() ? 0 : *std::min_element(tot.begin(), tot.end());
                if (verbose) { FrameInfo f3; gpu_frame(g, s, ot, &f3, nullptr); fprintf(stderr, "  %dx: records %d tile entries %d ec lines %d\n", sc[k], f3.records, f3.tile_entries, f3.ec_lines); }
            }
        }
        char line[640];
        snprintf(line, sizeof line, "%s,%d,%d,%ld,%d,%ld,%ld,%d,%d,%d,%d,%.3f,%.3f,%.3f,%.3f,%.3f,%.3f,%d,%d,%d,%d,%.3f,%.3f,%.3f,%.3f,%.3f,%.3f",
                 name.c_str(), w, h, fb_diff, 512 * 256, vdp2_diff, full_diff, w * h, fi.commands, fi.records, fi.ec_lines,
                 tm[0][0], tm[0][1], tm[1][0], tm[1][1], tm[2][0], tm[2][1], orc.lag, orc.split, orc.picks,
                 (int)o.vram_copies.size(), tm[0][2], tm[1][2], tm[2][2], tm[3][0], tm[3][1], tm[3][2]);
        printf("%s\n", line);
        fflush(stdout);
        if (cf) fprintf(cf, "%s\n", line);
    }
    fprintf(stderr, "GPU = CPU at 1x (framebuffer, VDP2 alone, full frame): %d of %d\n", pass, n);
    if (cf) fclose(cf);
    g.shutdown();
    SDL_Quit();
    return pass == n ? 0 : 3;
}
