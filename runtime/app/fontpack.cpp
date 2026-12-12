// The smooth text fonts: see fontpack.h.
#include "fontpack.h"
#include "../video/hd/png.h"
#include <algorithm>
#include <cmath>
#include <cstdio>
#include <cstring>
#include <fstream>
#include <sstream>
#include <unordered_map>
#include <unordered_set>
#include <vector>

namespace fontpk {

namespace {

struct Glyph { uint32_t cell; uint32_t text, shadow; };     // (colours: R | G << 8 | B << 16 | A << 24, as tex_resolve)

struct Pack {
    bool loaded = false;
    int style = 0, scale = 4, cw = 64, ch = 56, cols = 32;
    std::unordered_map<uint64_t, uint32_t> cell;            // glyph key -> cell
    hd::Image atlas;
    std::unordered_map<uint64_t, Glyph> seen;               // texture key -> the glyph and its colours
    std::unordered_set<uint64_t> no;                        // texture keys that are no glyph of the pack
    std::vector<uint32_t> img;                              // the last image made (image())
    Stats st;
} P;

const float FAINT = 7.0f / 32.0f;                           // fontlib.FAINT: the faint layers' strength

uint16_t be16(const uint8_t *p) { return (uint16_t)(p[0] << 8 | p[1]); }

const char *const PNG[STYLES] = {nullptr, "/font_d.png", "/font_b.png", "/font_ja.png", "/font_jd.png", "/font_jb.png"};
const char *const NAME[STYLES] = {"Original", "Smooth", "Smooth pixel", "SF3 Japanese", "SF3 Japanese, Smooth", "SF3 Japanese, Smooth pixel"};

}  // namespace

const char *style_name(int style) { return NAME[std::clamp(style, 0, STYLES - 1)]; }

bool has(const std::string &dir, int style)
{
    if (style == 0) return true;
    return style > 0 && style < STYLES && !dir.empty() && std::ifstream(dir + PNG[style], std::ios::binary).good();
}

uint64_t glyph_key(const uint8_t *tex)
{
    uint64_t h = 0xCBF29CE484222325ull;
    for (int r = 0; r < 14; r++) {
        uint16_t w[4];
        for (int i = 0; i < 4; i++) w[i] = be16(tex + r * 8 + 2 * i);
        if (w[0] == 0xFFFF || w[1] == 0xFFFF || w[2] == 0xFFFF) w[3] = 0;     // (left from the glyph before: X003 skips it)
        for (int i = 0; i < 4; i++) {
            const uint8_t b[2] = {(uint8_t)(w[i] >> 8), (uint8_t)w[i]};
            for (uint8_t x : b) h = (h ^ x) * 0x100000001B3ull;
        }
    }
    return h;
}

bool load(const std::string &dir, int style, std::string &err)
{
    unload();
    if (style < 1 || style >= STYLES) { err = "no font of the pack chosen"; return false; }
    if (style > 2 && !has(dir, style)) { err = "no Japanese English font in this install (it is made when a Japanese disc is linked)"; return false; }
    std::ifstream f(dir + "/index.txt");
    if (!f) { err = "no font pack at " + dir + " (run the installer again to make it)"; return false; }
    std::string line;
    if (!std::getline(f, line) || line.rfind("sf3pc-fontpack 1", 0) != 0) { err = dir + "/index.txt is not a font pack of this program"; return false; }
    while (std::getline(f, line)) {
        std::istringstream ls(line);
        std::string a;
        ls >> a;
        if (a == "scale") ls >> P.scale;
        else if (a == "cell") ls >> P.cw >> P.ch;
        else if (a == "cols") ls >> P.cols;
        else if (a.size() == 16) {
            uint32_t c = 0;
            ls >> c;
            P.cell[std::stoull(a, nullptr, 16)] = c;
        }
    }
    std::string png = dir + PNG[style];
    if (!hd::png_read(png, P.atlas, err)) { P.cell.clear(); err = png + ": " + err; return false; }
    if (P.scale < 1 || P.cw != 16 * P.scale || P.ch != 14 * P.scale || P.cols < 1
        || P.atlas.w < (uint32_t)(P.cols * P.cw) || P.atlas.h < (uint32_t)(((P.cell.size() + P.cols - 1) / P.cols) * P.ch)) {
        P.cell.clear(); P.atlas = hd::Image();
        err = dir + ": the index and the picture do not agree";
        return false;
    }
    P.style = style;
    P.loaded = true;
    P.st.cells = P.cell.size();
    return true;
}

void unload() { P = Pack(); }
bool on() { return P.loaded; }
int style() { return P.loaded ? P.style : 0; }
Stats stats() { return P.st; }

bool bind(const uint8_t *cmd, const uint8_t *vram, const uint8_t *cram, const scene::TexCfg &cfg, uint64_t key)
{
    if (!P.loaded || !key) return false;
    if (P.seen.count(key)) return true;
    if (P.no.count(key)) return false;
    P.st.asked++;
    uint16_t pmod = be16(cmd + 4), colr = be16(cmd + 6), srca = be16(cmd + 8), size = be16(cmd + 10);
    bool glyph = false;
    Glyph g{};
    // X003's glyph: colour mode 1 (look-up table), 16 x 14 dots
    if (((pmod >> 3) & 7) == 1 && ((size >> 8) & 0x3F) * 8 == 16 && (size & 0xFF) == 14 && (uint32_t)srca * 8 + 112 <= 0x80000) {
        auto it = P.cell.find(glyph_key(vram + (uint32_t)srca * 8));
        if (it != P.cell.end() && (uint32_t)colr * 8 + 32 <= 0x80000) {
            const uint8_t *lut = vram + (uint32_t)colr * 8;
            g.cell = it->second;
            g.text = scene::tex_resolve(be16(lut + 2), cram, cfg);       // dot value 1: the text
            g.shadow = scene::tex_resolve(be16(lut + 6), cram, cfg);     // dot value 3: the shadow
            glyph = true;
        }
    }
    if (!glyph) {
        if (P.no.size() > 200000) P.no.clear();
        P.no.insert(key);
        return false;
    }
    if (P.seen.size() > 200000) P.seen.clear();
    P.seen[key] = g;
    P.st.glyphs++;
    return true;
}

bool image(uint64_t key, vdpgpu::HdTexture &out)
{
    auto it = P.seen.find(key);
    if (!P.loaded || it == P.seen.end()) return false;
    const Glyph &g = it->second;
    const int cw = P.cw, ch = P.ch;
    const uint32_t x0 = (g.cell % P.cols) * cw, y0 = (g.cell / P.cols) * ch;
    if (x0 + cw > P.atlas.w || y0 + ch > P.atlas.h) return false;
    P.img.assign((size_t)cw * ch, 0);
    const float tc[3] = {(float)(g.text & 255), (float)(g.text >> 8 & 255), (float)(g.text >> 16 & 255)};
    const float sc[3] = {(float)(g.shadow & 255), (float)(g.shadow >> 8 & 255), (float)(g.shadow >> 16 & 255)};
    for (int y = 0; y < ch; y++)
        for (int x = 0; x < cw; x++) {
            uint32_t a = P.atlas.rgba[(size_t)(y0 + y) * P.atlas.w + x0 + x];
            // fontlib.composite's order (premultiplied here): the shadow's faint edge, the shadow, the text's faint edge, the text
            const float L[4][2] = {{(float)(a >> 24) / 255.0f * FAINT, 1}, {(float)(a >> 16 & 255) / 255.0f, 1},
                                   {(float)(a >> 8 & 255) / 255.0f * FAINT, 0}, {(float)(a & 255) / 255.0f, 0}};
            float c[3] = {0, 0, 0}, al = 0;
            for (auto &l : L) {
                const float *col = l[1] != 0 ? sc : tc, k = l[0];
                for (int i = 0; i < 3; i++) c[i] = c[i] * (1 - k) + col[i] * k;
                al = al * (1 - k) + k;
            }
            uint32_t px = 0;
            if (al > 0.0f) {
                for (int i = 0; i < 3; i++) px |= (uint32_t)std::clamp(std::lround(c[i] / al), 0L, 255L) << (8 * i);
                px |= (uint32_t)std::clamp(std::lround(al * 255.0f), 0L, 255L) << 24;
            }
            P.img[(size_t)y * cw + x] = px;
        }
    out.w = (uint32_t)cw; out.h = (uint32_t)ch; out.scale = (uint32_t)P.scale; out.levels = 1;
    out.rgba = P.img.data();
    out.flags = HDT_ALPHA;
    P.st.made++;
    return true;
}

}  // namespace fontpk
