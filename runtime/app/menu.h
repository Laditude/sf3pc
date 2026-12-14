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

enum Action { UP, DOWN, LEFT, RIGHT, OK, BACK, ERASE };     // (ERASE: Del, the save lists)

struct Item {
    std::string label;
    std::function<std::string()> value;       // the value shown on the right (empty function: none)
    std::function<void(int)> change;           // -1 Left, +1 Right, 0 Enter (empty: nothing to change)
    std::function<bool()> enabled;             // empty: always
    std::string note;                          // a line about the row, shown at the foot while it is chosen
    int page = -1;                             // Enter opens this page (the pages' index)
    // (13 Dec 2026, the save lists) an icon before the label (ICON_*), a second column (at a fixed place), what Del does
    int icon = 0;
    std::string mid{};
    std::function<void()> erase{};
    bool enter_only = false;                   // Enter alone works the row (its value has no arrows; Left / Right do nothing)
};
enum { ICON_NONE = 0, ICON_PC = 1, ICON_INTERNAL = 2, ICON_CART = 3 };   // a PC save, the game's in internal memory, on the cartridge

struct Page {
    std::string title;
    std::vector<Item> items;
    int sel = 0, top = 0;
    std::function<void()> enter;               // (the save lists) called as the page opens: its rows made afresh
    std::string keys;                          // the foot's keys line (empty: the usual)
};

// (the save lists) a question over the page: Yes / No (Left / Right), Enter answers, Esc is No
struct Prompt {
    bool on = false, yes = true;
    std::string question, line;
    std::function<void()> act;                 // Yes
};

struct Menu {
    std::vector<Page> pages;                    // pages[0]: the first
    std::vector<int> stack;                     // the pages opened, the last on top; empty: closed
    std::string status;                         // a line at the foot over the notes (e.g. what a change did)
    // (14 Dec 2026, R5) while a row's change runs: the status line as it was before the change cleared it, so a row can
    // ask "did my last press arm me?" (Quit the game's second Enter). Moving, Left/Right, Back and pages clear status
    // first, so they disarm it
    std::string prev_status;
    std::function<std::string()> header;        // (E1) the title bar's right end, e.g. "Battle 3  Turn 4" (empty: none)
    Prompt prompt;
    void ask(const std::string &q, const std::string &line, std::function<void()> act)
    {
        prompt.on = true; prompt.yes = true; prompt.question = q; prompt.line = line; prompt.act = std::move(act);
    }
    // (11 Dec 2026) a change that applies at the next load (class On load): leaving the menu says so once (reload_note), the
    // next leave closes it
    bool reload_needed = false, reload_told = false;
    std::string reload_note = "Some changes need a reload: save, then load that save. Back again to resume";
    bool is_open() const { return !stack.empty(); }
    void open() { stack.assign(1, 0); status.clear(); reload_told = false; prompt.on = false; for (auto &p : pages) p.sel = p.top = 0; }
    void close() { stack.clear(); prompt.on = false; }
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
