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

constexpr double ONE = 65536.0;
constexpr double PI = 3.14159265358979323846;
constexpr double AMBIGUOUS_RESIDUAL = 60.0;    // view-space units left after the camera, for an entry that shares its identity with others (the map's blocks)
constexpr float DEFAULT_JUMP = 400.0f;      // view-space units; see docs/SGL_PATH.md 9.18 for how it was chosen
constexpr double STATIC_POS = 0.75;         // view-space units: an object the camera explains lies this near where D puts it (the measured residual is 0)
constexpr double STATIC_ROT = 0.01;         // and its matrix differs this little (largest element)
constexpr float DEFAULT_SPRITE_JUMP = 64.0f;    // dots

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

// a 3x4 matrix as scale * quaternion * translation; ok = false when its 3x3 is not a rotation times a scale
void decompose(const Aff &a, double s[3], double q[4], double t[3], bool &ok)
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
    if (std::fabs(dot3(r[0], r[1])) > 0.03 || std::fabs(dot3(r[0], r[2])) > 0.03 || std::fabs(dot3(r[1], r[2])) > 0.03) { ok = false; return; }
    double cx[3] = {r[0][1] * r[1][2] - r[0][2] * r[1][1], r[0][2] * r[1][0] - r[0][0] * r[1][2], r[0][0] * r[1][1] - r[0][1] * r[1][0]};
    if (dot3(cx, r[2]) < 0) {                       // a mirror: the sign goes to the first axis' scale
        s[0] = -s[0];
        for (int i = 0; i < 3; i++) r[0][i] = -r[0][i];
    }
    double R[9];
    for (int i = 0; i < 3; i++) for (int j = 0; j < 3; j++) R[3 * i + j] = r[j][i];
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

FILE *trace()      // TEST: SF3PC_INTERP_TRACE=FILE lists each matched pair: list serial, entry, submitter, object data, move, rotation, plain matrices
{
    static FILE *f = getenv("SF3PC_INTERP_TRACE") ? fopen(getenv("SF3PC_INTERP_TRACE"), "w") : nullptr;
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

}  // namespace

const InterpPair &Interpolator::set_pair(std::shared_ptr<const scene::SceneFrame> a, std::shared_ptr<const scene::SceneFrame> b,
                                         std::shared_ptr<const Frame> fr_a)
{
    a_ = std::move(a); b_ = std::move(b); fra_ = std::move(fr_a);
    pr_ = InterpPair();
    partner_.clear(); role_.clear(); pair_b_.clear(); pa_.clear(); pb_.clear(); smoves_.clear(); sprite_follow_.clear();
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

    // ---- the camera: the one rigid move that the objects which stand still in the world share ----
    Cam cam;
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
                for (int k = 0; k < 9 && orth; k++) orth = std::fabs(P[k] - (k % 4 == 0 ? 1.0 : 0.0)) < 0.05;
                if (!orth) continue;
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
        for (const Hyp *h : top) { Cam c; memcpy(c.R, h->d.R, sizeof c.R); memcpy(c.t, h->d.t, sizeof c.t); cs.push_back(c); }
        cs.push_back(Cam());                            // no move at all
        if (prev_cam_) { Cam c; c.t[0] = prev_cam_t_[0]; c.t[1] = prev_cam_t_[1]; c.t[2] = prev_cam_t_[2]; cs.push_back(c); }
        for (Cam &c : cs) {
            u32 n = 0;
            for (size_t j = 0; j < EB.size(); j++) {
                if (!candb[j]) continue;
                for (int i : *candb[j]) if (explained(MA[i], MB[j], c)) { n++; break; }
            }
            c.inliers = n;
        }
        // the most objects explained; among those within 10% of it the move nearest the last pair's (a steady camera), else the smallest
        u32 best_n = 0;
        for (const Cam &c : cs) best_n = std::max(best_n, c.inliers);
        const Cam *pick = nullptr;
        double pick_score = 1e300;
        for (const Cam &c : cs) {
            if ((double)c.inliers < best_n * 0.9) continue;
            double dd = 0;
            for (int k = 0; k < 3; k++) { double d = c.t[k] - (prev_cam_ ? prev_cam_t_[k] : 0.0); dd += d * d; }
            double ang = 0;
            { double q[4]; rot_to_quat(c.R, q); ang = rot_degrees(q, std::array<double, 4>{1, 0, 0, 0}.data()); }
            double score = dd + ang * 1000.0 - (c.inliers == best_n ? 1e-6 : 0);
            if (score < pick_score) { pick_score = score; pick = &c; }
        }
        if (pick) cam = *pick;
        cam.known = cam.inliers >= 3;
        if (!cam.known) { cam = Cam(); }
    }
    memcpy(cam_r_, cam.R, sizeof cam_r_); memcpy(cam_t_, cam.t, sizeof cam_t_);
    rot_to_quat(cam.R, cam_q_);
    pr_.cam_known = cam.known;
    pr_.cam_inliers = cam.inliers;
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
    // each pair's move
    u32 jumps = 0;
    for (size_t j = 0; j < EB.size(); j++) {
        const Entry &e = EB[j];
        if (!is_object(e)) continue;
        if (partner_[j] < 0) { pr_.unmatched++; continue; }
        pr_.matched++;
        int ia = partner_[j];
        pair_b_[ia] = (int)j;
        const Entry &f = EA[ia];
        const Mesh &MSA = *f.mesh.mesh, &MSB = *e.mesh.mesh;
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
            decompose(MA[ia], A.s, A.q, A.t, A.ok);
            decompose(Bp, B.s, B.q, B.t, B.ok);
            double dx = B.t[0] - A.t[0], dy = B.t[1] - A.t[1], dz = B.t[2] - A.t[2];
            dist = std::sqrt(dx * dx + dy * dy + dz * dz);
            if (A.ok && B.ok) deg = rot_degrees(A.q, B.q);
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
        if (MSA.key != MSB.key && MSA.points.size() == MSB.points.size() && MSA.polys.size() == MSB.polys.size() && !MSB.points.empty()) {
            double worst = 0;
            for (size_t k = 0; k < MSB.points.size(); k++) {
                double px = (MSB.points[k].x - MSA.points[k].x) / ONE, py = (MSB.points[k].y - MSA.points[k].y) / ONE, pz = (MSB.points[k].z - MSA.points[k].z) / ONE;
                worst = std::max(worst, std::sqrt(px * px + py * py + pz * pz));
            }
            if (worst <= jump) { role_[ia] |= 2; pr_.points++; }
        }
    }

    // ---- the sprites: textured sprite commands of the master's 2D ----
    {
        struct Rf { u32 rec, group; int cx, cy; u16 ctrl, size, srca, colr; };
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
        // the alignment of one group: the lists keep their order from one frame to the next, so the pairing is a monotone alignment
        // that minimises the places' distances (after the common move) with a gap price of half the limit
        auto align = [&](double shx, double shy, double lim, bool collect, std::vector<double> *dxs, std::vector<double> *dys) {
            std::fill(mate.begin(), mate.end(), -1);
            std::fill(mate_a.begin(), mate_a.end(), -1);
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
            for (int k = 0; k < SPR_WORDS; k++) {
                mv.d[k] = 0;
                if (((pm | sm) >> k) & 1) mv.d[k] = s16w(rb, 6 + k) - s16w(ra, 6 + k);
                mv.moves |= mv.d[k] != 0;
            }
            mv.key_a = ra.key(); mv.key_b = rb.key();
            mv.moves |= mv.key_a != mv.key_b;
            if (mv.moves) { smoves_.push_back(mv); pr_.sprites_moved++; }
            if (sprite_trace()) fprintf(sprite_trace(), "%u g%u rec %u->%u (%d,%d)->(%d,%d) key %04X->%04X\n", pr_.serial_b, y.group, x.rec, y.rec, x.cx, x.cy, y.cx, y.cy, mv.key_a, mv.key_b);
        }
        for (size_t i = 0; i < SA.size(); i++) {         // the sprites of A with no partner follow their group's common move
            if (mate_a[i] >= 0) continue;
            double mx = gx[SA[i].group], my = gy[SA[i].group];
            if (mx == 0 && my == 0) continue;
            sprite_follow_.push_back({SA[i].rec, {mx, my}});
        }
    }

    // ---- cuts: the pair is drawn as A ----
    if (a_->st.window[0] != b_->st.window[0] || a_->st.window[1] != b_->st.window[1]) { pr_.cut = true; pr_.why = "window"; }
    else if (a_->st.focal != b_->st.focal) { pr_.cut = true; pr_.why = "focal"; }
    else if (cam.known && (pr_.cam_move > params.cam_move || pr_.cam_degrees > params.cam_degrees)) { pr_.cut = true; pr_.why = "camera"; }
    else if (pr_.matched && jumps * 2 > pr_.matched) { pr_.cut = true; pr_.why = "jumps"; }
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
    }
    return pr_;
}

const scene::SceneFrame &Interpolator::build(float t, const Reader &rd, Frame &fr, List &L)
{
    const double t_real = std::clamp((double)t, 0.0, 1.0);
    // the entries moved u of the way (u = t_real: the refresh's real geometry)
    auto place = [&](double u) {
    out_ = *a_;                                     // (the entries, records and state of A; textures bound later by the caller)
    meshes_.clear();
    if (t_real > 0) {
        // the camera at u: a rotation from the identity towards D and the translation in proportion
        static const double ID[4] = {1, 0, 0, 0};
        double q[4];
        slerp(ID, cam_q_, u, q);
        Aff Dt;
        quat_to_rot(q, Dt.R);
        for (int k = 0; k < 3; k++) Dt.t[k] = cam_t_[k] * u;
        const bool cam_moves = cam_t_[0] != 0 || cam_t_[1] != 0 || cam_t_[2] != 0 || cam_q_[0] != 1;
        for (size_t i = 0; i < out_.entries.size(); i++) {
            Entry &e = out_.entries[i];
            if (!is_object(e)) continue;
            unsigned char role = role_[i];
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
    // polygon A did not draw (it turns into view between the lists) has no record: it is left out, and appears when it is A. (An entry
    // whose own record count differs from A's polygon count was unpaired in A's own picture: it stays so.)
    if (params.pair_old) {
        if (!fra_) { for (Entry &e : out_.entries) if (e.kind == scene::OBJECT) e.rec_count = 0; }
        else for (Entry &e : out_.entries) if (e.kind == scene::OBJECT && std::find(lose.begin(), lose.end(), e.seq) != lose.end()) e.rec_count = 0;
        partner_dropped_ = 0;
        build_list(out_, fr, L);
        return out_;
    }
    std::vector<s32> partner(fr.polys.size(), -1);
    if (!fra_) {
        for (Entry &e : out_.entries) if (e.kind == scene::OBJECT) e.rec_count = 0;
        partner_dropped_ = 0;
    } else {
        std::map<u32, std::vector<u32>> theirs;
        for (const Poly &p : fra_->polys) theirs[p.entry].push_back(p.index);
        std::map<u32, const Entry *> by_seq;
        for (const Entry &e : out_.entries) if (e.kind == scene::OBJECT && e.mesh.mesh) by_seq[e.seq] = &e;
        std::vector<char> drop(fr.polys.size(), 0);
        partner_dropped_ = 0;
        for (size_t k = 0; k < fr.polys.size(); k++) {
            const Poly &p = fr.polys[k];
            auto en = by_seq.find(p.entry);
            if (en == by_seq.end()) continue;
            const Entry &e = *en->second;
            auto th = theirs.find(p.entry);
            size_t nth = th == theirs.end() ? 0 : th->second.size();
            if (nth != e.rec_count) continue;                // unpaired in A's own picture: the front end's attributes, as there
            if (!nth) { drop[k] = 1; partner_dropped_++; continue; }       // A drew none of this entry's polygons
            auto pos = std::lower_bound(th->second.begin(), th->second.end(), p.index);
            if (pos != th->second.end() && *pos == p.index) partner[k] = (s32)(e.rec_first + (u32)(pos - th->second.begin()));
            else { drop[k] = 1; partner_dropped_++; }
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
    build_list(out_, fr, L, fra_ ? &partner : nullptr);
    return out_;
}

}  // namespace enh
