// CPU reference VDP2 (see vdp2_ref.h). Register offsets are from 0x25F80000.
#include "vdp2_ref.h"
#include <algorithm>
#include <cstdio>
#include <cstring>

namespace vdpref {

namespace {

enum { L_NBG0, L_NBG1, L_NBG2, L_NBG3, L_RBG0, L_SPR, L_BACK, L_COUNT };

struct Dot {
    u32 rgb = 0;          // 0x00BBGGRR
    u8 prio = 0;          // 0: nothing here
    bool cc = false;      // colour calculation allowed for this dot
    u8 ratio = 0;
    bool shadow = false;  // sprite: a shadow dot (draws nothing, darkens the layer below)
    bool direct = false;  // RGB data (not a colour RAM index): extended colour calculation needs it
};

static inline s32 sext(u32 v, int bits) { int sh = 32 - bits; return (s32)(v << sh) >> sh; }
static inline u32 rgb555(u32 c) { return (c & 31) << 3 | ((c >> 5) & 31) << 11 | ((c >> 10) & 31) << 19; }

// The VRAM banks (A0, A1, B0, B1: 128 KB each, bit k of the mask) that RAMCTL's rotation data bank select (RDBS) gives
// the rotation screen while RBG0 is on. The normal scroll screens get no access to them (the bank's cycle pattern
// register no longer applies): what they read there is 0, so a bitmap or cell dot there is dot 0 (shown as its
// palette's colour 0 when the screen's transparency is off) and a pattern name there is 0. Without the partition bit
// (VRAMD for A, VRBMD for B) a bank pair is one bank and its first field (RDBSA0 / RDBSB0) decides. Measured: S3's
// spell effects E20, E40 and E61 give bank B1, where the battle's NBG0 bitmap is, to RBG0 while they play; Beetle's
// frames show NBG0 as colour 0 everywhere (with E61's colour offset: a flat slate blue), exact with the rule, where the
// battle background showed without it. (Dots made transparent instead left E61's tint out.)
static u8 rbg_bank_lock(const VdpSnapshot &s)
{
    u16 ramctl = s.reg(0x0E), bgon = s.reg(0x20);
    if (!(bgon & 0x10)) return 0;
    int f[4] = {ramctl & 3, (ramctl >> 2) & 3, (ramctl >> 4) & 3, (ramctl >> 6) & 3};
    if (!(ramctl & 0x100)) f[1] = f[0];
    if (!(ramctl & 0x200)) f[3] = f[2];
    u8 m = 0;
    for (int k = 0; k < 4; k++) if (f[k]) m |= (u8)(1 << k);
    return m;
}

// Whether RBG0 can read its coefficient table per dot: only when RAMCTL's RDBS gives some VRAM bank to coefficient
// data (field value 1; a bank pair without its partition bit follows its first field). Without one the coefficient
// is read once per line, at KAst + dKAst * line, and dKAx is not applied. Measured: the S2 field (JP) keeps its
// per-line perspective coefficients in bank A1 given to pattern names (RDBS 0x0B); turning the camera there gives
// dKAx = -1/1024 for a few frames, and Beetle's frames show no step along the line (x13 and three frames from it
// with R held: 1,681-2,113 dots one texel off with the step, 0 without), while the battles and spell effects that
// give A1 to coefficients need the step (x19 and E62 at the same -1/1024: 135 and 270 dots off without it). Every
// state measured keeps its table in A1, so "no bank for coefficients" and "not the table's bank" cannot be told
// apart; the rule takes the first.
static bool coef_per_dot(const VdpSnapshot &s)
{
    u16 ramctl = s.reg(0x0E);
    int f[4] = {ramctl & 3, (ramctl >> 2) & 3, (ramctl >> 4) & 3, (ramctl >> 6) & 3};
    if (!(ramctl & 0x100)) f[1] = f[0];
    if (!(ramctl & 0x200)) f[3] = f[2];
    for (int k = 0; k < 4; k++) if (f[k] == 1) return true;
    return false;
}

struct Ctx {
    const VdpSnapshot &s;
    const u8 *vram, *cram;
    int cram_mode;
    u8 nbg_lock = 0;                // banks the normal scroll screens cannot read (rbg_bank_lock)
    explicit Ctx(const VdpSnapshot &snap) : s(snap), vram(snap.vdp2_vram.data()), cram(snap.cram.data())
    {
        cram_mode = (s.reg(0x0E) >> 12) & 3;
    }
    bool locked(u32 a) const { return nbg_lock >> ((a >> 17) & 3) & 1; }
    u16 r(u32 off) const { return s.reg(off); }
    u8 v8(u32 a) const { return vram[a & 0x7FFFF]; }
    u16 v16(u32 a) const { return be16(vram + (a & 0x7FFFE)); }
    u32 v32(u32 a) const { return (u32)v16(a) << 16 | v16(a + 2); }
    u32 colour(u32 idx, bool *msb = nullptr) const
    {
        if (cram_mode == 2) {
            u32 w = be32(cram + (idx & 0x3FF) * 4);
            if (msb) *msb = w >> 31;
            return w & 0xFFFFFF;          // 8:8:8 stored as B, G, R from the high byte down: 0x00BBGGRR
        }
        u16 w = be16(cram + (idx & (cram_mode == 0 ? 0x3FF : 0x7FF)) * 2);
        if (msb) *msb = w >> 15;
        return rgb555(w);
    }
    // the special function code test (SFSEL picks code A or B; each code bit covers two values of the dot's low 4 bits)
    bool special_code(int layer, u32 dot) const
    {
        u16 sel = r(0x24), code = r(0x26);
        u8 c = (sel >> layer & 1) ? (u8)(code >> 8) : (u8)code;
        return c >> ((dot & 15) >> 1) & 1;
    }
};

// one normal scroll screen's settings
struct Scroll {
    int id = 0;
    bool on = false;
    int chcn = 0;
    bool bitmap = false;
    int bmsz = 0;
    bool ch2 = false, pnd1 = false, cnsm = false;
    int splt = 0, scn = 0;
    bool spr_sup = false, scc_sup = false;
    int plsz = 0;
    u32 mp[16] = {};
    int mpof = 0;
    int caos = 0;
    bool tpon = false;
    int prio = 0, sfprm = 0, sfccm = 0;
    bool ccen = false;
    int ratio = 0;
    int bm_pal = 0;
    bool bm_pr = false, bm_cc = false;
    int planes_w = 2, planes_h = 2;     // the map in planes: 2 x 2 for NBG, 4 x 4 for RBG
};

static u32 plane_addr(const Scroll &l, u32 mp)
{
    u32 v = (u32)l.mpof << 6 | (mp & 0x3F);
    u32 bits, unit;
    if (l.pnd1) { bits = l.ch2 ? 0x1FF : 0x7F; unit = l.ch2 ? 0x800 : 0x2000; }
    else { bits = l.ch2 ? 0xFF : 0x3F; unit = l.ch2 ? 0x1000 : 0x4000; }
    v &= bits;
    if (l.plsz == 1) v &= ~1u;
    else if (l.plsz == 3) v &= ~3u;
    return (v * unit) & 0x7FFFF;
}

static void dot_bits(int chcn, int &bpp) { static const int b[] = {4, 8, 16, 16, 32, 8, 8, 8}; bpp = b[chcn & 7]; }

// the dot of a scroll screen at plane coordinates (x, y), already wrapped; false: transparent
static bool scroll_dot(const Ctx &c, const Scroll &l, u32 x, u32 y, Dot &d)
{
    // the normal scroll screens read 0 from the banks the rotation screen has (rbg_bank_lock)
    bool nbg = l.id < 4;
    auto RD8 = [&](u32 a) -> u32 { return nbg && c.locked(a & 0x7FFFF) ? 0u : c.v8(a); };
    auto RD16 = [&](u32 a) -> u32 { return nbg && c.locked(a & 0x7FFFF) ? 0u : c.v16(a); };
    int bpp;
    dot_bits(l.chcn, bpp);
    u32 pal = 0, dot = 0;
    bool spr = false, scc = false;
    u32 cell_addr;
    int dx, dy;
    if (l.bitmap) {
        static const int bw[] = {512, 512, 1024, 1024}, bh[] = {256, 512, 256, 512};
        x &= bw[l.bmsz] - 1; y &= bh[l.bmsz] - 1;
        u32 base = (u32)l.mpof * 0x20000;
        u32 off = (y * bw[l.bmsz] + x) * bpp / 8;
        cell_addr = base + off;
        pal = (u32)l.bm_pal << 8;
        spr = l.bm_pr; scc = l.bm_cc;
        dx = dy = -1;
    } else {
        int pw = 512 * ((l.plsz & 1) ? 2 : 1), ph = 512 * (l.plsz == 3 ? 2 : 1);
        x &= (u32)(pw * l.planes_w - 1); y &= (u32)(ph * l.planes_h - 1);
        u32 plane = (y / ph) * l.planes_w + x / pw;
        u32 px = x % pw, py = y % ph;
        u32 page = (py / 512) * (pw / 512) + px / 512;
        u32 cx = px % 512, cy = py % 512;
        u32 entry = l.ch2 ? (cy / 16) * 32 + cx / 16 : (cy / 8) * 64 + cx / 8;
        u32 page_bytes = (l.pnd1 ? 2 : 4) * (l.ch2 ? 1024 : 4096);
        u32 a = plane_addr(l, l.mp[plane]) + page * page_bytes + entry * (l.pnd1 ? 2 : 4);
        u32 cn;
        bool hf, vf;
        if (!l.pnd1) {
            u16 w0 = RD16(a), w1 = RD16(a + 2);
            vf = w0 & 0x8000; hf = w0 & 0x4000; spr = w0 & 0x2000; scc = w0 & 0x1000;
            pal = (w0 & 0x7F) << 4;
            if (l.chcn) pal = (w0 & 0x70) << 4;
            cn = w1 & 0x7FFF;
        } else {
            u16 w = RD16(a);
            pal = l.chcn == 0 ? ((u32)l.splt << 4 | (w >> 12)) << 4 : ((w >> 12) & 7) << 8;
            spr = l.spr_sup; scc = l.scc_sup;
            if (!l.cnsm) {
                vf = w & 0x800; hf = w & 0x400;
                u32 n = w & 0x3FF;
                cn = l.ch2 ? ((u32)(l.scn & 0x1C) << 10 | n << 2 | (l.scn & 3)) : ((u32)l.scn << 10 | n);
            } else {
                vf = hf = false;
                u32 n = w & 0xFFF;
                cn = l.ch2 ? ((u32)(l.scn & 0x10) << 10 | n << 2 | (l.scn & 3)) : ((u32)(l.scn & 0x1C) << 10 | n);
            }
        }
        int size = l.ch2 ? 16 : 8;
        dx = (int)(cx % size); dy = (int)(cy % size);
        if (hf) dx = size - 1 - dx;
        if (vf) dy = size - 1 - dy;
        u32 cell_bytes = 64 * bpp / 8;
        u32 cell = l.ch2 ? (u32)((dy / 8) * 2 + dx / 8) : 0;
        dx &= 7; dy &= 7;
        cell_addr = cn * 0x20 + cell * cell_bytes + (u32)(dy * 8 + dx) * bpp / 8;
    }
    // the dot
    u32 rgb;
    bool msb = false;
    switch (l.chcn) {
    case 0: {
        u8 b = (u8)RD8(cell_addr);
        u32 xx = l.bitmap ? x : (u32)dx;
        dot = (xx & 1) ? (b & 15) : (b >> 4);
        if (!dot && !l.tpon) return false;
        rgb = c.colour(((pal | dot) + ((u32)l.caos << 8)), &msb);
        break;
    }
    case 1:
        dot = RD8(cell_addr);
        if (!dot && !l.tpon) return false;
        rgb = c.colour(((pal & 0x700) | dot) + ((u32)l.caos << 8), &msb);
        break;
    case 2:
        dot = RD16(cell_addr) & 0x7FF;
        if (!dot && !l.tpon) return false;
        rgb = c.colour(dot + ((u32)l.caos << 8), &msb);
        break;
    case 3: {
        u16 p = (u16)RD16(cell_addr);
        if (!(p & 0x8000) && !l.tpon) return false;
        rgb = rgb555(p); msb = true;
        dot = p;
        break;
    }
    case 4: {
        u32 p = (RD16(cell_addr) << 16) | RD16(cell_addr + 2);
        if (!(p & 0x80000000) && !l.tpon) return false;
        rgb = p & 0xFFFFFF; msb = true;
        dot = p;
        break;
    }
    default:
        return false;
    }
    d.rgb = rgb;
    d.direct = l.chcn >= 3;
    int pr = l.prio;
    if (l.sfprm == 1) pr = (pr & ~1) | (spr ? 1 : 0);
    else if (l.sfprm == 2) pr = (pr & ~1) | ((spr && c.special_code(l.id, dot)) ? 1 : 0);
    d.prio = (u8)pr;
    bool cc = l.ccen;
    if (cc) {
        switch (l.sfccm) {
        case 1: cc = scc; break;
        case 2: cc = scc && c.special_code(l.id, dot); break;
        case 3: cc = msb; break;
        default: break;
        }
    }
    d.cc = cc;
    d.ratio = (u8)l.ratio;
    return true;
}

static Scroll setup_nbg(const Ctx &c, int n)
{
    Scroll l;
    l.id = n;
    u16 bgon = c.r(0x20);
    l.on = bgon >> n & 1;
    l.tpon = bgon >> (8 + n) & 1;
    u16 a = c.r(0x28), b = c.r(0x2A);
    switch (n) {
    case 0: l.chcn = (a >> 4) & 7; l.bitmap = a & 2; l.ch2 = a & 1; l.bmsz = (a >> 2) & 3; break;
    case 1: l.chcn = (a >> 12) & 3; l.bitmap = a & 0x200; l.ch2 = a & 0x100; l.bmsz = (a >> 10) & 3; break;
    case 2: l.chcn = (b >> 1) & 1; l.ch2 = b & 1; break;
    case 3: l.chcn = (b >> 5) & 1; l.ch2 = b & 0x10; break;
    }
    // NBG2/3 are off when NBG0/1 use many colours (the hardware's cycle limits): left as the registers say
    u16 pn = c.r(0x30 + 2 * n);
    l.pnd1 = pn & 0x8000; l.cnsm = pn & 0x4000; l.spr_sup = pn & 0x200; l.scc_sup = pn & 0x100;
    l.splt = (pn >> 5) & 7; l.scn = pn & 31;
    l.plsz = (c.r(0x3A) >> (2 * n)) & 3;
    l.mpof = (c.r(0x3C) >> (4 * n)) & 7;
    for (int i = 0; i < 4; i++) l.mp[i] = (c.r(0x40 + 4 * n + (i / 2) * 2) >> ((i & 1) * 8)) & 0x3F;
    if (n < 2) {
        u16 bm = c.r(0x2C) >> (8 * n);
        l.bm_pal = bm & 7; l.bm_cc = bm & 0x10; l.bm_pr = bm & 0x20;
    }
    l.caos = (c.r(0xE4) >> (4 * n)) & 7;
    l.prio = (c.r(0xF8 + (n / 2) * 2) >> ((n & 1) * 8)) & 7;
    l.sfprm = (c.r(0xEA) >> (2 * n)) & 3;
    l.sfccm = (c.r(0xEE) >> (2 * n)) & 3;
    l.ccen = c.r(0xEC) >> n & 1;
    l.ratio = (c.r(0x108 + (n / 2) * 2) >> ((n & 1) * 8)) & 31;
    return l;
}

// ---- rotation screen RBG0 ------------------------------------------------------------------------------------------
struct RotParams {
    // all as 16.16 fixed point
    s64 xst, yst, zst, dxst, dyst, dx, dy, A, B, C, D, E, F, px, py, pz, cx, cy, cz, mx, my, kx, ky;
    s64 kast, dkast, dkax;   // 16.16, unsigned/signed
};

static RotParams read_params(const Ctx &c, u32 a)
{
    RotParams p;
    auto fx = [&](u32 off, int bits) { return (s64)sext(c.v32(a + off) & 0xFFFFFFC0u, bits); };
    p.xst = fx(0x00, 29); p.yst = fx(0x04, 29); p.zst = fx(0x08, 29);
    p.dxst = fx(0x0C, 19); p.dyst = fx(0x10, 19); p.dx = fx(0x14, 19); p.dy = fx(0x18, 19);
    p.A = fx(0x1C, 20); p.B = fx(0x20, 20); p.C = fx(0x24, 20); p.D = fx(0x28, 20); p.E = fx(0x2C, 20); p.F = fx(0x30, 20);
    auto i14 = [&](u32 off) { return (s64)sext(c.v16(a + off), 14) << 16; };
    p.px = i14(0x34); p.py = i14(0x36); p.pz = i14(0x38); p.cx = i14(0x3C); p.cy = i14(0x3E); p.cz = i14(0x40);
    p.mx = fx(0x44, 30); p.my = fx(0x48, 30);
    p.kx = sext(c.v32(a + 0x4C), 24); p.ky = sext(c.v32(a + 0x50), 24);
    p.kast = (s64)(c.v32(a + 0x54) & 0xFFFFFFC0u);
    p.dkast = fx(0x58, 26); p.dkax = fx(0x5C, 26);
    return p;
}

static inline s64 fmul(s64 a, s64 b) { return (a * b) >> 16; }

struct RotLine {
    s64 xsp, ysp, xp, yp, dX, dY, ka;
    bool ok = false;
};

static Scroll setup_rbg0(const Ctx &c)
{
    Scroll l;
    l.id = 4;
    u16 bgon = c.r(0x20);
    l.on = bgon >> 4 & 1;
    l.tpon = bgon >> 12 & 1;
    u16 b = c.r(0x2A);
    l.chcn = (b >> 12) & 7; l.bitmap = b & 0x200; l.ch2 = b & 0x100; l.bmsz = (b >> 10) & 1;
    u16 pn = c.r(0x38);
    l.pnd1 = pn & 0x8000; l.cnsm = pn & 0x4000; l.spr_sup = pn & 0x200; l.scc_sup = pn & 0x100;
    l.splt = (pn >> 5) & 7; l.scn = pn & 31;
    l.plsz = (c.r(0x3A) >> 8) & 3;
    l.mpof = c.r(0x3E) & 7;
    for (int i = 0; i < 16; i++) l.mp[i] = (c.r(0x50 + (i / 2) * 2) >> ((i & 1) * 8)) & 0x3F;
    l.planes_w = l.planes_h = 4;
    u16 bm = c.r(0x2E);
    l.bm_pal = bm & 7; l.bm_cc = bm & 0x10; l.bm_pr = bm & 0x20;
    l.caos = c.r(0xE6) & 7;
    l.prio = c.r(0xFC) & 7;
    l.sfprm = (c.r(0xEA) >> 8) & 3;
    l.sfccm = (c.r(0xEE) >> 8) & 3;
    l.ccen = c.r(0xEC) >> 4 & 1;
    l.ratio = c.r(0x10C) & 31;
    return l;
}

// A window's start and end X (10 bits, in half dots below the 640-dot modes) the way the Beetle emulator takes them
// (mednafen ss/vdp2_render.cpp, the line window block): a start from 0x380 up is 0, an end from 0x380 up leaves the
// window empty. The S3 epilogue's oval (a line window whose starts the game jitters) has starts of 0xFFFE / 0xFFFF on some
// rows: read as dot 511 they emptied the row's window and the row showed black.
static inline void win_span_fix(int &sx, int &ex)
{
    if (sx >= 0x380) sx = 0;
    if (ex >= 0x380) { sx = 2; ex = 0; }
}

// windows W0 and W1 on one line: [x0, x1] spans (empty when x0 > x1); sprite window from the framebuffer
struct Windows {
    int x0[2], x1[2];
    bool hires = false;
    void line(const Ctx &c, int y)
    {
        for (int w = 0; w < 2; w++) {
            u32 b = 0xC0 + 8 * w;
            int sy = c.r(b + 2) & 0x1FF, ey = c.r(b + 6) & 0x1FF;
            int sx, ex;
            u16 lu = c.r(0xD8 + 4 * w);
            if (lu & 0x8000) {               // line window: start and end X per line
                u32 a = (((u32)lu & 7) << 16 | (c.r(0xDA + 4 * w) & 0xFFFE)) * 2 + 4u * y;
                sx = c.v16(a) & 0x3FF; ex = c.v16(a + 2) & 0x3FF;
            } else {
                sx = c.r(b) & 0x3FF; ex = c.r(b + 4) & 0x3FF;
            }
            win_span_fix(sx, ex);
            if (!hires) { sx >>= 1; ex >>= 1; }
            if (y < sy || y > ey) { x0[w] = 1; x1[w] = 0; }
            else { x0[w] = sx; x1[w] = ex; }
        }
    }
    // the window control byte's verdict at x: true = the layer is transparent here (inside its effective area)
    bool masked(u8 ctl, int x, bool sprite_win) const
    {
        bool any = false, o = false, a = true;
        for (int w = 0; w < 2; w++) {
            if (!(ctl >> (1 + 2 * w) & 1)) continue;
            bool in = x >= x0[w] && x <= x1[w];
            bool eff = (ctl >> (2 * w) & 1) ? !in : in;
            any = true; o |= eff; a &= eff;
        }
        if (ctl & 0x20) {
            bool eff = (ctl & 0x10) ? !sprite_win : sprite_win;
            any = true; o |= eff; a &= eff;
        }
        if (!any) return false;
        return (ctl & 0x80) ? a : o;
    }
};

}  // namespace

void Vdp2Ref::frame_size(const VdpSnapshot &s, int &w, int &h)
{
    u16 tvmd = s.reg(0);
    static const int ws[] = {320, 352, 640, 704, 320, 352, 640, 704};
    static const int hs[] = {224, 240, 256, 256};
    w = ws[tvmd & 7];
    h = hs[(tvmd >> 4) & 3];
    if (((tvmd >> 6) & 3) == 3) h *= 2;
}

void Vdp2Ref::compose(const VdpSnapshot &s, const u16 *sfb, std::vector<u8> &out)
{
    Ctx c(s);
    if (opt.rbg_bank_lock) c.nbg_lock = rbg_bank_lock(s);
    frame_size(s, width, height);
    out.assign((size_t)width * height * 3, 0);
    u16 tvmd = c.r(0);
    if (!(tvmd & 0x8000)) return;      // display off: black

    Scroll nbg[4];
    for (int n = 0; n < 4; n++) nbg[n] = setup_nbg(c, n);
    Scroll rbg = setup_rbg0(c);
    if (!opt.rbg0) rbg.on = false;

    // normal scroll values (NBG0/1: 11.8 position, 3.8 step; NBG2/3: integers)
    s64 scx[4], scy[4], zx[4], zy[4];
    for (int n = 0; n < 2; n++) {
        u32 b = 0x70 + 0x10 * n;
        scx[n] = (s64)sext(c.r(b) & 0x7FF, 11) << 8 | (c.r(b + 2) >> 8);
        scy[n] = (s64)sext(c.r(b + 4) & 0x7FF, 11) << 8 | (c.r(b + 6) >> 8);
        zx[n] = (s64)(c.r(b + 8) & 7) << 8 | (c.r(b + 10) >> 8);
        zy[n] = (s64)(c.r(b + 12) & 7) << 8 | (c.r(b + 14) >> 8);
    }
    for (int n = 2; n < 4; n++) {
        scx[n] = (s64)(c.r(0x90 + 4 * (n - 2)) & 0x7FF) << 8;
        scy[n] = (s64)(c.r(0x92 + 4 * (n - 2)) & 0x7FF) << 8;
        zx[n] = zy[n] = 0x100;
    }

    // sprite layer
    u16 spctl = c.r(0xE0);
    int sptype = spctl & 15;
    bool spmixed = spctl & 0x20;
    int spccn = (spctl >> 8) & 7, spcccs = (spctl >> 12) & 3;
    bool spccen = c.r(0xEC) & 0x40;
    int spcaos = (c.r(0xE6) >> 4) & 7;
    int sprio[8], sratio[8];
    for (int i = 0; i < 8; i++) {
        sprio[i] = (c.r(0xF0 + (i / 2) * 2) >> ((i & 1) * 8)) & 7;
        sratio[i] = (c.r(0x100 + (i / 2) * 2) >> ((i & 1) * 8)) & 31;
    }
    // per type: priority bits (shift, mask), colour-calc bits (shift, mask), colour bits mask, shadow bit present
    struct T { int psh, pm, csh, cm, dm; bool sd; };
    static const T types[8] = {
        {14, 3, 11, 7, 0x7FF, false}, {13, 7, 11, 3, 0x7FF, false}, {14, 1, 11, 7, 0x7FF, true},
        {13, 3, 11, 3, 0x7FF, true},  {13, 3, 10, 7, 0x3FF, true},  {12, 7, 11, 1, 0x7FF, true},
        {12, 7, 10, 3, 0x3FF, true},  {12, 7, 9, 7, 0x1FF, true},
    };

    // back screen
    u32 bk_addr = (((u32)c.r(0xAC) & 7) << 16 | c.r(0xAE)) * 2;
    bool bk_line = c.r(0xAC) & 0x8000;

    u16 ccctl = c.r(0xEC);
    bool cc_add = ccctl & 0x100, cc_second = ccctl & 0x200, excc = ccctl & 0x400, lcccen = ccctl & 0x20;
    // line colour screen: LCTA (bit 15 of the upper word: one colour per line), entries are colour RAM indexes
    u16 lncl = c.r(0xE8);
    u32 lc_addr = (((u32)c.r(0xA8) & 7) << 16 | c.r(0xAA)) * 2;
    bool lc_line = c.r(0xA8) & 0x8000;
    int lc_ratio = c.r(0x10E) & 31;
    int bk_ratio = (c.r(0x10E) >> 8) & 31;
    u16 clofen = c.r(0x110), clofsl = c.r(0x112);
    s32 off[2][3];
    for (int k = 0; k < 2; k++)
        for (int ch = 0; ch < 3; ch++) off[k][ch] = sext(c.r(0x114 + 6 * k + 2 * ch) & 0x1FF, 9);
    u16 sdctl = c.r(0xE2);

    // rotation parameters
    u32 rpta = (((u32)c.r(0xBC) & 7) << 16 | (c.r(0xBE) & 0xFFFE)) * 2;
    RotParams rpa = read_params(c, rpta), rpb = read_params(c, rpta + 0x80);
    if (opt.coef_needs_bank && !coef_per_dot(s)) rpa.dkax = rpb.dkax = 0;
    u16 ktctl = c.r(0xB4);
    u32 ktaof = c.r(0xB6);
    int rpmd = c.r(0xB0) & 3;
    int rovr = (c.r(0x3A) >> 10) & 3;
    u16 ovpnra = c.r(0xB8);

    std::vector<Dot> layer[L_COUNT];
    for (auto &v : layer) v.resize((size_t)width);

    Windows win;
    win.hires = (tvmd & 7) >= 2 && (tvmd & 7) != 4 && (tvmd & 7) != 5;
    u8 wctl[7] = {(u8)c.r(0xD0), (u8)(c.r(0xD0) >> 8), (u8)c.r(0xD2), (u8)(c.r(0xD2) >> 8), (u8)c.r(0xD4),
                  (u8)(c.r(0xD4) >> 8), (u8)(c.r(0xD6) >> 8)};   // NBG0-3, RBG0, sprite, colour calculation
    std::vector<u8> spwin((size_t)width, 0);
    bool spwinen = spctl & 0x10;
    for (int y = 0; y < height; y++) {
        win.line(c, y);
        if (spwinen && sfb && y < 256) {
            // sprite window: the framebuffer dots with the shadow/window bit set (16-bit types 2-7)
            for (int x = 0; x < width && x < 512; x++) {
                u16 p = sfb[y * 512 + x];
                spwin[x] = sptype >= 2 && sptype < 8 && (p & 0x8000) && !(spmixed && (p & 0x8000)) ? 1 : 0;
            }
        }
        for (auto &v : layer) std::fill(v.begin(), v.end(), Dot());
        // normal scroll screens
        for (int n = 0; n < 4; n++) {
            const Scroll &l = nbg[n];
            if (!l.on || !l.prio) continue;
            s64 py = scy[n] + zy[n] * y, sx0 = scx[n], step = zx[n];
            if (n < 2) {
                // line scroll table (NBG0/1): per line, in this order when enabled, a horizontal scroll, a vertical
                // scroll and a horizontal step, each 32 bits (11.8 / 11.8 / 3.8); the values are added to the
                // registers' scroll values, the step replaces the register's; read every 1, 2, 4 or 8 lines
                int ctl = (c.r(0x9A) >> (8 * n)) & 0x3F;
                if (ctl & 0x0E) {
                    int per = 4 * (((ctl >> 1) & 1) + ((ctl >> 2) & 1) + ((ctl >> 3) & 1));
                    int lss = (ctl >> 4) & 3;
                    u32 base = (((u32)c.r(0xA0 + 4 * n) & 7) << 16 | (c.r(0xA2 + 4 * n) & 0xFFFE)) * 2;
                    int ly = y >> lss;
                    u32 a = base + (u32)(ly * per);
                    if (ctl & 2) { u32 v = c.v32(a); sx0 += (s64)sext((v >> 8) & 0x7FFFF, 19); a += 4; }
                    if (ctl & 4) {
                        u32 v = c.v32(a); a += 4;
                        s64 ty = sext((v >> 8) & 0x7FFFF, 19);
                        py = opt.line_y_absolute ? scy[n] + ty + zy[n] * (y - (ly << lss)) : py + ty;
                    }
                    if (ctl & 8) { u32 v = c.v32(a); step = (v >> 8) & 0x7FF; }
                }
            }
            for (int x = 0; x < width; x++) {
                s64 px = sx0 + step * x;
                Dot d;
                if (wctl[n] && win.masked(wctl[n], x, spwin[x])) continue;
                if (scroll_dot(c, l, (u32)(px >> 8), (u32)(py >> 8), d)) layer[n][x] = d;
            }
        }
        // rotation screen
        if (rbg.on && rbg.prio) {
            // parameter A only unless the mode selects B or switches
            const RotParams *ps[2] = {&rpa, &rpb};
            RotLine rl[2];
            for (int k = 0; k < 2; k++) {
                const RotParams &p = *ps[k];
                s64 xs = p.xst + p.dxst * y, ys = p.yst + p.dyst * y, zs = p.zst;
                rl[k].xsp = fmul(p.A, xs - p.px) + fmul(p.B, ys - p.py) + fmul(p.C, zs - p.pz);
                rl[k].ysp = fmul(p.D, xs - p.px) + fmul(p.E, ys - p.py) + fmul(p.F, zs - p.pz);
                rl[k].xp = fmul(p.A, p.px - p.cx) + fmul(p.B, p.py - p.cy) + fmul(p.C, p.pz - p.cz) + p.cx + p.mx;
                rl[k].yp = fmul(p.D, p.px - p.cx) + fmul(p.E, p.py - p.cy) + fmul(p.F, p.pz - p.cz) + p.cy + p.my;
                rl[k].dX = fmul(p.A, p.dx) + fmul(p.B, p.dy);
                rl[k].dY = fmul(p.D, p.dx) + fmul(p.E, p.dy);
                rl[k].ka = p.kast + p.dkast * y;
            }
            for (int x = 0; x < width; x++) {
                int k = rpmd == 1 ? 1 : 0;
                bool transparent = false;
                s64 kx = ps[k]->kx, ky = ps[k]->ky, xp = rl[k].xp;
                for (int attempt = 0; attempt < 2; attempt++) {
                    transparent = false;
                    kx = ps[k]->kx; ky = ps[k]->ky; xp = rl[k].xp;
                    u8 kt = (u8)(ktctl >> (8 * k));
                    if (kt & 1) {
                        s64 ka = rl[k].ka + ps[k]->dkax * x;
                        u32 idx = (u32)(ka >> 16) & 0xFFFF;
                        bool one = kt & 2;
                        u32 base = ((ktaof >> (8 * k)) & 7) << 16;
                        s64 coef;
                        if (one) {
                            u16 w = c.v16((base + idx) * 2);
                            transparent = w & 0x8000;
                            coef = (s64)sext(w & 0x7FFF, 15) << 6;
                        } else {
                            u32 w = c.v32((base + idx) * 4);
                            transparent = w & 0x80000000u;
                            coef = sext(w & 0xFFFFFF, 24);
                        }
                        switch ((kt >> 2) & 3) {
                        case 0: kx = ky = coef; break;
                        case 1: kx = coef; break;
                        case 2: ky = coef; break;
                        case 3: xp = coef << 0; break;
                        }
                    }
                    if (transparent && rpmd == 2 && k == 0) { k = 1; continue; }
                    break;
                }
                if (transparent) continue;
                s64 X = fmul(kx, rl[k].xsp + rl[k].dX * x) + xp;
                s64 Y = fmul(ky, rl[k].ysp + rl[k].dY * x) + rl[k].yp;
                s32 ix = (s32)(X >> 16), iy = (s32)(Y >> 16);
                // screen-over processing (parameter A's mode)
                if (rbg.bitmap) {
                    int bw = 512, bh = rbg.bmsz ? 512 : 256;
                    if (rovr >= 2 && (ix < 0 || iy < 0 || ix >= bw || iy >= bh)) continue;
                } else {
                    int pw = 512 * ((rbg.plsz & 1) ? 2 : 1), ph = 512 * (rbg.plsz == 3 ? 2 : 1);
                    if (rovr == 2 && (ix < 0 || iy < 0 || ix >= pw * 4 || iy >= ph * 4)) continue;
                    if (rovr == 3 && (ix < 0 || iy < 0 || ix >= 512 || iy >= 512)) continue;
                    (void)ovpnra;
                }
                Dot d;
                if (wctl[4] && win.masked(wctl[4], x, spwin[x])) continue;
                if (scroll_dot(c, rbg, (u32)ix, (u32)iy, d)) layer[L_RBG0][x] = d;
            }
        }
        // sprites
        if (sfb) {
            const T &t = types[sptype & 7];
            for (int x = 0; x < width && x < 512; x++) {
                if (y >= 256) break;
                u16 p = sfb[y * 512 + x];
                Dot d;
                int pri_i = 0, cc_i = 0;
                bool msb = false;
                if (sptype >= 8) {
                    // 8-bit types: not used by the game's frames surveyed so far
                    continue;
                }
                if (spmixed && (p & 0x8000)) {
                    d.rgb = rgb555(p); msb = true; d.direct = true;
                } else {
                    // a palette dot is transparent only when the whole word is 0: colour code 0 with priority or
                    // colour calculation bits set shows the palette's colour 0 (measured: S3's spell effects E21 and
                    // E22, sprites over their 0x4800-0x5400 dots)
                    u32 dc = p & t.dm;
                    if (!p) continue;
                    pri_i = (p >> t.psh) & t.pm;
                    cc_i = (p >> t.csh) & t.cm;
                    if (dc == (u32)t.dm - 1) { d.shadow = true; }
                    d.rgb = c.colour(dc + ((u32)spcaos << 8), &msb);
                }
                d.prio = (u8)sprio[pri_i];
                if (!d.prio) continue;
                d.ratio = (u8)sratio[cc_i];
                bool cc = spccen;
                if (cc) {
                    switch (spcccs) {
                    case 0: cc = d.prio <= spccn; break;
                    case 1: cc = d.prio == spccn; break;
                    case 2: cc = d.prio >= spccn; break;
                    case 3: cc = msb; break;
                    }
                }
                d.cc = cc;
                if (wctl[5] && win.masked(wctl[5], x, spwin[x])) continue;
                layer[L_SPR][x] = d;
            }
        }
        // back screen
        u32 back = rgb555(c.v16(bk_addr + (bk_line ? 2u * y : 0)));
        // compose
        static const int order[6] = {L_SPR, L_RBG0, L_NBG0, L_NBG1, L_NBG2, L_NBG3};
        u8 *o = &out[(size_t)y * width * 3];
        for (int x = 0; x < width; x++) {
            // the three highest layers at this dot (ties: sprite, RBG0, NBG0, NBG1, NBG2, NBG3), then the back screen
            int st[3] = {L_BACK, L_BACK, L_BACK};
            int ns = 0;
            bool shadow_here = false;
            for (int pr = 7; pr >= 1 && ns < 3; pr--) {
                for (int i = 0; i < 6 && ns < 3; i++) {
                    const Dot &d = layer[order[i]][x];
                    if (d.prio != pr) continue;
                    if (order[i] == L_SPR && d.shadow) { shadow_here = true; continue; }
                    st[ns++] = order[i];
                }
            }
            auto colour_of = [&](int l) -> u32 { return l == L_BACK ? back : layer[l][x].rgb; };
            int topl = st[0], secl = st[1];
            u32 tc = colour_of(topl), sc = colour_of(secl);
            if (shadow_here && topl != L_SPR) {
                int bit = topl == L_BACK ? 5 : topl;
                if (sdctl >> bit & 1) tc = (tc >> 1) & 0x7F7F7F;
            }
            u32 res = tc;
            bool cc = topl == L_BACK ? false : layer[topl][x].cc;
            if (cc && wctl[6] && win.masked(wctl[6], x, spwin[x])) cc = false;
            int sec_ratio = secl == L_BACK ? bk_ratio : layer[secl][x].ratio;
            auto avg = [](u32 a, u32 b) { return ((a & 0xFEFEFE) >> 1) + ((b & 0xFEFEFE) >> 1); };
            // the screens' own colour calculation enable bits (CCCTL: NBG0-3, RBG0, -, sprite)
            auto ccen = [&](int l) { return l == L_BACK ? false : (ccctl >> (l == L_SPR ? 6 : l) & 1) != 0; };
            int lcbit = topl == L_SPR ? 5 : topl;
            if (cc && topl != L_BACK && (lncl >> lcbit & 1)) {
                // line colour screen inserted as the second image; the old second and third move down
                u32 lc = c.colour(c.v16(lc_addr + (lc_line ? 2u * y : 0)) & 0x7FF);
                if (excc && ccen(secl) && (c.cram_mode == 0 || (secl != L_BACK && layer[secl][x].direct))) sc = (lcccen && st[2] != L_BACK && ccen(st[2]))
                        ? ((lc >> 1) & 0x7F7F7F) + ((sc >> 2) & 0x3F3F3F) + ((colour_of(st[2]) >> 2) & 0x3F3F3F)
                        : avg(lc, sc);
                else sc = lc;
                sec_ratio = lc_ratio;
            } else if (cc && excc && secl != L_BACK && ccen(secl) &&
                       (c.cram_mode == 0 || st[2] == L_BACK || layer[st[2]][x].direct)) {
                // extended colour calculation: the second image is the average of the second and the third; with
                // colour RAM modes 1 and 2 only when the third image is RGB data (measured: S1 field vs S3 menus)
                sc = avg(sc, colour_of(st[2]));
            }
            if (cc && topl != L_BACK) {
                int ratio = cc_second ? sec_ratio : layer[topl][x].ratio;
                res = 0;
                for (int sh = 0; sh < 24; sh += 8) {
                    int a = (tc >> sh) & 0xFF, b = (sc >> sh) & 0xFF, v;
                    if (cc_add) v = std::min(a + b, 255);
                    // measured (b10 field state): ratio r gives the top (31 - r)/32 and the second (r + 1)/32
                    else if (opt.ratio_top_weight == 0) v = (a * (31 - ratio) + b * (ratio + 1)) >> 5;
                    else v = (a * (32 - ratio) + b * ratio) >> 5;
                    res |= (u32)v << sh;
                }
            }
            int cbit = topl == L_SPR ? 6 : topl == L_BACK ? 5 : topl;
            if (clofen >> cbit & 1) {
                int k = clofsl >> cbit & 1;
                u32 r2 = 0;
                for (int ch = 0; ch < 3; ch++) {
                    int v = (int)((res >> (8 * ch)) & 0xFF) + off[k][ch];
                    r2 |= (u32)std::clamp(v, 0, 255) << (8 * ch);
                }
                res = r2;
            }
            o[3 * x] = (u8)res; o[3 * x + 1] = (u8)(res >> 8); o[3 * x + 2] = (u8)(res >> 16);
            if (x == opt.probe_x && y == opt.probe_y) {
                static const char *nm[] = {"NBG0", "NBG1", "NBG2", "NBG3", "RBG0", "SPR", "BACK"};
                fprintf(stderr, "probe %d,%d: out %06X top %s second %s shadow %d\n", x, y, res, nm[topl], nm[secl],
                        shadow_here);
                for (int l = 0; l < L_BACK; l++)
                    if (layer[l][x].prio || layer[l][x].shadow)
                        fprintf(stderr, "  %s prio %d rgb %06X cc %d ratio %d%s\n", nm[l], layer[l][x].prio,
                                layer[l][x].rgb, layer[l][x].cc, layer[l][x].ratio, layer[l][x].shadow ? " shadow" : "");
                if (sfb && y < 256) fprintf(stderr, "  fb %04X\n", sfb[y * 512 + x]);
                fprintf(stderr, "  back %06X\n", back);
            }
        }
    }
}

}  // namespace vdpref
