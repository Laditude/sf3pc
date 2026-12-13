// VDP1's two frame buffers as the CPU sees them: the 1x frame-buffer shadow (docs/ARCHITECTURE.md, Renderer).
//
// The renderers draw VDP1 from its command list at any internal resolution, so nothing draws into the Saturn's frame
// buffer here. What the game itself reads there is what it wrote: 1ST keeps data in the parts of both buffers that
// VDP1 never draws or erases (s1st_fb_copy, 0x06011740: dots 320-511 of every line; X007 parks 96 KB of work RAM
// there across a combat scene) and tells the buffers apart by a word it writes into each (0xFB00 / 0xFB01 at
// 0x25CBC408, line 241: s1st_11718, read by the copy's job 0x060119B8 to know which buffer the CPU sees). Those are
// the game's only frame-buffer reads (the C and 1ST's literal pools searched; rpolish report). On the Saturn the CPU
// reaches the buffer VDP1 draws into, and the two change places at each frame change; so the Saturn memory at
// 0x25C80000 holds the CPU's buffer, the other one is kept here, and at each change the two swap (256 KB, about
// 20 microseconds) and the erase the hardware made is applied: EWDR over the erase window, within the displayed area
// only (VDP1 erases the buffer on screen as it is scanned out: lines past the display and dots past its width keep
// their data, measured in the Beetle states: the survey's frame-buffer section). The dots VDP1 draws are not in the
// shadow: no read of the game's reaches them, and the CPU reference (runtime/video/ref) could fill them in at 1x if
// one ever does.
//
// A frame-buffer change happens at a V-blank-in: at every one in one-cycle mode (FBCR's FCM clear), else at the one
// after a write of FBCR with FCM and FCT set (SGL writes 3 at the V-blank-out before the change, 2 at the others).
// io.cpp calls vdp1fb_reg_write for each VDP1 register write and vdp1fb_vblank_in at each V-blank-in; the window's
// VDP1 latch (runtime/app/video_latch.cpp) takes the same decision from vdp1fb_changed.
#include "sat.h"
#include "snapshot.h"
#include <algorithm>
#include <cstdlib>
#include <cstring>
#include <cstdio>

namespace {
const u32 FB = 0x25C80000, FB_SIZE = 0x40000;      // one buffer: 512 x 256 dots of 16 bits
u8 g_other[FB_SIZE];                                // the buffer the CPU doesn't see (on screen)
bool g_pending;                                     // FBCR written with FCM and FCT set
bool g_changed;                                     // the last V-blank-in changed buffers
int g_draw;                                         // which of the hardware's two buffers the CPU sees (0 / 1)
u32 g_changes;
}  // namespace

void vdp1fb_reg_write(u32 off, u16 v)
{
    if (off == 2 && (v & 3) == 3) g_pending = true;
}

bool vdp1fb_changed(void) { return g_changed; }
int vdp1fb_draw_index(void) { return g_draw; }
u32 vdp1fb_change_count(void) { return g_changes; }

// buffer k of the hardware's two (0 / 1) as the CPU last left it (the snapshot's V1FB)
const u8 *vdp1fb_buffer(int k) { return k == g_draw ? sat_ptr(FB) : g_other; }

void vdp1fb_vblank_in(void)
{
    u16 fbcr = rd16(0x25D00002);
    g_changed = !(fbcr & 2) || g_pending;
    g_pending = false;
    if (!g_changed) return;
    g_changes++;
    g_draw ^= 1;
    u8 *cpu = sat_ptr(FB);
    std::swap_ranges(cpu, cpu + FB_SIZE, g_other);
    // the erase the buffer had while it was on screen: EWLR (x1 / 8 in 14-9, y1 in 8-0), EWRR (x3 / 8 in 15-9, y3 in
    // 8-0), dots x1 to x3 - 1 of lines y1 to y3, as far as the display reaches (16-bit buffer)
    u16 tvmd = rd16(0x25F80000), ewdr = rd16(0x25D00006), ewlr = rd16(0x25D00008), ewrr = rd16(0x25D0000A);
    static const int ws[] = {320, 352, 640, 704, 320, 352, 640, 704};
    static const int hs[] = {224, 240, 256, 256};
    int dw = std::min(ws[tvmd & 7], 512), dh = std::min(hs[(tvmd >> 4) & 3], 256);
    int x1 = ((ewlr >> 9) & 0x3F) * 8, y1 = ewlr & 0x1FF, x3 = ((ewrr >> 9) & 0x7F) * 8, y3 = ewrr & 0x1FF;
    int xe = std::min(x3, dw), ye = std::min(y3 + 1, dh);
    for (int y = y1; y < ye; y++)
        for (int x = x1; x < xe; x++) { cpu[(y * 512 + x) * 2] = (u8)(ewdr >> 8); cpu[(y * 512 + x) * 2 + 1] = (u8)ewdr; }
}

// (PC saves, snapshot.cpp) the frame buffer the CPU doesn't see and which one it does
void vdp1fb_snap(SnapIO &io) { io.arr(g_other); io.v(g_pending); io.v(g_changed); io.v(g_draw); }
