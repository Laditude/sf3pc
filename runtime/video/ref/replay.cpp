// vdpreplay: renders a VDP snapshot (tools/vdpsnap.py) with the CPU reference and compares it with the emulator's
// output stored in the snapshot.
//
//   vdpreplay SNAP.vdps [--out DIR] [--name NAME] [--quiet] [--pick-vram] [--pick-fb] [--pick-vram-split]
//                       [--pick-vram-cmd] [--vram -1|0|1] [--max-cmds N] [--cmdstats] [--debug-cmd ADDR] [--probe X,Y]
//                       [--no-bank-lock] [--coef-every-dot]
//
// Three checks, one CSV line on stdout:
//   vdp1  our framebuffer from the command list against the emulator's buffer on screen (16-bit values)
//   vdp2  our composition of the emulator's buffer against the emulator's frame (VDP2 alone)
//   full  our composition of our framebuffer against the emulator's frame
// CSV: name, w, h, ref_w, ref_h, vdp1_diff, vdp1_area, vdp2_diff, vdp2_near, full_diff, full_near, area, commands,
// vram_lag, vram_cmd (commands drawn from another VRAM copy by --pick-vram-cmd), vram_split (--pick-vram-split).
// The test-oracle options (they measure the emulator's timing, never the renderer):
//   --pick-fb        which of the emulator's two buffers its frame shows (one-cycle mode)
//   --pick-vram      the VDP1 VRAM copy (a frame before, the snapshot's, a frame after) that drew the buffer best
//   --pick-vram-split the list's commands up to a point from one copy, the rest from another (one split, list order)
//   --pick-vram-cmd  per command, another copy's words or data where the game rewrote them while VDP1 drew; kept only
//                    when the whole buffer then differs less (a command whose data are the same in every copy draws
//                    the same and is never changed)
//   --vram K         draw from copy K; --max-cmds N: only the first N commands (the emulator's list cut short)
// --out writes NAME_ours.png, NAME_ref.png, NAME_diff.png (full: differing pixels red over a dimmed reference),
// NAME_vdp2diff.png and NAME_vdp1diff.png.
#include "png_write.h"
#include "vdp1_ref.h"
#include "vdp2_ref.h"
#include <algorithm>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <set>
#include <string>

using namespace vdpref;

struct Cmp {
    long diff = 0, near = 0, area = 0;
};

// a: ours (aw x ah); b: the emulator's frame, which can carry a border: our frame is centred in it
static Cmp compare(const std::vector<u8> &a, int aw, int ah, const std::vector<u8> &b, int bw, int bh,
                   std::vector<u8> *pic)
{
    Cmp r;
    int ox = std::max(0, (bw - aw) / 2), oy = std::max(0, (bh - ah) / 2);
    if (pic) pic->assign((size_t)aw * ah * 3, 0);
    for (int y = 0; y < ah; y++)
        for (int x = 0; x < aw; x++) {
            int bx = x + ox, by = y + oy;
            if (bx >= bw || by >= bh) continue;
            const u8 *q = &b[((size_t)by * bw + bx) * 3];
            int md = 255;
            {
                const u8 *p = &a[((size_t)y * aw + x) * 3];
                md = std::max({std::abs(p[0] - q[0]), std::abs(p[1] - q[1]), std::abs(p[2] - q[2])});
            }
            r.area++;
            if (md) r.diff++;
            if (md > 8) r.near++;
            if (pic) {
                u8 *o = &(*pic)[((size_t)y * aw + x) * 3];
                if (md > 8) { o[0] = 255; o[1] = 0; o[2] = 0; }
                else if (md) { o[0] = 255; o[1] = 200; o[2] = 0; }
                else { o[0] = (u8)(q[0] / 3); o[1] = (u8)(q[1] / 3); o[2] = (u8)(q[2] / 3); }
            }
        }
    return r;
}

int main(int argc, char **argv)
{
    if (argc < 2) { fprintf(stderr, "usage: vdpreplay SNAP.vdps [--out DIR] [--name NAME] [options]\n"); return 2; }
    std::string out, name;
    Vdp1Ref v1;
    Vdp2Ref v2;
    bool quiet = false, header = false;
    std::string dump_fb;
    bool cmdstats = false;
    bool fb_other = false, pick_vram = false, pick_fb = false;
    int force_vram = 2;
    bool pick_vram_cmd = false, pick_vram_split = false;
    int vram_split = -100000;
    int vram_cmd_picks = 0;
    // --vram -1/0/1: draw from the VRAM a frame before / the snapshot's / a frame after
    std::vector<int> owner;
    for (int i = 2; i < argc; i++) {
        std::string a = argv[i];
        if (a == "--out" && i + 1 < argc) out = argv[++i];
        else if (a == "--name" && i + 1 < argc) name = argv[++i];
        else if (a == "--no-rbg0") v2.opt.rbg0 = false;
        else if (a == "--fb-other") fb_other = true;
        else if (a == "--pick-vram") pick_vram = true;
        else if (a == "--pick-vram-cmd") pick_vram_cmd = true;
        else if (a == "--pick-vram-split") pick_vram_split = true;
        else if (a == "--max-cmds" && i + 1 < argc) v1.max_cmds = atoi(argv[++i]);
        else if (a == "--vram" && i + 1 < argc) force_vram = atoi(argv[++i]);
        else if (a == "--pick-fb") pick_fb = true;
        else if (a == "--hss-ec" && i + 1 < argc) v1.opt.hss_ec = atoi(argv[++i]);
        else if (a == "--line-y-rel") v2.opt.line_y_absolute = false;
        else if (a == "--no-bank-lock") v2.opt.rbg_bank_lock = false;
        else if (a == "--coef-every-dot") v2.opt.coef_needs_bank = false;
        else if (a == "--ratio1") v2.opt.ratio_top_weight = 1;
        else if (a == "--coord-bits" && i + 1 < argc) v1.opt.coord_bits = atoi(argv[++i]);
        else if (a == "--quiet") quiet = true;
        else if (a == "--cmdstats") cmdstats = true;
        else if (a == "--debug-cmd" && i + 1 < argc) v1.debug_cmd = (u32)strtoul(argv[++i], nullptr, 16);
        else if (a == "--dump-fb" && i + 1 < argc) dump_fb = argv[++i];
        else if (a == "--probe" && i + 1 < argc) { sscanf(argv[++i], "%d,%d", &v2.opt.probe_x, &v2.opt.probe_y); }
        else if (a == "--header") header = true;
    }
    if (name.empty()) {
        name = argv[1];
        size_t s = name.find_last_of("/\\");
        if (s != std::string::npos) name = name.substr(s + 1);
        size_t d = name.rfind('.');
        if (d != std::string::npos) name = name.substr(0, d);
    }
    VdpSnapshot s;
    std::string err;
    if (!load_snapshot(argv[1], s, err)) { fprintf(stderr, "%s: %s\n", argv[1], err.c_str()); return 1; }
    if (fb_other) s.fb_draw ^= 1;
    // --pick-fb: which of the emulator's two buffers the reference frame shows (VDP2 composed over each)
    int fb_pick = -1;
    if (pick_fb && !s.vdp1_fb.empty() && s.ref_w > 0) {
        long best = -1;
        int pw, ph;
        Vdp2Ref::frame_size(s, pw, ph);
        for (int k = 0; k < 2; k++) {
            std::vector<u16> e(512 * 256);
            for (int i = 0; i < 512 * 256; i++) e[i] = be16(&s.vdp1_fb[(size_t)k * 0x40000 + 2 * i]);
            std::vector<u8> pic;
            Vdp2Ref t;
            t.compose(s, e.data(), pic);
            Cmp c = compare(pic, pw, ph, s.ref_rgb, s.ref_w, s.ref_h, nullptr);
            if (best < 0 || c.diff < best) { best = c.diff; fb_pick = k; }
        }
        s.display_override = fb_pick;
    }
    if (header) printf("name,w,h,ref_w,ref_h,vdp1_diff,vdp1_area,vdp2_diff,vdp2_near,full_diff,full_near,area,commands,vram_lag,vram_cmd\n");

    std::vector<u16> fb(512 * 256);
    int w, h;
    Vdp2Ref::frame_size(s, w, h);
    // the VDP1 VRAM that drew the buffer on screen: the snapshot's, or (--pick-vram) whichever of it and its
    // neighbours' (a frame earlier or later) reproduces the emulator's buffer best; the game rewrites lists and
    // textures while VDP1 draws, so one state's VRAM is not always the one drawn from
    int lag = 0;
    const std::vector<u8> snap_vram = s.vdp1_vram;
    if (pick_vram && s.display_fb()) {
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
    if (force_vram >= -1 && force_vram <= 1) {
        if (force_vram && s.vdp1_vram_alt[force_vram < 0 ? 0 : 1].size() == 0x80000) s.vdp1_vram = s.vdp1_vram_alt[force_vram < 0 ? 0 : 1];
        lag = force_vram;
    }
    // With both oracles, split-then-commands and commands alone are tried and the one that differs less is kept (the
    // greedy per-command step cannot undo a split).
    struct OracleTry { long d; std::map<u32, const u8 *> cv; std::map<u32, bool> cvd; int split, picks; };
    std::vector<OracleTry> tries;
    int attempts = (pick_vram_split && pick_vram_cmd) ? 2 : 1;
    for (int attempt = 0; attempt < attempts; attempt++) {
        bool use_split = pick_vram_split && attempt == 0, use_cmd = pick_vram_cmd;
        v1.cmd_vram.clear(); v1.cmd_vram_data.clear(); vram_split = -100000; vram_cmd_picks = 0;
        // --pick-vram-split (oracle): VDP1 draws the list in order while the game rewrites VRAM, so the commands up to some
        // point may come from one copy and the rest from another: the copy pair and the split point that reproduce the
        // emulator's buffer best (one split, in list order).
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
        // --pick-vram-cmd (oracle): per command, the neighbouring VRAM copies are tried for its words and data (those the
        // game rewrote while the emulator's VDP1 was drawing); a copy is kept when the whole buffer then differs less.
        // Commands whose data are the same in the copies draw the same and are never changed by this.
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
            // the candidates: the three copies (a frame before, the snapshot's, a frame after) other than the one drawn from
            std::vector<const u8 *> cands;
            for (int k = -1; k <= 1; k++) {
                if (k == lag) continue;
                const std::vector<u8> &c = k == 0 ? snap_vram : s.vdp1_vram_alt[k < 0 ? 0 : 1];
                if (c.size() == 0x80000) cands.push_back(c.data());
            }
            // greedy passes (a command's best copy can depend on its neighbours'), until a pass changes nothing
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
                    opts.push_back(s.vdp1_vram.data());     // (back to the copy drawn from, after a split)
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
    if (cmdstats) v1.owner = &owner;
    v1.draw_frame(s, fb.data());
    if (!dump_fb.empty()) {
        FILE *f = fopen(dump_fb.c_str(), "wb");
        if (f) { fwrite(fb.data(), 2, fb.size(), f); fclose(f); }
    }

    // vdp1: our buffer against the emulator's displayed one, over the visible area
    long d1 = -1, a1 = 0;
    std::vector<u16> efb;
    if (const u8 *dfb = s.display_fb()) {
        efb.resize(512 * 256);
        for (int i = 0; i < 512 * 256; i++) efb[i] = be16(dfb + 2 * i);
        d1 = 0;
        for (int y = 0; y < std::min(h, 256); y++)
            for (int x = 0; x < std::min(w, 512); x++) {
                a1++;
                if (fb[y * 512 + x] != efb[y * 512 + x]) d1++;
            }
    }
    if (cmdstats && !efb.empty()) {
        // per command: the dots it wrote last and how many differ from the emulator's
        std::vector<long> own(v1.cmd_addr.size(), 0), bad(v1.cmd_addr.size(), 0);
        for (int y = 0; y < std::min(h, 256); y++)
            for (int x = 0; x < std::min(w, 512); x++) {
                int o = owner[y * 512 + x];
                if (o < 0) continue;
                own[o]++;
                if (fb[y * 512 + x] != efb[y * 512 + x]) bad[o]++;
            }
        for (size_t i = 0; i < own.size(); i++) {
            if (!own[i]) continue;
            const u8 *c = &s.vdp1_vram[v1.cmd_addr[i]];
            fprintf(stderr, "cmd %zu @%05X ctrl %04X pmod %04X colr %04X size %04X  A(%d,%d) B(%d,%d) C(%d,%d) D(%d,%d)  own %ld bad %ld\n",
                    i, v1.cmd_addr[i], be16(c), be16(c + 4), be16(c + 6), be16(c + 10), (int16_t)be16(c + 12),
                    (int16_t)be16(c + 14), (int16_t)be16(c + 16), (int16_t)be16(c + 18), (int16_t)be16(c + 20),
                    (int16_t)be16(c + 22), (int16_t)be16(c + 24), (int16_t)be16(c + 26), own[i], bad[i]);
        }
    }
    if (v1.debug_cmd != 0xFFFFFFFFu && !efb.empty())
        for (auto &d : v1.debug_dots) {
            // dot,x,y,u,v,written,gouraud,line,lines,dot,dots,final (ours),theirs (hex values)
            u16 e = efb[d.y * 512 + d.x];
            fprintf(stderr, "dot,%d,%d,%d,%d,%04X,%04X,%d,%d,%d,%d,%04X,%04X\n", d.x, d.y, d.u, d.v, d.out, d.g, d.line,
                    d.lines, d.dot, d.dots, fb[d.y * 512 + d.x], e);
        }
    std::vector<u8> ours, iso;
    v2.compose(s, fb.data(), ours);
    Cmp full, c2;
    std::vector<u8> pic_full, pic_v2;
    bool have_ref = s.ref_w > 0;
    if (have_ref) {
        full = compare(ours, w, h, s.ref_rgb, s.ref_w, s.ref_h, out.empty() ? nullptr : &pic_full);
        if (!efb.empty()) {
            v2.compose(s, efb.data(), iso);
            c2 = compare(iso, w, h, s.ref_rgb, s.ref_w, s.ref_h, out.empty() ? nullptr : &pic_v2);
        }
    }
    if (!out.empty()) {
        std::string b = out + "/" + name;
        write_png((b + "_ours.png").c_str(), w, h, ours.data());
        if (have_ref) {
            write_png((b + "_ref.png").c_str(), s.ref_w, s.ref_h, s.ref_rgb.data());
            write_png((b + "_diff.png").c_str(), w, h, pic_full.data());
            if (!pic_v2.empty()) write_png((b + "_vdp2diff.png").c_str(), w, h, pic_v2.data());
        }
        if (!efb.empty()) {
            std::vector<u8> p((size_t)w * h * 3, 0);
            for (int y = 0; y < h && y < 256; y++)
                for (int x = 0; x < w && x < 512; x++) {
                    u16 a = fb[y * 512 + x], e = efb[y * 512 + x];
                    u8 *o = &p[((size_t)y * w + x) * 3];
                    if (a != e) { o[0] = 255; o[1] = (a == 0 || e == 0) ? 0 : 160; o[2] = 0; }
                    else if (e) { o[0] = o[1] = o[2] = 70; }
                }
            write_png((b + "_vdp1diff.png").c_str(), w, h, p.data());
        }
    }
    if (!quiet && pick_vram_cmd) fprintf(stderr, "pick-vram-cmd: %d commands drawn from another VRAM copy\n", vram_cmd_picks);
    // vram_split: the first command drawn from the second copy (--pick-vram-split; negative -S - 1: the commands before
    // S came from the other copy; -100000: no split)
    printf("%s,%d,%d,%d,%d,%ld,%ld,%ld,%ld,%ld,%ld,%ld,%d,%d,%d,%d\n", name.c_str(), w, h, s.ref_w, s.ref_h, d1, a1,
           have_ref && !efb.empty() ? c2.diff : -1L, have_ref && !efb.empty() ? c2.near : -1L,
           have_ref ? full.diff : -1L, have_ref ? full.near : -1L, have_ref ? full.area : 0L, v1.stats.commands, lag,
           vram_cmd_picks, vram_split);
    if (!quiet) {
        fprintf(stderr, "vdp1: %d commands (%d drawn), types", v1.stats.commands, v1.stats.drawn);
        for (int i = 0; i < 16; i++) if (v1.stats.by_type[i]) fprintf(stderr, " %d:%d", i, v1.stats.by_type[i]);
        fprintf(stderr, "\n");
    }
    return 0;
}
