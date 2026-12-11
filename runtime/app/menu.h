// The PC's in-game menu (Escape; E1 / M2 / RP1b, 10-11 Dec 2026: the options the program can change safely during play, classes Live and
// On load): pages of rows, each a label, a value and what Left / Right / Enter do. The window (frontend.cpp) builds the pages, opens
// and closes the menu (the game paused meanwhile) and hands it the keys; this module keeps the place, and draws the menu into an
// image (premultiplied 0xAABBGGRR) the renderer lays over the picture (GpuRenderer::set_overlay). Its text is the game's own font,
// smooth, from the install's font pack (derived/fontpack, tools/installer/fontpack.py: font_d.png and index.txt's "chr" lines).
#pragma once
#include <cstdint>
#include <functional>
#include <string>
#include <vector>

namespace menu {

enum Action { UP, DOWN, LEFT, RIGHT, OK, BACK };

struct Item {
    std::string label;
    std::function<std::string()> value;       // the value shown on the right (empty function: none)
    std::function<void(int)> change;           // -1 Left, +1 Right, 0 Enter (empty: nothing to change)
    std::function<bool()> enabled;             // empty: always
    std::string note;                          // a line about the row, shown at the foot while it is chosen
    int page = -1;                             // Enter opens this page (the pages' index)
};

struct Page {
    std::string title;
    std::vector<Item> items;
    int sel = 0, top = 0;
};

struct Menu {
    std::vector<Page> pages;                    // pages[0]: the first
    std::vector<int> stack;                     // the pages opened, the last on top; empty: closed
    std::string status;                         // a line at the foot over the notes (e.g. what a change did)
    // (11 Dec 2026) a change that applies at the next load (class On load): leaving the menu says so once (reload_note), the
    // next leave closes it
    bool reload_needed = false, reload_told = false;
    std::string reload_note = "Some changes apply after a reload: save in the game, then load that save. Back again to resume";
    bool is_open() const { return !stack.empty(); }
    void open() { stack.assign(1, 0); status.clear(); reload_told = false; for (auto &p : pages) p.sel = p.top = 0; }
    void close() { stack.clear(); }
    // Resume / Back on the first page: false (the menu stays) when it first had to say a reload is needed
    bool leave();
    // a key: false when it closed the menu
    bool act(Action a);
};

// the font: the pack in DIR (index.txt's chr lines, font_d.png). false: none (the menu then draws its rows without text)
bool font_load(const std::string &dir, std::string &err);
bool font_ok();

// the menu as W x H pixels (premultiplied 0xAABBGGRR), its dots 2 x 2 pixels of the game's 1x picture
void draw(Menu &m, std::vector<uint32_t> &out, int w, int h);

}  // namespace menu
