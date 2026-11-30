// Content keys and the decoded texture cache: see texkey.h.
#include "texkey.h"
#include <algorithm>
#include <cstring>
#include <x86intrin.h>

namespace scene {

namespace {

inline u16 be16(const u8 *p) { return (u16)(p[0] << 8 | p[1]); }
inline u32 be32(const u8 *p) { return (u32)p[0] << 24 | (u32)p[1] << 16 | (u32)p[2] << 8 | p[3]; }
inline u64 rotl(u64 x, int k) { return x << k | x >> (64 - k); }
inline u64 mix64(u64 x)
{
    x ^= x >> 30; x *= 0xBF58476D1CE4E5B9ull;
    x ^= x >> 27; x *= 0x94D049BB133111EBull;
    x ^= x >> 31;
    return x;
}
const u32 VRAM_MASK = 0x7FFFF;

// the sprite layer's colour bits per type (vdp2_ref.cpp's table: the mask of the colour code)
inline u32 dot_mask(const TexCfg &c)
{
    static const u32 dm[8] = {0x7FF, 0x7FF, 0x7FF, 0x7FF, 0x3FF, 0x7FF, 0x3FF, 0x1FF};
    return c.sptype >= 8 ? 0xFF : dm[c.sptype & 7];
}
inline u32 rgb555(u32 c) { return (c & 31) << 3 | ((c >> 5) & 31) << 11 | ((c >> 10) & 31) << 19; }

inline int mode_colours(int mode) { return mode == 0 ? 16 : mode == 2 ? 64 : mode == 3 ? 128 : 256; }

// the first colour RAM index of the bank a bank-mode command's dots lead to
inline u32 bank_index(const TexRef &r, const TexCfg &c)
{
    u32 base = r.colr & ~(u32)(mode_colours(r.mode) - 1);
    return (base & dot_mask(c)) + ((u32)c.spcaos << 8);
}
inline u32 cram_entry_bytes(const TexCfg &c) { return c.cram_mode == 2 ? 4 : 2; }
inline u32 cram_entry_mask(const TexCfg &c) { return c.cram_mode == 2 || c.cram_mode == 0 ? 0x3FF : 0x7FF; }

}  // namespace

TexCfg TexCfg::from_regs(u16 spctl, u16 spcaos_reg, u16 ramctl)
{
    TexCfg c;
    c.sptype = (u8)(spctl & 15);
    c.spmixed = (spctl & 0x20) != 0;
    c.spcaos = (u8)((spcaos_reg >> 4) & 7);
    c.cram_mode = (u8)((ramctl >> 12) & 3);
    return c;
}

bool tex_parse(const u8 *cmd, TexRef &o)
{
    u16 ctrl = be16(cmd);
    if ((ctrl & 15) > 3) return false;
    o.pmod = be16(cmd + 4);
    o.colr = be16(cmd + 6);
    o.mode = (u8)((o.pmod >> 3) & 7);
    if (o.mode > 5) return false;
    u16 size = be16(cmd + 10);
    o.w = (u16)(((size >> 8) & 0x3F) * 8);
    o.h = (u16)(size & 0xFF);
    if (!o.w || !o.h) return false;
    o.addr = (u32)be16(cmd + 8) * 8;
    u32 dots = (u32)o.w * o.h;
    o.nbytes = o.mode <= 1 ? dots / 2 : o.mode <= 4 ? dots : dots * 2;
    return true;
}

// ---- keys ----

u64 TexKeyer::hash_bytes(const u8 *p, size_t n, u64 seed)
{
    u64 h = seed ^ ((u64)n * 0x9E3779B97F4A7C15ull);
    size_t i = 0;
    for (; i + 8 <= n; i += 8) {
        u64 v;
        memcpy(&v, p + i, 8);
        h = rotl((h ^ (v * 0xC2B2AE3D27D4EB4Full)) * 0x165667B19E3779F9ull, 29) + 0x27D4EB2F165667C5ull;
    }
    if (i < n) {
        u64 v = 0;
        memcpy(&v, p + i, n - i);
        h = rotl((h ^ (v * 0xC2B2AE3D27D4EB4Full)) * 0x165667B19E3779F9ull, 29) + 0x27D4EB2F165667C5ull;
    }
    return mix64(h);
}

TexKeyer::TexKeyer(size_t max_entries) : max_entries_(max_entries)
{
    table_.resize(4096);
    ptable_.resize(1024);
    shadow_.assign(0x80000, 0);
    chunk_stamp_.assign(2048, 0);
}

static u32 g_tok;       // draw counter shared by every keyer (one per process in practice)

// the VRAM diff: a changed 256-byte chunk is stamped with this drawing start and copied into the shadow
void TexKeyer::begin_frame(u32, const u8 *vram)
{
    frame_ = ++g_tok;
    u64 t0 = __rdtsc();
    changed_.clear();
    u8 *sh = shadow_.data();
    for (u32 c = 0; c < 2048; c++) {
        const u8 *a = vram + c * 256;
        u8 *b = sh + c * 256;
        __m128i acc = _mm_setzero_si128();
        for (int i = 0; i < 16; i++)
            acc = _mm_or_si128(acc, _mm_xor_si128(_mm_loadu_si128((const __m128i *)(a + i * 16)), _mm_loadu_si128((const __m128i *)(b + i * 16))));
        if (_mm_movemask_epi8(_mm_cmpeq_epi8(acc, _mm_setzero_si128())) != 0xFFFF) {
            memcpy(b, a, 256);
            chunk_stamp_[c] = frame_;
            changed_.push_back((u16)c);
        }
    }
    stats.diffs++;
    stats.diff_chunks += changed_.size();
    stats.diff_ticks += __rdtsc() - t0;
}

u64 TexKeyer::texel_hash(const u8 *vram, const TexRef &r)
{
    const u32 n = r.nbytes;
    const u8 *p;
    if (r.addr + n <= 0x80000) p = vram + r.addr;
    else {                                              // the block wraps past the end of VRAM (as the rasteriser reads it)
        tmp_.resize(n);
        for (u32 i = 0; i < n; i++) tmp_[i] = vram[(r.addr + i) & VRAM_MASK];
        p = tmp_.data();
    }
    u64 id = (u64)r.addr << 20 | n;
    auto it = ents_.find(id);
    if (it == ents_.end()) {
        if (ents_.size() >= max_entries_) trim();
        Ent &e = ents_[id];
        e.hash = hash_bytes(p, n, 1);
        e.last_frame = e.hash_frame = frame_;
        if (audit_) { u64 t0 = __rdtsc(); e.copy.assign(p, p + n); audit_ticks += __rdtsc() - t0; }
        stats.first_seen++;
        stats.hashed_bytes += n;
        return e.hash;
    }
    Ent &e = it->second;
    if (e.last_frame == frame_) return e.hash;          // another command of this frame (another colour mode or palette)
    e.last_frame = frame_;
    // dirty exactly when a chunk of the block changed after the hash (the diff of every drawing start since saw it)
    bool dirty = false;
    u32 c0 = r.addr >> 8, c1 = (r.addr + n - 1) >> 8;
    for (u32 c = c0; c <= c1 && !dirty; c++) dirty = chunk_stamp_[c & 2047] > e.hash_frame;
    if (audit_) {                                       // check mode: the whole block against the bytes last hashed
        u64 t0 = __rdtsc();
        stats.audit_checks++;
        stats.audit_bytes += n;
        bool same = memcmp(p, e.copy.data(), n) == 0;
        if (!dirty && !same) stats.audit_stale++;       // a clean verdict while the bytes differ: a missed change
        if (dirty && same) stats.audit_dirty_same++;    // a chunk changed (a neighbour's bytes, or back again): same answer
        if (!same) e.copy.assign(p, p + n);
        audit_ticks += __rdtsc() - t0;
    }
    if (dirty) {
        e.hash = hash_bytes(p, n, 1);
        e.hash_frame = frame_;
        stats.dirty++;
        stats.hashed_bytes += n;
    } else stats.clean++;
    return e.hash;
}

void TexKeyer::trim()
{
    std::vector<std::pair<u32, u64>> v;
    v.reserve(ents_.size());
    for (auto &kv : ents_) v.push_back({kv.second.last_frame, kv.first});
    std::sort(v.begin(), v.end());
    for (size_t i = 0; i < v.size() / 2; i++) { ents_.erase(v[i].second); stats.evicted++; }
}

// the resolved colour table of a mode 5 texture's dots through colour RAM (only when an RGB dot does not show as itself)
u64 TexKeyer::cram_view_hash(const u8 *cram, const TexCfg &cfg)
{
    if (cram_view_stamp_ == frame_) return cram_view_;
    u32 buf[2048];
    u32 n = dot_mask(cfg) + 1;
    for (u32 i = 0; i < n; i++) buf[i] = tex_resolve((u16)i, cram, cfg);
    cram_view_ = hash_bytes((const u8 *)buf, n * 4, 3);
    cram_view_stamp_ = frame_;
    stats.pal_hashes++;
    return cram_view_;
}

// the palette: the colours the dots show as (a key is one picture, whatever the sprite layer's setting)
u64 TexKeyer::palette_hash(const TexRef &r, u32 colr_eff, const u8 *vram, const u8 *cram, const TexCfg &cfg)
{
    if (r.mode == 5) return cfg.spmixed ? 0x5A5A : cram_view_hash(cram, cfg);
    // a palette answered once a drawing start
    u32 pid = r.mode == 1 ? (u32)r.colr | 0x100000 : (colr_eff & 0xFFFFF) | (u32)r.mode << 24;
    u32 pi = (u32)(mix64(pid) & (ptable_.size() - 1));
    PSlot &ps = ptable_[pi];
    if (ps.stamp == frame_ && ps.id == pid) return ps.hash;
    u32 buf[256];
    int n = 0;
    if (r.mode == 1) {                                  // the look-up table: 16 words in VDP1 VRAM, each resolved
        u32 a = (u32)r.colr * 8;
        for (int i = 0; i < 16; i++) buf[n++] = tex_resolve((u16)(vram[(a + i * 2) & VRAM_MASK] << 8 | vram[(a + i * 2 + 1) & VRAM_MASK]), cram, cfg);
    } else {                                            // a bank: the dots (CMDCOLR's bank | i)
        int nc = mode_colours(r.mode);
        u16 base = (u16)(r.colr & ~(u32)(nc - 1));
        for (int i = 0; i < nc; i++) buf[n++] = tex_resolve((u16)(base | i), cram, cfg);
    }
    stats.pal_hashes++;
    u64 h = hash_bytes((const u8 *)buf, (size_t)n * 4, 2);
    ps.stamp = frame_; ps.id = pid; ps.hash = h;
    return h;
}

static inline u64 key_of(const TexKey &o, const TexRef &r)
{
    return mix64(o.texel_hash ^ rotl(o.pal_hash, 23) * 0xD6E8FEB86659FD93ull ^
                 ((u64)r.mode << 56 | (u64)r.w << 40 | (u64)r.h << 24 | (u64)r.variant() << 20 | 2));
}

bool TexKeyer::key(const u8 *cmd, const u8 *vram, const u8 *cram, const TexCfg &cfg, TexKey &out)
{
    TexRef r;
    if (!tex_parse(cmd, r)) return false;
    stats.lookups++;
    u32 colr_eff = r.mode == 5 ? 0 : r.mode == 1 ? r.colr : bank_index(r, cfg);
    u64 h = mix64((u64)r.addr << 32 | (u64)r.mode << 24 | colr_eff) ^ ((u64)r.w << 16 | r.h | (u64)r.variant() << 40);
    size_t mask = table_.size() - 1, i = (size_t)(mix64(h) & mask);
    for (size_t probe = 0; probe < 16; probe++, i = (i + 1) & mask) {
        FSlot &s = table_[i];
        if (s.stamp != frame_) {                        // free for this frame: compute and keep
            out.ref = r;
            out.texel_hash = texel_hash(vram, r);
            out.pal_hash = palette_hash(r, colr_eff, vram, cram, cfg);
            out.key = key_of(out, r);
            s.stamp = frame_; s.addr = r.addr; s.mode = r.mode; s.colr = colr_eff; s.w = r.w; s.h = r.h; s.nbytes = r.nbytes;
            s.var = r.variant();
            s.k = out;
            return true;
        }
        if (s.addr == r.addr && s.mode == r.mode && s.colr == colr_eff && s.w == r.w && s.h == r.h && s.var == r.variant()) {
            stats.frame_hits++;
            out = s.k;
            out.ref = r;                                // (the command's own bits)
            return true;
        }
    }
    // the probe ran out (a frame with thousands of textures): no table entry, the persistent entries still answer
    out.ref = r;
    out.texel_hash = texel_hash(vram, r);
    out.pal_hash = palette_hash(r, colr_eff, vram, cram, cfg);
    out.key = key_of(out, r);
    return true;
}

// ---- decode ----

u32 tex_resolve(u16 dot, const u8 *cram, const TexCfg &cfg)
{
    if (cfg.spmixed && (dot & 0x8000)) return 0xFF000000u | rgb555(dot);
    if (!dot) return 0;
    u32 idx = (dot & dot_mask(cfg)) + ((u32)cfg.spcaos << 8);
    if (cfg.cram_mode == 2) return 0xFF000000u | (be32(cram + (idx & 0x3FF) * 4) & 0xFFFFFF);
    return 0xFF000000u | rgb555(be16(cram + (idx & cram_entry_mask(cfg)) * 2));
}

bool tex_dot(const TexRef &r, const u8 *vram, int u, int v, u16 &out, bool &end)
{
    u32 base = r.addr;
    bool spd = r.pmod & 0x40, ecd = r.pmod & 0x80;
    end = false;
    switch (r.mode) {
    case 0: case 1: {
        u8 b = vram[(base + (u32)(v * r.w + u) / 2) & VRAM_MASK];
        u32 n = (u & 1) ? (b & 15) : (b >> 4);
        if (n == 15 && !ecd) { end = true; return false; }
        if (n == 0 && !spd) return false;
        if (r.mode == 0) out = (u16)((r.colr & 0xFFF0) | n);
        else out = be16(vram + (((u32)r.colr * 8 + n * 2) & VRAM_MASK));
        return true;
    }
    case 2: case 3: case 4: {
        u8 b = vram[(base + (u32)(v * r.w + u)) & VRAM_MASK];
        if (b == 0xFF && !ecd) { end = true; return false; }
        if (b == 0 && !spd) return false;
        u16 m = r.mode == 2 ? 0x3F : r.mode == 3 ? 0x7F : 0xFF;
        out = (u16)((r.colr & ~m) | (b & m));
        return true;
    }
    case 5: {
        u32 a = base + (u32)(v * r.w + u) * 2;
        u16 p = (u16)(vram[a & VRAM_MASK] << 8 | vram[(a + 1) & VRAM_MASK]);
        if (p == 0x7FFF && !ecd) { end = true; return false; }
        if (!(p & 0x8000) && !spd) return false;
        out = p;
        return true;
    }
    }
    return false;
}

bool tex_decode(const TexRef &r, const u8 *vram, const u8 *cram, const TexCfg &cfg, Decoded &out)
{
    out.w = r.w; out.h = r.h;
    out.rgba.assign((size_t)r.w * r.h, 0);
    for (int v = 0; v < r.h; v++) {
        int ecs = 0;                                    // end codes met on this row: the second one ends it
        for (int u = 0; u < r.w; u++) {
            u16 dot; bool end;
            if (!tex_dot(r, vram, u, v, dot, end)) { if (end && ++ecs >= 2) break; continue; }
            out.rgba[(size_t)v * r.w + u] = tex_resolve(dot, cram, cfg);
        }
    }
    return true;
}

// ---- the cache ----

const Decoded *TexCache::find(u64 key, u8 variant)
{
    stats.lookups++;
    auto it = map_.find(key ^ ((u64)variant + 1) * 0x9E3779B97F4A7C15ull);
    if (it == map_.end()) return nullptr;
    stats.hits++;
    lru_.splice(lru_.begin(), lru_, it->second);
    return &it->second->d;
}

const Decoded *TexCache::insert(u64 key, u8 variant, Decoded &&d)
{
    u64 id = key ^ ((u64)variant + 1) * 0x9E3779B97F4A7C15ull;
    auto old = map_.find(id);
    if (old != map_.end()) { bytes_ -= old->second->d.bytes(); lru_.erase(old->second); map_.erase(old); }
    stats.inserted++;
    stats.decoded_bytes += d.bytes();
    bytes_ += d.bytes();
    lru_.push_front(Node{id, std::move(d)});
    map_[id] = lru_.begin();
    while (bytes_ > max_bytes_ && lru_.size() > 1) {
        Node &last = lru_.back();
        bytes_ -= last.d.bytes();
        map_.erase(last.id);
        lru_.pop_back();
        stats.evicted++;
    }
    return &lru_.front().d;
}

}  // namespace scene
