// The VDP1 drawing rules as measured by the CPU reference (runtime/video/ref/vdp1_ref.cpp with its default options;
// Work/sf3pc/vdp_ref_report.md). Every rule the GPU path takes from the reference lives in this file, so a tightened
// rule is changed here only (with vdp1_setup.cpp's command decoding for clipping and coordinates).
//
// At 1x the rules are the hardware's; above 1x (F_HIRES) the same walking runs on the scaled quad, and the texel
// stepping samples at dot centres so a texture keeps whole texels (a 1:1 sprite becomes S x S blocks).
#ifndef VDP1_RULES_HLSLI
#define VDP1_RULES_HLSLI

// floor(a / b) for b > 0, with unsigned divisions only (signed division and remainder of negative values came out
// differently on one Vulkan driver than on D3D12; measured on the gate)
int idiv_floor(int a, int b)
{
    if (a >= 0) return (int)((uint)a / (uint)b);
    return -(int)(((uint)(-a) + (uint)b - 1) / (uint)b);
}

// Edge points: both edges are walked in the longer edge's step count n; point i of the edge a -> b is the nearest of
// a + (b - a) * i / n, halves away from zero. |b - a| <= n and i <= n, so the magnitude fits 32 unsigned bits even at 8x.
int edge_at(int a, int b, int i, int n)
{
    if (n <= 0) return a;
    int d = b - a;
    uint m = (uint)abs(d) * (uint)i + (uint)(n / 2);
    int q = (int)(m / (uint)n);
    return d >= 0 ? a + q : a - q;
}

// Texel column of dot ii of n + 1 along a line over size texels: nearest of ii * (size - 1) / n, halves down (1x);
// above 1x the dot centre's texel, (ii + 1/2) * size / (n + 1).
int tex_col(int ii, int n, int size, bool hires)
{
    if (hires) return (int)(((uint)(2 * ii + 1) * (uint)size) / (uint)(2 * n + 2));
    if (n <= 0) return 0;
    return (2 * ii * (size - 1) + n - 1) / (2 * n);
}

// Texel row of line i of n + 1: nearest of i * (size - 1) / n, halves up (1x); above 1x the line centre's row.
int tex_row(int i, int n, int size, bool hires)
{
    if (hires) return (int)(((uint)(2 * i + 1) * (uint)size) / (uint)(2 * n + 2));
    if (n <= 0) return 0;
    return (2 * i * (size - 1) + n) / (2 * n);
}

// High-speed shrink: on a line with fewer dots than texels, the even texels (odd with FBCR EOS) as a half-width texture
bool hss_line(uint pmod, int n, int w) { return (pmod & 0x1000) != 0 && n + 1 < w; }

// Gouraud: each 5-bit channel interpolated to the nearest value, at each edge step and then at each dot
uint glerp(uint a, uint b, int i, int n)
{
    if (n <= 0) return a;
    uint o = 0;
    for (int sh = 0; sh < 15; sh += 5) {
        int ca = (int)((a >> sh) & 31), cb = (int)((b >> sh) & 31);
        int v = ca + idiv_floor(2 * (cb - ca) * i + n, 2 * n);
        o |= (uint)v << sh;
    }
    return o;
}

// Gouraud applied to an RGB dot: each channel moved by (value - 16), clamped
uint gouraud_apply(uint c, uint g)
{
    int r = (int)(c & 31) + (int)(g & 31) - 16;
    int gg = (int)((c >> 5) & 31) + (int)((g >> 5) & 31) - 16;
    int b = (int)((c >> 10) & 31) + (int)((g >> 10) & 31) - 16;
    r = clamp(r, 0, 31); gg = clamp(gg, 0, 31); b = clamp(b, 0, 31);
    return 0x8000u | ((uint)b << 10) | ((uint)gg << 5) | (uint)r;
}

// Colour calculation: the value a dot leaves in the framebuffer over d (MSB-on handled by the caller)
uint shade_src(uint pmod, uint c, uint g)           // the source after Gouraud (modes 4-7)
{
    uint cc = pmod & 7;
    if (cc >= 4 && (c & 0x8000) != 0) c = gouraud_apply(c, g);
    return c;
}
uint apply_dot(uint pmod, uint d, uint c)           // c: shade_src's result
{
    if ((pmod & 0x8000) != 0) return d | 0x8000;
    uint cc = pmod & 7;
    if (cc == 1) return (d & 0x8000) != 0 ? (((d & 0x7BDE) >> 1) | 0x8000) : d;              // shadow
    if (cc == 2 || cc == 6) return (c & 0x8000) != 0 ? (((c & 0x7BDE) >> 1) | 0x8000) : c;   // half luminance
    if (cc == 3 || cc == 7)                                                                   // half transparency
        return ((d & 0x8000) != 0 && (c & 0x8000) != 0) ? ((((d & 0x7BDE) + (c & 0x7BDE)) >> 1) | 0x8000) : c;
    return c;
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

// The gap-filling dot of a diagonal step from (x, y): at (x + sx, y) when the x and y steps have the same sign, else at
// (x, y + sy), whichever axis is the major one (sgn(0) = +1)
int2 gap_dot(int x, int y, int sx, int sy) { return sx == sy ? int2(x + sx, y) : int2(x, y + sy); }

// End codes: on a line, the second distinct end-code texel (a change of texel column) ends it; the dot that meets it is
// not drawn. Normal sprites count every end code of a row (their columns are all distinct, so the same rule).

#endif
