// Smooth character sprite outlines (12 Dec 2026, the owner: "are we able to smooth only the outline of sprites as a feature?" and "Just
// the character sprites"; sf3pc.ini [video] sprite_outlines = 1 light, 2 smooth, 0 off). Their round shadows too (SO3 A).
//
// Which textures are characters: the game says so. SF3Sync's X005 x005_instance_draw calls PC_SPRITE_TEX(id, src, w, h)
// (decomp/include/sf3.h) when it has decompressed a frame of sprite set id, just before its upload; the bytes' hash is noted here, less
// the sets that are objects and effects (spriteedge.cpp OBJECTS). A 16-bit textured command whose bytes in VDP1 VRAM hash to a noted
// value is a character, wherever it is drawn. Its record gets F_OUTLINE (gpu_shared.h): the rasteriser cuts its silhouette along a smooth
// line at the internal resolution (vdp1_common.hlsli texel_outline); the dots inside keep the texels they had. The battle scenes' models
// are polygons with textures of their own, never noted: nothing is done to them.
#pragma once
#include "../video/scene/texkey.h"
#include <cstdint>

namespace sproutl {

void set_on(bool on);
bool on();
// a textured command (32 bytes), VDP1 VRAM, its texture's content key: true when it is a character sprite to be outlined
bool is(const uint8_t *cmd, const uint8_t *vram, uint64_t key);

struct Stats { uint64_t noted = 0, asked = 0, sprites = 0, refused = 0; size_t hashes = 0; };
Stats stats();

}  // namespace sproutl

// the game's call (game thread, p0/src/game_abi.cpp sf3_pc_sprite_tex): a frame's w x h 16-bit dots, about to be uploaded
extern "C" void sproutl_note(int id, const uint8_t *bytes, uint32_t w, uint32_t h);
