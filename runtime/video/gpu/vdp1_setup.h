// CPU side of the GPU VDP1: runs the command list (jumps, calls, skips, local coordinates, clipping commands) the way
// the CPU reference does and turns each drawing command into a record for the shaders (gpu_shared.h), already at the
// internal resolution; bins the records into TILE x TILE tiles by bounding box and lists the scan lines that need the
// end-code pass. The drawing itself (every dot) happens on the GPU.
#pragma once
#include "../ref/vdp_snapshot.h"
#include <cstdint>
#include <vector>

namespace vdpgpu {

struct Vdp1SetupOptions {
    int scale = 1;          // internal resolution multiplier (1-8)
    int disp_w = 320, disp_h = 240;   // the display area VDP2 reads (above 1x only that much is drawn)
    bool filter = false;    // bilinear filtering of RGB textures
};

struct Vdp1Frame {
    int scale = 1;
    int area_w = 512, area_h = 256;     // framebuffer dots drawn (row stride area_w)
    int tile = 16;                      // tile size (TILE)
    int tiles_x = 0, tiles_y = 0;
    std::vector<uint32_t> cmds;         // CMD_WORDS per command
    std::vector<uint32_t> tile_ranges;  // per tile: first entry in tile_cmds, count
    std::vector<uint32_t> tile_cmds;
    std::vector<uint32_t> ec_line_cmd;  // per end-code table entry: its command
    uint32_t er_x0 = 0, er_x1 = 0, er_y0 = 0, er_y1 = 0, ewdr = 0;   // erase window (internal resolution)
    uint32_t eos = 0;
    int list_commands = 0;              // commands the list ran (all kinds)
    bool has_mesh = false;              // a drawn command uses mesh
};

void vdp1_setup(const vdpref::VdpSnapshot &s, const Vdp1SetupOptions &o, Vdp1Frame &f);

}  // namespace vdpgpu
