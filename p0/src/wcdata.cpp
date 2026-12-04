// Weapon colours' tables from the install (docs/PC_NATIVE.md section 32, branch wcpc; tools/installer/wcdata.py).
//
// The game C of OPT_WEAPON_COLOURS (X014's wc_apply, decomp/include/weapon_colours.h) reads eight arrays (wc_hash ... wc_roles, wc_body;
// in the decomp's second layout three of them are struct wc_head's members, head_member below).
// The program holds them as zeros of the capacities the build compiled with (m3/build.py's stub header); the player's own tables, made
// by the installer from the player's disc into FOLDER/derived/weapon_colours.bin, are written over them here. X014's file is loaded
// again for each combat and a load puts the unit's C-defined data back to its initial bytes (dispatch.cpp unit_data_reset), so the
// bytes are written again after every reset (wc_data_fill, called from it).
//
// No file, a file of other capacities, or a damaged one: the tables stay zeros (the hook then finds no item and changes nothing); the
// reason is printed once when the switch WEAPON_COLOURS is on. No table is ever compiled into the program.
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <string>
#include <vector>
#include <filesystem>
#include "sat.h"
#include "units.h"

struct Sf3Opt { const char *name; int *v; int def; };                // (the build's opts.cpp; the switch is looked up by name: a decomp without it has no such variable)
extern "C" const Sf3Opt sf3_opt_table[];
extern "C" const int sf3_opt_count;

static bool wc_switch_on()
{
    for (int i = 0; i < sf3_opt_count; i++)
        if (!strcmp(sf3_opt_table[i].name, "WEAPON_COLOURS")) return *sf3_opt_table[i].v != 0;
    return false;
}

namespace {
std::vector<unsigned char> g_blob;              // the arrays, in the file's order, at their capacities (big-endian as the data region holds them)
std::vector<std::pair<u32, size_t>> g_at;       // each array's address in the data region and its size in bytes
std::string g_why;                              // why the tables are not in use ("" when they are, or when there is nothing to load)
bool g_have;

u32 crc32(const unsigned char *p, size_t n)
{
    static u32 t[256];
    if (!t[1])
        for (u32 i = 0; i < 256; i++) {
            u32 c = i;
            for (int k = 0; k < 8; k++) c = c & 1 ? 0xEDB88320u ^ (c >> 1) : c >> 1;
            t[i] = c;
        }
    u32 c = 0xFFFFFFFFu;
    for (size_t i = 0; i < n; i++) c = t[(c ^ p[i]) & 0xFF] ^ (c >> 8);
    return c ^ 0xFFFFFFFFu;
}

u32 be32(const unsigned char *p) { return (u32)p[0] << 24 | (u32)p[1] << 16 | (u32)p[2] << 8 | p[3]; }

// the arrays' names and element widths, in the file's order (tools/installer/wcdata.py ARRAYS)
const struct { const char *name; int w; } ARR[] = {{"wc_hash", 2}, {"wc_pal", 2}, {"wc_off", 2}, {"wc_idx", 1},
                                                   {"wc_t0", 1}, {"wc_items", 1}, {"wc_roles", 1}, {"wc_body", 2}};
const int NARR = 8;

u32 dsym(const char *name)
{
    for (int k = 0; k < pc_dsyms_n; k++)
        if (!strcmp(pc_dsyms[k].name, name)) return pc_dsyms[k].at;
    return 0;
}

// the decomp's second layout (weapon-colours-room, 5 Dec 2026): wc_hash, wc_idx and wc_t0 are members of struct wc_head {items, roles,
// pal, off: 4-byte pointers (ILP32); hash[WC_MODELS] u16; idx[WC_MODELS] u8; t0[WC_TEXN] u8}, WC_MODELS being the wc_hash cap
// (tools/installer/wcdata.py HEAD_AT). The four pointers are the program's own (the data's initial bytes) and are never written
u32 head_member(const char *name)
{
    u32 head = dsym("wc_head"), n = pc_wc_caps[0];
    if (!head) return 0;
    if (!strcmp(name, "wc_hash")) return head + 16;
    if (!strcmp(name, "wc_idx")) return head + 16 + 2 * n;
    if (!strcmp(name, "wc_t0")) return head + 16 + 3 * n;
    return 0;
}
}

// at the start, after the disc is open: reads FOLDER/derived/weapon_colours.bin (beside the install's disc folder). Always true: a table that
// cannot be used is not an error of the start (the feature is an option), only reported by wc_report
bool wc_init(const char *file_arg)
{
    g_have = false;
    g_why.clear();
    if (pc_wc_caps_n != NARR) return true;               // (a build without the hook: nothing to fill)
    std::string path = file_arg ? file_arg : "";
    if (path.empty() && !g_folder_dir.empty()) {
        namespace fs = std::filesystem;
        fs::path p = fs::path(g_folder_dir).lexically_normal();
        if (p.filename().empty()) p = p.parent_path();
        path = (p.parent_path() / "derived" / "weapon_colours.bin").string();
    }
    if (path.empty()) return true;
    FILE *f = fopen(path.c_str(), "rb");
    if (!f) { g_why = "this install has no derived/weapon_colours.bin (run the installer again to make it)"; return true; }
    std::vector<unsigned char> b;
    unsigned char buf[65536];
    size_t n;
    while ((n = fread(buf, 1, sizeof buf, f)) > 0) b.insert(b.end(), buf, buf + n);
    fclose(f);
    size_t head = 8 + 4 + 4 * NARR, need = head + 4;
    for (int i = 0; i < NARR; i++) need += (size_t)ARR[i].w * pc_wc_caps[i];
    if (b.size() < 12 || memcmp(b.data(), "SF3WCT01", 8)) { g_why = "derived/weapon_colours.bin is not a weapon colours file"; return true; }
    if (be32(&b[8]) != (u32)NARR) { g_why = "derived/weapon_colours.bin is from another program version (run the installer again)"; return true; }
    for (int i = 0; i < NARR; i++)
        if (b.size() < head || be32(&b[12 + 4 * i]) != pc_wc_caps[i]) {
            g_why = "derived/weapon_colours.bin does not fit this program's tables (run the installer again)";
            return true;
        }
    if (b.size() != need) { g_why = "derived/weapon_colours.bin has the wrong size"; return true; }
    if (crc32(b.data(), b.size() - 4) != be32(&b[b.size() - 4])) { g_why = "derived/weapon_colours.bin is damaged (CRC-32)"; return true; }
    g_blob.assign(b.begin() + head, b.end() - 4);
    g_at.clear();
    for (int i = 0; i < NARR; i++) {
        u32 at = dsym(ARR[i].name);
        if (!at) at = head_member(ARR[i].name);
        if (!at) { g_blob.clear(); g_why = std::string("this program has no ") + ARR[i].name; return true; }
        size_t sz = (size_t)ARR[i].w * pc_wc_caps[i];
        g_at.push_back({at, sz});
    }
    g_have = true;
    return true;
}

// the reason the tables are not in use, when the switch is on (printed once by the start)
const char *wc_report(void)
{
    if (!wc_switch_on()) return nullptr;
    if (pc_wc_caps_n != NARR) return "this program was built without the weapon colours hook";
    return g_have ? nullptr : (g_why.empty() ? "no table" : g_why.c_str());
}

// from unit_data_reset: the unit whose data region block [data_at, data_at + data_n) holds the tables gets them again
void wc_data_fill(u32 data_at, u32 data_n)
{
    if (!g_have) return;
    size_t off = 0;
    for (size_t i = 0; i < g_at.size(); i++) {
        u32 at = g_at[i].first;
        size_t sz = g_at[i].second;
        if (at >= data_at && at + sz <= (uint64_t)data_at + data_n) memcpy(sat_ptr(at), g_blob.data() + off, sz);
        off += sz;
    }
}
