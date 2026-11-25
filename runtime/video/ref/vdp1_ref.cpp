// CPU reference VDP1 (see vdp1_ref.h).
//
// Command table (32 bytes, big-endian words): +0 control (end bit 15, jump mode 14-12, zoom point 11-8, read direction
// 5-4, command 3-0), +2 link (address / 8), +4 draw mode, +6 colour, +8 texture address / 8, +A size (width / 8 in
// 13-8, height in 7-0), +C..+1A vertices A-D (x, y), +1C Gouraud table address / 8.
// Draw mode: MSB on 15, high-speed shrink 12, pre-clipping off 11, user clip mode 10-9, mesh 8, end codes off 7,
// transparent pixels drawn 6, colour mode 5-3, colour calculation 2-0.
#include "vdp1_ref.h"
#include <algorithm>
#include <cstdlib>
#include <cstring>

namespace vdpref {

static inline int iabs(int v) { return v < 0 ? -v : v; }
static inline int sgn(int v) { return v < 0 ? -1 : 1; }
static int g_gmode = 0, g_tmode = 0, g_vmode = 0;     // the calibration choices of the frame being drawn
static u32 gwide(u32 g);

s32 Vdp1Ref::coord(const u8 *c, int off) const
{
    s32 v = (int16_t)be16(c + off);
    int sh = 32 - opt.coord_bits;
    return (s32)((u32)v << sh) >> sh;
}

void Vdp1Ref::erase(const VdpSnapshot &s)
{
    // erase window: EWLR (x1 / 8 in 14-9, y1 in 8-0), EWRR (x3 / 8 in 15-9, y3 in 8-0), 16-bit framebuffer
    int x1 = ((s.v1.ewlr >> 9) & 0x3F) * 8, y1 = s.v1.ewlr & 0x1FF;
    int x3 = ((s.v1.ewrr >> 9) & 0x7F) * 8, y3 = s.v1.ewrr & 0x1FF;
    for (int i = 0; i < 512 * 256; i++) fb[i] = 0;
    for (int y = y1; y <= std::min(y3, 255); y++)
        for (int x = x1; x < std::min(x3, 512); x++) fb[y * 512 + x] = s.v1.ewdr;
}

void Vdp1Ref::draw_frame(const VdpSnapshot &s, u16 *out)
{
    vram = s.vdp1_vram.data();
    g_gmode = opt.gouraud_mode; g_tmode = opt.tex_mode; g_vmode = opt.texv_mode < 0 ? opt.tex_mode : opt.texv_mode;
    eos = (s.v1.fbcr >> 4) & 1;
    fb = out;
    stats = Vdp1Stats();
    cmd_addr.clear();
    if (owner) owner->assign(512 * 256, -1);
    erase(s);
    sys_x1 = 319; sys_y1 = 239;     // the values the game sets first replace these
    usr_x0 = usr_y0 = 0; usr_x1 = 319; usr_y1 = 239;
    loc_x = loc_y = 0;
    u32 a = 0, ret = 0;
    bool have_ret = false;
    for (int guard = 0; guard < 20000; guard++) {
        const u8 *c = vram + a;
        u16 ct = be16(c);
        if (ct & 0x8000) break;
        int jp = (ct >> 12) & 7;
        if (!(jp & 4)) { cmd_addr.push_back(a); command(c); }
        u32 link = (u32)be16(c + 2) * 8 & 0x7FFFF;
        switch (jp & 3) {
        case 0: a = (a + 32) & 0x7FFFF; break;
        case 1: a = link; break;
        case 2: if (!have_ret) { ret = (a + 32) & 0x7FFFF; have_ret = true; } a = link; break;
        case 3: if (have_ret) { a = ret; have_ret = false; } else a = (a + 32) & 0x7FFFF; break;
        }
    }
}

void Vdp1Ref::command(const u8 *c)
{
    ctrl = be16(c);
    int cmd = ctrl & 15;
    stats.commands++;
    stats.by_type[cmd]++;
    pmod = be16(c + 4); colr = be16(c + 6); srca = be16(c + 8); size = be16(c + 10); grda = be16(c + 0x1C);
    tex_w = ((size >> 8) & 0x3F) * 8; tex_h = size & 0xFF;
    if ((pmod & 7) >= 4)
        for (int i = 0; i < 4; i++) gouraud[i] = rd16((u32)grda * 8 + 2 * i);
    switch (cmd) {
    case 0: {               // normal sprite
        textured = true;
        if (!tex_w || !tex_h) return;
        stats.drawn++;
        normal_sprite(coord(c, 0x0C) + loc_x, coord(c, 0x0E) + loc_y);
        return;
    }
    case 1: {               // scaled sprite
        textured = true;
        if (!tex_w || !tex_h) return;
        s32 xa = coord(c, 0x0C), ya = coord(c, 0x0E);
        s32 x0, y0, x1, y1;
        int zp = (ctrl >> 8) & 15;
        if (!zp) {
            x0 = xa; y0 = ya; x1 = coord(c, 0x14); y1 = coord(c, 0x16);
        } else {
            s32 w = coord(c, 0x10), h = coord(c, 0x12);
            switch (zp & 3) {
            case 1: x0 = xa; x1 = xa + w; break;
            case 2: x0 = xa - w / 2; x1 = xa + (w + 1) / 2; break;
            case 3: x0 = xa - w; x1 = xa; break;
            default: x0 = xa; x1 = xa + w; break;
            }
            switch (zp >> 2) {
            case 1: y0 = ya; y1 = ya + h; break;
            case 2: y0 = ya - h / 2; y1 = ya + (h + 1) / 2; break;
            case 3: y0 = ya - h; y1 = ya; break;
            default: y0 = ya; y1 = ya + h; break;
            }
        }
        stats.drawn++;
        quad(x0 + loc_x, y0 + loc_y, x1 + loc_x, y0 + loc_y, x1 + loc_x, y1 + loc_y, x0 + loc_x, y1 + loc_y);
        return;
    }
    case 2: case 3: case 4: {    // distorted sprite, polygon
        textured = cmd != 4;
        if (textured && (!tex_w || !tex_h)) return;
        stats.drawn++;
        quad(coord(c, 0x0C) + loc_x, coord(c, 0x0E) + loc_y, coord(c, 0x10) + loc_x, coord(c, 0x12) + loc_y,
             coord(c, 0x14) + loc_x, coord(c, 0x16) + loc_y, coord(c, 0x18) + loc_x, coord(c, 0x1A) + loc_y);
        return;
    }
    case 5: case 7: case 6: {   // polyline, line
        textured = false;
        stats.drawn++;
        s32 x[4], y[4];
        for (int i = 0; i < 4; i++) { x[i] = coord(c, 0x0C + 4 * i) + loc_x; y[i] = coord(c, 0x0E + 4 * i) + loc_y; }
        auto g = [&](int i) { return g_gmode >= 4 ? gwide(gouraud[i]) : (u32)gouraud[i]; };
        if (cmd == 6) line(x[0], y[0], x[1], y[1], 0, false, g(0), g(1), false);
        else
            for (int i = 0; i < 4; i++) line(x[i], y[i], x[(i + 1) & 3], y[(i + 1) & 3], 0, false, g(i), g((i + 1) & 3), false);
        return;
    }
    case 8: case 11:            // user clipping
        usr_x0 = be16(c + 0x0C) & 0x3FF; usr_y0 = be16(c + 0x0E) & 0x1FF;
        usr_x1 = be16(c + 0x14) & 0x3FF; usr_y1 = be16(c + 0x16) & 0x1FF;
        return;
    case 9:                     // system clipping
        sys_x1 = be16(c + 0x14) & 0x3FF; sys_y1 = be16(c + 0x16) & 0x1FF;
        return;
    case 10:                    // local coordinates
        loc_x = coord(c, 0x0C); loc_y = coord(c, 0x0E);
        return;
    default:
        stats.skipped_bad++;
        return;
    }
}

bool Vdp1Ref::texel(int u, int v, u16 &out, bool &end) const
{
    if (ctrl & 0x10) u = tex_w - 1 - u;
    if (ctrl & 0x20) v = tex_h - 1 - v;
    u32 base = (u32)srca * 8;
    int mode = (pmod >> 3) & 7;
    bool spd = pmod & 0x40, ecd = (pmod & 0x80) || (opt.hss_ec == 2 && (pmod & 0x1000));
    end = false;
    switch (mode) {
    case 0: case 1: {
        u32 a = base + (u32)(v * tex_w + u) / 2;
        u8 b = vram[a & 0x7FFFF];
        u32 n = (u & 1) ? (b & 15) : (b >> 4);
        if (n == 15 && !ecd) { end = true; return false; }
        if (n == 0 && !spd) return false;
        out = mode == 0 ? (u16)((colr & 0xFFF0) | n) : rd16((u32)colr * 8 + n * 2);
        return true;
    }
    case 2: case 3: case 4: {
        u8 b = vram[(base + (u32)(v * tex_w + u)) & 0x7FFFF];
        if (b == 0xFF && !ecd) { end = true; return false; }
        if (b == 0 && !spd) return false;
        u16 m = mode == 2 ? 0x3F : mode == 3 ? 0x7F : 0xFF;
        out = (u16)((colr & ~m) | (b & m));
        return true;
    }
    case 5: {
        u16 p = rd16(base + (u32)(v * tex_w + u) * 2);
        if (p == 0x7FFF && !ecd) { end = true; return false; }
        if (!(p & 0x8000) && !spd) return false;
        out = p;
        return true;
    }
    default:
        return false;
    }
}

void Vdp1Ref::plot(s32 x, s32 y, u16 c, u32 g)
{
    if (x < 0 || y < 0 || x > sys_x1 || y > sys_y1 || x >= 512 || y >= 256) return;
    if (pmod & 0x400) {
        bool in = x >= usr_x0 && x <= usr_x1 && y >= usr_y0 && y <= usr_y1;
        if ((pmod & 0x200) ? in : !in) return;
    }
    if ((pmod & 0x100) && ((x ^ y) & 1)) return;
    u16 &d = fb[y * 512 + x];
    stats.pixels++;
    if (owner) (*owner)[y * 512 + x] = (int)cmd_addr.size() - 1;
    if (pmod & 0x8000) { d |= 0x8000; return; }
    int cc = pmod & 7;
    if (cc >= 4 && (c & 0x8000)) {      // Gouraud: each channel moved by (table value - 16), clamped
        int r = (c & 31) + (int)(g & 31) - 16, gg = ((c >> 5) & 31) + (int)((g >> 5) & 31) - 16,
            b = ((c >> 10) & 31) + (int)((g >> 10) & 31) - 16;
        r = std::clamp(r, 0, 31); gg = std::clamp(gg, 0, 31); b = std::clamp(b, 0, 31);
        c = (u16)(0x8000 | b << 10 | gg << 5 | r);
    }
    switch (cc) {
    case 0: case 4: case 5: d = c; break;
    case 1:                              // shadow: the pixel below at half brightness (RGB only)
        if (d & 0x8000) d = (u16)(((d & 0x7BDE) >> 1) | 0x8000);
        break;
    case 2: case 6:                      // half luminance
        d = (c & 0x8000) ? (u16)(((c & 0x7BDE) >> 1) | 0x8000) : c;
        break;
    case 3: case 7:                      // half transparency over an RGB pixel
        if ((d & 0x8000) && (c & 0x8000)) d = (u16)((((d & 0x7BDE) + (c & 0x7BDE)) >> 1) | 0x8000);
        else d = c;
        break;
    }
    if (!cmd_addr.empty() && cmd_addr.back() == debug_cmd) debug_dots.push_back({x, y, cur_u, cur_v, d, g, cur_line, cur_dot, cur_lines, cur_dots});
}

void Vdp1Ref::normal_sprite(s32 x, s32 y)
{
    for (int v = 0; v < tex_h; v++) {
        int ecs = 0;     // end codes met on this row: the second one ends it (measured)
        for (int u = 0; u < tex_w; u++) {
            u16 col; bool end;
            if (!texel(u, v, col, end)) { if (end && ++ecs >= 2) break; continue; }
            plot(x + u, y + v, col, 0);
        }
    }
}



static int idiv_floor(long long a, long long b) { long long q = a / b; if ((a % b) && ((a < 0) != (b < 0))) q--; return (int)q; }

// Gouraud values travel as three 10-bit channels with 5 fraction bits (modes 4 and 5: the edges' values keep their
// fractions into the lines) or as 5:5:5 (the other modes)
static u32 gwide(u32 g) { u32 o = 0; for (int k = 0; k < 3; k++) o |= ((g >> (5 * k)) & 31) << (10 * k + 5); return o; }
static u32 gnarrow(u32 g, bool round)
{
    u32 o = 0;
    for (int k = 0; k < 3; k++) {
        int v = (int)((g >> (10 * k)) & 1023);
        v = round ? (v + 16) >> 5 : v >> 5;
        o |= (u32)std::min(v, 31) << (5 * k);
    }
    return o;
}
static u32 glerp_wide(u32 a, u32 b, int i, int n)
{
    if (n <= 0) return a;
    u32 out = 0;
    for (int k = 0; k < 3; k++) {
        int ca = (a >> (10 * k)) & 1023, cb = (b >> (10 * k)) & 1023, d = cb - ca;
        out |= (u32)(ca + idiv_floor(2LL * d * i + n, 2LL * n)) << (10 * k);
    }
    return out;
}

// one channel-wise interpolation of two 5:5:5 Gouraud values
static u32 glerp(u32 a, u32 b, int i, int n)
{
    if (g_gmode >= 4) return glerp_wide(a, b, i, n);
    if (n <= 0) return a;
    u32 out = 0;
    for (int sh = 0; sh < 15; sh += 5) {
        int ca = (a >> sh) & 31, cb = (b >> sh) & 31, d = cb - ca, v;
        switch (g_gmode) {
        default: v = ca + d * i / n; break;                                   // toward zero
        case 1: v = ca + idiv_floor(2LL * d * i + n, 2LL * n); break;         // nearest
        case 2: v = ca + idiv_floor((long long)d * i, n); break;              // floor
        case 3: v = ca + idiv_floor((long long)(d) * i + n - 1, n); break;   // ceiling
        }
        out |= (u32)v << sh;
    }
    return out;
}

// texture coordinate of step i of n (n + 1 dots) over size texels
static int tstep(int i, int n, int size, int mode = -1)
{
    if (n <= 0) return 0;
    switch (mode < 0 ? g_tmode : mode) {
    default: return (int)((long long)i * size / (n + 1));
    case 1: return idiv_floor(2LL * i * (size - 1) + n, 2LL * n);
    case 2: return idiv_floor((long long)i * (size - 1), n);
    case 3: return std::min(size - 1, idiv_floor((long long)i * size, n));
    case 4: return std::min(size - 1, idiv_floor(2LL * i * size + n, 2LL * (n + 1)));   // nearest of i * size / (n + 1), halves down
    case 5: return std::min(size - 1, idiv_floor(2LL * i * size + n + 1, 2LL * (n + 1)));   // nearest, halves up
    case 6: return size > n + 1 ? std::min(size - 1, idiv_floor(2LL * i * size + n + 1, 2LL * (n + 1)))
                                : idiv_floor(2LL * i * (size - 1) + n, 2LL * n);
    case 7: return idiv_floor(2LL * i * (size - 1) + n - 1, 2LL * n);                  // nearest of i * (size - 1) / n, halves down
    }
}

void Vdp1Ref::line(s32 x0, s32 y0, s32 x1, s32 y1, int v, bool aa, u32 g0, u32 g1, bool tl)
{
    int dx = x1 - x0, dy = y1 - y0, adx = iabs(dx), ady = iabs(dy), sx = sgn(dx), sy = sgn(dy);
    int n = std::max(adx, ady);
    // skip lines wholly outside the system clip
    if ((x0 < 0 && x1 < 0) || (y0 < 0 && y1 < 0) || (x0 > sys_x1 && x1 > sys_x1) || (y0 > sys_y1 && y1 > sys_y1)) return;
    s32 x = x0, y = y0;
    bool xmaj = adx >= ady;
    int err = xmaj ? -adx : -ady;
    // the gap-filling dot of a diagonal step: along the minor axis first or the major one, per direction class
    // (major axis, x sign, y sign; aa_mask bit set: minor axis first)
    bool aa_minor = (opt.aa_mask >> ((xmaj ? 4 : 0) | (sx > 0 ? 2 : 0) | (sy > 0 ? 1 : 0))) & 1;
    int ecs = 0, last_u = -1;      // end codes met on this line; the second one ends it (measured on normal sprites)
    for (int i = 0; i <= n; i++) {
        u16 col = colr;
        u32 g = glerp(g0, g1, i, n);
        if (g_gmode >= 4) g = gnarrow(g, g_gmode == 4);
        bool draw = true;
        if (tl) {
            bool end;
            int ii = ((opt.flip_mode & 1) && (ctrl & 0x10)) ? n - i : i;     // flip_mode 1: a flipped line steps from its far end
            cur_u = tstep(ii, n, tex_w);
            if ((pmod & 0x1000) && opt.hss_mode && (opt.hss_mode == 3 || opt.hss_mode == 7 || n + 1 + opt.hss_thr < tex_w)) {
                if (opt.hss_mode >= 5) cur_u = 2 * tstep(ii, n, tex_w / 2) | eos;   // the even (or odd) texels as a half-width texture
                else if (opt.hss_mode == 4 && (ctrl & 0x10)) cur_u = tex_w - 1 - (((tex_w - 1 - cur_u) & ~1) | eos);
                else cur_u = (cur_u & ~1) | eos;
            }
            if ((opt.flip_mode & 1) && (ctrl & 0x10)) cur_u = tex_w - 1 - cur_u;
            cur_v = v; cur_dot = i; cur_dots = n;
            draw = texel(cur_u, v, col, end);
            if (end && !(opt.hss_ec == 1 && (pmod & 0x1000)) && (opt.ec_mode == 0 || cur_u != last_u) && ++ecs >= 2 && opt.ec_mode != 2) break;
            last_u = cur_u;
        }
        if (draw) plot(x, y, col, g);
        if (i == n) break;
        if (xmaj) {
            err += 2 * ady;
            if (err >= 0) {
                if (aa && draw) { if (aa_minor) plot(x, y + sy, col, g); else plot(x + sx, y, col, g); }
                y += sy; err -= 2 * adx;
            }
            x += sx;
        } else {
            err += 2 * adx;
            if (err >= 0) {
                if (aa && draw) { if (aa_minor) plot(x + sx, y, col, g); else plot(x, y + sy, col, g); }
                x += sx; err -= 2 * ady;
            }
            y += sy;
        }
    }
}

void Vdp1Ref::quad(s32 xa, s32 ya, s32 xb, s32 yb, s32 xc, s32 yc, s32 xd, s32 yd)
{
    // left edge A -> D, right edge B -> C, both walked in the same number of steps (the longer edge's length)
    int ln = std::max(iabs(xd - xa), iabs(yd - ya)), rn = std::max(iabs(xc - xb), iabs(yc - yb));
    int n = std::max(ln, rn);
    // whole quad outside the system clip
    s32 mnx = std::min({xa, xb, xc, xd}), mxx = std::max({xa, xb, xc, xd});
    s32 mny = std::min({ya, yb, yc, yd}), mxy = std::max({ya, yb, yc, yd});
    if (mxx < 0 || mxy < 0 || mnx > sys_x1 || mny > sys_y1) return;
    auto at = [&](s32 a, s32 b, int i) {
        if (!n) return a;
        long long d = (long long)(b - a) * i;
        switch (opt.edge_mode) {
        default: return a + (s32)((d >= 0 ? d + n / 2 : d - n / 2) / n);     // nearest, halves away from zero
        case 1: return a + idiv_floor(2 * d + n, 2LL * n);                  // nearest, halves up
        case 2: return a + (s32)(d / n);                                    // toward zero
        case 3: return a + idiv_floor(d, n);                                // floor
        }
    };
    for (int i = 0; i <= n; i++) {
        s32 lx = at(xa, xd, i), ly = at(ya, yd, i), rx = at(xb, xc, i), ry = at(yb, yc, i);
        int iv = ((opt.flip_mode & 2) && (ctrl & 0x20)) ? n - i : i;
        int v = textured ? tstep(iv, n, tex_h, g_vmode) : 0;
        if (textured && (opt.flip_mode & 2) && (ctrl & 0x20)) v = tex_h - 1 - v;
        if (textured && (pmod & 0x1000) && opt.hss_mode == 6 && n + 1 < tex_h) v = 2 * tstep(i, n, tex_h / 2, g_vmode) | eos;
        else if (textured && (pmod & 0x1000) && opt.hss_mode >= 2 && opt.hss_mode <= 3 && (opt.hss_mode == 3 || n + 1 < tex_h)) v = (v & ~1) | eos;
        u32 ga = gouraud[0], gb = gouraud[1], gc = gouraud[2], gd = gouraud[3];
        if (g_gmode >= 4) { ga = gwide(ga); gb = gwide(gb); gc = gwide(gc); gd = gwide(gd); }
        u32 gl = glerp(ga, gd, i, n), gr = glerp(gb, gc, i, n);
        cur_line = i; cur_lines = n;
        line(lx, ly, rx, ry, v, opt.line_aa, gl, gr, textured);
    }
}

}  // namespace vdpref
