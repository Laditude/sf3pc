// Gate E2's comparison: see e2.h.
#include "e2.h"
#include <algorithm>
#include <chrono>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <map>
#include <string>

namespace enh {

namespace {

using scene::Rec;

FILE *g_out;
std::string g_path;
FILE *g_det;

struct Counts {
    u64 frames = 0, frames_bad = 0, entries = 0, unreadable = 0;
    u64 polys = 0;                          // compared (a record paired with a polygon)
    u64 exact = 0, within1 = 0, worse = 0;  // by the worst vertex of the polygon: floor equal; one dot off; more
    u64 miss_enh = 0, miss_rec = 0;         // records with no polygon; polygons with no record
    u64 passthrough = 0;                    // 2D / sprite / unreadable records (carried over, not compared)
    u64 order_diff = 0, order_frames = 0;   // matched items out of the records' order; frames with any
    u64 verts = 0, v_exact = 0, v_within1 = 0;
    u64 attr_checked = 0, attr_bad = 0;     // unlit polygons: CMDPMOD, CMDCOLR, CMDGRDA against the record
    u64 tex_checked = 0, tex_bad = 0;       // textured polygons: CMDSRCA/CMDSIZE against the record
    u64 reordered8 = 0;                     // matched only by one of the other four corner orders
    std::map<std::string, u64> why_worse, why_miss_enh, why_miss_rec;
    std::map<std::string, u64> bymode;
    std::vector<double> us;                 // the front end's time per frame with polygons
    u64 front_polys = 0;
} g;

inline int s16at(const Rec &r, int o) { return (s16)((r.w[o] << 8) | r.w[o + 1]); }

// the corner orders: record point k is polygon point ORD[o][k]. 0-3 are the slave's own (the first on-screen point leads:
// point k ^ lead), 4-7 the others a model's quad may be turned or mirrored to
const int ORD[8][4] = {{0, 1, 2, 3}, {1, 0, 3, 2}, {2, 3, 0, 1}, {3, 2, 1, 0}, {1, 2, 3, 0}, {3, 0, 1, 2}, {0, 3, 2, 1}, {2, 1, 0, 3}};

// the integer error of a polygon (float vertices) against a record's four points: the worst vertex's larger axis
// difference of floor(v) and the record's point (16 bits: what the float exceeds wraps), the best corner order
int poly_err(const Poly &p, const Rec &r, int *order = nullptr, int *per_vertex = nullptr)
{
    // the order is chosen on the vertices SGL leaves alone (a fitted one only has to lie inside the +-512 box: SGL moved
    // it); the error reported is the plain worst vertex under that order
    long long best_m = 1LL << 60;
    int bo = 0;
    int bpv[4] = {}, berr = 0;
    for (int o = 0; o < 8; o++) {
        int e = 0, m = 0, pv[4], sum = 0;
        for (int k = 0; k < 4; k++) {
            int rx = s16at(r, 12 + 4 * k), ry = s16at(r, 14 + 4 * k);
            const Vert &v = p.v[ORD[o][k]];
            int fx = (s16)(int)std::floor((double)v.x), fy = (s16)(int)std::floor((double)v.y);
            pv[k] = std::max(std::abs(fx - rx), std::abs(fy - ry));
            e = std::max(e, pv[k]);
            sum += std::min(pv[k], 3000);
            if (v.flags & V_FIT) m = std::max(m, pv[k] <= 1 || (std::abs(rx) <= 512 && std::abs(ry) <= 512) ? 0 : 1000);
            else m = std::max(m, pv[k]);
        }
        long long score = (long long)m * 1000000LL + sum;
        if (score < best_m) { best_m = score; bo = o; berr = e; memcpy(bpv, pv, sizeof pv); }
        if (o == 3 && berr <= 1) break;     // matched by the slave's own corner orders
    }
    if (order) *order = bo;
    if (per_vertex) memcpy(per_vertex, bpv, sizeof bpv);
    return berr;
}

int drop_err(const Drop &d, const Rec &r)
{
    Poly p;
    memset(&p, 0, sizeof p);
    for (int k = 0; k < 4; k++) p.v[k] = d.v[k];
    return poly_err(p, r);
}

// the longest increasing subsequence's length
size_t lis(const std::vector<u32> &a)
{
    std::vector<u32> t;
    for (u32 x : a) {
        auto it = std::lower_bound(t.begin(), t.end(), x);
        if (it == t.end()) t.push_back(x); else *it = x;
    }
    return t.size();
}

std::string vtxt(const Vert *v)
{
    char b[160];
    snprintf(b, sizeof b, "(%.2f,%.2f) (%.2f,%.2f) (%.2f,%.2f) (%.2f,%.2f)", v[0].x, v[0].y, v[1].x, v[1].y, v[2].x, v[2].y, v[3].x, v[3].y);
    return b;
}
std::string rtxt(const Rec &r)
{
    char b[160];
    snprintf(b, sizeof b, "(%d,%d) (%d,%d) (%d,%d) (%d,%d)", s16at(r, 12), s16at(r, 14), s16at(r, 16), s16at(r, 18), s16at(r, 20),
             s16at(r, 22), s16at(r, 24), s16at(r, 26));
    return b;
}

// why a polygon is more than a dot off. SGL pulls an off-screen point in when its "fit" is on (the record's point then
// lies inside +-512); the float keeps the point where it is, by design. Verified: every vertex more than a dot off has
// the fit flag and the record's point is inside the box.
std::string why_worse(const Poly &p, const Rec &r, int bo, const int *pv)
{
    bool all_fit = true, wrap = false, near_ = false;
    for (int k = 0; k < 4; k++) {
        const Vert &v = p.v[ORD[bo][k]];
        near_ |= (v.flags & V_NEAR) != 0;
        wrap |= std::fabs(v.x) >= 32767.0f || std::fabs(v.y) >= 32767.0f;
        if (pv[k] > 1) {
            bool in_box = std::abs(s16at(r, 12 + 4 * k)) <= 512 && std::abs(s16at(r, 14 + 4 * k)) <= 512;
            all_fit &= (v.flags & V_FIT) != 0 && in_box;
        }
    }
    if (wrap) return "a vertex past 16 bits (the record wraps it)";
    if (all_fit) return "SGL's fit pulled an off-screen vertex into +-512 (the float keeps its place)";
    if (near_) return "unexplained, a vertex clamped at the near limit";
    return "unexplained";
}

}  // namespace

void e2_open(const char *path)
{
    g_path = path;
    g_out = fopen(path, "w");
    if (!g_out) { fprintf(stderr, "sf3pc: --sgl-e2: cannot write %s\n", path); exit(1); }
}
bool e2_on() { return g_out != nullptr; }

void e2_frame(const scene::SceneFrame &f, const Reader &rd)
{
    static Frame fr;
    fr.keep_drops = false;                                  // the timed build is the plain one
    auto t0 = std::chrono::steady_clock::now();
    front_build(f, rd, fr);
    double us = std::chrono::duration<double, std::micro>(std::chrono::steady_clock::now() - t0).count();
    fr.keep_drops = true;                                   // again with the drop list (the explanations)
    front_build(f, rd, fr);
    g.frames++;
    if (fr.polys.size() || f.entries.size()) { g.us.push_back(us); g.front_polys += fr.polys.size(); }
    // per entry: the enhanced polygons' range (they were made entry by entry)
    std::vector<std::pair<u32, u32>> pr(f.entries.size(), {0, 0});
    for (u32 j = 0; j < fr.polys.size(); j++) {
        auto &r = pr[fr.polys[j].entry];
        if (!r.second) r.first = j;
        r.second++;
    }
    std::vector<s32> rec_poly(f.recs.size(), -1), poly_rec(fr.polys.size(), -1);
    u64 worse_here = 0, miss_here = 0;
    std::string det;
    auto note = [&](const std::string &s) { if (det.size() < 6000) det += s + "\n"; };

    for (const scene::Entry &e : f.entries) {
        if (e.kind != scene::OBJECT || !e.mesh.mesh) {
            if (e.kind == scene::OBJECT) g.unreadable++;
            g.passthrough += e.rec_count;
            continue;
        }
        g.entries++;
        u32 np = pr[e.seq].second, p0 = pr[e.seq].first, nr = e.rec_count;
        // the polygons in the slave's order against the records in its order: a record takes the next polygon within
        // two dots (anchors); what lies between anchors is paired by place and judged
        std::vector<std::pair<s32, s32>> pairs;           // (record, polygon)
        u32 i = 0, j = 0, ai = 0, aj = 0;                 // i, j: scan; ai, aj: after the last anchor
        auto gap = [&](u32 ie, u32 je) {
            u32 a = ai, b = aj;
            for (; a < ie && b < je; a++, b++) pairs.push_back({(s32)a, (s32)b});
            for (; a < ie; a++) pairs.push_back({(s32)a, -1});
            for (; b < je; b++) pairs.push_back({-1, (s32)b});
        };
        while (i < nr) {
            const Rec &r = f.recs[e.rec_first + i];
            u32 found = ~0u;
            for (u32 t = j; t < np && t < j + 24; t++)
                if (poly_err(fr.polys[p0 + t], r) <= 2) { found = t; break; }
            if (found == ~0u) { i++; continue; }
            gap(i, found);
            pairs.push_back({(s32)i, (s32)found});
            i++; j = found + 1; ai = i; aj = j;
        }
        gap(nr, np);
        for (auto &pq : pairs) {
            if (pq.first >= 0 && pq.second >= 0) {
                const Rec &r = f.recs[e.rec_first + pq.first];
                const Poly &p = fr.polys[p0 + pq.second];
                rec_poly[e.rec_first + pq.first] = (s32)(p0 + pq.second);
                poly_rec[p0 + pq.second] = (s32)(e.rec_first + pq.first);
                int bo = 0, pv[4];
                int err = poly_err(p, r, &bo, pv);
                bool oo = bo >= 4;
                g.polys++;
                for (int k = 0; k < 4; k++) { g.verts++; g.v_exact += pv[k] == 0; g.v_within1 += pv[k] <= 1; }
                if (err == 0) g.exact++;
                else if (err == 1) g.within1++;
                else {
                    g.worse++; worse_here++;
                    std::string why = why_worse(p, r, bo, pv);
                    g.why_worse[why]++;
                    char b[400];
                    snprintf(b, sizeof b, "  worse (err %d, %s): entry %u poly %u mode %u key %04X: enhanced %s record %s", err, why.c_str(),
                             e.seq, p.index, p.mode, p.key, vtxt(p.v).c_str(), rtxt(r).c_str());
                    note(b);
                }
                g.reordered8 += oo;
                if (!p.lit) {                               // the attribute the record repeats
                    u16 pm = (u16)(r.w[4] << 8 | r.w[5]), co = (u16)(r.w[6] << 8 | r.w[7]), gr = (u16)(r.w[28] << 8 | r.w[29]);
                    g.attr_checked++;
                    if (pm != p.pmod || co != p.colour || gr != p.gouraud) g.attr_bad++;
                }
                if (p.textured && p.srcsize) {
                    u32 w = (u32)r.w[8] << 24 | (u32)r.w[9] << 16 | (u32)r.w[10] << 8 | r.w[11];
                    g.tex_checked++;
                    g.tex_bad += w != p.srcsize;
                }
            } else if (pq.first >= 0) {
                const Rec &r = f.recs[e.rec_first + pq.first];
                g.miss_enh++; miss_here++;
                // explained when a dropped polygon of this entry has the record's points
                std::string why = "unexplained";
                for (const Drop &d : fr.drops)
                    if (d.entry == e.seq && drop_err(d, r) <= 2) {
                        char b[80];
                        snprintf(b, sizeof b, "dropped by the front end: %s (mode %u, dot %.4f)", d.reason == DROP_BACK ? "back face" : "depth piece", d.mode, d.dot);
                        why = d.reason == DROP_BACK ? "dropped as a back face by the float test (the slave drew it)" :
                                                       "dropped by the depth piece (the slave drew it)";
                        note(std::string("  missing in enhanced: ") + b + " entry " + std::to_string(e.seq) + " record " + rtxt(r));
                        break;
                    }
                if (why == "unexplained") note("  missing in enhanced: unexplained, entry " + std::to_string(e.seq) + " record " + rtxt(r));
                g.why_miss_enh[why]++;
            } else {
                const Poly &p = fr.polys[p0 + pq.second];
                g.miss_rec++; miss_here++;
                char b[300];
                snprintf(b, sizeof b, "  missing in records: entry %u poly %u mode %u key %04X: %s", e.seq, p.index, p.mode, p.key, vtxt(p.v).c_str());
                note(b);
                snprintf(b, sizeof b, "mode %u%s", p.mode, p.turned ? " (turned)" : "");
                g.why_miss_rec[b]++;
            }
        }
    }
    // the order: the matched items in the enhanced list's order against the records' order (the exact list's)
    {
        std::vector<u32> rank(f.recs.size());                // record -> position in the exact list's order
        for (u32 gk = 0, pos = 0; gk < 2; gk++) {
            std::vector<u32> idx;
            for (const scene::Entry &e : f.entries)
                if ((e.group ? 1u : 0u) == gk)
                    for (u32 k = 0; k < e.rec_count; k++) idx.push_back(e.rec_first + k);
            std::stable_sort(idx.begin(), idx.end(), [&](u32 a, u32 b) { return f.recs[a].key() > f.recs[b].key(); });
            for (u32 x : idx) rank[x] = pos++;
        }
        std::vector<u32> seq;
        for (const Item &it : fr.items) {
            s32 rec = it.rec >= 0 ? it.rec : (it.poly >= 0 ? poly_rec[it.poly] : -1);
            if (rec >= 0) seq.push_back(rank[rec]);
        }
        size_t l = lis(seq);
        if (l < seq.size()) { g.order_diff += seq.size() - l; g.order_frames++; note("  order: " + std::to_string(seq.size() - l) + " of " + std::to_string(seq.size()) + " matched items out of place"); }
    }
    if (worse_here || miss_here) {
        g.frames_bad++;
        if (!g_det) g_det = fopen((g_path + ".frames").c_str(), "w");
        if (g_det) fprintf(g_det, "frame serial %u (V-blank %u, logic %u): %zu entries, %zu polygons, %zu records: %llu worse, %llu missing\n%s", f.serial,
                           f.vblank, f.logic_frame, f.entries.size(), fr.polys.size(), f.recs.size(), (unsigned long long)worse_here,
                           (unsigned long long)miss_here, det.c_str());
    }
}

void e2_report()
{
    if (!g_out) return;
    auto L = [&](const char *fmt, auto... a) {
        char b[600];
        snprintf(b, sizeof b, fmt, a...);
        printf("%s\n", b);
        fprintf(g_out, "%s\n", b);
    };
    L("sf3pc: E2: %llu frames (%llu with a worse polygon or a missing one), %llu object entries (%llu without a readable mesh), %llu records passed through",
      (unsigned long long)g.frames, (unsigned long long)g.frames_bad, (unsigned long long)g.entries, (unsigned long long)g.unreadable, (unsigned long long)g.passthrough);
    L("sf3pc: E2 polygons compared %llu: exact %llu, within one dot %llu, worse %llu; missing in the enhanced list %llu, missing in the records %llu; "
      "order: %llu matched items out of place in %llu frames",
      (unsigned long long)g.polys, (unsigned long long)g.exact, (unsigned long long)g.within1, (unsigned long long)g.worse, (unsigned long long)g.miss_enh,
      (unsigned long long)g.miss_rec, (unsigned long long)g.order_diff, (unsigned long long)g.order_frames);
    L("sf3pc: E2 vertices %llu: exact %llu, within one dot %llu; matched by another corner order than the slave's %llu; attributes of unlit polygons %llu checked, %llu differ; "
      "texture words %llu checked, %llu differ",
      (unsigned long long)g.verts, (unsigned long long)g.v_exact, (unsigned long long)g.v_within1, (unsigned long long)g.reordered8,
      (unsigned long long)g.attr_checked, (unsigned long long)g.attr_bad, (unsigned long long)g.tex_checked, (unsigned long long)g.tex_bad);
    for (auto &kv : g.why_worse) L("sf3pc: E2   worse: %llu  %s", (unsigned long long)kv.second, kv.first.c_str());
    for (auto &kv : g.why_miss_enh) L("sf3pc: E2   record without a polygon: %llu  %s", (unsigned long long)kv.second, kv.first.c_str());
    {
        std::vector<std::pair<u64, std::string>> v;
        for (auto &kv : g.why_miss_rec) v.push_back({kv.second, kv.first});
        std::sort(v.rbegin(), v.rend());
        for (size_t k = 0; k < v.size() && k < 8; k++) L("sf3pc: E2   polygon without a record: %llu  %s", (unsigned long long)v[k].first, v[k].second.c_str());
    }
    if (!g.us.empty()) {
        std::vector<double> u = g.us;
        std::sort(u.begin(), u.end());
        double sum = 0;
        for (double x : u) sum += x;
        L("sf3pc: E2 front end: %zu frames, mean %.1f us, median %.1f, p99 %.1f, max %.1f; %.2f polygons a frame; %.3f us a polygon",
          u.size(), sum / u.size(), u[u.size() / 2], u[std::min(u.size() - 1, u.size() * 99 / 100)], u.back(), (double)g.front_polys / u.size(),
          g.front_polys ? sum / (double)g.front_polys : 0.0);
    }
    fclose(g_out);
    g_out = nullptr;
    if (g_det) { fclose(g_det); g_det = nullptr; }
}

}  // namespace enh
