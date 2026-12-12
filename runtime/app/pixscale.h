// Pixel-art smoothing for the icon pack (12 Dec 2026, the owner: "the animated selection icons ... can we apply the same smoothing to
// their whites and also their gradient backgrounds as we have the text?"). MMPX (Morgan McGuire and Mara Gagiu, "MMPX Style-Preserving
// Pixel-Art Magnification", JCGT 2021): a 2x magnifier that keeps the art's own colours and rounds its diagonals and curves. smooth4
// runs it three times (8x) and averages each 2x2 block down to 4x, so the edges get partial coverage (alpha) and blended colours, as the
// smooth font's glyphs have.
#pragma once
#include <cstdint>
#include <vector>

namespace pixscale {

// one MMPX pass: src (w x h, RGBA as R | G << 8 | B << 16 | A << 24) -> dst (2w x 2h)
void mmpx2(const uint32_t *src, int w, int h, std::vector<uint32_t> &dst);
// 4x: three MMPX passes, then a 2x2 average weighted by alpha (colour) and plain (alpha)
void smooth4(const uint32_t *src, int w, int h, std::vector<uint32_t> &dst);

}  // namespace pixscale
