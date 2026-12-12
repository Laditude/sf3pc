// Smooth menu icons (12 Dec 2026, the owner: "the animated selection icons (shopkeeper menus, gabriel menu, combat menus, hq etc), can
// we apply the same smoothing to their whites and also their gradient backgrounds as we have the text?" and "go ahead with the icon pack
// as a separate switch"; sf3pc.ini [text] icons = 1 smooth (the default), 0 the original).
//
// Which textures are icons: the game says so. SF3Sync's icon menus (X021 field, shops and church, X011 battle, X032 HQ, their yes/no
// icons, battle preparation's, the shop grid's) call PC_ICON_TEX(src, w, h) (decomp/include/sf3.h) just before an icon's image is
// uploaded; sf3_pc_icon_tex notes the FNV-1a hash of its w x h bytes (8 bits a dot). A textured command whose texture is w x h of 8-bit
// dots (colour modes 2-4) and whose bytes in VDP1 VRAM hash to a noted value is an icon, wherever and whenever it is drawn (a block
// reused for something else hashes differently). Its image: the texture decoded with the command's own colours (the chosen icon's
// colour changes are new palettes: each is made once), magnified 4x by pixscale::smooth4 (MMPX, three times, averaged to 4x): the
// whites, outlines and the gradient frame get rounded diagonals and soft edges, drawn as coverage (HDT_ALPHA) as the smooth font is.
// Nothing is read from or written to the install: no pack files.
#pragma once
#include "../video/gpu/gpu_renderer.h"
#include "../video/scene/texkey.h"
#include <cstdint>

namespace iconpk {

void set_on(bool on);
bool on();
// a textured command (32 bytes, VDP1 VRAM, colour RAM, the sprite layer's setting; KEY its texture's content key): true when its texture
// is an icon the game noted (its image then comes from image(KEY))
bool bind(const uint8_t *cmd, const uint8_t *vram, const uint8_t *cram, const scene::TexCfg &cfg, uint64_t key);
// the smooth image of a key bind() accepted; false: none (out.rgba stays valid until the next call)
bool image(uint64_t key, vdpgpu::HdTexture &out);

struct Stats { uint64_t noted = 0, asked = 0, icons = 0, made = 0; size_t hashes = 0; };
Stats stats();

}  // namespace iconpk

// the game's call (game thread, p0/src/game_abi.cpp sf3_pc_icon_tex): an icon image's w x h bytes, about to be uploaded
extern "C" void iconpk_note(const uint8_t *bytes, uint32_t w, uint32_t h);
