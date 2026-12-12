// MMPX and the 4x smoothing: see pixscale.h. The rules follow the paper's reference code (its slope, intersection, triangle-tip and
// 2:1 rules) over the 5 x 5 neighbourhood (and the 7-wide line for the intersections), the source clamped at its edges.
#include "pixscale.h"

namespace pixscale {

namespace {

inline uint32_t luma(uint32_t c)
{
    uint32_t a = c >> 24;
    return ((c >> 16 & 255) + (c >> 8 & 255) + (c & 255) + 1) * (256 - a);
}
inline bool eq2(uint32_t b, uint32_t a0, uint32_t a1) { return b == a0 && b == a1; }
inline bool eq3(uint32_t b, uint32_t a0, uint32_t a1, uint32_t a2) { return b == a0 && b == a1 && b == a2; }
inline bool eq4(uint32_t b, uint32_t a0, uint32_t a1, uint32_t a2, uint32_t a3) { return b == a0 && b == a1 && b == a2 && b == a3; }
inline bool any3(uint32_t b, uint32_t a0, uint32_t a1, uint32_t a2) { return b == a0 || b == a1 || b == a2; }
inline bool none2(uint32_t b, uint32_t a0, uint32_t a1) { return b != a0 && b != a1; }
inline bool none4(uint32_t b, uint32_t a0, uint32_t a1, uint32_t a2, uint32_t a3) { return b != a0 && b != a1 && b != a2 && b != a3; }

}  // namespace

void mmpx2(const uint32_t *src, int w, int h, std::vector<uint32_t> &dst)
{
    const int W = 2 * w;
    dst.assign((size_t)4 * w * h, 0);
    auto s = [&](int x, int y) -> uint32_t {
        x = x < 0 ? 0 : x >= w ? w - 1 : x;
        y = y < 0 ? 0 : y >= h ? h - 1 : y;
        return src[(size_t)y * w + x];
    };
    for (int y = 0; y < h; y++)
        for (int x = 0; x < w; x++) {
            const uint32_t A = s(x - 1, y - 1), B = s(x, y - 1), C = s(x + 1, y - 1);
            const uint32_t D = s(x - 1, y), E = s(x, y), F = s(x + 1, y);
            const uint32_t G = s(x - 1, y + 1), H = s(x, y + 1), I = s(x + 1, y + 1);
            uint32_t J = E, K = E, L = E, M = E;
            if (((A ^ E) | (B ^ E) | (C ^ E) | (D ^ E) | (F ^ E) | (G ^ E) | (H ^ E) | (I ^ E)) != 0) {
                const uint32_t P = s(x, y - 2), S = s(x, y + 2), Q = s(x - 2, y), R = s(x + 2, y);
                const uint32_t Bl = luma(B), Dl = luma(D), El = luma(E), Fl = luma(F), Hl = luma(H);
                // 1:1 slopes
                if ((D == B && D != H && D != F) && (El >= Dl || E == A) && any3(E, A, C, G) && (El < Dl || A != D || E != P || E != Q)) J = D;
                if ((B == F && B != D && B != H) && (El >= Bl || E == C) && any3(E, A, C, I) && (El < Bl || C != B || E != P || E != R)) K = B;
                if ((H == D && H != F && H != B) && (El >= Hl || E == G) && any3(E, A, G, I) && (El < Hl || G != H || E != S || E != Q)) L = H;
                if ((F == H && F != B && F != D) && (El >= Fl || E == I) && any3(E, C, G, I) && (El < Fl || I != H || E != R || E != S)) M = F;
                // intersections
                if ((E != F && eq4(E, C, I, D, Q) && eq2(F, B, H)) && F != s(x + 3, y)) K = M = F;
                if ((E != D && eq4(E, A, G, F, R) && eq2(D, B, H)) && D != s(x - 3, y)) J = L = D;
                if ((E != H && eq4(E, G, I, B, P) && eq2(H, D, F)) && H != s(x, y + 3)) L = M = H;
                if ((E != B && eq4(E, A, C, H, S) && eq2(B, D, F)) && B != s(x, y - 3)) J = K = B;
                // triangle tips
                if (Bl < El && eq4(E, G, H, I, S) && none4(E, A, D, C, F)) J = K = B;
                if (Hl < El && eq4(E, A, B, C, P) && none4(E, D, G, I, F)) L = M = H;
                if (Fl < El && eq4(E, A, D, G, Q) && none4(E, B, C, I, H)) K = M = F;
                if (Dl < El && eq4(E, C, F, I, R) && none4(E, B, A, G, H)) J = L = D;
                // 2:1 slopes
                if (H != B) {
                    if (H != A && H != E && H != C) {
                        if (eq3(H, G, F, R) && none2(H, D, s(x + 2, y - 1))) L = M;
                        if (eq3(H, I, D, Q) && none2(H, F, s(x - 2, y - 1))) M = L;
                    }
                    if (B != I && B != G && B != E) {
                        if (eq3(B, A, F, R) && none2(B, D, s(x + 2, y + 1))) J = K;
                        if (eq3(B, C, D, Q) && none2(B, F, s(x - 2, y + 1))) K = J;
                    }
                }
                if (F != D) {
                    if (D != I && D != E && D != C) {
                        if (eq3(D, A, H, S) && none2(D, B, s(x + 1, y + 2))) J = L;
                        if (eq3(D, G, B, P) && none2(D, H, s(x + 1, y - 2))) L = J;
                    }
                    if (F != E && F != A && F != G) {
                        if (eq3(F, C, H, S) && none2(F, B, s(x - 1, y + 2))) K = M;
                        if (eq3(F, I, B, P) && none2(F, H, s(x - 1, y - 2))) M = K;
                    }
                }
            }
            uint32_t *o = &dst[(size_t)2 * y * W + 2 * x];
            o[0] = J; o[1] = K; o[W] = L; o[W + 1] = M;
        }
}

void smooth4(const uint32_t *src, int w, int h, std::vector<uint32_t> &dst)
{
    std::vector<uint32_t> a, b;
    mmpx2(src, w, h, a);
    mmpx2(a.data(), 2 * w, 2 * h, b);
    mmpx2(b.data(), 4 * w, 4 * h, a);
    const int W8 = 8 * w, W4 = 4 * w, H4 = 4 * h;
    dst.assign((size_t)W4 * H4, 0);
    for (int y = 0; y < H4; y++)
        for (int x = 0; x < W4; x++) {
            const uint32_t c[4] = {a[(size_t)(2 * y) * W8 + 2 * x], a[(size_t)(2 * y) * W8 + 2 * x + 1],
                                   a[(size_t)(2 * y + 1) * W8 + 2 * x], a[(size_t)(2 * y + 1) * W8 + 2 * x + 1]};
            uint32_t at = 0, r = 0, g = 0, bl = 0;
            for (uint32_t v : c) {
                const uint32_t al = v >> 24;
                at += al; r += (v & 255) * al; g += (v >> 8 & 255) * al; bl += (v >> 16 & 255) * al;
            }
            if (!at) continue;
            dst[(size_t)y * W4 + x] = (r / at) | (g / at) << 8 | (bl / at) << 16 | ((at + 2) / 4) << 24;
        }
}

}  // namespace pixscale
