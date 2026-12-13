// The float front end: see enhanced.h. The rules are those of SGL's slave (decomp 1st_sgl7.c, sgl_slv_object and the
// polygon modes' pieces); the geometry is float (double inside, float out), the depth key keeps the slave's integer rule
// on the depth the same transform gives.
#include "enhanced.h"
#include "e2.h"
#include <deque>
#include <mutex>
#include <algorithm>
#include <cmath>
#include <cstring>
#include <map>

namespace enh {

namespace {

using s64 = long long;

// ---- the polygon modes (the game's table at 0x06016270: per mode the addresses of its depth, order and command piece)
enum Z : u8 { Z_NONE, Z_MID, Z_MIN, Z_MAX, Z_PREV, Z_MID_N, Z_MIN_N, Z_MAX_N, Z_PREV_N, Z_MID0, Z_UNKNOWN };
struct Mode { u8 z = Z_UNKNOWN, textured = 0, lit = LIT_NONE; };
Mode g_mode[128];
bool g_ready;

Z z_of(u32 a)
{
    switch (a) {
    case 0x06015FCC: return Z_NONE;
    case 0x06016018: return Z_MID;
    case 0x0601605E: return Z_MIN;
    case 0x060160AC: return Z_MAX;
    case 0x060160FA: return Z_PREV;
    case 0x06016120: return Z_MID_N;
    case 0x0601616E: return Z_MIN_N;
    case 0x060161C4: return Z_MAX_N;
    case 0x06016220: return Z_PREV_N;
    case 0x06016D84: return Z_MID0;
    }
    return Z_UNKNOWN;
}

// the slave's per-polygon state for the depth pieces: its four points' records (z as the 16.16 the slave keeps, the
// off-screen flag) and the depth carried from polygon to polygon
struct Slv {
    s32 z[4];
    bool off[4];
    u32 depth;
    u32 bias, far_;             // the depth bias (GBR+108 x8 with the flag, >> 16, >> shift); the depth range (sign-extended GBR+160)
    bool x8;
};

inline u32 shr_loop(u32 v, u32 k) { return (k == 0 || k >= 32) ? 0 : v >> k; }   // the slave's do { v >>= 1 } while (--k)

inline bool z_range(Slv &c, s32 z)
{
    c.depth = (u32)z;
    return (u32)(z - (s32)c.bias) <= c.far_;
}

inline bool z_near(Slv &c, u32 z)
{
    u32 b = c.bias << 16;
    c.depth = z;
    if (z > (c.far_ << 16) + b || !((s32)z > (s32)(b >> 1))) return false;
    c.depth = z >> 16;
    return !(c.off[0] && c.off[1] && c.off[2] && c.off[3]);
}

// the slave's MAC.L x3: three signed 32-bit products summed in 64 bits (wrapping)
inline s64 mac3(s32 a0, s32 a1, s32 a2, s32 b0, s32 b1, s32 b2)
{
    return (s64)((u64)((s64)a0 * b0) + (u64)((s64)a1 * b1) + (u64)((s64)a2 * b2));
}

inline s32 zhi(s32 z) { return (s32)(s16)((u32)z >> 16); }

// the depth piece of a mode: false drops the polygon; the depth into c.depth
bool depth_piece(u8 zk, Slv &c)
{
    u32 s;
    s32 z;
    switch (zk) {
    case Z_NONE: return false;
    case Z_MID:
        s = (u32)c.z[0] + (u32)c.z[1] + (u32)c.z[2] + (u32)c.z[3];
        if (c.x8) s <<= 3;
        return z_range(c, (s32)(s16)(s >> 16) >> 2);
    case Z_MIN:
    case Z_MAX:
        z = zhi(c.z[0]);
        for (int k = 1; k < 4; k++) {
            s32 t = zhi(c.z[k]);
            if (zk == Z_MIN ? z > t : !(z >= t)) z = t;
        }
        if (c.x8) z <<= 3;
        return z_range(c, z);
    case Z_PREV:
    case Z_PREV_N: return c.depth <= c.far_;
    case Z_MID_N:
        s = (u32)c.z[0] + (u32)c.z[1] + (u32)c.z[2] + (u32)c.z[3];
        s = (u32)((s32)s >> 1);
        if (c.x8) s <<= 3;
        return z_near(c, (u32)((s32)s >> 1));
    case Z_MIN_N:
    case Z_MAX_N:
        z = c.z[0];
        for (int k = 1; k < 4; k++) {
            s32 t = c.z[k];
            if (zk == Z_MIN_N ? z > t : !(z >= t)) z = t;
        }
        if (c.x8) z <<= 3;
        return z_near(c, (u32)z);
    case Z_MID0:
        s = (u32)c.z[0] + (u32)c.z[1] + (u32)c.z[2] + (u32)c.z[3];
        z = (s32)(s16)(s >> 16) >> 2;
        if ((u32)(z - (s32)c.bias) > c.far_) { c.depth = (u32)z >> 2; return false; }
        c.depth = 0;
        return true;
    }
    return false;
}

struct Pending { u16 key; u32 poly; };

struct P { float x, y, z, invw; u8 fl; s32 xfix, yfix, zfix; bool off; };    // a projected point

void add_drop(Frame &out, const std::vector<P> &pt, const scene::Poly &pl, u32 entry, u32 index, u8 reason, u8 mode, float dot)
{
    out.drops.emplace_back();
    Drop &d = out.drops.back();
    for (int k = 0; k < 4; k++) {
        const P &q = pt[pl.v[k]];
        d.v[k].x = q.x; d.v[k].y = q.y; d.v[k].z = q.z; d.v[k].invw = q.invw; d.v[k].flags = q.fl;
    }
    d.entry = entry; d.index = index; d.reason = reason; d.mode = mode; d.dot = dot;
}

}  // namespace

void front_modes(const Reader &r)
{
    for (u32 m = 0; m < 128; m++) {
        u32 base = 0x06016270 + m * 16;
        u32 zf = r.rd32(base, r.ctx), of = r.rd32(base + 4, r.ctx), wf = r.rd32(base + 8, r.ctx);
        Mode &d = g_mode[m];
        d.z = z_of(zf);
        d.textured = of == 0x06016A70 || wf == 0x06015FD0 || wf == 0x06016C84;
        d.lit = wf == 0x06016B88 ? LIT_RAMP : wf == 0x06016C4C ? LIT_SHADE : wf == 0x06016C84 ? LIT_TEXTURED : LIT_NONE;
    }
    g_ready = false;
    for (const Mode &d : g_mode) g_ready |= d.z != Z_UNKNOWN;       // (the table is the game's: ready once it holds known pieces)
}
bool front_modes_ready() { return g_ready; }

void front_build(const scene::SceneFrame &f, const Reader &rd, Frame &out)
{
    using scene::Entry;
    out.clear();
    if (!g_ready) front_modes(rd);
    static thread_local std::vector<double> vx, vy, vz;
    static thread_local std::vector<Pending> pend[2];       // per bucket group: the polygons and records in push order
    static thread_local std::vector<Item> pitem[2];
    pend[0].clear(); pend[1].clear(); pitem[0].clear(); pitem[1].clear();
    Stats &st = out.st;
    for (const Entry &e : f.entries) {
        u32 g = e.group ? 1 : 0;
        bool object = e.kind == scene::OBJECT && e.mesh.mesh;
        if (e.kind == scene::OBJECT) st.objects++;
        if (!object) {                                      // 2D, sprites, the unreadable: their records as they are
            if (e.kind == scene::OBJECT) st.unreadable++;
            for (u32 k = 0; k < e.rec_count; k++) {
                Item it; it.rec = (s32)(e.rec_first + k);
                pend[g].push_back({f.recs[e.rec_first + k].key(), 0});
                pitem[g].push_back(it);
                st.passthrough++;
            }
            continue;
        }
        const scene::Mesh &M = *e.mesh.mesh;
        const scene::ObjState &os = e.os;
        const s32 *m = e.modelview;
        size_t n = M.points.size();
        vx.resize(n); vy.resize(n); vz.resize(n);
        // the near limit and the projection's focal (16.16 words as the slave has them)
        u32 g108 = (u32)e.focal;
        u32 near_fix = shr_loop(g108 >> 1, (u32)((s32)(s8)e.depth_shift + 1));
        double focal = (double)(s32)g108 / 65536.0, near_z = (double)near_fix / 65536.0;
        std::vector<double> &Z = vz;     // the depth each point is projected with (clamped to the near limit)
        // the points through the matrix (the slave's MAC.L: 64-bit sums, truncated to 16.16; here the same sums in
        // double, exact at these sizes) and the screen: x * focal / z, z clamped to the near limit
        static thread_local std::vector<P> pt;
        pt.resize(n);
        double wx = (double)(os.win >> 16) + 2.0 * (double)os.margin, wy = (double)(os.win & 0xFFFF) + (double)os.margin;
        for (size_t i = 0; i < n; i++) {
            s64 px = M.points[i].x, py = M.points[i].y, pz = M.points[i].z;
            // the slave's MAC.L sums (64-bit, exact) truncated to 16.16, then the matrix's translation
            s64 rx = (s64)m[0] * px + (s64)m[1] * py + (s64)m[2] * pz;
            s64 ry = (s64)m[4] * px + (s64)m[5] * py + (s64)m[6] * pz;
            s64 rz = (s64)m[8] * px + (s64)m[9] * py + (s64)m[10] * pz;
            s32 xfix = (s32)((rx >> 16) + m[3]), yfix = (s32)((ry >> 16) + m[7]), zfix = (s32)((rz >> 16) + m[11]);
            double mx = (double)rx / 4294967296.0 + m[3] / 65536.0;     // the same in float: not truncated to 1/65536
            double my = (double)ry / 4294967296.0 + m[7] / 65536.0;
            double mz = (double)rz / 4294967296.0 + m[11] / 65536.0;
            P &q = pt[i];
            q.fl = 0;
            double zp = mz;
            if (zfix < (s32)near_fix) { zfix = (s32)near_fix; zp = near_z; q.fl |= V_NEAR; }
            double inv = zp > 0 ? 1.0 / zp : 0.0;
            double sx = mx * focal * inv, sy = my * focal * inv;
            // the off-screen flag: the centre's offset and the margin against the window (unsigned compares), on the
            // projected integer dots (the slave's division unit when saturn_decisions, floor of the float else)
            s32 ix, iy;
            if (out.saturn_decisions) {
                s64 dividend = (s64)(u64)(((u64)(s64)(s16)(g108 >> 16) << 32) | (u32)(g108 << 16));
                s32 qd = zfix > 0 ? (s32)(dividend / zfix) : 0;
                ix = (s32)(((s64)xfix * qd) >> 32);
                iy = (s32)(((s64)yfix * qd) >> 32);
            } else {
                ix = (s32)std::floor(sx);
                iy = (s32)std::floor(sy);
            }
            bool offx = (u32)((s32)(os.cx + ix) + (s32)os.margin) >= (u32)wx;
            bool offy = (u32)(os.cy + iy) >= (u32)wy;
            q.off = offx || offy;
            if (q.off) { q.fl |= V_OFF; if (os.fit & 1) q.fl |= V_FIT; }
            q.x = (float)sx; q.y = (float)sy; q.z = (float)mz; q.invw = (float)inv;
            q.xfix = xfix; q.yfix = yfix; q.zfix = zfix;
            vx[i] = mx; vy[i] = my; Z[i] = zp;
        }
        // the polygons
        Slv c;
        c.x8 = os.x8 != 0;
        c.far_ = (u32)os.far_depth;
        u32 d = c.x8 ? g108 << 3 : g108;
        d >>= 16;
        c.bias = shr_loop(d, (u32)(s32)(s8)e.depth_shift);
        c.depth = 0xFFFFFFFFu;
        const double lx = e.light[0] / 65536.0, ly = e.light[1] / 65536.0, lz = e.light[2] / 65536.0;
        for (size_t pi = 0; pi < M.polys.size(); pi++) {
            const scene::Poly &pl = M.polys[pi];
            const scene::Material &mt = M.mats[pi];
            st.considered++;
            bool bad = false;
            for (int k = 0; k < 4; k++) bad |= pl.v[k] >= n;
            if (bad) continue;
            // the normal through the matrix's rotation, and the facing test: the first point's view vector (z as clamped)
            // against the normal
            const P &q0 = pt[pl.v[0]];
            double nx, ny, nz, dot;
            bool turned = false, back;
            if (out.saturn_decisions) {         // the slave's own fixed-point sums
                s32 n0 = (s32)(mac3(pl.n[0], pl.n[1], pl.n[2], m[0], m[1], m[2]) >> 16);
                s32 n1 = (s32)(mac3(pl.n[0], pl.n[1], pl.n[2], m[4], m[5], m[6]) >> 16);
                s32 n2 = (s32)(mac3(pl.n[0], pl.n[1], pl.n[2], m[8], m[9], m[10]) >> 16);
                s32 xw = (q0.xfix & ~1) | (q0.off ? 1 : 0);
                s32 dh = (s32)(mac3(xw, q0.yfix, q0.zfix, n0, n1, n2) >> 32);
                back = dh >= os.face;
                dot = (double)mac3(xw, q0.yfix, q0.zfix, n0, n1, n2) / 4294967296.0;
                nx = n0 / 65536.0; ny = n1 / 65536.0; nz = n2 / 65536.0;
            } else {
                nx = (m[0] * (double)pl.n[0] + m[1] * (double)pl.n[1] + m[2] * (double)pl.n[2]) / 4294967296.0;
                ny = (m[4] * (double)pl.n[0] + m[5] * (double)pl.n[1] + m[6] * (double)pl.n[2]) / 4294967296.0;
                nz = (m[8] * (double)pl.n[0] + m[9] * (double)pl.n[1] + m[10] * (double)pl.n[2]) / 4294967296.0;
                dot = vx[pl.v[0]] * nx + vy[pl.v[0]] * ny + Z[pl.v[0]] * nz;
                back = std::floor(dot) >= (double)os.face;
            }
            if (back) {
                if (!(mt.flag & 1)) {
                    st.back++;
                    if (out.keep_drops) add_drop(out, pt, pl, e.seq, (u32)pi, DROP_BACK, mt.sort & 127, (float)dot);
                    continue;
                }
                nx = -nx; ny = -ny; nz = -nz;
                turned = true;
                st.turned++;
            }
            const Mode &md = g_mode[mt.sort & 127];
            for (int k = 0; k < 4; k++) { c.z[k] = pt[pl.v[k]].zfix; c.off[k] = pt[pl.v[k]].off; }
            if (!depth_piece(md.z, c)) {
                st.dropped_z++;
                if (out.keep_drops) add_drop(out, pt, pl, e.seq, (u32)pi, DROP_DEPTH, mt.sort & 127, (float)dot);
                continue;
            }
            out.polys.emplace_back();
            Poly &o = out.polys.back();
            for (int k = 0; k < 4; k++) {
                const P &q = pt[pl.v[k]];
                o.v[k].x = q.x; o.v[k].y = q.y; o.v[k].z = q.z; o.v[k].invw = q.invw; o.v[k].flags = q.fl;
            }
            o.entry = e.seq; o.index = (u32)pi;
            o.key = (u16)c.depth;
            o.depth = (float)((double)(s32)c.depth);
            o.group = (u8)g;
            o.mode = mt.sort & 127;
            o.lit = md.lit; o.textured = md.textured; o.turned = turned; o.seam = e.seam;
            o.pmod = mt.pmod; o.colour = mt.colour; o.gouraud = mt.gouraud; o.ctrl = mt.dir;
            o.texno = mt.texno;
            o.srcsize = md.textured && os.tex_table && rd.rd32 ? rd.rd32(os.tex_table + 4 + (u32)((s32)(s16)mt.texno * 8), rd.ctx) : 0;
            o.n[0] = (float)nx; o.n[1] = (float)ny; o.n[2] = (float)nz;
            o.light_dot = (float)(nx * lx + ny * ly + nz * lz);
            Item it; it.poly = (s32)out.polys.size() - 1;
            pend[g].push_back({o.key, 0});
            pitem[g].push_back(it);
            st.drawn++;
        }
    }
    // the draw order: each group by key descending, equal keys in push order (the frame end's radix sort)
    for (u32 g = 0; g < 2; g++) {
        size_t n = pend[g].size();
        static thread_local std::vector<u32> idx;
        idx.resize(n);
        for (u32 i = 0; i < n; i++) idx[i] = i;
        std::stable_sort(idx.begin(), idx.end(), [&](u32 a, u32 b) { return pend[g][a].key > pend[g][b].key; });
        for (u32 i : idx) out.items.push_back(pitem[g][i]);
        if (g == 0) out.split = (u32)out.items.size();
    }
}

// ---- SG4b: the enhanced list ----

namespace {

inline int rs16(const scene::Rec &r, int o) { return (s16)((r.w[o] << 8) | r.w[o + 1]); }
inline void put16(u8 *p, u32 v) { p[0] = (u8)(v >> 8); p[1] = (u8)v; }

// the slave's corner orders: record corner k is the polygon's point k ^ lead (the first point on screen leads; the record's flip
// bits are xored to match, so the texture runs as the model's). The order that fits the record's integer points best.
int pick_lead(const Poly &p, const scene::Rec &r)
{
    long long best = 1LL << 60;
    int bo = 0;
    for (int o = 0; o < 4; o++) {
        long long sum = 0;
        for (int k = 0; k < 4; k++) {
            const Vert &v = p.v[k ^ o];
            int rx = rs16(r, 12 + 4 * k), ry = rs16(r, 14 + 4 * k);
            int fx = (s16)(int)std::floor((double)v.x), fy = (s16)(int)std::floor((double)v.y);
            int d = std::max(std::abs(fx - rx), std::abs(fy - ry));
            if ((v.flags & V_FIT) && std::abs(rx) <= 512 && std::abs(ry) <= 512) d = 0;      // SGL moved it: only the box counts
            sum += std::min(d, 3000);
        }
        if (sum < best) { best = sum; bo = o; }
    }
    return bo;
}

}  // namespace

void build_list(const scene::SceneFrame &f, const Frame &fr, List &out, const std::vector<s32> *partner_in, const std::vector<const Poly *> *ref)
{
    using scene::Rec;
    out.polys.clear();
    out.src_poly.clear();
    out.src_rec.clear();
    out.paired = out.unpaired = out.exact = 0;
    // each poly's partner record: the entry's records in the slave's push order against its polygons in theirs
    static thread_local std::vector<s32> partner;
    partner.assign(fr.polys.size(), -1);
    if (partner_in && partner_in->size() == fr.polys.size()) partner = *partner_in;
    else {
        std::map<u32, const scene::Entry *> by_seq;
        for (const scene::Entry &e : f.entries) if (e.kind == scene::OBJECT) by_seq[e.seq] = &e;
        for (size_t i = 0; i < fr.polys.size();) {
            size_t j = i;
            while (j < fr.polys.size() && fr.polys[j].entry == fr.polys[i].entry) j++;
            auto it = by_seq.find(fr.polys[i].entry);
            if (it != by_seq.end() && it->second->rec_count == j - i)
                for (size_t k = i; k < j; k++) partner[k] = (s32)(it->second->rec_first + (k - i));
            i = j;
        }
    }
    u32 n = (u32)fr.items.size();
    out.bytes.assign((size_t)(3 + 1 + 2 + n + 1) * 32, 0);
    out.cls.assign((size_t)(3 + 1 + 2 + n + 1), scene::CLS_2D);
    static thread_local std::vector<u8> rcls;               // a record's class: its entry's kind (the slave's polygons of an object are 3D)
    rcls.assign(f.recs.size(), scene::CLS_2D);
    for (const scene::Entry &e : f.entries)
        if (e.kind == scene::OBJECT)
            for (u32 q = 0; q < e.rec_count && e.rec_first + q < rcls.size(); q++) rcls[e.rec_first + q] = scene::CLS_3D;
    u8 *b = out.bytes.data();
    u32 k = 0;
    auto put = [&](const Rec &r, u8 c = scene::CLS_2D) { out.cls[k] = c; memcpy(b + 32 * k++, r.w, 32); };
    for (const Rec &h : f.st.head) put(h);
    if (f.st.backdrop) put(f.st.backdrop_cmd);
    for (u32 i = 0; i < n; i++) {
        if (i == fr.split && f.st.mid) { put(f.st.mid_cmd[0]); put(f.st.mid_cmd[1]); }
        const Item &it = fr.items[i];
        if (it.rec >= 0) { put(f.recs[it.rec], rcls[it.rec]); out.exact++; continue; }
        const Poly &p = fr.polys[it.poly];
        if (partner[it.poly] >= 0) {                        // a polyline or a line (command types 5, 6: SGL's wire modes) is no
            const Rec &r0 = f.recs[partner[it.poly]];       // filled polygon: its record goes in as it is (a float polygon would fill it,
            u32 ty = r0.w[1] & 15;                          // the record's texture words as a texture; PD's Dark Kraken floor)
            if (ty == 5 || ty == 6) { put(r0, rcls[partner[it.poly]]); out.exact++; continue; }
        }
        out.cls[k] = scene::CLS_3D;                         // a marker stands for a float polygon of an object
        u8 *m = b + 32 * k++;
        FPoly fp;
        int lead = 0;
        s32 used_rec = -1;
        if (partner[it.poly] >= 0 && out.polys.size() < 65535) {
            used_rec = partner[it.poly];
            const Rec &r = f.recs[partner[it.poly]];
            // (13 Dec 2026, review) an in-between polygon is t of the way from its record's moment: moved further than its own size, every
            // order fits the record's points equally and the first won (a small polygon at the window's edge mirrored for a refresh). Its
            // record's own frame's polygon picks the order instead (the order A's, or B's, own picture used)
            const Poly *rp = ref && ref->size() == fr.polys.size() ? (*ref)[it.poly] : nullptr;
            lead = pick_lead(rp ? *rp : p, r);
            memcpy(m, r.w, 32);
            u32 ctl = (u32)(r.w[0] << 8 | r.w[1]);
            put16(m + 0x0C, ctl);                           // the integer vertices are not needed: the original control word
            put16(m + 0x0E, 0);
            put16(m, (ctl & 0xFFF0) | 12);
            out.paired++;
        } else {
            u32 ctl = (p.textured ? 2u : 4u) | (p.ctrl & 0x30);
            memset(m, 0, 32);
            put16(m + 0x0C, ctl);
            put16(m, 12);
            put16(m + 4, p.pmod); put16(m + 6, p.colour);
            put16(m + 8, p.srcsize >> 16); put16(m + 10, p.srcsize & 0xFFFF);
            put16(m + 0x1C, p.gouraud);
            out.unpaired++;
        }
        put16(m + 0x1E, (u32)out.polys.size());
        for (int c = 0; c < 4; c++) {
            const Vert &v = p.v[c ^ lead];
            fp.x[c] = v.x; fp.y[c] = v.y; fp.invw[c] = v.invw;
        }
        fp.seam = p.seam;
        out.polys.push_back(fp);
        out.src_poly.push_back((u32)it.poly);
        out.src_rec.push_back(used_rec);
    }
    if (f.st.mid && fr.split >= n) { put(f.st.mid_cmd[0]); put(f.st.mid_cmd[1]); }
    b[32 * k] = 0x80;                                       // the end command
    k++;
    out.slots = k;
    out.bytes.resize((size_t)k * 32);
    out.cls.resize(k);
}

// ---- the platform's hook ----

namespace {
bool g_on = false;
std::mutex g_mu;
std::deque<std::pair<u32, std::shared_ptr<const Frame>>> g_kept;
}  // namespace

void enhanced_set(bool on) { g_on = on; }
bool enhanced_on() { return g_on; }

void frame_close(const scene::SceneFrame &f, const Reader &r)
{
    if (e2_on()) e2_frame(f, r);
    if (!g_on) return;
    auto fr = std::make_shared<Frame>();
    front_build(f, r, *fr);
    std::lock_guard<std::mutex> lk(g_mu);
    g_kept.emplace_back(f.serial, std::move(fr));
    while (g_kept.size() > 6) g_kept.pop_front();
}

std::shared_ptr<const Frame> enhanced_take(u32 serial)
{
    std::lock_guard<std::mutex> lk(g_mu);
    for (auto &kv : g_kept) if (kv.first == serial) return kv.second;
    return nullptr;
}

}  // namespace enh
