// (26 Dec 2026) The renderer's check of itself (gpu_selftest.h). A player's AMD card on D3D12 drew a black picture with
// sound and the Esc menu working: the shaders' structured buffers over SDL's raw views (fixed in the shaders), a fault the
// developer's card forgave. This frame is drawn by both renderers before the window shows, so a card or driver that
// draws something else is found at once and the other graphics driver taken.
//
// At 1x the GPU must equal the CPU reference dot for dot (the replay's gate, runtime/video/gpu/gpucmp.cpp). Above 1x the
// edges of shapes fall between 1x dots, so only the middle of every 1x dot whose 3 x 3 neighbours have its colour is
// compared (the flat insides of the shapes, the back screen, the bitmap's blocks); that covers the passes only used above
// 1x (vdp2_prep.hlsl).
#include "gpu_selftest.h"
#include "gpu_renderer.h"
#include "../ref/vdp_snapshot.h"
#include "../ref/vdp1_ref.h"
#include "../ref/vdp2_ref.h"
#include <SDL3/SDL.h>
#include <algorithm>
#include <cstdio>
#include <set>

namespace gpucheck {
using vdpgpu::GpuRenderer;
using vdpgpu::RenderOptions;
using vdpgpu::FrameInfo;
using vdpref::u8;
using vdpref::u16;
using vdpref::u32;
using vdpref::s32;

static void put16(std::vector<u8> &m, u32 a, u16 v) { m[a] = (u8)(v >> 8); m[a + 1] = (u8)v; }
static u16 rgb(int r, int g, int b) { return (u16)(0x8000 | (b & 31) << 10 | (g & 31) << 5 | (r & 31)); }

void make_frame(vdpref::VdpSnapshot &s)
{
    s.vdp1_vram.assign(0x80000, 0);
    s.vdp2_vram.assign(0x80000, 0);
    s.cram.assign(0x1000, 0);
    s.vdp2_regs.assign(0x200, 0);
    s.vdp1_fb.clear();
    s.fb_draw = 0;
    std::vector<u8> &m = s.vdp1_vram;
    // an RGB texture at 0x10000: 32 x 32 dots in 8 x 8 blocks of one colour
    for (int y = 0; y < 32; y++)
        for (int x = 0; x < 32; x++) put16(m, 0x10000 + (u32)(y * 32 + x) * 2, rgb(4 + (x / 8) * 8, 4 + (y / 8) * 8, 20));
    // an 8-bit texture at 0x14000 (colour bank: colour RAM 0x10-0x1F), 16 x 16 dots in 4 x 4 blocks
    for (int y = 0; y < 16; y++)
        for (int x = 0; x < 16; x++) m[0x14000 + y * 16 + x] = (u8)(0x10 + (y / 4) * 4 + x / 4);
    // a Gouraud table at 0x8000 (the four corners' offsets, 16 = none)
    put16(m, 0x8000, rgb(31, 16, 16)); put16(m, 0x8002, rgb(16, 31, 16)); put16(m, 0x8004, rgb(16, 16, 31)); put16(m, 0x8006, rgb(8, 8, 8));
    u32 a = 0;
    auto cmd = [&](u16 ctrl, u16 pmod, u16 colr, u16 srca, u16 size, std::initializer_list<s32> v, u16 grda) {
        put16(m, a, ctrl); put16(m, a + 2, 0); put16(m, a + 4, pmod); put16(m, a + 6, colr); put16(m, a + 8, srca);
        put16(m, a + 10, size);
        int i = 0;
        for (s32 c : v) put16(m, a + 12 + 2 * i++, (u16)c);
        put16(m, a + 0x1C, grda);
        a += 32;
    };
    cmd(0x0009, 0, 0, 0, 0, {0, 0, 0, 0, 319, 223, 0, 0}, 0);                          // system clip
    cmd(0x000A, 0, 0, 0, 0, {0, 0, 0, 0, 0, 0, 0, 0}, 0);                              // local coordinates
    cmd(0x0004, 0x00C0, rgb(31, 4, 4), 0, 0, {24, 20, 150, 20, 150, 110, 24, 110}, 0); // polygon
    cmd(0x0004, 0x00C4, rgb(16, 16, 16), 0, 0, {30, 130, 150, 130, 150, 200, 30, 200}, 0x8000 / 8);   // Gouraud polygon
    cmd(0x0000, 0x00A8, 0, 0x10000 / 8, 0x0420, {180, 30, 0, 0, 0, 0, 0, 0}, 0);       // RGB sprite, 32 x 32
    cmd(0x0001, 0x00A8, 0, 0x10000 / 8, 0x0420, {200, 120, 0, 0, 263, 183, 0, 0}, 0);  // the same, scaled to 64 x 64
    cmd(0x0000, 0x00A0, 0, 0x14000 / 8, 0x0210, {110, 40, 0, 0, 0, 0, 0, 0}, 0);       // palette sprite (8 bits, bank 0)
    cmd(0x0006, 0x00C0, rgb(4, 31, 4), 0, 0, {170, 8, 310, 26, 0, 0, 0, 0}, 0);        // line
    cmd(0x0005, 0x00C0, rgb(31, 31, 4), 0, 0, {10, 212, 310, 212, 310, 219, 10, 219}, 0);   // polyline
    put16(m, a, 0x8000);                                                               // end of the list
    s.v1 = vdpref::Vdp1Regs();
    s.v1.ewdr = rgb(3, 3, 8);
    s.v1.ewlr = 0;
    s.v1.ewrr = (u16)(20 << 9 | 223);              // the erase window: the left half
    // colour RAM (RGB 5:5:5, 1024 colours): 0x10-0x1F for the palette sprite
    for (int i = 0; i < 16; i++) put16(s.cram, (u32)(0x10 + i) * 2, rgb(31 - i, 8 + i, (i * 5) & 31));
    // VDP2
    std::vector<u8> &r = s.vdp2_regs;
    put16(r, 0x000, 0x8000);                       // TVMD: display on, 320 x 224
    put16(r, 0x020, 0x0001);                       // BGON: NBG0
    put16(r, 0x028, 0x0032);                       // CHCTLA: NBG0 a bitmap, 512 x 256, RGB 32K
    put16(r, 0x03C, 0x0001);                       // MPOFN: NBG0's bitmap at 0x20000
    put16(r, 0x078, 0x0001);                       // ZMXIN0: zoom 1
    put16(r, 0x07C, 0x0001);                       // ZMYIN0
    for (u32 c = 0x010; c <= 0x01E; c += 2) put16(r, c, 0x4444);   // CYCA0-CYCB1: NBG0's bitmap reads
    put16(r, 0x0AC, 0x0000);                       // BKTAU/BKTAL: the back screen's colour at VRAM 0
    put16(r, 0x0AE, 0x0000);
    put16(r, 0x0E0, 0x0020);                       // SPCTL: RGB and palette dots, sprite type 0
    put16(r, 0x0F0, 0x0006);                       // PRISA: sprite priority 6
    put16(r, 0x0F8, 0x0004);                       // PRINA: NBG0 priority 4 (under the sprites)
    put16(s.vdp2_vram, 0, rgb(2, 10, 18));          // the back screen's colour
    for (int y = 150; y < 210; y++)                 // NBG0: 200 x 60 dots in 8 x 8 blocks; transparent elsewhere
        for (int x = 100; x < 300; x++)
            put16(s.vdp2_vram, 0x20000 + (u32)(y * 512 + x) * 2, rgb(((x / 8) * 5) & 31, 31 - ((y / 8) * 3 & 15), 6));
}

static bool frame(GpuRenderer &g, const vdpref::VdpSnapshot &s, int scale, std::vector<u16> *fb, std::vector<u8> &pic)
{
    RenderOptions o;
    o.scale = scale;
    FrameInfo fi;
    SDL_GPUCommandBuffer *cmd = SDL_AcquireGPUCommandBuffer(g.device());
    if (!cmd) return false;
    if (!g.render(cmd, s, o, &fi)) { SDL_CancelGPUCommandBuffer(cmd); return false; }
    SDL_GPUFence *f = SDL_SubmitGPUCommandBufferAndAcquireFence(cmd);
    if (!f) return false;
    SDL_WaitForGPUFences(g.device(), true, &f, 1);
    SDL_ReleaseGPUFence(g.device(), f);
    if (fb) {
        int w = 0, h = 0;
        if (!g.read_fb(*fb, w, h) || w != 512 || h != 256) return false;
    }
    return g.read_output(pic);
}

Result run(GpuRenderer &g, int scale)
{
    Result R;
    vdpref::VdpSnapshot s;
    make_frame(s);
    std::vector<u16> cfb(512 * 256, 0), gfb;
    vdpref::Vdp1Ref r1;
    r1.draw_frame(s, cfb.data());
    vdpref::Vdp2Ref r2;
    r2.compose(s, cfb.data(), R.cpu_pic);
    R.w = r2.width; R.h = r2.height;
    std::set<u32> cols;
    for (size_t i = 0; i + 2 < R.cpu_pic.size(); i += 3) cols.insert((u32)R.cpu_pic[i] << 16 | R.cpu_pic[i + 1] << 8 | R.cpu_pic[i + 2]);
    R.colours = (int)cols.size();
    char line[400];
    if (!frame(g, s, 1, &gfb, R.gpu_pic)) {
        R.report = std::string("the GPU's 1x frame failed: ") + SDL_GetError();
        return R;
    }
    R.fb_diff = 0;
    for (size_t i = 0; i < cfb.size() && i < gfb.size(); i++) R.fb_diff += cfb[i] != gfb[i];
    if (gfb.size() != cfb.size()) R.fb_diff = (long)cfb.size();
    R.pic_diff = 0;
    if (R.gpu_pic.size() != R.cpu_pic.size() || g.out_w != R.w || g.out_h != R.h) R.pic_diff = (long)R.w * R.h;
    else
        for (size_t i = 0; i + 2 < R.cpu_pic.size(); i += 3)
            R.pic_diff += R.cpu_pic[i] != R.gpu_pic[i] || R.cpu_pic[i + 1] != R.gpu_pic[i + 1] || R.cpu_pic[i + 2] != R.gpu_pic[i + 2];
    R.nx_diff = 0;
    if (scale > 1) {
        if (!frame(g, s, scale, nullptr, R.gpu_nx)) {
            R.report = std::string("the GPU's ") + std::to_string(scale) + "x frame failed: " + SDL_GetError();
            return R;
        }
        R.nx_w = g.out_w; R.nx_h = g.out_h;
        if (R.nx_w != R.w * scale || R.nx_h != R.h * scale || R.gpu_nx.size() != (size_t)R.nx_w * R.nx_h * 3) R.nx_diff = (long)R.w * R.h;
        else {
            auto px = [&](int x, int y) { const u8 *p = &R.cpu_pic[((size_t)y * R.w + x) * 3]; return (u32)p[0] << 16 | p[1] << 8 | p[2]; };
            for (int y = 1; y + 1 < R.h; y++)
                for (int x = 1; x + 1 < R.w; x++) {
                    u32 c = px(x, y);
                    bool flat = true;
                    for (int dy = -1; dy <= 1 && flat; dy++)
                        for (int dx = -1; dx <= 1 && flat; dx++) flat = px(x + dx, y + dy) == c;
                    if (!flat) continue;
                    R.nx_dots++;
                    const u8 *q = &R.gpu_nx[((size_t)(y * scale + scale / 2) * R.nx_w + (size_t)(x * scale + scale / 2)) * 3];
                    R.nx_diff += ((u32)q[0] << 16 | q[1] << 8 | q[2]) != c;
                }
        }
    }
    R.ok = R.fb_diff == 0 && R.pic_diff == 0 && R.nx_diff == 0 && R.colours >= 8;
    if (scale > 1)
        snprintf(line, sizeof line, "1x: frame buffer %ld dots differ, picture %ld of %d; %dx: %ld of %ld sampled dots differ; %d colours",
                 R.fb_diff, R.pic_diff, R.w * R.h, scale, R.nx_diff, R.nx_dots, R.colours);
    else
        snprintf(line, sizeof line, "1x: frame buffer %ld dots differ, picture %ld of %d; %d colours", R.fb_diff, R.pic_diff, R.w * R.h,
                 R.colours);
    R.report = line;
    return R;
}

}  // namespace gpucheck
