// CPU side of the GPU VDP2: decodes the registers into frame constants and precomputes the per-line parameters
// (scroll and line scroll, line windows, back screen and line colour, rotation per line) the way the CPU reference
// (runtime/video/ref/vdp2_ref.cpp) does, so the compose shader only works per dot.
#pragma once
#include "../ref/vdp_snapshot.h"
#include <cstdint>
#include <vector>

namespace vdpgpu {

struct Vdp2Frame {
    int width = 320, height = 224;      // the 1x frame (the 4:3 picture)
    int pad = 0;                        // (W0 A) the widescreen's dots added on each side (1x): the frame drawn is width + 2 pad
                                        // wide, its column X the screen's x = X - pad
    bool display_on = false;
    std::vector<uint32_t> fc;           // FC_WORDS frame constants
    std::vector<uint32_t> lines;        // LP_WORDS per line
};

// wide_pad (W0 A): the dots added on each side in the 320- and 352-dot modes (the game's sf3_pc_wide_pad, at most 120); none in the
// 640-dot modes. With them, X003's line windows are read as signed spans and a rectangle window over the whole 4:3 width covers the
// sides too
void vdp2_setup(const vdpref::VdpSnapshot &s, Vdp2Frame &f, int wide_pad = 0);

// The layers texture filtering applies to (docs/SGL_PATH.md 9.17): bit n NBG n, bit 4 the rotation screen. Filtering is for the
// backgrounds and the 3D ground, not for the 2D layers (text, windows).
uint32_t vdp2_filter_layers(const std::vector<uint32_t> &fc);

}  // namespace vdpgpu
