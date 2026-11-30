// The VDP1 drawing rules as measured by the CPU reference (runtime/video/ref/README.md, "VDP1 rules as measured";
// runtime/video/ref/vdp1_ref.cpp: vdp1_step, vdp1_ramp, edge_point, line, plot). Every rule the GPU path takes from
// the reference lives in this file, so a changed rule is changed here (and, for list walking, clipping and
// coordinates, in vdp1_setup.cpp).
//
// At 1x the rules are the hardware's; above 1x (F_HIRES) the same walking runs on the scaled quad, and texel columns
// and rows step by dot centres so a texture keeps whole texels (a 1:1 sprite becomes S x S blocks).
#ifndef VDP1_RULES_HLSLI
#define VDP1_RULES_HLSLI

// floor((a * b + c) / d) and its remainder for unsigned a, b, c, d (d > 0), without 64-bit types (above 1x the
// products can pass 32 bits)
void divmod_wide(uint a, uint b, uint c, uint d, out uint q, out uint r)
{
    if ((a < 0x8000 && b < 0x10000) || (b < 0x8000 && a < 0x10000)) {
        uint m = a * b + c;     // < 2^31 + c
        q = m / d; r = m - q * d;
        return;
    }
    uint al = a & 0xFFFF, ah = a >> 16, bl = b & 0xFFFF, bh = b >> 16;
    uint ll = al * bl, lh = al * bh, hl = ah * bl, hh = ah * bh;
    uint mid = (ll >> 16) + (lh & 0xFFFF) + (hl & 0xFFFF);
    uint lo = (ll & 0xFFFF) | (mid << 16);
    uint hi = hh + (lh >> 16) + (hl >> 16) + (mid >> 16);
    uint lo2 = lo + c;
    if (lo2 < lo) hi++;
    lo = lo2;
    uint rem = hi % d, quo = 0;      // the quotient fits 32 bits in every use, so hi < d
    for (int bit = 31; bit >= 0; bit--) {
        uint top = rem >> 31;
        rem = (rem << 1) | ((lo >> bit) & 1);
        quo <<= 1;
        if (top != 0 || rem >= d) { rem -= d; quo |= 1; }
    }
    q = quo; r = rem;
}

// The stepping rule (texel columns, texel rows, Gouraud channels): point i of n + 1 takes one of size values:
//   shrinking (size > n + 1): floor((i + 1/2) * size / (n + 1)), the value under the point's centre;
//   otherwise:                nearest of i * (size - 1) / n, halves down;
//   one point (n = 0):        size / 2.
// (Unsigned divisions only: signed division of negative values came out differently on one Vulkan driver.)
int vdp1_step(int i, int n, int size)
{
    if (n <= 0) return size / 2;
    if (size > n + 1) return (int)(((uint)(2 * i + 1) * (uint)size) / (uint)(2 * n + 2));
    return (int)(((uint)(2 * i) * (uint)(size - 1) + (uint)(n - 1)) / (uint)(2 * n));
}

// a value going from a to b over points 0..n: the rule runs upward from the smaller end value
int vdp1_ramp(int a, int b, int i, int n)
{
    return a <= b ? a + vdp1_step(i, n, b - a + 1) : b + vdp1_step(n - i, n, a - b + 1);
}

// the three 5-bit Gouraud channels of two table values
uint gramp(uint a, uint b, int i, int n)
{
    uint o = 0;
    for (int sh = 0; sh < 15; sh += 5) o |= (uint)vdp1_ramp((int)((a >> sh) & 31), (int)((b >> sh) & 31), i, n) << sh;
    return o;
}

// texel column or row stepping: the rule at 1x; above 1x the dot centre's texel, (i + 1/2) * size / (n + 1)
int tex_step(int i, int n, int size, bool hires)
{
    if (hires) return (int)(((uint)(2 * i + 1) * (uint)size) / (uint)(2 * n + 2));
    return vdp1_step(i, n, size);
}

// Point i (0..n) of a quad edge (x0, y0) -> (x1, y1): the edge is a Bresenham line over its own length
// L = max(|dx|, |dy|); line i takes its point k = nearest of i * L / n, whose minor-axis offset is nearest of
// k * minor / L; both halves go toward the edge's end with the smaller major-axis coordinate.
void edge_point(int x0, int y0, int x1, int y1, int i, int n, out int ox, out int oy, out int k, out int L)
{
    int dx = x1 - x0, dy = y1 - y0, adx = abs(dx), ady = abs(dy);
    L = max(adx, ady);
    k = 0;
    ox = x0; oy = y0;
    if (L == 0 || n == 0) return;
    bool xmaj = adx >= ady;
    bool to_end = xmaj ? dx < 0 : dy < 0;
    uint q, r;
    divmod_wide(2u * (uint)i, (uint)L, (uint)(to_end ? n : n - 1), 2u * (uint)n, q, r);
    k = (int)q;
    int m = xmaj ? ady : adx;
    divmod_wide(2u * (uint)k, (uint)m, (uint)(to_end ? L : L - 1), 2u * (uint)L, q, r);
    int mo = (int)q;
    if (xmaj) { ox = x0 + (dx < 0 ? -k : k); oy = y0 + (dy < 0 ? -mo : mo); }
    else { oy = y0 + (dy < 0 ? -k : k); ox = x0 + (dx < 0 ? -mo : mo); }
}

// Scan lines: a Bresenham walk over n = max(|dx|, |dy|) from the first point; where the minor offset is exactly half
// way, quad lines step late (halves toward the start), line commands toward their end with the smaller major-axis
// coordinate: late = 1 when the line is a quad's or its major axis runs upward
int line_late(bool quad_line, bool xmaj, int sx, int sy) { return (quad_line || (xmaj ? sx > 0 : sy > 0)) ? 1 : 0; }

// The gap-filling dot of a diagonal step from (x, y) to (x + sx, y + sy): at (x + sx, y) when the steps have the same
// sign, else at (x, y + sy); it takes the texel and Gouraud value of the dot after the step (drawn when that dot is).
// From the dot after the step at (x', y'): (x', y' - sy) or (x' - sx, y').
int2 gap_before(int x, int y, int sx, int sy) { return sx == sy ? int2(x, y - sy) : int2(x - sx, y); }

// High-speed shrink: on a line with fewer dots than texels, the even texels (odd with FBCR EOS) as a half-width texture
bool hss_line(uint pmod, int n, int w) { return (pmod & 0x1000) != 0 && n + 1 < w; }

// Gouraud applied to an RGB dot: each channel moved by (value - 16), clamped
uint gouraud_apply(uint c, uint g)
{
    int r = (int)(c & 31) + (int)(g & 31) - 16;
    int gg = (int)((c >> 5) & 31) + (int)((g >> 5) & 31) - 16;
    int b = (int)((c >> 10) & 31) + (int)((g >> 10) & 31) - 16;
    r = clamp(r, 0, 31); gg = clamp(gg, 0, 31); b = clamp(b, 0, 31);
    return 0x8000u | ((uint)b << 10) | ((uint)gg << 5) | (uint)r;
}

// Colour calculation: the value a dot leaves in the framebuffer over d
uint shade_src(uint pmod, uint c, uint g)           // the source after Gouraud (modes 4-7)
{
    uint cc = pmod & 7;
    if (cc >= 4 && (c & 0x8000) != 0) c = gouraud_apply(c, g);
    return c;
}
uint apply_dot(uint pmod, uint d, uint c)           // c: shade_src's result
{
    if ((pmod & 0x8000) != 0) return d | 0x8000;                                              // MSB on
    uint cc = pmod & 7;
    if (cc == 1) return (d & 0x8000) != 0 ? (((d & 0x7BDE) >> 1) | 0x8000) : d;              // shadow
    if (cc == 2 || cc == 6) return (c & 0x8000) != 0 ? (((c & 0x7BDE) >> 1) | 0x8000) : c;   // half luminance
    if (cc == 3 || cc == 7) {                                                                 // half transparency:
        if ((d & 0x8000) == 0 || (c & 0x8000) == 0) return c;                                // (below + new) / 2
        return 0x8000u | ((((d & 0x7C00) + (c & 0x7C00)) >> 1) & 0x7C00) | ((((d & 0x3E0) + (c & 0x3E0)) >> 1) & 0x3E0) |
               (((d & 31) + (c & 31)) >> 1);
    }
    return c;
}

// ---- the 24-bit colour plane (SG4c; gpu_shared.h PL_*) ----
// A plane value: 0 (the dot shows its 16-bit word's colour) or PLANE_FLAG | 0x00BBGGRR. The word's colour in the same form
// (VDP2's expansion of a 5-bit channel: shifted up by 3)
uint word_rgb(uint c) { return ((c & 31) << 3) | (((c >> 5) & 31) << 11) | (((c >> 10) & 31) << 19); }
uint rgb_half(uint a) { return (a >> 1) & 0x7F7F7F; }
uint rgb_avg(uint a, uint b) { return ((a & 0xFEFEFE) >> 1) + ((b & 0xFEFEFE) >> 1); }

// What a dot's plane value becomes when a source dot (word c, plane c24, as apply_dot takes it) is drawn over the dot below
// (word d, plane d24). The 16-bit word follows apply_dot as always; here the colour in 8 bits:
//   replace, Gouraud, half luminance:  the source's plane (half luminance halves it where the word is RGB, as the word is halved);
//   shadow, MSB on:                    the dot below's plane (shadow halves it where the word below is RGB);
//   half transparency:                 where both words are RGB the two colours averaged in 8 bits when either side has a plane
//                                      colour (the other side as its word's colour expanded); no blend (the source as it is) else.
// A dot with neither side in the plane stays out of it (the 16-bit result alone, as without the plane).
uint plane_dot(uint pmod, uint d, uint d24, uint c, uint c24)
{
    if ((pmod & 0x8000) != 0) return d24;
    uint cc = pmod & 7;
    if (cc == 1) return d24 != 0 && (d & 0x8000) != 0 ? (PLANE_FLAG | rgb_half(d24 & 0xFFFFFF)) : d24;
    if (cc == 2 || cc == 6) return c24 != 0 && (c & 0x8000) != 0 ? (PLANE_FLAG | rgb_half(c24 & 0xFFFFFF)) : c24;
    if (cc == 3 || cc == 7) {
        if ((d & 0x8000) == 0 || (c & 0x8000) == 0 || (d24 == 0 && c24 == 0)) return c24;
        uint a = d24 != 0 ? (d24 & 0xFFFFFF) : word_rgb(d), b = c24 != 0 ? (c24 & 0xFFFFFF) : word_rgb(c);
        return PLANE_FLAG | rgb_avg(a, b);
    }
    return c24;
}

// How a command's dots combine when several land on one dot: M_REPLACE (the last write wins: replace, half
// luminance, Gouraud), M_MSB (sets bit 15), M_SHADOW (each write halves), M_HALF (half transparency: order matters)
#define M_REPLACE 0
#define M_MSB 1
#define M_SHADOW 2
#define M_HALF 3
uint cmd_mode(uint pmod)
{
    if ((pmod & 0x8000) != 0) return M_MSB;
    uint cc = pmod & 7;
    if (cc == 1) return M_SHADOW;
    if (cc == 3 || cc == 7) return M_HALF;
    return M_REPLACE;
}

// Mesh: dots with (x ^ y) odd are not drawn (above 1x: of the 1x dot)
// End codes: on a line, the second distinct end-code texel read ends it; the dot that reads it is not drawn (nor the
// gap dot before it). Normal sprites count every end code of a row (their columns are all distinct: the same rule).

#endif
