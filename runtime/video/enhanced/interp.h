// Frame interpolation for the enhanced 3D path (docs/SGL_PATH.md sections 3.7, 9.18 and 9.19; SG8).
//
// The game's logic, stream and VDP1 picture keep their own rate. The window keeps the last two scene lists (A older, B newer) and,
// for each display refresh between B's arrival and the next list's, builds a scene list I = A with its OBJECT entries and sprite
// records moved the way t of the way towards B (t = 0: exactly A; t = 1: A's objects at B's places). The float front end and the
// marker list (enhanced.h) are then made from I as from any scene list, so everything after them is unchanged. The picture is
// A's, one picture behind B, and the window gives it A's VDP1 memory and the VDP2 state of the same game moment (frontend.cpp), so
// every layer shows the same moment and no texture of one list is read from the other's memory.
//
//   camera     the objects of the map share one rigid view-space move D between the lists (the camera): M_B = D * M_A for each
//              object that does not move by itself. D is found by voting over the pairs of look-alike objects (the map's
//              blocks) and checked by counting the objects it explains exactly. t interpolates D (rotation as a quaternion,
//              translation linearly), the same for every object, so the map moves as one piece and does not tear.
//   matching   an OBJECT entry of B takes the entry of A with the same submitter and the same object data (the points',
//              polygons' and attributes' addresses and the counts): first the entries D explains (position and orientation
//              within a hair), then, for objects that move by themselves, the nearest one in the camera's frame.
//   objects    an object D explains moves with the camera alone; an object that moves by itself moves by its own motion seen
//              from the camera (D^-1 M_B against M_A: rotation as a quaternion, translation and scale linearly) and then with
//              the camera; an object of A with no partner moves with the camera (a block leaving the view); an object of B
//              with no partner is drawn when it is A (a block entering the view comes with the next pair)
//   points     a matched entry whose object data holds the same counts but another content key (the game rewrote the points):
//              the points linearly, the polygons' normals along with them; skipped when any point moves more than the jump limit
//   sprites    the textured sprite commands of the master's 2D (types 24 / 28 and the type 40 records: characters, shadows,
//              the HUD) are matched by submitter, command, size and flips and aligned in the order of the list by their screen
//              places (after the common move), and move corner by corner (and in depth key) towards their partners; a sprite
//              of A with no partner moves with its group's common move
//   jumps      an object whose own move (seen from the camera) is more than the jump limit or whose own rotation is more than
//              150 degrees moves with the camera alone; a sprite farther than the sprite limit from every look-alike has no partner
//   cuts       the whole pair is drawn as A (nothing moves) when the screen window differs, the focal changes by more than the
//              zoom limit, the camera moved more than the camera limits, no camera could be found for a scene of many objects,
//              or most matched objects jump
//   zoom       (phase 4) a focal that changes less than the zoom limit is interpolated with the rest: each entry drawn with A's
//              focal takes the focal t of the way to B's (the projection, its near limit and depth bias follow it)
//   entering   (phase 4) an object of B with no partner whose submitter also draws objects the camera explains (a block of the
//              map entering the view) is drawn before it is A: B's place seen from A's camera, then the camera's move to t.
//              Its polygons, and the polygons of a matched object that A did not draw but B did, take B's records when what
//              those records read from VDP1's memory (the texture, the colour table, the Gouraud table) is the same in A's
//              memory, which the picture is drawn with; else they are left out as before
//   VDP2       (phase 4, vdp2_mix) the scroll planes' places between the lists: NBG0-3 scroll (and NBG0/1 zoom) and RBG0's
//              rotation parameters t of the way from their values at A's V-blank to B's, per layer; a layer whose move
//              is larger than its limit, or whose setup differs, keeps the V-blank's own values (a cut for that layer)
#pragma once
#include <cstdio>
#include "../scene/scene_list.h"
#include "enhanced.h"
#include <deque>
#include <memory>

namespace enh {

struct InterpParams {
    // the jump limit: a view-space distance in the game's units (16.16 converted to float). 0: the default
    float jump = 0;
    float cut_share = 0.5f;                 // more than this share of the matched pairs jumping is a camera cut
    float max_degrees = 150.0f;             // an object's own rotation larger than this between two frames is a jump
    float cam_move = 500.0f;                // a camera move (view-space distance) larger than this is a cut
    float cam_degrees = 45.0f;              // a camera rotation larger than this is a cut
    float sprite_jump = 0;                  // the farthest a sprite may be from its partner after the common move (dots). 0: the default
    int at_a = 0;                           // TEST (--interp-at-a 1): every decision at its real t, every place at A's (t = 0)
    int pair_old = 0;                       // TEST (--interp-pair-old 1): the phase 2 pairing (an entry whose polygons changed loses all its records)
    int camera = 1;                         // TEST (--interp-camera 0): no camera model, only the objects the identity explains
    float zoom_limit = 0;                   // a focal change larger than this factor (B's over A's or A's over B's) is a cut. 0: the default
    int zoom = 1;                           // TEST (--interp-zoom 0): every focal change is a cut (phase 3)
    int enter = 1;                          // TEST (--interp-enter 0): objects of B with no partner come with the next pair (phase 3)
    // (13 Dec 2026, the owner's one-refresh flicker) a polygon A did not draw, or an object coming into view, whose B record reads what
    // A's VDP1 memory does not hold, is drawn from B's own memory (the renderer's second copy: b_mem() names such records) instead of
    // being left out. TEST (--interp-b-mem 0): left out, as before
    int b_mem = 1;
    // (R7, the owner's 60 fps reports) the camera's move between two lists taken from the matrices 1ST's look-at left (the game's own
    // camera, scene::FrameState::look) whenever both lists have it, unless no object stands still under it while 10 or more share
    // another move; the vote among the objects otherwise. TEST (--interp-game-camera 0): the vote alone, as before
    int game_camera = 1;
    // (R9, the owner's rotation flicker; docs/SGL_PATH.md 9.32) sprites the alignment left without a partner pair with a look-alike left
    // without one in any group, mirrored or not; TEST (--interp-sprite-regroup 0): as R9
    int sprite_regroup = 1;
    // (R9) a keyed pair whose depth changes more than the list's (crossed units) is undone, and a unit's sprite with no partner moves like
    // its nearest paired neighbour or stays; TEST (--interp-sprite-depth 0): as R9
    int sprite_depth = 1;
    // (R9) a window that one slide takes onto B is paired by it (or stays at A's place past the limit); TEST (--interp-sprite-window 0): as R9
    int sprite_window = 1;
    // (R9, the owner's combat flicker) an object's pose is a rotation times a scale when its normalised columns are no more than this off
    // square (the largest |dot product|); beyond 0.03 it takes the nearest rotation. TEST (--interp-pose-skew 0.03): R9's limit
    float pose_skew = 0.25f;
    // (R9) degrees: a part of an X014 combat model (Entry::x014_model) that turns more than this between two lists cuts its model's
    // pose: every part of the model keeps A's pose for the in-between. TEST (--interp-model-cut 0): part by part, as R9
    float model_cut = 90.0f;
};

// VDP2's scroll planes between two V-blanks' states (phase 4). The registers are VDP2's 0x120 bytes (Saturn byte order), the
// memories its 512 KB VRAM. `wr_regs` / `wr_vram` are the floor V-blank's state (the one drawn), changed in place; `undo` gets
// what to put back after the draw (offset into regs (bit 31 clear) or VRAM (bit 31 set), the old bytes).
struct Vdp2MixParams {
    double nbg_limit = 128.0;               // a scroll move larger than this (dots, either axis) between the two states cuts the layer (the
                                            // combat run's smooth pans move up to 101 dots a pair, its scene changes 171 and more)
    double zoom_limit = 0.25;               // a zoom step change larger than this (NBG0/1, 1.0 = one dot a dot) cuts the layer
    double rbg_limit = 128.0;               // RBG0: a move of its place on the plane (Mx, My, the start and the centre points) larger than this cuts it
    double rbg_matrix = 0.75;               // RBG0: a matrix element (A-F) changing by more than this cuts it (about the 3D camera's 45 degrees)
    bool own = false;                       // TEST (the A-position check): every decision as usual, but the values written are the drawn V-blank's own
};
struct Vdp2Undo { u32 at; u8 bytes[4]; u8 n; };
enum : u8 { V2_OFF = 0, V2_STILL = 1, V2_MOVED = 2, V2_CUT = 3 };
struct Vdp2MixResult { u8 layer[5] = {};  float move[5] = {}; };   // per layer NBG0-3, RBG0: V2_*, and its move (dots)
Vdp2MixResult vdp2_mix(const u8 *regs_a, const u8 *vram_a, const u8 *regs_b, const u8 *vram_b, double t,
                       u8 *wr_regs, u8 *wr_vram, std::vector<Vdp2Undo> &undo, const Vdp2MixParams &p);

// what the matching of one pair of scene lists found (the entries of B that are OBJECTs with a readable mesh)
struct InterpPair {
    u32 serial_a = 0, serial_b = 0;
    u32 objects = 0;                        // B's OBJECT entries with a readable mesh
    u32 matched = 0;                        // with a partner in A
    u32 statics = 0;                        // of those: explained by the camera alone
    u32 interpolated = 0;                   // matched and not a jump: moved between the frames
    u32 jumped = 0;                         // matched, but its own move is larger than the limits: moves with the camera alone
    u32 unmatched = 0;                      // no partner
    u32 points = 0;                         // matched entries whose points are interpolated as well
    u32 fallback = 0;                       // matrices interpolated element by element (not a rotation times a scale)
    u32 polys_total = 0, polys_interp = 0;  // B's polygons (all objects); those of interpolated entries
    u32 sprites = 0;                        // B's textured sprite records (types 24 / 28 and 40)
    u32 sprites_matched = 0;                // with a partner in A
    u32 sprites_moved = 0;                  // matched and drawn at another place or depth than A's at some t
    u32 sprites_text_held = 0;              // (R6, P24) matched text glyphs on a whole-row step: drawn at A's place
    u32 sprites_far = 0;                    // no partner, but look-alikes exist in A (all farther than the limit or out of order)
    u32 sprites_unmatched = 0;              // no partner
    u32 poses_skewed = 0;                   // (R9) of the interpolated: poses whose matrices were 0.03 to pose_skew off square (no longer element by element)
    u32 models_held = 0;                    // (R9) models whose pose was cut (a part turned more than model_cut): drawn at A's pose
    u32 parts_held = 0;                     // (R9) their parts that would have been interpolated
    u32 sprites_regrouped = 0;              // (R9) of the matched: paired after the alignment (in any group, mirrored or not)
    u32 sprites_mirrored = 0;               // (R9) of the matched: the flip bits differ (A's record moved as a whole)
    u32 sprites_depth_refused = 0;          // (R9) alignment pairs undone: the depth key changed more than the list's median change allows
    u32 sprites_unit_near = 0;              // (R9) units' sprites without a partner that move like a paired neighbour
    u32 sprites_unit_held = 0;              // (R9) ... that stay at A's place (no such neighbour)
    u32 sprite_windows_slid = 0;            // (R9) windows paired by one slide (the alignment had paired some pieces otherwise)
    u32 sprite_windows_held = 0;            // (R9) ... whose slide is farther than the limit: drawn at A's place
    u32 sprites_window_held = 0;            // (R9) matched sprites in them that would have moved
    u32 cam_inliers = 0;                    // the objects the camera explains exactly (position and orientation)
    u32 cam_unique = 0;                     // (R6, P25) of them: the objects whose look is the only one of its kind in A and in B
    bool cam_known = false;
    bool cam_game = false;                  // (R7) the camera is the game's (1ST's look-at), not the vote's
    bool cut = false;                       // the whole pair is drawn as A
    const char *why = "";                   // the cut's reason ("" when none)
    float max_move = 0;                     // the largest own move among the matched pairs (seen from the camera)
    float max_degrees = 0;                  // the largest own rotation among the matched pairs
    float cam_move = 0, cam_degrees = 0;    // the camera's move and rotation between the lists
    s32 focal_a = 0, focal_b = 0;           // the frames' focal (16.16)
    bool zoom = false;                      // the focal changes and is interpolated
    u32 focal_kinds = 0;                    // the different focal values among A's object entries (1: one projection)
    u32 entering = 0;                       // objects of B drawn before they are A (blocks entering the view)
    u32 reused = 0;                         // pairs of the map's objects by object data whose rewritten points stand far apart: another block (not a pair)
    u32 rebased = 0;                        // ... whose rewritten points stand where A's stood: the same block, standing still
    u32 variants = 0;                       // (R7) pairs the camera explains whose attribute tables differ (the same points and polygons)
    u32 replaced = 0;                       // objects of B with no partner near an object of A with none (the game swapped its object data): B's version drawn in between
    u32 replaced_kept = 0;                  // ... of them, A's version kept (a record of B's is not served by A's memory)
    u32 entering_left = 0;                  // entering objects left out: B's own picture did not list their polygons (and with b_mem off: a
                                            // record of theirs is not served by A's memory)
    u32 entering_b_mem = 0;                 // entering (or replacing) objects drawn with records read from B's memory (b_mem)
    u32 b_recs = 0, b_recs_usable = 0;      // B's records looked at for those polygons; of them the ones A's VDP1 memory serves
    u32 b_fail_tex = 0, b_fail_lut = 0, b_fail_gouraud = 0;    // ... the others: what differs in A's memory
    u32 b_gouraud_moved = 0;                // served records whose Gouraud table is A's table with the same colours (another address)
};

class Interpolator {
public:
    InterpParams params;
    // the pair (A, B): the matching, done once. Returns the pair's numbers; `fr_a` / `fr_b` are A's and B's own float frames (for the
    // polygon pairing), may be null; `vram_a` / `vram_b` VDP1's memory with each list (VDP1_VRAM bytes; null: no record of B is used)
    const InterpPair &set_pair(std::shared_ptr<const scene::SceneFrame> a, std::shared_ptr<const scene::SceneFrame> b,
                               std::shared_ptr<const Frame> fr_a, std::shared_ptr<const Frame> fr_b = nullptr,
                               const u8 *vram_a = nullptr, const u8 *vram_b = nullptr, size_t vram_n = 0);
    const InterpPair &pair() const { return pr_; }
    bool has_pair() const { return a_ && b_; }
    // the scene list at t (0: A, 1: A's objects at B's places): a copy of A with its entries moved. Valid until the next call.
    // `fr` is the float frame made from it (front_build) and `L` the marker list, ready for the renderer
    const scene::SceneFrame &build(float t, const Reader &rd, Frame &fr, List &L);
    // the per-entry decisions of the pair's matching, for reports: for each of B's entries the index in A (or -1)
    const std::vector<int> &partner() const { return partner_; }
    // the polygons the last build() left out because A's own frame did not draw them (they come into view between the lists)
    u32 dropped() const { return partner_dropped_; }
    // the polygons the last build() drew with B's records (entering blocks, and polygons of matched objects A did not draw)
    u32 from_b() const { return from_b_; }
    // (13 Dec 2026) of those, the polygons whose records read B's VDP1 memory, not A's (params.b_mem); and per record of the last build's
    // scene list, 1 for such a record (the list may be shorter than the records: the rest are 0). The front end has the renderer read
    // those records' textures, colour tables and Gouraud tables from B's memory
    u32 from_b_mem() const { return from_b_mem_; }
    const std::vector<char> &b_mem() const { return b_mem_; }
    // TEST (R7, the coverage check of --interp-test): per A entry, bit 0 it moves by itself, bit 1 its points move, bit 2 hidden (its B
    // version replaces it); 0 for an entry the camera alone moves
    unsigned char role_of(size_t i) const { return (unsigned char)((i < role_.size() ? role_[i] : 0) | (i < hide_a_.size() && hide_a_[i] ? 4 : 0)); }
private:
    struct Pose { double s[3]; double q[4]; double t[3]; bool ok; double err[9]; };   // err: the matrix's 3x3 less the one its pose composes to (9.26)
    struct SpriteMove { u32 rec_a; int d[8]; int key_a, key_b; bool moves; };   // A's record, the move of each coordinate word 6-13, the keys
    std::shared_ptr<const scene::SceneFrame> a_, b_;
    std::shared_ptr<const Frame> fra_;
    InterpPair pr_;
    std::vector<int> partner_;              // per B entry: the A entry, or -1
    std::vector<int> pair_b_;               // per A entry: its B partner, or -1
    std::vector<unsigned char> role_;       // per A entry: bit 0 moves by itself (a pair the camera does not explain), bit 1 its points move too
    std::vector<Pose> pa_, pb_;             // per A entry: A's pose and B's pose in A's camera frame (objects that move by themselves)
    double cam_r_[9] = {1, 0, 0, 0, 1, 0, 0, 0, 1}, cam_t_[3] = {0, 0, 0}, cam_q_[4] = {1, 0, 0, 0};
    std::vector<SpriteMove> smoves_;
    std::vector<std::pair<u32, std::pair<double, double>>> sprite_follow_;   // unmatched sprite records of A and the common move of their group
    u32 partner_dropped_ = 0, from_b_ = 0, from_b_mem_ = 0;
    std::vector<char> b_mem_;               // per record of out_: read from B's memory (b_mem())
    bool have_b_mem_ = false;               // set_pair had B's VDP1 memory (the front end draws with it)
    std::shared_ptr<const Frame> frb_;
    s32 focal_a_ = 0, focal_b_ = 0;
    bool zoom_ = false;
    std::vector<int> enter_;                // B's entries drawn before they are A (in B's order)
    std::vector<int> enter_after_;          // per enter_: the A entry it is drawn after (-1: before all)
    std::vector<char> seam_;                // per A entry: a map object that moves by itself (its polygons cover the cracks a neighbour's edges leave: Entry::seam)
    std::vector<char> hide_a_;              // per A entry: B's version replaces it in between (A's is not drawn)
    std::vector<int> a_index_;              // per A entry seq (when small): its index in A, else -1
    std::vector<std::vector<u32>> drawn_a_, drawn_b_;    // per A / B entry index: the polygon numbers its own frame drew (in order)
    std::vector<char> drawn_a_ok_, drawn_b_ok_;          // ... and whether its records pair with them (count equal)
    std::vector<std::vector<u32>> where_a_, where_b_;    // ... and each one's place in fra_ / frb_ ->polys (build: the corner order)
    std::vector<unsigned char> b_usable_;   // per B record: 1 A's VDP1 memory serves it as B's does, 0 not (or not looked at)
    std::vector<s32> b_rec_at_;             // per B record: where the last build put it in out_.recs (-1: not yet)
    std::vector<int> b_grda_;               // per B record: the CMDGRDA of A's Gouraud table with the same colours to use instead (-1: its own)
    scene::SceneFrame out_;
    std::deque<scene::Mesh> meshes_;
    double prev_cam_t_[3] = {0, 0, 0};
    bool prev_cam_ = false;
};

// TEST (P25/P26, 15 Dec 2026): set_pair writes each pair's camera candidates and its pick to f (null: none)
void interp_cand_log(FILE *f);

}  // namespace enh
