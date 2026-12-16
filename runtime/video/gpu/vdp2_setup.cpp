// CPU side of the GPU VDP2 (see vdp2_setup.h). Register offsets are from 0x25F80000; the decoding follows
// runtime/video/ref/vdp2_ref.cpp (setup_nbg, setup_rbg0, read_params, Windows::line and compose's per-line part).
#include "vdp2_setup.h"
#include "gpu_shared.h"
#include <algorithm>
#include <cstdlib>

namespace vdpgpu {
using namespace vdpref;

namespace {

inline s32 sext(u32 v, int bits) { int sh = 32 - bits; return (s32)(v << sh) >> sh; }
inline u32 rgb555(u32 c) { return (c & 31) << 3 | ((c >> 5) & 31) << 11 | ((c >> 10) & 31) << 19; }

struct Ctx {
    const VdpSnapshot &s;
    const u8 *vram, *cram;
    int cram_mode;
    explicit Ctx(const VdpSnapshot &snap) : s(snap), vram(snap.vdp2_vram.data()), cram(snap.cram.data())
    {
        cram_mode = (s.reg(0x0E) >> 12) & 3;
    }
    u16 r(u32 off) const { return s.reg(off); }
    u16 v16(u32 a) const { return be16(vram + (a & 0x7FFFE)); }
    u32 v32(u32 a) const { return (u32)v16(a) << 16 | v16(a + 2); }
    u32 colour(u32 idx) const
    {
        if (cram_mode == 2) return be32(cram + (idx & 0x3FF) * 4) & 0xFFFFFF;
        return rgb555(be16(cram + (idx & (cram_mode == 0 ? 0x3FF : 0x7FF)) * 2));
    }
};

void put_nbg(const Ctx &c, int n, u32 *L)
{
    u16 bgon = c.r(0x20);
    L[LY_ON] = bgon >> n & 1;
    L[LY_TPON] = bgon >> (8 + n) & 1;
    u16 a = c.r(0x28), b = c.r(0x2A);
    switch (n) {
    case 0: L[LY_CHCN] = (a >> 4) & 7; L[LY_BITMAP] = (a & 2) != 0; L[LY_CH2] = a & 1; L[LY_BMSZ] = (a >> 2) & 3; break;
    case 1: L[LY_CHCN] = (a >> 12) & 3; L[LY_BITMAP] = (a & 0x200) != 0; L[LY_CH2] = (a & 0x100) != 0; L[LY_BMSZ] = (a >> 10) & 3; break;
    case 2: L[LY_CHCN] = (b >> 1) & 1; L[LY_CH2] = b & 1; break;
    case 3: L[LY_CHCN] = (b >> 5) & 1; L[LY_CH2] = (b & 0x10) != 0; break;
    }
    u16 pn = c.r(0x30 + 2 * n);
    L[LY_PND1] = (pn & 0x8000) != 0; L[LY_CNSM] = (pn & 0x4000) != 0; L[LY_SPRSUP] = (pn & 0x200) != 0;
    L[LY_SCCSUP] = (pn & 0x100) != 0; L[LY_SPLT] = (pn >> 5) & 7; L[LY_SCN] = pn & 31;
    L[LY_PLSZ] = (c.r(0x3A) >> (2 * n)) & 3;
    L[LY_MPOF] = (c.r(0x3C) >> (4 * n)) & 7;
    for (int i = 0; i < 4; i++) L[LY_MP + i] = (c.r(0x40 + 4 * n + (i / 2) * 2) >> ((i & 1) * 8)) & 0x3F;
    if (n < 2) {
        u16 bm = c.r(0x2C) >> (8 * n);
        L[LY_BMPAL] = bm & 7; L[LY_BMCC] = (bm & 0x10) != 0; L[LY_BMPR] = (bm & 0x20) != 0;
    }
    L[LY_CAOS] = (c.r(0xE4) >> (4 * n)) & 7;
    L[LY_PRIO] = (c.r(0xF8 + (n / 2) * 2) >> ((n & 1) * 8)) & 7;
    L[LY_SFPRM] = (c.r(0xEA) >> (2 * n)) & 3;
    L[LY_SFCCM] = (c.r(0xEE) >> (2 * n)) & 3;
    L[LY_CCEN] = c.r(0xEC) >> n & 1;
    L[LY_RATIO] = (c.r(0x108 + (n / 2) * 2) >> ((n & 1) * 8)) & 31;
    L[LY_PLANESW] = L[LY_PLANESH] = 2;
}

void put_rbg0(const Ctx &c, u32 *L, bool on)
{
    u16 bgon = c.r(0x20);
    L[LY_ON] = on ? (bgon >> 4 & 1) : 0;
    L[LY_TPON] = bgon >> 12 & 1;
    u16 b = c.r(0x2A);
    L[LY_CHCN] = (b >> 12) & 7; L[LY_BITMAP] = (b & 0x200) != 0; L[LY_CH2] = (b & 0x100) != 0; L[LY_BMSZ] = (b >> 10) & 1;
    u16 pn = c.r(0x38);
    L[LY_PND1] = (pn & 0x8000) != 0; L[LY_CNSM] = (pn & 0x4000) != 0; L[LY_SPRSUP] = (pn & 0x200) != 0;
    L[LY_SCCSUP] = (pn & 0x100) != 0; L[LY_SPLT] = (pn >> 5) & 7; L[LY_SCN] = pn & 31;
    L[LY_PLSZ] = (c.r(0x3A) >> 8) & 3;
    L[LY_MPOF] = c.r(0x3E) & 7;
    for (int i = 0; i < 16; i++) L[LY_MP + i] = (c.r(0x50 + (i / 2) * 2) >> ((i & 1) * 8)) & 0x3F;
    L[LY_PLANESW] = L[LY_PLANESH] = 4;
    u16 bm = c.r(0x2E);
    L[LY_BMPAL] = bm & 7; L[LY_BMCC] = (bm & 0x10) != 0; L[LY_BMPR] = (bm & 0x20) != 0;
    L[LY_CAOS] = c.r(0xE6) & 7;
    L[LY_PRIO] = c.r(0xFC) & 7;
    L[LY_SFPRM] = (c.r(0xEA) >> 8) & 3;
    L[LY_SFCCM] = (c.r(0xEE) >> 8) & 3;
    L[LY_CCEN] = c.r(0xEC) >> 4 & 1;
    L[LY_RATIO] = c.r(0x10C) & 31;
}

struct RotParams {
    s64 xst, yst, zst, dxst, dyst, dx, dy, A, B, C, D, E, F, px, py, pz, cx, cy, cz, mx, my, kx, ky, kast, dkast, dkax;
};

RotParams read_params(const Ctx &c, u32 a)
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

inline s64 fmul(s64 a, s64 b) { return (s64)((uint64_t)a * (uint64_t)b) >> 16; }   // the reference's (a * b) >> 16, wrapping
inline void put64(u32 *w, s64 v) { w[0] = (u32)(uint64_t)v; w[1] = (u32)((uint64_t)v >> 32); }

}  // namespace

void vdp2_setup(const VdpSnapshot &s, Vdp2Frame &f, int wide_pad)
{
    Ctx c(s);
    u16 tvmd = c.r(0);
    static const int ws[] = {320, 352, 640, 704, 320, 352, 640, 704};
    static const int hs[] = {224, 240, 256, 256};
    f.width = ws[tvmd & 7];
    f.height = hs[(tvmd >> 4) & 3];
    if (((tvmd >> 6) & 3) == 3) f.height *= 2;
    // (W0 A) the 640-dot modes (the PD's illustrations, 2D pictures) stay 4:3: the window's fit puts black beside them
    f.pad = wide_pad > 0 && f.width < 640 ? std::min(wide_pad, 120) : 0;
    f.display_on = (tvmd & 0x8000) != 0;
    f.fc.assign(FC_WORDS, 0);
    f.lines.assign((size_t)LP_WORDS * f.height, 0);
    u32 *fc = f.fc.data();
    fc[FC_DISPON] = f.display_on;
    fc[FC_WIDTH] = (u32)f.width;
    fc[FC_HEIGHT] = (u32)f.height;
    fc[FC_CRAMMODE] = (u32)c.cram_mode;
    fc[FC_SFSEL] = c.r(0x24);
    fc[FC_SFCODE] = c.r(0x26);
    for (int n = 0; n < 4; n++) put_nbg(c, n, fc + FC_LAYER(n));
    put_rbg0(c, fc + FC_LAYER(4), true);
    u8 wctl[7] = {(u8)c.r(0xD0), (u8)(c.r(0xD0) >> 8), (u8)c.r(0xD2), (u8)(c.r(0xD2) >> 8), (u8)c.r(0xD4),
                  (u8)(c.r(0xD4) >> 8), (u8)(c.r(0xD6) >> 8)};   // NBG0-3, RBG0, sprite, colour calculation
    for (int l = 0; l < 5; l++) fc[FC_LAYER(l) + LY_WCTL] = wctl[l];
    fc[FC_WCTLSPR] = wctl[5];
    fc[FC_WCTLCC] = wctl[6];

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
    for (int n = 0; n < 4; n++) fc[FC_LAYER(n) + LY_ZY] = (u32)zy[n];

    // sprite layer
    u16 spctl = c.r(0xE0);
    fc[FC_SPTYPE] = spctl & 15;
    fc[FC_SPMIXED] = (spctl & 0x20) != 0;
    fc[FC_SPCCN] = (spctl >> 8) & 7;
    fc[FC_SPCCCS] = (spctl >> 12) & 3;
    fc[FC_SPCCEN] = (c.r(0xEC) & 0x40) != 0;
    fc[FC_SPCAOS] = (c.r(0xE6) >> 4) & 7;
    fc[FC_SPWINEN] = (spctl & 0x10) != 0;
    for (int i = 0; i < 8; i++) {
        fc[FC_SPRIO + i] = (c.r(0xF0 + (i / 2) * 2) >> ((i & 1) * 8)) & 7;
        fc[FC_SRATIO + i] = (c.r(0x100 + (i / 2) * 2) >> ((i & 1) * 8)) & 31;
    }
    // colour calculation, line colour, colour offset, shadow
    fc[FC_CCCTL] = c.r(0xEC);
    fc[FC_LNCL] = c.r(0xE8);
    fc[FC_LCRATIO] = c.r(0x10E) & 31;
    fc[FC_BKRATIO] = (c.r(0x10E) >> 8) & 31;
    fc[FC_CLOFEN] = c.r(0x110);
    fc[FC_CLOFSL] = c.r(0x112);
    for (int k = 0; k < 2; k++)
        for (int ch = 0; ch < 3; ch++) fc[FC_OFF + 3 * k + ch] = (u32)sext(c.r(0x114 + 6 * k + 2 * ch) & 0x1FF, 9);
    fc[FC_SDCTL] = c.r(0xE2);
    // the VRAM banks RAMCTL's RDBS gives the rotation screen while RBG0 is on: the normal scroll screens read 0 there
    // (vdp2_ref.cpp, rbg_bank_lock)
    if (c.r(0x20) & 0x10) {
        u16 ramctl = c.r(0x0E);
        int f[4] = {ramctl & 3, (ramctl >> 2) & 3, (ramctl >> 4) & 3, (ramctl >> 6) & 3};
        if (!(ramctl & 0x100)) f[1] = f[0];
        if (!(ramctl & 0x200)) f[3] = f[2];
        for (int k = 0; k < 4; k++) if (f[k]) fc[FC_NBGLOCK] |= 1u << k;
    }

    // rotation parameters
    u32 rpta = (((u32)c.r(0xBC) & 7) << 16 | (c.r(0xBE) & 0xFFFE)) * 2;
    RotParams rp[2] = {read_params(c, rpta), read_params(c, rpta + 0x80)};
    {   // no VRAM bank given to coefficient data (RDBS): the coefficient is read once per line (vdp2_ref.cpp coef_per_dot)
        u16 ramctl = c.r(0x0E);
        int rd[4] = {ramctl & 3, (ramctl >> 2) & 3, (ramctl >> 4) & 3, (ramctl >> 6) & 3};
        if (!(ramctl & 0x100)) rd[1] = rd[0];
        if (!(ramctl & 0x200)) rd[3] = rd[2];
        if (rd[0] != 1 && rd[1] != 1 && rd[2] != 1 && rd[3] != 1) rp[0].dkax = rp[1].dkax = 0;
    }
    fc[FC_KTCTL] = c.r(0xB4);
    fc[FC_KTAOF] = c.r(0xB6);
    fc[FC_RPMD] = c.r(0xB0) & 3;
    fc[FC_ROVR] = (c.r(0x3A) >> 10) & 3;
    for (int k = 0; k < 2; k++) {
        fc[FC_KX0 + 3 * k] = (u32)(s32)rp[k].kx;
        fc[FC_KY0 + 3 * k] = (u32)(s32)rp[k].ky;
        fc[FC_DKAX0 + 3 * k] = (u32)(s32)rp[k].dkax;
    }

    u32 bk_addr = (((u32)c.r(0xAC) & 7) << 16 | c.r(0xAE)) * 2;
    bool bk_line = c.r(0xAC) & 0x8000;
    u32 lc_addr = (((u32)c.r(0xA8) & 7) << 16 | c.r(0xAA)) * 2;
    bool lc_line = c.r(0xA8) & 0x8000;
    bool hires = (tvmd & 7) >= 2 && (tvmd & 7) != 4 && (tvmd & 7) != 5;

    for (int y = 0; y < f.height; y++) {
        u32 *lp = &f.lines[(size_t)y * LP_WORDS];
        for (int n = 0; n < 4; n++) {
            s64 py = scy[n] + zy[n] * y, sx0 = scx[n], step = zx[n];
            if (n < 2) {
                // line scroll table: per line, when enabled, a horizontal scroll, a vertical scroll and a horizontal
                // step (32 bits each); added to the registers' scroll values, the step replaces the register's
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
                        py = scy[n] + ty + zy[n] * (y - (ly << lss));
                    }
                    if (ctl & 8) { u32 v = c.v32(a); step = (v >> 8) & 0x7FF; }
                }
            }
            lp[LP_SX(n)] = (u32)(s32)sx0;
            lp[LP_PY(n)] = (u32)(s32)py;
            lp[LP_STEP(n)] = (u32)(s32)step;
        }
        // windows W0 and W1
        for (int w = 0; w < 2; w++) {
            u32 b = 0xC0 + 8 * w;
            int sy = c.r(b + 2) & 0x1FF, ey = c.r(b + 6) & 0x1FF;
            int sx, ex;
            u16 lu = c.r(0xD8 + 4 * w);
            bool full = false;
            if (lu & 0x8000) {
                u32 a = (((u32)lu & 7) << 16 | (c.r(0xDA + 4 * w) & 0xFFFE)) * 2 + 4u * y;
                // (W0 A) with the sides, a line window's spans are signed (X003's shading: -2 pad .. 640 + 2 pad half dots from the
                // 4:3 picture's left edge; a start past the end is none)
                u16 a0 = c.v16(a), a1 = c.v16(a + 2);
                sx = f.pad ? (int)(int16_t)a0 : (int)(a0 & 0x3FF); ex = f.pad ? (int)(int16_t)a1 : (int)(a1 & 0x3FF);
                // without the sides, Beetle's rule as the reference renderer's (vdp2_ref.cpp win_span_fix): a start from 0x380
                // up is 0, an end from 0x380 up leaves the window empty (the S3 epilogue's oval: starts of 0xFFFE / 0xFFFF)
                if (!f.pad) { if (sx >= 0x380) sx = 0; if (ex >= 0x380) { sx = 2; ex = 0; } }
            } else {
                sx = c.r(b) & 0x3FF; ex = c.r(b + 4) & 0x3FF;
                if (sx >= 0x380) sx = 0;
                if (ex >= 0x380) { sx = 2; ex = 0; }
                full = true;
            }
            if (!hires) { sx >>= 1; ex >>= 1; }
            int x0 = sx, x1 = ex;
            // (W0 A) a rectangle window over the whole 4:3 width covers the sides too (the game sets it for the whole screen)
            if (f.pad && full && x0 <= 0 && x1 >= f.width - 1) { x0 = -f.pad; x1 = f.width - 1 + f.pad; }
            if (y < sy || y > ey) { x0 = 1; x1 = 0; }
            lp[LP_W0X0 + 2 * w] = (u32)x0;
            lp[LP_W0X1 + 2 * w] = (u32)x1;
        }
        lp[LP_BACK] = rgb555(c.v16(bk_addr + (bk_line ? 2u * y : 0)));
        lp[LP_LC] = c.colour(c.v16(lc_addr + (lc_line ? 2u * y : 0)) & 0x7FF);
        for (int k = 0; k < 2; k++) {
            const RotParams &p = rp[k];
            s64 xs = p.xst + p.dxst * y, ys = p.yst + p.dyst * y, zs = p.zst;
            s64 xsp = fmul(p.A, xs - p.px) + fmul(p.B, ys - p.py) + fmul(p.C, zs - p.pz);
            s64 ysp = fmul(p.D, xs - p.px) + fmul(p.E, ys - p.py) + fmul(p.F, zs - p.pz);
            s64 xp = fmul(p.A, p.px - p.cx) + fmul(p.B, p.py - p.cy) + fmul(p.C, p.pz - p.cz) + p.cx + p.mx;
            s64 yp = fmul(p.D, p.px - p.cx) + fmul(p.E, p.py - p.cy) + fmul(p.F, p.pz - p.cz) + p.cy + p.my;
            s64 dX = fmul(p.A, p.dx) + fmul(p.B, p.dy);
            s64 dY = fmul(p.D, p.dx) + fmul(p.E, p.dy);
            s64 ka = p.kast + p.dkast * y;
            u32 *r = lp + LP_ROT(k);
            put64(r + 0, xsp); put64(r + 2, ysp); put64(r + 4, xp); put64(r + 6, yp);
            put64(r + 8, dX); put64(r + 10, dY); put64(r + 12, ka);
        }
    }
}

// What the game puts on each layer (measured over the 65 renderer states and the window runs' frames, docs/SGL_PATH.md 9.17): NBG0 the pictures
// (battle sky, event scenes, portraits, the SEGA logo), NBG1 the window panels and their text (X003's cells), NBG2 the system error text,
// NBG3 nothing seen, RBG0 the ground and the event rooms' backgrounds. Filtering is for NBG0 and RBG0; the cell layers' text and windows stay sharp.
uint32_t vdp2_filter_layers(const std::vector<uint32_t> &fc)
{
    (void)fc;
    const char *e = getenv("VDPGPU_FLT");     // test hook (comparisons): the layer mask, hex; 1F = every layer (the behaviour before r23)
    return e ? (uint32_t)strtoul(e, nullptr, 16) & 0x1F : 0x11u;
}

}  // namespace vdpgpu
