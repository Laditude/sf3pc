// The PC's in-game menu: see menu.h.
#include <vector>
#include "menu.h"
#include "../video/hd/png.h"
#include <algorithm>
#include <cmath>
#include <fstream>
#include <sstream>

namespace menu {

namespace {

struct Font {
    bool ok = false;
    int scale = 4, cw = 64, ch = 56, cols = 32;
    int width[256] = {}, cell[256];
    hd::Image atlas;
} F;

const float FAINT = 7.0f / 32.0f;              // fontlib.FAINT
const int DOT = 2;                              // canvas pixels a dot of the game's picture
const int ROW = 16 * DOT;                       // a row: 16 dots (the game's text is 14 high)

struct Rgb { float r, g, b; };
const Rgb WHITE = {1, 1, 1}, CHOSEN = {1.0f, 0.9f, 0.45f}, GREY = {0.55f, 0.55f, 0.6f}, SOFT = {0.75f, 0.8f, 0.92f}, BLACK = {0, 0, 0};

// the canvas: premultiplied colour and coverage, floats
struct Canvas {
    int w = 0, h = 0;
    std::vector<float> px;                      // r, g, b, a
    void over(int x, int y, Rgb c, float k)
    {
        if (x < 0 || y < 0 || x >= w || y >= h || k <= 0) return;
        float *p = &px[((size_t)y * w + x) * 4];
        p[0] = p[0] * (1 - k) + c.r * k; p[1] = p[1] * (1 - k) + c.g * k; p[2] = p[2] * (1 - k) + c.b * k; p[3] = p[3] * (1 - k) + k;
    }
    void rect(int x0, int y0, int x1, int y1, Rgb c, float k)
    {
        for (int y = std::max(0, y0); y < std::min(h, y1); y++)
            for (int x = std::max(0, x0); x < std::min(w, x1); x++) over(x, y, c, k);
    }
};

// a character's glyph: ASCII, and the font's own symbols 0x80-0x84 (fontlib.SYM: star, down, up, left, right); '<' and '>' are not
// in this font (a blank and a note): the menu writes its arrows with 0x83 / 0x84
const char LARR[] = "\x83", RARR[] = "\x84";
int code_of(unsigned char ch) { return ch < 32 || (ch > 126 && ch > 0x84) || ch == '<' || ch == '>' || F.width[ch] == 0 ? '?' : ch; }

int text_w(const std::string &s)
{
    int n = 0;
    for (unsigned char c : s) n += F.width[code_of(c)];
    return n * DOT;
}

// a line of text, its top left at (x, y): the glyphs' four layers gathered (max) first, then laid on, so one glyph's shadow never
// covers the glyph before (fontlib.draw_text)
void text(Canvas &cv, int x, int y, const std::string &s, Rgb col)
{
    if (!F.ok || s.empty()) return;
    const int gw = 16 * DOT + 4 * DOT, gh = 14 * DOT, W = text_w(s) + gw;
    const int sub = F.scale / DOT;              // atlas pixels a canvas pixel, each way
    std::vector<float> L((size_t)W * gh * 4, 0.0f);
    int pen = 0;
    for (unsigned char c0 : s) {
        int c = code_of(c0);
        if (F.cell[c] >= 0 && sub >= 1) {
            int ax = (F.cell[c] % F.cols) * F.cw, ay = (F.cell[c] / F.cols) * F.ch;
            for (int yy = 0; yy < gh; yy++)
                for (int xx = 0; xx < 16 * DOT && pen + xx < W; xx++) {
                    float acc[4] = {0, 0, 0, 0};
                    for (int sy = 0; sy < sub; sy++)
                        for (int sx = 0; sx < sub; sx++) {
                            uint32_t ax2 = ax + xx * sub + sx, ay2 = ay + yy * sub + sy;
                            if (ax2 >= F.atlas.w || ay2 >= F.atlas.h) continue;
                            uint32_t v = F.atlas.rgba[(size_t)ay2 * F.atlas.w + ax2];
                            for (int k = 0; k < 4; k++) acc[k] += (float)((v >> (8 * k)) & 255);
                        }
                    float *p = &L[((size_t)yy * W + pen + xx) * 4];
                    for (int k = 0; k < 4; k++) p[k] = std::max(p[k], acc[k] / (255.0f * sub * sub));
                }
        }
        pen += F.width[c] * DOT;
    }
    for (int yy = 0; yy < gh; yy++)
        for (int xx = 0; xx < W; xx++) {
            const float *p = &L[((size_t)yy * W + xx) * 4];
            if (p[0] + p[1] + p[2] + p[3] <= 0) continue;
            cv.over(x + xx, y + yy, BLACK, p[3] * FAINT);
            cv.over(x + xx, y + yy, BLACK, p[2]);
            cv.over(x + xx, y + yy, col, p[1] * FAINT);
            cv.over(x + xx, y + yy, col, p[0]);
        }
}

}  // namespace

bool font_load(const std::string &dir, std::string &err)
{
    F = Font();
    std::fill(std::begin(F.cell), std::end(F.cell), -1);
    std::ifstream f(dir + "/index.txt");
    if (!f) { err = "no font pack at " + dir; return false; }
    std::string line;
    int chars = 0;
    while (std::getline(f, line)) {
        std::istringstream ls(line);
        std::string a;
        ls >> a;
        if (a == "scale") ls >> F.scale;
        else if (a == "cell") ls >> F.cw >> F.ch;
        else if (a == "cols") ls >> F.cols;
        else if (a == "chr") {
            int c = -1, w = 0, cell = -1;
            ls >> c >> w >> cell;
            if (c >= 32 && c < 256) { F.width[c] = std::clamp(w, 0, 16); F.cell[c] = cell; chars++; }
        }
    }
    if (!chars) { err = dir + "/index.txt has no character map (an older pack: run the installer again)"; return false; }
    if (F.scale < DOT || F.scale % DOT || F.cols < 1) { err = dir + ": a pack scale the menu cannot draw"; return false; }
    if (!hd::png_read(dir + "/font_d.png", F.atlas, err)) return false;
    F.ok = true;
    return true;
}

bool font_ok() { return F.ok; }

bool Menu::act(Action a)
{
    if (stack.empty()) return false;
    if (prompt.on) {                                     // the question first: Left / Right choose, Enter answers, Esc is No
        if (a == LEFT || a == RIGHT || a == UP || a == DOWN) prompt.yes = !prompt.yes;
        else if (a == OK || a == BACK) {
            prompt.on = false;
            if (a == OK && prompt.yes && prompt.act) { auto f = prompt.act; f(); }
        }
        return !stack.empty();
    }
    Page &p = pages[stack.back()];
    int n = (int)p.items.size();
    auto usable = [&](int i) { const Item &it = p.items[i]; return !it.enabled || it.enabled(); };
    switch (a) {
    case UP: case DOWN:
        for (int k = 1; k <= n; k++) {
            int i = ((p.sel + (a == UP ? -k : k)) % n + n) % n;
            if (usable(i) || k == n) { p.sel = i; break; }
        }
        status.clear();
        break;
    case LEFT: case RIGHT: case OK: {
        if (!n) break;
        Item &it = p.items[p.sel];
        if (!usable(p.sel)) break;
        if (a == OK && it.page >= 0 && it.page < (int)pages.size()) {
            stack.push_back(it.page);
            pages[it.page].sel = pages[it.page].top = 0;
            status.clear();
            if (pages[it.page].enter) pages[it.page].enter();
        } else if (it.change && (a == OK || !it.enter_only)) {
            prev_status = status;               // (the row may read it: menu.h)
            status.clear();
            it.change(a == LEFT ? -1 : a == RIGHT ? 1 : 0);
        }
        break;
    }
    case BACK:
        if (stack.size() == 1) leave();
        else { stack.pop_back(); status.clear(); }
        break;
    case ERASE:
        if (n && p.items[p.sel].erase) { status.clear(); auto f = p.items[p.sel].erase; f(); }
        break;
    }
    return !stack.empty();
}

bool Menu::leave()
{
    if (reload_needed && !reload_told) { reload_told = true; status = reload_note; return false; }
    reload_needed = reload_told = false;
    stack.clear();
    return true;
}

void draw(Menu &m, std::vector<uint32_t> &out, int w, int h)
{
    Canvas cv;
    cv.w = w; cv.h = h;
    cv.px.assign((size_t)w * h * 4, 0.0f);
    cv.rect(0, 0, w, h, BLACK, 0.45f);                       // the game, dimmed
    if (m.is_open()) {
        Page &p = m.pages[m.stack.back()];
        const int x0 = w / 14, x1 = w - w / 14, y0 = h / 16, y1 = h - h / 16;
        const Rgb panel = {0.06f, 0.09f, 0.28f}, edge = {0.78f, 0.8f, 0.92f};
        cv.rect(x0, y0, x1, y1, panel, 0.9f);
        cv.rect(x0, y0, x1, y0 + DOT, edge, 1); cv.rect(x0, y1 - DOT, x1, y1, edge, 1);
        cv.rect(x0, y0, x0 + DOT, y1, edge, 1); cv.rect(x1 - DOT, y0, x1, y1, edge, 1);
        const int pad = 8 * DOT;
        // the rows' count and the first row shown, before the title: the title line's room depends on the "more above" arrow
        const int ry0 = y0 + 8 * DOT + ROW, foot = 3 * ROW + 6 * DOT, rows = std::max(1, (y1 - foot - ry0) / ROW);
        if (p.sel < p.top) p.top = p.sel;
        if (p.sel >= p.top + rows) p.top = p.sel - rows + 1;
        // the title, its pages' path
        // (18 Dec 2026, R9: seen on the Difficulty page in a battle, "Menu > Game > Difficu" under "Battle 2 Turn 1") the right end
        // of the title line holds the "more above" arrow (when rows are hidden above) and left of it the play header; the path is
        // fitted into what is left: its first pages give way to "..." from the left, and a last page still too wide is cut with "..."
        const bool above = p.top > 0;
        const int arrow_w = above ? text_w("\x82") + 2 * DOT : 0;
        std::string head = m.header ? m.header() : std::string();
        const int head_x = x1 - pad - arrow_w - (head.empty() ? 0 : text_w(head));
        const int tmax = (head.empty() ? x1 - pad - arrow_w : head_x - 4 * DOT) - (x0 + pad);
        const std::string sep = std::string("  ") + RARR + "  ";
        std::string title;
        for (size_t first = 0; first < m.stack.size(); first++) {
            title = first ? std::string("...") + sep : std::string();
            for (size_t k = first; k < m.stack.size(); k++) title += (k > first ? sep : std::string()) + m.pages[m.stack[k]].title;
            if (text_w(title) <= tmax) break;
        }
        if (text_w(title) > tmax) {
            while (!title.empty() && text_w(title + "...") > tmax) title.pop_back();
            title += "...";
        }
        text(cv, x0 + pad, y0 + 5 * DOT, title, SOFT);
        if (!head.empty()) text(cv, head_x, y0 + 5 * DOT, head, CHOSEN);
        cv.rect(x0 + pad, y0 + 5 * DOT + ROW, x1 - pad, y0 + 5 * DOT + ROW + DOT / 2 + 1, edge, 0.5f);
        // the rows
        std::string cut_name;                       // the chosen row's label in full when its row cuts it (the foot shows it)
        for (int r = 0; r < rows && p.top + r < (int)p.items.size(); r++) {
            int i = p.top + r, y = ry0 + r * ROW;
            Item &it = p.items[i];
            bool on = !it.enabled || it.enabled(), chosen = i == p.sel;
            if (chosen) cv.rect(x0 + pad - 3 * DOT, y - DOT, x1 - pad + 3 * DOT, y + ROW - DOT, {0.3f, 0.42f, 0.85f}, 0.55f);
            Rgb c = !on ? GREY : chosen ? CHOSEN : WHITE;
            std::string v;
            if (it.value) {
                v = it.value();
                // a value's closing bracket ("Original width (stretched on 16:9)") goes when the row has no room for it, before
                // the label is cut (12 Dec 2026: the row read "Wide...")
                size_t br = v.rfind(" (");
                if (br != std::string::npos && br && v.back() == ')' &&
                    text_w(it.label) + text_w(v) + text_w(std::string(LARR) + "  " + RARR) + 6 * DOT > x1 - x0 - 2 * pad) v.resize(br);
                if (chosen && on && it.change && !it.enter_only) v = std::string(LARR) + " " + v + " " + RARR;
            }
            // (the save lists) the icon: a box with its letter (placeholders: the game's own icons, and the PC's the owner
            // draws, are to come)
            int lx = x0 + pad;
            if (it.icon) {
                static const Rgb ic[4] = {{0, 0, 0}, {0.45f, 0.9f, 0.5f}, {0.35f, 0.6f, 1.0f}, {1.0f, 0.62f, 0.25f}};
                static const char *il[4] = {"", "P", "I", "C"};
                int k = it.icon & 3, iy = y + DOT;
                Rgb col = on ? ic[k] : Rgb{ic[k].r * 0.55f, ic[k].g * 0.55f, ic[k].b * 0.55f};
                cv.rect(lx, iy, lx + 12 * DOT, iy + 12 * DOT, BLACK, 0.6f);
                cv.rect(lx + DOT, iy + DOT, lx + 11 * DOT, iy + 11 * DOT, col, 0.95f);
                text(cv, lx + (12 * DOT - text_w(il[k])) / 2, iy - DOT, il[k], BLACK);
                lx += 16 * DOT;
            }
            // the label, cut to leave the value (and the middle column) its room (and a gap)
            std::string lab = it.label + (it.page >= 0 ? std::string("  ") + RARR : std::string());
            const int midx = x0 + pad + 92 * DOT;
            int right = !it.mid.empty() ? midx - 4 * DOT : x1 - pad - (v.empty() ? 0 : text_w(v) + 6 * DOT);
            int room = right - lx;
            if (text_w(lab) > room) {
                while (lab.size() > 1 && text_w(lab + "...") > room) lab.pop_back();
                lab += "...";
                if (chosen) cut_name = it.label;
            }
            text(cv, lx, y + DOT, lab, c);
            if (!it.mid.empty()) {
                std::string mid = it.mid;
                int mroom = x1 - pad - (v.empty() ? 0 : text_w(v) + 6 * DOT) - midx;
                if (text_w(mid) > mroom) {
                    while (mid.size() > 1 && text_w(mid + "...") > mroom) mid.pop_back();
                    mid += "...";
                }
                text(cv, midx, y + DOT, mid, c);
            }
            if (!v.empty()) text(cv, x1 - pad - text_w(v), y + DOT, v, c);
        }
        if (p.top > 0) text(cv, x1 - pad - text_w("\x82"), ry0 - ROW + DOT, "\x82", SOFT);
        const bool more = p.top + rows < (int)p.items.size();
        if (more) text(cv, x1 - pad - text_w("\x81"), ry0 + rows * ROW, "\x81", SOFT);   // more below
        // the foot: the status line or the chosen row's note, and the keys
        const int fy = y1 - foot + 2 * DOT;
        cv.rect(x0 + pad, fy - 2 * DOT, x1 - pad, fy - 2 * DOT + DOT / 2 + 1, edge, 0.5f);
        std::string note = !m.status.empty() ? m.status : p.items.empty() ? "" : p.items[p.sel].note;
        // the note broken at spaces to the panel's width (a word wider than it is cut). (17 Dec 2026, R8's Escape-menu check) the
        // "more below" arrow sits at the right end of the foot's first line: while it shows, that line stops short of it
        const int wmax = x1 - x0 - 2 * pad, wmax1 = more ? wmax - text_w("\x81") - 2 * DOT : wmax;
        auto wrap = [&](const std::string &s) {
            std::vector<std::string> ls(1);
            for (size_t a = 0; a < s.size();) {
                size_t b = s.find(' ', a);
                if (b == std::string::npos) b = s.size();
                std::string word = s.substr(a, b - a), cand = ls.back().empty() ? word : ls.back() + " " + word;
                if (text_w(cand) <= (ls.size() == 1 ? wmax1 : wmax) || ls.back().empty()) ls.back() = cand;
                else ls.push_back(word);
                a = b + 1;
            }
            return ls;
        };
        std::vector<std::string> lines;
        // (15 Dec 2026, R5's "found, not fixed": five Game rows read "Sound driver: command 10 and the ..." and the like) a chosen
        // row whose label its row cuts: the foot's note starts with the label in full. (R6's acceptance check, the owner's AC2 C)
        // when the label and the note don't fit the two lines together, the label in full alone: the note is left out
        if (m.status.empty() && !cut_name.empty()) {
            lines = wrap(cut_name + (note.empty() ? std::string() : ". " + note));
            if (lines.size() > 2) lines = wrap(cut_name);
        } else lines = wrap(note);
        // two lines at most
        if (lines.size() > 2) { lines.resize(2); lines[1] += "..."; }
        for (size_t k = 0; k < lines.size(); k++) {
            // (a line too wide is cut before its "...": the dots stay)
            const int lim = k == 0 ? wmax1 : wmax;
            const bool dots = lines[k].size() > 3 && lines[k].compare(lines[k].size() - 3, 3, "...") == 0;
            if (dots && text_w(lines[k]) > lim) {
                lines[k].resize(lines[k].size() - 3);
                while (lines[k].size() > 1 && text_w(lines[k] + "...") > lim) lines[k].pop_back();
                lines[k] += "...";
            }
            while (lines[k].size() > 1 && text_w(lines[k]) > lim) lines[k].pop_back();
            text(cv, x0 + pad, fy + (int)k * ROW, lines[k], !m.status.empty() ? CHOSEN : SOFT);
        }
        std::string keys = !p.keys.empty() ? p.keys :
                           std::string("Enter: choose  ") + LARR + RARR + ": change  Esc: " + (m.stack.size() > 1 ? "back" : "close");
        text(cv, x0 + pad, fy + 2 * ROW, keys, GREY);
        // the question over the page (the save lists): its two lines, Yes and No
        if (m.prompt.on) {
            const int bw = std::min(230 * DOT, x1 - x0 - 4 * DOT), bh = 3 * ROW + 10 * DOT, bx = (w - bw) / 2, by = (h - bh) / 2;
            cv.rect(bx, by, bx + bw, by + bh, {0.04f, 0.06f, 0.2f}, 0.96f);
            cv.rect(bx, by, bx + bw, by + DOT, edge, 1); cv.rect(bx, by + bh - DOT, bx + bw, by + bh, edge, 1);
            cv.rect(bx, by, bx + DOT, by + bh, edge, 1); cv.rect(bx + bw - DOT, by, bx + bw, by + bh, edge, 1);
            text(cv, bx + 8 * DOT, by + 5 * DOT, m.prompt.question, WHITE);
            text(cv, bx + 8 * DOT, by + 5 * DOT + ROW, m.prompt.line, SOFT);
            const int yy = by + 5 * DOT + 2 * ROW, xy = bx + 60 * DOT, xn = bx + 150 * DOT;
            int sx = m.prompt.yes ? xy : xn;
            cv.rect(sx - 3 * DOT, yy - DOT, sx + text_w(m.prompt.yes ? "Yes" : "No") + 3 * DOT, yy + ROW - 3 * DOT, {0.3f, 0.42f, 0.85f}, 0.55f);
            text(cv, xy, yy, "Yes", m.prompt.yes ? CHOSEN : WHITE);
            text(cv, xn, yy, "No", m.prompt.yes ? WHITE : CHOSEN);
        }
    }
    out.resize((size_t)w * h);
    for (size_t i = 0; i < out.size(); i++) {
        const float *p = &cv.px[i * 4];
        uint32_t v = 0;
        for (int k = 0; k < 4; k++) v |= (uint32_t)std::clamp((int)std::lround(p[k] * 255.0f), 0, 255) << (8 * k);
        out[i] = v;
    }
}

}  // namespace menu
