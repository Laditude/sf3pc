// interp_sprites_test.cpp (24 Dec 2026): a SYNTHETIC unit test of enh::Interpolator's sprite pairing (set_pair, then build at
// t = 0.5). The scene lists are made by hand, not taken from a game state; their numbers are like the R9 runs' lists named below.
// Build and run: tests/interp_unit/run.py.
//
// The owner's R9 report: "sprites flickering when holding down the camera rotation, once every 360 degrees or so" (16:9, 60 fps), and
// a window that tore in S2 combat. The sprites are paired group by group (a group: one submitter's entries of one kind and command) by a
// monotone alignment that keeps the lists' order; an A sprite with no partner follows its group's common move (the median of its pairs).
// docs/SGL_PATH.md 9.32 has the four causes; each case here fails with R9's interp.cpp:
// 1. A unit's body changes groups (lists 3550 and 3551: the mage, submitter 0603CCCC in A and 06039F7C in B); the far sprites move 15
//    to 30 dots, the mage 1 dot. Case 2: identical sprites change places in a group. Case 3: a window's piece with no look-alike in B
//    follows the common move, as before. Case 4: a look-alike in another group past the limit (64 dots) is not taken.
// 5. Mirrored units (list 3554, the half turn): the same texture and size with the other flip bits (CMDCTRL 0012 -> 0002), each
//    standing still while the far sprites move about 28 dots: drawn between their places, with A's flip.
// 6. Two units whose upper halves changed order in the list: the alignment paired them crosswise (list 3554: depth keys 03C8 -> 0421
//    and 0419 -> 03CC); each half must be drawn between its own places.
// 7. A unit's upper half with no partner in B, while the far sprites move about 28 dots: it moves like its lower half.
// 8. A window slides 60 dots (S2 combat, list 7839, "Blaze L1"): its edge pieces and letters have look-alikes nearer than 60 dots; all
//    its pieces must be drawn with one move, half the slide.
// 9. A window slides 10 dots: it moves half way, as before.
// 10. Four arrows at one place spread out (list 692 of the R9 rotation run, a marker): no slide takes them onto B, so they keep the
//    alignment's pairs and each is drawn half way to its own place in B, as before.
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

static void put16(scene::Rec &r, int w, int v) { r.w[2 * w] = (u8)(v >> 8); r.w[2 * w + 1] = (u8)v; }
static int get16(const scene::Rec &r, int w) { return (int16_t)(r.w[2 * w] << 8 | r.w[2 * w + 1]); }
// a distorted sprite (CMDCTRL 2, or `ctrl`), 16 x 24 dots, its centre at (x, y), the depth key `key` (0: a window's piece), one entry of
// its own (the group: submitter, kind, command)
static void sprite(scene::SceneFrame &f, u16 srca, int x, int y, u32 submitter = 0x0603CCCC, u16 ctrl = 0x0002, u16 key = 0x0200)
{
    scene::Rec r{};
    put16(r, 0, ctrl);
    put16(r, 2, 0x0428);
    put16(r, 3, 0x0000); put16(r, 4, srca);
    put16(r, 5, 2 << 8 | 24);
    const int c[8] = {x - 8, y - 12, x + 7, y - 12, x + 7, y + 11, x - 8, y + 11};
    for (int k = 0; k < 8; k++) put16(r, 6 + k, c[k]);
    put16(r, 15, key);
    scene::Entry e;
    e.seq = (u32)f.entries.size(); e.kind = scene::PRIM2D; e.type = 40; e.submitter = submitter;
    e.rec_first = (u32)f.recs.size(); e.rec_count = 1;
    f.recs.push_back(r);
    f.entries.push_back(e);
}
static std::shared_ptr<scene::SceneFrame> frame(u32 serial)
{
    auto f = std::make_shared<scene::SceneFrame>();
    f->serial = serial; f->st.focal = 0x00C00000; f->st.window[0] = 320; f->st.window[1] = 224;
    return f;
}
// the centre of record i of the in-between list
static void centre(const scene::SceneFrame &m, u32 i, double &x, double &y)
{
    x = (get16(m.recs[i], 6) + get16(m.recs[i], 8) + get16(m.recs[i], 10) + get16(m.recs[i], 12)) / 4.0 + 0.5;
    y = (get16(m.recs[i], 7) + get16(m.recs[i], 9) + get16(m.recs[i], 11) + get16(m.recs[i], 13)) / 4.0 + 0.5;
}
static int fails = 0;
static void check(const char *what, bool ok) { printf("%s  %s\n", ok ? "PASS" : "FAIL", what); if (!ok) fails++; }
static u32 rd32_none(u32, void *) { return 0; }

struct S {
    u16 srca; int ax, ay, bx, by;
    u32 sub_a = 0x0603CCCC, sub_b = 0x0603CCCC;
    u16 ctrl_a = 0x0002, ctrl_b = 0x0002, key_a = 0x0200, key_b = 0x0200;
};
// A's list in the order given, B's in the order `order_b` (indices into s; a sprite left out has no partner); the in-between centre of
// each sprite (A's order) and its CMDCTRL
static const enh::InterpPair &run(enh::Interpolator &ip, const std::vector<S> &s, const std::vector<int> &order_b, std::vector<double> &mx,
                                  std::vector<double> &my, std::vector<int> *ctrl = nullptr)
{
    auto A = frame(1), B = frame(2);
    for (const S &x : s) sprite(*A, x.srca, x.ax, x.ay, x.sub_a, x.ctrl_a, x.key_a);
    for (int i : order_b) sprite(*B, s[i].srca, s[i].bx, s[i].by, s[i].sub_b, s[i].ctrl_b, s[i].key_b);
    const enh::InterpPair &p = ip.set_pair(A, B, nullptr, nullptr);
    enh::Reader rd{rd32_none, nullptr};
    static enh::Frame fr; static enh::List L;
    const scene::SceneFrame &m = ip.build(0.5f, rd, fr, L);
    mx.assign(s.size(), 0); my.assign(s.size(), 0);
    if (ctrl) ctrl->assign(s.size(), 0);
    for (size_t i = 0; i < s.size(); i++) {
        centre(m, (u32)i, mx[i], my[i]);
        if (ctrl) (*ctrl)[i] = get16(m.recs[i], 0) & 0xFFFF;
    }
    return p;
}
static std::vector<int> all(size_t n) { std::vector<int> v; for (size_t i = 0; i < n; i++) v.push_back((int)i); return v; }
static double off_middle(const S &x, double mx, double my) { return std::hypot(mx - (x.ax + x.bx) / 2.0, my - (x.ay + x.by) / 2.0); }
// the HUD: n pieces of another submitter that stand still, apart from each other (in the game about 50; they make the common move 0)
static void hud(std::vector<S> &s, int n, int y0 = -100)
{
    for (int k = 0; k < n; k++) {
        S x{(u16)(0x1000 + 4 * k), -200 + 24 * (k % 16), y0 + 30 * (k / 16), -200 + 24 * (k % 16), y0 + 30 * (k / 16), 0x06037924, 0x06037924};
        x.key_a = x.key_b = 0;
        s.push_back(x);
    }
}

int main()
{
    // ---- case 1: lists 3550 and 3551 (the bodies): the mage's body changes groups (submitter 0603CCCC in A, 06039F7C in B) ----
    {
        std::vector<S> s = {
            {0xA1A0, -31, 2, -32, 0},       // a unit (1 dot)
            {0xA340, -63, 5, -64, 2},       // a unit
            {0xA6C0, -94, 15, -95, 10, 0x0603CCCC, 0x06039F7C},     // the mage: another submitter in B
            {0xB040, -9, -126, 16, -126},   // far sprites: 25, 30, 15, 29 dots
            {0xB800, -120, -135, -90, -137},
            {0xC020, 78, -75, 93, -72},
            {0xAD20, -102, -132, -73, -134},
        };
        hud(s, 9);
        std::vector<int> ob = {0, 1, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 2};
        enh::Interpolator ip;
        std::vector<double> mx, my;
        const enh::InterpPair &p = run(ip, s, ob, mx, my);
        const double off = off_middle(s[2], mx[2], my[2]);
        printf("case 1: sprites %u matched %u; the mage in between at (%.1f, %.1f), %.1f dots from the middle of A and B\n",
               p.sprites, p.sprites_matched, mx[2], my[2], off);
        check("case 1: all 16 sprites paired", p.sprites_matched == 16);
        check("case 1: the mage drawn within 1.5 dots of the middle of its two places", off <= 1.5);
        double worst = 0;
        for (size_t i = 0; i < s.size(); i++) worst = std::max(worst, off_middle(s[i], mx[i], my[i]));
        check("case 1: every sprite within 1.5 dots of the middle of its two places", worst <= 1.5);
    }
    // ---- case 2: two sprites of one texture change places in the list (identical trees, both moving 20 dots right) ----
    {
        const std::vector<S> s = {
            {0x3000, 0, 0, 2, 0},
            {0x5000, -60, 40, -40, 40},
            {0x5000, 60, -40, 80, -40},
            {0x3100, 100, 100, 102, 100},
        };
        enh::Interpolator ip;
        std::vector<double> mx, my;
        const enh::InterpPair &p = run(ip, s, {0, 2, 1, 3}, mx, my);
        double worst = 0;
        for (size_t i = 0; i < s.size(); i++) worst = std::max(worst, off_middle(s[i], mx[i], my[i]));
        printf("case 2: sprites %u matched %u; the farthest from the middle of its places %.1f dots\n", p.sprites, p.sprites_matched, worst);
        check("case 2: identical sprites that changed places each paired with itself", p.sprites_matched == 4 && worst <= 1.5);
    }
    // ---- case 3: a window's pieces scroll up 10 dots; one piece leaves (no look-alike in B): it follows the common move, as before ----
    {
        auto A = frame(1), B = frame(2);
        for (int k = 0; k < 4; k++) sprite(*A, (u16)(0x6000 + 0x40 * k), 0, 20 * k, 0x0603CCCC, 0x0002, 0);
        for (int k = 1; k < 4; k++) sprite(*B, (u16)(0x6000 + 0x40 * k), 0, 20 * k - 10, 0x0603CCCC, 0x0002, 0);
        enh::Interpolator ip;
        const enh::InterpPair &p = ip.set_pair(A, B, nullptr, nullptr);
        enh::Reader rd{rd32_none, nullptr};
        static enh::Frame fr; static enh::List L;
        const scene::SceneFrame &m = ip.build(0.5f, rd, fr, L);
        double x, y;
        centre(m, 0, x, y);
        printf("case 3: sprites %u matched %u; the leaving piece in between at (%.1f, %.1f)\n", p.sprites, p.sprites_matched, x, y);
        check("case 3: the leaving piece follows the common move (5 dots up at t 0.5)", p.sprites_matched == 3 && std::fabs(y - (-5)) <= 1.0 && std::fabs(x) <= 1.0);
    }
    // ---- case 4: as case 1, but the look-alike in the other group stands 100 dots away (another object): not taken ----
    {
        std::vector<S> s = {
            {0xA1A0, -31, 2, -32, 0},
            {0xA340, -63, 5, -64, 2},
            {0xA6C0, -94, 15, 6, 10, 0x0603CCCC, 0x06039F7C},
            {0xB040, -9, -126, 16, -126},
            {0xB800, -120, -135, -90, -137},
            {0xC020, 78, -75, 93, -72},
            {0xAD20, -102, -132, -73, -134},
        };
        hud(s, 9);
        enh::Interpolator ip;
        std::vector<double> mx, my;
        const enh::InterpPair &p = run(ip, s, {0, 1, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 2}, mx, my);
        printf("case 4: sprites %u matched %u\n", p.sprites, p.sprites_matched);
        check("case 4: a look-alike past the limit is not paired", p.sprites_matched == 15);
    }
    // ---- case 5: list 3554 (the half turn): three units face the other way (CMDCTRL 0012 -> 0002) and stand still; far sprites ----
    {
        std::vector<S> s = {
            {0xA1A0, 127, 119, 127, 118},
            {0xA340, 96, 112, 96, 111},
            {0xA6C0, 64, 104, 64, 104},
            {0xB040, -9, -126, 18, -126},   // far sprites of the units' group: 27, 30, 28, 29 dots
            {0xB800, -120, -135, -90, -137},
            {0xC020, 70, -75, 98, -72},
            {0xAD20, -102, -132, -73, -134},
        };
        for (int k = 0; k < 3; k++) { s[k].ctrl_a = 0x0012; s[k].ctrl_b = 0x0002; }
        hud(s, 9);
        enh::Interpolator ip;
        std::vector<double> mx, my;
        std::vector<int> ctrl;
        const enh::InterpPair &p = run(ip, s, all(s.size()), mx, my, &ctrl);
        double worst = 0;
        bool flip_a = true;
        for (int k = 0; k < 3; k++) { worst = std::max(worst, off_middle(s[k], mx[k], my[k])); flip_a &= ctrl[k] == 0x0012; }
        printf("case 5: sprites %u matched %u mirrored %u; the mirrored units at x %.1f %.1f %.1f (A %d %d %d), the farthest %.1f dots from the middle\n",
               p.sprites, p.sprites_matched, p.sprites_mirrored, mx[0], mx[1], mx[2], s[0].ax, s[1].ax, s[2].ax, worst);
        check("case 5: the mirrored units drawn within 1.5 dots of the middle of their places", worst <= 1.5);
        check("case 5: they keep A's flip bits in the in-between (CMDCTRL 0012)", flip_a);
    }
    // ---- case 6: list 3554: two units' upper halves changed order in the list (A: u1 low, u2 high, u2 low, u1 high; B: u1 low, u1
    // high, u2 low, u2 high); the depth keys: u1 03C8 -> 03CC, u2 0419 -> 0421; four far sprites move 27 to 29 dots ----
    {
        std::vector<S> s = {
            {0x9100, -44, -117, -17, -118},  // 0: u1 low
            {0x9000, -60, -139, -31, -140},  // 1: u2 high
            {0x9100, -61, -129, -31, -130},  // 2: u2 low
            {0x9000, -44, -127, -17, -128},  // 3: u1 high
            {0xB040, 40, 20, 68, 19},        // far sprites
            {0xB800, 90, 60, 118, 59},
            {0xC020, -150, 40, -121, 39},
            {0xAD20, 120, -40, 147, -41},
        };
        const u16 ka[8] = {0x03C8, 0x0419, 0x0419, 0x03C8, 0x0300, 0x0280, 0x0260, 0x0340};
        const u16 kb[8] = {0x03CC, 0x0421, 0x0421, 0x03CC, 0x0304, 0x0286, 0x0264, 0x0346};
        for (int k = 0; k < 8; k++) { s[k].key_a = ka[k]; s[k].key_b = kb[k]; }
        enh::Interpolator ip;
        std::vector<double> mx, my;
        const enh::InterpPair &p = run(ip, s, {0, 3, 2, 1, 4, 5, 6, 7}, mx, my);
        double worst = 0;
        for (int k = 0; k < 4; k++) worst = std::max(worst, off_middle(s[k], mx[k], my[k]));
        printf("case 6: sprites %u matched %u depth refused %u regrouped %u; the units' halves at most %.1f dots from the middle of their places\n",
               p.sprites, p.sprites_matched, p.sprites_depth_refused, p.sprites_regrouped, worst);
        check("case 6: each unit's halves drawn within 1.5 dots of the middle of their own places", worst <= 1.5);
    }
    // ---- case 7: a unit's upper half has no partner in B; the unit moves (1, -1), far sprites of its group about 28 dots ----
    {
        std::vector<S> s = {
            {0x9100, -40, 20, -39, 19},      // 0: the unit's lower half
            {0x9000, -40, 10, 0, 0},         // 1: its upper half: not in B
            {0xB040, -9, -126, 18, -126},
            {0xB800, -120, -135, -90, -137},
            {0xC020, 70, -75, 98, -72},
            {0xAD20, -102, -132, -73, -134},
        };
        s[0].key_a = s[1].key_a = 0x0300; s[0].key_b = 0x0302;
        hud(s, 9);
        std::vector<int> ob = all(s.size());
        ob.erase(ob.begin() + 1);
        enh::Interpolator ip;
        std::vector<double> mx, my;
        const enh::InterpPair &p = run(ip, s, ob, mx, my);
        const double off = std::hypot(mx[1] - (-40 + 0.5), my[1] - (10 - 0.5));
        printf("case 7: sprites %u matched %u; the upper half in between at (%.1f, %.1f), %.1f dots from A's place plus half the lower half's move\n",
               p.sprites, p.sprites_matched, mx[1], my[1], off);
        check("case 7: the unit's half with no partner moves like its other half (within 1.5 dots)", off <= 1.5);
    }
    // ---- case 8: list 7839: the "Blaze L1" window slides 60 dots right; its edge pieces and letters have look-alikes nearer than that ----
    {
        std::vector<S> s;
        hud(s, 30);
        const size_t w0 = s.size();
        auto piece = [&](u16 srca, int x, int y) { S p{srca, x, y, x + 60, y, 0x06037924, 0x06037924}; p.key_a = p.key_b = 0; s.push_back(p); };
        piece(0xC000, -180, 27);                                         // the frame: a corner, the top edge, a corner
        for (int k = 0; k < 9; k++) piece(0xE000, -172 + 8 * k, 27);
        piece(0xC040, -100, 27);
        for (int k = 0; k < 5; k++) piece((u16)(0xF000 + 0x40 * k), -165 + 10 * k, 39);    // the letters
        piece(0xC080, -180, 51);
        for (int k = 0; k < 9; k++) piece(0xE100, -172 + 8 * k, 51);
        piece(0xC0C0, -100, 51);
        enh::Interpolator ip;
        std::vector<double> mx, my;
        const enh::InterpPair &p = run(ip, s, all(s.size()), mx, my);
        double lo = 1e9, hi = -1e9, ylo = 1e9, yhi = -1e9;
        for (size_t i = w0; i < s.size(); i++) {
            lo = std::min(lo, mx[i] - s[i].ax); hi = std::max(hi, mx[i] - s[i].ax);
            ylo = std::min(ylo, my[i] - s[i].ay); yhi = std::max(yhi, my[i] - s[i].ay);
        }
        printf("case 8: sprites %u matched %u windows slid %u held %u; the window's pieces moved %.1f to %.1f dots across, %.1f to %.1f down\n",
               p.sprites, p.sprites_matched, p.sprite_windows_slid, p.sprite_windows_held, lo, hi, ylo, yhi);
        check("case 8: all the window's pieces drawn with one move (within 1 dot)", hi - lo <= 1.0 && yhi - ylo <= 1.0);
        check("case 8: the move is half the slide (30 dots, within 1)", std::fabs(lo - 30) <= 1.0 && std::fabs(ylo) <= 1.0);
    }
    // ---- case 9: a window slides 10 dots right: its pieces pair with themselves and it moves half way ----
    {
        std::vector<S> s;
        hud(s, 30);
        const size_t w0 = s.size();
        auto piece = [&](u16 srca, int x, int y) { S p{srca, x, y, x + 10, y, 0x06037924, 0x06037924}; p.key_a = p.key_b = 0; s.push_back(p); };
        piece(0xC000, -180, 27);
        for (int k = 0; k < 4; k++) piece(0xE000, -168 + 12 * k, 27);
        piece(0xC040, -112, 27);
        piece(0xC080, -180, 51);
        piece(0xC0C0, -112, 51);
        enh::Interpolator ip;
        std::vector<double> mx, my;
        const enh::InterpPair &p = run(ip, s, all(s.size()), mx, my);
        double worst = 0;
        for (size_t i = w0; i < s.size(); i++) worst = std::max(worst, off_middle(s[i], mx[i], my[i]));
        printf("case 9: sprites %u matched %u windows held %u; the window's pieces at most %.1f dots from the middle of their places\n",
               p.sprites, p.sprites_matched, p.sprite_windows_held, worst);
        check("case 9: a window whose pieces agree moves half way", worst <= 1.5 && p.sprite_windows_held == 0);
    }
    // ---- case 10: four arrows at one place spread out (up 6, left 16, right 16, down 6) ----
    {
        std::vector<S> s;
        hud(s, 30);
        const size_t w0 = s.size();
        const int to[4][2] = {{-1, 75}, {-17, 81}, {15, 81}, {-1, 87}};
        for (int k = 0; k < 4; k++) { S p{0xD000, -1, 81, to[k][0], to[k][1], 0x06037924, 0x06037924}; p.key_a = p.key_b = 0; s.push_back(p); }
        enh::Interpolator ip;
        std::vector<double> mx, my;
        const enh::InterpPair &p = run(ip, s, all(s.size()), mx, my);
        // the in-between places, against the middles of A's place and each B place (whichever pairing the alignment chose)
        int hit = 0;
        for (int k = 0; k < 4; k++) {
            bool any = false;
            for (size_t i = w0; i < s.size(); i++) any |= std::hypot(mx[i] - (-1 + to[k][0]) / 2.0, my[i] - (81 + to[k][1]) / 2.0) <= 1.0;
            hit += any;
        }
        printf("case 10: sprites %u matched %u windows slid %u held %u; %d of the 4 half-way places drawn\n", p.sprites, p.sprites_matched,
               p.sprite_windows_slid, p.sprite_windows_held, hit);
        check("case 10: the spreading arrows each drawn half way to their places", hit == 4 && p.sprite_windows_held == 0 && p.sprite_windows_slid == 0);
    }
    printf("%d failed\n", fails);
    return fails ? 1 : 0;
}
