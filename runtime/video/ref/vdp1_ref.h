// CPU reference VDP1: runs the command list in VDP1 VRAM into a framebuffer (512 x 256, 16-bit pixels, host order).
// Written from the hardware's documented behaviour and checked against Beetle's framebuffers (docs in
// Work/sf3pc/vdp_ref_report.md); the drawing model's open choices are fields of Vdp1Options so a measurement can
// pick between them.
#pragma once
#include "vdp_snapshot.h"

namespace vdpref {

struct Vdp1Options {
    // The defaults are the choices measured against Beetle's framebuffers over 65 snapshots (Work/sf3pc/vdp_ref_report.md);
    // the other values stay for calibration runs (vdpreplay options, tools/vdp1_sweep.py).
    bool line_aa = true;        // quads' scan lines get a gap-filling dot on diagonal steps
    int coord_bits = 13;        // vertex coordinates are sign-extended from this many bits
    int tex_mode = 7;           // texel column of dot j of n + 1 along a line: nearest of j * (w - 1) / n, halves down (tstep)
    int texv_mode = 1;          // texel row of line i of n + 1: nearest of i * (h - 1) / n, halves up
    int gouraud_mode = 1;       // Gouraud: nearest value at each edge step, then at each dot (glerp)
    int edge_mode = 0;          // edge points: nearest, halves away from zero
    // the gap-filling dot, per direction class (bit (x major) * 4 + (x step > 0) * 2 + (y step > 0) set: along the minor
    // axis first). 105: the dot goes to (x + sx, y) when the x and y steps have the same sign, to (x, y + sy) when they
    // differ, whichever axis is the major one
    int aa_mask = 105;
    int ec_mode = 1;            // end codes on a line: the second distinct end-code texel ends it (0: count dots, 2: never)
    int hss_mode = 5;           // high-speed shrink on a shrinking line: the even (FBCR EOS: odd) texels as a half-width texture
    int hss_thr = 0;            // a line shrinks when n + 1 + hss_thr < width
    int flip_mode = 1;          // bit 0: a horizontally flipped line steps the texture from its far end (bit 1: rows too; worse)
    int hss_ec = 0;             // with high-speed shrink: 1 end codes end no line, 2 end codes are ordinary texels (the manual
                                // says they are ignored; no measured frame meets one, so left off)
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
