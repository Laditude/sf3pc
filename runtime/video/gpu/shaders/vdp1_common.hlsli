// VDP1 on the GPU: resources shared by the end-code pass and the rasteriser, command records, texel fetches in the
// Saturn's byte order, scan-line setup and the closed form of a scan line's dot positions.
#ifndef VDP1_COMMON_HLSLI
#define VDP1_COMMON_HLSLI
#include "../gpu_shared.h"
#include "vdp1_rules.hlsli"

ByteAddressBuffer vram1 : register(t0, space0);         // VDP1 VRAM, 512 KB, Saturn byte order
StructuredBuffer<uint> cmds : register(t1, space0);      // CMD_WORDS per command

cbuffer Vdp1Params : register(b0, space2)
{
    uint p_scale;       // internal resolution multiplier
    uint p_area_w;      // framebuffer dots drawn (internal resolution); also the row stride
    uint p_area_h;
    uint p_tiles_x;
    uint p_er_x0;       // erase window [x0, x1) x [y0, y1) at the internal resolution, filled with p_ewdr
    uint p_er_x1;
    uint p_er_y0;
    uint p_er_y1;
    uint p_ewdr;
    uint p_eos;         // FBCR EOS: high-speed shrink takes the odd texels
    uint p_mesh_parity; // mesh draws the dots whose 1x (x ^ y) & 1 equals this (hardware: 0)
    uint p_ec_lines;
    uint p_debug;       // debugging: 1 puts the last writer's record index + 1 in a dot's upper 16 bits, 2 its line + 1
    uint p_pad1;
    uint p_pad2;
    uint p_pad3;
};

uint rd8(uint a)
{
    a &= 0x7FFFF;
    return (vram1.Load(a & ~3u) >> ((a & 3u) * 8)) & 0xFF;
}
uint rd16(uint a)
{
    a &= 0x7FFFE;
    uint w = vram1.Load(a & ~3u);
    if ((a & 2u) != 0) w >>= 16;
    return ((w & 0xFF) << 8) | ((w >> 8) & 0xFF);
}

struct Cmd {
    uint kind, ctrl, pmod, colr, texbase;
    int texw, texh;
    int xa, ya, xb, yb, xc, yc, xd, yd;
    int n;
    uint g0, g1, g2, g3;
    int sysx1, sysy1, ux0, uy0, ux1, uy1;
    uint ecoff, flags;
    int nlines, thick;
};

Cmd make_cmd(uint w[CMD_WORDS])
{
    Cmd c;
    c.kind = w[C_KIND]; c.ctrl = w[C_CTRL]; c.pmod = w[C_PMOD]; c.colr = w[C_COLR]; c.texbase = w[C_TEXBASE];
    c.texw = (int)w[C_TEXW]; c.texh = (int)w[C_TEXH];
    c.xa = (int)w[C_XA]; c.ya = (int)w[C_YA]; c.xb = (int)w[C_XB]; c.yb = (int)w[C_YB];
    c.xc = (int)w[C_XC]; c.yc = (int)w[C_YC]; c.xd = (int)w[C_XD]; c.yd = (int)w[C_YD];
    c.n = (int)w[C_N];
    c.g0 = w[C_G0]; c.g1 = w[C_G1]; c.g2 = w[C_G2]; c.g3 = w[C_G3];
    c.sysx1 = (int)w[C_SYSX1]; c.sysy1 = (int)w[C_SYSY1];
    c.ux0 = (int)w[C_UX0]; c.uy0 = (int)w[C_UY0]; c.ux1 = (int)w[C_UX1]; c.uy1 = (int)w[C_UY1];
    c.ecoff = w[C_ECOFF]; c.flags = w[C_FLAGS]; c.nlines = (int)w[C_NLINES]; c.thick = (int)w[C_THICK];
    return c;
}

Cmd load_cmd(uint index)
{
    uint w[CMD_WORDS];
    [unroll] for (uint k = 0; k < CMD_WORDS; k++) w[k] = cmds[index * CMD_WORDS + k];
    return make_cmd(w);
}

// The texel at raw texture column u, row v (no flips): false when not drawn; end set on an end code
bool texel_raw(Cmd c, int u, int v, out uint col, out bool end)
{
    uint mode = (c.pmod >> 3) & 7;
    bool spd = (c.pmod & 0x40) != 0, ecd = (c.pmod & 0x80) != 0;
    end = false;
    col = 0;
    uint idx = (uint)(v * c.texw + u);
    if (mode <= 1) {
        uint b = rd8(c.texbase + idx / 2);
        uint nb = (u & 1) != 0 ? (b & 15) : (b >> 4);
        if (nb == 15 && !ecd) { end = true; return false; }
        if (nb == 0 && !spd) return false;
        col = mode == 0 ? ((c.colr & 0xFFF0) | nb) : rd16(c.colr * 8 + nb * 2);
        return true;
    }
    if (mode <= 4) {
        uint b = rd8(c.texbase + idx);
        if (b == 0xFF && !ecd) { end = true; return false; }
        if (b == 0 && !spd) return false;
        uint m = mode == 2 ? 0x3Fu : mode == 3 ? 0x7Fu : 0xFFu;
        col = (c.colr & ~m & 0xFFFF) | (b & m);
        return true;
    }
    if (mode == 5) {
        uint p = rd16(c.texbase + idx * 2);
        if (p == 0x7FFF && !ecd) { end = true; return false; }
        if ((p & 0x8000) == 0 && !spd) return false;
        col = p;
        return true;
    }
    return false;
}

// texel at (u, v) in the line's own terms: the command's flip bits applied first
bool texel(Cmd c, int u, int v, out uint col, out bool end)
{
    if ((c.ctrl & 0x10) != 0) u = c.texw - 1 - u;
    if ((c.ctrl & 0x20) != 0) v = c.texh - 1 - v;
    return texel_raw(c, u, v, col, end);
}

// Bilinear filter of an RGB texture (mode 5) at raw texture position (s, t) in texels (centres at integers): the
// opaque taps weighted, the result opaque
uint texel_filtered(Cmd c, float s, float t, uint nearest)
{
    float s0 = floor(s), t0 = floor(t);
    float fs = s - s0, ft = t - t0;
    float3 acc = 0;
    float wsum = 0;
    [unroll] for (int k = 0; k < 4; k++) {
        int u = clamp((int)s0 + (k & 1), 0, c.texw - 1), v = clamp((int)t0 + (k >> 1), 0, c.texh - 1);
        float w = ((k & 1) != 0 ? fs : 1 - fs) * ((k >> 1) != 0 ? ft : 1 - ft);
        uint p = rd16(c.texbase + (uint)(v * c.texw + u) * 2);
        bool opaque = (p & 0x8000) != 0 || ((c.pmod & 0x40) != 0 && p != 0x7FFF);
        if (opaque && w > 0) {
            acc += w * float3(p & 31, (p >> 5) & 31, (p >> 10) & 31);
            wsum += w;
        }
    }
    if (wsum <= 0) return nearest;
    uint3 q = (uint3)clamp(round(acc / wsum), 0, 31);
    return 0x8000u | (q.z << 10) | (q.y << 5) | q.x;
}

// One scan line of a command
struct Line {
    int x0, y0, x1, y1;
    int v;              // texel row (line's own terms; texel() applies the flip)
    float tc;           // raw texture row, continuous (filtering)
    uint g0, g1;        // Gouraud at the ends
    bool skip;          // wholly outside the system clip
};

Line line_setup(Cmd c, int i)
{
    Line L;
    L.v = 0; L.tc = 0;
    bool hires = (c.flags & F_HIRES) != 0;
    if (c.kind == K_QUAD) {
        int n = c.n;
        L.x0 = edge_at(c.xa, c.xd, i, n); L.y0 = edge_at(c.ya, c.yd, i, n);
        L.x1 = edge_at(c.xb, c.xc, i, n); L.y1 = edge_at(c.yb, c.yc, i, n);
        if ((c.flags & F_TEXTURED) != 0) {
            L.v = tex_row(i, n, c.texh, hires);
            float t = (float)(2 * i + 1) * (float)c.texh / (float)(2 * n + 2) - 0.5;
            L.tc = (c.ctrl & 0x20) != 0 ? (float)(c.texh - 1) - t : t;
        }
        L.g0 = glerp(c.g0, c.g3, i, n);
        L.g1 = glerp(c.g1, c.g2, i, n);
    } else if (c.kind == K_NORMAL) {
        L.x0 = c.xa; L.y0 = c.ya + i; L.x1 = c.xa + c.texw - 1; L.y1 = L.y0;
        L.v = i;
        L.tc = (float)((c.ctrl & 0x20) != 0 ? c.texh - 1 - i : i);
        L.g0 = 0; L.g1 = 0;
    } else {
        // K_LINES: segment s of the line or polyline, drawn as c.thick parallel lines (S at scale S) that cover the
        // scaled dots: the minor axis offset by k, the major axis extended to whole blocks
        int S = c.thick, s = i / S, k = i % S;
        int ax, ay, bx, by;
        uint ga, gb;
        int s1 = (c.flags & F_POLYLINE) != 0 ? ((s + 1) & 3) : 1;
        ax = s == 0 ? c.xa : s == 1 ? c.xb : s == 2 ? c.xc : c.xd;
        ay = s == 0 ? c.ya : s == 1 ? c.yb : s == 2 ? c.yc : c.yd;
        bx = s1 == 0 ? c.xa : s1 == 1 ? c.xb : s1 == 2 ? c.xc : c.xd;
        by = s1 == 0 ? c.ya : s1 == 1 ? c.yb : s1 == 2 ? c.yc : c.yd;
        ga = s == 0 ? c.g0 : s == 1 ? c.g1 : s == 2 ? c.g2 : c.g3;
        gb = s1 == 0 ? c.g0 : s1 == 1 ? c.g1 : s1 == 2 ? c.g2 : c.g3;
        bool xm = abs(bx - ax) >= abs(by - ay);
        int e0x = 0, e1x = 0, e0y = 0, e1y = 0;
        if (xm) { if (bx >= ax) e1x = S - 1; else e0x = S - 1; e0y = k; e1y = k; }
        else { if (by >= ay) e1y = S - 1; else e0y = S - 1; e0x = k; e1x = k; }
        L.x0 = ax * S + e0x; L.y0 = ay * S + e0y; L.x1 = bx * S + e1x; L.y1 = by * S + e1y;
        L.g0 = ga; L.g1 = gb;
    }
    L.skip = (L.x0 < 0 && L.x1 < 0) || (L.y0 < 0 && L.y1 < 0) || (L.x0 > c.sysx1 && L.x1 > c.sysx1) ||
             (L.y0 > c.sysy1 && L.y1 > c.sysy1);
    return L;
}

// floor((a * b + c) / d) and its remainder, for unsigned a, b, c, d (d > 0), without 64-bit types
void divmod_wide(uint a, uint b, uint c, uint d, out uint q, out uint r)
{
    if ((a < 0x8000 && b < 0x10000) || (b < 0x8000 && a < 0x10000)) {
        uint m = a * b + c;     // < 2^31 + c
        q = m / d; r = m - q * d;
        return;
    }
    // 32 x 32 -> 64 by 16-bit halves
    uint al = a & 0xFFFF, ah = a >> 16, bl = b & 0xFFFF, bh = b >> 16;
    uint ll = al * bl, lh = al * bh, hl = ah * bl, hh = ah * bh;
    uint mid = (ll >> 16) + (lh & 0xFFFF) + (hl & 0xFFFF);
    uint lo = (ll & 0xFFFF) | (mid << 16);
    uint hi = hh + (lh >> 16) + (hl >> 16) + (mid >> 16);
    uint lo2 = lo + c;
    if (lo2 < lo) hi++;
    lo = lo2;
    // long division (the quotient fits 32 bits here, so hi < d)
    uint rem = hi % d, quo = 0;
    for (int bit = 31; bit >= 0; bit--) {
        uint top = rem >> 31;
        rem = (rem << 1) | ((lo >> bit) & 1);
        quo <<= 1;
        if (top != 0 || rem >= d) { rem -= d; quo |= 1; }
    }
    q = quo; r = rem;
}

// A scan line's walk in major/minor terms: dot j sits at major m0 + sm * j, minor n0 + sn * k(j) with
// k(j) = floor((2 * amin * j + amaj) / (2 * amaj)); before the step after dot j the error term is rem(j) - 2 * amaj.
struct Walk {
    int m0, n0, sm, sn, amaj, amin, n;
    bool xmaj;
    int sx, sy;
};

Walk make_walk(Line L)
{
    Walk w;
    int dx = L.x1 - L.x0, dy = L.y1 - L.y0;
    int adx = abs(dx), ady = abs(dy);
    w.sx = dx < 0 ? -1 : 1; w.sy = dy < 0 ? -1 : 1;
    w.xmaj = adx >= ady;
    w.n = max(adx, ady);
    if (w.xmaj) { w.m0 = L.x0; w.n0 = L.y0; w.sm = w.sx; w.sn = w.sy; w.amaj = adx; w.amin = ady; }
    else { w.m0 = L.y0; w.n0 = L.x0; w.sm = w.sy; w.sn = w.sx; w.amaj = ady; w.amin = adx; }
    return w;
}

// minor steps taken before dot j, and the error term at dot j
void walk_at(Walk w, int j, out int k, out int err)
{
    if (w.amaj == 0) { k = 0; err = 0; return; }
    uint q, r;
    divmod_wide(2u * (uint)w.amin, (uint)j, (uint)w.amaj, 2u * (uint)w.amaj, q, r);
    k = (int)q;
    err = (int)r - 2 * w.amaj;
}

int2 walk_pos(Walk w, int j, int k)
{
    int m = w.m0 + w.sm * j, nn = w.n0 + w.sn * k;
    return w.xmaj ? int2(m, nn) : int2(nn, m);
}

// The dots j of a line that can land in [bx0, bx1] x [by0, by1] (or put a gap dot there): a conservative range
void walk_range(Walk w, int bx0, int bx1, int by0, int by1, out int jlo, out int jhi)
{
    int lo_m = w.xmaj ? bx0 : by0, hi_m = w.xmaj ? bx1 : by1;
    int lo_n = w.xmaj ? by0 : bx0, hi_n = w.xmaj ? by1 : bx1;
    lo_m--; hi_m++; lo_n--; hi_n++;     // gap dots sit one step from their dot
    if (w.sm > 0) { jlo = lo_m - w.m0; jhi = hi_m - w.m0; }
    else { jlo = w.m0 - hi_m; jhi = w.m0 - lo_m; }
    int K0, K1;
    if (w.sn > 0) { K0 = lo_n - w.n0; K1 = hi_n - w.n0; }
    else { K0 = w.n0 - hi_n; K1 = w.n0 - lo_n; }
    jlo = max(jlo, 0); jhi = min(jhi, w.n);
    if (K1 < 0) { jhi = -1; return; }
    if (w.amin == 0 || w.amaj == 0) {
        if (K0 > 0) jhi = -1;
        return;
    }
    // k(j) >= K  <=>  j >= (2K - 1) * amaj / (2 * amin); float bounds, widened by two (positions are tested exactly)
    if (K0 > 0) {
        float jf = ((2.0f * (float)K0 - 1.0f) * (float)w.amaj) / (2.0f * (float)w.amin);
        jlo = max(jlo, (int)min(floor(jf) - 2.0f, 1.0e9f));
    }
    float jf1 = ((2.0f * (float)(K1 + 1) - 1.0f) * (float)w.amaj) / (2.0f * (float)w.amin);
    jhi = min(jhi, (int)min(ceil(jf1) + 2.0f, 1.0e9f));
}

// The colour a dot j of line L draws: false when the texel is not drawn
bool dot_colour(Cmd c, Line L, Walk w, int j, out uint col, out uint g)
{
    g = glerp(L.g0, L.g1, j, w.n);
    col = c.colr;
    if ((c.flags & F_TEXTURED) == 0) return true;
    bool end;
    if (c.kind == K_NORMAL) return texel(c, j, L.v, col, end);
    bool hires = (c.flags & F_HIRES) != 0;
    bool flip = (c.ctrl & 0x10) != 0;
    int ii = flip ? w.n - j : j;
    int cu = tex_col(ii, w.n, c.texw, hires);
    if (hss_line(c.pmod, w.n, c.texw)) cu = (2 * tex_col(ii, w.n, c.texw / 2, hires)) | (int)p_eos;
    if (flip) cu = c.texw - 1 - cu;
    bool ok = texel(c, cu, L.v, col, end);
    if (ok && (c.flags & F_FILTER) != 0 && ((c.pmod >> 3) & 7) == 5) {
        float s = (float)(2 * ii + 1) * (float)c.texw / (float)(2 * w.n + 2) - 0.5;
        col = texel_filtered(c, s, L.tc, col);
    }
    return ok;
}

// The texel column dot j uses (for end-code counting)
int dot_column(Cmd c, Walk w, int j)
{
    if (c.kind == K_NORMAL) return j;
    bool hires = (c.flags & F_HIRES) != 0;
    bool flip = (c.ctrl & 0x10) != 0;
    int ii = flip ? w.n - j : j;
    int cu = tex_col(ii, w.n, c.texw, hires);
    if (hss_line(c.pmod, w.n, c.texw)) cu = (2 * tex_col(ii, w.n, c.texw / 2, hires)) | (int)p_eos;
    if (flip) cu = c.texw - 1 - cu;
    return cu;
}

// clipping and mesh for a dot at (x, y), inside the framebuffer area
bool plot_ok(Cmd c, int x, int y)
{
    if (x < 0 || y < 0 || x > c.sysx1 || y > c.sysy1) return false;
    if ((c.pmod & 0x400) != 0) {
        bool inside = x >= c.ux0 && x <= c.ux1 && y >= c.uy0 && y <= c.uy1;
        if ((c.pmod & 0x200) != 0 ? inside : !inside) return false;
    }
    if ((c.pmod & 0x100) != 0 && ((((uint)x / p_scale) ^ ((uint)y / p_scale)) & 1) != p_mesh_parity) return false;
    return true;
}

#endif
