// CPU side of the GPU VDP1 (see vdp1_setup.h). The list walk and the command decoding follow
// runtime/video/ref/vdp1_ref.cpp (draw_frame, command) with its default options.
#include "vdp1_setup.h"
#include "gpu_shared.h"
#include <algorithm>
#include <cmath>
#include <cstdlib>
#include <cstring>
#include <map>
#include <tuple>

namespace vdpgpu {
uint32_t g_dbg_rec = 0;     // hdxdots test hook: the record index of the command cmd_hd is called for (the trace prints it)
using namespace vdpref;

namespace {

struct Builder {
    const VdpSnapshot &s;
    const Vdp1SetupOptions &o;
    Vdp1Frame &f;
    const u8 *vram;                     // the list's VRAM
    const u8 *dv;                       // the current command's data VRAM (vram, or an oracle copy)
    u32 vbase = 0;                      // its byte offset in the GPU's VRAM buffer
    int S;
    u8 cls = CMD_UNKNOWN;               // the current command's class (VdpSnapshot::cmd_cls; CMD_UNKNOWN without one or when use_cls is off)
    // list state
    s32 sys_x1 = 319, sys_y1 = 239, usr_x0 = 0, usr_y0 = 0, usr_x1 = 319, usr_y1 = 239, loc_x = 0, loc_y = 0;
    std::vector<int> bb;                // per record: x0, y0, x1, y1 (clipped, inclusive)
    std::map<std::tuple<u32, int, int, int, u32>, bool> ec_cache;

    int ox = 0;                         // (W0 A) the widescreen's side width (Vdp1SetupOptions::wide_pad): added to every x

    Builder(const VdpSnapshot &snap, const Vdp1SetupOptions &opt, Vdp1Frame &frame)
        : s(snap), o(opt), f(frame), vram(snap.vdp1_vram.data()), dv(vram), S(frame.scale)
    {
        ox = std::max(0, opt.wide_pad);
        sys_x1 += 2 * ox; usr_x0 += ox; usr_x1 += ox; loc_x += ox;
    }
    // a user clip's x: the Saturn's 10 bits, or with the widescreen's sides a signed 16-bit value moved by them
    int clip_x(u16 v) const { return ox ? (int)(int16_t)v + ox : (int)(v & 0x3FF); }

    u16 rd16(u32 a) const { return be16(dv + (a & 0x7FFFE)); }
    int lo(int v) const { return v * S; }
    int hi(int v) const { return v * S + S - 1; }
    static s32 coord(const u8 *c, int off) { s32 v = (int16_t)be16(c + off); return (s32)((u32)v << 19) >> 19; }  // 13 bits

    bool tex_has_endcode(u32 base, int w, int h, int mode)
    {
        auto key = std::make_tuple(base, w, h, mode <= 1 ? 0 : mode <= 4 ? 2 : 5, vbase);
        auto it = ec_cache.find(key);
        if (it != ec_cache.end()) return it->second;
        bool has = false;
        size_t n = (size_t)w * h;
        if (mode <= 1) {
            for (size_t i = 0; i < n && !has; i++) {
                u8 b = dv[(base + (u32)(i / 2)) & 0x7FFFF];
                has = ((i & 1) ? (b & 15) : (b >> 4)) == 15;
            }
        } else if (mode <= 4) {
            for (size_t i = 0; i < n && !has; i++) has = dv[(base + (u32)i) & 0x7FFFF] == 0xFF;
        } else if (mode == 5) {
            for (size_t i = 0; i < n && !has; i++) has = rd16(base + (u32)i * 2) == 0x7FFF;
        }
        ec_cache[key] = has;
        return has;
    }

    // a record with the fields every kind shares; returns false when the command can draw nothing
    std::vector<u32> base_record(u16 ctrl, u16 pmod, u16 colr, u16 srca, int tw, int th, const u16 g[4])
    {
        std::vector<u32> r(CMD_WORDS, 0);
        r[C_CTRL] = ctrl; r[C_PMOD] = pmod; r[C_COLR] = colr; r[C_TEXBASE] = (u32)srca * 8;
        r[C_TEXW] = (u32)tw; r[C_TEXH] = (u32)th;
        for (int i = 0; i < 4; i++) r[C_G0 + i] = g[i];
        r[C_SYSX1] = (u32)hi(sys_x1); r[C_SYSY1] = (u32)hi(sys_y1);
        r[C_UX0] = (u32)lo(usr_x0); r[C_UY0] = (u32)lo(usr_y0); r[C_UX1] = (u32)hi(usr_x1); r[C_UY1] = (u32)hi(usr_y1);
        r[C_ECOFF] = EC_NONE;
        r[C_THICK] = 1;
        r[C_VBASE] = vbase;
        return r;
    }

    // clip the bounding box and store the record
    void add(std::vector<u32> &r, int x0, int y0, int x1, int y1)
    {
        int sx1 = (int)r[C_SYSX1], sy1 = (int)r[C_SYSY1];
        x0 = std::max(x0, 0); y0 = std::max(y0, 0);
        x1 = std::min({x1, sx1, f.area_w - 1}); y1 = std::min({y1, sy1, f.area_h - 1});
        u16 pmod = (u16)r[C_PMOD];
        if ((pmod & 0x400) && !(pmod & 0x200)) {     // user clip, drawing inside only
            x0 = std::max(x0, (int)r[C_UX0]); y0 = std::max(y0, (int)r[C_UY0]);
            x1 = std::min(x1, (int)r[C_UX1]); y1 = std::min(y1, (int)r[C_UY1]);
        }
        if (x0 > x1 || y0 > y1) return;
        if (r[C_KIND] != K_FQUAD && (r[C_FLAGS] & F_TEXTURED)) {
            int mode = (pmod >> 3) & 7;
            if (mode >= 6) return;                   // such texels are never drawn
            if (!(pmod & 0x80) && !(r[C_FLAGS] & (F_OUTLINE | F_OWNSHAPE)) && tex_has_endcode(r[C_TEXBASE], (int)r[C_TEXW], (int)r[C_TEXH], mode)) {   // (an outlined sprite: spriteedge.cpp clear_after_ends)
                r[C_ECOFF] = (u32)f.ec_line_cmd.size();
                f.ec_line_cmd.insert(f.ec_line_cmd.end(), r[C_NLINES], (u32)(f.cmds.size() / CMD_WORDS));
            }
        }
        if (pmod & 0x100) f.has_mesh = true;
        r[C_INDEX] = (u32)(f.cmds.size() / CMD_WORDS);
        f.cmds.insert(f.cmds.end(), r.begin(), r.end());
        bb.insert(bb.end(), {x0, y0, x1, y1});
    }

    // a quad A-B-C-D (1x coordinates, local offset added). Above 1x:
    //  - an axis-aligned rectangle (sprites, windows, bars, 1-dot lines) covers the scaled blocks of all the dots it
    //    covered: its far vertices move to the far side of their blocks, so tiles meet without gaps and texels stay whole;
    //  - any other quad (3D geometry) keeps its vertices at their dots' block centres, so meshes keep their shared
    //    edges and a sliver stays as thin as its geometry (moving those vertices outward made hidden slivers show)
    void quad(std::vector<u32> &r, const s32 xs[4], const s32 ys[4])
    {
        int X[4], Y[4];
        bool rect1 = xs[0] == xs[3] && xs[1] == xs[2] && ys[0] == ys[1] && ys[2] == ys[3];   // A-B horizontal
        bool rect2 = xs[0] == xs[1] && xs[2] == xs[3] && ys[0] == ys[3] && ys[1] == ys[2];   // A-B vertical
        for (int axis = 0; axis < 2; axis++) {
            const s32 *v = axis ? ys : xs;
            int *out = axis ? Y : X;
            if (S == 1) { for (int i = 0; i < 4; i++) out[i] = v[i]; continue; }
            if (!rect1 && !rect2) { for (int i = 0; i < 4; i++) out[i] = v[i] * S + (S - 1) / 2; continue; }
            s32 mn = std::min({v[0], v[1], v[2], v[3]}), mx = std::max({v[0], v[1], v[2], v[3]});
            for (int i = 0; i < 4; i++) {
                bool far;
                if (mn != mx) far = v[i] == mx;
                else if (rect1) far = axis ? i >= 2 : (i == 1 || i == 2);      // degenerate: lines still span a block
                else far = axis ? (i == 1 || i == 2) : i >= 2;
                out[i] = v[i] * S + (far ? S - 1 : 0);
            }
        }
        r[C_KIND] = K_QUAD;
        r[C_XA] = (u32)X[0]; r[C_YA] = (u32)Y[0]; r[C_XB] = (u32)X[1]; r[C_YB] = (u32)Y[1];
        r[C_XC] = (u32)X[2]; r[C_YC] = (u32)Y[2]; r[C_XD] = (u32)X[3]; r[C_YD] = (u32)Y[3];
        int ln = std::max(std::abs(X[3] - X[0]), std::abs(Y[3] - Y[0])), rn = std::max(std::abs(X[2] - X[1]), std::abs(Y[2] - Y[1]));
        int n = std::max(ln, rn);
        r[C_N] = (u32)n;
        r[C_NLINES] = (u32)(n + 1);
        r[C_FLAGS] |= F_AA;
        if (S > 1) r[C_FLAGS] |= F_HIRES;
        // a quad that is not a rectangle, drawn opaquely (replace-like): its first and last scan lines (the two edges across
        // the lines) are drawn again shifted by up to S - 1 dots along the minor axis, so each edge covers whole 1x dots as at 1x;
        // without that, two quads whose shared edges are a dot apart at 1x (touching there) are S - 1 dots apart at Nx (a crack)
        int fat = 0;
        u16 pm = (u16)r[C_PMOD];
        bool opaque = !(pm & 0x8000) && (pm & 7) != 1 && (pm & 7) != 3 && (pm & 7) != 7;
        if (S > 1 && !rect1 && !rect2 && opaque && o.edge_fat) {
            fat = S;
            r[C_FLAGS] |= F_EDGEFAT;
            r[C_NLINES] += (u32)(2 * (S / 2));
        }
        // the same quads' scan lines also run out to the ends of the 1x blocks their end points lie in (the side edges)
        if (S > 1 && !rect1 && !rect2 && opaque && o.side_fat) { fat = S; r[C_FLAGS] |= F_SIDEFAT; }
        if (S > 1 && (rect1 || rect2)) r[C_FLAGS] |= F_RECT;
        else if (S > 1 && o.snap_1x) r[C_FLAGS] |= F_SNAP;
        // the Saturn's texels (the 1x dot's own) for everything but SGL's 3D output; walls, floors and models sample finely
        if (S > 1 && o.tex_1x && (r[C_FLAGS] & F_TEXTURED) && cls != CMD_FROM_SGL3D) r[C_FLAGS] |= F_TEX1X | (o.tex_1x_all ? F_TEX1XALL : 0u);
        add(r, std::min({X[0], X[1], X[2], X[3]}) - fat, std::min({Y[0], Y[1], Y[2], Y[3]}) - fat,
            std::max({X[0], X[1], X[2], X[3]}) + fat, std::max({Y[0], Y[1], Y[2], Y[3]}) + fat);
    }


    // are the polygon's four corners in one plane, as the projection sees it? 1 / w is an affine function of the screen position over
    // a plane: fit it to the three corners that span the largest triangle and test the fourth (a tolerance of 0.5 % of the largest
    // 1 / w; all four 1 / w must be positive). Only such polygons take the perspective-correct mapping.
    static bool fq_coplanar(const enh::FPoly &fp)
    {
        double mx = 0;
        for (int i = 0; i < 4; i++) {
            if (!(fp.invw[i] > 0)) return false;
            mx = std::max(mx, (double)fp.invw[i]);
        }
        double best = 0;
        int bi = 0;
        for (int k = 0; k < 4; k++) {           // the corner left out: the triangle of the other three
            int a = (k + 1) & 3, b = (k + 2) & 3, c = (k + 3) & 3;
            double ar = std::fabs(((double)fp.x[b] - fp.x[a]) * ((double)fp.y[c] - fp.y[a]) - ((double)fp.y[b] - fp.y[a]) * ((double)fp.x[c] - fp.x[a]));
            if (ar > best) { best = ar; bi = k; }
        }
        if (best < 1e-9) return false;
        int a = (bi + 1) & 3, b = (bi + 2) & 3, c = (bi + 3) & 3;
        double e1x = (double)fp.x[b] - fp.x[a], e1y = (double)fp.y[b] - fp.y[a], e2x = (double)fp.x[c] - fp.x[a], e2y = (double)fp.y[c] - fp.y[a];
        double det = e1x * e2y - e1y * e2x;
        double d1 = (double)fp.invw[b] - fp.invw[a], d2 = (double)fp.invw[c] - fp.invw[a];
        double gx = (d1 * e2y - d2 * e1y) / det, gy = (e1x * d2 - e2x * d1) / det;
        double pred = (double)fp.invw[a] + gx * ((double)fp.x[bi] - fp.x[a]) + gy * ((double)fp.y[bi] - fp.y[a]);
        return std::fabs(pred - (double)fp.invw[bi]) <= 0.005 * mx;
    }

    // a float polygon (SG4b): the marker command's polygon with the list's state; the record's vertices are float bits in the
    // internal resolution's index space (a dot's centre is an integer: the 1x vertex v sits at v * S + (S - 1) / 2, as the exact
    // path's quads put it), see gpu_shared.h K_FQUAD
    void fquad(const u8 *c)
    {
        u32 idx = be16(c + 0x1E);
        if (!o.fpolys || idx >= o.nfpolys) return;
        const enh::FPoly &fp = o.fpolys[idx];
        u16 octl = be16(c + 0x0C), pmod = be16(c + 4), colr = be16(c + 6), srca = be16(c + 8), size = be16(c + 10), grda = be16(c + 0x1C);
        int cmd = octl & 15, tw = ((size >> 8) & 0x3F) * 8, th = size & 0xFF;
        bool textured = cmd != 4;
        if (textured && (!tw || !th)) return;
        int mode = (pmod >> 3) & 7;
        if (textured && mode >= 6) return;
        u16 g[4] = {0, 0, 0, 0};
        if ((pmod & 7) >= 4)
            for (int i = 0; i < 4; i++) g[i] = rd16((u32)grda * 8 + 2 * i);
        std::vector<u32> r = base_record(octl & 0x3F, pmod, colr, srca, tw, th, g);
        r[C_KIND] = K_FQUAD;
        r[C_FLAGS] = (textured ? (F_TEXTURED | (o.filter ? F_FILTER : 0u)) : 0u) | (S > 1 ? F_HIRES : 0u);
        if (textured && !(pmod & 0x80) && tex_has_endcode(r[C_TEXBASE], tw, th, mode)) r[C_FLAGS] |= F_ENDCODE;
        double mnx = 1e30, mny = 1e30, mxx = -1e30, mxy = -1e30;
        for (int i = 0; i < 4; i++) {
            double x = ((double)fp.x[i] + loc_x) * S + (S - 1) * 0.5, y = ((double)fp.y[i] + loc_y) * S + (S - 1) * 0.5;
            if (!(std::fabs(x) < 1e7 && std::fabs(y) < 1e7)) return;          // not a number, or past anything on screen
            float fx = (float)x, fy = (float)y;
            memcpy(&r[C_XA + 2 * i], &fx, 4); memcpy(&r[C_YA + 2 * i], &fy, 4);
            mnx = std::min(mnx, x); mxx = std::max(mxx, x); mny = std::min(mny, y); mxy = std::max(mxy, y);
        }
        f.n_fquad++;
        if (textured) f.n_fquad_tex++;
        if (fp.seam) r[C_FLAGS] |= F_SEAM;
        if (textured && o.persp && fq_coplanar(fp)) { r[C_FLAGS] |= F_PERSP; f.n_persp++; }
        r[FQ_HD] = textured && o.fpoly_slot ? o.fpoly_slot[idx] : 0u;
        if (r[FQ_HD]) f.n_hd++;
        r[FQ_GAB] = (u32)g[0] | (u32)g[1] << 16;
        r[FQ_GCD] = (u32)g[2] | (u32)g[3] << 16;
        memcpy(&r[FQ_INVW0], &fp.invw[0], 4); memcpy(&r[FQ_INVW1], &fp.invw[1], 4);
        memcpy(&r[FQ_INVW2], &fp.invw[2], 4); memcpy(&r[FQ_INVW3], &fp.invw[3], 4);
        r[C_NLINES] = 0;
        auto cl = [](double v) { return (int)std::max(-1e6, std::min(1e6, v)); };
        int mg = fp.seam ? (int)std::ceil(SEAM_DOTS * S) + 1 : 1;          // (the bounding box: F_SEAM covers dots outside the edges)
        add(r, cl(std::ceil(mnx)) - mg, cl(std::ceil(mny)) - mg, cl(std::floor(mxx)) + mg, cl(std::floor(mxy)) + mg);
    }

    // SG4d: the HD slot + 1 of a textured exact command (0: none)
    u32 outl = 0;           // the flags cmd_hd found for its command (F_OUTLINE: a character sprite; F_OWNSHAPE: a glyph with its own shape)
    u32 cmd_hd(const u8 *c)
    {
        outl = 0;
        if (!o.cmd_hd) return 0;
        g_dbg_rec = (u32)(f.cmds.size() / CMD_WORDS);
        u32 sl = o.cmd_hd(c);
        outl = (S > 1 && (sl & 0x80000000u)) ? F_OUTLINE | ((sl & 0x40000000u) ? F_OUTLINE_L : 0u) : 0u;       // HDC_OUTLINE (gpu_renderer.h)
        if ((sl & 0xC0000000u) == 0x40000000u && (sl & 0x3FFFFFFFu)) outl = F_OWNSHAPE;    // HDC_OWNSHAPE, once the image is there
        sl &= 0x3FFFFFFFu;
        if (sl) f.n_hd_cmd++;
        return sl;
    }

    void command(const u8 *c)
    {
        u16 ctrl = be16(c), pmod = be16(c + 4), colr = be16(c + 6), srca = be16(c + 8), size = be16(c + 10),
            grda = be16(c + 0x1C);
        int cmd = ctrl & 15;
        int tw = ((size >> 8) & 0x3F) * 8, th = size & 0xFF;
        u16 g[4] = {0, 0, 0, 0};
        if ((pmod & 7) >= 4)
            for (int i = 0; i < 4; i++) g[i] = rd16((u32)grda * 8 + 2 * i);
        // texture filtering: 3D textures only; a command known to come from the 2D side (sprites, windows, text, the HUD) stays sharp
        u32 tex_flags = F_TEXTURED | (o.filter && cls != CMD_FROM_2D ? F_FILTER : 0u);
        switch (cmd) {
        case 0: {               // normal sprite
            if (!tw || !th) return;
            s32 x = coord(c, 0x0C) + loc_x, y = coord(c, 0x0E) + loc_y;
            static const u16 zero[4] = {0, 0, 0, 0};    // the reference draws normal sprites with Gouraud value 0
            std::vector<u32> r = base_record(ctrl, pmod, colr, srca, tw, th, zero);
            r[C_FLAGS] = tex_flags;
            r[XQ_HD] = cmd_hd(c); r[C_FLAGS] |= outl;
            if (S == 1) {
                r[C_KIND] = K_NORMAL;
                r[C_XA] = (u32)x; r[C_YA] = (u32)y;
                r[C_N] = (u32)(th - 1); r[C_NLINES] = (u32)th;
                add(r, x, y, x + tw - 1, y + th - 1);
            } else {
                // above 1x: a scaled sprite over the same dots (texel stepping by dot centres keeps whole texels)
                s32 xs[4] = {x, x + tw - 1, x + tw - 1, x}, ys[4] = {y, y, y + th - 1, y + th - 1};
                quad(r, xs, ys);
            }
            return;
        }
        case 1: {               // scaled sprite
            if (!tw || !th) return;
            s32 xa = coord(c, 0x0C), ya = coord(c, 0x0E);
            s32 x0, y0, x1, y1;
            int zp = (ctrl >> 8) & 15;
            if (!zp) {
                x0 = xa; y0 = ya; x1 = coord(c, 0x14); y1 = coord(c, 0x16);
            } else {
                s32 w = coord(c, 0x10), h = coord(c, 0x12);
                switch (zp & 3) {
                case 2: x0 = xa - w / 2; x1 = xa + (w + 1) / 2; break;
                case 3: x0 = xa - w; x1 = xa; break;
                default: x0 = xa; x1 = xa + w; break;
                }
                switch (zp >> 2) {
                case 2: y0 = ya - h / 2; y1 = ya + (h + 1) / 2; break;
                case 3: y0 = ya - h; y1 = ya; break;
                default: y0 = ya; y1 = ya + h; break;
                }
            }
            std::vector<u32> r = base_record(ctrl, pmod, colr, srca, tw, th, g);
            r[C_FLAGS] = tex_flags;
            r[XQ_HD] = cmd_hd(c); r[C_FLAGS] |= outl;
            s32 xs[4] = {x0 + loc_x, x1 + loc_x, x1 + loc_x, x0 + loc_x}, ys[4] = {y0 + loc_y, y0 + loc_y, y1 + loc_y, y1 + loc_y};
            quad(r, xs, ys);
            return;
        }
        case 2: case 3: case 4: {   // distorted sprite, polygon
            bool textured = cmd != 4;
            if (textured && (!tw || !th)) return;
            std::vector<u32> r = base_record(ctrl, pmod, colr, srca, tw, th, g);
            r[C_FLAGS] = textured ? tex_flags : 0u;
            r[XQ_HD] = textured ? cmd_hd(c) : 0u;
            if (textured) r[C_FLAGS] |= outl;
            s32 xs[4], ys[4];
            for (int i = 0; i < 4; i++) { xs[i] = coord(c, 0x0C + 4 * i) + loc_x; ys[i] = coord(c, 0x0E + 4 * i) + loc_y; }
            quad(r, xs, ys);
            return;
        }
        case 5: case 6: case 7: {   // polyline, line
            std::vector<u32> r = base_record(ctrl, pmod, colr, srca, tw, th, g);
            r[C_KIND] = K_LINES;
            bool poly = cmd != 6;
            r[C_FLAGS] = poly ? F_POLYLINE : 0u;
            s32 mnx = 1 << 30, mny = 1 << 30, mxx = -(1 << 30), mxy = -(1 << 30);
            for (int i = 0; i < 4; i++) {
                s32 x = coord(c, 0x0C + 4 * i) + loc_x, y = coord(c, 0x0E + 4 * i) + loc_y;
                r[C_XA + 2 * i] = (u32)x; r[C_YA + 2 * i] = (u32)y;
                if (poly || i < 2) { mnx = std::min(mnx, x); mxx = std::max(mxx, x); mny = std::min(mny, y); mxy = std::max(mxy, y); }
            }
            r[C_THICK] = (u32)S;
            r[C_NLINES] = (u32)((poly ? 4 : 1) * S);
            add(r, lo(mnx), lo(mny), hi(mxx), hi(mxy));
            return;
        }
        case 12:                    // a float polygon's marker (SG4b; hardware: no command)
            fquad(c);
            return;
        case 8: case 11:            // user clipping
            usr_x0 = clip_x(be16(c + 0x0C)); usr_y0 = be16(c + 0x0E) & 0x1FF;
            usr_x1 = clip_x(be16(c + 0x14)); usr_y1 = be16(c + 0x16) & 0x1FF;
            return;
        case 9:                     // system clipping
            sys_x1 = (be16(c + 0x14) & 0x3FF) + 2 * ox; sys_y1 = be16(c + 0x16) & 0x1FF;
            return;
        case 10:                    // local coordinates
            loc_x = coord(c, 0x0C) + ox; loc_y = coord(c, 0x0E);
            return;
        default:
            return;
        }
    }

    void run()
    {
        u32 a = 0, ret = 0;
        bool have_ret = false;
        u8 c[32];
        const bool host = s.host_cmds && s.host_slots;      // the list in host memory (VdpSnapshot::host_cmds)
        const u32 mask = host ? 0xFFFFFFFFu : 0x7FFFF;      // a host list's addresses are not wrapped
        for (u32 guard = 0; guard < (host ? std::max<u32>(20000, 2 * s.host_slots) : 20000u); guard++) {
            if (host) {
                if ((a >> 5) < s.host_slots && !(a & 31)) memcpy(c, s.host_cmds + a, 32);
                else { memset(c, 0, 32); c[0] = 0x80; }    // past the array: the end
            } else
                for (int k = 0; k < 32; k++) c[k] = vram[(a + k) & 0x7FFFF];
            u16 ct = be16(c);
            if (ct & 0x8000) break;
            int jp = (ct >> 12) & 7;
            if (!(jp & 4)) {
                if (f.list_commands >= o.max_cmds) break;
                f.list_commands++;
                cls = s.cmd_cls && o.use_cls && (a >> 5) < s.cmd_cls_slots && !(a & 31) ? s.cmd_cls[a >> 5] : (u8)CMD_UNKNOWN;
                auto ov = o.cmd_copy.find(a);
                int ci = ov == o.cmd_copy.end() ? 0 : ov->second.first;
                if (ci > 0 && ci <= (int)o.vram_copies.size()) {
                    dv = o.vram_copies[ci - 1];
                    vbase = (u32)ci * 0x80000;
                    u8 cc[32];
                    for (int k = 0; k < 32; k++) cc[k] = dv[(a + k) & 0x7FFFF];
                    command(ov->second.second ? c : cc);
                    dv = vram;
                    vbase = 0;
                } else command(c);
            }
            u32 link = (u32)be16(c + 2) * 8 & mask;
            switch (jp & 3) {
            case 0: a = (a + 32) & mask; break;
            case 1: a = link; break;
            case 2: if (!have_ret) { ret = (a + 32) & mask; have_ret = true; } a = link; break;
            case 3: if (have_ret) { a = ret; have_ret = false; } else a = (a + 32) & mask; break;
            }
        }
    }

    // the tiles of row ty a record can touch: [tx0, tx1] (empty when tx0 > tx1). Bounding box, and for quads the convex
    // hull of the four vertices (every scan line runs between two edge points, so all dots lie inside it): the hull's
    // extent across the row's band is the extent of the six vertex-to-vertex segments clipped to the band
    void row_span(size_t r, int ty, int &tx0, int &tx1) const
    {
        const int T = f.tile;
        tx0 = bb[4 * r] / T; tx1 = bb[4 * r + 2] / T;
        const u32 *c = &f.cmds[r * CMD_WORDS];
        if (c[C_KIND] != K_QUAD && c[C_KIND] != K_FQUAD) return;
        const double mg = (c[C_FLAGS] & (F_EDGEFAT | F_SIDEFAT)) ? (double)S             // the shifted edge lines reach S dots further
                        : (c[C_KIND] == K_FQUAD && (c[C_FLAGS] & F_SEAM)) ? (double)SEAM_DOTS * S  // (13 Dec 2026, review) the seam band
                        : 0.0;                                                           // (past the 1.5 dots from 5x up)
        double ylo = ty * T - 1.5 - mg, yhi = ty * T + T + 0.5 + mg;
        double px[4], py[4];
        for (int i = 0; i < 4; i++) { px[i] = (s32)c[C_XA + 2 * i]; py[i] = (s32)c[C_YA + 2 * i]; }
        if (c[C_KIND] == K_FQUAD)
            for (int i = 0; i < 4; i++) { float fx, fy; memcpy(&fx, &c[C_XA + 2 * i], 4); memcpy(&fy, &c[C_YA + 2 * i], 4); px[i] = fx; py[i] = fy; }
        double xmin = 1e30, xmax = -1e30;
        for (int a = 0; a < 4; a++)
            for (int b = a + 1; b < 4; b++) {
                double x0 = px[a], y0 = py[a], x1 = px[b], y1 = py[b];
                if ((y0 < ylo && y1 < ylo) || (y0 > yhi && y1 > yhi)) continue;
                double t0 = 0, t1 = 1;
                if (y0 != y1) {
                    double ta = (ylo - y0) / (y1 - y0), tb = (yhi - y0) / (y1 - y0);
                    t0 = std::max(0.0, std::min(ta, tb)); t1 = std::min(1.0, std::max(ta, tb));
                    if (t0 > t1) continue;
                }
                double xa = x0 + (x1 - x0) * t0, xb = x0 + (x1 - x0) * t1;
                xmin = std::min({xmin, xa, xb}); xmax = std::max({xmax, xa, xb});
            }
        if (xmin > xmax) { tx0 = 1; tx1 = 0; return; }
        tx0 = std::max(tx0, (int)std::floor((xmin - 1.5 - mg) / T));
        tx1 = std::min(tx1, (int)std::floor((xmax + 1.5 + mg) / T));
    }

    void bin()
    {
        int nt = f.tiles_x * f.tiles_y;
        std::vector<u32> cnt((size_t)nt, 0);
        size_t nrec = bb.size() / 4;
        for (size_t r = 0; r < nrec; r++)
            for (int ty = bb[4 * r + 1] / f.tile; ty <= bb[4 * r + 3] / f.tile; ty++) {
                int tx0, tx1;
                row_span(r, ty, tx0, tx1);
                for (int tx = tx0; tx <= tx1; tx++) cnt[(size_t)ty * f.tiles_x + tx]++;
            }
        f.tile_ranges.assign((size_t)nt * 2, 0);
        u32 total = 0;
        for (int t = 0; t < nt; t++) { f.tile_ranges[2 * t] = total; total += cnt[t]; }
        f.tile_cmds.assign(total, 0);
        std::vector<u32> fill((size_t)nt, 0);
        for (size_t r = 0; r < nrec; r++)
            for (int ty = bb[4 * r + 1] / f.tile; ty <= bb[4 * r + 3] / f.tile; ty++) {
                int tx0, tx1;
                row_span(r, ty, tx0, tx1);
                for (int tx = tx0; tx <= tx1; tx++) {
                    size_t t = (size_t)ty * f.tiles_x + tx;
                    f.tile_cmds[f.tile_ranges[2 * t] + fill[t]++] = (u32)r;
                }
            }
        for (int t = 0; t < nt; t++) f.tile_ranges[2 * t + 1] = cnt[t];
        f.tile_list.clear();
        for (int t = 0; t < nt; t++) if (cnt[t]) f.tile_list.push_back((u32)t);
    }
};

}  // namespace

void vdp1_setup(const VdpSnapshot &s, const Vdp1SetupOptions &o, Vdp1Frame &f)
{
    f = Vdp1Frame();
    f.scale = std::clamp(o.scale, 1, 8);
    int S = f.scale;
    // (W0 A) with the widescreen's sides the framebuffer is the wide picture's width (the Saturn's 512 at 1x while that holds it)
    const int pw = std::max(0, o.wide_pad);
    if (S == 1) { f.area_w = std::max(512, o.disp_w + 2 * pw); f.area_h = 256; }
    else { f.area_w = (pw ? o.disp_w + 2 * pw : std::min(o.disp_w, 512)) * S; f.area_h = std::min(o.disp_h, 256) * S; }
    f.tile = TILE;
    f.tiles_x = (f.area_w + f.tile - 1) / f.tile;
    f.tiles_y = (f.area_h + f.tile - 1) / f.tile;
    f.eos = (s.v1.fbcr >> 4) & 1;
    // erase window: EWLR (x1 / 8 in 14-9, y1 in 8-0), EWRR (x3 / 8 in 15-9, y3 in 8-0); x from x1 below x3, y from y1
    // to y3 inclusive (16-bit framebuffer)
    int x1 = ((s.v1.ewlr >> 9) & 0x3F) * 8, y1 = s.v1.ewlr & 0x1FF;
    int x3 = ((s.v1.ewrr >> 9) & 0x7F) * 8, y3 = s.v1.ewrr & 0x1FF;
    int ex = std::min(x3, 512), ey = std::min(y3, 255) + 1;
    if (ex > x1 && ey > y1) {
        f.er_x0 = (u32)(x1 * S); f.er_x1 = (u32)(ex * S); f.er_y0 = (u32)(y1 * S); f.er_y1 = (u32)(ey * S);
        if (pw) { f.er_x0 = 0; f.er_x1 = (u32)f.area_w; }      // (W0 A) the sides are erased with the picture
    }
    f.ewdr = s.v1.ewdr;
    Vdp1SetupOptions oo = o;
    if (const char *ef = getenv("VDPGPU_EDGEFAT")) oo.edge_fat = atoi(ef) != 0;
    if (const char *ef = getenv("VDPGPU_SNAP1X")) oo.snap_1x = atoi(ef) != 0;
    if (const char *ef = getenv("VDPGPU_SIDEFAT")) oo.side_fat = atoi(ef) != 0;
    if (const char *ef = getenv("VDPGPU_CLS")) oo.use_cls = atoi(ef) != 0;
    if (const char *ef = getenv("VDPGPU_TEX1X")) { oo.tex_1x = atoi(ef) != 0; oo.tex_1x_all = atoi(ef) == 2; }
    Builder b(s, oo, f);
    b.run();
    b.bin();
    size_t nrec = f.cmds.size() / CMD_WORDS;
    f.line_base.resize(nrec + 1);
    u32 total = 0;
    for (size_t r = 0; r < nrec; r++) { f.line_base[r] = total; total += f.cmds[r * CMD_WORDS + C_NLINES]; }
    f.line_base[nrec] = total;
}

}  // namespace vdpgpu
