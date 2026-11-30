// CPU reference VDP1 (see vdp1_ref.h). Every drawing rule below was measured against Beetle's framebuffers over 65
// snapshots (runtime/video/ref/README.md, "VDP1 rules as measured"; Work/sf3pc/vdp_ref_report.md and
// vdp_ref2_report.md for the method). The GPU path implements the same rules.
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
static inline int idiv_floor(long long a, long long b)
{
    long long q = a / b;
    if ((a % b) && ((a < 0) != (b < 0))) q--;
    return (int)q;
}

// ---- the stepping rule (measured) ---------------------------------------------------------------------------------
// Every stepped quantity -- a texel column along a line, a texel row from line to line, a Gouraud channel along an
// edge or a line -- takes, at point i of n + 1 points (i = 0..n), one of `size` values 0..size-1 by this rule:
//   shrinking (size > n + 1): floor((i + 1/2) * size / (n + 1)), the value under the point's centre;
//   otherwise:                nearest of i * (size - 1) / n, halves down (the ends map to the ends);
//   one point (n = 0):        size / 2 (the shrinking rule's centre sample).
int vdp1_step(int i, int n, int size)
{
    if (n <= 0) return size / 2;
    if (size > n + 1) return idiv_floor((2LL * i + 1) * size, 2LL * (n + 1));
    return idiv_floor(2LL * i * (size - 1) + n - 1, 2LL * n);
}

// a value going from a to b over points 0..n: the rule always runs upward from the smaller end value, so a falling
// value is stepped from point n back (this decides where the halves go)
int vdp1_ramp(int a, int b, int i, int n)
{
    return a <= b ? a + vdp1_step(i, n, b - a + 1) : b + vdp1_step(n - i, n, a - b + 1);
}

// the three 5-bit Gouraud channels of two table values, each by vdp1_ramp
static u32 gramp(u32 a, u32 b, int i, int n)
{
    u32 out = 0;
    for (int sh = 0; sh < 15; sh += 5) out |= (u32)vdp1_ramp((a >> sh) & 31, (b >> sh) & 31, i, n) << sh;
    return out;
}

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
    debug_dots.clear();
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
    const bool host = s.host_cmds && s.host_slots;          // the list in host memory (VdpSnapshot::host_cmds)
    const u32 mask = host ? 0xFFFFFFFFu : 0x7FFFF;          // a host list's addresses are not wrapped
    static const u8 end_cmd[32] = {0x80};
    for (u32 guard = 0; guard < (host ? std::max<u32>(20000, 2 * s.host_slots) : 20000u); guard++) {
        const u8 *c = vram + a;
        if (host) c = (a >> 5) < s.host_slots && !(a & 31) ? s.host_cmds + a : end_cmd;
        u16 ct = be16(c);
        if (ct & 0x8000) break;
        int jp = (ct >> 12) & 7;
        if (!(jp & 4)) {
            if ((int)cmd_addr.size() >= max_cmds) break;    // replay oracle: the emulator's VDP1 stopped here
            cmd_addr.push_back(a);
            // replay oracle only: this command's words and data read from another copy of VRAM (the game rewrote it
            // while the emulator's VDP1 drew; see replay.cpp --pick-vram-cmd)
            auto ov = cmd_vram.find(a);
            if (ov != cmd_vram.end()) {     // the words too, or (cmd_vram_data) only the data the words point at
                vram = ov->second;
                command(cmd_vram_data.count(a) ? c : vram + a);
                vram = s.vdp1_vram.data();
            }
            else command(c);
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
        if (cmd == 6) line(x[0], y[0], x[1], y[1], 0, false, gouraud[0], gouraud[1]);
        else
            for (int i = 0; i < 4; i++) line(x[i], y[i], x[(i + 1) & 3], y[(i + 1) & 3], 0, false, gouraud[i], gouraud[(i + 1) & 3]);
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

// the texel at (u, v) of the texture as stored (flips are the callers'): false when transparent; *end on an end code
bool Vdp1Ref::texel(int u, int v, u16 &out, bool &end) const
{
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
    case 2: case 6:                      // half luminance: each channel halved
        d = (c & 0x8000) ? (u16)(((c & 0x7BDE) >> 1) | 0x8000) : c;
        break;
    case 3: case 7:                      // half transparency over an RGB pixel: each channel (below + new) / 2, truncated
        if ((d & 0x8000) && (c & 0x8000))
            d = (u16)(0x8000 | (((d & 0x7C00) + (c & 0x7C00)) >> 1 & 0x7C00) | (((d & 0x3E0) + (c & 0x3E0)) >> 1 & 0x3E0) |
                      (((d & 31) + (c & 31)) >> 1));
        else d = c;
        break;
    }
    if (!cmd_addr.empty() && cmd_addr.back() == debug_cmd) debug_dots.push_back({x, y, cur_u, cur_v, d, g, cur_line, cur_dot, cur_lines, cur_dots});
}

void Vdp1Ref::normal_sprite(s32 x, s32 y)
{
    for (int v = 0; v < tex_h; v++) {
        int ecs = 0;     // end codes met on this row: the second one ends it (measured)
        int tv = (ctrl & 0x20) ? tex_h - 1 - v : v;
        for (int u = 0; u < tex_w; u++) {
            u16 col; bool end;
            if (!texel((ctrl & 0x10) ? tex_w - 1 - u : u, tv, col, end)) { if (end && ++ecs >= 2) break; continue; }
            plot(x + u, y + v, col, 0);
        }
    }
}

// One line from (x0, y0) to (x1, y1), dot by dot from the first point.
//   Dots: a Bresenham walk over n = max(|dx|, |dy|) steps. Where the minor axis' offset is exactly half way, a polygon
//   line (quad == true) steps it late (the halves go toward the line's start); a line or polyline command's halves go
//   toward its end with the smaller major-axis coordinate.
//   Gap-filling dot (polygon lines): on every step that moves both axes, one more dot at (x + sx, y) when the x and y
//   steps have the same sign, else at (x, y + sy), with the texel and Gouraud value of the dot after the step.
//   Texel column of dot i (textured lines): vdp1_step(i, n, w); on a horizontally flipped command dot i reads stored
//   column vdp1_step(n - i, n, w) (the stepping runs from the line's far end). High-speed shrink on a shrinking line
//   (n + 1 < w): the even texels (odd with FBCR EOS) as a half-width texture: 2 * vdp1_step(., n, w / 2) + EOS.
//   End codes: the second distinct end-code texel read ends the line.
//   Gouraud: each channel vdp1_ramp(g0, g1, i, n).
void Vdp1Ref::line(s32 x0, s32 y0, s32 x1, s32 y1, int v, bool quad_line, u32 g0, u32 g1)
{
    int dx = x1 - x0, dy = y1 - y0, adx = iabs(dx), ady = iabs(dy), sx = sgn(dx), sy = sgn(dy);
    int n = std::max(adx, ady);
    // skip lines wholly outside the system clip
    if ((x0 < 0 && x1 < 0) || (y0 < 0 && y1 < 0) || (x0 > sys_x1 && x1 > sys_x1) || (y0 > sys_y1 && y1 > sys_y1)) return;
    bool tl = quad_line && textured;
    s32 x = x0, y = y0;
    bool xmaj = adx >= ady;
    int err = xmaj ? -adx : -ady;
    // halves late: step on err > 0 instead of err >= 0
    bool major_up = xmaj ? sx > 0 : sy > 0;
    if (quad_line || major_up) err -= 1;
    bool hss = tl && (pmod & 0x1000) && n + 1 < tex_w;
    bool hflip = ctrl & 0x10;
    int ecs = 0, last_u = -1;
    struct Dot { u16 col; bool draw, stop; u32 g; int u; };
    // the values of dot i (called in order: end codes are counted along the line)
    auto value = [&](int i) {
        Dot o{colr, true, false, gramp(g0, g1, i, n), 0};
        if (tl) {
            int j = hflip ? n - i : i;
            int u = hss ? 2 * vdp1_step(j, n, tex_w / 2) + eos : vdp1_step(j, n, tex_w);
            bool end;
            o.u = u;
            o.draw = texel(u, v, o.col, end);
            if (end && !(opt.hss_ec == 1 && (pmod & 0x1000)) && u != last_u && ++ecs >= 2) o.stop = true;
            last_u = u;
        }
        return o;
    };
    auto put = [&](s32 px, s32 py, const Dot &d, int i) {
        cur_u = d.u; cur_v = v; cur_dot = i; cur_dots = n;
        if (d.draw) plot(px, py, d.col, d.g);
    };
    Dot cur = value(0);
    for (int i = 0; i <= n; i++) {
        if (cur.stop) break;
        put(x, y, cur, i);
        if (i == n) break;
        Dot next = value(i + 1);
        Dot gap = next;
        gap.draw = next.draw && !next.stop;
        if (xmaj) {
            err += 2 * ady;
            if (err >= 0) {
                if (quad_line) { if (sx == sy) put(x + sx, y, gap, i + 1); else put(x, y + sy, gap, i + 1); }
                y += sy; err -= 2 * adx;
            }
            x += sx;
        } else {
            err += 2 * adx;
            if (err >= 0) {
                if (quad_line) { if (sx == sy) put(x + sx, y, gap, i + 1); else put(x, y + sy, gap, i + 1); }
                x += sx; err -= 2 * ady;
            }
            y += sy;
        }
        cur = next;
    }
}

// Point i (0..n) of a quad edge from (x0, y0) to (x1, y1): the edge is a Bresenham line over its own length
// L = max(|dx|, |dy|); line i takes its point k = nearest of i * L / n, and the point's minor-axis offset is nearest of
// k * minor / L. Both halves go toward the edge's end with the smaller major-axis coordinate (x for edges with
// |dx| >= |dy|, else y).
static void edge_point(s32 x0, s32 y0, s32 x1, s32 y1, int i, int n, s32 &ox, s32 &oy, int &k, int &L)
{
    int dx = x1 - x0, dy = y1 - y0;
    L = std::max(iabs(dx), iabs(dy));
    k = 0;
    if (!L || !n) { ox = x0; oy = y0; return; }
    bool xmaj = iabs(dx) >= iabs(dy);
    bool to_end = xmaj ? dx < 0 : dy < 0;     // the smaller major-axis coordinate is the edge's end
    k = to_end ? idiv_floor(2LL * i * L + n, 2LL * n) : idiv_floor(2LL * i * L + n - 1, 2LL * n);
    auto minor = [&](int m, int s) {
        long long num = 2LL * k * m;
        return s * (to_end ? idiv_floor(num + L, 2LL * L) : idiv_floor(num + L - 1, 2LL * L));
    };
    if (xmaj) { ox = x0 + sgn(dx) * k; oy = y0 + minor(iabs(dy), sgn(dy)); }
    else { oy = y0 + sgn(dy) * k; ox = x0 + minor(iabs(dx), sgn(dx)); }
}

// A quad: left edge A -> D, right edge B -> C, n + 1 lines with n the longer edge's length; line i from the left
// edge's point i to the right edge's (edge_point). Texel row of line i: vdp1_step(i, n, h); a vertically flipped
// command reads stored row vdp1_step(n - i, n, h). Gouraud at the line's ends: each edge's channels stepped over the
// edge's own length at its point k (vdp1_ramp(A, D, k, L) on the left, (B, C) on the right).
void Vdp1Ref::quad(s32 xa, s32 ya, s32 xb, s32 yb, s32 xc, s32 yc, s32 xd, s32 yd)
{
    int ln = std::max(iabs(xd - xa), iabs(yd - ya)), rn = std::max(iabs(xc - xb), iabs(yc - yb));
    int n = std::max(ln, rn);
    // whole quad outside the system clip
    s32 mnx = std::min({xa, xb, xc, xd}), mxx = std::max({xa, xb, xc, xd});
    s32 mny = std::min({ya, yb, yc, yd}), mxy = std::max({ya, yb, yc, yd});
    if (mxx < 0 || mxy < 0 || mnx > sys_x1 || mny > sys_y1) return;
    for (int i = 0; i <= n; i++) {
        s32 lx, ly, rx, ry;
        int lk, lL, rk, rL;
        edge_point(xa, ya, xd, yd, i, n, lx, ly, lk, lL);
        edge_point(xb, yb, xc, yc, i, n, rx, ry, rk, rL);
        int v = textured ? vdp1_step((ctrl & 0x20) ? n - i : i, n, tex_h) : 0;
        u32 gl = gramp(gouraud[0], gouraud[3], lk, lL), gr = gramp(gouraud[1], gouraud[2], rk, rL);
        cur_line = i; cur_lines = n;
        line(lx, ly, rx, ry, v, true, gl, gr);
    }
}

}  // namespace vdpref
