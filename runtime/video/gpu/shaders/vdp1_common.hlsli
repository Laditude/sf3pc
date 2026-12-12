// VDP1 on the GPU: resources shared by the end-code pass and the rasteriser, command records, texel fetches in the
// Saturn's byte order, scan-line setup and the closed form of a scan line's dot positions (rules: vdp1_rules.hlsli).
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

#define p_plane p_pad3      // PL_* bits: the 24-bit plane (SG4c)

// reads from the VRAM copy at byte offset base (0: the snapshot's; others only for the replay's test oracle)
uint rd8(uint base, uint a)
{
    a = base + (a & 0x7FFFF);
    return (vram1.Load(a & ~3u) >> ((a & 3u) * 8)) & 0xFF;
}
uint rd16(uint base, uint a)
{
    a = base + (a & 0x7FFFE);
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
    uint vbase;
    uint index;         // the record's index (list order)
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
    c.ecoff = w[C_ECOFF]; c.flags = w[C_FLAGS]; c.nlines = (int)w[C_NLINES]; c.thick = (int)w[C_THICK]; c.vbase = w[C_VBASE];
    c.index = w[C_INDEX];
    return c;
}

Cmd load_cmd(uint index)
{
    uint w[CMD_WORDS];
    [unroll] for (uint k = 0; k < CMD_WORDS; k++) w[k] = cmds[index * CMD_WORDS + k];
    return make_cmd(w);
}

// The texel at stored texture column u, row v: false when not drawn; end set on an end code
bool texel_raw(Cmd c, int u, int v, out uint col, out bool end)
{
    uint mode = (c.pmod >> 3) & 7;
    bool spd = (c.pmod & 0x40) != 0, ecd = (c.pmod & 0x80) != 0;
    end = false;
    col = 0;
    uint idx = (uint)(v * c.texw + u);
    if (mode <= 1) {
        uint b = rd8(c.vbase, c.texbase + idx / 2);
        uint nb = (u & 1) != 0 ? (b & 15) : (b >> 4);
        if (nb == 15 && !ecd) { end = true; return false; }
        if (nb == 0 && !spd) return false;
        col = mode == 0 ? ((c.colr & 0xFFF0) | nb) : rd16(c.vbase, c.colr * 8 + nb * 2);
        return true;
    }
    if (mode <= 4) {
        uint b = rd8(c.vbase, c.texbase + idx);
        if (b == 0xFF && !ecd) { end = true; return false; }
        if (b == 0 && !spd) return false;
        uint m = mode == 2 ? 0x3Fu : mode == 3 ? 0x7Fu : 0xFFu;
        col = (c.colr & ~m & 0xFFFF) | (b & m);
        return true;
    }
    if (mode == 5) {
        uint p = rd16(c.vbase, c.texbase + idx * 2);
        if (p == 0x7FFF && !ecd) { end = true; return false; }
        if ((p & 0x8000) == 0 && !spd) return false;
        col = p;
        return true;
    }
    return false;
}

// Bilinear filter of an RGB texture (mode 5) at stored texture position (s, t) in texels (centres at integers): the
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
        uint p = rd16(c.vbase, c.texbase + (uint)(v * c.texw + u) * 2);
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

// (12 Dec 2026, the owner: "smooth only the outline of sprites") F_OUTLINE / F_EDGES at stored texture position (s, t) (texel
// centres at integers): the 2 x 2 texels round it. The dot is drawn where the bilinear of their drawn mask is at least one half,
// so the silhouette follows a smooth line at the internal resolution instead of the texels' steps; its colour is the drawn
// texel nearest to it, so the features inside stay as drawn. F_EDGES also smooths the edges between colours: with the drawn
// taps far apart in brightness (an edge) they split at their middle brightness and the side holding at least half the weight
// gives the colour (the mean of its taps), so the boundary follows the same smooth line; taps close together (a gradient, a
// flat area) are blended as bilinear does. Colours are averaged only for RGB words (modes 1 and 5); end codes are not drawn
bool texel_outline(Cmd c, float s, float t, bool edges, inout uint col)
{
    float s0 = floor(s), t0 = floor(t);
    float fs = s - s0, ft = t - t0;
    uint pc[4]; float pw[4]; bool po[4];
    float m = 0, best = -1;
    uint bc = col;
    [unroll] for (int k = 0; k < 4; k++) {
        int u = clamp((int)s0 + (k & 1), 0, c.texw - 1), v = clamp((int)t0 + (k >> 1), 0, c.texh - 1);
        pw[k] = ((k & 1) != 0 ? fs : 1 - fs) * ((k >> 1) != 0 ? ft : 1 - ft);
        bool e;
        po[k] = texel_raw(c, u, v, pc[k], e);
        if (po[k]) {
            m += pw[k];
            if (pw[k] > best) { best = pw[k]; bc = pc[k]; }
        }
    }
    if (m < 0.5f) return false;
    col = bc;
    uint mode = (c.pmod >> 3) & 7;
    if (!edges || (mode != 1 && mode != 5)) return true;
    float lum[4];
    float lo = 1e9f, hi = -1e9f;
    [unroll] for (int k2 = 0; k2 < 4; k2++) {
        uint p = pc[k2];
        lum[k2] = 2.0f * (float)(p & 31) + 4.0f * (float)((p >> 5) & 31) + (float)((p >> 10) & 31);
        if (po[k2]) { lo = min(lo, lum[k2]); hi = max(hi, lum[k2]); }
    }
    bool split = hi - lo > 28.0f;           // (7 x 31 at most: a quarter of the range apart is an edge)
    float mid = 0.5f * (lo + hi), wb = 0;
    [unroll] for (int k3 = 0; k3 < 4; k3++) if (po[k3] && lum[k3] >= mid) wb += pw[k3];
    bool bright = wb >= 0.5f * m;
    float3 acc = 0;
    float ws = 0;
    [unroll] for (int k4 = 0; k4 < 4; k4++) {
        if (!po[k4] || (split && ((lum[k4] >= mid) != bright))) continue;
        uint p = pc[k4];
        acc += pw[k4] * float3(p & 31, (p >> 5) & 31, (p >> 10) & 31);
        ws += pw[k4];
    }
    if (ws <= 0) return true;
    uint3 q = (uint3)clamp(round(acc / ws), 0, 31);
    col = 0x8000u | (q.z << 10) | (q.y << 5) | q.x;
    return true;
}

// One scan line of a command
struct Line {
    int x0, y0, x1, y1;
    int v;              // stored texel row (flip applied)
    float tc;           // stored texel row, continuous (filtering)
    uint g0, g1;        // Gouraud at the ends
    bool skip;          // wholly outside the system clip
    uint ext;           // LN_EXT: dots added before (bits 0-3) and after (4-7) the line, and the 1x column mapping flags (bits 8-10)
    uint c1;            // LN_C1: the 1x line's first major-axis coordinate (low 16 bits) and its steps (upper 16 bits)
};

// floor(a / b) for b > 0 with unsigned divisions only
int fdiv(int a, int b) { return a >= 0 ? a / b : -((-a + b - 1) / b); }

// the point of line i on a quad edge (the left edge A -> D or the right edge B -> C), with the Gouraud value there
void quad_edge(int x0, int y0, int x1, int y1, uint ga, uint gb, int i, int n, out int ox, out int oy, out uint g)
{
    int k, L;
    edge_point(x0, y0, x1, y1, i, n, ox, oy, k, L);
    g = gramp(ga, gb, k, L);
}

Line line_setup(Cmd c, int i)
{
    Line L;
    L.v = 0; L.tc = 0; L.ext = 0; L.c1 = 0;
    bool hires = (c.flags & F_HIRES) != 0;
    if (c.kind == K_QUAD) {
        int n = c.n;
        // F_EDGEFAT: lines n + 1 and up are copies of line 0 (the first S / 2) and of line n (the next S / 2), moved outward
        // (away from the other edge) along the minor axis: the edge line stands at the centre of its block of 1x dots (S - 1) / 2
        // dots from the block's start, so S - 1 - (S - 1) / 2 dots lie beyond it one way and (S - 1) / 2 the other
        int ib = i, off = 0;
        if ((c.flags & F_EDGEFAT) != 0 && i > n) {
            int S1 = (int)p_scale - 1, cc = (int)p_scale / 2, e = i - n - 1, side = e / cc, t = e - side * cc, a = S1 / 2;
            ib = side == 0 ? 0 : n;
            int ob = side == 0 ? n : 0, tx0, ty0, tx1, ty1, ox0, oy0, ox1, oy1;
            uint gq;
            quad_edge(c.xa, c.ya, c.xd, c.yd, c.g0, c.g3, ib, n, tx0, ty0, gq);
            quad_edge(c.xb, c.yb, c.xc, c.yc, c.g1, c.g2, ib, n, tx1, ty1, gq);
            quad_edge(c.xa, c.ya, c.xd, c.yd, c.g0, c.g3, ob, n, ox0, oy0, gq);
            quad_edge(c.xb, c.yb, c.xc, c.yc, c.g1, c.g2, ob, n, ox1, oy1, gq);
            bool xm = abs(tx1 - tx0) >= abs(ty1 - ty0);
            int d = xm ? (oy0 + oy1) - (ty0 + ty1) : (ox0 + ox1) - (tx0 + tx1);    // toward the other edge
            if (d > 0) off = -min(t + 1, a);          // the other edge lies on the positive side: outward is negative
            else if (d < 0) off = min(t + 1, S1 - a);
        }
        quad_edge(c.xa, c.ya, c.xd, c.yd, c.g0, c.g3, ib, n, L.x0, L.y0, L.g0);
        quad_edge(c.xb, c.yb, c.xc, c.yc, c.g1, c.g2, ib, n, L.x1, L.y1, L.g1);
        if (off != 0 && (c.flags & F_SNAP) == 0) {
            if (abs(L.x1 - L.x0) >= abs(L.y1 - L.y0)) { L.y0 += off; L.y1 += off; }
            else { L.x0 += off; L.x1 += off; }
        }
        if ((c.flags & F_SNAP) != 0) {
            // the 1x quad's lines: Nx line S * i1 + r runs between the points r / S of the way from the 1x line i1's end points to line
            // i1 + 1's (each at its 1x dot's centre, S * x + (S - 1) / 2), so the finer lines pass through the 1x dots the 1x lines
            // pass through instead of the ideal edge, which the 1x end points round by up to half a dot
            int S = (int)p_scale, a = (S - 1) / 2;
            int xa1 = fdiv(c.xa, S), ya1 = fdiv(c.ya, S), xb1 = fdiv(c.xb, S), yb1 = fdiv(c.yb, S);
            int xc1 = fdiv(c.xc, S), yc1 = fdiv(c.yc, S), xd1 = fdiv(c.xd, S), yd1 = fdiv(c.yd, S);
            int n1 = max(max(abs(xd1 - xa1), abs(yd1 - ya1)), max(abs(xc1 - xb1), abs(yc1 - yb1)));
            int j1 = min(ib / S, n1), r = ib - j1 * S, j2 = min(j1 + 1, n1);
            int p0x, p0y, p1x, p1y, q0x, q0y, q1x, q1y;
            uint gq;
            quad_edge(xa1, ya1, xd1, yd1, 0, 0, j1, n1, p0x, p0y, gq);
            quad_edge(xa1, ya1, xd1, yd1, 0, 0, j2, n1, p1x, p1y, gq);
            quad_edge(xb1, yb1, xc1, yc1, 0, 0, j1, n1, q0x, q0y, gq);
            quad_edge(xb1, yb1, xc1, yc1, 0, 0, j2, n1, q1x, q1y, gq);
            L.x0 = S * p0x + a + (p1x - p0x) * r; L.y0 = S * p0y + a + (p1y - p0y) * r;
            L.x1 = S * q0x + a + (q1x - q0x) * r; L.y1 = S * q0y + a + (q1y - q0y) * r;
            if (off != 0) {
                if (abs(L.x1 - L.x0) >= abs(L.y1 - L.y0)) { L.y0 += off; L.y1 += off; }
                else { L.x0 += off; L.x1 += off; }
            }
        }
        int ii = (c.ctrl & 0x20) != 0 ? n - ib : ib;    // a vertically flipped texture steps from the far end
        if ((c.flags & F_TEXTURED) != 0) {
            L.v = tex_step(ii, n, c.texh, hires);
            L.tc = (float)(2 * ii + 1) * (float)c.texh / (float)(2 * n + 2) - 0.5f;
        }
        int ext0 = 0, ext1 = 0;
        if ((c.flags & F_SIDEFAT) != 0) {
            // the line also runs out to the ends of the 1x blocks its end points lie in: a quad's vertex sits (S - 1) / 2 dots into
            // its block, so the line (whose direction along its major axis is sm) is extended by that at the start, by the rest of
            // the block at the end (the other way round when it runs toward smaller coordinates)
            int S1 = (int)p_scale - 1, a = S1 / 2;
            bool xm = abs(L.x1 - L.x0) >= abs(L.y1 - L.y0);
            bool neg = xm ? L.x1 < L.x0 : L.y1 < L.y0;
            ext0 = neg ? S1 - a : a; ext1 = neg ? a : S1 - a;
        }
        L.ext = (uint)ext0 | ((uint)ext1 << 4);
        if ((c.flags & F_TEX1X) != 0 && !((c.flags & F_FILTER) != 0 && ((c.pmod >> 3) & 7) == 5) && (c.flags & (F_OUTLINE | F_EDGES)) == 0) {
            // the 1x picture: this line's 1x line and the 1x line it lies in. A texture the 1x quad shrinks (more texels than dots
            // across) takes the texel row and column of the 1x dot (what 1x shows, only finer), not every texel
            int S = (int)p_scale, a = (S - 1) / 2;
            int xa1 = fdiv(c.xa, S), ya1 = fdiv(c.ya, S), xb1 = fdiv(c.xb, S), yb1 = fdiv(c.yb, S);
            int xc1 = fdiv(c.xc, S), yc1 = fdiv(c.yc, S), xd1 = fdiv(c.xd, S), yd1 = fdiv(c.yd, S);
            int n1 = max(max(abs(xd1 - xa1), abs(yd1 - ya1)), max(abs(xc1 - xb1), abs(yc1 - yb1)));
            bool rect = (c.flags & F_RECT) != 0;
            int i1 = clamp(rect ? ib / S : (ib + a) / S, 0, n1);
            int ii1 = (c.ctrl & 0x20) != 0 ? n1 - i1 : i1;
            if (c.texh > n1 + 1 || (c.flags & F_TEX1XALL) != 0) {
                L.v = vdp1_step(ii1, n1, c.texh);
                // inside the texel: the line's place in its 1x line's block (an HD image's sample stays in the texel the 1x dot takes)
                float fr = (float)((rect ? ib : ib + a) - i1 * S) + 0.5f;
                fr /= (float)S;
                L.tc = (float)L.v - 0.5f + ((c.ctrl & 0x20) != 0 ? 1.0f - fr : fr);
            }
            int lx0, ly0, lx1, ly1, dx, dy;
            uint gq;
            quad_edge(xa1, ya1, xd1, yd1, 0, 0, i1, n1, lx0, ly0, gq);
            quad_edge(xb1, yb1, xc1, yc1, 0, 0, i1, n1, lx1, ly1, gq);
            dx = lx1 - lx0; dy = ly1 - ly0;
            bool xm1 = abs(dx) >= abs(dy);
            int nl1 = max(abs(dx), abs(dy));
            if (c.texw > nl1 + 1 || (c.flags & F_TEX1XALL) != 0) {
                bool neg1 = xm1 ? dx < 0 : dy < 0;
                L.ext |= (LC_ON | (xm1 ? LC_XMAJ : 0u) | (neg1 ? LC_NEG : 0u)) << 8;
                L.c1 = (uint)((xm1 ? lx0 : ly0) & 0xFFFF) | ((uint)nl1 << 16);
            }
        }
    } else if (c.kind == K_NORMAL) {
        L.x0 = c.xa; L.y0 = c.ya + i; L.x1 = c.xa + c.texw - 1; L.y1 = L.y0;
        L.v = (c.ctrl & 0x20) != 0 ? c.texh - 1 - i : i;
        L.tc = (float)L.v;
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
    int m = (L.ext & 0xFF) != 0 ? 8 : 0;      // extended lines reach up to S - 1 dots past their end points
    L.skip = (L.x0 < -m && L.x1 < -m) || (L.y0 < -m && L.y1 < -m) || (L.x0 > c.sysx1 + m && L.x1 > c.sysx1 + m) ||
             (L.y0 > c.sysy1 + m && L.y1 > c.sysy1 + m);
    return L;
}

#ifdef VDP1_LINES_REG
// the lines set up by vdp1_lines.hlsl: record r's line i is entry line_base[r] + i
StructuredBuffer<uint> lines : register(VDP1_LINES_REG, space0);
StructuredBuffer<uint> line_base : register(VDP1_LINEBASE_REG, space0);
Line load_line(Cmd c, int i)
{
    uint b = (line_base[c.index] + (uint)i) * LN_WORDS;
    Line L;
    L.x0 = (int)lines[b + LN_X0]; L.y0 = (int)lines[b + LN_Y0]; L.x1 = (int)lines[b + LN_X1]; L.y1 = (int)lines[b + LN_Y1];
    uint v = lines[b + LN_V], g = lines[b + LN_G];
    L.v = (int)(v & 0x7FFFFFFF); L.skip = (v >> 31) != 0;
    L.g0 = g & 0xFFFF; L.g1 = g >> 16;
    L.tc = asfloat(lines[b + LN_TC]);
    L.ext = lines[b + LN_EXT]; L.c1 = lines[b + LN_C1];
    return L;
}
#endif

// A scan line's walk in major/minor terms: dot j sits at major m0 + sm * j, minor n0 + sn * k(j) with
// k(j) = floor((2 * amin * j + amaj - late) / (2 * amaj)) (late: line_late); r(j), the remainder of that division,
// says whether the step into dot j moved the minor axis too (r(j) < 2 * amin).
struct Walk {
    int m0, n0, sm, sn, amaj, amin, n, late;   // n: the last dot's index (the line's steps plus its extension)
    bool xmaj;
    int sx, sy;
    int e0, nl;         // dots before the line's first (F_SIDEFAT), the line's own steps
    uint cf;            // LC_* (the 1x column mapping)
    int cm0, cn;        // the 1x line: its first dot's major-axis coordinate and steps
};

Walk make_walk(Line L, bool quad_line)
{
    Walk w;
    int dx = L.x1 - L.x0, dy = L.y1 - L.y0;
    int adx = abs(dx), ady = abs(dy);
    w.sx = dx < 0 ? -1 : 1; w.sy = dy < 0 ? -1 : 1;
    w.xmaj = adx >= ady;
    w.n = max(adx, ady);
    if (w.xmaj) { w.m0 = L.x0; w.n0 = L.y0; w.sm = w.sx; w.sn = w.sy; w.amaj = adx; w.amin = ady; }
    else { w.m0 = L.y0; w.n0 = L.x0; w.sm = w.sy; w.sn = w.sx; w.amaj = ady; w.amin = adx; }
    w.late = line_late(quad_line, w.xmaj, w.sx, w.sy);
    w.nl = w.n;
    w.e0 = (int)(L.ext & 15);
    w.n += w.e0 + (int)((L.ext >> 4) & 15);
    w.cf = (L.ext >> 8) & 7;
    w.cm0 = ((int)(L.c1 << 16)) >> 16;
    w.cn = (int)(L.c1 >> 16);
    return w;
}

// dot J's position, and whether the step into it was diagonal (a gap dot before it). Dot J is the line's dot J - e0 (the dots
// before the line's first, F_SIDEFAT, continue the same line: k(j + amaj) = k(j) + amin)
int2 walk_dot(Walk w, int J, out bool diag)
{
    diag = false;
    int k = 0, j = J - w.e0;
    if (w.amaj > 0) {
        uint q, r;
        int t = 0, jj = j;
        if (j < 0) { t = (-j + w.amaj - 1) / w.amaj; jj = j + t * w.amaj; }
        divmod_wide(2u * (uint)w.amin, (uint)jj, (uint)(w.amaj - w.late), 2u * (uint)w.amaj, q, r);
        k = (int)q - t * w.amin;
        diag = J > 0 && r < 2u * (uint)w.amin;
    }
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
    jlo = max(jlo, -w.e0); jhi = min(jhi, w.n - w.e0);      // in j (the line's own index); J = j + e0 at the end
    if (w.amin == 0 || w.amaj == 0) {
        if (K0 > 0 || K1 < 0) { jlo = 1; jhi = -1; return; }
        jlo += w.e0; jhi += w.e0;
        return;
    }
    // k(j) >= K  <=>  j >= ((2K - 1) * amaj + late) / (2 * amin); float bounds, widened by two (positions are exact)
    float jf = ((2.0f * (float)K0 - 1.0f) * (float)w.amaj + (float)w.late) / (2.0f * (float)w.amin);
    jlo = max(jlo, (int)clamp(floor(jf) - 2.0f, -1.0e9f, 1.0e9f));
    float jf1 = ((2.0f * (float)(K1 + 1) - 1.0f) * (float)w.amaj + (float)w.late) / (2.0f * (float)w.amin);
    jhi = min(jhi, (int)clamp(ceil(jf1) + 2.0f, -1.0e9f, 1.0e9f));
    jlo += w.e0; jhi += w.e0;
}

// The stored texel column dot j reads: texel columns step along the line; a horizontally flipped texture steps from
// the line's far end; high-speed shrink on a shrinking line takes the even (EOS: odd) texels as a half-width texture
int dot_column(Cmd c, Walk w, int j)
{
    if (c.kind == K_NORMAL) return (c.ctrl & 0x10) != 0 ? c.texw - 1 - j : j;
    bool hires = (c.flags & F_HIRES) != 0;
    if ((w.cf & LC_ON) != 0) {
        // above 1x, a texture the 1x line shrinks: the column of the 1x dot this dot lies in (F_TEX1X)
        bool dg;
        int2 p = walk_dot(w, j, dg);
        int d = fdiv((w.cf & LC_XMAJ) != 0 ? p.x : p.y, (int)p_scale) - w.cm0;
        int c1 = clamp((w.cf & LC_NEG) != 0 ? -d : d, 0, w.cn);
        int ii1 = (c.ctrl & 0x10) != 0 ? w.cn - c1 : c1;
        if (hss_line(c.pmod, w.cn, c.texw)) return 2 * vdp1_step(ii1, w.cn, c.texw / 2) + (int)p_eos;
        return vdp1_step(ii1, w.cn, c.texw);
    }
    int ii = (c.ctrl & 0x10) != 0 ? w.n - j : j;
    if (hss_line(c.pmod, w.n, c.texw)) return 2 * tex_step(ii, w.n, c.texw / 2, hires) + (int)p_eos;
    return tex_step(ii, w.n, c.texw, hires);
}

// The colour dot j of line L draws: false when its texel is not drawn
bool dot_colour(Cmd c, Line L, Walk w, int j, out uint col, out uint g)
{
    g = (c.kind == K_NORMAL) ? 0u : gramp(L.g0, L.g1, j, w.n);
    col = c.colr;
    if ((c.flags & F_TEXTURED) == 0) return true;
    bool end;
    int cu = dot_column(c, w, j);
    bool ok = texel_raw(c, cu, L.v, col, end);
    if ((c.flags & (F_OUTLINE | F_EDGES)) != 0 && c.kind != K_NORMAL && !end) {
        int ii = (c.ctrl & 0x10) != 0 ? w.n - j : j;
        float s = (float)(2 * ii + 1) * (float)c.texw / (float)(2 * w.n + 2) - 0.5f;
        return texel_outline(c, s, L.tc, (c.flags & F_EDGES) != 0, col);
    }
    if (ok && (c.flags & F_FILTER) != 0 && ((c.pmod >> 3) & 7) == 5 && c.kind != K_NORMAL) {
        int ii = (c.ctrl & 0x10) != 0 ? w.n - j : j;
        float s = (float)(2 * ii + 1) * (float)c.texw / (float)(2 * w.n + 2) - 0.5f;
        col = texel_filtered(c, s, L.tc, col);
    }
    return ok;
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
