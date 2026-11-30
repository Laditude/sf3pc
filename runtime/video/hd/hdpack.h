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
#include <cstdint>
#include <list>
#include <string>
#include <unordered_map>
#include <vector>

namespace hd {

struct HdImage {
    uint32_t w = 0, h = 0;              // pixels of the replacement
    uint32_t scale = 1;                 // w / the original's dots
    std::vector<uint32_t> rgba;         // R | G << 8 | B << 16 | A << 24
    size_t bytes() const { return rgba.size() * 4 + sizeof(HdImage); }
};

struct PackEntry { uint32_t w = 0, h = 0, scale = 1; };

struct PackStats {
    uint64_t lookups = 0, hits = 0;     // lookup() calls, and those answered with an image
    uint64_t decoded = 0, evicted = 0, failed = 0;
};

static const int PACK_FORMAT = 1;
static const int PACK_KEYS = 2;         // texkey.h's key definition this pack format is for

class HdPack {
public:
    explicit HdPack(size_t cache_bytes = 256u << 20) : max_bytes_(cache_bytes) {}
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
private:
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
