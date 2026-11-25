// CPU reference VDP1: runs the command list in VDP1 VRAM into a framebuffer (512 x 256, 16-bit pixels, host order).
// Written from the hardware's documented behaviour and checked against Beetle's framebuffers (docs in
// Work/sf3pc/vdp_ref_report.md); the drawing model's open choices are fields of Vdp1Options so a measurement can
// pick between them.
#pragma once
#include "vdp_snapshot.h"

namespace vdpref {

struct Vdp1Options {
    bool line_aa = true;        // quads' scan lines get the extra pixel on diagonal steps (no gaps between lines)
    int coord_bits = 13;        // vertex coordinates are sign-extended from this many bits
    int tex_mode = 7;           // texture column stepping along a line (measured: 7; the others are calibration choices, tstep)
    int gouraud_mode = 1;       // Gouraud interpolation rounding (measured: 1 = nearest; glerp)
    int edge_mode = 0;          // edge point rounding (quad)
    int aa_mode = 0;            // where the gap-filling dot of a diagonal step goes (0: along the major axis first)
    int texv_mode = 7;          // texture row stepping over the lines (measured: 7)
    int hss_mode = 1;           // high-speed shrink: 0 off, 1 dots at even/odd u when a line shrinks, 2 also v, 3 always
};

struct Vdp1Stats {
    int commands = 0, drawn = 0, skipped_bad = 0;
    int by_type[16] = {};
    long long pixels = 0;
};

class Vdp1Ref {
public:
    Vdp1Options opt;
    Vdp1Stats stats;
    // fb: 512 * 256 pixels; erased (EWDR over the erase window) and then drawn into
    void draw_frame(const VdpSnapshot &s, u16 *fb);
    // optional: the index (in list order) of the command that last wrote each pixel, -1 for none
    std::vector<int> *owner = nullptr;
    std::vector<u32> cmd_addr;      // address of each command in list order (filled by draw_frame)
    // calibration: every dot the command at this address writes (x, y, u, v, value written, Gouraud value)
    u32 debug_cmd = 0xFFFFFFFF;
    struct DebugDot { int x, y, u, v; u16 out; u32 g; int line, dot, lines, dots; };
    std::vector<DebugDot> debug_dots;

private:
    const u8 *vram = nullptr;
    u16 *fb = nullptr;
    s32 sys_x1 = 0, sys_y1 = 0;                 // system clip: 0..x1, 0..y1
    s32 usr_x0 = 0, usr_y0 = 0, usr_x1 = 0, usr_y1 = 0;
    s32 loc_x = 0, loc_y = 0;
    // the command being drawn
    u16 ctrl = 0, pmod = 0, colr = 0, srca = 0, size = 0, grda = 0;
    int tex_w = 0, tex_h = 0;
    bool textured = false;
    u16 gouraud[4] = {};
    int cur_u = 0, cur_v = 0, cur_line = 0, cur_dot = 0, cur_lines = 0, cur_dots = 0;
    int eos = 0;

    u16 rd16(u32 a) const { return be16(vram + (a & 0x7FFFE)); }
    s32 coord(const u8 *c, int off) const;
    void erase(const VdpSnapshot &s);
    void command(const u8 *c);
    // texel at (u, v): returns false when transparent; *end set on an end code
    bool texel(int u, int v, u16 &out, bool &end) const;
    void plot(s32 x, s32 y, u16 colour, u32 g);
    void quad(s32 xa, s32 ya, s32 xb, s32 yb, s32 xc, s32 yc, s32 xd, s32 yd);
    void line(s32 x0, s32 y0, s32 x1, s32 y1, int v, bool aa, u32 g0, u32 g1, bool textured_line);
    void normal_sprite(s32 x, s32 y);
};

}  // namespace vdpref
