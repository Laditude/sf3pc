// CPU side of the GPU VDP2: decodes the registers into frame constants and precomputes the per-line parameters
// (scroll and line scroll, line windows, back screen and line colour, rotation per line) the way the CPU reference
// (runtime/video/ref/vdp2_ref.cpp) does, so the compose shader only works per dot.
#pragma once
#include "../ref/vdp_snapshot.h"
#include <cstdint>
#include <vector>

namespace vdpgpu {

struct Vdp2Frame {
    int width = 320, height = 224;      // the 1x frame
    bool display_on = false;
    std::vector<uint32_t> fc;           // FC_WORDS frame constants
    std::vector<uint32_t> lines;        // LP_WORDS per line
};

void vdp2_setup(const vdpref::VdpSnapshot &s, Vdp2Frame &f);

}  // namespace vdpgpu
