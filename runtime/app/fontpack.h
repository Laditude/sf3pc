// The smooth text fonts (FT1 / FT2, 10 Dec 2026; sf3pc.ini [text] font = 0 original, 1 smooth (fontlib style d), 2 smooth pixel
// (style b)): the installer's pack (tools/installer/fontpack.py: FOLDER/derived/fontpack, index.txt and font_<style>.png) read here,
// and X003's glyph textures found among a frame's sprites by their content (the 16 x 14 4-bit look-up-table texture x003_glyph
// 0x06038CA8 makes, its rows' end codes as X003 writes them). A glyph's image is the pack's cell in the command's own colours (the
// table's dot values 1 and 3: the text and the shadow, fontlib's four layers composited as its drafts are) with an alpha: the
// renderer's alpha images (HdTexture::flags HDT_ALPHA) let the window under the text show through the smooth edges.
#pragma once
#include "../video/gpu/gpu_renderer.h"
#include "../video/scene/texkey.h"
#include <cstdint>
#include <string>

namespace fontpk {

// the pack in DIR, style 1 (smooth, font_d.png) or 2 (smooth pixel, font_b.png); false with the reason (the fonts then stay the original)
bool load(const std::string &dir, int style, std::string &err);
void unload();
bool on();
int style();
// a textured command (32 bytes, VDP1 VRAM, colour RAM, the sprite layer's setting; KEY its texture's content key): true when its
// texture is one of the pack's glyphs (its image then comes from image(KEY))
bool bind(const uint8_t *cmd, const uint8_t *vram, const uint8_t *cram, const scene::TexCfg &cfg, uint64_t key);
// the image of a key bind() accepted; false: none (out.rgba stays valid until the next call)
bool image(uint64_t key, vdpgpu::HdTexture &out);

// the glyph key of a texture's 112 bytes (14 rows of four 16-bit words, big-endian as VDP1 VRAM holds them): FNV-1a 64 of the rows
// with a row's fourth word taken as 0 when an end code (0xFFFF) comes earlier in the row (fontpack.py canonical / key_of)
uint64_t glyph_key(const uint8_t *tex);

struct Stats { uint64_t asked = 0, glyphs = 0, made = 0; size_t cells = 0; };
Stats stats();

}  // namespace fontpk
