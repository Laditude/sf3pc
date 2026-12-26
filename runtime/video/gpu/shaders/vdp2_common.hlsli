// VDP2 on the GPU: the resources and the per-dot functions the composition (vdp2_compose.hlsl) and its 1x pre-pass
// (vdp2_prep.hlsl) share: VRAM and colour RAM reads in the Saturn's byte order, one scroll screen's dot, windows, the
// rotation screen's position (64-bit integers as two words), all ported from runtime/video/ref/vdp2_ref.cpp.
#ifndef VDP2_COMMON_HLSLI
#define VDP2_COMMON_HLSLI
#include "../gpu_shared.h"

ByteAddressBuffer vram2 : register(t0, space0);   // VDP2 VRAM, 512 KB, Saturn byte order
ByteAddressBuffer cram : register(t1, space0);    // colour RAM, 4 KB, Saturn byte order
ByteAddressBuffer sfb : register(t2, space0);    // the VDP1 framebuffer (q_fb_w x q_fb_h)
ByteAddressBuffer fc : register(t3, space0);     // frame constants
ByteAddressBuffer lp : register(t4, space0);     // per-line parameters

cbuffer Vdp2Params : register(b0, space2)
{
    uint q_scale;
    uint q_out_w;
    uint q_out_h;
    uint q_fb_w;
    uint q_fb_h;
    uint q_filter;      // bilinear filtering of the scroll screens
    uint q_pad0;
    uint q_plane;       // SG4c: PL_ON when the VDP1 24-bit colour plane is valid (sprite dots take its colour)
    uint q_wpad;        // (W0 A) the widescreen's dots on each side (1x): the frame's column X is the screen's x = X - q_wpad
    uint q_core_w;      // the 4:3 picture's width (1x, fc[FC_WIDTH])
    uint q_bars;        // 1: the sides are black (the game's sf3_pc_wide_bars, a film, a 640-dot mode)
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
    uint mode = LDW(fc, FC_CRAMMODE);
    if (mode == 2) {
        uint w = cram32((idx & 0x3FF) * 4);
        msb = (w >> 31) != 0;
        return w & 0xFFFFFF;
    }
    uint w = cram16((idx & (mode == 0 ? 0x3FFu : 0x7FFu)) * 2);
    msb = (w >> 15) != 0;
    return rgb555(w);
}

uint LY(uint l, uint f) { return LDW(fc, FC_LAYER(l) + f); }

bool special_code(uint layer, uint dot)
{
    uint sel = LDW(fc, FC_SFSEL), code = LDW(fc, FC_SFCODE);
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

// VRAM as scroll screen l reads it: NBG0-3 read 0 from the banks the rotation screen has (FC_NBGLOCK)
uint lv8(uint lock, uint a) { return ((lock >> ((a >> 17) & 3)) & 1) != 0 ? 0u : v8(a); }
uint lv16(uint lock, uint a) { return ((lock >> ((a >> 17) & 3)) & 1) != 0 ? 0u : v16(a); }

// the dot of scroll screen l at plane coordinates (x, y); false: transparent
bool scroll_dot(uint l, uint x, uint y, out Dot d)
{
    d = no_dot();
    uint lock = l < 4 ? LDW(fc, FC_NBGLOCK) : 0u;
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
            uint w0 = lv16(lock, a), w1 = lv16(lock, a + 2);
            vf = (w0 & 0x8000) != 0; hf = (w0 & 0x4000) != 0; spr = (w0 & 0x2000) != 0; scc = (w0 & 0x1000) != 0;
            pal = (w0 & 0x7F) << 4;
            if (chcn != 0) pal = (w0 & 0x70) << 4;
            cn = w1 & 0x7FFF;
        } else {
            uint w = lv16(lock, a);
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
        uint b = lv8(lock, cell_addr);
        uint xx = bitmap ? x : (uint)dx;
        dot = (xx & 1) != 0 ? (b & 15) : (b >> 4);
        if (dot == 0 && !tpon) return false;
        rgb = colour((pal | dot) + (caos << 8), msb);
    } else if (chcn == 1) {
        dot = lv8(lock, cell_addr);
        if (dot == 0 && !tpon) return false;
        rgb = colour(((pal & 0x700) | dot) + (caos << 8), msb);
    } else if (chcn == 2) {
        dot = lv16(lock, cell_addr) & 0x7FF;
        if (dot == 0 && !tpon) return false;
        rgb = colour(dot + (caos << 8), msb);
    } else if (chcn == 3) {
        uint p = lv16(lock, cell_addr);
        if ((p & 0x8000) == 0 && !tpon) return false;
        rgb = rgb555(p); msb = true;
        dot = p;
    } else if (chcn == 4) {
        uint p = (lv16(lock, cell_addr) << 16) | lv16(lock, cell_addr + 2);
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
I64 ld64(uint off) { return i64(LDW(lp, off), LDW(lp, off + 1)); }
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
    uint rpmd = LDW(fc, FC_RPMD), ktctl = LDW(fc, FC_KTCTL), ktaof = LDW(fc, FC_KTAOF);
    int k = rpmd == 1 ? 1 : 0;
    bool transparent = false;
    int kx = 0, ky = 0;
    I64 xp = i64(0, 0);
    for (int attempt = 0; attempt < 2; attempt++) {
        transparent = false;
        kx = (int)LDW(fc, FC_KX0 + 3 * k); ky = (int)LDW(fc, FC_KY0 + 3 * k);
        xp = ld64(lb + LP_ROT(k) + 4);
        uint kt = (ktctl >> (8 * k)) & 0xFF;
        if ((kt & 1) != 0) {
            I64 ka = add64(ld64(lb + LP_ROT(k) + 12), mul64s(i64s((int)LDW(fc, FC_DKAX0 + 3 * k)), x));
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

#endif
