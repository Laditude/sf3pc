// A float polygon as the GPU renderer takes it (docs/SGL_PATH.md section 9.8, SG4b): four screen vertices in dots from the
// window centre (VDP1's local origin), unrounded, in the order of the command record the polygon replaces (corner A, B, C, D;
// the texture runs A -> B across and A -> D down, as VDP1's lines do), and 1 / w of each vertex (the perspective term, kept
// for the perspective-correct mapping, a later switch). The command's attributes (flip bits, CMDPMOD, CMDCOLR, texture,
// Gouraud table) stay in the list's marker command (enhanced.h `build_list`).
#pragma once

namespace enh {

struct FPoly {
    float x[4], y[4];
    float invw[4];
    unsigned char seam = 0;     // cover the dots a fraction outside the edges (Entry::seam, docs/SGL_PATH.md 9.23)
};

}  // namespace enh
