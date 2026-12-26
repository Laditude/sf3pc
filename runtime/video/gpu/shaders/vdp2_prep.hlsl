// VDP2 above 1x, a pre-pass at 1x (one thread per 1x dot): the work the composition (vdp2_compose.hlsl) would repeat
// for each of the S x S output dots of a 1x dot, done once.
//  - A normal scroll screen whose S sample points in the 1x dot all fall on the same plane dot (no zoom and whole
//    scroll positions: the usual case) has that dot's result stored; the composition uses it for every output dot of
//    the 1x dot (PR_FLAT), and samples per output dot only where the points fall on different plane dots.
//  - The rotation screen's position at the 1x dot (16.16, its integer and fraction parts) and its change toward the next
//    dot and the next line, which the composition weights by each output dot's offset: three rot_eval calls per 1x dot
//    instead of three per output dot.
// The stored values are computed with exactly the composition's expressions, so the output is the same dot for dot as
// computing them per output dot (the 1x composition does not use this pass).
#include "vdp2_common.hlsli"

RWByteAddressBuffer prep : register(u0, space1);

[numthreads(16, 16, 1)]
void main(uint3 id : SV_DispatchThreadID)
{
    uint w1 = LDW(fc, FC_WIDTH) + 2u * q_wpad, h1 = LDW(fc, FC_HEIGHT), S = q_scale;     // (W0 A) every column of the wide frame
    if (id.x >= w1 || id.y >= h1) return;
    int x = (int)id.x - (int)q_wpad, y = (int)id.y;                         // the screen's x (negative left of the 4:3 picture)
    uint pb = (id.y * w1 + id.x) * PR_WORDS;
    uint lb = (uint)y * LP_WORDS;
    // the composition's sample offsets of the first and the last output dot in the 1x dot (its fxo + 0.5)
    float a0 = (((float)0 + 0.5f) / (float)S - 0.5f) + 0.5f;
    float a1 = (((float)(S - 1) + 0.5f) / (float)S - 0.5f) + 0.5f;
    [unroll] for (uint n = 0; n < 4; n++) {
        uint w = 0;
        if (LY(n, LY_ON) != 0 && LY(n, LY_PRIO) != 0) {
            int sx0 = (int)LDW(lp, lb + LP_SX(n)), py = (int)LDW(lp, lb + LP_PY(n)), step = (int)LDW(lp, lb + LP_STEP(n));
            int px = sx0 + step * x;
            float zy = (float)(int)LY(n, LY_ZY);
            int tx0 = (int)floor(((float)px + (float)step * a0) * (1.0f / 256.0f));
            int tx1 = (int)floor(((float)px + (float)step * a1) * (1.0f / 256.0f));
            int ty0 = (int)floor(((float)py + zy * a0) * (1.0f / 256.0f));
            int ty1 = (int)floor(((float)py + zy * a1) * (1.0f / 256.0f));
            if (tx0 == tx1 && ty0 == ty1) {
                Dot d;
                w = PR_FLAT;
                if (scroll_dot(n, (uint)tx0, (uint)ty0, d))
                    w |= PR_ON | (d.rgb & 0xFFFFFF) | (d.prio << 24) | (d.cc ? PR_CC : 0u) | (d.direct ? PR_DIRECT : 0u);
            }
        }
        STW(prep, pb + n, w);
    }
    uint flags = 0;
    if (LY(4, LY_ON) != 0 && LY(4, LY_PRIO) != 0) {
        Rot r0 = rot_eval(x, y);
        flags = 1u | (r0.transparent ? 2u : 0u);
        float A = 0, B = 0, C = 0, D = 0;
        if (!r0.transparent) {
            Rot rx = rot_eval(x + 1, y);
            if (!rx.transparent && rx.k == r0.k) { A = f64(sub64(rx.X, r0.X)); B = f64(sub64(rx.Y, r0.Y)); }
            int h = (int)h1;
            int ny = y + 1 < h ? y + 1 : y - 1;
            float sg = y + 1 < h ? 1.0f : -1.0f;
            if (ny >= 0) {
                Rot ry = rot_eval(x, ny);
                if (!ry.transparent && ry.k == r0.k) { C = sg * f64(sub64(ry.X, r0.X)); D = sg * f64(sub64(ry.Y, r0.Y)); }
            }
            STW(prep, pb + PR_RX, sar16(r0.X).lo);
            STW(prep, pb + PR_RY, sar16(r0.Y).lo);
            STW(prep, pb + PR_RFRAC, (r0.X.lo & 0xFFFF) | (r0.Y.lo << 16));
            STW(prep, pb + PR_RDXX, asuint(A));
            STW(prep, pb + PR_RDYX, asuint(B));
            STW(prep, pb + PR_RDXY, asuint(C));
            STW(prep, pb + PR_RDYY, asuint(D));
        }
    }
    STW(prep, pb + PR_RFLAGS, flags);
}
