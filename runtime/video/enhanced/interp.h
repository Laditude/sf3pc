// Frame interpolation for the enhanced 3D path (docs/SGL_PATH.md sections 3.7 and 9.18; SG8 phase 1).
//
// The game's logic, stream and VDP1 picture keep their own rate. The window keeps the last two scene lists (A older, B newer) and,
// for each display refresh between B's arrival and the next list's, builds a scene list I = B with the matched OBJECT entries' matrices
// (and, where the game rewrites an object's points, the points) moved to the place t of the way from A to B. The float front end and
// the marker list (enhanced.h) are then made from I as from any scene list, so everything after them is unchanged.
//
//   matching   an OBJECT entry of B takes the entry of A with the same submitter and the same object data (the points', polygons' and
//              attributes' addresses and the counts); among several candidates the nearest view-space centre (the matrix's
//              translation), nearest pair first. No candidate: not matched.
//   matrices   rotation as a quaternion (shortest way), scale per model axis and translation linearly; a matrix that is not a
//              rotation times a scale (shear) is interpolated element by element
//   points     a matched entry whose object data holds the same counts but another content key (the game rewrote the points):
//              the points linearly, the polygons' normals along with them; skipped when any point moves more than the jump limit
//   jumps      a matched pair whose view-space centre moves more than the jump limit, or whose rotation is more than 150 degrees, is
//              drawn as in B; when more than half of the matched pairs jump, or the screen window or focal differ, the whole frame
//              is a cut and is drawn as in B
//   others     unmatched entries, sprites, 2D primitives and VDP2 are drawn as in B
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
    float max_degrees = 150.0f;             // a rotation larger than this between two frames is a jump
};

// what the matching of one pair of scene lists found (the entries of B that are OBJECTs with a readable mesh)
struct InterpPair {
    u32 serial_a = 0, serial_b = 0;
    u32 objects = 0;                        // B's OBJECT entries with a readable mesh
    u32 matched = 0;                        // with a partner in A
    u32 interpolated = 0;                   // matched and not a jump: moved between the frames
    u32 jumped = 0;                         // matched, but the move is larger than the limits: drawn as in B
    u32 unmatched = 0;                      // no partner
    u32 points = 0;                         // matched entries whose points are interpolated as well
    u32 fallback = 0;                       // matrices interpolated element by element (not a rotation times a scale)
    u32 polys_total = 0, polys_interp = 0;  // B's polygons (all objects); those of interpolated entries
    bool cut = false;                       // the whole frame is drawn as in B
    const char *why = "";                   // the cut's reason ("" when none)
    float max_move = 0;                     // the largest view-space move among the matched pairs
    float max_degrees = 0;                  // the largest rotation among the matched pairs
};

class Interpolator {
public:
    InterpParams params;
    // the pair (A, B): the matching, done once. Returns the pair's numbers; `fr_b` is B's own float frame (for the polygon pairing), may be null
    const InterpPair &set_pair(std::shared_ptr<const scene::SceneFrame> a, std::shared_ptr<const scene::SceneFrame> b,
                               std::shared_ptr<const Frame> fr_b);
    const InterpPair &pair() const { return pr_; }
    bool has_pair() const { return a_ && b_; }
    // the scene list at t (0: A's places, 1: B's): a copy of B with the matched entries moved. Valid until the next call.
    // `fr` is the float frame made from it (front_build) and `L` the marker list, ready for the renderer
    const scene::SceneFrame &build(float t, const Reader &rd, Frame &fr, List &L);
    // the per-entry decisions of the pair's matching, for reports: for each of B's entries the index in A (or -1)
    const std::vector<int> &partner() const { return partner_; }
private:
    struct Pose { double s[3]; double q[4]; double t[3]; bool ok; };
    std::shared_ptr<const scene::SceneFrame> a_, b_;
    std::shared_ptr<const Frame> frb_;
    InterpPair pr_;
    std::vector<int> partner_;              // per B entry: the A entry, or -1
    std::vector<unsigned char> move_;       // per B entry: 0 not moved (unmatched, jump or cut), 1 moved, 2 moved with its points
    std::vector<Pose> pa_, pb_;             // per B entry: A's and B's pose (matched ones)
    scene::SceneFrame out_;
    std::deque<scene::Mesh> meshes_;
};

}  // namespace enh
