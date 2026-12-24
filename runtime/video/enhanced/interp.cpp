// Frame interpolation for the enhanced 3D path: see interp.h.
#include "interp.h"
#include <algorithm>
#include <array>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <map>
#include <tuple>
#include <unordered_map>

namespace enh {

namespace {

using scene::Entry;
using scene::Mesh;
using s64 = long long;

constexpr double ONE = 65536.0;
constexpr double PI = 3.14159265358979323846;
constexpr double AMBIGUOUS_RESIDUAL = 60.0;    // view-space units left after the camera, for an entry that shares its identity with others (the map's blocks)
constexpr float DEFAULT_JUMP = 400.0f;      // view-space units; see docs/SGL_PATH.md 9.18 for how it was chosen
constexpr double STATIC_POS = 0.75;         // view-space units: an object the camera explains lies this near where D puts it (the measured residual is 0)
constexpr double STATIC_ROT = 0.01;         // and its matrix differs this little (largest element)
constexpr float DEFAULT_SPRITE_JUMP = 64.0f;    // dots
constexpr double SPRITE_KEY_JUMP = 32.0;        // (R9) a pair whose depth key changes this much more than the list's median change crossed two units
constexpr double SPRITE_NEAR = 32.0;            // (R9) dots: a unit's sprite with no partner moves like a paired sprite this near (of about its depth)
constexpr float DEFAULT_ZOOM_LIMIT = 1.25f;     // a focal changing by more than this factor between two lists is a cut (docs 9.21)
constexpr u32 ENTER_SEQ = 0x40000000u;      // the seq of an entry of B drawn before it is A: ENTER_SEQ + its index in B
constexpr double SAME_BLOCK = 1.0;          // view-space units: a map object whose rewritten points stand this near A's (seen from A's camera) is the same block
constexpr double POOL_PAN_CUT = 70.0;       // (9.24) a pair with pool blocks given other blocks (reused > 0) is a cut when the camera moves this far (view-space units)
constexpr double REUSED_BLOCK = 16.0;       // ... this far from them: another block in the same object data; and the farthest a replacing version's centre may be

struct Key {
    u32 submitter, points, polys, attrs, np, nq;
    bool operator<(const Key &o) const {
        return std::tie(submitter, points, polys, attrs, np, nq) < std::tie(o.submitter, o.points, o.polys, o.attrs, o.np, o.nq);
    }
};
Key key_of(const Entry &e) { return {e.submitter, e.mesh.points, e.mesh.polys, e.mesh.attrs, e.mesh.npoints, e.mesh.npolys}; }

bool is_object(const Entry &e) { return e.kind == scene::OBJECT && e.mesh.mesh != nullptr; }

double dot3(const double *a, const double *b) { return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]; }

// an affine view-space matrix as doubles: rows R (row-major 3x3) and the translation t
struct Aff { double R[9]; double t[3]; };

Aff aff_of(const s32 *m)
{
    Aff a;
    for (int i = 0; i < 3; i++) { for (int j = 0; j < 3; j++) a.R[3 * i + j] = m[4 * i + j] / ONE; a.t[i] = m[4 * i + 3] / ONE; }
    return a;
}

void mul3(const double *A, const double *B, double *C)      // C = A * B (row-major 3x3; C distinct from A and B)
{
    for (int i = 0; i < 3; i++) for (int j = 0; j < 3; j++) C[3 * i + j] = A[3 * i] * B[j] + A[3 * i + 1] * B[3 + j] + A[3 * i + 2] * B[6 + j];
}
void mulv(const double *R, const double *v, double *o) { for (int i = 0; i < 3; i++) o[i] = R[3 * i] * v[0] + R[3 * i + 1] * v[1] + R[3 * i + 2] * v[2]; }
void transpose3(const double *A, double *T) { for (int i = 0; i < 3; i++) for (int j = 0; j < 3; j++) T[3 * j + i] = A[3 * i + j]; }
double det3(const double *a)
{
    return a[0] * (a[4] * a[8] - a[5] * a[7]) - a[1] * (a[3] * a[8] - a[5] * a[6]) + a[2] * (a[3] * a[7] - a[4] * a[6]);
}
bool inv3(const double *a, double *o)
{
    double d = det3(a);
    if (std::fabs(d) < 1e-9) return false;
    double k = 1.0 / d;
    o[0] = (a[4] * a[8] - a[5] * a[7]) * k; o[1] = (a[2] * a[7] - a[1] * a[8]) * k; o[2] = (a[1] * a[5] - a[2] * a[4]) * k;
    o[3] = (a[5] * a[6] - a[3] * a[8]) * k; o[4] = (a[0] * a[8] - a[2] * a[6]) * k; o[5] = (a[2] * a[3] - a[0] * a[5]) * k;
    o[6] = (a[3] * a[7] - a[4] * a[6]) * k; o[7] = (a[1] * a[6] - a[0] * a[7]) * k; o[8] = (a[0] * a[4] - a[1] * a[3]) * k;
    return true;
}
// the product of two affine matrices (X * Y: Y first)
Aff aff_mul(const Aff &X, const Aff &Y)
{
    Aff o;
    mul3(X.R, Y.R, o.R);
    mulv(X.R, Y.t, o.t);
    for (int i = 0; i < 3; i++) o.t[i] += X.t[i];
    return o;
}

void rot_to_quat(const double *R, double *q)       // R row-major rotation
{
    double tr = R[0] + R[4] + R[8];
    if (tr > 0) {
        double k = std::sqrt(tr + 1.0) * 2;
        q[0] = 0.25 * k; q[1] = (R[7] - R[5]) / k; q[2] = (R[2] - R[6]) / k; q[3] = (R[3] - R[1]) / k;
    } else if (R[0] > R[4] && R[0] > R[8]) {
        double k = std::sqrt(1.0 + R[0] - R[4] - R[8]) * 2;
        q[0] = (R[7] - R[5]) / k; q[1] = 0.25 * k; q[2] = (R[1] + R[3]) / k; q[3] = (R[2] + R[6]) / k;
    } else if (R[4] > R[8]) {
        double k = std::sqrt(1.0 + R[4] - R[0] - R[8]) * 2;
        q[0] = (R[2] - R[6]) / k; q[1] = (R[1] + R[3]) / k; q[2] = 0.25 * k; q[3] = (R[5] + R[7]) / k;
    } else {
        double k = std::sqrt(1.0 + R[8] - R[0] - R[4]) * 2;
        q[0] = (R[3] - R[1]) / k; q[1] = (R[2] + R[6]) / k; q[2] = (R[5] + R[7]) / k; q[3] = 0.25 * k;
    }
    double n = std::sqrt(q[0] * q[0] + q[1] * q[1] + q[2] * q[2] + q[3] * q[3]);
    for (int i = 0; i < 4; i++) q[i] /= n;
}

void quat_to_rot(const double *q, double *R)
{
    double w = q[0], x = q[1], y = q[2], z = q[3];
    R[0] = 1 - 2 * (y * y + z * z); R[1] = 2 * (x * y - w * z);     R[2] = 2 * (x * z + w * y);
    R[3] = 2 * (x * y + w * z);     R[4] = 1 - 2 * (x * x + z * z); R[5] = 2 * (y * z - w * x);
    R[6] = 2 * (x * z - w * y);     R[7] = 2 * (y * z + w * x);     R[8] = 1 - 2 * (x * x + y * y);
}

// (R9) the nearest rotation to R (row-major, determinant > 0): the polar decomposition's rotation, R <- (R + R^-T) / 2 until it settles
void nearest_rotation(double *R)
{
    for (int it = 0; it < 16; it++) {
        double c[9];                                // the cofactors: R^-T = c / det
        c[0] = R[4] * R[8] - R[5] * R[7]; c[1] = R[5] * R[6] - R[3] * R[8]; c[2] = R[3] * R[7] - R[4] * R[6];
        c[3] = R[2] * R[7] - R[1] * R[8]; c[4] = R[0] * R[8] - R[2] * R[6]; c[5] = R[1] * R[6] - R[0] * R[7];
        c[6] = R[1] * R[5] - R[2] * R[4]; c[7] = R[2] * R[3] - R[0] * R[5]; c[8] = R[0] * R[4] - R[1] * R[3];
        const double det = R[0] * c[0] + R[1] * c[1] + R[2] * c[2];
        if (std::fabs(det) < 1e-9) return;
        double d = 0;
        for (int k = 0; k < 9; k++) {
            const double v = 0.5 * (R[k] + c[k] / det);
            d = std::max(d, std::fabs(v - R[k]));
            R[k] = v;
        }
        if (d < 1e-12) return;
    }
}

// a 3x4 matrix as scale * quaternion * translation; ok = false when its 3x3 is not a rotation times a scale: its normalised columns
// more than `tol` off square (the largest |dot product|; the caller's 9.26 err keeps the rest). Up to 0.03 the columns are the rotation;
// beyond, (R9) the nearest rotation to them
void decompose(const Aff &a, double s[3], double q[4], double t[3], bool &ok, double tol = 0.03, bool *skewed = nullptr)
{
    double c[3][3];                                 // the columns
    for (int j = 0; j < 3; j++) { c[j][0] = a.R[j]; c[j][1] = a.R[3 + j]; c[j][2] = a.R[6 + j]; }
    for (int i = 0; i < 3; i++) t[i] = a.t[i];
    ok = true;
    for (int j = 0; j < 3; j++) {
        s[j] = std::sqrt(dot3(c[j], c[j]));
        if (s[j] < 1e-4) ok = false;
    }
    q[0] = 1; q[1] = q[2] = q[3] = 0;
    if (!ok) return;
    double r[3][3];
    for (int j = 0; j < 3; j++) for (int i = 0; i < 3; i++) r[j][i] = c[j][i] / s[j];
    const double off = std::max({std::fabs(dot3(r[0], r[1])), std::fabs(dot3(r[0], r[2])), std::fabs(dot3(r[1], r[2]))});
    if (off > tol) { ok = false; return; }
    double cx[3] = {r[0][1] * r[1][2] - r[0][2] * r[1][1], r[0][2] * r[1][0] - r[0][0] * r[1][2], r[0][0] * r[1][1] - r[0][1] * r[1][0]};
    if (dot3(cx, r[2]) < 0) {                       // a mirror: the sign goes to the first axis' scale
        s[0] = -s[0];
        for (int i = 0; i < 3; i++) r[0][i] = -r[0][i];
    }
    double R[9];
    for (int i = 0; i < 3; i++) for (int j = 0; j < 3; j++) R[3 * i + j] = r[j][i];
    if (off > 0.03) nearest_rotation(R);
    if (skewed) *skewed = off > 0.03;
    rot_to_quat(R, q);
}

void slerp(const double *a, const double *b0, double t, double *o)
{
    double b[4] = {b0[0], b0[1], b0[2], b0[3]};
    double d = a[0] * b[0] + a[1] * b[1] + a[2] * b[2] + a[3] * b[3];
    if (d < 0) { d = -d; for (double &x : b) x = -x; }
    double wa, wb;
    if (d > 0.9995) { wa = 1 - t; wb = t; }
    else {
        double th = std::acos(d), sn = std::sin(th);
        wa = std::sin((1 - t) * th) / sn; wb = std::sin(t * th) / sn;
    }
    double n = 0;
    for (int i = 0; i < 4; i++) { o[i] = wa * a[i] + wb * b[i]; n += o[i] * o[i]; }
    n = std::sqrt(n);
    for (int i = 0; i < 4; i++) o[i] /= n;
}

s32 to_fix(double v)
{
    double r = std::floor(v * ONE + 0.5);
    return (s32)std::clamp(r, -2147483648.0, 2147483647.0);
}

void put_aff(const Aff &a, s32 *m)
{
    for (int i = 0; i < 3; i++) { for (int j = 0; j < 3; j++) m[4 * i + j] = to_fix(a.R[3 * i + j]); m[4 * i + 3] = to_fix(a.t[i]); }
}

// scale * rotation * translation -> an affine matrix
Aff compose(const double s[3], const double q[4], const double t[3])
{
    Aff a;
    double R[9];
    quat_to_rot(q, R);
    for (int i = 0; i < 3; i++) { for (int j = 0; j < 3; j++) a.R[3 * i + j] = R[3 * i + j] * s[j]; a.t[i] = t[i]; }
    return a;
}

double rot_degrees(const double *qa, const double *qb)
{
    double d = std::fabs(qa[0] * qb[0] + qa[1] * qb[1] + qa[2] * qb[2] + qa[3] * qb[3]);
    return 2 * std::acos(std::min(1.0, d)) * 180.0 / PI;
}

// (R7, P26: the owner's S1 battle 2, the Masked Priest's Tornado at 60 fps) the translation of a move p' = R p + t taken u of the way
// as a screw: R turns by an angle about an axis n; the move is that turn about the line along n through the point c with
// (I - R) c = t's part across n (c = (t_across + cot(angle / 2) n x t_across) / 2), and a slide t_along along n. u of the way it is
// (I - Ru) c + u t_along, Ru the turn u of the way (the caller's slerp). A camera circling a point (the combat cameras around a
// fighter) keeps that point where it is in between; the translation in proportion (u t, before) put the in-between view on the
// chord, the whole picture off to one side by up to |t| x angle / 8 (the Tornado: 52 units and 42 degrees a picture, about 5
// units: the Priest drawn about 10 dots aside in every in-between picture). With no turn (a pan) the two are the same; the
// difference from u t is at most |t| x angle / 8 in between, so a small turn read in a pan moves nothing visibly.
void screw_t(const double q0[4], const double t[3], double u, const double Ru[9], double o[3])
{
    const double sg = q0[0] < 0 ? -1.0 : 1.0;                 // the short way, as slerp() takes it
    const double w = sg * q0[0], v[3] = {sg * q0[1], sg * q0[2], sg * q0[3]};
    const double s = std::sqrt(v[0] * v[0] + v[1] * v[1] + v[2] * v[2]);     // sin(angle / 2)
    const double half = std::atan2(s, w);                    // angle / 2
    if (s < 1e-9 || half < 1e-6) { for (int k = 0; k < 3; k++) o[k] = t[k] * u; return; }
    const double n[3] = {v[0] / s, v[1] / s, v[2] / s};
    const double along = n[0] * t[0] + n[1] * t[1] + n[2] * t[2];
    double ac[3], c[3], rc[3];
    for (int k = 0; k < 3; k++) ac[k] = t[k] - along * n[k];
    const double nx[3] = {n[1] * ac[2] - n[2] * ac[1], n[2] * ac[0] - n[0] * ac[2], n[0] * ac[1] - n[1] * ac[0]};
    const double cot = std::cos(half) / std::sin(half);
    for (int k = 0; k < 3; k++) c[k] = 0.5 * (ac[k] + cot * nx[k]);
    mulv(Ru, c, rc);
    for (int k = 0; k < 3; k++) o[k] = c[k] - rc[k] + u * along * n[k];
}

FILE *trace()      // TEST: SF3PC_INTERP_TRACE=FILE lists each matched pair: list serial, entry, submitter, object data, move, rotation, plain matrices
{
    static FILE *f = getenv("SF3PC_INTERP_TRACE") ? fopen(getenv("SF3PC_INTERP_TRACE"), "w") : nullptr;
    return f;
}

FILE *entry_trace()      // TEST: SF3PC_ENTRY_TRACE=FILE lists, per in-between refresh, each object drawn: its place on screen there, in A and in B
{
    static FILE *f = getenv("SF3PC_ENTRY_TRACE") ? fopen(getenv("SF3PC_ENTRY_TRACE"), "w") : nullptr;
    return f;
}

FILE *sprite_trace()      // TEST: SF3PC_SPRITE_TRACE=FILE lists each sprite pair: list serial, group, the record's place in A and B, the move
{
    static FILE *f = getenv("SF3PC_SPRITE_TRACE") ? fopen(getenv("SF3PC_SPRITE_TRACE"), "w") : nullptr;
    return f;
}

// ---- the camera ----

struct Cam {
    double R[9] = {1, 0, 0, 0, 1, 0, 0, 0, 1};
    double t[3] = {0, 0, 0};
    u32 inliers = 0;
    u32 unique = 0;                         // (R6, P25) of them: objects whose look (object data) is the only one of its kind in A and in B
    bool known = false;
};

bool explained(const Aff &a, const Aff &b, const Cam &c)      // M_B = D M_A, to the tolerances
{
    double p[3];
    mulv(c.R, a.t, p);
    double d2 = 0;
    for (int i = 0; i < 3; i++) { double d = p[i] + c.t[i] - b.t[i]; d2 += d * d; }
    if (d2 > STATIC_POS * STATIC_POS) return false;
    double R[9];
    mul3(c.R, a.R, R);
    for (int i = 0; i < 9; i++) if (std::fabs(R[i] - b.R[i]) > STATIC_ROT) return false;
    return true;
}

// ---- sprites ----

constexpr int SPR_WORDS = 8;            // the coordinate words 6..13 of a VDP1 command

u16 w16(const scene::Rec &r, int w) { return (u16)(r.w[2 * w] << 8 | r.w[2 * w + 1]); }
void set16(scene::Rec &r, int w, int v) { r.w[2 * w] = (u8)(v >> 8); r.w[2 * w + 1] = (u8)v; }
int s16w(const scene::Rec &r, int w) { return (int)(s16)w16(r, w); }

// the command words a sprite command moves by the group's common move (positions), and those that only change by interpolation (sizes)
void sprite_words(u16 ctrl, int &first_pos, u8 &pos_mask, u8 &size_mask)
{
    int cmd = ctrl & 15, zp = (ctrl >> 8) & 15;
    first_pos = 0;
    size_mask = 0;
    if (cmd == 0) pos_mask = 0x03;                          // xa ya
    else if (cmd == 1 && zp != 0) { pos_mask = 0x03; size_mask = 0x0C; }        // the zoom point, then the size
    else if (cmd == 1) pos_mask = 0x33;                     // xa ya, xc yc (two vertices)
    else pos_mask = 0xFF;                                   // the four corners
}

// (R6, P24) a glyph of X003's text (colour mode 1, a look-up table; 16 x 14 dots: the test runtime/app/fontpack.cpp makes)
bool text_glyph(const scene::Rec &r)
{
    const u16 pmod = w16(r, 2), size = w16(r, 5);
    return ((pmod >> 3) & 7) == 1 && ((size >> 8) & 0x3F) * 8 == 16 && (size & 0xFF) == 14;
}

// (R6, P24) a move of whole text rows: every place word's x unchanged, every y by the same multiple of 16 dots (not 0)
bool row_step(const int d[SPR_WORDS], u8 mask)
{
    int dy = 0;
    bool any = false;
    for (int k = 0; k < SPR_WORDS; k++) {
        if (!((mask >> k) & 1)) continue;
        if (!(k & 1)) { if (d[k]) return false; continue; }
        if (!any) { dy = d[k]; any = true; }
        else if (d[k] != dy) return false;
    }
    return any && dy != 0 && dy % 16 == 0;
}

// ---- B's records drawn with A's VDP1 memory ----

// the n bytes at addr (wrapping in the memory) are the same in both memories
bool same_bytes(const u8 *a, const u8 *b, size_t size, u32 addr, u32 n)
{
    if (!size) return false;
    addr %= (u32)size;
    while (n) {
        u32 k = std::min<u32>(n, (u32)size - addr);
        if (memcmp(a + addr, b + addr, k)) return false;
        n -= k; addr = 0;
    }
    return true;
}

// what a slave record reads from VDP1's memory: its texture (and, in colour mode 1, its colour table) and, with Gouraud shading, its
// Gouraud table. 0 when all of it is the same in A's memory as in B's, so the record draws the same from A's memory; else what differs
// (1 the texture, 2 the colour table, 3 the Gouraud table)
int rec_served(const scene::Rec &r, const u8 *va, const u8 *vb, size_t n)
{
    u16 ctrl = w16(r, 0), pmod = w16(r, 2);
    int cmd = ctrl & 15;
    if (cmd <= 2) {                                         // sprites (the slave's textured polygons are distorted sprites)
        int mode = (pmod >> 3) & 7;
        u16 size = w16(r, 5);
        u32 w = ((size >> 8) & 0x3F) * 8u, h = size & 0xFFu;
        u32 bytes = mode <= 1 ? w * h / 2 : mode <= 4 ? w * h : w * h * 2;
        if (!same_bytes(va, vb, n, (u32)w16(r, 4) * 8u, bytes)) return 1;
        if (mode == 1 && !same_bytes(va, vb, n, (u32)w16(r, 3) * 8u, 32)) return 2;
    }
    if ((pmod & 4) && !same_bytes(va, vb, n, (u32)w16(r, 14) * 8u, 8)) return 3;
    return 0;
}

// per entry index: the polygon numbers its own float frame drew (ascending), and whether its records pair with them (one each); `where`:
// each one's place in F->polys
void drawn_lists(const Frame *F, const std::vector<Entry> &E, std::vector<std::vector<u32>> &out, std::vector<char> &ok,
                 std::vector<std::vector<u32>> &where)
{
    out.assign(E.size(), {});
    ok.assign(E.size(), 0);
    where.assign(E.size(), {});
    if (!F) return;
    u32 mx = 0;
    for (const Entry &e : E) mx = std::max(mx, e.seq);
    std::vector<int> at(std::min<size_t>((size_t)mx + 1, (size_t)1 << 22), -1);
    for (size_t i = 0; i < E.size(); i++) if (E[i].seq < at.size()) at[E[i].seq] = (int)i;
    std::vector<std::vector<std::pair<u32, u32>>> got(E.size());
    for (size_t q = 0; q < F->polys.size(); q++) {
        const Poly &p = F->polys[q];
        if (p.entry < at.size() && at[p.entry] >= 0) got[at[p.entry]].emplace_back(p.index, (u32)q);
    }
    for (size_t i = 0; i < E.size(); i++) {
        std::sort(got[i].begin(), got[i].end());
        out[i].reserve(got[i].size()); where[i].reserve(got[i].size());
        for (const auto &g : got[i]) { out[i].push_back(g.first); where[i].push_back(g.second); }
        ok[i] = E[i].kind == scene::OBJECT && E[i].mesh.mesh && out[i].size() == E[i].rec_count;
    }
}

}  // namespace

// TEST (P25/P26, 15 Dec 2026; the front end's --interp-test FILE): each pair's camera candidates (C lines) and the pick (K line)
FILE *g_cand_log = nullptr;
void interp_cand_log(FILE *f) { g_cand_log = f; }

const InterpPair &Interpolator::set_pair(std::shared_ptr<const scene::SceneFrame> a, std::shared_ptr<const scene::SceneFrame> b,
                                         std::shared_ptr<const Frame> fr_a, std::shared_ptr<const Frame> fr_b,
                                         const u8 *vram_a, const u8 *vram_b, size_t vram_n)
{
    a_ = std::move(a); b_ = std::move(b); fra_ = std::move(fr_a); frb_ = std::move(fr_b);
    pr_ = InterpPair();
    partner_.clear(); role_.clear(); pair_b_.clear(); pa_.clear(); pb_.clear(); smoves_.clear(); sprite_follow_.clear();
    enter_.clear(); enter_after_.clear(); hide_a_.clear(); seam_.clear(); b_usable_.clear(); b_rec_at_.clear(); drawn_a_.clear(); drawn_b_.clear();
    drawn_a_ok_.clear(); drawn_b_ok_.clear(); a_index_.clear();
    zoom_ = false; focal_a_ = focal_b_ = 0;
    for (int i = 0; i < 9; i++) cam_r_[i] = (i % 4 == 0) ? 1 : 0;
    cam_t_[0] = cam_t_[1] = cam_t_[2] = 0;
    cam_q_[0] = 1; cam_q_[1] = cam_q_[2] = cam_q_[3] = 0;
    if (!a_ || !b_) return pr_;
    pr_.serial_a = a_->serial; pr_.serial_b = b_->serial;
    const auto &EA = a_->entries, &EB = b_->entries;
    partner_.assign(EB.size(), -1);
    pair_b_.assign(EA.size(), -1);
    role_.assign(EA.size(), 0);
    pa_.resize(EA.size()); pb_.resize(EA.size());
    const float jump = params.jump > 0 ? params.jump : DEFAULT_JUMP;
    std::vector<Aff> MA(EA.size()), MB(EB.size());
    for (size_t i = 0; i < EA.size(); i++) if (is_object(EA[i])) MA[i] = aff_of(EA[i].modelview);
    for (size_t j = 0; j < EB.size(); j++) if (is_object(EB[j])) MB[j] = aff_of(EB[j].modelview);
    // the candidates: A's objects by identity
    std::map<Key, std::vector<int>> cand;
    for (size_t i = 0; i < EA.size(); i++) if (is_object(EA[i])) cand[key_of(EA[i])].push_back((int)i);
    std::vector<const std::vector<int> *> candb(EB.size(), nullptr);       // the candidates of each B object
    for (size_t j = 0; j < EB.size(); j++) {
        if (!is_object(EB[j])) continue;
        pr_.objects++;
        pr_.polys_total += (u32)EB[j].mesh.mesh->polys.size();
        auto it = cand.find(key_of(EB[j]));
        if (it != cand.end()) candb[j] = &it->second;
    }
    // (R6, P25) the objects whose look is the only one of its kind in both lists: a move that is off by one block of a row of look-alikes
    // explains none of them (below, the camera's choice)
    std::vector<char> unique_b(EB.size(), 0);
    std::map<Key, u32> nb_key;                              // B's objects by identity: how many
    for (size_t j = 0; j < EB.size(); j++) if (is_object(EB[j])) nb_key[key_of(EB[j])]++;
    for (size_t j = 0; j < EB.size(); j++) if (candb[j] && candb[j]->size() == 1 && nb_key[key_of(EB[j])] == 1) unique_b[j] = 1;

    // ---- the camera: the one rigid move that the objects which stand still in the world share ----
    Cam cam;
    bool by_game = false;
    if (params.camera) {
        struct Hyp { int cnt = 0; Aff d; };
        std::unordered_map<u64, Hyp> votes;
        std::vector<std::array<double, 9>> invA(EA.size());
        std::vector<char> invok(EA.size(), 0);
        for (size_t i = 0; i < EA.size(); i++) if (is_object(EA[i])) invok[i] = inv3(MA[i].R, invA[i].data()) ? 1 : 0;
        u32 tried = 0;
        for (size_t j = 0; j < EB.size() && tried < 20000; j++) {
            if (!candb[j]) continue;
            for (int i : *candb[j]) {
                if (!invok[i]) continue;
                if (++tried > 20000) break;
                Aff d;
                mul3(MB[j].R, invA[i].data(), d.R);
                bool orth = det3(d.R) > 0.9;
                double T[9], P[9];
                transpose3(d.R, T);
                mul3(T, d.R, P);
                for (int k = 0; k < 9 && orth; k++) orth = std::fabs(P[k] - (k % 4 == 0 ? 1.0 : 0.0)) < 0.12;
                if (!orth) continue;
                {   // (9.29) the matrices stand up to 0.04 off square, so B's over A's is no rotation either: the nearest rotation is the camera's
                    double q4[4], n4 = 0;
                    rot_to_quat(d.R, q4);
                    for (int k = 0; k < 4; k++) n4 += q4[k] * q4[k];
                    n4 = std::sqrt(n4);
                    if (n4 < 1e-9) continue;
                    for (int k = 0; k < 4; k++) q4[k] /= n4;
                    quat_to_rot(q4, d.R);
                }
                double pa[3];
                mulv(d.R, MA[i].t, pa);
                for (int k = 0; k < 3; k++) d.t[k] = MB[j].t[k] - pa[k];
                // the cell: the rotation's four entries and the translation in 6-unit steps
                u64 h = 1469598103934665603ull;
                auto mix = [&](long long v) { h = (h ^ (u64)(v + 1000003)) * 1099511628211ull; };
                mix(std::lround(d.R[0] * 20)); mix(std::lround(d.R[2] * 20)); mix(std::lround(d.R[6] * 20)); mix(std::lround(d.R[8] * 20));
                for (int k = 0; k < 3; k++) mix(std::lround(d.t[k] / 6.0));
                Hyp &hy = votes[h];
                if (hy.cnt++ == 0) hy.d = d;
            }
        }
        std::vector<const Hyp *> top;
        for (auto &kv : votes) top.push_back(&kv.second);
        std::partial_sort(top.begin(), top.begin() + std::min<size_t>(top.size(), 10), top.end(), [](const Hyp *x, const Hyp *y) { return x->cnt > y->cnt; });
        if (top.size() > 10) top.resize(10);
        std::vector<Cam> cs;
        std::vector<int> votes_of;                      // (the candidate log) the vote count; -1 no move, -2 the last pair's move
        for (const Hyp *h : top) { Cam c; memcpy(c.R, h->d.R, sizeof c.R); memcpy(c.t, h->d.t, sizeof c.t); cs.push_back(c); votes_of.push_back(h->cnt); }
        cs.push_back(Cam());                            // no move at all
        votes_of.push_back(-1);
        if (prev_cam_) { Cam c; c.t[0] = prev_cam_t_[0]; c.t[1] = prev_cam_t_[1]; c.t[2] = prev_cam_t_[2]; cs.push_back(c); votes_of.push_back(-2); }
        // (R7, the owner's 60 fps reports) the camera the game set: SGL's matrix as 1ST's look-at left it for each list (sgltap.cpp). An
        // object standing in the world is drawn from it times the object's own matrix, so B's over A's is the move of everything that
        // stands still: the camera's, read rather than voted. Its nearest rotation as the votes' (the matrices stand a little off square)
        int game_k = -1;
        if (params.game_camera && a_->st.look && b_->st.look) {
            const Aff VA = aff_of(a_->st.look_m), VB = aff_of(b_->st.look_m);
            double iv[9], q4[4], n4 = 0;
            Cam g;
            if (inv3(VA.R, iv)) {
                mul3(VB.R, iv, g.R);
                rot_to_quat(g.R, q4);
                for (int k = 0; k < 4; k++) n4 += q4[k] * q4[k];
                n4 = std::sqrt(n4);
                if (n4 > 1e-9) {
                    for (int k = 0; k < 4; k++) q4[k] /= n4;
                    quat_to_rot(q4, g.R);
                    double pa[3];
                    mulv(g.R, VA.t, pa);
                    for (int k = 0; k < 3; k++) g.t[k] = VB.t[k] - pa[k];
                    cs.push_back(g);
                    votes_of.push_back(-3);
                    game_k = (int)cs.size() - 1;
                }
            }
        }
        for (Cam &c : cs) {
            u32 n = 0, u = 0;
            // (9.25) the candidate's translation is refined to what the objects it explains say: the median over them of B's place less the
            // rotated A's (a candidate that explains an object within the tolerance, 0.75 unit, may stand that far from where the object really
            // went: a still scene was drawn with a camera drifting by the tolerance, every in-between picture off the two real ones). Twice,
            // the second time with the objects the refined move explains.
            for (int pass = 0; pass < 3; pass++) {
                std::vector<std::pair<double, double>> dv[3];      // (value, weight)
                n = 0; u = 0;
                for (size_t j = 0; j < EB.size(); j++) {
                    if (!candb[j]) continue;
                    for (int i : *candb[j]) {
                        if (!explained(MA[i], MB[j], c)) continue;
                        double p[3];
                        mulv(c.R, MA[i].t, p);
                        const double z = std::max(std::fabs(MA[i].t[2]), 1.0), wt = 1.0 / (z * z);       // (9.28) as the eye sees it: a near object's place counts by its dots
                        for (int k = 0; k < 3; k++) dv[k].push_back({MB[j].t[k] - p[k], wt});
                        n++;
                        u += unique_b[j];
                        break;
                    }
                }
                if (pass == 2 || n < 3) break;
                for (int k = 0; k < 3; k++) {
                    std::sort(dv[k].begin(), dv[k].end());
                    double tot = 0, acc = 0;
                    for (const auto &x : dv[k]) tot += x.second;
                    c.t[k] = dv[k].back().first;
                    for (const auto &x : dv[k]) { acc += x.second; if (acc >= tot * 0.5) { c.t[k] = x.first; break; } }       // the weighted median
                }
            }
            c.inliers = n;
            c.unique = u;
        }
        // (R6, P25) the choice is R5's again: preferring the candidates that explain the most objects of a look of their own (r6
        // e7418bc) changed no pair on the battle map of the owner's S1 battle 2 at 60 fps (window runs A and B, 14 Dec) but 218 pairs
        // of its combat scenes, nearly all for the worse: a fighter's parts are each of a look of their own, and the move of one
        // fighter was taken for the camera's (docs/SGL_PATH.md 9.31). P25 stays open; Cam::unique is still counted (the log's camuniq)
        // the most objects explained; among those within 10% of it the move nearest the last pair's (a steady camera), else the smallest
        // (R7) the game's camera whenever both lists have it. The vote took one fighter's parts for the camera in S1 battle 2's combat
        // scenes (25 pairs: 15 parts against the true move's 6 to 13 objects; 32 more where nearly everything moves, the game's camera
        // explaining 1 or 2 objects and the vote 3 to 6 parts), and every such pair's game camera was the true one. Not when no object at
        // all stands still under it while 10 or more share another move: that list was not drawn with it (2 pairs of the run, at scene
        // changes); then the vote as below
        u32 best_n = 0;
        for (const Cam &c : cs) best_n = std::max(best_n, c.inliers);
        const bool game_pick = game_k >= 0 && !(cs[(size_t)game_k].inliers == 0 && best_n >= 10);
        by_game = game_pick;
        const Cam *pick = game_pick ? &cs[(size_t)game_k] : nullptr;
        double pick_score = 1e300;
        for (const Cam &c : cs) {
            if (game_pick) break;
            if ((double)c.inliers < best_n * 0.9) continue;
            double dd = 0;
            for (int k = 0; k < 3; k++) { double d = c.t[k] - (prev_cam_ ? prev_cam_t_[k] : 0.0); dd += d * d; }
            double ang = 0;
            { double q[4]; rot_to_quat(c.R, q); ang = rot_degrees(q, std::array<double, 4>{1, 0, 0, 0}.data()); }
            double score = dd + ang * 1000.0 - (c.inliers == best_n ? 1e-6 : 0);
            if (score < pick_score) { pick_score = score; pick = &c; }
        }
        if (pick) cam = *pick;
        cam.known = game_pick || cam.inliers >= 3;       // (R7) the game's camera is known with any count
        if (g_cand_log) {       // TEST: the candidates as they stood (rotation as a quaternion w x y z, the translation, the counts) and the pick
            u32 na = 0, nb = 0, nu = 0;
            for (const auto &e : EA) na += is_object(e) ? 1u : 0u;
            for (const auto &e : EB) nb += is_object(e) ? 1u : 0u;
            for (char c : unique_b) nu += c ? 1u : 0u;
            for (size_t k = 0; k < cs.size(); k++) {
                double q[4];
                rot_to_quat(cs[k].R, q);
                fprintf(g_cand_log, "C a=%u b=%u k=%zu votes=%d inl=%u uniq=%u t=%.4f,%.4f,%.4f q=%.6f,%.6f,%.6f,%.6f\n", a_->serial, b_->serial, k,
                        votes_of[k], cs[k].inliers, cs[k].unique, cs[k].t[0], cs[k].t[1], cs[k].t[2], q[0], q[1], q[2], q[3]);
            }
            fprintf(g_cand_log, "K a=%u b=%u pick=%d known=%d best=%u objects=%u,%u unique_b=%u game=%d\n", a_->serial, b_->serial,
                    pick ? (int)(pick - cs.data()) : -1, cam.known ? 1 : 0, best_n, na, nb, nu, game_k);
        }
        if (!cam.known) { cam = Cam(); }
    }
    memcpy(cam_r_, cam.R, sizeof cam_r_); memcpy(cam_t_, cam.t, sizeof cam_t_);
    rot_to_quat(cam.R, cam_q_);
    pr_.cam_known = cam.known;
    pr_.cam_inliers = cam.inliers;
    pr_.cam_unique = cam.unique;
    pr_.cam_game = by_game && cam.known;
    pr_.cam_move = (float)std::sqrt(dot3(cam.t, cam.t));
    pr_.cam_degrees = (float)rot_degrees(cam_q_, std::array<double, 4>{1, 0, 0, 0}.data());
    prev_cam_ = cam.known;
    if (cam.known) memcpy(prev_cam_t_, cam.t, sizeof prev_cam_t_);

    // ---- the pairs ----
    struct P { double d; int ia, ib; };
    std::vector<P> prs;
    for (size_t j = 0; j < EB.size(); j++) {            // the objects the camera alone explains
        if (!candb[j]) continue;
        for (int i : *candb[j]) {
            if (!explained(MA[i], MB[j], cam)) continue;
            double p[3], d2 = 0;
            mulv(cam.R, MA[i].t, p);
            for (int k = 0; k < 3; k++) { double d = p[k] + cam.t[k] - MB[j].t[k]; d2 += d * d; }
            prs.push_back({d2, i, (int)j});
        }
    }
    std::sort(prs.begin(), prs.end(), [](const P &x, const P &y) { return x.d < y.d; });
    std::vector<char> usedA(EA.size(), 0), stat(EB.size(), 0);
    for (const P &p : prs) {
        if (usedA[p.ia] || partner_[p.ib] >= 0) continue;
        usedA[p.ia] = 1; partner_[p.ib] = p.ia; stat[p.ib] = 1;
    }
    // (R7, the owner's house flicker and bridge surface, 15 Dec 2026) the same object drawn with another attribute table: the same
    // submitter, points and polygons, the camera explaining it. The game swaps an object's attribute table between lists (S2 50's roof
    // pieces, S1 battle 2's crates), and the identity includes it: such an object had no partner of its own kind, and the pass below
    // took another copy with A's table, anywhere on the map, for its move (S2 50.16, refresh 2936: a roof piece paired 317 units and
    // 90 degrees away, drawn turned across the path in between)
    {
        std::map<std::tuple<u32, u32, u32, u32, u32>, std::vector<int>> shape;
        auto shape_of = [](const Entry &e) { return std::make_tuple(e.submitter, e.mesh.points, e.mesh.polys, e.mesh.npoints, e.mesh.npolys); };
        for (size_t i = 0; i < EA.size(); i++) if (is_object(EA[i]) && !usedA[i]) shape[shape_of(EA[i])].push_back((int)i);
        std::vector<P> var;
        for (size_t j = 0; j < EB.size(); j++) {
            if (!is_object(EB[j]) || partner_[j] >= 0) continue;
            auto it = shape.find(shape_of(EB[j]));
            if (it == shape.end()) continue;
            for (int i : it->second) {
                if (EA[i].mesh.attrs == EB[j].mesh.attrs || !explained(MA[i], MB[j], cam)) continue;    // (the same table: the pass above)
                double p[3], d2 = 0;
                mulv(cam.R, MA[i].t, p);
                for (int k = 0; k < 3; k++) { double d = p[k] + cam.t[k] - MB[j].t[k]; d2 += d * d; }
                var.push_back({d2, i, (int)j});
            }
        }
        std::sort(var.begin(), var.end(), [](const P &x, const P &y) { return x.d < y.d; });
        for (const P &p : var) {
            if (usedA[p.ia] || partner_[p.ib] >= 0) continue;
            usedA[p.ia] = 1; partner_[p.ib] = p.ia; stat[p.ib] = 1;
            pr_.variants++;
        }
    }
    // the others, objects that move by themselves: the nearest in A's camera frame (B's place seen with the camera's move taken out)
    prs.clear();
    double RT[9];
    transpose3(cam.R, RT);
    for (size_t j = 0; j < EB.size(); j++) {
        if (!candb[j] || partner_[j] >= 0) continue;
        double q[3], r[3];
        for (int k = 0; k < 3; k++) q[k] = MB[j].t[k] - cam.t[k];
        mulv(RT, q, r);
        bool shared = candb[j]->size() > 1;
        for (int i : *candb[j]) {
            if (usedA[i]) continue;
            double d2 = 0;
            for (int k = 0; k < 3; k++) { double d = r[k] - MA[i].t[k]; d2 += d * d; }
            if (shared && d2 > AMBIGUOUS_RESIDUAL * AMBIGUOUS_RESIDUAL) continue;     // one of several look-alikes, and none is near where it should be
            prs.push_back({d2, i, (int)j});
        }
    }
    std::sort(prs.begin(), prs.end(), [](const P &x, const P &y) { return x.d < y.d; });
    for (const P &p : prs) {
        if (usedA[p.ia] || partner_[p.ib] >= 0) continue;
        usedA[p.ia] = 1; partner_[p.ib] = p.ia;
    }
    if (FILE *et = entry_trace()) {
        // TEST: each pair the second pass made among look-alikes: its residual, and each candidate's place and turn left after the camera
        // (what the first pass's test, STATIC_POS and STATIC_ROT, measured)
        for (size_t j = 0; j < EB.size(); j++) {
            if (!candb[j] || stat[j] || partner_[j] < 0 || (candb[j]->size() < 2 && nb_key[key_of(EB[j])] < 2)) continue;
            fprintf(et, "U %u..%u b=%zu a=%d sub=%08X pts=%08X nA=%zu nB=%u:", a_->serial, b_->serial, j, partner_[j], EB[j].submitter,
                    EB[j].mesh.points, candb[j]->size(), nb_key[key_of(EB[j])]);
            int shown = 0;
            for (int i : *candb[j]) {
                if (++shown > 6) break;
                double p[3], d2 = 0, R[9], rot = 0;
                mulv(cam.R, MA[i].t, p);
                for (int k = 0; k < 3; k++) { double d = p[k] + cam.t[k] - MB[j].t[k]; d2 += d * d; }
                mul3(cam.R, MA[i].R, R);
                for (int k = 0; k < 9; k++) rot = std::max(rot, std::fabs(R[k] - MB[j].R[k]));
                fprintf(et, " a%d pos=%.2f rot=%.4f%s", i, std::sqrt(d2), rot, usedA[i] && i != partner_[j] ? "u" : "");
            }
            fprintf(et, "\n");
        }
    }
    // the map's submitters: those with objects the camera explains (their objects stand still in the world)
    std::vector<u32> subs;
    for (size_t j = 0; j < EB.size(); j++) if (stat[j] && std::find(subs.begin(), subs.end(), EB[j].submitter) == subs.end()) subs.push_back(EB[j].submitter);
    auto map_sub = [&](u32 s) { return std::find(subs.begin(), subs.end(), s) != subs.end(); };
    // an object's points in A's camera frame (B's seen with the camera's move taken out): the largest distance between the two versions' points
    auto geo_dev = [&](int ia, int j) {
        const Mesh &ma = *EA[ia].mesh.mesh, &mb = *EB[j].mesh.mesh;
        double worst = 0;
        for (size_t k = 0; k < ma.points.size() && k < mb.points.size(); k++) {
            double pa[3] = {ma.points[k].x / ONE, ma.points[k].y / ONE, ma.points[k].z / ONE}, pb[3] = {mb.points[k].x / ONE, mb.points[k].y / ONE, mb.points[k].z / ONE};
            double ga[3], gb[3], q[3], r[3];
            mulv(MA[ia].R, pa, ga);
            mulv(MB[j].R, pb, gb);
            for (int c = 0; c < 3; c++) { ga[c] += MA[ia].t[c]; q[c] = gb[c] + MB[j].t[c] - cam.t[c]; }
            mulv(RT, q, r);
            double d2 = 0;
            for (int c = 0; c < 3; c++) d2 += (r[c] - ga[c]) * (r[c] - ga[c]);
            worst = std::max(worst, d2);
        }
        return std::sqrt(worst);
    };
    // each pair's move
    u32 jumps = 0;
    std::vector<char> over(EB.size(), 0);            // (R9) a part that turns more than model_cut degrees: its model's pose is cut
    for (size_t j = 0; j < EB.size(); j++) {
        const Entry &e = EB[j];
        if (!is_object(e)) continue;
        if (partner_[j] < 0) { pr_.unmatched++; continue; }
        int ia = partner_[j];
        const Entry &f = EA[ia];
        const Mesh &MSA = *f.mesh.mesh, &MSB = *e.mesh.mesh;
        // (phase 4) an object of the map whose points the game rewrote (the same object data and counts, another content): when its points
        // stand where A's stood (seen from A's camera) it is the same block re-based: it stands still (the camera alone moves it, A's points);
        // when they stand far from them (more than a block's step) the game put another block into the same object data (a pool of blocks):
        // the two are not a pair (A's stays in the world with the camera, B's comes as a block entering the view)
        // (9.23) also an object that is no map submitter's but moves by itself (the camera does not explain it) while its points were rewritten
        // to stand far from A's: a pool slot given another block (PD / S3 battle 13.4: 12 blocks sliding 128 units in between, the picture broke)
        bool same_block = false;
        if (params.enter && !params.pair_old && (map_sub(e.submitter) || !stat[j]) && MSA.key != MSB.key && MSA.points.size() == MSB.points.size()
            && MSA.polys.size() == MSB.polys.size() && !MSB.points.empty()) {
            double g = geo_dev(ia, (int)j);
            if (g < SAME_BLOCK) same_block = true;
            else if (g > REUSED_BLOCK) { partner_[j] = -1; pr_.unmatched++; pr_.reused++; continue; }
        }
        pr_.matched++;
        pair_b_[ia] = (int)j;
        if (same_block) { stat[j] = 1; pr_.rebased++; }
        bool moved_by_itself = !stat[j];
        double dist = 0, deg = 0;
        if (moved_by_itself) {
            // B's place in A's camera frame: D^-1 M_B
            Aff Bp;
            double q[3];
            for (int k = 0; k < 3; k++) q[k] = MB[j].t[k] - cam.t[k];
            mulv(RT, q, Bp.t);
            mul3(RT, MB[j].R, Bp.R);
            Pose &A = pa_[ia], &B = pb_[ia];
            // (R9, the owner's "slight flicking of defender models during combat scenes") the combat models' matrices stand up to 0.12 off
            // square (the game's fixed-point hierarchy). Taken element by element, the in-between of two poses turned by an angle shrinks
            // the part by cos(angle / 2): 13 % at 60 degrees, and parts the game snaps round at a hit (S1 battle 1, the list pair 12534..12535,
            // up to 173 degrees) collapsed nearly flat for one refresh; and the jump limit (max_degrees) never saw them. Poses up to
            // pose_skew off square now take the nearest rotation (the err below keeps the rest). TEST (--interp-pose-skew 0.03): as before
            bool skew_a = false, skew_b = false;
            decompose(MA[ia], A.s, A.q, A.t, A.ok, params.pose_skew, &skew_a);
            decompose(Bp, B.s, B.q, B.t, B.ok, params.pose_skew, &skew_b);
            if (A.ok && B.ok && (skew_a || skew_b)) pr_.poses_skewed++;
            // (9.26) a pose drops what is not a rotation times a scale (a matrix whose columns are up to 0.03 off square): the difference
            // from the real matrix is kept, so the pose at u = 0 and u = 1 is the matrix itself and in between the difference runs from A's to B's
            for (int w = 0; w < 2; w++) {
                Pose &Q = w ? B : A;
                const Aff &M = w ? Bp : MA[ia];
                for (int k = 0; k < 9; k++) Q.err[k] = 0;
                if (Q.ok) {
                    Aff cq = compose(Q.s, Q.q, Q.t);
                    for (int k = 0; k < 9; k++) Q.err[k] = M.R[k] - cq.R[k];
                }
            }
            double dx = B.t[0] - A.t[0], dy = B.t[1] - A.t[1], dz = B.t[2] - A.t[2];
            dist = std::sqrt(dx * dx + dy * dy + dz * dz);
            if (A.ok && B.ok) deg = rot_degrees(A.q, B.q);
            if (params.model_cut > 0 && deg > params.model_cut) over[j] = 1;
            if (trace()) fprintf(trace(), "%u %u %u %08X %.2f %.1f %d\n", pr_.serial_b, e.seq, e.submitter, e.mesh.points, dist, deg, (int)(A.ok && B.ok));
            pr_.max_move = std::max(pr_.max_move, (float)dist);
            pr_.max_degrees = std::max(pr_.max_degrees, (float)deg);
            if (dist > jump || deg > params.max_degrees) { pr_.jumped++; jumps++; continue; }
            role_[ia] = 1;
            if (!A.ok || !B.ok) pr_.fallback++;
        } else pr_.statics++;
        pr_.interpolated++;
        pr_.polys_interp += (u32)e.mesh.mesh->polys.size();
        // the points the game rewrote: the same counts, another content
        if (!same_block && MSA.key != MSB.key && MSA.points.size() == MSB.points.size() && MSA.polys.size() == MSB.polys.size() && !MSB.points.empty()) {
            double worst = 0;
            for (size_t k = 0; k < MSB.points.size(); k++) {
                double px = (MSB.points[k].x - MSA.points[k].x) / ONE, py = (MSB.points[k].y - MSA.points[k].y) / ONE, pz = (MSB.points[k].z - MSA.points[k].z) / ONE;
                worst = std::max(worst, std::sqrt(px * px + py * py + pz * pz));
            }
            if (worst <= jump) { role_[ia] |= 2; pr_.points++; }
        }
    }

    // (R9, the lead's rule of 24 Dec 2026) a model whose pose is cut: at a hit X014 cuts the defender's animation (x014_anim_seek,
    // 0x06097490), and all its parts change pose between two pictures. Part by part, those that turned past max_degrees stayed at A's pose
    // and the rest were drawn half way: the model came apart, or stood in a pose the game never shows, for one refresh (S1 refresh 26592,
    // lists 12791..12792: 22 of the defender's 26 parts turned more than 60 degrees, 11 more than 90). When a part turns more than
    // model_cut degrees (90: in the S1, S2 and S3 combat runs the largest turns below it are 87 degrees, of one to three parts; the
    // hits' cut poses turn 110 to 177), every part of its model keeps A's pose for the refresh (with the camera's move, as a still
    // object): the other model, the camera and the scenery stay smooth. A model is a run of consecutive object entries of one X014
    // model in B's list (Entry::x014_model, the model x014_part_draw drew them for); other objects are interpolated part by part.
    // (X014's animation id +0x66 and clock +0x5C do not mark these cuts: at lists 12792 and 12535 the model keeps its animation and
    // its clock moves one step; the turn comes from the animation itself.) TEST (--interp-model-cut 0): part by part, as before
    if (params.model_cut > 0)
        for (size_t j = 0; j < EB.size();) {
            if (!is_object(EB[j]) || !EB[j].x014_model) { j++; continue; }
            size_t k = j;
            bool cut = false;
            while (k < EB.size() && is_object(EB[k]) && EB[k].x014_model == EB[j].x014_model) cut |= over[k++] != 0;
            if (cut) {
                u32 n = 0;
                for (size_t m = j; m < k; m++) {
                    const int ia = partner_[m];
                    if (ia < 0 || !role_[ia]) continue;
                    if (role_[ia] & 1) n++;
                    role_[ia] = 0;
                }
                pr_.models_held++;
                pr_.parts_held += n;
                if (trace()) fprintf(trace(), "H %u entries %zu..%zu model %08X parts held %u\n", pr_.serial_b, j, k - 1, EB[j].x014_model, n);
            }
            j = k;
        }

    // ---- the sprites: textured sprite commands of the master's 2D ----
    {
        struct Rf { u32 rec, group; int cx, cy; u16 ctrl, size, srca, colr, key; int x0, y0, x1, y1; };
        auto gather = [&](const scene::SceneFrame &F, std::vector<Rf> &out, std::map<std::tuple<u32, u8, u16>, u32> &groups) {
            for (const Entry &e : F.entries) {
                if (e.kind == scene::OBJECT) continue;
                for (u32 k = 0; k < e.rec_count; k++) {
                    u32 ri = e.rec_first + k;
                    const scene::Rec &r = F.recs[ri];
                    u16 ctrl = w16(r, 0);
                    int cmd = ctrl & 15;
                    if (cmd > 2) continue;
                    Rf f;
                    f.rec = ri; f.ctrl = ctrl; f.size = w16(r, 5); f.srca = w16(r, 4); f.colr = w16(r, 3);
                    if (cmd == 2) {
                        f.cx = (s16w(r, 6) + s16w(r, 8) + s16w(r, 10) + s16w(r, 12)) / 4;
                        f.cy = (s16w(r, 7) + s16w(r, 9) + s16w(r, 11) + s16w(r, 13)) / 4;
                    } else { f.cx = s16w(r, 6); f.cy = s16w(r, 7); }
                    // (R9) the depth key (0: a sprite of the 2D, a window's piece) and the box it covers (for the window rule below)
                    f.key = r.key();
                    if (cmd == 2) {
                        f.x0 = f.x1 = s16w(r, 6); f.y0 = f.y1 = s16w(r, 7);
                        for (int k = 1; k < 4; k++) {
                            f.x0 = std::min(f.x0, s16w(r, 6 + 2 * k)); f.x1 = std::max(f.x1, s16w(r, 6 + 2 * k));
                            f.y0 = std::min(f.y0, s16w(r, 7 + 2 * k)); f.y1 = std::max(f.y1, s16w(r, 7 + 2 * k));
                        }
                    } else if (cmd == 1 && ((ctrl >> 8) & 15) == 0) {
                        f.x0 = std::min(s16w(r, 6), s16w(r, 10)); f.x1 = std::max(s16w(r, 6), s16w(r, 10));
                        f.y0 = std::min(s16w(r, 7), s16w(r, 11)); f.y1 = std::max(s16w(r, 7), s16w(r, 11));
                    } else if (cmd == 1) {              // the zoom point and the drawn size: a box about the point that holds it at any anchor
                        const int w = std::abs(s16w(r, 8)), h = std::abs(s16w(r, 9));
                        f.x0 = f.cx - w; f.x1 = f.cx + w; f.y0 = f.cy - h; f.y1 = f.cy + h;
                    } else {
                        f.x0 = f.cx; f.y0 = f.cy;
                        f.x1 = f.cx + ((f.size >> 8) & 0x3F) * 8 - 1; f.y1 = f.cy + (f.size & 0xFF) - 1;
                    }
                    auto gk = std::make_tuple(e.submitter, e.kind, (u16)(ctrl & 15));
                    auto it = groups.find(gk);
                    if (it == groups.end()) it = groups.emplace(gk, (u32)groups.size()).first;
                    f.group = it->second;
                    out.push_back(f);
                }
            }
        };
        std::map<std::tuple<u32, u8, u16>, u32> groups;
        std::vector<Rf> SA, SB;
        gather(*a_, SA, groups);
        gather(*b_, SB, groups);
        pr_.sprites = (u32)SB.size();
        const double limit = params.sprite_jump > 0 ? params.sprite_jump : DEFAULT_SPRITE_JUMP;
        const u32 ng = (u32)groups.size();
        std::vector<std::vector<int>> ga(ng), gb(ng);
        for (size_t i = 0; i < SA.size(); i++) ga[SA[i].group].push_back((int)i);
        for (size_t j = 0; j < SB.size(); j++) gb[SB[j].group].push_back((int)j);
        std::vector<int> mate(SB.size(), -1);           // per B sprite: its A partner
        std::vector<int> mate_a(SA.size(), -1);
        auto compat = [&](const Rf &x, const Rf &y) { return (x.ctrl & 0x0F3F) == (y.ctrl & 0x0F3F) && x.size == y.size; };
        // (9.27) the same sprite in another group: the groups are the submitter's entries, and a window that opens may have its pieces in
        // other entries in B than in A (a frame's corners in one group in A and in the next in B). The group alignment then paired the
        // corners with the new, larger window's pieces (moves of 9 and 40 dots) and the group's common move, which A's unmatched sprites
        // follow, moved the portrait inside the frame by 20 dots. A sprite whose twin in the other list (the same words, texture, colour and
        // place) stands in another group, with no twin in its own, is that twin's partner and stands still.
        std::vector<int> pre(SB.size(), -1), pre_a(SA.size(), -1);
        {
            auto ident = [&](const Rf &x, const Rf &y) {
                if (!compat(x, y) || x.srca != y.srca || x.colr != y.colr) return false;
                const scene::Rec &ra = a_->recs[x.rec], &rb = b_->recs[y.rec];
                for (int k = 6; k < 6 + SPR_WORDS; k++) if (w16(ra, k) != w16(rb, k)) return false;
                return true;
            };
            std::vector<char> a_own(SA.size(), 0), b_own(SB.size(), 0);     // has a twin in its own group
            for (size_t j = 0; j < SB.size(); j++)
                for (int i : ga[SB[j].group]) if (ident(SA[i], SB[j])) { a_own[i] = 1; b_own[j] = 1; }
            for (size_t j = 0; j < SB.size(); j++) {
                if (b_own[j]) continue;
                for (size_t i = 0; i < SA.size(); i++) {
                    if (a_own[i] || pre_a[i] >= 0 || SA[i].group == SB[j].group || !ident(SA[i], SB[j])) continue;
                    pre[j] = (int)i; pre_a[i] = (int)j;
                    break;
                }
            }
            for (u32 g = 0; g < ng; g++) {
                ga[g].erase(std::remove_if(ga[g].begin(), ga[g].end(), [&](int i) { return pre_a[i] >= 0; }), ga[g].end());
                gb[g].erase(std::remove_if(gb[g].begin(), gb[g].end(), [&](int j) { return pre[j] >= 0; }), gb[g].end());
            }
        }
        // the alignment of one group: the lists keep their order from one frame to the next, so the pairing is a monotone alignment
        // that minimises the places' distances (after the common move) with a gap price of half the limit
        auto align = [&](double shx, double shy, double lim, bool collect, std::vector<double> *dxs, std::vector<double> *dys) {
            std::fill(mate.begin(), mate.end(), -1);
            std::fill(mate_a.begin(), mate_a.end(), -1);
            for (size_t j = 0; j < SB.size(); j++) if (pre[j] >= 0) { mate[j] = pre[j]; mate_a[pre[j]] = (int)j; }
            const double gap = lim * 0.5;
            std::vector<float> dp;
            std::vector<signed char> bt;
            for (u32 g = 0; g < ng; g++) {
                const auto &LA = ga[g], &LB = gb[g];
                size_t na = LA.size(), nb = LB.size();
                if (!na || !nb || na * nb > 250000) continue;
                dp.assign((na + 1) * (nb + 1), 0.0f);
                bt.assign((na + 1) * (nb + 1), 0);
                for (size_t i = 0; i <= na; i++) for (size_t j = 0; j <= nb; j++) {
                    size_t c = i * (nb + 1) + j;
                    if (!i && !j) continue;
                    float best = 1e30f; signed char how = 0;
                    if (i && j) {
                        const Rf &x = SA[LA[i - 1]], &y = SB[LB[j - 1]];
                        if (compat(x, y)) {
                            double dx = y.cx - x.cx - shx, dy = y.cy - x.cy - shy;
                            double cost = std::sqrt(dx * dx + dy * dy) + (x.srca != y.srca ? 8.0 : 0.0) + (x.colr != y.colr ? 4.0 : 0.0);
                            if (cost <= lim) { best = dp[(i - 1) * (nb + 1) + j - 1] + (float)cost; how = 1; }
                        }
                    }
                    if (i) { float v = dp[(i - 1) * (nb + 1) + j] + (float)gap; if (v < best) { best = v; how = 2; } }
                    if (j) { float v = dp[i * (nb + 1) + j - 1] + (float)gap; if (v < best) { best = v; how = 3; } }
                    dp[c] = best; bt[c] = how;
                }
                size_t i = na, j = nb;
                while (i || j) {
                    signed char how = bt[i * (nb + 1) + j];
                    if (how == 1) { mate[LB[j - 1]] = LA[i - 1]; mate_a[LA[i - 1]] = LB[j - 1]; i--; j--; }
                    else if (how == 2) i--;
                    else j--;
                }
            }
            if (collect)
                for (size_t j = 0; j < SB.size(); j++) if (mate[j] >= 0) {
                    dxs->push_back(SB[j].cx - SA[mate[j]].cx); dys->push_back(SB[j].cy - SA[mate[j]].cy);
                }
        };
        auto median = [](std::vector<double> &v) { if (v.empty()) return 0.0; std::nth_element(v.begin(), v.begin() + v.size() / 2, v.end()); return v[v.size() / 2]; };
        std::vector<double> dxs, dys;
        align(0, 0, limit * 2, true, &dxs, &dys);
        double shx = median(dxs), shy = median(dys);
        align(shx, shy, limit, false, nullptr, nullptr);
        // (R9, the owner's "sprites flickering when holding down the camera rotation, once every 360 degrees or so", and the lead's
        // measures of 24 Dec 2026) four ways the battle map's units were drawn off their path for one refresh while the camera turns. The
        // alignment above pairs within a group and keeps the lists' order; then:
        // 1. Depth. The units' sprites carry a depth key (record word 15). Two units whose order in the list changed between the pictures
        //    were paired crosswise (one unit's upper half with the other's: lists 3553 and 3554, keys 03C8 -> 0421 and 0419 -> 03CC, drawn
        //    15 to 20 dots off). Of the R9 rotation run's keyed pairs, those whose key changed more than 0x20 beyond the list's median change
        //    were crossed in 85 of 89 (their move disagreed with their neighbours'); below that, in 4 % of them. Such a pair is undone here
        //    and its sprites take part in step 2.
        // TEST (--interp-sprite-depth 0): as R9 (steps 1 and 4's units)
        double key_move = 0;                            // the list's median change of the depth key (the camera's move in depth)
        bool key_known = false;
        if (params.sprite_depth) {
            std::vector<double> kd;
            for (size_t j = 0; j < SB.size(); j++)
                if (mate[j] >= 0 && pre[j] < 0 && SB[j].key && SA[mate[j]].key) kd.push_back((double)SB[j].key - SA[mate[j]].key);
            if (kd.size() >= 4) { key_move = median(kd); key_known = true; }
            if (key_known)
                for (size_t j = 0; j < SB.size(); j++) {
                    const int i = mate[j];
                    if (i < 0 || pre[j] >= 0 || !SB[j].key || !SA[i].key) continue;
                    if (std::fabs((double)SB[j].key - SA[i].key - key_move) > SPRITE_KEY_JUMP) { mate[j] = -1; mate_a[i] = -1; pr_.sprites_depth_refused++; }
                }
        }
        // 2. Groups and mirrors. The units' bodies come from more than one submitter: in each picture one body is sent by another
        //    function, and which body that is changes from picture to picture (S1 battle 2: submitters 0603CCCC and 06039F7C), so a body
        //    that changed groups had no partner (lists 3550 and 3551: a unit that moved 1 dot was drawn 14 dots off). And every half turn
        //    the units face the other way: the same texture and size with the other flip bits (CMDCTRL 0x30; list 3554: A1A0 0012 -> 0002,
        //    drawn 15 dots off). The sprites left without a partner pair with a look-alike left without one in the other list, in any
        //    group: the same CMDCTRL but for the flip bits, size, texture, colour, both with a depth key or both without, and by step 1's
        //    rule; the nearest first, within the limit after the common move. A pair whose flip bits differ is drawn with A's record
        //    moved as a whole (A's flip until B).
        // TEST (--interp-sprite-regroup 0): as R9
        if (params.sprite_regroup) {
            auto look = [&](const Rf &x, const Rf &y) {
                return ((x.ctrl ^ y.ctrl) & 0x0F0F) == 0 && x.size == y.size && x.srca == y.srca && x.colr == y.colr && (x.key == 0) == (y.key == 0);
            };
            std::vector<int> la, lb;
            for (size_t i = 0; i < SA.size(); i++) if (mate_a[i] < 0) la.push_back((int)i);
            for (size_t j = 0; j < SB.size(); j++) if (mate[j] < 0) lb.push_back((int)j);
            std::vector<std::tuple<double, int, int>> cand;
            if (la.size() * lb.size() <= 250000)
                for (int i : la)
                    for (int j : lb) {
                        if (!look(SA[i], SB[j])) continue;
                        if (key_known && SA[i].key && std::fabs((double)SB[j].key - SA[i].key - key_move) > SPRITE_KEY_JUMP) continue;
                        double dx = SB[j].cx - SA[i].cx - shx, dy = SB[j].cy - SA[i].cy - shy, d = std::sqrt(dx * dx + dy * dy);
                        if (d <= limit) cand.emplace_back(d, i, j);
                    }
            std::sort(cand.begin(), cand.end());
            for (const auto &[d, i, j] : cand)
                if (mate_a[i] < 0 && mate[j] < 0) { mate_a[i] = j; mate[j] = i; pr_.sprites_regrouped++; }
        }
        // 3. Windows. A window's pieces are many look-alikes (its edges, the letters); when it slides farther than their spacing, the
        //    alignment pairs some pieces with their neighbours' look-alikes, and the window was drawn torn for a refresh (S2 combat, list
        //    7839: the "Blaze L1" window slides 60 dots; its corners moved 30, edge pieces -5, letters 13 to 17). A window is a set of
        //    sprites without a depth key whose boxes touch in A. When one slide T takes at least 90 % of its pieces onto look-alikes in B
        //    (within 1 dot) and the alignment paired any of them otherwise, its pieces are paired by T (a piece with no look-alike at T
        //    follows T), so the window moves as one; a slide farther than the limit (after the common move) leaves the whole window at A's
        //    place for the refresh. A window whose pieces move each their own way (one that opens or closes, a marker that spreads) has no
        //    such slide and keeps the alignment's pairs: its pieces move together or not at all.
        // TEST (--interp-sprite-window 0): as R9
        std::vector<char> hold_a(SA.size(), 0);
        std::vector<std::array<double, 2>> win_t(SA.size(), {0.0, 0.0});
        std::vector<char> win_follow(SA.size(), 0);
        if (params.sprite_window) {
            std::vector<int> W;
            for (size_t i = 0; i < SA.size(); i++) if (!SA[i].key) W.push_back((int)i);
            if (W.size() <= 2000) {
                std::vector<int> root(W.size());
                for (size_t k = 0; k < W.size(); k++) root[k] = (int)k;
                auto find = [&](int a) { while (root[a] != a) a = root[a] = root[root[a]]; return a; };
                for (size_t a = 0; a < W.size(); a++)
                    for (size_t b = a + 1; b < W.size(); b++) {
                        const Rf &x = SA[W[a]], &y = SA[W[b]];
                        if (x.x0 <= y.x1 + 1 && y.x0 <= x.x1 + 1 && x.y0 <= y.y1 + 1 && y.y0 <= x.y1 + 1) root[find((int)a)] = find((int)b);
                    }
                std::map<int, std::vector<int>> windows;
                for (size_t k = 0; k < W.size(); k++) windows[find((int)k)].push_back(W[k]);
                std::vector<int> WB;                                    // B's sprites without a depth key
                for (size_t j = 0; j < SB.size(); j++) if (!SB[j].key) WB.push_back((int)j);
                auto same = [&](const Rf &x, const Rf &y) { return x.ctrl == y.ctrl && x.size == y.size && x.srca == y.srca && x.colr == y.colr; };
                for (const auto &[w, mem] : windows) {
                    if (mem.size() < 4 || mem.size() * WB.size() > 400000) continue;
                    // the slides that take a piece onto a look-alike (one vote per piece and slide)
                    std::map<std::pair<int, int>, int> votes;
                    for (int i : mem) {
                        std::vector<std::pair<int, int>> mine;
                        for (int j : WB) {
                            if (!same(SA[i], SB[j])) continue;
                            const int tx = SB[j].cx - SA[i].cx, ty = SB[j].cy - SA[i].cy;
                            if (std::abs(tx) > 2 * limit || std::abs(ty) > 2 * limit) continue;
                            if (std::find(mine.begin(), mine.end(), std::make_pair(tx, ty)) == mine.end()) mine.emplace_back(tx, ty);
                        }
                        for (const auto &t : mine) votes[t]++;
                    }
                    std::vector<std::pair<int, std::pair<int, int>>> cands;     // the slides with the most votes first
                    for (const auto &[t, v] : votes) if (v * 10 >= (int)mem.size() * 9) cands.push_back({-v, t});
                    std::sort(cands.begin(), cands.end());
                    // each piece's look-alike at T (within 1 dot), a look-alike of B taken once: the slide must take 90 % of the pieces onto
                    // look-alikes of their own (identical pieces at one place that spread out take one); the pieces the alignment paired otherwise
                    std::pair<int, int> T{0, 0};
                    std::vector<int> at;
                    int differ = 0, found = 0;
                    bool slide = false;
                    for (size_t c = 0; c < cands.size() && c < 3 && !slide; c++) {
                        T = cands[c].second;
                        at.assign(mem.size(), -1);
                        std::vector<int> taken;
                        differ = 0; found = 0;
                        for (size_t k = 0; k < mem.size(); k++) {
                            const int i = mem[k];
                            for (int j : WB) {
                                if (!same(SA[i], SB[j]) || std::abs(SB[j].cx - SA[i].cx - T.first) > 1 || std::abs(SB[j].cy - SA[i].cy - T.second) > 1) continue;
                                if (std::find(taken.begin(), taken.end(), j) != taken.end()) continue;
                                if (at[k] < 0 || mate[j] == i) at[k] = j;
                            }
                            if (at[k] >= 0) { found++; taken.push_back(at[k]); }
                            if (at[k] >= 0 ? mate_a[i] != at[k] : mate_a[i] >= 0) differ++;
                        }
                        slide = found * 10 >= (int)mem.size() * 9;
                    }
                    if (!slide || !differ) continue;
                    if (std::hypot(T.first - shx, T.second - shy) > limit) {        // too far: the window stays at A's place
                        for (int i : mem) hold_a[i] = 1;
                        pr_.sprite_windows_held++;
                    } else {
                        for (size_t k = 0; k < mem.size(); k++) {
                            const int i = mem[k], j = at[k];
                            if (mate_a[i] >= 0 && mate_a[i] != j) mate[mate_a[i]] = -1;
                            mate_a[i] = -1;
                            if (j >= 0) {
                                if (mate[j] >= 0) mate_a[mate[j]] = -1;
                                mate_a[i] = j; mate[j] = i;
                            } else { win_follow[i] = 1; win_t[i] = {(double)T.first, (double)T.second}; }
                        }
                        pr_.sprite_windows_slid++;
                    }
                    if (sprite_trace()) {
                        int x0 = SA[mem[0]].x0, y0 = SA[mem[0]].y0, x1 = SA[mem[0]].x1, y1 = SA[mem[0]].y1;
                        for (int i : mem) { x0 = std::min(x0, SA[i].x0); y0 = std::min(y0, SA[i].y0); x1 = std::max(x1, SA[i].x1); y1 = std::max(y1, SA[i].y1); }
                        fprintf(sprite_trace(), "%u window %s: %zu pieces, slide (%d,%d) for %d, %d paired otherwise, box (%d,%d)-(%d,%d)\n",
                                pr_.serial_b, hold_a[mem[0]] ? "held" : "slid", mem.size(), T.first, T.second, found, differ, x0, y0, x1, y1);
                    }
                }
            }
        }
        // per group: the common move of its pairs
        std::vector<double> gx(ng, 0.0), gy(ng, 0.0);
        for (u32 g = 0; g < ng; g++) {
            std::vector<double> xs, ys;
            for (int j : gb[g]) if (mate[j] >= 0) { xs.push_back(SB[j].cx - SA[mate[j]].cx); ys.push_back(SB[j].cy - SA[mate[j]].cy); }
            if (xs.size() >= 2) { gx[g] = median(xs); gy[g] = median(ys); }
        }
        for (size_t j = 0; j < SB.size(); j++) {
            if (mate[j] < 0) {
                pr_.sprites_unmatched++;
                bool far = false;
                for (int i : ga[SB[j].group]) far |= compat(SA[i], SB[j]);
                if (far) pr_.sprites_far++;
                continue;
            }
            pr_.sprites_matched++;
            const Rf &x = SA[mate[j]];
            const Rf &y = SB[j];
            const scene::Rec &ra = a_->recs[x.rec], &rb = b_->recs[y.rec];
            SpriteMove mv;
            mv.rec_a = x.rec; mv.moves = false;
            int first; u8 pm, sm;
            sprite_words(x.ctrl, first, pm, sm);
            const bool mirrored = ((x.ctrl ^ y.ctrl) & 0x30) != 0;     // (R9, step 2) A's record moved as a whole: its places by the centre's move
            if (mirrored) pr_.sprites_mirrored++;
            for (int k = 0; k < SPR_WORDS; k++) {
                mv.d[k] = 0;
                if (mirrored) { if ((pm >> k) & 1) mv.d[k] = (k & 1) ? y.cy - x.cy : y.cx - x.cx; }
                else if (((pm | sm) >> k) & 1) mv.d[k] = s16w(rb, 6 + k) - s16w(ra, 6 + k);
                mv.moves |= mv.d[k] != 0;
            }
            mv.key_a = ra.key(); mv.key_b = rb.key();
            mv.moves |= mv.key_a != mv.key_b;
            // (R6, P24: the owner's "Levelup text lines appear to jump up/down") the game moves a message window's lines a whole row in one
            // picture (X014's message: the bottom line up 16 dots, decomp s3/x014.c x014_message); drawn between, the line stood halfway
            // between the rows for a refresh, a place the game never shows. Text glyphs on such a step stay at A's place; a window that
            // slides keeps its text moving with it (that is no whole-row step)
            if (mv.moves && text_glyph(ra) && text_glyph(rb) && row_step(mv.d, pm | sm)) { mv.moves = false; pr_.sprites_text_held++; }
            if (mv.moves && hold_a[mate[j]]) { mv.moves = false; pr_.sprites_window_held++; }        // (R9, step 3)
            if (mv.moves) { smoves_.push_back(mv); pr_.sprites_moved++; }
            if (sprite_trace()) fprintf(sprite_trace(), "%u g%u rec %u->%u (%d,%d)->(%d,%d) key %04X->%04X\n", pr_.serial_b, y.group, x.rec, y.rec, x.cx, x.cy, y.cx, y.cy, mv.key_a, mv.key_b);
        }
        for (size_t i = 0; i < SA.size(); i++) {         // the sprites of A with no partner follow their group's common move
            if (mate_a[i] >= 0 || hold_a[i]) continue;
            if (win_follow[i]) { sprite_follow_.push_back({SA[i].rec, {win_t[i][0], win_t[i][1]}}); continue; }      // (R9, step 3)
            // (R9) 4. A unit's sprite (a depth key) with no partner: the group's common move is the move of sprites anywhere on the map
            // (while the camera turns, the far ones' 25 to 30 dots). It moves like its nearest paired sprite of about its depth within
            // SPRITE_NEAR dots (its other half, its shadow), else it stays at A's place. Windows (no key) keep the common move (9.27)
            if (params.sprite_depth && SA[i].key) {
                int best = -1;
                double bd = SPRITE_NEAR + 0.5;
                for (size_t k = 0; k < SA.size(); k++) {
                    if (mate_a[k] < 0 || !SA[k].key || std::abs((int)SA[k].key - (int)SA[i].key) > SPRITE_KEY_JUMP) continue;
                    const double d = std::hypot((double)(SA[k].cx - SA[i].cx), (double)(SA[k].cy - SA[i].cy));
                    if (d < bd) { bd = d; best = (int)k; }
                }
                if (best < 0) { pr_.sprites_unit_held++; continue; }
                const double nx = SB[mate_a[best]].cx - SA[best].cx, ny = SB[mate_a[best]].cy - SA[best].cy;
                pr_.sprites_unit_near++;
                if (nx != 0 || ny != 0) sprite_follow_.push_back({SA[i].rec, {nx, ny}});
                continue;
            }
            double mx = gx[SA[i].group], my = gy[SA[i].group];
            if (mx == 0 && my == 0) continue;
            sprite_follow_.push_back({SA[i].rec, {mx, my}});
        }
    }

    // ---- the projection: a focal that changes a little (a zoom) is interpolated, a larger change is a cut ----
    focal_a_ = a_->st.focal; focal_b_ = b_->st.focal;
    pr_.focal_a = focal_a_; pr_.focal_b = focal_b_;
    {
        std::vector<s32> kinds;
        for (const Entry &e : EA) if (is_object(e) && std::find(kinds.begin(), kinds.end(), e.focal) == kinds.end()) kinds.push_back(e.focal);
        pr_.focal_kinds = (u32)kinds.size();
    }
    bool focal_cut = false;
    if (focal_a_ != focal_b_) {
        const double zl = params.zoom_limit > 0 ? params.zoom_limit : DEFAULT_ZOOM_LIMIT;
        double lo = std::min(focal_a_, focal_b_), hi = std::max(focal_a_, focal_b_);
        focal_cut = !params.zoom || lo <= 0 || hi / lo > zl;
        zoom_ = !focal_cut;
    }

    // ---- cuts: the pair is drawn as A ----
    if (a_->st.window[0] != b_->st.window[0] || a_->st.window[1] != b_->st.window[1]) { pr_.cut = true; pr_.why = "window"; }
    else if (focal_cut) { pr_.cut = true; pr_.why = "focal"; }
    else if (cam.known && (pr_.cam_move > params.cam_move || pr_.cam_degrees > params.cam_degrees)) { pr_.cut = true; pr_.why = "camera"; }
    else if (pr_.matched && jumps * 2 > pr_.matched) { pr_.cut = true; pr_.why = "jumps"; }
    // (9.24) pool blocks given other blocks during a long pan: the entering blocks and the leaving ones do not agree in the in-between picture
    else if (pr_.reused > 0 && cam.known && pr_.cam_move >= POOL_PAN_CUT) { pr_.cut = true; pr_.why = "pool pan"; }
    // no camera could be found for a scene of many objects (nothing in it stands still in the world): the objects would each move
    // their own way, so the whole frame is drawn as A
    else if (params.camera && !cam.known && pr_.objects >= 10 && pr_.matched * 10 < pr_.objects * 7) { pr_.cut = true; pr_.why = "no camera"; }
    else if (!params.camera && pr_.objects >= 10 && pr_.unmatched * 10 > pr_.objects * 3) { pr_.cut = true; pr_.why = "unmatched"; }
    if (pr_.cut) {
        std::fill(role_.begin(), role_.end(), (unsigned char)0);
        smoves_.clear(); sprite_follow_.clear();
        for (int k = 0; k < 9; k++) cam_r_[k] = (k % 4 == 0) ? 1 : 0;
        cam_t_[0] = cam_t_[1] = cam_t_[2] = 0;
        cam_q_[0] = 1; cam_q_[1] = cam_q_[2] = cam_q_[3] = 0;
        zoom_ = false;
    }
    pr_.zoom = zoom_;

    // ---- the polygons each list's own frame drew (the record pairing), and what B adds before it is A ----
    drawn_lists(fra_.get(), EA, drawn_a_, drawn_a_ok_, where_a_);
    drawn_lists(frb_.get(), EB, drawn_b_, drawn_b_ok_, where_b_);
    {
        u32 mx = 0;
        for (const Entry &e : EA) mx = std::max(mx, e.seq);
        a_index_.assign(std::min<size_t>((size_t)mx + 1, (size_t)1 << 22), -1);
        for (size_t i = 0; i < EA.size(); i++) if (EA[i].seq < a_index_.size()) a_index_[EA[i].seq] = (int)i;
    }
    b_usable_.assign(b_->recs.size(), 0);
    b_grda_.assign(b_->recs.size(), -1);
    b_rec_at_.assign(b_->recs.size(), -1);
    have_b_mem_ = vram_b && vram_n;
    const bool bm = params.b_mem && have_b_mem_ && !params.pair_old;
    if (params.enter && !params.pair_old && !pr_.cut && fra_ && frb_ && vram_a && vram_b && vram_n) {
        // the entering objects: an object of B with no partner whose submitter also draws objects the camera explains (the map's blocks),
        // drawn after the A entry that the B object before it pairs with (so the push order is B's as far as A has it)
        // B's records that may be drawn: what each reads from VDP1's memory is the same in A's memory. The slave writes the Gouraud tables of
        // lit polygons anew each frame, so a B record's table is mostly not where A's memory has it; when A's own records use a table with
        // the same four colours, the record takes that table's address instead (the same colours, read from A's memory)
        std::unordered_map<u64, u16> a_gouraud;              // A's objects' Gouraud tables: their 8 bytes -> CMDGRDA
        for (const Entry &e : EA) {
            if (!is_object(e)) continue;
            for (u32 k = 0; k < e.rec_count; k++) {
                const scene::Rec &r = a_->recs[e.rec_first + k];
                if (!(w16(r, 2) & 4)) continue;
                u32 at = ((u32)w16(r, 14) * 8u) % (u32)vram_n;
                if (at + 8 > vram_n) continue;
                u64 v;
                memcpy(&v, vram_a + at, 8);
                a_gouraud.emplace(v, w16(r, 14));
            }
        }
        std::map<std::tuple<u16, u16, u16, u16, u16, u16>, std::pair<int, int>> served;     // -> (why, the Gouraud address to use or -1)
        auto look = [&](u32 ri) {
            const scene::Rec &r = b_->recs[ri];
            auto k = std::make_tuple((u16)(w16(r, 0) & 15), w16(r, 2), w16(r, 3), w16(r, 4), w16(r, 5), w16(r, 14));
            auto it = served.find(k);
            if (it == served.end()) {
                int why = rec_served(r, vram_a, vram_b, vram_n), grda = -1;
                if (why == 3) {
                    u32 at = ((u32)w16(r, 14) * 8u) % (u32)vram_n;
                    u64 v = 0;
                    if (at + 8 <= vram_n) memcpy(&v, vram_b + at, 8);
                    auto g = at + 8 <= vram_n ? a_gouraud.find(v) : a_gouraud.end();
                    if (g != a_gouraud.end()) { why = 0; grda = g->second; }
                }
                it = served.emplace(k, std::make_pair(why, grda)).first;
            }
            const int why = it->second.first;
            b_usable_[ri] = why == 0;
            b_grda_[ri] = it->second.second;
            pr_.b_recs++;
            if (!why) { pr_.b_recs_usable++; if (it->second.second >= 0) pr_.b_gouraud_moved++; }
            else if (why == 1) pr_.b_fail_tex++;
            else if (why == 2) pr_.b_fail_lut++;
            else pr_.b_fail_gouraud++;
            return why == 0;
        };
        // an object's place for this: its points' centre in A's camera frame (the matrix alone says nothing for a pool of blocks whose
        // points carry the place)
        auto centre = [&](const Aff &M, const Mesh &m, bool b_side, double out[3]) {
            double c[3] = {0, 0, 0};
            for (const scene::Point &p : m.points) { c[0] += p.x / ONE; c[1] += p.y / ONE; c[2] += p.z / ONE; }
            if (!m.points.empty()) for (double &v : c) v /= (double)m.points.size();
            double g[3];
            mulv(M.R, c, g);
            for (int k = 0; k < 3; k++) g[k] += M.t[k];
            if (!b_side) { for (int k = 0; k < 3; k++) out[k] = g[k]; return; }
            double q[3];
            for (int k = 0; k < 3; k++) q[k] = g[k] - cam.t[k];
            double RTb[9];
            transpose3(cam.R, RTb);
            mulv(RTb, q, out);
        };
        // A's objects with no partner, by submitter. A B object near one of them replaces it: the game swapped its object data there (a
        // block's other level of detail, an animation). In between, the block is drawn as B's version (A's is hidden), so it agrees with its
        // entering neighbours, which are B's (drawn next to A's version, their shared edges need not meet: a crack)
        std::vector<int> lone_a;
        std::vector<std::array<double, 3>> lone_c;
        for (size_t i = 0; i < EA.size(); i++)
            if (is_object(EA[i]) && pair_b_[i] < 0) {
                lone_a.push_back((int)i);
                lone_c.emplace_back();
                centre(MA[i], *EA[i].mesh.mesh, false, lone_c.back().data());
            }
        std::vector<char> lone_used(EA.size(), 0);
        hide_a_.assign(EA.size(), 0);
        // (9.23) a map block that moves by itself while its neighbours stand still: their shared edges part by up to a dot in between
        // (the game's own pictures are whole: VDP1 draws edges), the float polygons leave water dots along them
        seam_.assign(EA.size(), 0);
        for (size_t i = 0; i < EA.size(); i++) if (is_object(EA[i]) && (role_[i] & 1) && map_sub(EA[i].submitter)) seam_[i] = 1;
        int last_a = -1;
        for (size_t j = 0; j < EB.size(); j++) {
            if (!is_object(EB[j])) continue;
            if (partner_[j] >= 0) { last_a = partner_[j]; continue; }
            if (!map_sub(EB[j].submitter)) continue;
            double r[3];
            centre(MB[j], *EB[j].mesh.mesh, true, r);
            int rep = -1;
            double best = REUSED_BLOCK * REUSED_BLOCK;
            for (size_t n = 0; n < lone_a.size(); n++) {
                int i = lone_a[n];
                if (EA[i].submitter != EB[j].submitter || lone_used[i]) continue;
                double d2 = 0;
                for (int k = 0; k < 3; k++) { double d = r[k] - lone_c[n][k]; d2 += d * d; }
                if (d2 < best) { best = d2; rep = i; }
            }
            // drawn only whole: every record of the polygons B drew for it served by A's memory (no object with holes). (13 Dec 2026)
            // With B's memory (bm) every record serves: those A's memory does not serve read B's (b_mem); each is still looked at
            bool whole = drawn_b_ok_[j], served = whole;
            for (u32 k = 0; k < EB[j].rec_count && whole && (served || bm); k++) served = look(EB[j].rec_first + k) && served;
            if (!bm) whole = served;
            else if (whole && !served) pr_.entering_b_mem++;
            if (rep >= 0) {
                if (!whole) { pr_.replaced_kept++; continue; }      // A's version stays for the pair
                lone_used[rep] = 1;
                hide_a_[rep] = 1;
                pr_.replaced++;
                enter_.push_back((int)j);
                enter_after_.push_back(rep);                        // (in A's version's place in the order)
                continue;
            }
            if (!whole) { pr_.entering_left++; continue; }
            enter_.push_back((int)j);
            enter_after_.push_back(last_a);
        }
        pr_.entering = (u32)enter_.size() - pr_.replaced;
        for (size_t j = 0; j < EB.size(); j++) {
            int ia = partner_[j];
            if (ia < 0 || !drawn_b_ok_[j] || !drawn_a_ok_[ia]) continue;
            const auto &LA = drawn_a_[ia], &LB = drawn_b_[j];
            for (size_t pos = 0; pos < LB.size(); pos++)
                if (!std::binary_search(LA.begin(), LA.end(), LB[pos])) look(EB[j].rec_first + (u32)pos);
        }
    }
    return pr_;
}

const scene::SceneFrame &Interpolator::build(float t, const Reader &rd, Frame &fr, List &L)
{
    b_mem_.clear(); from_b_mem_ = 0;
    const bool bm = params.b_mem && have_b_mem_ && !params.pair_old;
    const double t_real = std::clamp((double)t, 0.0, 1.0);
    // the entries moved u of the way (u = t_real: the refresh's real geometry)
    auto place = [&](double u) {
    out_ = *a_;                                     // (the entries, records and state of A; textures bound later by the caller)
    meshes_.clear();
    if (t_real > 0) {
        // the camera at u: a rotation from the identity towards D and (R7, P26) the translation of D's screw u of the way
        static const double ID[4] = {1, 0, 0, 0};
        double q[4];
        slerp(ID, cam_q_, u, q);
        Aff Dt;
        quat_to_rot(q, Dt.R);
        screw_t(cam_q_, cam_t_, u, Dt.R, Dt.t);
        const bool cam_moves = cam_t_[0] != 0 || cam_t_[1] != 0 || cam_t_[2] != 0 || cam_q_[0] != 1;
        for (size_t i = 0; i < out_.entries.size(); i++) {
            Entry &e = out_.entries[i];
            if (!is_object(e)) continue;
            unsigned char role = role_[i];
            if (!params.at_a && i < seam_.size()) e.seam = (u8)seam_[i];
            Aff P = aff_of(a_->entries[i].modelview);
            bool changed = cam_moves;
            if (role & 1) {                         // an object that moves by itself: its own move in A's camera frame
                const Pose &A = pa_[i], &B = pb_[i];
                if (u == 0) {
                    // (t = 0 geometry: A's matrix as it is)
                } else if (A.ok && B.ok) {
                    double s[3], qq[4], tr[3];
                    for (int k = 0; k < 3; k++) { s[k] = A.s[k] + (B.s[k] - A.s[k]) * u; tr[k] = A.t[k] + (B.t[k] - A.t[k]) * u; }
                    slerp(A.q, B.q, u, qq);
                    P = compose(s, qq, tr);
                    for (int k = 0; k < 9; k++) P.R[k] += (1 - u) * A.err[k] + u * B.err[k];      // (9.26)
                } else {
                    // (not a rotation times a scale: element by element) B's matrix in A's camera frame
                    const Entry &eb = b_->entries[pair_b_[i]];
                    Aff Bm = aff_of(eb.modelview), Bp;
                    double RT[9], qv[3];
                    transpose3(cam_r_, RT);
                    for (int k = 0; k < 3; k++) qv[k] = Bm.t[k] - cam_t_[k];
                    mulv(RT, qv, Bp.t);
                    mul3(RT, Bm.R, Bp.R);
                    for (int k = 0; k < 9; k++) P.R[k] += (Bp.R[k] - P.R[k]) * u;
                    for (int k = 0; k < 3; k++) P.t[k] += (Bp.t[k] - P.t[k]) * u;
                }
                changed = true;
            }
            if (cam_moves) P = aff_mul(Dt, P);
            if (changed) put_aff(P, e.modelview);
            if (role & 2) {
                const Mesh &MA = *a_->entries[i].mesh.mesh, &MB = *b_->entries[pair_b_[i]].mesh.mesh;
                meshes_.emplace_back(MA);
                Mesh &M = meshes_.back();
                for (size_t k = 0; k < M.points.size(); k++) {
                    M.points[k].x = (s32)std::floor(MA.points[k].x + (double)(MB.points[k].x - MA.points[k].x) * u + 0.5);
                    M.points[k].y = (s32)std::floor(MA.points[k].y + (double)(MB.points[k].y - MA.points[k].y) * u + 0.5);
                    M.points[k].z = (s32)std::floor(MA.points[k].z + (double)(MB.points[k].z - MA.points[k].z) * u + 0.5);
                }
                for (size_t k = 0; k < M.polys.size() && k < MB.polys.size(); k++) {
                    bool same = true;
                    for (int c = 0; c < 4; c++) same &= MB.polys[k].v[c] == MA.polys[k].v[c];
                    if (!same) continue;
                    double n[3], len0 = 0, len = 0;
                    for (int c = 0; c < 3; c++) {
                        double nb = MB.polys[k].n[c];
                        len0 += nb * nb;
                        n[c] = MA.polys[k].n[c] + (nb - MA.polys[k].n[c]) * u;
                        len += n[c] * n[c];
                    }
                    if (len < 1e-9) continue;
                    double k2 = std::sqrt(len0 / len);
                    for (int c = 0; c < 3; c++) M.polys[k].n[c] = (s32)std::floor(n[c] * k2 + 0.5);
                }
                e.mesh.mesh = &M;
            }
        }
        // the sprites: A's records moved the way u of the way to B's
        for (const SpriteMove &m : smoves_) {
            scene::Rec &r = out_.recs[m.rec_a];
            int first; u8 pm, sm;
            sprite_words(w16(r, 0), first, pm, sm);
            for (int k = 0; k < SPR_WORDS; k++) {
                if (!(((pm | sm) >> k) & 1) || m.d[k] == 0) continue;
                set16(r, 6 + k, s16w(r, 6 + k) + (int)std::floor(m.d[k] * u + 0.5));
            }
            int key = m.key_a + (int)std::floor((m.key_b - m.key_a) * u + 0.5);
            set16(r, 15, std::clamp(key, 0, 65535));
        }
        for (const auto &f : sprite_follow_) {
            scene::Rec &r = out_.recs[f.first];
            int first; u8 pm, sm;
            sprite_words(w16(r, 0), first, pm, sm);
            for (int k = 0; k < SPR_WORDS; k++) {
                if (!((pm >> k) & 1)) continue;
                double d = (k & 1) ? f.second.second : f.second.first;
                set16(r, 6 + k, s16w(r, 6 + k) + (int)std::floor(d * u + 0.5));
            }
        }
        // the zoom: every entry drawn with A's focal takes the focal u of the way to B's (the projection, the near limit and the depth bias
        // the front end makes from it follow)
        const s32 focal_u = zoom_ ? (s32)std::floor((double)focal_a_ + (double)(focal_b_ - focal_a_) * u + 0.5) : focal_a_;
        if (zoom_) {
            for (Entry &e : out_.entries) if (e.focal == focal_a_) e.focal = focal_u;
            out_.st.focal = focal_u;
        }
        // the objects entering the view: B's place seen from A's camera (D^-1 M_B), then the camera's move to u; drawn after the A entry
        // their B neighbour pairs with
        if (!enter_.empty()) {
            // A's versions of the objects B's versions replace are not drawn (in the A-position check they are: B's have no place in A)
            if (!params.at_a)
                for (size_t i = 0; i < out_.entries.size() && i < hide_a_.size(); i++)
                    if (hide_a_[i]) { out_.entries[i].mesh.mesh = nullptr; out_.entries[i].rec_count = 0; }
            double RT[9];
            transpose3(cam_r_, RT);
            std::vector<Entry> merged;
            merged.reserve(out_.entries.size() + enter_.size());
            size_t k = 0;
            auto add = [&](int j) {
                Entry e = b_->entries[j];
                Aff Bm = aff_of(e.modelview), Bp;
                double qv[3];
                for (int c = 0; c < 3; c++) qv[c] = Bm.t[c] - cam_t_[c];
                mulv(RT, qv, Bp.t);
                mul3(RT, Bm.R, Bp.R);
                put_aff(cam_moves ? aff_mul(Dt, Bp) : Bp, e.modelview);
                if (zoom_ && e.focal == focal_b_) e.focal = focal_u;
                e.seq = ENTER_SEQ + (u32)j;
                e.seam = 1;                             // (9.23: B's version beside neighbours that are A's)
                e.rec_first = 0; e.rec_count = 0;       // (its polygons take B's records one by one in the pairing below)
                merged.push_back(e);
            };
            while (k < enter_.size() && enter_after_[k] < 0) add(enter_[k++]);
            for (size_t i = 0; i < out_.entries.size(); i++) {
                merged.push_back(out_.entries[i]);
                while (k < enter_.size() && enter_after_[k] <= (int)i) add(enter_[k++]);
            }
            while (k < enter_.size()) add(enter_[k++]);
            out_.entries.swap(merged);
        }
    }
    };
    // the old pairing rule (--interp-pair-old 1, test): an entry whose polygons differ from the ones A's frame drew loses all its records
    auto differing = [&](const Frame &f) {
        std::vector<u32> lose;
        if (!fra_) return lose;
        std::map<u32, std::vector<u32>> mine, theirs;
        for (const Poly &p : f.polys) mine[p.entry].push_back(p.index);
        for (const Poly &p : fra_->polys) theirs[p.entry].push_back(p.index);
        for (Entry &e : out_.entries) {
            if (e.kind != scene::OBJECT || !e.mesh.mesh) continue;
            auto m = mine.find(e.seq), th = theirs.find(e.seq);
            bool same = (m == mine.end() && th == theirs.end()) || (m != mine.end() && th != theirs.end() && m->second == th->second);
            if (!same) lose.push_back(e.seq);
        }
        return lose;
    };
    std::vector<u32> lose;
    const bool two_pass = params.at_a && params.pair_old && t_real > 0;
    if (two_pass) {                                 // the decisions at the real geometry first
        place(t_real);
        front_build(out_, rd, fr);
        lose = differing(fr);
    }
    // TEST (--interp-at-a): every decision of this refresh is taken at its real t, but the geometry stays at t = 0 (A's places)
    place(params.at_a ? 0.0 : t_real);
    front_build(out_, rd, fr);
    if (params.pair_old && !two_pass) lose = differing(fr);
    // the records pair with the polygons by their number in the mesh: an entry's records are those of the polygons A's own frame drew (in
    // their order), so a polygon A drew keeps A's record (its texture, colour and Gouraud words are A's, read from A's VDP1 memory). A
    // polygon A did not draw (it turns or comes into view between the lists) takes B's record of it when B drew it and A's memory holds
    // what that record reads as B's did (phase 4); else it is left out, and appears when it is A. An entering object's polygons take B's
    // records the same way. (An entry whose own record count differs from A's polygon count was unpaired in A's own picture: it stays so.)
    if (params.pair_old) {
        if (!fra_) { for (Entry &e : out_.entries) if (e.kind == scene::OBJECT) e.rec_count = 0; }
        else for (Entry &e : out_.entries) if (e.kind == scene::OBJECT && std::find(lose.begin(), lose.end(), e.seq) != lose.end()) e.rec_count = 0;
        partner_dropped_ = 0;
        build_list(out_, fr, L);
        return out_;
    }
    std::vector<s32> partner(fr.polys.size(), -1);
    std::vector<const Poly *> ref(fr.polys.size(), nullptr);    // (13 Dec 2026) each polygon in its record's own frame (build_list)
    auto own = [](const Frame *F, const std::vector<std::vector<u32>> &W, int e, size_t pos) -> const Poly * {
        if (!F || e < 0 || (size_t)e >= W.size() || pos >= W[e].size() || W[e][pos] >= F->polys.size()) return nullptr;
        return &F->polys[W[e][pos]];
    };
    if (!fra_) {
        for (Entry &e : out_.entries) if (e.kind == scene::OBJECT) e.rec_count = 0;
        partner_dropped_ = 0;
    } else {
        std::map<u32, const Entry *> by_seq;
        for (const Entry &e : out_.entries) if (e.kind == scene::OBJECT && e.mesh.mesh) by_seq[e.seq] = &e;
        std::vector<char> drop(fr.polys.size(), 0);
        partner_dropped_ = 0; from_b_ = 0;
        std::fill(b_rec_at_.begin(), b_rec_at_.end(), -1);
        for (size_t k = 0; k < fr.polys.size(); k++) {
            const Poly &p = fr.polys[k];
            auto en = by_seq.find(p.entry);
            if (en == by_seq.end()) continue;
            const Entry &e = *en->second;
            int jb = -1;                                    // B's entry whose record may serve
            if (e.seq >= ENTER_SEQ) {
                // (the A-position check: an entering object has no place in A, so its polygons are left out there. Drawn at the place it would
                // have had, a corner of one can show at the screen's edge where the game's own cull left it out of A's picture: docs 9.21)
                if (params.at_a) { drop[k] = 1; partner_dropped_++; continue; }
                jb = (int)(e.seq - ENTER_SEQ);
            } else {
                int ia = e.seq < a_index_.size() ? a_index_[e.seq] : -1;
                if (ia < 0 || !drawn_a_ok_[ia]) continue;   // unpaired in A's own picture: the front end's attributes, as there
                const std::vector<u32> &LA = drawn_a_[ia];
                auto pos = std::lower_bound(LA.begin(), LA.end(), p.index);
                if (pos != LA.end() && *pos == p.index) {
                    partner[k] = (s32)(e.rec_first + (u32)(pos - LA.begin()));
                    ref[k] = own(fra_.get(), where_a_, ia, (size_t)(pos - LA.begin()));
                    continue;
                }
                jb = pair_b_[ia];
            }
            if (jb >= 0 && (size_t)jb < drawn_b_ok_.size() && drawn_b_ok_[jb]) {
                const std::vector<u32> &LB = drawn_b_[jb];
                auto pos = std::lower_bound(LB.begin(), LB.end(), p.index);
                if (pos != LB.end() && *pos == p.index) {
                    u32 rb = b_->entries[jb].rec_first + (u32)(pos - LB.begin());
                    if (rb < b_usable_.size() && (b_usable_[rb] || bm)) {
                        if (b_rec_at_[rb] < 0) {
                            b_rec_at_[rb] = (s32)out_.recs.size();
                            out_.recs.push_back(b_->recs[rb]);
                            if (b_usable_[rb]) {
                                if (b_grda_[rb] >= 0) set16(out_.recs.back(), 14, b_grda_[rb]);     // (A's table with the same colours)
                            } else {                        // (13 Dec 2026) read from B's own memory, as B drew it (b_mem)
                                b_mem_.resize(out_.recs.size(), 0);
                                b_mem_.back() = 1;
                            }
                        }
                        if ((size_t)b_rec_at_[rb] < b_mem_.size() && b_mem_[(size_t)b_rec_at_[rb]]) from_b_mem_++;
                        partner[k] = b_rec_at_[rb];
                        ref[k] = own(frb_.get(), where_b_, jb, (size_t)(pos - LB.begin()));
                        from_b_++;
                        continue;
                    }
                }
            }
            drop[k] = 1; partner_dropped_++;
        }
        if (partner_dropped_) {
            std::vector<Item> kept;
            u32 split = 0;
            for (size_t i = 0; i < fr.items.size(); i++) {
                if (i == fr.split) split = (u32)kept.size();
                if (fr.items[i].poly >= 0 && drop[fr.items[i].poly]) continue;
                kept.push_back(fr.items[i]);
            }
            if (fr.split >= fr.items.size()) split = (u32)kept.size();
            fr.items = std::move(kept);
            fr.split = split;
        }
    }
    if (FILE *et = entry_trace(); et && t_real > 0 && fra_ && frb_) {
        // TEST: per object drawn in between: its entry (E: entering, B's index), submitter, role (bit 0 own move, bit 1 points, 4 hidden),
        // B's partner, and the mean of its polygons' corners (screen dots from the centre) with their count, in between / in A / in B
        struct C { double x = 0, y = 0; u32 n = 0; };
        auto cen = [](const Poly &p, C &c) { for (int v = 0; v < 4; v++) { c.x += p.v[v].x / 4; c.y += p.v[v].y / 4; } c.n++; };
        std::unordered_map<u32, C> ca, cb, ci;
        for (const Poly &p : fra_->polys) cen(p, ca[p.entry]);
        for (const Poly &p : frb_->polys) cen(p, cb[p.entry]);
        for (const Item &it : fr.items) if (it.poly >= 0) cen(fr.polys[(size_t)it.poly], ci[fr.polys[(size_t)it.poly].entry]);
        auto at = [](const std::unordered_map<u32, C> &m, u32 k, char *s) {
            auto f = m.find(k);
            if (f == m.end() || !f->second.n) snprintf(s, 40, "-");
            else snprintf(s, 40, "%u@%.0f,%.0f", f->second.n, f->second.x / f->second.n, f->second.y / f->second.n);
        };
        fprintf(et, "E serial=%u..%u t=%.3f\n", a_->serial, b_->serial, t_real);
        for (const Entry &e : out_.entries) {
            if (e.kind != scene::OBJECT || !e.mesh.mesh || !ci.count(e.seq)) continue;
            int ia = -1, jb = -1, role = -1;
            if (e.seq >= ENTER_SEQ) jb = (int)(e.seq - ENTER_SEQ);
            else if (e.seq < a_index_.size() && (ia = a_index_[e.seq]) >= 0) { jb = pair_b_[(size_t)ia]; role = role_of((size_t)ia); }
            char si[40], sa[40], sb[40];
            at(ci, e.seq, si); at(ca, e.seq, sa);
            if (jb >= 0) at(cb, b_->entries[(size_t)jb].seq, sb); else snprintf(sb, 40, "-");
            fprintf(et, "  %s%u sub=%u pts=%08X role=%d b=%d I=%s A=%s B=%s key=%08X,%08X,%u,%u\n", e.seq >= ENTER_SEQ ? "E" : "",
                    e.seq >= ENTER_SEQ ? e.seq - ENTER_SEQ : e.seq, e.submitter, e.mesh.points, role, jb, si, sa, sb, e.mesh.polys, e.mesh.attrs,
                    e.mesh.npoints, e.mesh.npolys);
        }
        // each polygon drawn in between against the same polygon (entry, number in the mesh) in A's and B's own frames: those over 20 dots
        // from both (or in neither), with their corners and whether the record is B's
        std::unordered_map<u64, const Poly *> pa, pb;
        for (const Poly &p : fra_->polys) pa[(u64)p.entry << 32 | p.index] = &p;
        for (const Poly &p : frb_->polys) pb[(u64)p.entry << 32 | p.index] = &p;
        std::unordered_map<u32, int> jb_of;
        for (const Entry &e : out_.entries) {
            if (e.kind != scene::OBJECT) continue;
            int ia, jb = -1;
            if (e.seq >= ENTER_SEQ) jb = (int)(e.seq - ENTER_SEQ);
            else if (e.seq < a_index_.size() && (ia = a_index_[e.seq]) >= 0) jb = pair_b_[(size_t)ia];
            jb_of[e.seq] = jb;
        }
        auto ctr = [](const Poly &p, double &x, double &y) { x = y = 0; for (int v = 0; v < 4; v++) { x += p.v[v].x / 4; y += p.v[v].y / 4; } };
        for (size_t q = 0; q < fr.items.size(); q++) {
            if (fr.items[q].poly < 0) continue;
            const size_t k = (size_t)fr.items[q].poly;
            const Poly &p = fr.polys[k];
            double x, y, ax, ay, bx, by, da = 1e9, db = 1e9;
            ctr(p, x, y);
            auto fa = pa.find((u64)p.entry << 32 | p.index);
            if (p.entry < ENTER_SEQ && fa != pa.end()) { ctr(*fa->second, ax, ay); da = std::hypot(ax - x, ay - y); }
            auto jt = jb_of.find(p.entry);
            const int jb = jt != jb_of.end() ? jt->second : -1;
            if (jb >= 0) {
                auto fb = pb.find((u64)b_->entries[(size_t)jb].seq << 32 | p.index);
                if (fb != pb.end()) { ctr(*fb->second, bx, by); db = std::hypot(bx - x, by - y); }
            }
            if (std::min(da, db) <= 20) continue;
            const bool brec = k < partner.size() && partner[k] >= (s32)a_->recs.size();
            fprintf(et, "  P %s%u #%u at %d of %zu: (%.0f,%.0f) (%.0f,%.0f) (%.0f,%.0f) (%.0f,%.0f) dA=%.0f dB=%.0f key=%u pmod=%04X tex=%u rec=%s%s\n",
                    p.entry >= ENTER_SEQ ? "E" : "", p.entry >= ENTER_SEQ ? p.entry - ENTER_SEQ : p.entry, p.index, (int)q, fr.items.size(),
                    p.v[0].x, p.v[0].y, p.v[1].x, p.v[1].y, p.v[2].x, p.v[2].y, p.v[3].x, p.v[3].y, da < 1e8 ? da : -1.0, db < 1e8 ? db : -1.0,
                    p.key, p.pmod, p.texno, brec ? "B" : "A", (p.v[0].flags | p.v[1].flags | p.v[2].flags | p.v[3].flags) & V_NEAR ? " near" : "");
        }
    }
    build_list(out_, fr, L, fra_ ? &partner : nullptr, fra_ ? &ref : nullptr);
    return out_;
}

// ---- VDP2's scroll planes between two V-blanks (phase 4) ----

namespace {

inline u16 rd16(const u8 *p) { return (u16)(p[0] << 8 | p[1]); }
inline u32 rd32(const u8 *p) { return (u32)rd16(p) << 16 | rd16(p + 2); }
inline s32 sext(u32 v, int bits) { v &= (bits == 32) ? 0xFFFFFFFFu : ((1u << bits) - 1); return (bits < 32 && (v >> (bits - 1)) & 1) ? (s32)(v | ~((1u << bits) - 1)) : (s32)v; }
inline s64 lerp_i(s64 a, s64 b, double t) { return a + (s64)std::floor((double)(b - a) * t + 0.5); }

constexpr u32 V2_VRAM = 0x80000;

// the rotation parameter table's address (RPTAU / RPTAL: in words), as a byte address
u32 rpta(const u8 *r) { return ((((u32)rd16(r + 0xBC) & 7) << 16 | (rd16(r + 0xBE) & 0xFFFE)) * 2) % V2_VRAM; }

// a rotation parameter table's place on the plane, in dots: the screen's centre seen through it (the coefficient table left out)
struct RotPlace { double xst, yst, zst, m[6], mx, my, kx, ky; s32 p16[6]; u32 kast; s32 dkast, dkax; };
RotPlace rot_place(const u8 *t)
{
    RotPlace p;
    auto fx = [&](u32 off, int bits) { return sext(rd32(t + off) & 0xFFFFFFC0u, bits) / 65536.0; };
    p.xst = fx(0x00, 29); p.yst = fx(0x04, 29); p.zst = fx(0x08, 29);
    for (int k = 0; k < 6; k++) p.m[k] = fx(0x1C + 4 * k, 20);
    p.mx = fx(0x44, 30); p.my = fx(0x48, 30);
    p.kx = sext(rd32(t + 0x4C), 24) / 65536.0; p.ky = sext(rd32(t + 0x50), 24) / 65536.0;
    static const u32 o16[6] = {0x34, 0x36, 0x38, 0x3C, 0x3E, 0x40};
    for (int k = 0; k < 6; k++) p.p16[k] = sext(rd16(t + o16[k]), 14);
    p.kast = rd32(t + 0x54) & 0xFFFFFFC0u;
    p.dkast = sext(rd32(t + 0x58) & 0xFFFFFFC0u, 26); p.dkax = sext(rd32(t + 0x5C) & 0xFFFFFFC0u, 26);
    return p;
}

}  // namespace

Vdp2MixResult vdp2_mix(const u8 *ra, const u8 *va, const u8 *rb, const u8 *vb, double t,
                       u8 *rw, u8 *vw, std::vector<Vdp2Undo> &undo, const Vdp2MixParams &p)
{
    Vdp2MixResult res;
    // a write into the drawn V-blank's state, remembered for the undo after the draw
    auto put16 = [&](bool vram, u32 off, u16 v) {
        u8 *q = (vram ? vw : rw) + off;
        if (rd16(q) == v) return;
        Vdp2Undo u;
        u.at = off | (vram ? 0x80000000u : 0u); u.n = 2; u.bytes[0] = q[0]; u.bytes[1] = q[1];
        undo.push_back(u);
        q[0] = (u8)(v >> 8); q[1] = (u8)v;
    };
    auto put32 = [&](bool vram, u32 off, u32 v) { put16(vram, off, (u16)(v >> 16)); put16(vram, (off + 2) % V2_VRAM, (u16)v); };
    const u16 on_a = rd16(ra + 0x20), on_b = rd16(rb + 0x20), on_w = rd16(rw + 0x20);
    // the normal scroll screens' setup (character control, pattern names, plane sizes, map offsets and addresses)
    bool nbg_setup = memcmp(ra + 0x28, rb + 0x28, 0x50 - 0x28) == 0;
    for (int n = 0; n < 4; n++) {
        const u16 bit = (u16)(1u << n);
        if (!(on_w & bit)) { res.layer[n] = V2_OFF; continue; }
        if (!(on_a & bit) || !(on_b & bit) || !nbg_setup) { res.layer[n] = V2_CUT; continue; }
        if (n < 2) {
            // NBG0 / NBG1: 11.8 scroll positions (wrapping in 19 bits), 3.8 steps (the zoom)
            const u32 b = 0x70 + 0x10 * n;
            auto pos = [](const u8 *r, u32 o) { return (s32)(((u32)(rd16(r + o) & 0x7FF) << 8) | (rd16(r + o + 2) >> 8)); };
            auto wrap = [](s32 d) { d &= 0x7FFFF; return d >= 0x40000 ? d - 0x80000 : d; };
            s32 xa = pos(ra, b), xb = pos(rb, b), ya = pos(ra, b + 4), yb = pos(rb, b + 4);
            s32 zxa = pos(ra, b + 8) & 0x7FF, zxb = pos(rb, b + 8) & 0x7FF, zya = pos(ra, b + 12) & 0x7FF, zyb = pos(rb, b + 12) & 0x7FF;
            s32 dx = wrap(xb - xa), dy = wrap(yb - ya), dzx = zxb - zxa, dzy = zyb - zya;
            res.move[n] = (float)(std::max(std::abs(dx), std::abs(dy)) / 256.0);
            // the line scroll table (per line, as enabled: a horizontal scroll, a vertical scroll, a horizontal step; 32 bits each, the value
            // in bits 26-8): the same table in both states (place and fields) is interpolated line by line with the registers
            const int ctl_a = (rd16(ra + 0x9A) >> (8 * n)) & 0x3F, ctl_b = (rd16(rb + 0x9A) >> (8 * n)) & 0x3F, ctl_w = (rd16(rw + 0x9A) >> (8 * n)) & 0x3F;
            auto lsta = [&](const u8 *r) { return ((((u32)rd16(r + 0xA0 + 4 * n) & 7) << 16 | (rd16(r + 0xA2 + 4 * n) & 0xFFFE)) * 2) % V2_VRAM; };
            if ((ctl_a & 0x3E) != (ctl_b & 0x3E) || ((ctl_a & 0x0E) && (lsta(ra) != lsta(rb) || ctl_w != ctl_a || lsta(rw) != lsta(ra)))) { res.layer[n] = V2_CUT; continue; }
            struct LineField { u32 at; s32 a, d; bool step; };
            std::vector<LineField> lines;
            bool line_cut = false;
            if (ctl_a & 0x0E) {
                static const int HS[4] = {224, 240, 256, 256};
                const int per = 4 * (((ctl_a >> 1) & 1) + ((ctl_a >> 2) & 1) + ((ctl_a >> 3) & 1)), lss = (ctl_a >> 4) & 3;
                const int nl = (HS[(rd16(rw + 0x00) >> 4) & 3] + (1 << lss) - 1) >> lss;
                const u32 base = lsta(ra);
                if (base + (u32)(nl * per) > V2_VRAM) line_cut = true;
                for (int ly = 0; ly < nl && !line_cut; ly++) {
                    u32 at = base + (u32)(ly * per);
                    for (int f = 1; f <= 3; f++) {
                        if (!((ctl_a >> f) & 1)) continue;
                        const bool step = f == 3;
                        const u32 mask = step ? 0x7FFu : 0x7FFFFu;
                        s32 a = (s32)((rd32(va + at) >> 8) & mask), b = (s32)((rd32(vb + at) >> 8) & mask);
                        s32 d = step ? b - a : wrap(b - a);
                        if (step ? std::abs(d) / 256.0 > p.zoom_limit : std::abs(d) / 256.0 > p.nbg_limit) line_cut = true;
                        if (!step) res.move[n] = std::max(res.move[n], (float)(std::abs(d) / 256.0));
                        if (d) lines.push_back({at, a, d, step});
                        at += 4;
                    }
                }
            }
            if (line_cut || res.move[n] > p.nbg_limit || std::abs(dzx) / 256.0 > p.zoom_limit || std::abs(dzy) / 256.0 > p.zoom_limit) { res.layer[n] = V2_CUT; continue; }
            if (!dx && !dy && !dzx && !dzy && lines.empty()) { res.layer[n] = V2_STILL; continue; }
            res.layer[n] = V2_MOVED;
            if (p.own) continue;
            for (const LineField &lf : lines) {
                const u32 mask = lf.step ? 0x7FFu : 0x7FFFFu;
                u32 v = (u32)lerp_i(lf.a, (s64)lf.a + lf.d, t) & mask;
                put32(true, lf.at, (rd32(vw + lf.at) & ~(mask << 8)) | v << 8);
            }
            auto put_pos = [&](u32 o, s32 v, u16 int_mask) {
                put16(false, o, (u16)((rd16(rw + o) & ~int_mask) | ((u32)v >> 8 & int_mask)));
                put16(false, o + 2, (u16)((rd16(rw + o + 2) & 0x00FF) | ((u32)v & 0xFF) << 8));
            };
            if (dx) put_pos(b, (s32)(lerp_i(xa, xa + dx, t) & 0x7FFFF), 0x7FF);
            if (dy) put_pos(b + 4, (s32)(lerp_i(ya, ya + dy, t) & 0x7FFFF), 0x7FF);
            if (dzx) put_pos(b + 8, (s32)lerp_i(zxa, zxb, t), 0x7);
            if (dzy) put_pos(b + 12, (s32)lerp_i(zya, zyb, t), 0x7);
        } else {
            // NBG2 / NBG3: integer scroll positions (11 bits)
            const u32 b = 0x90 + 4 * (n - 2);
            s32 xa = rd16(ra + b) & 0x7FF, xb = rd16(rb + b) & 0x7FF, ya = rd16(ra + b + 2) & 0x7FF, yb = rd16(rb + b + 2) & 0x7FF;
            auto wrap = [](s32 d) { d &= 0x7FF; return d >= 0x400 ? d - 0x800 : d; };
            s32 dx = wrap(xb - xa), dy = wrap(yb - ya);
            res.move[n] = (float)std::max(std::abs(dx), std::abs(dy));
            if (res.move[n] > p.nbg_limit) { res.layer[n] = V2_CUT; continue; }
            if (!dx && !dy) { res.layer[n] = V2_STILL; continue; }
            res.layer[n] = V2_MOVED;
            if (p.own) continue;
            if (dx) put16(false, b, (u16)((rd16(rw + b) & ~0x7FF) | ((u32)lerp_i(xa, xa + dx, t) & 0x7FF)));
            if (dy) put16(false, b + 2, (u16)((rd16(rw + b + 2) & ~0x7FF) | ((u32)lerp_i(ya, ya + dy, t) & 0x7FF)));
        }
    }
    // RBG0: the rotation parameter tables (A, B or both, as the mode uses them) word by word, and the coefficient table's lines when its
    // place in the table stays (the game rewrites the coefficients each step: the perspective of the plane)
    if (!(on_w & 0x10)) res.layer[4] = V2_OFF;
    else if (!(on_a & 0x10) || !(on_b & 0x10)
             || rd16(ra + 0xB0) != rd16(rb + 0xB0) || rd16(ra + 0xB4) != rd16(rb + 0xB4) || rd16(ra + 0xB6) != rd16(rb + 0xB6)
             || rd16(rw + 0xB0) != rd16(ra + 0xB0) || rd16(rw + 0xB4) != rd16(ra + 0xB4) || rd16(rw + 0xB6) != rd16(ra + 0xB6)
             || rd16(ra + 0x2A) != rd16(rb + 0x2A) || rd16(ra + 0x38) != rd16(rb + 0x38) || rd16(ra + 0x3A) != rd16(rb + 0x3A)
             || rd16(ra + 0x3E) != rd16(rb + 0x3E) || memcmp(ra + 0x50, rb + 0x50, 0x70 - 0x50))
        res.layer[4] = V2_CUT;
    else {
        const int rpmd = rd16(rw + 0xB0) & 3;
        const u32 aa = rpta(ra), ab = rpta(rb), aw = rpta(rw);
        bool cut = false, moves = false;
        double mv = 0;
        for (int s = 0; s < 2; s++) {
            if ((rpmd == 0 && s == 1) || (rpmd == 1 && s == 0)) continue;
            if (aa + 0x80 * s + 0x60 > V2_VRAM || ab + 0x80 * s + 0x60 > V2_VRAM || aw + 0x80 * s + 0x60 > V2_VRAM) { cut = true; break; }
            const u8 *ta = va + aa + 0x80 * s, *tb = vb + ab + 0x80 * s;
            RotPlace A = rot_place(ta), B = rot_place(tb);
            double d = std::max({std::fabs(B.mx - A.mx), std::fabs(B.my - A.my), std::fabs(B.xst - A.xst), std::fabs(B.yst - A.yst), std::fabs(B.zst - A.zst)});
            for (int k = 0; k < 6; k++) d = std::max(d, (double)std::abs(B.p16[k] - A.p16[k]));
            double dm = 0;
            for (int k = 0; k < 6; k++) dm = std::max(dm, std::fabs(B.m[k] - A.m[k]));
            double kk = std::max({std::fabs(A.kx), std::fabs(A.ky), 1.0 / 64});
            mv = std::max(mv, d);
            if (d > p.rbg_limit || dm > p.rbg_matrix || std::fabs(B.kx - A.kx) > 0.25 * kk || std::fabs(B.ky - A.ky) > 0.25 * kk) cut = true;
            if (memcmp(ta, tb, 0x60)) moves = true;
        }
        // the coefficient table: the lines' entries, when the tables' place and steps stay
        const u16 kt_all = rd16(rw + 0xB4), ktaof = rd16(rw + 0xB6);
        struct Coef { int set; s64 lo, hi; bool one; };         // a parameter set's coefficient entries [lo, hi] and their size
        std::vector<Coef> coefs;
        if (!cut) {
            for (int s = 0; s < 2; s++) {
                if ((rpmd == 0 && s == 1) || (rpmd == 1 && s == 0)) continue;
                const u8 kt = (u8)(kt_all >> (8 * s));
                if (!(kt & 1)) continue;
                const u8 *ta = va + aa + 0x80 * s, *tb = vb + ab + 0x80 * s;
                if (memcmp(ta + 0x54, tb + 0x54, 12)) continue;     // the table is walked from another place: its entries are left as they are
                RotPlace A = rot_place(ta);
                // the entries the screen's lines and dots read: KAst + dKAst y + dKAx x over 256 lines and 704 dots
                s64 k0 = (s64)A.kast, c[4] = {k0, k0 + (s64)A.dkast * 255, k0 + (s64)A.dkax * 703, k0 + (s64)A.dkast * 255 + (s64)A.dkax * 703};
                s64 lo = *std::min_element(c, c + 4) >> 16, hi = *std::max_element(c, c + 4) >> 16;
                if (hi - lo > 4096) continue;
                const bool one = kt & 2;
                const u32 base = (u32)((ktaof >> (8 * s)) & 7) << 16;
                for (s64 i = lo; i <= hi; i++) {
                    u32 addr = ((base + (u32)(i & 0xFFFF)) * (one ? 2u : 4u)) % V2_VRAM;
                    if (one ? rd16(va + addr) != rd16(vb + addr) : rd32(va + addr) != rd32(vb + addr)) { moves = true; break; }
                }
                coefs.push_back({s, lo, hi, one});
            }
        }
        res.move[4] = (float)mv;
        if (cut) res.layer[4] = V2_CUT;
        else if (!moves) res.layer[4] = V2_STILL;
        else {
            res.layer[4] = V2_MOVED;
            if (!p.own) {
                for (int s = 0; s < 2; s++) {
                    if ((rpmd == 0 && s == 1) || (rpmd == 1 && s == 0)) continue;
                    const u8 *ta = va + aa + 0x80 * s, *tb = vb + ab + 0x80 * s;
                    const u32 tw = aw + 0x80 * s;
                    static const u32 w32[] = {0x00, 0x04, 0x08, 0x0C, 0x10, 0x14, 0x18, 0x1C, 0x20, 0x24, 0x28, 0x2C, 0x30, 0x44, 0x48, 0x4C, 0x50, 0x54, 0x58, 0x5C};
                    for (u32 o : w32) {
                        u32 wa = rd32(ta + o), wb = rd32(tb + o);
                        if (wa == wb && wa == rd32(vw + tw + o)) continue;
                        s64 v = o == 0x54 ? lerp_i((s64)wa, (s64)wb, t) : lerp_i((s32)wa, (s32)wb, t);
                        put32(true, tw + o, (u32)v);
                    }
                    static const u32 w16o[] = {0x34, 0x36, 0x38, 0x3C, 0x3E, 0x40};
                    for (u32 o : w16o) {
                        s32 a16 = (s16)rd16(ta + o), b16 = (s16)rd16(tb + o);
                        if (a16 == b16 && rd16(vw + tw + o) == (u16)a16) continue;
                        put16(true, tw + o, (u16)lerp_i(a16, b16, t));
                    }
                }
                for (const Coef &cf : coefs) {
                    const bool one = cf.one;
                    const u32 base = (u32)((ktaof >> (8 * cf.set)) & 7) << 16;
                    for (s64 i = cf.lo; i <= cf.hi; i++) {
                        u32 addr = ((base + (u32)(i & 0xFFFF)) * (one ? 2u : 4u)) % V2_VRAM;
                        if (one) {
                            u16 wa = rd16(va + addr), wb = rd16(vb + addr);
                            if (wa == wb || ((wa ^ wb) & 0x8000)) continue;         // (a dot made transparent on one side: as it is)
                            s32 v = (s32)lerp_i(sext(wa, 15), sext(wb, 15), t);
                            put16(true, addr, (u16)((rd16(vw + addr) & 0x8000) | ((u32)v & 0x7FFF)));
                        } else {
                            u32 wa = rd32(va + addr), wb = rd32(vb + addr);
                            if (wa == wb || ((wa ^ wb) & 0x80000000u)) continue;
                            s32 v = (s32)lerp_i(sext(wa, 24), sext(wb, 24), t);
                            put32(true, addr, (rd32(vw + addr) & 0xFF000000u) | ((u32)v & 0xFFFFFFu));
                        }
                    }
                }
            }
        }
    }
    return res;
}

}  // namespace enh
