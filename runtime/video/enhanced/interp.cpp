// Frame interpolation for the enhanced 3D path: see interp.h.
#include "interp.h"
#include <algorithm>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <map>
#include <tuple>

namespace enh {

namespace {

using scene::Entry;
using scene::Mesh;

constexpr double ONE = 65536.0;
constexpr double AMBIGUOUS_RESIDUAL = 60.0;    // view-space units left after the camera shift, for an entry that shares its identity with others (the map's blocks)
constexpr float DEFAULT_JUMP = 400.0f;      // view-space units; see docs/SGL_PATH.md 9.18 for how it was chosen

struct Key {
    u32 submitter, points, polys, attrs, np, nq;
    bool operator<(const Key &o) const {
        return std::tie(submitter, points, polys, attrs, np, nq) < std::tie(o.submitter, o.points, o.polys, o.attrs, o.np, o.nq);
    }
};
Key key_of(const Entry &e) { return {e.submitter, e.mesh.points, e.mesh.polys, e.mesh.attrs, e.mesh.npoints, e.mesh.npolys}; }

bool is_object(const Entry &e) { return e.kind == scene::OBJECT && e.mesh.mesh != nullptr; }

double dot3(const double *a, const double *b) { return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]; }

// a 3x4 matrix (16.16, rows) as scale * quaternion * translation; ok = false when its 3x3 is not a rotation times a scale
void decompose(const s32 *m, double s[3], double q[4], double t[3], bool &ok)
{
    double c[3][3];                                 // the columns
    for (int j = 0; j < 3; j++) { c[j][0] = m[j] / ONE; c[j][1] = m[4 + j] / ONE; c[j][2] = m[8 + j] / ONE; }
    t[0] = m[3] / ONE; t[1] = m[7] / ONE; t[2] = m[11] / ONE;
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
    // the rotation matrix R (rows i, columns j) = r[j][i]
    double R[3][3];
    for (int i = 0; i < 3; i++) for (int j = 0; j < 3; j++) R[i][j] = r[j][i];
    double tr = R[0][0] + R[1][1] + R[2][2];
    if (tr > 0) {
        double k = std::sqrt(tr + 1.0) * 2;
        q[0] = 0.25 * k; q[1] = (R[2][1] - R[1][2]) / k; q[2] = (R[0][2] - R[2][0]) / k; q[3] = (R[1][0] - R[0][1]) / k;
    } else if (R[0][0] > R[1][1] && R[0][0] > R[2][2]) {
        double k = std::sqrt(1.0 + R[0][0] - R[1][1] - R[2][2]) * 2;
        q[0] = (R[2][1] - R[1][2]) / k; q[1] = 0.25 * k; q[2] = (R[0][1] + R[1][0]) / k; q[3] = (R[0][2] + R[2][0]) / k;
    } else if (R[1][1] > R[2][2]) {
        double k = std::sqrt(1.0 + R[1][1] - R[0][0] - R[2][2]) * 2;
        q[0] = (R[0][2] - R[2][0]) / k; q[1] = (R[0][1] + R[1][0]) / k; q[2] = 0.25 * k; q[3] = (R[1][2] + R[2][1]) / k;
    } else {
        double k = std::sqrt(1.0 + R[2][2] - R[0][0] - R[1][1]) * 2;
        q[0] = (R[1][0] - R[0][1]) / k; q[1] = (R[0][2] + R[2][0]) / k; q[2] = (R[1][2] + R[2][1]) / k; q[3] = 0.25 * k;
    }
    double n = std::sqrt(q[0] * q[0] + q[1] * q[1] + q[2] * q[2] + q[3] * q[3]);
    for (int i = 0; i < 4; i++) q[i] /= n;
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

void compose(const double s[3], const double q[4], const double t[3], s32 *m)
{
    double w = q[0], x = q[1], y = q[2], z = q[3];
    double R[3][3] = {{1 - 2 * (y * y + z * z), 2 * (x * y - w * z), 2 * (x * z + w * y)},
                      {2 * (x * y + w * z), 1 - 2 * (x * x + z * z), 2 * (y * z - w * x)},
                      {2 * (x * z - w * y), 2 * (y * z + w * x), 1 - 2 * (x * x + y * y)}};
    for (int i = 0; i < 3; i++) {
        for (int j = 0; j < 3; j++) m[4 * i + j] = to_fix(R[i][j] * s[j]);
        m[4 * i + 3] = to_fix(t[i]);
    }
}

FILE *trace()      // TEST: SF3PC_INTERP_TRACE=FILE lists each matched pair: list serial, entry, submitter, object data, move, rotation, plain matrices
{
    static FILE *f = getenv("SF3PC_INTERP_TRACE") ? fopen(getenv("SF3PC_INTERP_TRACE"), "w") : nullptr;
    return f;
}

}  // namespace

const InterpPair &Interpolator::set_pair(std::shared_ptr<const scene::SceneFrame> a, std::shared_ptr<const scene::SceneFrame> b,
                                         std::shared_ptr<const Frame> fr_b)
{
    a_ = std::move(a); b_ = std::move(b); frb_ = std::move(fr_b);
    pr_ = InterpPair();
    partner_.clear(); move_.clear(); pa_.clear(); pb_.clear();
    if (!a_ || !b_) return pr_;
    pr_.serial_a = a_->serial; pr_.serial_b = b_->serial;
    const auto &EA = a_->entries, &EB = b_->entries;
    partner_.assign(EB.size(), -1);
    move_.assign(EB.size(), 0);
    pa_.resize(EB.size()); pb_.resize(EB.size());
    const float jump = params.jump > 0 ? params.jump : DEFAULT_JUMP;
    // the candidates: A's objects by identity
    std::map<Key, std::vector<int>> cand;
    for (size_t i = 0; i < EA.size(); i++) if (is_object(EA[i])) cand[key_of(EA[i])].push_back((int)i);
    // the pairs by identity, nearest first within an identity (greedy)
    struct P { double d; int ia, ib; bool shared; };
    std::vector<P> prs;
    // the camera's own move: the median shift of the objects that are alone in their identity in both lists. Objects that share an
    // identity (the map's blocks) are then paired by the distance left after it, so a panning camera does not pair a block with its neighbour
    double shift[3] = {0, 0, 0};
    {
        std::map<Key, int> nb;
        for (const Entry &e : EB) if (is_object(e)) nb[key_of(e)]++;
        std::vector<double> sx, sy, sz;
        for (const Entry &e : EB) {
            if (!is_object(e)) continue;
            Key k = key_of(e);
            auto it = cand.find(k);
            if (it == cand.end() || it->second.size() != 1 || nb[k] != 1) continue;
            const Entry &f = EA[it->second[0]];
            sx.push_back((e.modelview[3] - f.modelview[3]) / ONE); sy.push_back((e.modelview[7] - f.modelview[7]) / ONE); sz.push_back((e.modelview[11] - f.modelview[11]) / ONE);
        }
        auto med = [](std::vector<double> &v) { std::nth_element(v.begin(), v.begin() + v.size() / 2, v.end()); return v[v.size() / 2]; };
        if (sx.size() >= 3) { shift[0] = med(sx); shift[1] = med(sy); shift[2] = med(sz); }
    }
    for (size_t j = 0; j < EB.size(); j++) {
        const Entry &e = EB[j];
        if (!is_object(e)) continue;
        pr_.objects++;
        pr_.polys_total += (u32)e.mesh.mesh->polys.size();
        auto it = cand.find(key_of(e));
        if (it == cand.end()) continue;
        for (int ia : it->second) {
            const Entry &f = EA[ia];
            double dx = (e.modelview[3] - f.modelview[3]) / ONE - shift[0], dy = (e.modelview[7] - f.modelview[7]) / ONE - shift[1], dz = (e.modelview[11] - f.modelview[11]) / ONE - shift[2];
            prs.push_back({dx * dx + dy * dy + dz * dz, ia, (int)j, it->second.size() > 1});
        }
    }
    std::sort(prs.begin(), prs.end(), [](const P &x, const P &y) { return x.d < y.d; });
    std::vector<char> usedA(EA.size(), 0);
    for (const P &p : prs) {
        if (usedA[p.ia] || partner_[p.ib] >= 0) continue;
        if (p.shared && p.d > AMBIGUOUS_RESIDUAL * AMBIGUOUS_RESIDUAL) continue;     // one of several look-alikes, and none is near where it should be
        usedA[p.ia] = 1; partner_[p.ib] = p.ia;
    }
    // each pair's move
    u32 jumps = 0;
    for (size_t j = 0; j < EB.size(); j++) {
        const Entry &e = EB[j];
        if (!is_object(e)) continue;
        if (partner_[j] < 0) { pr_.unmatched++; continue; }
        pr_.matched++;
        const Entry &f = EA[partner_[j]];
        Pose &A = pa_[j], &B = pb_[j];
        decompose(f.modelview, A.s, A.q, A.t, A.ok);
        decompose(e.modelview, B.s, B.q, B.t, B.ok);
        double dx = B.t[0] - A.t[0], dy = B.t[1] - A.t[1], dz = B.t[2] - A.t[2];
        double dist = std::sqrt(dx * dx + dy * dy + dz * dz);
        double deg = 0;
        if (A.ok && B.ok) {
            double d = std::fabs(A.q[0] * B.q[0] + A.q[1] * B.q[1] + A.q[2] * B.q[2] + A.q[3] * B.q[3]);
            deg = 2 * std::acos(std::min(1.0, d)) * 180.0 / 3.14159265358979;
        }
        if (trace()) fprintf(trace(), "%u %u %u %08X %.2f %.1f %d\n", pr_.serial_b, e.seq, e.submitter, e.mesh.points, dist, deg, (int)(A.ok && B.ok));
        pr_.max_move = std::max(pr_.max_move, (float)dist);
        pr_.max_degrees = std::max(pr_.max_degrees, (float)deg);
        if (dist > jump || deg > params.max_degrees) { pr_.jumped++; jumps++; continue; }
        move_[j] = 1;
        pr_.interpolated++;
        pr_.polys_interp += (u32)e.mesh.mesh->polys.size();
        if (!A.ok || !B.ok) pr_.fallback++;
        // the points the game rewrote: the same counts, another content
        const Mesh &MA = *f.mesh.mesh, &MB = *e.mesh.mesh;
        if (MA.key != MB.key && MA.points.size() == MB.points.size() && MA.polys.size() == MB.polys.size() && !MB.points.empty()) {
            double worst = 0;
            for (size_t k = 0; k < MB.points.size(); k++) {
                double px = (MB.points[k].x - MA.points[k].x) / ONE, py = (MB.points[k].y - MA.points[k].y) / ONE, pz = (MB.points[k].z - MA.points[k].z) / ONE;
                worst = std::max(worst, std::sqrt(px * px + py * py + pz * pz));
            }
            if (worst <= jump) { move_[j] = 2; pr_.points++; }
        }
    }
    // the screen window and the projection: a change is a cut (the entries are projected with B's)
    if (a_->st.window[0] != b_->st.window[0] || a_->st.window[1] != b_->st.window[1]) { pr_.cut = true; pr_.why = "window"; }
    else if (a_->st.focal != b_->st.focal) { pr_.cut = true; pr_.why = "focal"; }
    else if (pr_.matched && jumps * 2 > pr_.matched) { pr_.cut = true; pr_.why = "jumps"; }
    // matching failed for many entries (a swinging camera shows other blocks of the map): half the frame moved and half not would tear the
    // scene, so the whole frame is drawn as in B
    else if (pr_.objects >= 10 && pr_.unmatched * 10 > pr_.objects * 3) { pr_.cut = true; pr_.why = "unmatched"; }
    if (pr_.cut) std::fill(move_.begin(), move_.end(), (unsigned char)0);
    return pr_;
}

const scene::SceneFrame &Interpolator::build(float t, const Reader &rd, Frame &fr, List &L)
{
    out_ = *b_;                                     // (the entries, records and state of B; textures bound later by the caller)
    meshes_.clear();
    double u = std::clamp((double)t, 0.0, 1.0);
    for (size_t j = 0; j < out_.entries.size(); j++) {
        if (!move_[j]) continue;
        Entry &e = out_.entries[j];
        const Entry &f = a_->entries[partner_[j]];
        const Pose &A = pa_[j], &B = pb_[j];
        if (A.ok && B.ok) {
            double s[3], q[4], tr[3];
            for (int i = 0; i < 3; i++) { s[i] = A.s[i] + (B.s[i] - A.s[i]) * u; tr[i] = A.t[i] + (B.t[i] - A.t[i]) * u; }
            slerp(A.q, B.q, u, q);
            compose(s, q, tr, e.modelview);
        } else {
            for (int i = 0; i < 12; i++) e.modelview[i] = (s32)std::floor(f.modelview[i] + (double)(b_->entries[j].modelview[i] - f.modelview[i]) * u + 0.5);
        }
        if (move_[j] == 2) {
            const Mesh &MA = *f.mesh.mesh, &MB = *b_->entries[j].mesh.mesh;
            meshes_.emplace_back(MB);
            Mesh &M = meshes_.back();
            for (size_t k = 0; k < M.points.size(); k++) {
                M.points[k].x = (s32)std::floor(MA.points[k].x + (double)(MB.points[k].x - MA.points[k].x) * u + 0.5);
                M.points[k].y = (s32)std::floor(MA.points[k].y + (double)(MB.points[k].y - MA.points[k].y) * u + 0.5);
                M.points[k].z = (s32)std::floor(MA.points[k].z + (double)(MB.points[k].z - MA.points[k].z) * u + 0.5);
            }
            for (size_t k = 0; k < M.polys.size() && k < MA.polys.size(); k++) {
                bool same = true;
                for (int c = 0; c < 4; c++) same &= M.polys[k].v[c] == MA.polys[k].v[c];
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
    front_build(out_, rd, fr);
    // the records pair with the polygons by place within an entry: only where the entry's polygons are the ones B's own frame drew
    if (!frb_) {
        for (Entry &e : out_.entries) if (e.kind == scene::OBJECT) e.rec_count = 0;
    } else {
        std::map<u32, std::vector<u32>> mine, theirs;
        for (const Poly &p : fr.polys) mine[p.entry].push_back(p.index);
        for (const Poly &p : frb_->polys) theirs[p.entry].push_back(p.index);
        for (Entry &e : out_.entries) {
            if (e.kind != scene::OBJECT || !e.mesh.mesh) continue;
            auto m = mine.find(e.seq), th = theirs.find(e.seq);
            bool same = (m == mine.end() && th == theirs.end()) || (m != mine.end() && th != theirs.end() && m->second == th->second);
            if (!same) e.rec_count = 0;
        }
    }
    build_list(out_, fr, L);
    return out_;
}

}  // namespace enh
