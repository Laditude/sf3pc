// The SGL-level scene list (docs/SGL_PATH.md section 3.2): one frame of the game's 3D and VDP1 2D as 1ST's builders
// submitted it to SGL's slave, taken from the command stream by the platform's tap (p0/src/sgltap.cpp) and handed to
// the renderer with the VDP1 latch. The renderers read only this (and the VdpSnapshot), never Saturn memory.
//
// Byte order: Rec holds the slave's 32-byte VDP1 commands as the Saturn has them (big-endian words), so the exact back
// end (scene_exact.h) copies them as they are; everything else is in host order.
#pragma once
#include <cstdint>
#include <memory>
#include <vector>

namespace scene {

using u8 = uint8_t;
using u16 = uint16_t;
using u32 = uint32_t;
using u64 = uint64_t;
using s32 = int32_t;

// one VDP1 command as the original slave made it (or the master, for type 40): the 32 bytes VDP1 reads, its 16-bit
// depth key in the last halfword (CMDGRDA's neighbour, unused by VDP1)
struct Rec {
    u8 w[32];
    u16 key() const { return (u16)(w[30] << 8 | w[31]); }
};

// SGL's object data, decoded once per content (the platform's mesh cache)
struct Point { s32 x, y, z; };                              // 16.16
struct Poly { s32 n[3]; u32 v[4]; };                        // the normal (16.16) and four point numbers (32-bit: the
                                                            // Saturn data's 16 bits, widened so no index binds on host)
struct Material {                                           // SGL's attribute (12 bytes)
    u8 flag, sort;                                          // plane rule (single / dual); sort mode, bit 3 the light
    u32 texno;                                              // texture number (an index: widened)
    u16 pmod, colour, gouraud, dir;                         // CMDPMOD; CMDCOLR; Gouraud table; direction: bit-fields of
                                                            // VDP1's command words (16-bit by hardware), kept
    bool dual() const { return flag != 0; }
    bool lit() const { return (sort & 8) != 0; }
};
struct Mesh {
    u64 key = 0;                                            // the content key (points, polygons, attributes)
    std::vector<Point> points;
    std::vector<Poly> polys;
    std::vector<Material> mats;                             // one per polygon
};
struct MeshRef {
    u32 points = 0, polys = 0, attrs = 0;                   // the object data's Saturn addresses
    u32 npoints = 0, npolys = 0;
    u64 key = 0;                                            // the content key (0: not readable)
    // the platform's mesh cache owns it: it stays alive while any scene frame that names it does (sgltap.cpp frees a
    // mesh only after every frame made since it left the cache has been let go)
    const Mesh *mesh = nullptr;
};

enum Kind : u8 {
    OBJECT = 1,                                             // type 20: object data + model-view matrix
    SPRITE = 2,                                             // types 24 / 28: a sprite the master projected
    PRIM2D = 3,                                             // type 40: the master's ready VDP1 commands (screen space)
    OTHER = 4,                                              // any other command that left records (none seen)
};

// the slave's work-area words an object's polygons are tested with, as they were when its command ran (the float front
// end, runtime/video/enhanced, follows the slave's culling with them)
struct ObjState {
    s32 cx = 0, cy = 0;                                     // GBR+148, +150 (halfwords): the screen centre's offsets
    u32 win = 0;                                            // GBR+816: the window's width << 16 | height
    u32 margin = 0;                                         // GBR+908: the window test's margin
    u32 fit = 0;                                            // GBR+892: bit 0, off-screen points are pulled in (sgl_slv_fit)
    s32 face = 0;                                           // GBR+900: the facing test's limit
    s32 far_depth = 0;                                      // GBR+160 (halfword): the depth range past the bias
    u32 x8 = 0;                                             // 0x0601621C: depths x8
    u32 tex_table = 0;                                      // GBR+60: SGL's texture table (CMDSRCA / CMDSIZE words)
};

struct Entry {
    u32 seq = 0;                                            // submission order in the frame (the sort's tie-break)
    u8 kind = 0, type = 0;                                  // Kind; the stream type (type word & 124)
    u8 group = 0;                                           // SGL's bucket group (0; 1 after type 56's switch)
    u8 depth_shift = 0;                                     // the depth key's shift in force (GBR+173, type 52)
    u32 cmd = 0;                                            // the command's address in the stream
    u32 submitter = 0;                                      // the game function that submitted it (not 1ST's)
    u32 x014_model = 0;                                     // (R9) OBJECT, a part of an X014 combat model: the model (*0x0609CFCC when
                                                            // it was drawn); 0: none. The interpolator's model hold (SGL_PATH 9.33)
    u32 rec_first = 0, rec_count = 0;                       // its records in SceneFrame::recs, in the slave's push order
    MeshRef mesh;                                           // OBJECT
    s32 modelview[12] = {};                                 // OBJECT: the 3x4 matrix as submitted (16.16, rows)
    s32 light[3] = {};                                      // OBJECT: the light in force (type 36, through the camera)
    s32 focal = 0;                                          // the projection's focal in force (type 12)
    ObjState os;                                            // OBJECT: see ObjState
    u8 seam = 0;                                            // OBJECT, an in-between list (interp): its polygons may leave cracks along their
                                                            // edges (a block moving on its own, a version of B): the float rasteriser covers them
    u32 words[9] = {};                                      // SPRITE: the command's words; PRIM2D: the record pointer
                                                            // and count (words[1], words[2])
};

// Where a record comes from, as a command class (the same values as vdpref::CMD_FROM_2D / CMD_FROM_SGL3D, vdp_snapshot.h):
// the slave's polygons of an OBJECT entry (type 20: SGL's own 3D output, walls, floors, models) are 3D; every other record (PRIM2D: the
// master's ready 2D commands; SPRITE; the head, backdrop and mid commands) is 2D.
enum : u8 { CLS_2D = 1, CLS_3D = 2 };

// the frame state: what the slave adds to the list besides the entries' records, and the projection and light
struct FrameState {
    Rec head[3] = {};                                       // VDP1 0x25C00000: SGL's system clip, the user clip and the
                                                            // local coordinates as type 4 left them
    bool backdrop = false;                                  // 1ST's backdrop sprite first (GBR+0xB0 bit 7)
    Rec backdrop_cmd = {};
    bool mid = false;                                       // a second bucket group: its clip and local commands
    Rec mid_cmd[2] = {};                                    // (GBR+0x300, GBR+0x32C) before its records
    u32 dma_table = 0;                                      // SGL's SCU DMA table this frame's list went into
    s32 focal = 0, depth_offset = 0;                        // the projection at the frame's end (GBR+108, +104)
    u8 depth_shift = 0;                                     // (GBR+173)
    s32 light[3] = {};                                      // (GBR+88..96)
    s32 window[2] = {};                                     // the screen window (GBR+140, +156)
    // (R7, the owner's 60 fps reports) the camera the game set for this list: SGL's current matrix as 1ST's look-at (0x06009BF8) left
    // it, at its last call with the eye at the camera's place 0x06023AE0 while the list was filled (sgltap.cpp): the 3x4 matrix in
    // modelview's layout (16.16, rows), the one the objects standing in the world are drawn from. look false: no such call (the
    // in-between pictures then estimate the camera from the objects alone)
    bool look = false;
    s32 look_m[12] = {};
};

// A textured command's texture as the platform identifies it (docs/SGL_PATH.md sections 3.2 and 9.7: the design's TexRef;
// named TexHandle because texkey.h's TexRef is the parsed command). Filled by the consumer (runtime/video/hd/texsvc.h
// TexService::bind) after the tap closes the frame, never by the tap: the exact back end and the original slave never see it.
struct TexHandle {
    u32 vram = 0;                                           // the texel block's byte address in VDP1 VRAM (where it is now)
    u16 w = 0, h = 0;                                       // dots
    u8 mode = 0;                                            // CMDPMOD colour mode 0-5
    u8 variant = 0;                                         // CMDPMOD bit 6 (transparent dots drawn), bit 7 (end codes off)
    u16 palette = 0;                                        // CMDCOLR (bank or look-up table address / 8): where, not what
    u64 key = 0;                                            // the content key (0: not a textured command)
    u32 host_id = 0;                                        // the host texture id for the key (0: none); stable within a run
};

struct SceneFrame {
    u32 serial = 0;                                         // frames closed since the start (type 4s)
    u32 vblank = 0, logic_frame = 0;                        // where it closed: the V-blank count, the game's counter
    FrameState st;
    std::vector<Entry> entries;                             // in submission order
    std::vector<Rec> recs;                                  // every entry's records
    u32 commands = 0, by_type[18] = {};                     // the stream's commands this frame, by type / 4
    // the textures (filled by TexService::bind_frame: empty until a consumer binds them): one per entry of recs, the
    // backdrop's apart; a command without a texture has host_id 0
    std::vector<TexHandle> tex;
    TexHandle backdrop_tex;
    void clear() {
        serial = vblank = logic_frame = 0;
        st = FrameState();
        entries.clear();
        recs.clear();
        tex.clear();
        backdrop_tex = TexHandle();
        commands = 0;
        for (u32 &n : by_type) n = 0;
    }
};

}  // namespace scene
