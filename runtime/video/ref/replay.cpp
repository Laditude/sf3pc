// vdpreplay: renders a VDP snapshot (tools/vdpsnap.py) with the CPU reference and compares it with the emulator's
// output stored in the snapshot.
//
//   vdpreplay SNAP.vdps [--out DIR] [--name NAME] [--no-rbg0] [--ratio1] [--no-aa] [--coord-bits N] [--quiet]
//
// Three checks, one CSV line on stdout:
//   vdp1  our framebuffer from the command list against the emulator's buffer on screen (16-bit values)
//   vdp2  our composition of the emulator's buffer against the emulator's frame (VDP2 alone)
//   full  our composition of our framebuffer against the emulator's frame
// --out writes NAME_ours.png, NAME_ref.png, NAME_diff.png (full: differing pixels red over a dimmed reference),
// NAME_vdp2diff.png and NAME_vdp1diff.png.
#include "png_write.h"
#include "vdp1_ref.h"
#include "vdp2_ref.h"
#include <algorithm>
#include <cstdio>
#include <cstdlib>
#include <cstring>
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
    std::vector<int> owner;
    for (int i = 2; i < argc; i++) {
        std::string a = argv[i];
        if (a == "--out" && i + 1 < argc) out = argv[++i];
        else if (a == "--name" && i + 1 < argc) name = argv[++i];
        else if (a == "--no-rbg0") v2.opt.rbg0 = false;
        else if (a == "--fb-other") fb_other = true;
        else if (a == "--pick-vram") pick_vram = true;
        else if (a == "--pick-fb") pick_fb = true;
        else if (a == "--hss-ec" && i + 1 < argc) v1.opt.hss_ec = atoi(argv[++i]);
        else if (a == "--flip" && i + 1 < argc) v1.opt.flip_mode = atoi(argv[++i]);
        else if (a == "--hss-thr" && i + 1 < argc) v1.opt.hss_thr = atoi(argv[++i]);
        else if (a == "--aa-mask" && i + 1 < argc) v1.opt.aa_mask = (int)strtol(argv[++i], nullptr, 0);
        else if (a == "--ec" && i + 1 < argc) v1.opt.ec_mode = atoi(argv[++i]);
        else if (a == "--line-y-rel") v2.opt.line_y_absolute = false;
        else if (a == "--ratio1") v2.opt.ratio_top_weight = 1;
        else if (a == "--no-aa") v1.opt.line_aa = false;
        else if (a == "--coord-bits" && i + 1 < argc) v1.opt.coord_bits = atoi(argv[++i]);
        else if (a == "--quiet") quiet = true;
        else if (a == "--tex" && i + 1 < argc) v1.opt.tex_mode = atoi(argv[++i]);
        else if (a == "--gouraud" && i + 1 < argc) v1.opt.gouraud_mode = atoi(argv[++i]);
        else if (a == "--edge" && i + 1 < argc) v1.opt.edge_mode = atoi(argv[++i]);
        else if (a == "--cmdstats") cmdstats = true;
        else if (a == "--hss" && i + 1 < argc) v1.opt.hss_mode = atoi(argv[++i]);
        else if (a == "--texv" && i + 1 < argc) v1.opt.texv_mode = atoi(argv[++i]);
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
    if (header) printf("name,w,h,ref_w,ref_h,vdp1_diff,vdp1_area,vdp2_diff,vdp2_near,full_diff,full_near,area,commands,vram_lag\n");

    std::vector<u16> fb(512 * 256);
    int w, h;
    Vdp2Ref::frame_size(s, w, h);
    // the VDP1 VRAM that drew the buffer on screen: the snapshot's, or (--pick-vram) whichever of it and its
    // neighbours' (a frame earlier or later) reproduces the emulator's buffer best; the game rewrites lists and
    // textures while VDP1 draws, so one state's VRAM is not always the one drawn from
    int lag = 0;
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
    printf("%s,%d,%d,%d,%d,%ld,%ld,%ld,%ld,%ld,%ld,%ld,%d,%d\n", name.c_str(), w, h, s.ref_w, s.ref_h, d1, a1,
           have_ref && !efb.empty() ? c2.diff : -1L, have_ref && !efb.empty() ? c2.near : -1L,
           have_ref ? full.diff : -1L, have_ref ? full.near : -1L, have_ref ? full.area : 0L, v1.stats.commands, lag);
    if (!quiet) {
        fprintf(stderr, "vdp1: %d commands (%d drawn), types", v1.stats.commands, v1.stats.drawn);
        for (int i = 0; i < 16; i++) if (v1.stats.by_type[i]) fprintf(stderr, " %d:%d", i, v1.stats.by_type[i]);
        fprintf(stderr, "\n");
    }
    return 0;
}
