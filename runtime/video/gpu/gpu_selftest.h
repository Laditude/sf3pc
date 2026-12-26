// (26 Dec 2026) The renderer's check of itself: a known frame (made here, not a state the game made) drawn by the GPU renderer
// and by the CPU reference (runtime/video/ref), compared. The game runs it before its window shows and takes the other
// graphics driver when it fails (runtime/app/frontend.cpp gpu_open); vdpgpu --selftest runs it on its own.
#pragma once
#include <string>
#include <vector>
#include <cstdint>

namespace vdpgpu { class GpuRenderer; }
namespace vdpref { struct VdpSnapshot; }

namespace gpucheck {

// the test frame: VDP1 a polygon, a line, a polyline, a Gouraud polygon, an RGB sprite at its own size and scaled 2x, a
// palette sprite (colour RAM), the erase window over part of the frame buffer; VDP2 the back screen's colour and an RGB
// bitmap on NBG0 under the sprites
void make_frame(vdpref::VdpSnapshot &s);

struct Result {
    bool ok = false;
    long fb_diff = -1, pic_diff = -1;     // 1x: the VDP1 frame buffer's dots and the picture's dots that differ from the CPU's
    long nx_diff = -1, nx_dots = 0;       // at the scale asked (above 1x): sampled dots that differ, of those sampled
    int colours = 0;                      // distinct colours in the CPU's picture (the frame is not one colour)
    std::string report;                   // one line
    std::vector<uint8_t> cpu_pic, gpu_pic, gpu_nx;   // the pictures (RGB), for vdpgpu --selftest --out
    int w = 0, h = 0, nx_w = 0, nx_h = 0;
};

// draws the frame at 1x and (scale above 1) at scale, compares; ok when nothing differs
Result run(vdpgpu::GpuRenderer &g, int scale);

}  // namespace gpucheck
