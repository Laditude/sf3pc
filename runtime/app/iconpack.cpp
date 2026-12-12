// Smooth menu icons: see iconpack.h.
#include "iconpack.h"
#include "pixscale.h"
#include <atomic>
#include <mutex>
#include <unordered_map>
#include <unordered_set>
#include <vector>

namespace iconpk {

namespace {

uint64_t fnv(const uint8_t *p, size_t n)
{
    uint64_t h = 0xCBF29CE484222325ull;
    for (size_t i = 0; i < n; i++) h = (h ^ p[i]) * 0x100000001B3ull;
    return h;
}

uint64_t note_key(uint64_t hash, uint32_t w, uint32_t h) { return hash ^ ((uint64_t)w << 48) ^ ((uint64_t)h << 32); }

const size_t MAX_NOTED = 8192, MAX_SEEN = 4096;

std::mutex g_mu;                                    // the game thread notes, the window thread asks
std::unordered_set<uint64_t> g_noted;               // note_key(FNV-1a of the bytes, w, h) of every icon image the game uploaded
std::unordered_set<uint32_t> g_sizes;               // their sizes (w << 16 | h): a quick no for every other texture
std::atomic<bool> g_on{true};
std::atomic<uint64_t> g_noted_n{0};

struct Made { uint32_t w = 0, h = 0; std::vector<uint32_t> rgba; };
std::unordered_map<uint64_t, Made> g_seen;          // (window thread) texture key -> its smooth image
std::unordered_set<uint64_t> g_no;                  // texture keys that are not icons
Stats g_st;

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

bool bind(const uint8_t *cmd, const uint8_t *vram, const uint8_t *cram, const scene::TexCfg &cfg, uint64_t key)
{
    if (!g_on || !key) return false;
    if (g_seen.count(key)) return true;
    if (g_no.count(key)) return false;
    g_st.asked++;
    scene::TexRef r;
    bool icon = false;
    if (scene::tex_parse(cmd, r) && r.mode >= 2 && r.mode <= 4 && r.nbytes == (uint32_t)r.w * r.h && r.w <= 64 && r.h <= 64
        && r.addr + r.nbytes <= 0x80000) {
        std::lock_guard<std::mutex> l(g_mu);
        icon = g_sizes.count((uint32_t)r.w << 16 | r.h) && g_noted.count(note_key(fnv(vram + r.addr, r.nbytes), r.w, r.h));
    }
    if (!icon) {
        if (g_no.size() > 200000) g_no.clear();
        g_no.insert(key);
        return false;
    }
    scene::Decoded d;
    if (!scene::tex_decode(r, vram, cram, cfg, d) || d.rgba.size() != (size_t)d.w * d.h) {
        g_no.insert(key);
        return false;
    }
    if (g_seen.size() >= MAX_SEEN) g_seen.clear();
    Made &m = g_seen[key];
    pixscale::smooth4(d.rgba.data(), d.w, d.h, m.rgba);
    m.w = 4u * d.w; m.h = 4u * d.h;
    g_st.icons++;
    return true;
}

bool image(uint64_t key, vdpgpu::HdTexture &out)
{
    auto it = g_seen.find(key);
    if (!g_on || it == g_seen.end() || it->second.rgba.empty()) return false;
    out.w = it->second.w; out.h = it->second.h; out.scale = 4; out.levels = 1;
    out.rgba = it->second.rgba.data();
    out.flags = HDT_ALPHA;
    g_st.made++;
    return true;
}

}  // namespace iconpk

extern "C" void iconpk_note(const uint8_t *bytes, uint32_t w, uint32_t h)
{
    using namespace iconpk;
    if (!bytes || !w || !h || w > 64 || h > 64) return;
    const uint64_t k = note_key(fnv(bytes, (size_t)w * h), w, h);
    std::lock_guard<std::mutex> l(g_mu);
    if (g_noted.size() >= MAX_NOTED) { g_noted.clear(); g_sizes.clear(); }
    g_noted.insert(k);
    g_sizes.insert(w << 16 | h);
    g_noted_n++;
}
