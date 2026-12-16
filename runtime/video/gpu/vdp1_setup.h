// CPU side of the GPU VDP1: runs the command list (jumps, calls, skips, local coordinates, clipping commands) the way
// the CPU reference does and turns each drawing command into a record for the shaders (gpu_shared.h), already at the
// internal resolution; bins the records into TILE x TILE tiles by bounding box and lists the scan lines that need the
// end-code pass. The drawing itself (every dot) happens on the GPU.
#pragma once
#include "../ref/vdp_snapshot.h"
#include "../enhanced/fpoly.h"
#include <cstdint>
#include <functional>
#include <map>
#include <vector>

namespace vdpgpu {

struct Vdp1SetupOptions {
    int scale = 1;          // internal resolution multiplier (1-8)
    int disp_w = 320, disp_h = 240;   // the display area VDP2 reads (above 1x only that much is drawn)
    bool filter = false;    // bilinear filtering of RGB textures
    bool snap_1x = true;    // above 1x: a non-rectangular quad's scan lines run between the 1x quad's end points (F_SNAP; VDPGPU_SNAP1X=0 turns it off)
    bool side_fat = true;   // above 1x: the side edges too (F_SIDEFAT; VDPGPU_SIDEFAT=0 turns it off)
    int tex_1x_all = 0;     // 1: also enlarged textures (VDPGPU_TEX1X=2)
    bool tex_1x = true;     // above 1x: textures the 1x picture shrinks take the texel the 1x dot takes (F_TEX1X; VDPGPU_TEX1X=0 turns it off)
    bool use_cls = true;    // the command classes of the snapshot (VdpSnapshot::cmd_cls) apply: filtering and the 1x texel rule by where a command comes from (docs/SGL_PATH.md 9.17; VDPGPU_CLS=0 ignores them, for comparisons)
    bool edge_fat = true;   // above 1x: the edge lines of opaque non-rectangular quads cover whole 1x dots (F_EDGEFAT; the environment variable VDPGPU_EDGEFAT=0 turns it off, for comparisons)
    // the replay's test oracles only (the emulator's VRAM timing, vdpreplay --pick-vram-split/--pick-vram-cmd/--max-cmds):
    // extra VDP1 VRAM copies; per command address, the copy (1-based) its words and data come from, or (second = true)
    // only its data (texture, colour table, Gouraud table); the commands drawn before the list is cut off
    std::vector<const uint8_t *> vram_copies;
    std::map<uint32_t, std::pair<int, bool>> cmd_copy;
    int max_cmds = 1 << 30;
    // SG4b: the float polygons the list's marker commands (command type 12, polygon number in bytes 0x1E-0x1F) stand for
    // (enhanced.h `build_list`; docs/SGL_PATH.md section 9.8). Null: markers draw nothing.
    const enh::FPoly *fpolys = nullptr;
    uint32_t nfpolys = 0;
    // SG4c: perspective-correct mapping of the textured float polygons whose corners are coplanar (record flag F_PERSP); per polygon
    // the HD texture table slot + 1 (FQ_HD; null or 0: the texture is read from VRAM)
    bool persp = false;
    const uint32_t *fpoly_slot = nullptr;
    // SG4d: HD textures for the exact path's textured commands (sprites, distorted sprites): called with a command's 32 bytes (as
    // the list holds them), returns the HD texture table slot + 1 of its image (0: none). Null: none.
    std::function<uint32_t(const uint8_t *)> cmd_hd;
    // (16 Dec 2026, W0 A) the PC's widescreen: the dots added on each side of the 4:3 picture (1x, the display's own dots; 0: the
    // Saturn's framebuffer). Every command is drawn that much to the right (the framebuffer's x 0 is the screen's -wide_pad), the
    // system clip reaches 2 x wide_pad further, a user clip's x is read as a signed 16-bit value (SGL's window: x0 = -pad, the
    // game's sgl_slv_window) and the erase covers the framebuffer's whole width
    int wide_pad = 0;
};

struct Vdp1Frame {
    int scale = 1;
    int area_w = 512, area_h = 256;     // framebuffer dots drawn (row stride area_w)
    int tile = 16;                      // tile size (TILE)
    int tiles_x = 0, tiles_y = 0;
    std::vector<uint32_t> cmds;         // CMD_WORDS per command
    std::vector<uint32_t> tile_ranges;  // per tile: first entry in tile_cmds, count
    std::vector<uint32_t> tile_cmds;
    std::vector<uint32_t> tile_list;    // the tiles with commands (the rasteriser's workgroups; vdp1_fill erases the rest)
    std::vector<uint32_t> ec_line_cmd;  // per end-code table entry: its command
    std::vector<uint32_t> line_base;    // per record: its first scan line in the line records (vdp1_lines.hlsl); + total
    uint32_t er_x0 = 0, er_x1 = 0, er_y0 = 0, er_y1 = 0, ewdr = 0;   // erase window (internal resolution)
    uint32_t eos = 0;
    int list_commands = 0;              // commands the list ran (all kinds)
    bool has_mesh = false;              // a drawn command uses mesh
    int n_fquad = 0, n_fquad_tex = 0, n_persp = 0, n_hd = 0, n_hd_cmd = 0;   // SG4c: float polygons made; textured ones; with the perspective mapping; with an HD image; SG4d: exact records with one
};

void vdp1_setup(const vdpref::VdpSnapshot &s, const Vdp1SetupOptions &o, Vdp1Frame &f);

}  // namespace vdpgpu
