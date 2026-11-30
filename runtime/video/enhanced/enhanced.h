// The enhanced 3D renderer's float front end (docs/SGL_PATH.md section 9.6; SG4 first half).
//
// From a scene list (runtime/video/scene/scene_list.h) it makes the frame's ENHANCED LIST: every polygon of every
// OBJECT entry that SGL's slave would draw, in float and at screen coordinates (dots from the window centre, the
// coordinates VDP1's command takes), with the view-space depth and 1/w of each vertex, the polygon's attributes and
// its place in the draw order. The slave's own rules are followed (1st_sgl7.c, sgl_slv_object): back faces (dropped,
// or turned for dual-plane polygons), z clamped to the near limit, the polygon mode's depth piece (the depth range,
// the near-clipped family's half-bias and all-points-off-screen drops), the depth key and the bucket order. The 2D
// entries (sprites, type 40) pass through as their records in the order they are drawn.
//
// What a back end (SG4b) reads, in short:
//   Frame::items      the draw order, first drawn first: each item is a Poly (items[i].poly >= 0: Frame::polys[i])
//                     or an exact record to draw as VDP1 would (items[i].rec >= 0: SceneFrame::recs[i], 2D screen space)
//   Poly::v[4]        screen x, y (float dots from the window centre, as VDP1's local origin sees them at 1x), z the
//                     view-space depth (true, may be <= 0), invw = 1 / zp (zp the depth the projection used)
//   Poly attributes   pmod/colour/gouraud/ctrl: the attribute as stored (CMDPMOD, CMDCOLR, CMDGRDA, CMDCTRL with
//                     its flip bits); srcsize = CMDSRCA << 16 | CMDSIZE from SGL's texture table (0 when untextured)
//   Poly::lit         the shading the slave would add (see Lit), Poly::light_dot the light's dot product with the
//                     polygon's (turned) normal, real units
// Vertices are in the MODEL's point order (not the slave's rotated corner order; the flip bits in ctrl are the model's),
// so the texture runs as the artist drew it.
//
// Nothing here reads the Saturn's memory except through Reader (the mode table, once; the texture table's words).
#pragma once
#include "../scene/scene_list.h"

namespace enh {

using scene::u8; using scene::u16; using scene::u32; using scene::u64; using scene::s32;
using s16 = int16_t; using s8 = int8_t;

struct Vert {
    float x, y;             // screen dots from the window centre, unrounded (VDP1's integers are floor(x), floor(y))
    float z;                // view-space depth, true (<= 0 behind the eye)
    float invw;             // 1 / zp: the perspective term (zp = max(z, near): what the slave projects with)
    u8 flags;               // V_*
};
enum : u8 {
    V_NEAR = 1,             // z was below the near limit: the slave projects it at the near limit (zp = near)
    V_OFF = 2,              // the slave's off-screen flag (the window test of sgl_slv_object, with its margin)
    V_FIT = 4,              // off-screen and the slave's "fit" is on: SGL pulls such a point in (this x, y is unfitted)
};

enum Lit : u8 { LIT_NONE = 0, LIT_RAMP = 1, LIT_SHADE = 2, LIT_TEXTURED = 3 };
// LIT_RAMP     a lit untextured polygon: Gouraud through the ramp of the light's level (or, with CMDPMOD bit 2, the
//              colour shaded through the shading tables) (sgl_slv_w_light)
// LIT_SHADE    the palette index moves by the light's level (sgl_slv_w_shade)
// LIT_TEXTURED a textured polygon, ramp Gouraud in the colour modes 1 and 5 (sgl_slv_w_tex_light)

struct Poly {
    Vert v[4];
    u32 entry;              // the scene list entry it came from (Entry::seq)
    u32 index;              // the polygon's number in its mesh
    u16 key;                // the slave's 16-bit depth key (the sort's key; bucket = key >> 8)
    float depth;            // the depth the key was made from (the slave's integer rule: x8 and the shift as it applies them)
    u8 group;               // SGL's bucket group (the order is group by group)
    u8 mode;                // the attribute's polygon mode (low 7 bits)
    u8 lit;                 // Lit
    u8 textured;            // 1: the mode uses the texture table
    u8 turned;              // 1: a dual-plane polygon seen from behind (its normal turned)
    u8 pad;
    u16 pmod, colour, gouraud, ctrl;    // CMDPMOD, CMDCOLR, CMDGRDA, CMDCTRL as the attribute holds them
    u32 texno;              // the texture number (attribute)
    u32 srcsize;            // CMDSRCA << 16 | CMDSIZE from SGL's texture table (0: none / not readable)
    float n[3];             // the polygon's normal in view space (turned when `turned`)
    float light_dot;        // the light (Entry::light) dotted with n
};

struct Item {
    s32 poly = -1;          // Frame::polys index, or
    s32 rec = -1;           // SceneFrame::recs index (an exact record: 2D, a sprite, an object whose mesh was unreadable)
};

struct Stats {
    u32 objects = 0, unreadable = 0;        // OBJECT entries; ones with no readable mesh (their records pass through)
    u32 considered = 0, back = 0, dropped_z = 0, drawn = 0;    // polygons: tested; dropped as back faces; by the depth piece; kept
    u32 turned = 0;                         // dual-plane polygons turned
    u32 passthrough = 0;                    // records passed through
};

// a polygon the front end dropped (kept only with Frame::keep_drops, for the E2 report's explanations)
struct Drop {
    Vert v[4];
    u32 entry, index;
    u8 reason;                              // DROP_*
    u8 mode;
    float dot;                              // the facing test's dot product
};
enum : u8 { DROP_BACK = 1, DROP_DEPTH = 2 };

struct Frame {
    std::vector<Poly> polys;
    std::vector<Item> items;                // the draw order (the state commands are the scene list's: FrameState)
    Stats st;
    bool saturn_decisions = true;           // the culling decisions (facing, off-screen flags) in the slave's fixed-point arithmetic
                                            // (E2's "Saturn settings"); false: from the float values (no 1/65536 truncation)
    bool keep_drops = false;                // set by the caller before front_build: fill `drops`
    std::vector<Drop> drops;
    void clear() { polys.clear(); items.clear(); drops.clear(); st = Stats(); }
};

// reads a 32-bit word of Saturn memory (the program's own map); null: no texture words and the mode table's default
struct Reader { u32 (*rd32)(u32 addr, void *ctx); void *ctx; };

// the polygon-mode table (the game's 128 rows at 0x06016270, which pieces each mode uses); read once per run
void front_modes(const Reader &r);
bool front_modes_ready();

// the front end over one scene list. Cost: about one microsecond per drawn polygon (docs 9.6). `out` is cleared first.
void front_build(const scene::SceneFrame &f, const Reader &r, Frame &out);

}  // namespace enh
