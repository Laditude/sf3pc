// CPU reference VDP1: runs the command list in VDP1 VRAM into a framebuffer (512 x 256, 16-bit pixels, host order).
// Every drawing rule was measured against Beetle's framebuffers (65 snapshots; the rules are listed in
// runtime/video/ref/README.md, "VDP1 rules as measured", and in comments in vdp1_ref.cpp). The GPU path implements the
// same rules.
#pragma once
#include "vdp_snapshot.h"
#include <map>

namespace vdpref {

struct Vdp1Options {
    int coord_bits = 13;        // vertex coordinates are sign-extended from this many bits
    // End codes under high-speed shrink: 0 as without it (the second end code ends the line), 1 they end no line,
    // 2 they are ordinary texels. The manual says they are ignored; no captured frame can tell (in 356 states no
    // high-speed-shrink command with end codes on has an opaque texel after two end codes in a row), so 0.
    int hss_ec = 0;
};

// The stepping rule every texel column, texel row and Gouraud channel follows (vdp1_ref.cpp): the value 0..size-1 of
// point i of n + 1, and a value between a and b at point i of n.
int vdp1_step(int i, int n, int size);
int vdp1_ramp(int a, int b, int i, int n);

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
    // replay oracle only: per command address, another 512 KB VRAM copy its words, texture, colour table and Gouraud
    // table are read from (the list itself is walked in the snapshot's VRAM)
    std::map<u32, const u8 *> cmd_vram;
    std::map<u32, bool> cmd_vram_data;
    int max_cmds = 1 << 30;                 // replay oracle: commands drawn before the list is cut off      // those of cmd_vram whose words stay the snapshot's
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
    // texel at (u, v) as stored (no flips): returns false when transparent; *end set on an end code
    bool texel(int u, int v, u16 &out, bool &end) const;
    void plot(s32 x, s32 y, u16 colour, u32 g);
    void quad(s32 xa, s32 ya, s32 xb, s32 yb, s32 xc, s32 yc, s32 xd, s32 yd);
    void line(s32 x0, s32 y0, s32 x1, s32 y1, int v, bool quad_line, u32 g0, u32 g1);
    void normal_sprite(s32 x, s32 y);
};

}  // namespace vdpref
