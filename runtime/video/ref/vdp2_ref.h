// CPU reference VDP2: composes a frame (RGB, 8 bits per channel) from VDP2's VRAM, colour RAM and registers and a
// VDP1 framebuffer (the sprite layer). Normal scroll screens NBG0-3 (cells and bitmaps, line scroll tables on NBG0/1),
// the rotation screen RBG0 (parameters A/B and their switching by coefficient, coefficient tables, bitmap or cells),
// priorities incl. special priority, colour calculation (ratio, add, special modes, extended, line colour insertion),
// colour offset, shadow, the back screen, windows (rectangles, line tables, sprite window). Not yet: vertical cell
// scroll, mosaic, RBG1, the rotation parameter window, hi-res and interlaced modes, 8-bit framebuffer sprite types.
#pragma once
#include "vdp_snapshot.h"

namespace vdpref {

struct Vdp2Options {
    int ratio_top_weight = 0;   // 0 (measured): ratio r gives the top (31 - r) / 32 and the second (r + 1) / 32
    bool rbg0 = true;           // false: the rotation screen stays transparent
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
