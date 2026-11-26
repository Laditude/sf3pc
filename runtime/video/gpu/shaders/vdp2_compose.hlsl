// VDP2 composition, one thread per output dot (at the internal resolution): the normal scroll screens NBG0-3, the
// rotation screen RBG0, the sprite layer from the VDP1 framebuffer, the back screen, priorities, colour calculation
// (ratio, add, extended, line colour insertion), shadow and colour offset, windows. A port of
// runtime/video/ref/vdp2_ref.cpp's compose(): the per-line work is done on the CPU (vdp2_setup.cpp).
//
// Above 1x, output dot (X, Y) belongs to 1x dot (X / S, Y / S) and covers the same part of it that the VDP1 framebuffer's
// dot (X, Y) covers; the scroll screens are sampled at the output dot's centre ((k + 1/2) / S past the 1x dot's left
// edge, which is where the hardware samples), so planes and rotation get the extra detail while windows, line
// parameters and the back screen stay per 1x dot and line. At 1x every sample is the hardware's integer one.
// q_filter adds bilinear filtering of the scroll screens' colours.
#include "../gpu_shared.h"

ByteAddressBuffer vram2 : register(t0, space0);   // VDP2 VRAM, 512 KB, Saturn byte order
ByteAddressBuffer cram : register(t1, space0);    // colour RAM, 4 KB, Saturn byte order
StructuredBuffer<uint> sfb : register(t2, space0);    // the VDP1 framebuffer (q_fb_w x q_fb_h)
StructuredBuffer<uint> fc : register(t3, space0);     // frame constants
StructuredBuffer<uint> lp : register(t4, space0);     // per-line parameters
RWTexture2D<unorm float4> outtex : register(u0, space1);

cbuffer Vdp2Params : register(b0, space2)
{
    uint q_scale;
    uint q_out_w;
    uint q_out_h;
    uint q_fb_w;
    uint q_fb_h;
    uint q_filter;      // bilinear filtering of the scroll screens
    uint q_pad0;
    uint q_pad1;
};

#define L_NBG0 0
#define L_RBG0 4
#define L_SPR 5
#define L_BACK 6

uint v8(uint a) { a &= 0x7FFFF; return (vram2.Load(a & ~3u) >> ((a & 3u) * 8)) & 0xFF; }
uint v16(uint a)
{
    a &= 0x7FFFE;
    uint w = vram2.Load(a & ~3u);
    if ((a & 2u) != 0) w >>= 16;
    return ((w & 0xFF) << 8) | ((w >> 8) & 0xFF);
}
uint v32(uint a) { return (v16(a) << 16) | v16(a + 2); }
uint cram16(uint off)
{
    uint w = cram.Load(off & ~3u);
    if ((off & 2u) != 0) w >>= 16;
    return ((w & 0xFF) << 8) | ((w >> 8) & 0xFF);
}
uint cram32(uint off)
{
    uint w = cram.Load(off);
    return ((w & 0xFF) << 24) | ((w & 0xFF00) << 8) | ((w >> 8) & 0xFF00) | (w >> 24);
}
int sext(uint v, int bits) { int sh = 32 - bits; return ((int)(v << sh)) >> sh; }
uint rgb555(uint c) { return ((c & 31) << 3) | (((c >> 5) & 31) << 11) | (((c >> 10) & 31) << 19); }

uint colour(uint idx, out bool msb)
{
    uint mode = fc[FC_CRAMMODE];
    if (mode == 2) {
        uint w = cram32((idx & 0x3FF) * 4);
        msb = (w >> 31) != 0;
        return w & 0xFFFFFF;
    }
    uint w = cram16((idx & (mode == 0 ? 0x3FFu : 0x7FFu)) * 2);
    msb = (w >> 15) != 0;
    return rgb555(w);
}

uint LY(uint l, uint f) { return fc[FC_LAYER(l) + f]; }

bool special_code(uint layer, uint dot)
{
    uint sel = fc[FC_SFSEL], code = fc[FC_SFCODE];
    uint cb = ((sel >> layer) & 1) != 0 ? ((code >> 8) & 0xFF) : (code & 0xFF);
    return ((cb >> ((dot & 15) >> 1)) & 1) != 0;
}

struct Dot {
    uint rgb;
    uint prio;
    bool cc;
    uint ratio;
    bool shadow;
    bool direct;
};

Dot no_dot()
{
    Dot d;
    d.rgb = 0; d.prio = 0; d.cc = false; d.ratio = 0; d.shadow = false; d.direct = false;
    return d;
}

uint plane_addr(uint l, uint mp)
{
    uint v = (LY(l, LY_MPOF) << 6) | (mp & 0x3F);
    bool pnd1 = LY(l, LY_PND1) != 0, ch2 = LY(l, LY_CH2) != 0;
    uint bits, unit;
    if (pnd1) { bits = ch2 ? 0x1FFu : 0x7Fu; unit = ch2 ? 0x800u : 0x2000u; }
    else { bits = ch2 ? 0xFFu : 0x3Fu; unit = ch2 ? 0x1000u : 0x4000u; }
    v &= bits;
    uint plsz = LY(l, LY_PLSZ);
    if (plsz == 1) v &= ~1u;
    else if (plsz == 3) v &= ~3u;
    return (v * unit) & 0x7FFFF;
}

// the dot of scroll screen l at plane coordinates (x, y); false: transparent
bool scroll_dot(uint l, uint x, uint y, out Dot d)
{
    d = no_dot();
    uint chcn = LY(l, LY_CHCN);
    uint bpp = chcn == 0 ? 4u : chcn == 1 ? 8u : chcn <= 3 ? 16u : chcn == 4 ? 32u : 8u;
    uint pal = 0, dot = 0;
    bool spr = false, scc = false;
    uint cell_addr;
    int dx = -1, dy = -1;
    bool bitmap = LY(l, LY_BITMAP) != 0;
    if (bitmap) {
        uint bmsz = LY(l, LY_BMSZ);
        uint bw = bmsz >= 2 ? 1024u : 512u, bh = (bmsz & 1) != 0 ? 512u : 256u;
        x &= bw - 1; y &= bh - 1;
        uint base = LY(l, LY_MPOF) * 0x20000;
        cell_addr = base + (y * bw + x) * bpp / 8;
        pal = LY(l, LY_BMPAL) << 8;
        spr = LY(l, LY_BMPR) != 0; scc = LY(l, LY_BMCC) != 0;
    } else {
        uint plsz = LY(l, LY_PLSZ);
        uint pw = 512u * ((plsz & 1) != 0 ? 2u : 1u), ph = 512u * (plsz == 3 ? 2u : 1u);
        uint planes_w = LY(l, LY_PLANESW), planes_h = LY(l, LY_PLANESH);
        x &= pw * planes_w - 1; y &= ph * planes_h - 1;
        uint plane = (y / ph) * planes_w + x / pw;
        uint px = x % pw, py = y % ph;
        uint page = (py / 512) * (pw / 512) + px / 512;
        uint cx = px % 512, cy = py % 512;
        bool ch2 = LY(l, LY_CH2) != 0, pnd1 = LY(l, LY_PND1) != 0;
        uint entry = ch2 ? (cy / 16) * 32 + cx / 16 : (cy / 8) * 64 + cx / 8;
        uint page_bytes = (pnd1 ? 2u : 4u) * (ch2 ? 1024u : 4096u);
        uint a = plane_addr(l, LY(l, LY_MP + plane)) + page * page_bytes + entry * (pnd1 ? 2u : 4u);
        uint cn;
        bool hf, vf;
        if (!pnd1) {
            uint w0 = v16(a), w1 = v16(a + 2);
            vf = (w0 & 0x8000) != 0; hf = (w0 & 0x4000) != 0; spr = (w0 & 0x2000) != 0; scc = (w0 & 0x1000) != 0;
            pal = (w0 & 0x7F) << 4;
            if (chcn != 0) pal = (w0 & 0x70) << 4;
            cn = w1 & 0x7FFF;
        } else {
            uint w = v16(a);
            uint splt = LY(l, LY_SPLT), scn = LY(l, LY_SCN);
            pal = chcn == 0 ? (((splt << 4) | (w >> 12)) << 4) : (((w >> 12) & 7) << 8);
            spr = LY(l, LY_SPRSUP) != 0; scc = LY(l, LY_SCCSUP) != 0;
            if (LY(l, LY_CNSM) == 0) {
                vf = (w & 0x800) != 0; hf = (w & 0x400) != 0;
                uint n = w & 0x3FF;
                cn = ch2 ? (((scn & 0x1C) << 10) | (n << 2) | (scn & 3)) : ((scn << 10) | n);
            } else {
                vf = false; hf = false;
                uint n = w & 0xFFF;
                cn = ch2 ? (((scn & 0x10) << 10) | (n << 2) | (scn & 3)) : (((scn & 0x1C) << 10) | n);
            }
        }
        int size = ch2 ? 16 : 8;
        dx = (int)(cx % (uint)size); dy = (int)(cy % (uint)size);
        if (hf) dx = size - 1 - dx;
        if (vf) dy = size - 1 - dy;
        uint cell_bytes = 64 * bpp / 8;
        uint cell = ch2 ? (uint)((dy / 8) * 2 + dx / 8) : 0u;
        dx &= 7; dy &= 7;
        cell_addr = cn * 0x20 + cell * cell_bytes + (uint)(dy * 8 + dx) * bpp / 8;
    }
    uint rgb;
    bool msb = false;
    bool tpon = LY(l, LY_TPON) != 0;
    uint caos = LY(l, LY_CAOS);
    if (chcn == 0) {
        uint b = v8(cell_addr);
        uint xx = bitmap ? x : (uint)dx;
        dot = (xx & 1) != 0 ? (b & 15) : (b >> 4);
        if (dot == 0 && !tpon) return false;
        rgb = colour((pal | dot) + (caos << 8), msb);
    } else if (chcn == 1) {
        dot = v8(cell_addr);
        if (dot == 0 && !tpon) return false;
        rgb = colour(((pal & 0x700) | dot) + (caos << 8), msb);
    } else if (chcn == 2) {
        dot = v16(cell_addr) & 0x7FF;
        if (dot == 0 && !tpon) return false;
        rgb = colour(dot + (caos << 8), msb);
    } else if (chcn == 3) {
        uint p = v16(cell_addr);
        if ((p & 0x8000) == 0 && !tpon) return false;
        rgb = rgb555(p); msb = true;
        dot = p;
    } else if (chcn == 4) {
        uint p = v32(cell_addr);
        if ((p & 0x80000000) == 0 && !tpon) return false;
        rgb = p & 0xFFFFFF; msb = true;
        dot = p;
    } else {
        return false;
    }
    d.rgb = rgb;
    d.direct = chcn >= 3;
    uint pr = LY(l, LY_PRIO), sfprm = LY(l, LY_SFPRM);
    if (sfprm == 1) pr = (pr & ~1u) | (spr ? 1u : 0u);
    else if (sfprm == 2) pr = (pr & ~1u) | ((spr && special_code(l, dot)) ? 1u : 0u);
    d.prio = pr;
    bool cc = LY(l, LY_CCEN) != 0;
    if (cc) {
        uint m = LY(l, LY_SFCCM);
        if (m == 1) cc = scc;
        else if (m == 2) cc = scc && special_code(l, dot);
        else if (m == 3) cc = msb;
    }
    d.cc = cc;
    d.ratio = LY(l, LY_RATIO);
    return true;
}

// a scroll screen's dot with bilinear filtering: the nearest dot (nx, ny) decides transparency, priority and colour
// calculation; its colour becomes the weighted mean of the four dots around (s, t) (plane dots, centres at integers)
// that are opaque at the same priority
bool filtered_dot(uint l, uint nx, uint ny, float s, float t, out Dot d)
{
    if (!scroll_dot(l, nx, ny, d)) return false;
    float s0 = floor(s), t0 = floor(t);
    float fs = s - s0, ft = t - t0;
    float3 acc = 0;
    float wsum = 0;
    [unroll] for (int k = 0; k < 4; k++) {
        float w = ((k & 1) != 0 ? fs : 1 - fs) * ((k >> 1) != 0 ? ft : 1 - ft);
        Dot e;
        if (w > 0 && scroll_dot(l, (uint)((int)s0 + (k & 1)), (uint)((int)t0 + (k >> 1)), e) && e.prio == d.prio) {
            acc += w * float3(e.rgb & 0xFF, (e.rgb >> 8) & 0xFF, (e.rgb >> 16) & 0xFF);
            wsum += w;
        }
    }
    if (wsum > 0) {
        uint3 q = (uint3)clamp(round(acc / wsum), 0, 255);
        d.rgb = q.x | (q.y << 8) | (q.z << 16);
    }
    return true;
}

// the window control byte's verdict at x: true = the layer is transparent here
bool masked(uint ctl, int x, bool sw, int4 win)
{
    bool any = false, o = false, a = true;
    [unroll] for (int w = 0; w < 2; w++) {
        if (((ctl >> (1 + 2 * w)) & 1) == 0) continue;
        int x0 = w == 0 ? win.x : win.z, x1 = w == 0 ? win.y : win.w;
        bool inside = x >= x0 && x <= x1;
        bool eff = ((ctl >> (2 * w)) & 1) != 0 ? !inside : inside;
        any = true; o = o || eff; a = a && eff;
    }
    if ((ctl & 0x20) != 0) {
        bool eff = (ctl & 0x10) != 0 ? !sw : sw;
        any = true; o = o || eff; a = a && eff;
    }
    if (!any) return false;
    return (ctl & 0x80) != 0 ? a : o;
}

// ---- 64-bit integers as two words (no 64-bit shader types needed) ----------------------------------------------------
struct I64 { uint lo; uint hi; };
I64 i64(uint lo, uint hi) { I64 r; r.lo = lo; r.hi = hi; return r; }
I64 i64s(int v) { return i64((uint)v, v < 0 ? 0xFFFFFFFFu : 0u); }
I64 ld64(uint off) { return i64(lp[off], lp[off + 1]); }
I64 add64(I64 a, I64 b) { I64 r; r.lo = a.lo + b.lo; r.hi = a.hi + b.hi + (r.lo < a.lo ? 1u : 0u); return r; }
I64 sub64(I64 a, I64 b) { I64 r; r.lo = a.lo - b.lo; r.hi = a.hi - b.hi - (a.lo < b.lo ? 1u : 0u); return r; }
void umul32(uint a, uint b, out uint lo, out uint hi)
{
    uint al = a & 0xFFFF, ah = a >> 16, bl = b & 0xFFFF, bh = b >> 16;
    uint ll = al * bl, lh = al * bh, hl = ah * bl, hh = ah * bh;
    uint mid = (ll >> 16) + (lh & 0xFFFF) + (hl & 0xFFFF);
    lo = (ll & 0xFFFF) | (mid << 16);
    hi = hh + (lh >> 16) + (hl >> 16) + (mid >> 16);
}
I64 mul64s(I64 a, int b)    // the low 64 bits of a * b (b sign-extended)
{
    uint lo, hi;
    umul32(a.lo, (uint)b, lo, hi);
    hi += a.hi * (uint)b + (b < 0 ? 0xFFFFFFFFu * a.lo : 0u);
    return i64(lo, hi);
}
I64 sar16(I64 a) { return i64((a.lo >> 16) | (a.hi << 16), (uint)((int)a.hi >> 16)); }
float f64(I64 v)
{
    if ((v.hi == 0 && (int)v.lo >= 0) || (v.hi == 0xFFFFFFFFu && (int)v.lo < 0)) return (float)(int)v.lo;
    return clamp((float)(int)v.hi * 4294967296.0f + (float)v.lo, -1.0e12f, 1.0e12f);
}

struct Rot { bool transparent; int k; I64 X; I64 Y; };

// RBG0's plane position (16.16) at 1x dot x of line y, parameter switching by coefficient included
Rot rot_eval(int x, int y)
{
    uint lb = (uint)y * LP_WORDS;
    uint rpmd = fc[FC_RPMD], ktctl = fc[FC_KTCTL], ktaof = fc[FC_KTAOF];
    int k = rpmd == 1 ? 1 : 0;
    bool transparent = false;
    int kx = 0, ky = 0;
    I64 xp = i64(0, 0);
    for (int attempt = 0; attempt < 2; attempt++) {
        transparent = false;
        kx = (int)fc[FC_KX0 + 3 * k]; ky = (int)fc[FC_KY0 + 3 * k];
        xp = ld64(lb + LP_ROT(k) + 4);
        uint kt = (ktctl >> (8 * k)) & 0xFF;
        if ((kt & 1) != 0) {
            I64 ka = add64(ld64(lb + LP_ROT(k) + 12), mul64s(i64s((int)fc[FC_DKAX0 + 3 * k]), x));
            uint idx = ka.lo >> 16;
            uint base = ((ktaof >> (8 * k)) & 7) << 16;
            int coef;
            if ((kt & 2) != 0) {
                uint w = v16((base + idx) * 2);
                transparent = (w & 0x8000) != 0;
                coef = sext(w & 0x7FFF, 15) << 6;
            } else {
                uint w = v32((base + idx) * 4);
                transparent = (w & 0x80000000) != 0;
                coef = sext(w & 0xFFFFFF, 24);
            }
            uint m = (kt >> 2) & 3;
            if (m == 0) { kx = coef; ky = coef; }
            else if (m == 1) kx = coef;
            else if (m == 2) ky = coef;
            else xp = i64s(coef);
        }
        if (transparent && rpmd == 2 && k == 0) { k = 1; continue; }
        break;
    }
    Rot r;
    r.transparent = transparent;
    r.k = k;
    uint rb = lb + LP_ROT(k);
    I64 tx = add64(ld64(rb + 0), mul64s(ld64(rb + 8), x));
    I64 ty = add64(ld64(rb + 2), mul64s(ld64(rb + 10), x));
    r.X = add64(sar16(mul64s(tx, kx)), xp);
    r.Y = add64(sar16(mul64s(ty, ky)), ld64(rb + 6));
    return r;
}

// the plane coordinate of a 16.16 position moved by off (16.16 units)
int coord16(I64 v, float off)
{
    if (off == 0) return (int)sar16(v).lo;
    return (int)sar16(v).lo + (int)floor(((float)(v.lo & 0xFFFF) + off) * (1.0f / 65536.0f));
}

void put(uint2 p, uint rgb)
{
    outtex[p] = float4((float)(rgb & 0xFF), (float)((rgb >> 8) & 0xFF), (float)((rgb >> 16) & 0xFF), 255.0f) / 255.0f;
}

uint avg(uint a, uint b) { return ((a & 0xFEFEFE) >> 1) + ((b & 0xFEFEFE) >> 1); }

// sprite types 0-7: priority bits (shift, mask), colour calculation bits (shift, mask), colour bits mask
static const uint SP_PSH[8] = {14, 13, 14, 13, 13, 12, 12, 12};
static const uint SP_PM[8] = {3, 7, 1, 3, 3, 7, 7, 7};
static const uint SP_CSH[8] = {11, 11, 11, 11, 10, 11, 10, 9};
static const uint SP_CM[8] = {7, 3, 7, 3, 7, 1, 3, 7};
static const uint SP_DM[8] = {0x7FF, 0x7FF, 0x7FF, 0x7FF, 0x3FF, 0x7FF, 0x3FF, 0x1FF};
static const int ORDER[6] = {L_SPR, L_RBG0, 0, 1, 2, 3};

[numthreads(16, 16, 1)]
void main(uint3 id : SV_DispatchThreadID)
{
    if (id.x >= q_out_w || id.y >= q_out_h) return;
    uint S = q_scale;
    int x = (int)(id.x / S), y = (int)(id.y / S);
    float fxo = ((float)(id.x % S) + 0.5f) / (float)S - 0.5f;
    float fyo = ((float)(id.y % S) + 0.5f) / (float)S - 0.5f;
    if (fc[FC_DISPON] == 0) { put(id.xy, 0); return; }
    uint lb = (uint)y * LP_WORDS;
    int4 win = int4((int)lp[lb + LP_W0X0], (int)lp[lb + LP_W0X1], (int)lp[lb + LP_W1X0], (int)lp[lb + LP_W1X1]);
    bool have_fb = id.x < q_fb_w && id.y < q_fb_h;
    uint p = have_fb ? sfb[id.y * q_fb_w + id.x] : 0u;
    uint sptype = fc[FC_SPTYPE];
    bool spmixed = fc[FC_SPMIXED] != 0;
    bool sw = fc[FC_SPWINEN] != 0 && sptype >= 2 && sptype < 8 && (p & 0x8000) != 0 && !(spmixed && (p & 0x8000) != 0);

    bool filt = q_filter != 0;
    Dot layer[6];
    [unroll] for (int li = 0; li < 6; li++) layer[li] = no_dot();

    // normal scroll screens
    [unroll] for (uint n = 0; n < 4; n++) {
        if (LY(n, LY_ON) == 0 || LY(n, LY_PRIO) == 0) continue;
        uint wctl = LY(n, LY_WCTL);
        if (wctl != 0 && masked(wctl, x, sw, win)) continue;
        int sx0 = (int)lp[lb + LP_SX(n)], py = (int)lp[lb + LP_PY(n)], step = (int)lp[lb + LP_STEP(n)];
        int px = sx0 + step * x;
        Dot d;
        if (S == 1 && !filt) {
            if (scroll_dot(n, (uint)(px >> 8), (uint)(py >> 8), d)) layer[n] = d;
            continue;
        }
        // the plane position of this output dot's centre (the 1x dot's left edge samples at px / 256)
        float ux = ((float)px + (float)step * (fxo + 0.5f)) * (1.0f / 256.0f);
        float uy = ((float)py + (float)(int)LY(n, LY_ZY) * (fyo + 0.5f)) * (1.0f / 256.0f);
        uint tx = S == 1 ? (uint)(px >> 8) : (uint)(int)floor(ux), ty = S == 1 ? (uint)(py >> 8) : (uint)(int)floor(uy);
        bool on = filt ? filtered_dot(n, tx, ty, ux - 0.5f, uy - 0.5f, d) : scroll_dot(n, tx, ty, d);
        if (on) layer[n] = d;
    }

    // rotation screen
    if (LY(4, LY_ON) != 0 && LY(4, LY_PRIO) != 0) {
        Rot r0 = rot_eval(x, y);
        if (!r0.transparent) {
            float ox = 0, oy = 0;
            if (S > 1 || filt) {
                // the position at this output dot's centre: the change toward the next dot and line, weighted by the
                // centre's offset from the 1x dot's left and top edges (the 1x sample point)
                float ax = S > 1 ? fxo + 0.5f : 0.5f, ay = S > 1 ? fyo + 0.5f : 0.5f;
                Rot rx = rot_eval(x + 1, y);
                if (!rx.transparent && rx.k == r0.k) {
                    ox += ax * f64(sub64(rx.X, r0.X));
                    oy += ax * f64(sub64(rx.Y, r0.Y));
                }
                int h = (int)fc[FC_HEIGHT];
                int ny = y + 1 < h ? y + 1 : y - 1;
                float sg = y + 1 < h ? 1.0f : -1.0f;
                if (ny >= 0) {
                    Rot ry = rot_eval(x, ny);
                    if (!ry.transparent && ry.k == r0.k) {
                        ox += sg * ay * f64(sub64(ry.X, r0.X));
                        oy += sg * ay * f64(sub64(ry.Y, r0.Y));
                    }
                }
            }
            int ix = S > 1 ? coord16(r0.X, ox) : (int)sar16(r0.X).lo, iy = S > 1 ? coord16(r0.Y, oy) : (int)sar16(r0.Y).lo;
            uint rovr = fc[FC_ROVR];
            bool over = false;
            if (LY(4, LY_BITMAP) != 0) {
                int bw = 512, bh = LY(4, LY_BMSZ) != 0 ? 512 : 256;
                over = rovr >= 2 && (ix < 0 || iy < 0 || ix >= bw || iy >= bh);
            } else {
                uint plsz = LY(4, LY_PLSZ);
                int pw = 512 * ((plsz & 1) != 0 ? 2 : 1), ph = 512 * (plsz == 3 ? 2 : 1);
                over = (rovr == 2 && (ix < 0 || iy < 0 || ix >= pw * 4 || iy >= ph * 4)) ||
                       (rovr == 3 && (ix < 0 || iy < 0 || ix >= 512 || iy >= 512));
            }
            uint wctl = LY(4, LY_WCTL);
            if (!over && !(wctl != 0 && masked(wctl, x, sw, win))) {
                Dot d;
                bool on;
                if (filt) {
                    // continuous plane position (dot centres at integers)
                    float fsx = (float)(int)sar16(r0.X).lo + ((float)(r0.X.lo & 0xFFFF) + ox) * (1.0f / 65536.0f) - 0.5f;
                    float fsy = (float)(int)sar16(r0.Y).lo + ((float)(r0.Y.lo & 0xFFFF) + oy) * (1.0f / 65536.0f) - 0.5f;
                    on = filtered_dot(4, (uint)ix, (uint)iy, fsx, fsy, d);
                } else on = scroll_dot(4, (uint)ix, (uint)iy, d);
                if (on) layer[L_RBG0] = d;
            }
        }
    }

    // sprites
    if (have_fb && sptype < 8) {
        Dot d = no_dot();
        bool ok = true, msb = false;
        uint pri_i = 0, cc_i = 0;
        if (spmixed && (p & 0x8000) != 0) {
            d.rgb = rgb555(p); msb = true; d.direct = true;
        } else {
            uint dm = SP_DM[sptype];
            uint dc = p & dm;
            if (p == 0) ok = false;
            else {
                pri_i = (p >> SP_PSH[sptype]) & SP_PM[sptype];
                cc_i = (p >> SP_CSH[sptype]) & SP_CM[sptype];
                if (dc == dm - 1) d.shadow = true;
                else if (dc == 0) ok = false;
                if (ok) d.rgb = colour(dc + (fc[FC_SPCAOS] << 8), msb);
            }
        }
        if (ok) {
            d.prio = fc[FC_SPRIO + pri_i];
            ok = d.prio != 0;
        }
        if (ok) {
            d.ratio = fc[FC_SRATIO + cc_i];
            bool cc = fc[FC_SPCCEN] != 0;
            if (cc) {
                uint cs = fc[FC_SPCCCS], cn = fc[FC_SPCCN];
                cc = cs == 0 ? d.prio <= cn : cs == 1 ? d.prio == cn : cs == 2 ? d.prio >= cn : msb;
            }
            d.cc = cc;
            uint wc = fc[FC_WCTLSPR];
            if (!(wc != 0 && masked(wc, x, sw, win))) layer[L_SPR] = d;
        }
    }

    uint back = lp[lb + LP_BACK];

    // compose: the three highest layers here (ties: sprite, RBG0, NBG0-3), then the back screen
    int st[3] = {L_BACK, L_BACK, L_BACK};
    int ns = 0;
    bool shadow_here = false;
    for (int pr = 7; pr >= 1 && ns < 3; pr--) {
        for (int i = 0; i < 6 && ns < 3; i++) {
            int l = ORDER[i];
            if ((int)layer[l].prio != pr) continue;
            if (l == L_SPR && layer[l].shadow) { shadow_here = true; continue; }
            st[ns++] = l;
        }
    }
    int topl = st[0], secl = st[1], thdl = st[2];
    uint tc = topl == L_BACK ? back : layer[topl].rgb;
    uint sc = secl == L_BACK ? back : layer[secl].rgb;
    uint thc = thdl == L_BACK ? back : layer[thdl].rgb;
    if (shadow_here && topl != L_SPR) {
        int bit = topl == L_BACK ? 5 : topl;
        if (((fc[FC_SDCTL] >> bit) & 1) != 0) tc = (tc >> 1) & 0x7F7F7F;
    }
    uint res = tc;
    bool cc = topl == L_BACK ? false : layer[topl].cc;
    uint wcc = fc[FC_WCTLCC];
    if (cc && wcc != 0 && masked(wcc, x, sw, win)) cc = false;
    uint sec_ratio = secl == L_BACK ? fc[FC_BKRATIO] : layer[secl].ratio;
    uint ccctl = fc[FC_CCCTL], lncl = fc[FC_LNCL], crammode = fc[FC_CRAMMODE];
    bool cc_add = (ccctl & 0x100) != 0, cc_second = (ccctl & 0x200) != 0, excc = (ccctl & 0x400) != 0;
    bool lcccen = (ccctl & 0x20) != 0;
    bool ccen_sec = secl != L_BACK && ((ccctl >> (secl == L_SPR ? 6 : secl)) & 1) != 0;
    bool ccen_thd = thdl != L_BACK && ((ccctl >> (thdl == L_SPR ? 6 : thdl)) & 1) != 0;
    int lcbit = topl == L_SPR ? 5 : topl;
    if (cc && topl != L_BACK && ((lncl >> lcbit) & 1) != 0) {
        // line colour screen inserted as the second image; the old second and third move down
        uint lc = lp[lb + LP_LC];
        if (excc && ccen_sec && (crammode == 0 || (secl != L_BACK && layer[secl].direct)))
            sc = (lcccen && thdl != L_BACK && ccen_thd)
                ? ((lc >> 1) & 0x7F7F7F) + ((sc >> 2) & 0x3F3F3F) + ((thc >> 2) & 0x3F3F3F)
                : avg(lc, sc);
        else sc = lc;
        sec_ratio = fc[FC_LCRATIO];
    } else if (cc && excc && secl != L_BACK && ccen_sec && (crammode == 0 || thdl == L_BACK || layer[thdl].direct)) {
        sc = avg(sc, thc);
    }
    if (cc && topl != L_BACK) {
        uint ratio = cc_second ? sec_ratio : layer[topl].ratio;
        res = 0;
        [unroll] for (uint sh = 0; sh < 24; sh += 8) {
            uint a = (tc >> sh) & 0xFF, b = (sc >> sh) & 0xFF, v;
            if (cc_add) v = min(a + b, 255u);
            else v = (a * (31 - ratio) + b * (ratio + 1)) >> 5;
            res |= v << sh;
        }
    }
    int cbit = topl == L_SPR ? 6 : topl == L_BACK ? 5 : topl;
    if (((fc[FC_CLOFEN] >> cbit) & 1) != 0) {
        uint k = (fc[FC_CLOFSL] >> cbit) & 1;
        uint r2 = 0;
        [unroll] for (uint ch = 0; ch < 3; ch++) {
            int v = (int)((res >> (8 * ch)) & 0xFF) + (int)fc[FC_OFF + 3 * k + ch];
            r2 |= (uint)clamp(v, 0, 255) << (8 * ch);
        }
        res = r2;
    }
    put(id.xy, res);
}
