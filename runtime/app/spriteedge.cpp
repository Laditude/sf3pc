// Smooth character sprite outlines: see spriteedge.h.
#include "spriteedge.h"
#include <atomic>
#include <mutex>
#include <unordered_set>

namespace sproutl {

namespace {

uint64_t fnv(const uint8_t *p, size_t n)
{
    uint64_t h = 0xCBF29CE484222325ull;
    for (size_t i = 0; i < n; i++) h = (h ^ p[i]) * 0x100000001B3ull;
    return h;
}

uint64_t note_key(uint64_t hash, uint32_t w, uint32_t h) { return hash ^ ((uint64_t)w << 48) ^ ((uint64_t)h << 32); }

// the sets of X005's sprites that are not characters (S1, S2, S3 and the Premium Disc alike): the chest, the glows, smoke, wings and
// other effects, the staffs, the basin, the crystal, the balls, the statue
bool object_set(int id)
{
    return id == 0xC7 || (id >= 0x186 && id <= 0x198 && id != 0x189) || (id >= 0x202 && id <= 0x204) || id == 0x22D
        || (id >= 0x235 && id <= 0x237) || id == 0x239;
}

// the round shadow under the characters (X005 x005_shadow_init's handle): made once a scene, so it stays noted when the rest is cleared
const int SHADOW_ID = 0x27F;
const size_t MAX_NOTED = 16384;
std::mutex g_mu;                                    // the game thread notes, the window thread asks
std::unordered_set<uint64_t> g_noted;
uint64_t g_shadow = 0; uint32_t g_shadow_size = 0;
std::unordered_set<uint32_t> g_sizes;               // their sizes (w << 16 | h): a quick no for every other texture
std::atomic<bool> g_on{false};
std::atomic<uint64_t> g_noted_n{0};
bool g_cleared = false;                             // (g_mu) the noted frames were cleared once: a frame noted again may have been answered "no"
std::atomic<bool> g_ask_again{false};
std::unordered_set<uint64_t> g_yes, g_no;           // (window thread) texture keys asked before
Stats g_st;

// a row's dots after its second end code (0x7FFF) are never drawn: the outline may only run past the end codes when they are all clear
bool clear_after_ends(const uint8_t *p, uint32_t w, uint32_t h)
{
    for (uint32_t y = 0; y < h; y++) {
        int ends = 0;
        for (uint32_t x = 0; x < w; x++, p += 2) {
            uint32_t v = (uint32_t)p[0] << 8 | p[1];
            if (v == 0x7FFF) ends++;
            else if (ends >= 2 && (v & 0x8000)) return false;
        }
    }
    return true;
}

}  // namespace

void set_on(bool on) { g_on = on; }
bool on() { return g_on; }

Stats stats()
{
    Stats s = g_st;
    s.noted = g_noted_n;
    std::lock_guard<std::mutex> l(g_mu);
    s.hashes = g_noted.size();
    return s;
}

bool is(const uint8_t *cmd, const uint8_t *vram, uint64_t key)
{
    if (!g_on || !key) return false;
    scene::TexRef r;
    if (!scene::tex_parse(cmd, r) || r.mode != 5 || (r.pmod & 0xC0) || r.addr + r.nbytes > 0x80000) return false;
    if (g_ask_again.exchange(false)) g_no.clear();
    if (g_yes.count(key)) return true;
    if (g_no.count(key)) return false;
    g_st.asked++;
    bool yes = false;
    {
        std::lock_guard<std::mutex> l(g_mu);
        if (g_sizes.count((uint32_t)r.w << 16 | r.h)) yes = g_noted.count(note_key(fnv(vram + r.addr, r.nbytes), r.w, r.h)) != 0;
    }
    if (yes && !clear_after_ends(vram + r.addr, r.w, r.h)) { yes = false; g_st.refused++; }
    auto &set = yes ? g_yes : g_no;
    if (set.size() > 200000) set.clear();
    set.insert(key);
    if (yes) g_st.sprites++;
    return yes;
}

}  // namespace sproutl

extern "C" void sproutl_note(int id, const uint8_t *bytes, uint32_t w, uint32_t h)
{
    using namespace sproutl;
    if (!bytes || !w || !h || w > 504 || h > 255 || object_set(id)) return;
    const uint64_t k = note_key(fnv(bytes, (size_t)w * h * 2), w, h);
    std::lock_guard<std::mutex> l(g_mu);
    if (id == SHADOW_ID) { g_shadow = k; g_shadow_size = w << 16 | h; }
    if (g_noted.size() >= MAX_NOTED) {
        g_noted.clear();
        g_sizes.clear();
        g_cleared = true;
        if (g_shadow) { g_noted.insert(g_shadow); g_sizes.insert(g_shadow_size); }
    }
    if (g_noted.insert(k).second && g_cleared) g_ask_again = true;
    g_sizes.insert(w << 16 | h);
    g_noted_n++;
}
