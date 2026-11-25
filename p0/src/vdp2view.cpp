// The minimal VDP2 view of P0: colour RAM and VDP2 VRAM as a picture per frame (a .bmp), and the raw VRAM, colour RAM
// and registers beside it (frame_NNNN.vdp2: 512 KB VRAM, 4 KB colour RAM, 512 bytes of registers, the Saturn's byte
// order). The picture: colour RAM's entries as 8x8 swatches (64 per row), then the first 256 KB of VRAM as 8x8
// 4-bit cells (64 per row) in palette 0. The real VDP2 renderer (scroll planes, the rotation plane, priorities) is P1.
#include "sat.h"
#include <cstdio>
#include <vector>

static void rgb_of(u32 i, u8 *rgb)
{
    u32 mode = (rd16(0x25F8000E) >> 12) & 3;
    if (mode == 2) {
        u32 c = rd32(0x25F00000 + 4 * (i & 511));
        rgb[0] = (u8)c; rgb[1] = (u8)(c >> 8); rgb[2] = (u8)(c >> 16);          // B, G, R (as .bmp keeps them)
    } else {
        u32 c = rd16(0x25F00000 + 2 * (i & 2047));
        rgb[2] = (u8)((c & 31) << 3); rgb[1] = (u8)(((c >> 5) & 31) << 3); rgb[0] = (u8)(((c >> 10) & 31) << 3);
    }
}

void vdp2_dump(const char *dir, u32 frame)
{
    const int W = 512, H = 256 + 1024;
    std::vector<u8> px((size_t)W * H * 3, 0);
    for (int i = 0; i < 2048; i++) {
        u8 c[3];
        rgb_of((u32)i, c);
        int x0 = (i % 64) * 8, y0 = (i / 64) * 8;
        for (int y = 0; y < 8; y++)
            for (int x = 0; x < 8; x++) {
                u8 *p = &px[((size_t)(y0 + y) * W + x0 + x) * 3];
                p[0] = c[0]; p[1] = c[1]; p[2] = c[2];
            }
    }
    for (int cell = 0; cell < 8192; cell++) {
        int x0 = (cell % 64) * 8, y0 = 256 + (cell / 64) * 8;
        for (int y = 0; y < 8; y++)
            for (int x = 0; x < 8; x++) {
                u8 b = rd8(0x25E00000 + (u32)cell * 32 + (u32)y * 4 + (u32)x / 2);
                u32 ix = x & 1 ? b & 15 : b >> 4;
                u8 c[3];
                rgb_of(ix, c);
                u8 *p = &px[((size_t)(y0 + y) * W + x0 + x) * 3];
                p[0] = c[0]; p[1] = c[1]; p[2] = c[2];
            }
    }
    char path[600];
    snprintf(path, sizeof path, "%s/frame_%04u.bmp", dir, frame);
    FILE *f = fopen(path, "wb");
    if (!f) return;
    u32 row = W * 3, size = 54 + row * H;
    u8 hd[54] = {'B', 'M'};
    auto put = [&](int o, u32 v) { hd[o] = (u8)v; hd[o + 1] = (u8)(v >> 8); hd[o + 2] = (u8)(v >> 16); hd[o + 3] = (u8)(v >> 24); };
    put(2, size); put(10, 54); put(14, 40); put(18, W); put(22, (u32)-H); hd[26] = 1; hd[28] = 24; put(34, row * H);
    fwrite(hd, 1, 54, f);
    fwrite(px.data(), 1, px.size(), f);
    fclose(f);
    snprintf(path, sizeof path, "%s/frame_%04u.vdp2", dir, frame);
    f = fopen(path, "wb");
    if (!f) return;
    fwrite(sat_ptr(0x25E00000), 1, 0x80000, f);
    fwrite(sat_ptr(0x25F00000), 1, 0x1000, f);
    fwrite(sat_ptr(0x25F80000), 1, 0x200, f);
    fclose(f);
}
