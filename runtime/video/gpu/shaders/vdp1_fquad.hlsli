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
// SG4c, three additions over this:
//  - Perspective-correct mapping (F_PERSP, the record's flag: a textured polygon whose corners are coplanar): the dot's (s, t) from
//    its barycentric coordinates in the triangle it lies in (A-B-C or A-C-D, the diagonal of the coverage), weighted by each
//    vertex's 1 / w. Only the (s, t) of a dot changes; the rest of the dot's rules are the same. Gouraud follows the same (s, t).
//  - The 24-bit colour plane (PL_ON, gpu_shared.h): a dot whose colour is RGB can carry its colour at 8 bits a channel in the
//    plane, beside the 16-bit word: Gouraud without the 5-bit rounding (PL_G24), and HD texels.
//  - HD textures (FQ_HD != 0): the colour of a dot is sampled from the HD image over the same (s, t) (the image has `scale` pixels
//    per original dot); the ORIGINAL texel at the same place still decides whether the dot is drawn (transparent, end code) and
//    gives the 16-bit word (the palette code VDP2 reads priority and colour calculation bits from, or the RGB word).
#ifndef VDP1_FQUAD_HLSLI
#define VDP1_FQUAD_HLSLI

ByteAddressBuffer hd_pix : register(t5, space0);       // HD textures: the table (HD_TAB_WORDS a slot), then the pixels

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

// distance from p to the segment a-b
float fq_seg(float2 a, float2 b, float2 p)
{
    float2 d = b - a;
    float l2 = dot(d, d);
    float t = l2 > 0 ? saturate(dot(p - a, d) / l2) : 0.0f;
    return length(p - (a + d * t));
}

// F_SEAM: is p within tol (internal dots) of the quad's outer edges? (a band along each edge segment, not a half-plane: no spikes at sharp corners)
bool fq_near(float2 A, float2 B, float2 C, float2 D, float2 p, float tol)
{
    return min(min(fq_seg(A, B, p), fq_seg(B, C, p)), min(fq_seg(C, D, p), fq_seg(D, A, p))) <= tol;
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

// perspective-correct (s, t) of dot p: its barycentric coordinates in the triangle A-B-C (tri2 false) or A-C-D, each weighted by
// the vertex's 1 / w (corner (s, t): A (0, 0), B (1, 0), C (1, 1), D (0, 1)); false when the triangle or the weights are degenerate
bool fq_persp(float2 A, float2 B, float2 C, float2 D, float4 iw, float2 p, bool tri2, out float s, out float t)
{
    s = 0; t = 0;
    float2 P0 = A, P1 = tri2 ? C : B, P2 = tri2 ? D : C;
    float ar = fq_cross(P1 - P0, P2 - P0);
    if (ar == 0) return false;
    float l0 = fq_cross(P1 - p, P2 - p) / ar, l1 = fq_cross(P2 - p, P0 - p) / ar, l2 = fq_cross(P0 - p, P1 - p) / ar;
    float w0 = iw.x * l0, w1 = (tri2 ? iw.z : iw.y) * l1, w2 = (tri2 ? iw.w : iw.z) * l2;
    float den = w0 + w1 + w2;
    if (!(den > 0)) return false;
    if (tri2) { s = w1 / den; t = (w1 + w2) / den; }
    else { s = (w1 + w2) / den; t = w2 / den; }
    s = saturate(s); t = saturate(t);
    return true;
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

// the HD image's colour (0x00BBGGRR) at the dot's place (sf, tf in 0..1 over the texture, flips applied): nearest, or the opaque
// pixels' bilinear blend with the texture filter
uint fq_hd_at(uint off, uint w, uint h, bool filt, float sf, float tf)
{
    float fu = sf * (float)w, fv = tf * (float)h;
    uint nx = (uint)clamp((int)floor(fu), 0, (int)w - 1), ny = (uint)clamp((int)floor(fv), 0, (int)h - 1);
    uint npx = LDW(hd_pix, off + ny * w + nx);
    uint nearest = npx >> 24 == 0 ? 0xFFFFFFFFu : npx & 0xFFFFFF;       // a clear pixel: 0xFFFFFFFF, the dot keeps the original's colour
    if (!filt) return nearest;
    fu -= 0.5f; fv -= 0.5f;
    float x0 = floor(fu), y0 = floor(fv), ax = fu - x0, ay = fv - y0;
    float acc[3] = {0, 0, 0}, wsum = 0;
    [unroll] for (int k = 0; k < 4; k++) {
        int dx = k & 1, dy = k >> 1;
        uint x = (uint)clamp((int)x0 + dx, 0, (int)w - 1), y = (uint)clamp((int)y0 + dy, 0, (int)h - 1);
        uint px = LDW(hd_pix, off + y * w + x);
        float wt = (dx != 0 ? ax : 1.0f - ax) * (dy != 0 ? ay : 1.0f - ay) * (float)(px >> 24);
        wsum += wt;
        acc[0] += wt * (float)(px & 255); acc[1] += wt * (float)((px >> 8) & 255); acc[2] += wt * (float)((px >> 16) & 255);
    }
    if (wsum <= 0) return nearest;
    uint r = (uint)clamp(acc[0] / wsum + 0.5f, 0.0f, 255.0f), g = (uint)clamp(acc[1] / wsum + 0.5f, 0.0f, 255.0f),
         b = (uint)clamp(acc[2] / wsum + 0.5f, 0.0f, 255.0f);
    return r | (g << 8) | (b << 16);
}

// hdmip: the number of mip levels the slot's image holds (1: none)
uint fq_hd_levels(uint slot) { return max((LDW(hd_pix, (slot - 1) * HD_TAB_WORDS + 3) >> 8) & 255u, 1u); }
// HDT_ALPHA (gpu_renderer.h): the image's alpha is coverage (the smooth fonts)
bool fq_hd_alpha_img(uint slot) { return ((LDW(hd_pix, (slot - 1) * HD_TAB_WORDS + 3) >> 24) & 1u) != 0; }
// an alpha image's colour and coverage at (sf, tf) (0..1 of the texture): bilinear over premultiplied pixels always (the image is
// finer than the dots it is drawn on, so its smooth edges need the mean). -> 0xAABBGGRR, A the coverage
uint fq_hd_alpha(uint slot, float sf, float tf)
{
    uint e = (slot - 1) * HD_TAB_WORDS;
    uint off = LDW(hd_pix, e), w = LDW(hd_pix, e + 1), h = LDW(hd_pix, e + 2);
    float fu = sf * (float)w - 0.5f, fv = tf * (float)h - 0.5f;
    float x0 = floor(fu), y0 = floor(fv), ax = fu - x0, ay = fv - y0;
    float acc[3] = {0, 0, 0}, asum = 0;
    [unroll] for (int k = 0; k < 4; k++) {
        int dx = k & 1, dy = k >> 1;
        uint x = (uint)clamp((int)x0 + dx, 0, (int)w - 1), y = (uint)clamp((int)y0 + dy, 0, (int)h - 1);
        uint px = LDW(hd_pix, off + y * w + x);
        float a = (dx != 0 ? ax : 1.0f - ax) * (dy != 0 ? ay : 1.0f - ay) * (float)(px >> 24) / 255.0f;
        asum += a;
        acc[0] += a * (float)(px & 255); acc[1] += a * (float)((px >> 8) & 255); acc[2] += a * (float)((px >> 16) & 255);
    }
    if (asum <= 0) return 0;
    uint r = (uint)clamp(acc[0] / asum + 0.5f, 0.0f, 255.0f), g = (uint)clamp(acc[1] / asum + 0.5f, 0.0f, 255.0f),
         b = (uint)clamp(acc[2] / asum + 0.5f, 0.0f, 255.0f), A = (uint)clamp(asum * 255.0f + 0.5f, 0.0f, 255.0f);
    return r | (g << 8) | (b << 16) | (A << 24);
}

// The HD image's colour at the dot's place, with mip levels. fp: how many ORIGINAL texels one internal dot spans (the larger of its width
// and height along the texture; 0: no mips); the level is log2 of that in the image's own pixels (fp * scale), blended between the two
// levels it lies between (each sampled as at level 0: nearest, or the opaque pixels' bilinear blend). bound: the sample must stay inside
// the original texel the dot picks (the exact path without filtering, F_TEX1X): the level stops at the one whose pixel is the whole texel
// (log2 scale, for a power-of-two scale; else no mips there), whose pixels never straddle a texel. A level's block with no opaque pixel is
// clear (0xFFFFFFFF as at level 0); beside a clear level the other one is taken whole. Level 0 alone is the old code, bit for bit.
uint fq_hd(uint slot, bool filt, float sf, float tf, float fp, bool bound)
{
    uint e = (slot - 1) * HD_TAB_WORDS;
    uint off = LDW(hd_pix, e), w = LDW(hd_pix, e + 1), h = LDW(hd_pix, e + 2), meta = LDW(hd_pix, e + 3);
    uint levels = max((meta >> 8) & 255u, 1u), scale = max(meta & 255u, 1u);
    float lod = 0;
    if (levels > 1 && fp > 0) {
        lod = log2(fp * (float)scale);
        float mx = (float)(levels - 1);
        if (bound) {
            float ls = round(log2((float)scale));
            mx = min(mx, (exp2(ls) == (float)scale) ? ls : 0.0f);
        }
        lod = clamp(lod, 0.0f, mx);
    }
    if (lod <= 0) return fq_hd_at(off, w, h, filt, sf, tf);
    int lo = (int)floor(lod);
    float fr = lod - (float)lo;
    int hi = fr > 0 ? lo + 1 : lo;
    uint ca = 0xFFFFFFFFu, cb = 0xFFFFFFFFu;
    uint lw = w, lh = h, lo_off = off;
    [loop] for (int k = 0; k <= hi; k++) {
        if (k == lo) ca = fq_hd_at(lo_off, lw, lh, filt, sf, tf);
        if (k == hi) { cb = fq_hd_at(lo_off, lw, lh, filt, sf, tf); break; }
        lo_off += lw * lh;
        lw = max((lw + 1) / 2, 1u); lh = max((lh + 1) / 2, 1u);
    }
    if (hi == lo || cb == 0xFFFFFFFFu) return ca;
    if (ca == 0xFFFFFFFFu) return cb;
    uint o = 0;
    [unroll] for (int ch = 0; ch < 3; ch++) {
        float v = lerp((float)((ca >> (8 * ch)) & 255), (float)((cb >> (8 * ch)) & 255), fr);
        o |= (uint)clamp(floor(v + 0.5f), 0.0f, 255.0f) << (8 * ch);
    }
    return o;
}

// Gouraud at 8 bits: the colour (0x00BBGGRR) moved by (value - 16) steps of 8 a channel, as the 5-bit rule moves a word's channel
// by (value - 16) steps of 1 (value: the corner values blended, unrounded or rounded)
uint fq_grd8(uint rgb, float3 gv)
{
    uint o = 0;
    [unroll] for (int ch = 0; ch < 3; ch++) {
        float v = (float)((rgb >> (8 * ch)) & 255) + (gv[ch] - 16.0f) * 8.0f;
        o |= (uint)clamp(floor(v + 0.5f), 0.0f, 255.0f) << (8 * ch);
    }
    return o;
}

// SG4d: the HD colour of a dot of the exact path (K_QUAD / K_NORMAL: sprites, distorted sprites; slot in XQ_HD), as plane value
// (PLANE_FLAG | 0x00BBGGRR; 0: the dot keeps its word's own colour). The dot's place in the texture is the continuous texel position
// the scan line's walk gives its dot centre: along the line (ii + 1/2) * width / (dots), down the lines the same with the texel row
// (the line records' continuous row). As with the float polygons the ORIGINAL texel decides whether the dot is drawn and gives its
// 16-bit word (tcw: the texel's word, g: the Gouraud value of the dot); the HD pixel gives the colour, Gouraud at 8 bits on RGB dots.
uint exact_hd(Cmd c, Line L, Walk w, int j, uint tcw, uint g)
{
    uint slot = c.thick;
    if ((p_plane & PL_ON) == 0 || slot == 0 || (c.flags & F_TEXTURED) == 0) return 0;
    float su, sv;
    int u = dot_column(c, w, j);                  // the texel the original draws (VDP1's stepping rule)
    if (c.kind == K_NORMAL) {
        su = (float)u + 0.5f;
        sv = (float)L.v + 0.5f;
    } else {
        int ii = (c.ctrl & 0x10) != 0 ? w.n - j : j;
        if (hss_line(c.pmod, w.n, c.texw)) su = (float)u + 0.5f;                       // high-speed shrink: the texel it picked
        else su = (float)(2 * ii + 1) * (float)c.texw / (float)(2 * w.n + 2);
        sv = L.tc + 0.5f;
        // without the texture filter the HD pixel lies inside the texel the original picked (the continuous position can fall in the
        // next one where VDP1's rule steps otherwise): the picture then differs from the original only by what the image holds
        if ((w.cf & LC_ON) != 0) {
            // columns by the 1x dot (F_TEX1X): the sample runs across the picked texel as the sub-dot runs across its 1x dot
            bool dg;
            int2 p = walk_dot(w, j, dg);
            int pm = (w.cf & LC_XMAJ) != 0 ? p.x : p.y;
            float fr = ((float)(pm - fdiv(pm, (int)p_scale) * (int)p_scale) + 0.5f) / (float)p_scale;
            bool inv = ((w.cf & LC_NEG) != 0) != ((c.ctrl & 0x10) != 0);
            su = (float)u + (inv ? 1.0f - fr : fr);
        }
        // (hdxdots: kept strictly inside, by 0.002 of the texel: a position exactly on the texel's edge, divided by the texture size and multiplied by
        // the image size again, can round to just below the integer and pick the texel before (a row or a column off); 0.002 of a texel is
        // inside the first pixel up to a scale of 500)
        if ((c.flags & F_FILTER) == 0 || (w.cf & LC_ON) != 0) {
            su = (float)u + clamp(su - (float)u, 0.002f, 0.998f);
            sv = (float)L.v + clamp(sv - (float)L.v, 0.002f, 0.998f);
        }
    }
    // hdmip: the dot spans texw / (dots on the line) texels along the line, texh / (lines) down the lines; a sample that stays in the texel the
    // original picks (everything but the texture filter without the 1x mapping) takes its level only up to the texel's own pixel
    float fp = 0;
    if (c.kind == K_QUAD && fq_hd_levels(slot) > 1) fp = max((float)c.texw / (float)(w.n + 1), (float)c.texh / (float)(c.n + 1));
    bool bound = (c.flags & F_FILTER) == 0 || (w.cf & LC_ON) != 0;
    if (fq_hd_alpha_img(slot)) {
        // HDT_ALPHA (the smooth fonts): the plane value carries the dot's transparency in bits 24-30 (0 opaque, 127 clear) for the
        // composition to blend it with the layer below (vdp2_compose.hlsl); never "keep the original's colour"
        uint v = fq_hd_alpha(slot, su / (float)c.texw, sv / (float)c.texh);
        uint t7 = 127u - (((v >> 24) * 127u + 127u) / 255u);
        return PLANE_FLAG | (t7 << 24) | (v & 0xFFFFFF);
    }
    uint rgb = fq_hd(slot, (c.flags & F_FILTER) != 0, su / (float)c.texw, sv / (float)c.texh, fp, bound);
    if (p_debug >= 5) {     // hdxdots test hook (the compare re-renders in these modes): 5 the HD texel, 6 the original texel's word, 7 the Gouraud value, 8 the column, row, dot
        if (p_debug == 5) return PLANE_FLAG | (rgb == 0xFFFFFFFFu ? 0xFF00FFu : rgb);
        if (p_debug == 6) return PLANE_FLAG | word_rgb(tcw);
        if (p_debug == 7) return PLANE_FLAG | word_rgb(g);
        return PLANE_FLAG | (uint)u | ((uint)L.v << 8) | (((uint)j & 255u) << 16);
    }
    if (rgb == 0xFFFFFFFFu) return 0;
    if ((c.pmod & 7) >= 4 && (tcw & 0x8000) != 0)
        rgb = fq_grd8(rgb, float3((float)(g & 31), (float)((g >> 5) & 31), (float)((g >> 10) & 31)));
    return PLANE_FLAG | rgb;
}

// the colour of one dot: false when the dot is not drawn by this polygon (outside, a transparent or end-code texel). d24: the
// plane colour the dot has (0: none; see PL_ON)
bool fq_dot(Cmd c, int2 px, out uint col, out uint g, out uint d24)
{
    col = 0; g = 0; d24 = 0;
    float2 A = float2(asfloat(c.xa), asfloat(c.ya)), B = float2(asfloat(c.xb), asfloat(c.yb));
    float2 C = float2(asfloat(c.xc), asfloat(c.yc)), D = float2(asfloat(c.xd), asfloat(c.yd));
    float2 p = float2((float)px.x, (float)px.y);
    bool in1 = fq_tri(A, B, C, p);
    if (!in1 && !fq_tri(A, C, D, p) && !((c.flags & F_SEAM) != 0 && fq_near(A, B, C, D, p, SEAM_DOTS * (float)p_scale))) return false;
    float s, t;
    bool ok = false;
    float4 iw = float4(asfloat(c.g2), asfloat(c.g3), asfloat((uint)c.n), asfloat((uint)c.thick));
    if ((c.flags & F_PERSP) != 0) ok = fq_persp(A, B, C, D, iw, p, !in1, s, t);
    if (!ok && !fq_uv(A, B, C, D, p, s, t)) return false;
    // Gouraud: the corner values blended, rounded to 5 bits per channel
    uint gab = c.g0, gcd = c.g1;
    uint ga = gab & 0xFFFF, gb = gab >> 16, gc = gcd & 0xFFFF, gd = gcd >> 16;
    float3 gf = float3(16, 16, 16);
    for (int sh = 0; sh < 15; sh += 5) {
        float va = (float)((ga >> sh) & 31), vb = (float)((gb >> sh) & 31), vc = (float)((gc >> sh) & 31), vd = (float)((gd >> sh) & 31);
        float v = lerp(lerp(va, vb, s), lerp(vd, vc, s), t);
        gf[sh / 5] = clamp(v, 0.0f, 31.0f);
        g |= (uint)clamp(floor(v + 0.5f), 0.0f, 31.0f) << sh;
    }
    bool plane = (p_plane & PL_ON) != 0, shaded = (c.pmod & 7) >= 4;
    float3 gu = (p_plane & PL_G24) != 0 ? gf : float3((float)(g & 31), (float)((g >> 5) & 31), (float)((g >> 10) & 31));
    col = c.colr;
    if ((c.flags & F_TEXTURED) == 0) {
        if (plane && (p_plane & PL_G24) != 0 && (p_plane & PL_RGB) != 0 && shaded && (col & 0x8000) != 0)
            d24 = PLANE_FLAG | fq_grd8(word_rgb(col), gu);
        return true;
    }
    float sf = (c.ctrl & 0x10) != 0 ? 1.0f - s : s, tf = (c.ctrl & 0x20) != 0 ? 1.0f - t : t;
    int u = clamp((int)floor(sf * (float)c.texw), 0, c.texw - 1), v = clamp((int)floor(tf * (float)c.texh), 0, c.texh - 1);
    float hsf = sf;     // where the HD image is sampled across the texture
    // high-speed shrink: on a line with fewer dots than texels, the even (EOS: odd) texels as a half-width texture
    if ((c.pmod & 0x1000) != 0 && c.texw >= 2) {
        float2 pl = lerp(A, D, t), pr = lerp(B, C, t);
        float2 dd = abs(pr - pl);
        int n = (int)(max(dd.x, dd.y) / (float)p_scale + 0.5f);
        if (n + 1 < c.texw) {
            u = 2 * clamp((int)floor(sf * (float)(c.texw / 2)), 0, c.texw / 2 - 1) + (int)p_eos;
            hsf = ((float)u + 0.5f) / (float)c.texw;       // an HD texel follows the texel the shrink picked
        }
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
    bool filt = (c.flags & F_FILTER) != 0;
    if (filt && ((c.pmod >> 3) & 7) == 5) {
        float fu = sf * (float)c.texw - 0.5f, fv = tf * (float)c.texh - 0.5f;
        tc = texel_filtered(c, fu, fv, tc);
    }
    col = tc;
    if (plane) {
        // the colour in the plane: an HD texel (the original texel stays the 16-bit word), else an RGB dot's Gouraud at 8 bits
        bool rgb_word = (tc & 0x8000) != 0;
        if (c.ecoff != 0 && c.ecoff != EC_NONE) {
            // hdmip: the dot's footprint in texels, from the map's (s, t) one dot to the right and one dot down
            float fp = 0;
            if (fq_hd_levels(c.ecoff) > 1) {
                float s1, t1, s2, t2;
                bool o1 = false, o2 = false;
                if ((c.flags & F_PERSP) != 0) {
                    o1 = fq_persp(A, B, C, D, iw, p + float2(1, 0), !in1, s1, t1);
                    o2 = fq_persp(A, B, C, D, iw, p + float2(0, 1), !in1, s2, t2);
                }
                if (!o1 && !fq_uv(A, B, C, D, p + float2(1, 0), s1, t1)) { s1 = s; t1 = t; }
                if (!o2 && !fq_uv(A, B, C, D, p + float2(0, 1), s2, t2)) { s2 = s; t2 = t; }
                float2 dx = float2((s1 - s) * (float)c.texw, (t1 - t) * (float)c.texh), dy = float2((s2 - s) * (float)c.texw, (t2 - t) * (float)c.texh);
                fp = max(length(dx), length(dy));
            }
            uint rgb = fq_hd(c.ecoff, filt, hsf, tf, fp, false);
            if (rgb != 0xFFFFFFFFu) {
                if (shaded && rgb_word) rgb = fq_grd8(rgb, gu);
                d24 = PLANE_FLAG | rgb;
            }
        } else if ((p_plane & PL_G24) != 0 && (p_plane & PL_RGB) != 0 && shaded && rgb_word)
            d24 = PLANE_FLAG | fq_grd8(word_rgb(tc), gu);
    }
    return true;
}

// the float polygon applied to the tile, one thread per dot (each dot is touched by one thread: no atomics)
void fquad_cmd(Cmd c, int tx0, int ty0, uint gi)
{
    float2 A = float2(asfloat(c.xa), asfloat(c.ya)), B = float2(asfloat(c.xb), asfloat(c.yb));
    float2 C = float2(asfloat(c.xc), asfloat(c.yc)), D = float2(asfloat(c.xd), asfloat(c.yd));
    // (13 Dec 2026, review) a seam polygon's band reaches SEAM_DOTS past its corners' box: without the margin a tile its band reaches
    // was skipped (a crack along the tile line)
    float mg = (c.flags & F_SEAM) != 0 ? SEAM_DOTS * (float)p_scale : 0.0f;
    float2 lo = min(min(A, B), min(C, D)) - mg, hi = max(max(A, B), max(C, D)) + mg;
    if (hi.x < (float)tx0 || lo.x > (float)(tx0 + TILE - 1) || hi.y < (float)ty0 || lo.y > (float)(ty0 + TILE - 1)) return;
    for (uint d0 = gi; d0 < TP; d0 += TN) {
        int2 px = int2(tx0 + (int)(d0 % TILE), ty0 + (int)(d0 / TILE));
        if (!plot_ok(c, px.x, px.y)) continue;
        uint col, g, c24;
        if (!fq_dot(c, px, col, g, c24)) continue;
        uint src = shade_src(c.pmod, col, g);
        if ((p_plane & PL_ON) != 0) tdir[d0] = plane_dot(c.pmod, tpix[d0], tdir[d0], src, c24);
        tpix[d0] = apply_dot(c.pmod, tpix[d0], src);
    }
}

#endif
