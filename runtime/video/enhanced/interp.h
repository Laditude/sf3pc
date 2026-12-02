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
//   cuts       the whole pair is drawn as A (nothing moves) when the screen window or the focal differ, the camera moved more
//              than the camera limits, no camera could be found for a scene of many objects, or most matched objects jump
#pragma once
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
};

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
    u32 sprites_far = 0;                    // no partner, but look-alikes exist in A (all farther than the limit or out of order)
    u32 sprites_unmatched = 0;              // no partner
    u32 cam_inliers = 0;                    // the objects the camera explains exactly (position and orientation)
    bool cam_known = false;
    bool cut = false;                       // the whole pair is drawn as A
    const char *why = "";                   // the cut's reason ("" when none)
    float max_move = 0;                     // the largest own move among the matched pairs (seen from the camera)
    float max_degrees = 0;                  // the largest own rotation among the matched pairs
    float cam_move = 0, cam_degrees = 0;    // the camera's move and rotation between the lists
};

class Interpolator {
public:
    InterpParams params;
    // the pair (A, B): the matching, done once. Returns the pair's numbers; `fr_a` is A's own float frame (for the polygon pairing), may be null
    const InterpPair &set_pair(std::shared_ptr<const scene::SceneFrame> a, std::shared_ptr<const scene::SceneFrame> b,
                               std::shared_ptr<const Frame> fr_a);
    const InterpPair &pair() const { return pr_; }
    bool has_pair() const { return a_ && b_; }
    // the scene list at t (0: A, 1: A's objects at B's places): a copy of A with its entries moved. Valid until the next call.
    // `fr` is the float frame made from it (front_build) and `L` the marker list, ready for the renderer
    const scene::SceneFrame &build(float t, const Reader &rd, Frame &fr, List &L);
    // the per-entry decisions of the pair's matching, for reports: for each of B's entries the index in A (or -1)
    const std::vector<int> &partner() const { return partner_; }
    // the polygons the last build() left out because A's own frame did not draw them (they come into view between the lists)
    u32 dropped() const { return partner_dropped_; }
private:
    struct Pose { double s[3]; double q[4]; double t[3]; bool ok; };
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
    u32 partner_dropped_ = 0;
    scene::SceneFrame out_;
    std::deque<scene::Mesh> meshes_;
    double prev_cam_t_[3] = {0, 0, 0};
    bool prev_cam_ = false;
};

}  // namespace enh
