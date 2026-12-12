// Item descriptions (OPT_WEAPON_TEXT: 0 as translated, 1 shortened with the curse icon, 2 shortened with the purple name) on the PC, as a
// row that applies at once (12 Dec 2026; docs/INSTALL.md "The item texts").
//
// An install's text banks are made once, with the edition's form of the items' descriptions and names (SF3Sync tools/text/item_text.py).
// The other forms are in INSTALL/banks/itemtext.txt, which the installer writes beside them from the same run (item_text.py alt_lines):
//     D|N ITEM AS_IS CURSE_ICON PURPLE CURSE_ICON_NO_ICONS PURPLE_NO_ICONS      the codes in hex, 4 digits each; '=' as AS_IS, '-' none
// When X003 opens a message (x003_open, x003_open2: SF3Sync decomp/s3/x003.c) it asks sf3_pc_item_text. A description (0x3A6 + item) or a
// name (0x51C + item) is decoded from the bank in use, looked up by its item and its codes (whatever form the bank holds), and the codes of
// the form the switch asks for go into a buffer the game's C can read (PC_ITEMTEXT_AT), which X003 reads as it reads an appended item's own
// text. A text the table does not have, or one already in the form asked for, is read from the bank as ever (0 returned).
//
// No file (an install made before it, Scenario 3 alone): every text stays the bank's. The launcher says so when a profile asks for another
// form (tools/installer/pcapp/core.py).
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <sstream>
#include <string>
#include <unordered_map>
#include <vector>
#include "sat.h"
#include "addrplan.h"

namespace {
const u32 DESC = 0x3A6, NAME = 0x51C, ITEMS = 300;
const u32 BANK = 0x00200000, ICON_MAGIC = 0x454C4943;               // the text bank; 'ELIC' (decomp/include/text_icons.h)
const size_t BUF_CODES = PC_ITEMTEXT_SIZE / 2 / 2;                  // a decoder's buffer, in codes
const int FORMS = 5;                                                // the file's columns
typedef std::u16string Codes;
std::vector<std::vector<Codes>> g_rec[2];                           // [name][item]: FORMS texts a record, one record after another
size_t g_lines;
u64 g_swapped;

bool hex_codes(const std::string &s, Codes &out)
{
    out.clear();
    if (s == "-") return true;
    if (s.empty() || s.size() % 4) return false;
    for (size_t i = 0; i < s.size(); i += 4) {
        u32 v = 0;
        for (size_t k = i; k < i + 4; k++) {
            char c = s[k];
            int d = c >= '0' && c <= '9' ? c - '0' : c >= 'A' && c <= 'F' ? c - 'A' + 10 : -1;
            if (d < 0) return false;
            v = v << 4 | (u32)d;
        }
        if (!v) return false;                                       // (0 ends a message)
        out.push_back((char16_t)v);
    }
    return out.size() < BUF_CODES;
}

// message MSG of the bank at 0x00200000, as X003 decodes it (x003_open2, x003_huff2); false: no such message, or a bank that does not decode
bool bank_message(u32 msg, Codes &out)
{
    auto in = [](u32 a) { return a - BANK < 0x100000; };            // (work RAM-L: the bank and all it points at)
    out.clear();
    u32 blocks = rd32(BANK + 0x24), trees = rd32(BANK + 0x18);
    if (!in(blocks) || !in(trees)) return false;
    u32 p = rd32(blocks + msg / 256 * 4);
    for (u32 i = 0; i < msg % 256; i++) {
        if (!in(p)) return false;
        p += rd8(p) + 1u;
    }
    p++;
    u32 smask = 0x80, prev = 0, code = 0;
    for (size_t n = 0; n < 2 * BUF_CODES; n++) {
        u32 t = trees + prev * 8;
        if (!in(t) || !in(p)) return false;
        u32 leaves = rd32(t), tree = rd32(t + 4), tmask = 0x80, leaf = 0;
        if (!in(leaves) || !in(tree)) return false;
        auto tbit = [&] {
            bool b = rd8(tree) & tmask;
            if (!(tmask >>= 1)) { tree++; tmask = 0x80; }
            return b;
        };
        while (!tbit()) {
            if (!in(tree)) return false;
            bool right = rd8(p) & smask;
            if (!(smask >>= 1)) { p++; smask = 0x80; }
            if (!right) continue;
            for (int depth = 0; depth >= 0;) {                      // the left subtree skipped, its leaves counted
                if (!in(tree)) return false;
                if (tbit()) { leaf++; depth--; } else depth++;
            }
        }
        prev = rd8(leaves + leaf);
        if (!(n & 1)) { code = prev; continue; }
        code = code << 8 | prev;
        if (!code) return true;
        out.push_back((char16_t)code);
    }
    return false;
}
}

// at the start, after the disc is open: INSTALL/banks/itemtext.txt, or FILE_ARG (--item-text: tests)
void itx_init(const char *file_arg)
{
    namespace fs = std::filesystem;
    g_rec[0].clear(); g_rec[1].clear(); g_lines = 0;
    std::string path = file_arg ? file_arg : "";
    if (path.empty() && !g_folder_dir.empty()) {                    // (the folder in use: INSTALL/banks, a profile's own INSTALL/banks-<profile>, INSTALL/S3)
        fs::path p = fs::path(g_folder_dir).lexically_normal();
        if (p.filename().empty()) p = p.parent_path();
        path = (p.parent_path() / "banks" / "itemtext.txt").string();
    }
    if (path.empty()) return;
    std::ifstream f(path);
    if (!f) return;
    std::string line;
    auto bad = [&](const char *why) {
        fprintf(stderr, "sf3pc: %s: %s: the items keep the install's texts\n", path.c_str(), why);
        g_rec[0].clear(); g_rec[1].clear(); g_lines = 0;
    };
    if (!std::getline(f, line) || line.rfind("sf3-itemtext 1", 0) != 0) return bad("not an item text table of this program");
    g_rec[0].resize(ITEMS); g_rec[1].resize(ITEMS);
    while (std::getline(f, line)) {
        std::istringstream ls(line);
        std::string kind, t[FORMS];
        u32 item = ITEMS;
        if (!(ls >> kind)) continue;
        ls >> item;
        for (auto &x : t) ls >> x;
        if (!ls || item >= ITEMS || (kind != "D" && kind != "N")) return bad("a damaged line");
        Codes c[FORMS];
        for (int k = 0; k < FORMS; k++) {
            if (k && t[k] == "=") c[k] = c[0];
            else if (!hex_codes(t[k], c[k])) return bad("a damaged line");
        }
        auto &r = g_rec[kind == "N"][item];
        r.insert(r.end(), c, c + FORMS);
        g_lines++;
    }
}

size_t itx_lines(void) { return g_lines; }
u64 itx_swapped(void) { return g_swapped; }

extern "C" u32 sf3_pc_item_text(s32 msg, s32 mode, s32 dec)
{
    if (!g_lines || dec < 0 || dec > 1 || mode < 0 || mode > 2) return 0;
    bool name = (u32)msg - NAME < ITEMS;
    if (!name && (u32)msg - DESC >= ITEMS) return 0;
    const auto &rec = g_rec[name][(u32)msg - (name ? NAME : DESC)];
    if (rec.empty() || !mem_mapped(PC_ITEMTEXT_AT)) return 0;
    Codes now;
    if (!bank_message((u32)msg, now)) return 0;
    u32 kanji = rd32(BANK + 0x0C);
    bool icons = kanji - BANK < 0x100000 && rd32(kanji) == ICON_MAGIC;
    int form = mode == 0 ? 0 : mode + (icons ? 0 : 2);
    for (size_t r = 0; r < rec.size(); r += FORMS)
        for (int k = 0; k < FORMS; k++) {
            if (rec[r + k] != now) continue;
            const Codes &want = rec[r + form];
            if (want == now) return 0;
            u32 at = PC_ITEMTEXT_AT + (u32)dec * PC_ITEMTEXT_SIZE / 2;
            for (size_t i = 0; i < want.size(); i++) wr16(at + (u32)i * 2, want[i]);
            wr16(at + (u32)want.size() * 2, 0);
            g_swapped++;
            return at;
        }
    return 0;
}
