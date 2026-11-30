// The HD texture pack loader and lookup: see hdpack.h.
#include "hdpack.h"
#include "png.h"
#include <algorithm>
#include <cstdio>
#include <cstdlib>
#include <cstring>

namespace hd {

std::string key_name(uint64_t key)
{
    char b[24];
    snprintf(b, sizeof b, "%016llX", (unsigned long long)key);
    return b;
}

bool manifest_write(const std::string &path, const std::vector<std::pair<uint64_t, PackEntry>> &e, std::string &err)
{
    FILE *f = fopen(path.c_str(), "wb");
    if (!f) { err = "cannot write " + path; return false; }
    fprintf(f, "sf3pc-texpack %d\nkeys %d\n# key w h scale\n", PACK_FORMAT, PACK_KEYS);
    for (auto &p : e) fprintf(f, "%s %u %u %u\n", key_name(p.first).c_str(), p.second.w, p.second.h, p.second.scale);
    fclose(f);
    return true;
}

bool HdPack::load(const std::string &dir, std::string &err)
{
    loaded_ = false;
    map_.clear(); lru_.clear(); cache_.clear(); bad_.clear(); warn_.clear(); bytes_ = 0;
    dir_ = dir;
    while (!dir_.empty() && (dir_.back() == '/' || dir_.back() == '\\')) dir_.pop_back();
    std::string mp = dir_ + "/manifest.txt";
    FILE *f = fopen(mp.c_str(), "rb");
    if (!f) { err = "no manifest.txt in " + dir; return false; }
    char line[512];
    int fmt = -1, keys = -1;
    int ln = 0;
    while (fgets(line, sizeof line, f)) {
        ln++;
        char *p = line;
        while (*p == ' ' || *p == '\t') p++;
        if (!*p || *p == '#' || *p == '\r' || *p == '\n') continue;
        char word[64];
        unsigned a;
        if (sscanf(p, "sf3pc-texpack %u", &a) == 1) { fmt = (int)a; continue; }
        if (sscanf(p, "keys %u", &a) == 1) { keys = (int)a; continue; }
        unsigned long long key;
        unsigned w, h, scale;
        if (sscanf(p, "%63s", word) == 1 && strlen(word) == 16 && sscanf(p, "%llx %u %u %u", &key, &w, &h, &scale) == 4) {
            if (!w || !h || !scale || w > 512 || h > 256 || scale > 16) {
                char b[100];
                snprintf(b, sizeof b, "manifest line %d: size or scale out of range", ln);
                warn_.push_back(b);
                continue;
            }
            map_[key] = PackEntry{w, h, scale};
        } else {
            char b[100];
            snprintf(b, sizeof b, "manifest line %d: not understood", ln);
            warn_.push_back(b);
        }
    }
    fclose(f);
    if (fmt != PACK_FORMAT) { err = "manifest format version " + std::to_string(fmt) + ": this loader reads " + std::to_string(PACK_FORMAT); return false; }
    if (keys != PACK_KEYS) { err = "the pack is for key version " + std::to_string(keys) + ", this program's keys are version " + std::to_string(PACK_KEYS); return false; }
    loaded_ = true;
    return true;
}

const HdImage *HdPack::lookup(uint64_t key)
{
    stats.lookups++;
    auto c = cache_.find(key);
    if (c != cache_.end()) {
        stats.hits++;
        lru_.splice(lru_.begin(), lru_, c->second);
        return &c->second->img;
    }
    auto m = map_.find(key);
    if (m == map_.end() || bad_.count(key)) return nullptr;
    std::string path = dir_ + "/" + key_name(key) + ".png", err;
    Image im;
    bool ok = png_read(path, im, err);
    if (!ok) {                                           // a lower-case name
        std::string n = key_name(key);
        for (char &ch : n) ch = (char)tolower((unsigned char)ch);
        std::string e2;
        ok = png_read(dir_ + "/" + n + ".png", im, e2);
    }
    if (ok && (im.w != m->second.w * m->second.scale || im.h != m->second.h * m->second.scale)) {
        char b[160];
        snprintf(b, sizeof b, "%s.png is %ux%u, the manifest says %ux%u at scale %u", key_name(key).c_str(), im.w, im.h, m->second.w,
                 m->second.h, m->second.scale);
        err = b;
        ok = false;
    }
    if (!ok) {
        bad_[key] = true;
        stats.failed++;
        if (warn_.size() < 64) warn_.push_back(err);
        return nullptr;
    }
    stats.decoded++;
    stats.hits++;
    Node n;
    n.key = key;
    n.img.w = im.w; n.img.h = im.h; n.img.scale = m->second.scale;
    n.img.rgba = std::move(im.rgba);
    bytes_ += n.img.bytes();
    lru_.push_front(std::move(n));
    cache_[key] = lru_.begin();
    while (bytes_ > max_bytes_ && lru_.size() > 1) {
        bytes_ -= lru_.back().img.bytes();
        cache_.erase(lru_.back().key);
        lru_.pop_back();
        stats.evicted++;
    }
    return &lru_.front().img;
}

}  // namespace hd
