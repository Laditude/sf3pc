// interp_poses_test.cpp (24 Dec 2026): a SYNTHETIC unit test of enh::Interpolator's object poses (set_pair, then build at t = 0.5).
// The scene lists are made by hand, not taken from a game state. Build and run: tests/interp_unit/run.py.
//
// The owner's R9 report: "some slight flicking of defender models during combat scenes" (16:9, 60 fps); docs/SGL_PATH.md 9.33.
// The combat models' matrices stand up to 0.12 off square (the game's fixed-point hierarchy); such a pose was not taken as a rotation times
// a scale, and the in-between mixed A's and B's matrices element by element, which shrinks a part by cos(angle / 2).
// Case 1: six objects stand still, a seventh with a matrix 0.08 off square turns 80 degrees: the in-between must keep its size and turn
//         it about 40 degrees.
// Case 2: the same part turns 170 degrees: the in-between must not collapse it.
// Case 3: at a hit the game cuts the defender's animation and all its parts change pose (S1 refresh 26592: 22 of 26 parts turned more
//         than 60 degrees). Two X014 models (runs of parts of one model, Entry::x014_model, another function's entry between them) and
//         still scenery: in the first model one part turns 120 degrees and five 30; in the second each part turns 20. The first model
//         must stand in A's pose in the in-between (all its parts), the second must be turned half way.
// Cases 1 to 3 fail with R9's interp.cpp.
// Case 4: the same six parts as the first model of case 3, but objects of the battle map (no X014 model): they are drawn part by part,
//         as in R9 (the parts that turn 30 degrees turned half way).
#include "interp.h"
#include <cmath>
#include <cstdio>
#include <cstring>
#include <vector>
using enh::u8; using enh::u16; using enh::u32; using enh::u64; using enh::s32;

namespace enh {
void front_build(const scene::SceneFrame &, const Reader &, Frame &) {}
void build_list(const scene::SceneFrame &, const Frame &, List &, const std::vector<s32> *, const std::vector<const Poly *> *) {}
}

static std::shared_ptr<scene::SceneFrame> frame(u32 serial)
{
    auto f = std::make_shared<scene::SceneFrame>();
    f->serial = serial; f->st.focal = 0x00C00000; f->st.window[0] = 320; f->st.window[1] = 224;
    return f;
}
static int fails = 0;
static void check(const char *what, bool ok) { printf("%s  %s\n", ok ? "PASS" : "FAIL", what); if (!ok) fails++; }
static u32 rd32_none(u32, void *) { return 0; }

static const double PI_ = 3.14159265358979323846;
// an object (type 20) with the 3x3 R and the place t, its own object data (the identity: `points`), a small box
static scene::Mesh g_box;
static void object(scene::SceneFrame &f, u32 points, const double *R, const double *t, u32 submitter = 0x06098AA8, u32 model = 0)
{
    if (g_box.points.empty()) {
        for (int k = 0; k < 8; k++) g_box.points.push_back({(k & 1 ? 8 : -8) << 16, (k & 2 ? 8 : -8) << 16, (k & 4 ? 8 : -8) << 16});
        scene::Poly q{};
        q.n[2] = -0x10000; q.v[0] = 0; q.v[1] = 1; q.v[2] = 3; q.v[3] = 2;
        g_box.polys.push_back(q);
        g_box.mats.push_back(scene::Material{});
        g_box.key = 0x1234;
    }
    scene::Entry e;
    e.seq = (u32)f.entries.size(); e.kind = scene::OBJECT; e.type = 20; e.submitter = submitter; e.x014_model = model;
    e.mesh.points = points; e.mesh.polys = points + 0x100; e.mesh.attrs = points + 0x200; e.mesh.npoints = 8; e.mesh.npolys = 1;
    e.mesh.key = g_box.key; e.mesh.mesh = &g_box;
    for (int i = 0; i < 3; i++) {
        for (int j = 0; j < 3; j++) e.modelview[4 * i + j] = (s32)std::lround(R[3 * i + j] * 65536.0);
        e.modelview[4 * i + 3] = (s32)std::lround(t[i] * 65536.0);
    }
    e.focal = f.st.focal;
    f.entries.push_back(e);
}
// the turn about the view axis by `deg` times the skew K (columns `skew` off square)
static void turned(double deg, double *M, double skew = 0.08)
{
    const double c = std::cos(deg * PI_ / 180), sn = std::sin(deg * PI_ / 180);
    const double Rz[9] = {c, -sn, 0, sn, c, 0, 0, 0, 1}, K[9] = {1, skew, 0, 0, 1, 0, 0, 0, 1};
    for (int i = 0; i < 3; i++) for (int j = 0; j < 3; j++) { M[3 * i + j] = 0; for (int k = 0; k < 3; k++) M[3 * i + j] += Rz[3 * i + k] * K[3 * k + j]; }
}
static void scenery(scene::SceneFrame &A, scene::SceneFrame &B)
{
    const double I[9] = {1, 0, 0, 0, 1, 0, 0, 0, 1};
    for (int k = 0; k < 6; k++) {
        const double t[3] = {(k % 3 - 1) * 60.0, (k / 3 ? 30.0 : -30.0), 220.0 + 10 * k};
        object(A, 0x060A0000 + 0x1000 * k, I, t, 0x0603B4C8);
        object(B, 0x060A0000 + 0x1000 * k, I, t, 0x0603B4C8);
    }
}
// the direction of an in-between entry's first column (degrees) and its two first columns' lengths over the given matrix's (the smaller)
static void measure(const s32 *mv, const double *M, double &dir, double &keep)
{
    keep = 1e9;
    for (int j = 0; j < 2; j++) {
        double la = std::hypot(M[j], std::hypot(M[3 + j], M[6 + j]));
        double lu = std::hypot(mv[j] / 65536.0, std::hypot(mv[4 + j] / 65536.0, mv[8 + j] / 65536.0));
        keep = std::min(keep, lu / la);
    }
    dir = std::atan2(mv[4] / 65536.0, mv[0] / 65536.0) * 180 / PI_;
}
// still scenery and the mover turning `deg`: the in-between's mover
static const enh::InterpPair &run_turn(enh::Interpolator &ip, double deg, double &keep, double &dir)
{
    auto A = frame(1), B = frame(2);
    scenery(*A, *B);
    double MA[9], MB[9];
    const double tm[3] = {0, 0, 150};
    turned(0, MA); turned(deg, MB);
    object(*A, 0x060B0000, MA, tm);
    object(*B, 0x060B0000, MB, tm);
    const enh::InterpPair &p = ip.set_pair(A, B, nullptr, nullptr);
    enh::Reader rd{rd32_none, nullptr};
    static enh::Frame fr; static enh::List L;
    const scene::SceneFrame &m = ip.build(0.5f, rd, fr, L);
    measure(m.entries[6].modelview, MA, dir, keep);
    return p;
}

int main()
{
    // ---- case 1: a part whose matrix is 0.08 off square turns 80 degrees: the in-between keeps its size and turns it half way ----
    {
        enh::Interpolator ip;
        double keep, dir;
        const enh::InterpPair &p = run_turn(ip, 80, keep, dir);
        printf("case 1: objects %u matched %u statics %u fallback %u jumped %u; the part's size %.3f of A's, turned %.1f degrees\n",
               p.objects, p.matched, p.statics, p.fallback, p.jumped, keep, dir);
        check("case 1: the part keeps its size in the in-between (0.97 of A's or more)", keep >= 0.97);
        check("case 1: the part is turned half way (40 degrees, within 3)", std::fabs(dir - 40) <= 3);
    }
    // ---- case 2: the same part snaps round 170 degrees: the in-between does not collapse it ----
    {
        enh::Interpolator ip;
        double keep, dir;
        const enh::InterpPair &p = run_turn(ip, 170, keep, dir);
        printf("case 2: objects %u matched %u fallback %u jumped %u; the part's size %.3f of A's, turned %.1f degrees\n",
               p.objects, p.matched, p.fallback, p.jumped, keep, dir);
        check("case 2: the part keeps its size in the in-between (0.97 of A's or more)", keep >= 0.97);
    }
    // ---- case 3: two models; the first one's pose is cut (a part turns 120 degrees, five 30), the second turns 20 degrees ----
    {
        auto A = frame(1), B = frame(2);
        scenery(*A, *B);
        const double I[9] = {1, 0, 0, 0, 1, 0, 0, 0, 1};
        std::vector<std::vector<double>> MA1, MA2;
        for (int k = 0; k < 6; k++) {                   // the first model (entries 6..11)
            double Ma[9], Mb[9];
            const double t[3] = {-40.0 + 8 * k, 10.0 - 4 * k, 160.0};
            turned(10 * k, Ma, 0.05); turned(10 * k + (k == 2 ? 120 : 30), Mb, 0.05);
            object(*A, 0x060B0000 + 0x400 * k, Ma, t, 0x06098AA8, 0x060B4800);
            object(*B, 0x060B0000 + 0x400 * k, Mb, t, 0x06098AA8, 0x060B4800);
            MA1.emplace_back(Ma, Ma + 9);
        }
        const double ts[3] = {0, 40, 170};               // another function's entry between the models (12)
        object(*A, 0x060C0000, I, ts, 0x06093A60);
        object(*B, 0x060C0000, I, ts, 0x06093A60);
        for (int k = 0; k < 6; k++) {                   // the second model (entries 13..18)
            double Ma[9], Mb[9];
            const double t[3] = {30.0 + 8 * k, -10.0 + 4 * k, 165.0};
            turned(-15 * k, Ma, 0.05); turned(-15 * k + 20, Mb, 0.05);
            object(*A, 0x060D0000 + 0x400 * k, Ma, t, 0x06098AA8, 0x060B49C0);
            object(*B, 0x060D0000 + 0x400 * k, Mb, t, 0x06098AA8, 0x060B49C0);
            MA2.emplace_back(Ma, Ma + 9);
        }
        enh::Interpolator ip;
        const enh::InterpPair &p = ip.set_pair(A, B, nullptr, nullptr);
        enh::Reader rd{rd32_none, nullptr};
        static enh::Frame fr; static enh::List L;
        const scene::SceneFrame &m = ip.build(0.5f, rd, fr, L);
        double worst_a = 0, worst_turn = 0;
        for (int k = 0; k < 6; k++) {                   // the first model: A's matrices
            const s32 *mv = m.entries[6 + k].modelview;
            for (int i = 0; i < 3; i++) for (int j = 0; j < 3; j++) worst_a = std::max(worst_a, std::fabs(mv[4 * i + j] / 65536.0 - MA1[k][3 * i + j]));
        }
        for (int k = 0; k < 6; k++) {                   // the second model: turned 10 degrees from A's
            double dir, keep, dir_a = -15.0 * k;
            measure(m.entries[13 + k].modelview, MA2[k].data(), dir, keep);
            double d = std::fmod(dir - dir_a - 10 + 540, 360) - 180;
            worst_turn = std::max(worst_turn, std::fabs(d));
        }
        printf("case 3: objects %u matched %u statics %u jumped %u models held %u parts %u; the first model %.4f off A's matrices, the second "
               "%.1f degrees off half way\n", p.objects, p.matched, p.statics, p.jumped, p.models_held, p.parts_held, worst_a, worst_turn);
        check("case 3: the model whose pose is cut stands in A's pose (every part)", worst_a <= 0.002);
        check("case 3: the other model is turned half way (10 degrees, within 2)", worst_turn <= 2);
    }
    // ---- case 4: the first model's six parts as battle-map objects (no X014 model): part by part ----
    {
        auto A = frame(1), B = frame(2);
        scenery(*A, *B);
        std::vector<std::vector<double>> MA1;
        for (int k = 0; k < 6; k++) {                   // entries 6..11, of x006_model_draw
            double Ma[9], Mb[9];
            const double t[3] = {-40.0 + 8 * k, 10.0 - 4 * k, 160.0};
            turned(10 * k, Ma, 0.05); turned(10 * k + (k == 2 ? 120 : 30), Mb, 0.05);
            object(*A, 0x060B0000 + 0x400 * k, Ma, t, 0x06044984);
            object(*B, 0x060B0000 + 0x400 * k, Mb, t, 0x06044984);
            MA1.emplace_back(Ma, Ma + 9);
        }
        enh::Interpolator ip;
        const enh::InterpPair &p = ip.set_pair(A, B, nullptr, nullptr);
        enh::Reader rd{rd32_none, nullptr};
        static enh::Frame fr; static enh::List L;
        const scene::SceneFrame &m = ip.build(0.5f, rd, fr, L);
        double worst_turn = 0;
        for (int k = 0; k < 6; k++) {
            if (k == 2) continue;
            double dir, keep;
            measure(m.entries[6 + k].modelview, MA1[k].data(), dir, keep);
            worst_turn = std::max(worst_turn, std::fabs(std::fmod(dir - 10.0 * k - 15 + 540, 360) - 180));     // (A's turn 10 k, then 15)
        }
        printf("case 4: objects %u matched %u models held %u; the parts that turn 30 degrees at most %.1f degrees off half way\n",
               p.objects, p.matched, p.models_held, worst_turn);
        check("case 4: battle-map objects are drawn part by part (no model held, 15 degrees within 2)", p.models_held == 0 && worst_turn <= 2);
    }
    printf("%d failed\n", fails);
    return fails ? 1 : 0;
}
