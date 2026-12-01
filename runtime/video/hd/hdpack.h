// The HD texture pack: a folder of PNG files named by content key plus a manifest (docs/SGL_PATH.md section 9.7).
//
//   <folder>/manifest.txt
//       sf3pc-texpack 1            the pack format's version (this loader reads 1)
//       keys 2                     the key definition's version (texkey.h; a pack made for other keys is refused)
//       <key> <w> <h> <scale>      one line per file; blank lines and lines starting with # are ignored
//   <folder>/<key>.png             key = 16 hex digits, upper case (a lower-case name is also found)
//
// <key> names one picture: the texture's content key (texel bytes, colours as shown, size, colour mode, the SPD / ECD
// draw bits). <w> <h> are the original texture's size in dots; <scale> is how many times larger the PNG is: the file must
// be (w * scale) x (h * scale) pixels, RGBA (a dot the game does not draw is alpha 0). The back end draws the replacement
// over the same quad with the original's texture coordinates.
#pragma once
#include "png.h"
#include <atomic>
#include <condition_variable>
#include <cstdint>
#include <deque>
#include <list>
#include <mutex>
#include <string>
#include <thread>
#include <unordered_map>
#include <unordered_set>
#include <vector>

namespace hd {

struct HdImage {
    uint32_t w = 0, h = 0;              // pixels of the replacement
    uint32_t scale = 1;                 // w / the original's dots
    uint32_t levels = 1;                // hdmip: mip levels held in rgba (1: the image alone)
    std::vector<uint32_t> rgba;         // R | G << 8 | B << 16 | A << 24; level 0 (w x h), then level 1, 2, ... (mip_dim)
    size_t bytes() const { return rgba.size() * 4 + sizeof(HdImage); }
};

struct PackEntry { uint32_t w = 0, h = 0, scale = 1; };

// hdmip (docs/SGL_PATH.md 9.15): the mip chain. Level k is ceil(level k-1 / 2) a side (at least 1); the chain ends at 1 x 1. Each dot of a
// level is the mean of the opaque (alpha > 0) dots of its 2 x 2 block (a block with none stays alpha 0, the largest alpha otherwise).
uint32_t mip_dim(uint32_t d, uint32_t level);                   // a side's length at a level
uint32_t mip_levels(uint32_t w, uint32_t h);                    // levels in a full chain
uint64_t mip_words(uint32_t w, uint32_t h, uint32_t levels);    // pixels of `levels` levels together
// appends levels 1.. to rgba (which holds level 0 of w x h); returns the level count
uint32_t mip_build(std::vector<uint32_t> &rgba, uint32_t w, uint32_t h);

struct PackStats {
    uint64_t lookups = 0, hits = 0;     // lookup() calls, and those answered with an image
    uint64_t decoded = 0, evicted = 0, failed = 0;
    // timing (hdstream): microseconds spent in png_read, on the calling thread (sync) and on the workers; the time the calling
    // thread spent in lookup() / poll() in all; images asked for that were not ready (poll answered "pending")
    uint64_t sync_io_us = 0, worker_io_us = 0, sync_decode_us = 0, worker_decode_us = 0, call_us = 0, pending_polls = 0, queued = 0, preloaded = 0;
    uint64_t mipped = 0;                // hdmip: images decoded with a mip chain, and the pixels of their levels 1.. in all
    uint64_t mip_words = 0;
};

static const int PACK_FORMAT = 1;
static const int PACK_KEYS = 2;         // texkey.h's key definition this pack format is for

class HdPack {
public:
    explicit HdPack(size_t cache_bytes = 256u << 20) : max_bytes_(cache_bytes) {}
    ~HdPack() { stop_workers(); }
    bool load(const std::string &dir, std::string &err);        // reads manifest.txt; the PNGs load on first lookup
    bool loaded() const { return loaded_; }
    const std::string &dir() const { return dir_; }
    size_t entries() const { return map_.size(); }
    const std::unordered_map<uint64_t, PackEntry> &manifest() const { return map_; }
    bool has(uint64_t key) const { return map_.count(key) != 0; }
    // the replacement for a key, decoded and cached (null: the pack has none, or its file is unreadable)
    const HdImage *lookup(uint64_t key);
    const std::vector<std::string> &warnings() const { return warn_; }
    PackStats stats;
    // hdmip: build the mip chain when an image is decoded (on the worker threads, when they run). Images of a scale below `min_scale` get none.
    // Set before the first lookup.
    void set_mipmaps(bool on, uint32_t min_scale = 1) { mips_ = on; mip_min_scale_ = min_scale; }
    bool mipmaps() const { return mips_; }

    // ---- decoding off the calling thread (hdstream; docs/SGL_PATH.md 9.12) ----
    // The calling thread (the render thread) owns the cache; the workers only read PNG files and hand decoded images back.
    void set_cache_bytes(size_t b) { max_bytes_ = b; }
    size_t cache_bytes() const { return max_bytes_; }
    void start_workers(int n);                  // n >= 1 decoder threads (below-normal priority); poll() works from now on
    void stop_workers();
    bool async() const { return !workers_.empty(); }
    // non-blocking: the image when it is decoded and cached; else null, and `pending` says whether it is on its way (queued now or
    // before) or not (the pack has none, or its file is bad)
    const HdImage *poll(uint64_t key, bool &pending);
    // queue the entries (in key order) for decoding in the background until their decoded size would pass `max_bytes`;
    // returns how many were queued. Requests made by poll() are served first.
    size_t preload(uint64_t max_bytes);
    uint64_t decoded_bytes() const;     // all entries decoded: sum of w * h * scale^2 * 4 (with the mip levels when they are on)
    size_t outstanding();                       // queued or being decoded or decoded but not yet taken into the cache
private:
    struct Done { uint64_t key; bool ok; Image im; std::string err; };
    void take_done();                           // calling thread: move finished decodes into the cache
    void insert(uint64_t key, Image &&im, uint32_t scale);
    bool read_file(uint64_t key, const PackEntry &e, Image &im, std::string &err, uint64_t &io_us, uint64_t &dec_us) const;   // thread-safe
    void worker();
    std::vector<std::thread> workers_;
    std::mutex mu_;
    std::condition_variable cv_;
    std::deque<uint64_t> urgent_, bulk_;
    std::unordered_map<uint64_t, uint8_t> queued_;   // keys queued (1: bulk, 2: asked for), being decoded (3), or in done_ (3)
    uint64_t stats_worker_us_ = 0, stats_worker_io_us_ = 0;
    std::vector<Done> done_;
    std::atomic<size_t> done_n_{0};
    bool stop_ = false;
    uint64_t decoded_total_ = 0, decoded_mip_total_ = 0;
    bool mips_ = false;
    uint32_t mip_min_scale_ = 1;
    uint64_t entry_bytes(const PackEntry &e) const;
    struct Node { uint64_t key; HdImage img; };
    bool loaded_ = false;
    std::string dir_;
    std::unordered_map<uint64_t, PackEntry> map_;
    std::list<Node> lru_;
    std::unordered_map<uint64_t, std::list<Node>::iterator> cache_;
    std::unordered_map<uint64_t, bool> bad_;
    std::vector<std::string> warn_;
    size_t bytes_ = 0, max_bytes_;
};

std::string key_name(uint64_t key);                              // 16 hex digits
// the manifest line writers (the dump and pack-making tools share them)
bool manifest_write(const std::string &path, const std::vector<std::pair<uint64_t, PackEntry>> &e, std::string &err);

}  // namespace hd
