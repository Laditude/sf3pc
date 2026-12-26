// VDP2 composition, one thread per output dot (at the internal resolution): the normal scroll screens NBG0-3, the
// rotation screen RBG0, the sprite layer from the VDP1 framebuffer, the back screen, priorities, colour calculation
// (ratio, add, extended, line colour insertion), shadow and colour offset, windows. A port of
// runtime/video/ref/vdp2_ref.cpp's compose(): the per-line work is done on the CPU (vdp2_setup.cpp).
//
// Above 1x, output dot (X, Y) belongs to 1x dot (X / S, Y / S) and covers the same part of it that the VDP1 framebuffer's
// dot (X, Y) covers; the scroll screens are sampled at the output dot's centre ((k + 1/2) / S past the 1x dot's left
// edge, which is where the hardware samples), so planes and rotation get the extra detail while windows, line
// parameters and the back screen stay per 1x dot and line. At 1x every sample is the hardware's integer one.
// q_filter adds bilinear filtering of the scroll screens' colours: bit n for NBG n, bit 4 for the rotation screen (docs/SGL_PATH.md 9.17).
#include "vdp2_common.hlsli"

RWTexture2D<unorm float4> outtex : register(u0, space1);
ByteAddressBuffer prep : register(t5, space0);   // above 1x: the 1x pre-pass's records (vdp2_prep.hlsl)
ByteAddressBuffer sfb24 : register(t6, space0);  // SG4c: the 24-bit colour plane beside sfb (q_plane; gpu_shared.h PL_*)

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

// the layer a key of the composition stands for (0: none, the back screen)
int layer_of_key(uint k)
{
    if (k == 0) return L_BACK;
    uint i = 7 - (k & 7);
    return i == 0 ? L_SPR : i == 1 ? L_RBG0 : (int)i - 2;
}
// layer l's dot, chosen with fixed indices (l is never L_BACK here)
Dot sel(Dot layer[6], int l)
{
    Dot d = layer[0];
    [unroll] for (int k = 1; k < 6; k++) if (l == k) d = layer[k];
    return d;
}
uint rgb_of(Dot layer[6], int l, uint back) { return l == L_BACK ? back : sel(layer, l).rgb; }

[numthreads(16, 16, 1)]
void main(uint3 id : SV_DispatchThreadID)
{
    if (id.x >= q_out_w || id.y >= q_out_h) return;
    uint S = q_scale;
    int xo = (int)(id.x / S), y = (int)(id.y / S);
    int x = xo - (int)q_wpad;           // (W0 A) the screen's x: negative left of the 4:3 picture, past q_core_w - 1 right of it
    float fxo = ((float)(id.x % S) + 0.5f) / (float)S - 0.5f;
    float fyo = ((float)(id.y % S) + 0.5f) / (float)S - 0.5f;
    if (LDW(fc, FC_DISPON) == 0) { put(id.xy, 0); return; }
    if (q_bars != 0 && (x < 0 || x >= (int)q_core_w)) { put(id.xy, 0); return; }     // (W0 A) the side bars
    uint lb = (uint)y * LP_WORDS;
    int4 win = int4((int)LDW(lp, lb + LP_W0X0), (int)LDW(lp, lb + LP_W0X1), (int)LDW(lp, lb + LP_W1X0), (int)LDW(lp, lb + LP_W1X1));
    bool have_fb = id.x < q_fb_w && id.y < q_fb_h;
    uint p = have_fb ? LDW(sfb, id.y * q_fb_w + id.x) : 0u;
    uint sptype = LDW(fc, FC_SPTYPE);
    bool spmixed = LDW(fc, FC_SPMIXED) != 0;
    bool sw = LDW(fc, FC_SPWINEN) != 0 && sptype >= 2 && sptype < 8 && (p & 0x8000) != 0 && !(spmixed && (p & 0x8000) != 0);

    // above 1x: the 1x pre-pass's results (vdp2_prep.hlsl) where they hold for every output dot, for the layers that are not filtered
    bool use_prep = S > 1 && q_filter != 0x1F && q_pad0 == 0;     // (q_pad0: the pre-pass skipped, timing only)
    uint pb = ((uint)y * (LDW(fc, FC_WIDTH) + 2u * q_wpad) + (uint)xo) * PR_WORDS;
    Dot layer[6];
    [unroll] for (int li = 0; li < 6; li++) layer[li] = no_dot();

    // normal scroll screens
    [unroll] for (uint n = 0; n < 4; n++) {
        if (LY(n, LY_ON) == 0 || LY(n, LY_PRIO) == 0) continue;
        uint wctl = LY(n, LY_WCTL);
        if (wctl != 0 && masked(wctl, x, sw, win)) continue;
        bool filt = ((q_filter >> n) & 1) != 0;
        if (use_prep && !filt) {
            uint pw = LDW(prep, pb + PR_NBG(n));
            if ((pw & PR_FLAT) != 0) {
                if ((pw & PR_ON) != 0) {
                    Dot e = no_dot();
                    e.rgb = pw & 0xFFFFFF; e.prio = (pw >> 24) & 7; e.cc = (pw & PR_CC) != 0;
                    e.direct = (pw & PR_DIRECT) != 0; e.ratio = LY(n, LY_RATIO);
                    layer[n] = e;
                }
                continue;
            }
        }
        int sx0 = (int)LDW(lp, lb + LP_SX(n)), py = (int)LDW(lp, lb + LP_PY(n)), step = (int)LDW(lp, lb + LP_STEP(n));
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
        Rot r0;
        bool filt = (q_filter & 16) != 0;
        bool rprep = use_prep && !filt;
        uint rflags = rprep ? LDW(prep, pb + PR_RFLAGS) : 0u;
        if (rprep) { r0.transparent = (rflags & 2) != 0; r0.k = 0; r0.X = i64(0, 0); r0.Y = i64(0, 0); }
        else r0 = rot_eval(x, y);
        if (!r0.transparent) {
            float ox = 0, oy = 0;
            if (rprep) {
                // the pre-pass's position and changes, weighted as below
                float ax = fxo + 0.5f, ay = fyo + 0.5f;
                ox += ax * asfloat(LDW(prep, pb + PR_RDXX));
                oy += ax * asfloat(LDW(prep, pb + PR_RDYX));
                ox += ay * asfloat(LDW(prep, pb + PR_RDXY));
                oy += ay * asfloat(LDW(prep, pb + PR_RDYY));
                uint fr = LDW(prep, pb + PR_RFRAC);
                r0.X = i64(((uint)LDW(prep, pb + PR_RX) << 16) | (fr & 0xFFFF), (uint)((int)LDW(prep, pb + PR_RX) >> 16));
                r0.Y = i64(((uint)LDW(prep, pb + PR_RY) << 16) | (fr >> 16), (uint)((int)LDW(prep, pb + PR_RY) >> 16));
            } else if (S > 1 || filt) {
                // the position at this output dot's centre: the change toward the next dot and line, weighted by the
                // centre's offset from the 1x dot's left and top edges (the 1x sample point)
                float ax = S > 1 ? fxo + 0.5f : 0.5f, ay = S > 1 ? fyo + 0.5f : 0.5f;
                Rot rx = rot_eval(x + 1, y);
                if (!rx.transparent && rx.k == r0.k) {
                    ox += ax * f64(sub64(rx.X, r0.X));
                    oy += ax * f64(sub64(rx.Y, r0.Y));
                }
                int h = (int)LDW(fc, FC_HEIGHT);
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
            uint rovr = LDW(fc, FC_ROVR);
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
    uint spr_t7 = 0;        // the sprite dot's transparency from the plane (an HDT_ALPHA image: the smooth fonts), 0 opaque .. 127 clear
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
                if (dc == dm - 1) d.shadow = true;      // (colour code 0 is drawn: only a word of 0 is transparent)
                d.rgb = colour(dc + (LDW(fc, FC_SPCAOS) << 8), msb);
            }
        }
        if (ok) {
            d.prio = LDW(fc, FC_SPRIO + pri_i);
            ok = d.prio != 0;
            // the 24-bit plane: the dot's colour from the plane where it has one (priority, colour calculation and shadow
            // came from the 16-bit word above)
            if (ok && q_plane != 0) {
                uint pl = LDW(sfb24, id.y * q_fb_w + id.x);
                if (pl != 0) { d.rgb = pl & 0xFFFFFF; spr_t7 = (pl >> 24) & 127u; }
                if (spr_t7 == 127u) ok = false;     // a clear dot of a smooth glyph: the layers below show as if no sprite were here
            }
        }
        if (ok) {
            d.ratio = LDW(fc, FC_SRATIO + cc_i);
            bool cc = LDW(fc, FC_SPCCEN) != 0;
            if (cc) {
                uint cs = LDW(fc, FC_SPCCCS), cn = LDW(fc, FC_SPCCN);
                cc = cs == 0 ? d.prio <= cn : cs == 1 ? d.prio == cn : cs == 2 ? d.prio >= cn : msb;
            }
            d.cc = cc;
            uint wc = LDW(fc, FC_WCTLSPR);
            if (!(wc != 0 && masked(wc, x, sw, win))) layer[L_SPR] = d;
        }
    }

    uint back = LDW(lp, lb + LP_BACK);

    // compose: the three highest layers here (ties: sprite, RBG0, NBG0-3), then the back screen. Done with fixed
    // indices only (keys prio << 3 | 7 - tie order, the top three kept in registers): indexing the layer array with a
    // loop's variable made compilers keep it in local memory, the composition's main cost above 1x
    uint k1 = 0, k2 = 0, k3 = 0;
    uint spr_shadow_prio = 0;
    [unroll] for (int i = 0; i < 6; i++) {
        Dot e = layer[ORDER[i]];
        if (i == 0 && e.shadow) { spr_shadow_prio = e.prio; continue; }
        uint v = e.prio != 0 ? (e.prio << 3) | (uint)(7 - i) : 0u;
        if (v > k1) { k3 = k2; k2 = k1; k1 = v; }
        else if (v > k2) { k3 = k2; k2 = v; }
        else if (v > k3) k3 = v;
    }
    // a shadow sprite dot darkens the top layer when it is met before three layers are (it is first among its priority)
    bool shadow_here = false;
    if (spr_shadow_prio != 0) {
        uint above = 0, sk = spr_shadow_prio << 3;
        above += k1 > sk + 7 ? 1u : 0u; above += k2 > sk + 7 ? 1u : 0u; above += k3 > sk + 7 ? 1u : 0u;
        shadow_here = above < 3;
    }
    int topl = layer_of_key(k1), secl = layer_of_key(k2), thdl = layer_of_key(k3);
    uint tc = rgb_of(layer, topl, back), sc = rgb_of(layer, secl, back), thc = rgb_of(layer, thdl, back);
    if (shadow_here && topl != L_SPR) {
        int bit = topl == L_BACK ? 5 : topl;
        if (((LDW(fc, FC_SDCTL) >> bit) & 1) != 0) tc = (tc >> 1) & 0x7F7F7F;
    }
    // a partly clear dot of a smooth glyph (spr_t7 1-126) on top: mixed with what shows below it (the second layer as it would show
    // on top: with its own colour calculation with the third, as below)
    if (topl == L_SPR && spr_t7 != 0) {
        uint under = sc;
        if (secl != L_BACK && sel(layer, secl).cc) {
            uint ur = sel(layer, secl).ratio, u2 = 0;
            bool add = (LDW(fc, FC_CCCTL) & 0x100) != 0;
            [unroll] for (uint sh2 = 0; sh2 < 24; sh2 += 8) {
                uint a = (sc >> sh2) & 0xFF, b = (thc >> sh2) & 0xFF;
                u2 |= (add ? min(a + b, 255u) : (a * (31 - ur) + b * (ur + 1)) >> 5) << sh2;
            }
            under = u2;
        }
        uint mixed = 0;
        [unroll] for (uint sh3 = 0; sh3 < 24; sh3 += 8) {
            uint a = (tc >> sh3) & 0xFF, b = (under >> sh3) & 0xFF;
            mixed |= ((a * (127 - spr_t7) + b * spr_t7 + 63) / 127) << sh3;
        }
        tc = mixed;
    }
    uint res = tc;
    bool cc = topl == L_BACK ? false : sel(layer, topl).cc;
    uint wcc = LDW(fc, FC_WCTLCC);
    if (cc && wcc != 0 && masked(wcc, x, sw, win)) cc = false;
    uint sec_ratio = secl == L_BACK ? LDW(fc, FC_BKRATIO) : sel(layer, secl).ratio;
    uint ccctl = LDW(fc, FC_CCCTL), lncl = LDW(fc, FC_LNCL), crammode = LDW(fc, FC_CRAMMODE);
    bool cc_add = (ccctl & 0x100) != 0, cc_second = (ccctl & 0x200) != 0, excc = (ccctl & 0x400) != 0;
    bool lcccen = (ccctl & 0x20) != 0;
    bool ccen_sec = secl != L_BACK && ((ccctl >> (secl == L_SPR ? 6 : secl)) & 1) != 0;
    bool ccen_thd = thdl != L_BACK && ((ccctl >> (thdl == L_SPR ? 6 : thdl)) & 1) != 0;
    int lcbit = topl == L_SPR ? 5 : topl;
    if (cc && topl != L_BACK && ((lncl >> lcbit) & 1) != 0) {
        // line colour screen inserted as the second image; the old second and third move down
        uint lc = LDW(lp, lb + LP_LC);
        if (excc && ccen_sec && (crammode == 0 || (secl != L_BACK && sel(layer, secl).direct)))
            sc = (lcccen && thdl != L_BACK && ccen_thd)
                ? ((lc >> 1) & 0x7F7F7F) + ((sc >> 2) & 0x3F3F3F) + ((thc >> 2) & 0x3F3F3F)
                : avg(lc, sc);
        else sc = lc;
        sec_ratio = LDW(fc, FC_LCRATIO);
    } else if (cc && excc && secl != L_BACK && ccen_sec && (crammode == 0 || thdl == L_BACK || sel(layer, thdl).direct)) {
        sc = avg(sc, thc);
    }
    if (cc && topl != L_BACK) {
        uint ratio = cc_second ? sec_ratio : sel(layer, topl).ratio;
        res = 0;
        [unroll] for (uint sh = 0; sh < 24; sh += 8) {
            uint a = (tc >> sh) & 0xFF, b = (sc >> sh) & 0xFF, v;
            if (cc_add) v = min(a + b, 255u);
            else v = (a * (31 - ratio) + b * (ratio + 1)) >> 5;
            res |= v << sh;
        }
    }
    int cbit = topl == L_SPR ? 6 : topl == L_BACK ? 5 : topl;
    if (((LDW(fc, FC_CLOFEN) >> cbit) & 1) != 0) {
        uint k = (LDW(fc, FC_CLOFSL) >> cbit) & 1;
        uint r2 = 0;
        [unroll] for (uint ch = 0; ch < 3; ch++) {
            int v = (int)((res >> (8 * ch)) & 0xFF) + (int)LDW(fc, FC_OFF + 3 * k + ch);
            r2 |= (uint)clamp(v, 0, 255) << (8 * ch);
        }
        res = r2;
    }
    put(id.xy, res);
}
