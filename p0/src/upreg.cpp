// The upload registry: see upreg.h.
#include "upreg.h"
#include <cstring>
#include <map>
#include <vector>

extern u32 g_frames;                                                // sched.cpp
bool disc_file_by_id(int id, u32 *lba, u32 *size, char *name);      // cdfile.cpp

bool g_upreg_on;

namespace {

const u32 VRAM_BASE = 0x05C00000, VRAM_SIZE = 0x80000, GRAN = 32;
const u32 RING = 1u << 16;

// where work RAM's bytes came from: ranges of the file loads (the latest load over a byte wins)
struct Rng { u32 end; int id; u32 pos; };                           // [start, end) = file `id` from `pos`
std::map<u32, Rng> g_ram;
struct Entry { u64 seq = 0; UpSrc u; };
std::vector<Entry> g_ring;
std::vector<u32> g_gran;                                            // per 32-byte granule: the entry's seq (low 32 bits), 0 none
u64 g_seq;
UpStats g_st;

void ram_set(u32 a, u32 n, int id, u32 pos)
{
    u32 end = a + n;
    auto it = g_ram.lower_bound(a);
    if (it != g_ram.begin()) {                                      // a range that starts before and reaches into the new one
        auto p = std::prev(it);
        if (p->second.end > a) {
            Rng tail = p->second;
            u32 old_start = p->first;
            p->second.end = a;
            if (tail.end > end) g_ram[end] = Rng{tail.end, tail.id, tail.pos + (end - old_start)};
        }
    }
    it = g_ram.lower_bound(a);
    while (it != g_ram.end() && it->first < end) {
        Rng r = it->second;
        u32 s = it->first;
        it = g_ram.erase(it);
        if (r.end > end) { g_ram[end] = Rng{r.end, r.id, r.pos + (end - s)}; break; }
    }
    g_ram[a] = Rng{end, id, pos};
}

bool ram_find(u32 a, int *id, u32 *pos)
{
    auto it = g_ram.upper_bound(a);
    if (it == g_ram.begin()) return false;
    --it;
    if (a >= it->second.end) return false;
    *id = it->second.id;
    *pos = it->second.pos + (a - it->first);
    return true;
}

void record(const UpSrc &u)
{
    if (g_ring.empty()) { g_ring.resize(RING); g_gran.assign(VRAM_SIZE / GRAN, 0); }
    u64 s = ++g_seq;
    g_ring[s & (RING - 1)].seq = s;
    g_ring[s & (RING - 1)].u = u;
    u32 last = u.vram + (u.len ? u.len - 1 : 0);
    for (u32 g = u.vram / GRAN; g <= last / GRAN && g < VRAM_SIZE / GRAN; g++) g_gran[g] = (u32)s;
    g_st.vram_dmas++;
    g_st.bytes += u.len;
    if (u.file >= 0) g_st.with_file++;
}

bool in_vram(u32 a, u32 n)
{
    a &= 0x1FFFFFFF;
    return a >= VRAM_BASE && a < VRAM_BASE + VRAM_SIZE && n;
}

}  // namespace

void upreg_dma(int via, u32 src, u32 dst, u32 n, bool contiguous)
{
    g_st.dmas++;
    if (!in_vram(dst, n)) return;
    UpSrc u;
    u.vram = (dst & 0x1FFFFFFF) - VRAM_BASE;
    u.len = contiguous ? n : 0;
    if (u.vram + u.len > VRAM_SIZE) u.len = VRAM_SIZE - u.vram;
    u.src = src;
    u.frame = g_frames;
    u.via = (u8)via;
    int id; u32 pos;
    if (ram_find(src & 0x1FFFFFFF, &id, &pos)) { u.file = id; u.file_off = pos; }
    record(u);
}

void upreg_load(int id, u32 pos, u32 to, u32 n)
{
    g_st.loads++;
    if (in_vram(to, n)) {
        UpSrc u;
        u.vram = (to & 0x1FFFFFFF) - VRAM_BASE;
        u.len = n;
        if (u.vram + u.len > VRAM_SIZE) u.len = VRAM_SIZE - u.vram;
        u.frame = g_frames;
        u.via = 3;
        u.file = id;
        u.file_off = pos;
        record(u);
        return;
    }
    ram_set(to & 0x1FFFFFFF, n, id, pos);
}

bool upreg_find(u32 off, UpSrc *out)
{
    if (g_gran.empty() || off >= VRAM_SIZE) return false;
    u32 s = g_gran[off / GRAN];
    if (!s) return false;
    // the ring keeps the latest 65,536 uploads; a granule whose entry is gone is unknown
    u64 q = (g_seq & ~0xFFFFFFFFull) | s;
    if (q > g_seq) q -= 1ull << 32;
    const Entry &e = g_ring[q & (RING - 1)];
    if (e.seq != q) return false;
    *out = e.u;
    out->seq = e.seq;
    return true;
}

u64 upreg_seq(void) { return g_seq; }

UpStats upreg_stats(void) { return g_st; }

bool upreg_file_name(int id, char *name, size_t n)
{
    u32 lba, size;
    char buf[256] = {0};
    if (!disc_file_by_id(id, &lba, &size, buf)) return false;
    strncpy(name, buf, n - 1);
    name[n - 1] = 0;
    return true;
}
