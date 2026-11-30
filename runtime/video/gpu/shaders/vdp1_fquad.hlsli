// VDP1 float polygons (K_FQUAD, SG4b, docs/SGL_PATH.md section 9.8): a quad A-B-C-D with float vertices at the internal resolution,
// drawn per dot by the coverage of the true quad, not by VDP1's edge lines. Included by vdp1_raster.hlsl after its tile memory.
//
// The dot rules are the exact path's (vdp1_rules.hlsli): the texel (texel_raw: colour modes, SPD, ECD), Gouraud applied to RGB
// dots, the colour calculation modes (apply_dot: shadow, half luminance, half transparency, MSB-on), clipping and mesh
// (plot_ok), in list order (a float polygon's dots are all different, so each dot is touched by one thread).
//
// Coverage: a dot (its centre, integer index space) is drawn when it lies in the triangle A-B-C or A-C-D (the quad as the pair VDP1
// walks through its diagonal; a triangle sent as A-B-C-C is the first one alone). Edges are evaluated in a canonical direction, so a
// shared edge gives the same value to both neighbours with opposite sign: no gaps, no double hits; a dot exactly on an edge belongs
// to the polygon the edge's direction rule names (top-left).
//
// Mapping: VDP1 draws lines between the edge A-D and the edge B-C, texel columns stepping along each line: the texture's (s, t)
// is the quad's bilinear parameter (s from the A-D side to the B-C side, t from A-B to D-C). Here the dot's (s, t) comes from the
// inverse of the bilinear map (a quadratic in s), which is what the line walk approximates, and the texel is floor(s * w),
// floor(t * h) (the flip bits mirror them). Gouraud is the same bilinear blend of the four corner values, rounded to 5 bits.
// The perspective-correct mapping (1 / w per vertex) is a later switch over this: only the (s, t) of a dot changes.
#ifndef VDP1_FQUAD_HLSLI
#define VDP1_FQUAD_HLSLI

float fq_cross(float2 a, float2 b) { return a.x * b.y - a.y * b.x; }

// is p in the triangle a-b-c (either winding)? Edge values are made in the edge's canonical direction (the lower end first)
bool fq_edge(float2 a, float2 b, float2 p, float sg)
{
    bool sw = a.y > b.y || (a.y == b.y && a.x > b.x);
    float2 u = sw ? b : a, v = sw ? a : b;
    float e = (v.x - u.x) * (p.y - u.y) - (v.y - u.y) * (p.x - u.x);
    if (sw) e = -e;
    e *= sg;
    if (e != 0) return e > 0;
    float2 d = (b - a) * sg;            // on the edge: the oriented direction decides
    return d.y > 0 || (d.y == 0 && d.x > 0);
}

bool fq_tri(float2 a, float2 b, float2 c, float2 p)
{
    float ar = (b.x - a.x) * (c.y - a.y) - (b.y - a.y) * (c.x - a.x);
    if (ar == 0) return false;
    float sg = ar > 0 ? 1.0f : -1.0f;
    return fq_edge(a, b, p, sg) && fq_edge(b, c, p, sg) && fq_edge(c, a, p, sg);
}

// t for a root s of the map p = A + e s + (f + g s) t; pen: how far (s, t) is outside the unit square (a root outside is wrong)
void fq_root(float2 e, float2 f, float2 g, float2 h, float s, out float t, out float pen)
{
    float2 d = f + g * s;
    float dd = dot(d, d);
    if (dd < 1.0e-12f) { t = 0.5f; pen = 1.0e3f; return; }
    t = dot(h - e * s, d) / dd;
    pen = max(max(-s, s - 1.0f), 0.0f) + max(max(-t, t - 1.0f), 0.0f);
}

// (s, t) of dot p in the quad A, B, C, D: false when the map is degenerate
bool fq_uv(float2 A, float2 B, float2 C, float2 D, float2 p, out float s, out float t)
{
    float2 e = B - A, f = D - A, g = A - B + C - D, h = p - A;
    float a = fq_cross(e, g), b = fq_cross(e, f) - fq_cross(h, g), cc = -fq_cross(h, f);   // a s^2 + b s + cc = 0
    s = 0; t = 0;
    float s1, s2;
    if (abs(a) <= 1.0e-5f * abs(b)) {
        if (b == 0) return false;
        s1 = s2 = -cc / b;
    } else {
        float disc = max(b * b - 4.0f * a * cc, 0.0f);
        float q = -0.5f * (b + (b >= 0 ? 1.0f : -1.0f) * sqrt(disc));
        s1 = q / a;
        s2 = q != 0 ? cc / q : s1;
    }
    float t1, p1, t2, p2;
    fq_root(e, f, g, h, s1, t1, p1);
    fq_root(e, f, g, h, s2, t2, p2);
    if (p2 < p1) { s = s2; t = t2; } else { s = s1; t = t1; }
    s = saturate(s); t = saturate(t);
    return true;
}

// the colour of one dot: false when the dot is not drawn by this polygon (outside, a transparent or end-code texel)
bool fq_dot(Cmd c, int2 px, out uint col, out uint g)
{
    col = 0; g = 0;
    float2 A = float2(asfloat(c.xa), asfloat(c.ya)), B = float2(asfloat(c.xb), asfloat(c.yb));
    float2 C = float2(asfloat(c.xc), asfloat(c.yc)), D = float2(asfloat(c.xd), asfloat(c.yd));
    float2 p = float2((float)px.x, (float)px.y);
    if (!(fq_tri(A, B, C, p) || fq_tri(A, C, D, p))) return false;
    float s, t;
    if (!fq_uv(A, B, C, D, p, s, t)) return false;
    // Gouraud: the corner values blended, rounded to 5 bits per channel
    uint gab = c.g0, gcd = c.g1;
    uint ga = gab & 0xFFFF, gb = gab >> 16, gc = gcd & 0xFFFF, gd = gcd >> 16;
    for (int sh = 0; sh < 15; sh += 5) {
        float va = (float)((ga >> sh) & 31), vb = (float)((gb >> sh) & 31), vc = (float)((gc >> sh) & 31), vd = (float)((gd >> sh) & 31);
        float v = lerp(lerp(va, vb, s), lerp(vd, vc, s), t);
        g |= (uint)clamp(floor(v + 0.5f), 0.0f, 31.0f) << sh;
    }
    col = c.colr;
    if ((c.flags & F_TEXTURED) == 0) return true;
    float sf = (c.ctrl & 0x10) != 0 ? 1.0f - s : s, tf = (c.ctrl & 0x20) != 0 ? 1.0f - t : t;
    int u = clamp((int)floor(sf * (float)c.texw), 0, c.texw - 1), v = clamp((int)floor(tf * (float)c.texh), 0, c.texh - 1);
    // high-speed shrink: on a line with fewer dots than texels, the even (EOS: odd) texels as a half-width texture
    if ((c.pmod & 0x1000) != 0 && c.texw >= 2) {
        float2 pl = lerp(A, D, t), pr = lerp(B, C, t);
        float2 dd = abs(pr - pl);
        int n = (int)(max(dd.x, dd.y) / (float)p_scale + 0.5f);
        if (n + 1 < c.texw) u = 2 * clamp((int)floor(sf * (float)(c.texw / 2)), 0, c.texw / 2 - 1) + (int)p_eos;
    }
    bool end;
    uint tc;
    if (!texel_raw(c, u, v, tc, end)) return false;
    if ((c.flags & F_ENDCODE) != 0) {
        // the second distinct end-code texel on the row, in drawing order, ends the line: this dot and the rest are not drawn
        bool fl = (c.ctrl & 0x10) != 0;
        int ecs = 0, last = fl ? c.texw - 1 : 0, du = fl ? -1 : 1;
        for (int x = last; ; x += du) {
            uint tcol; bool e2;
            texel_raw(c, x, v, tcol, e2);
            if (e2 && ++ecs >= 2) return false;
            if (x == u) break;
        }
    }
    if ((c.flags & F_FILTER) != 0 && ((c.pmod >> 3) & 7) == 5) {
        float fu = sf * (float)c.texw - 0.5f, fv = tf * (float)c.texh - 0.5f;
        tc = texel_filtered(c, fu, fv, tc);
    }
    col = tc;
    return true;
}

// the float polygon applied to the tile, one thread per dot (each dot is touched by one thread: no atomics)
void fquad_cmd(Cmd c, int tx0, int ty0, uint gi)
{
    float2 A = float2(asfloat(c.xa), asfloat(c.ya)), B = float2(asfloat(c.xb), asfloat(c.yb));
    float2 C = float2(asfloat(c.xc), asfloat(c.yc)), D = float2(asfloat(c.xd), asfloat(c.yd));
    float2 lo = min(min(A, B), min(C, D)), hi = max(max(A, B), max(C, D));
    if (hi.x < (float)tx0 || lo.x > (float)(tx0 + TILE - 1) || hi.y < (float)ty0 || lo.y > (float)(ty0 + TILE - 1)) return;
    for (uint d0 = gi; d0 < TP; d0 += TN) {
        int2 px = int2(tx0 + (int)(d0 % TILE), ty0 + (int)(d0 / TILE));
        if (!plot_ok(c, px.x, px.y)) continue;
        uint col, g;
        if (!fq_dot(c, px, col, g)) continue;
        tpix[d0] = apply_dot(c.pmod, tpix[d0], shade_src(c.pmod, col, g));
    }
}

#endif
