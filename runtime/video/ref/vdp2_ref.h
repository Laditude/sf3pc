// CPU reference VDP2: composes a frame (RGB, 8 bits per channel) from VDP2's VRAM, colour RAM and registers and a
// VDP1 framebuffer (the sprite layer). Normal scroll screens NBG0-3 (cells and bitmaps), the rotation screen RBG0
// (parameter A/B, coefficient tables, bitmap or cells), priorities, colour calculation, colour offset, shadow, the back
// screen, rectangle windows. Not yet: line/vertical-cell scroll tables, line colour screen, mosaic, extended colour
// calculation, line windows, RBG1, hi-res/interlace modes (see the report).
#pragma once
#include "vdp_snapshot.h"

namespace vdpref {

struct Vdp2Options {
    int ratio_top_weight = 0;   // 0: top gets (32 - r)/32... measured choice, see vdp2_ref.cpp
    bool rbg0 = true;           // false: the rotation screen stays transparent (the stub of round 1)
    int probe_x = -1, probe_y = -1;   // print the layers at one pixel (stderr)
    bool line_y_absolute = true;      // vertical line scroll: the table gives the line's offset from the register value
};

class Vdp2Ref {
public:
    Vdp2Options opt;
    int width = 320, height = 224;
    // sprite_fb: 512 x 256 16-bit pixels (host order); out: width * height * 3
    void compose(const VdpSnapshot &s, const u16 *sprite_fb, std::vector<u8> &out);
    // the frame size the registers select
    static void frame_size(const VdpSnapshot &s, int &w, int &h);
};

}  // namespace vdpref
