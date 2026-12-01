// The HD texture pack loader and lookup: see hdpack.h.
#include "hdpack.h"
#include "png.h"
#include <algorithm>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <chrono>
#ifdef _WIN32
#include <windows.h>
#endif

namespace hd {

std::string key_name(uint64_t key)
{
    char b[24];
    snprintf(b, sizeof b, "%016llX", (unsigned long long)key);
    return b;
}

uint32_t mip_dim(uint32_t d, uint32_t level)
{
    for (uint32_t i = 0; i < level; i++) d = std::max(1u, (d + 1) / 2);
    return d;
}

uint32_t mip_levels(uint32_t w, uint32_t h)
{
    uint32_t n = 1;
    while (w > 1 || h > 1) { w = std::max(1u, (w + 1) / 2); h = std::max(1u, (h + 1) / 2); n++; }
    return n;
}

uint64_t mip_words(uint32_t w, uint32_t h, uint32_t levels)
{
    uint64_t t = 0;
    for (uint32_t k = 0; k < levels; k++) { t += (uint64_t)w * h; w = std::max(1u, (w + 1) / 2); h = std::max(1u, (h + 1) / 2); }
    return t;
}

uint32_t mip_build(std::vector<uint32_t> &rgba, uint32_t w, uint32_t h)
{
    const uint32_t n = mip_levels(w, h);
    rgba.reserve(mip_words(w, h, n));
    size_t src = 0;
    uint32_t sw = w, sh = h;
    for (uint32_t k = 1; k < n; k++) {
        const uint32_t dw = std::max(1u, (sw + 1) / 2), dh = std::max(1u, (sh + 1) / 2);
        const size_t dst = rgba.size();
        rgba.resize(dst + (size_t)dw * dh);
        for (uint32_t y = 0; y < dh; y++)
            for (uint32_t x = 0; x < dw; x++) {
                uint32_t sr = 0, sg = 0, sb = 0, cnt = 0, amax = 0;
                for (uint32_t j = 0; j < 2; j++) {
                    const uint32_t yy = 2 * y + j;
                    if (yy >= sh) continue;
                    for (uint32_t i = 0; i < 2; i++) {
                        const uint32_t xx = 2 * x + i;
                        if (xx >= sw) continue;
                        const uint32_t px = rgba[src + (size_t)yy * sw + xx];
                        const uint32_t a = px >> 24;
                        if (!a) continue;                       // a clear dot adds no colour
                        sr += px & 255; sg += (px >> 8) & 255; sb += (px >> 16) & 255; cnt++;
                        amax = std::max(amax, a);
                    }
                }
                uint32_t o = 0;
                if (cnt) o = ((sr + cnt / 2) / cnt) | (((sg + cnt / 2) / cnt) << 8) | (((sb + cnt / 2) / cnt) << 16) | (amax << 24);
                rgba[dst + (size_t)y * dw + x] = o;
            }
        src = dst; sw = dw; sh = dh;
    }
    return n;
}

uint64_t HdPack::entry_bytes(const PackEntry &e) const
{
    const uint32_t w = e.w * e.scale, h = e.h * e.scale;
    if (mips_ && e.scale >= mip_min_scale_) return mip_words(w, h, mip_levels(w, h)) * 4;
    return (uint64_t)w * h * 4;
}

uint64_t HdPack::decoded_bytes() const
{
    if (!mips_) return decoded_total_;
    uint64_t t = 0;
    for (auto &kv : map_) t += entry_bytes(kv.second);
    return t;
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
    stop_workers();
    loaded_ = false;
    decoded_total_ = 0;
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
            decoded_total_ += (uint64_t)w * scale * h * scale * 4;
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

static uint64_t now_us()
{
    return (uint64_t)std::chrono::duration_cast<std::chrono::microseconds>(std::chrono::steady_clock::now().time_since_epoch()).count();
}

// reads and checks one pack file (no state of the pack is written: any thread may call it)
// io_us: opening and reading the file; dec_us: decoding it (the two are told apart because a first read of a file can take milliseconds
// on a busy disk or under a virus scanner, while the decoding is a few hundred microseconds)
bool HdPack::read_file(uint64_t key, const PackEntry &e, Image &im, std::string &err, uint64_t &io_us, uint64_t &dec_us) const
{
    std::string path = dir_ + "/" + key_name(key) + ".png";
    std::vector<uint8_t> bytes;
    uint64_t t0 = now_us();
    bool ok = file_read(path, bytes, err);
    if (!ok) {                                           // a lower-case name
        std::string n = key_name(key);
        for (char &ch : n) ch = (char)tolower((unsigned char)ch);
        std::string e2;
        ok = file_read(dir_ + "/" + n + ".png", bytes, e2);
    }
    uint64_t t1 = now_us();
    io_us = t1 - t0;
    if (ok) {
        std::string e3;
        ok = png_decode(bytes.data(), bytes.size(), im, e3);
        if (!ok) err = path + ": " + e3;
    }
    dec_us = now_us() - t1;
    if (ok && (im.w == e.w * e.scale && im.h == e.h * e.scale) && mips_ && e.scale >= mip_min_scale_) {
        uint64_t m0 = now_us();
        mip_build(im.rgba, im.w, im.h);                  // the chain is built here, on the decoding thread
        dec_us += now_us() - m0;
    }
    if (ok && (im.w != e.w * e.scale || im.h != e.h * e.scale)) {
        char b[160];
        snprintf(b, sizeof b, "%s.png is %ux%u, the manifest says %ux%u at scale %u", key_name(key).c_str(), im.w, im.h, e.w, e.h, e.scale);
        err = b;
        ok = false;
    }
    return ok;
}

void HdPack::insert(uint64_t key, Image &&im, uint32_t scale)
{
    stats.decoded++;
    Node n;
    n.key = key;
    n.img.w = im.w; n.img.h = im.h; n.img.scale = scale;
    n.img.rgba = std::move(im.rgba);
    n.img.levels = (uint32_t)(mip_words(im.w, im.h, mip_levels(im.w, im.h)) == n.img.rgba.size() ? mip_levels(im.w, im.h) : 1);
    if (n.img.levels > 1) { stats.mipped++; stats.mip_words += n.img.rgba.size() - (size_t)im.w * im.h; }
    bytes_ += n.img.bytes();
    lru_.push_front(std::move(n));
    cache_[key] = lru_.begin();
    while (bytes_ > max_bytes_ && lru_.size() > 1) {
        bytes_ -= lru_.back().img.bytes();
        cache_.erase(lru_.back().key);
        lru_.pop_back();
        stats.evicted++;
    }
}

const HdImage *HdPack::lookup(uint64_t key)
{
    uint64_t t0 = now_us();
    stats.lookups++;
    auto c = cache_.find(key);
    if (c != cache_.end()) {
        stats.hits++;
        lru_.splice(lru_.begin(), lru_, c->second);
        return &c->second->img;
    }
    auto m = map_.find(key);
    if (m == map_.end() || bad_.count(key)) return nullptr;
    Image im;
    std::string err;
    uint64_t io = 0, dec = 0;
    bool ok = read_file(key, m->second, im, err, io, dec);
    stats.sync_io_us += io;
    stats.sync_decode_us += dec;
    if (!ok) {
        bad_[key] = true;
        stats.failed++;
        if (warn_.size() < 64) warn_.push_back(err);
        stats.call_us += now_us() - t0;
        return nullptr;
    }
    stats.hits++;
    insert(key, std::move(im), m->second.scale);
    stats.call_us += now_us() - t0;
    return &lru_.front().img;
}

// ---- the decoder threads ----
void HdPack::start_workers(int n)
{
    if (!workers_.empty() || n < 1) return;
    stop_ = false;
    for (int i = 0; i < n; i++) workers_.emplace_back([this] { worker(); });
}

void HdPack::stop_workers()
{
    if (workers_.empty()) return;
    {
        std::lock_guard<std::mutex> g(mu_);
        stop_ = true;
        urgent_.clear(); bulk_.clear();
    }
    cv_.notify_all();
    for (auto &t : workers_) t.join();
    workers_.clear();
    done_.clear(); done_n_ = 0; queued_.clear();
}

void HdPack::worker()
{
#ifdef _WIN32
    SetThreadPriority(GetCurrentThread(), THREAD_PRIORITY_BELOW_NORMAL);     // the game and the render thread come first
#endif
    for (;;) {
        uint64_t key;
        {
            std::unique_lock<std::mutex> lk(mu_);
            cv_.wait(lk, [this] { return stop_ || !urgent_.empty() || !bulk_.empty(); });
            if (stop_) return;
            std::deque<uint64_t> &q = urgent_.empty() ? bulk_ : urgent_;
            key = q.front();
            q.pop_front();
            auto it = queued_.find(key);
            if (it == queued_.end() || it->second == 3) continue;       // already taken (it was in both queues)
            it->second = 3;
        }
        Done d;
        d.key = key;
        auto m = map_.find(key);                         // read only while the workers run
        uint64_t io = 0, dec = 0;
        d.ok = m != map_.end() && read_file(key, m->second, d.im, d.err, io, dec);
        std::lock_guard<std::mutex> lk(mu_);
        stats_worker_us_ += dec;
        stats_worker_io_us_ += io;
        done_.push_back(std::move(d));
        done_n_ = done_.size();
    }
}

void HdPack::take_done()
{
    std::vector<Done> v;
    uint64_t wus;
    {
        std::lock_guard<std::mutex> lk(mu_);
        v.swap(done_);
        done_n_ = 0;
        wus = stats_worker_us_;
        stats.worker_io_us = stats_worker_io_us_;
        for (Done &d : v) queued_.erase(d.key);
    }
    stats.worker_decode_us = wus;
    for (Done &d : v) {
        auto m = map_.find(d.key);
        if (!d.ok || m == map_.end()) {
            bad_[d.key] = true;
            stats.failed++;
            if (warn_.size() < 64) warn_.push_back(d.err);
            continue;
        }
        insert(d.key, std::move(d.im), m->second.scale);
    }
}

size_t HdPack::outstanding()
{
    std::lock_guard<std::mutex> lk(mu_);
    return queued_.size();
}

const HdImage *HdPack::poll(uint64_t key, bool &pending)
{
    uint64_t t0 = now_us();
    pending = false;
    stats.lookups++;
    if (done_n_.load() != 0) take_done();
    auto c = cache_.find(key);
    if (c != cache_.end()) {
        stats.hits++;
        lru_.splice(lru_.begin(), lru_, c->second);
        stats.call_us += now_us() - t0;
        return &c->second->img;
    }
    if (map_.find(key) == map_.end() || bad_.count(key)) { stats.call_us += now_us() - t0; return nullptr; }
    {
        std::lock_guard<std::mutex> lk(mu_);
        auto q = queued_.find(key);
        if (q == queued_.end()) { queued_[key] = 2; urgent_.push_back(key); stats.queued++; cv_.notify_one(); }
        else if (q->second == 1) { q->second = 2; urgent_.push_back(key); cv_.notify_one(); }     // a bulk entry someone waits for: first
    }
    stats.pending_polls++;
    pending = true;
    stats.call_us += now_us() - t0;
    return nullptr;
}

size_t HdPack::preload(uint64_t max_bytes)
{
    std::vector<uint64_t> keys;
    keys.reserve(map_.size());
    for (auto &kv : map_) keys.push_back(kv.first);
    std::sort(keys.begin(), keys.end());
    uint64_t total = 0;
    size_t n = 0;
    std::lock_guard<std::mutex> lk(mu_);
    for (uint64_t k : keys) {
        const PackEntry &e = map_[k];
        uint64_t b = entry_bytes(e);
        if (total + b > max_bytes) continue;             // a larger one is left to streaming; smaller ones may still fit
        if (cache_.count(k) || queued_.count(k)) continue;
        queued_[k] = 1;
        total += b;
        bulk_.push_back(k);
        n++;
    }
    stats.preloaded += n;
    stats.queued += n;
    cv_.notify_all();
    return n;
}

}  // namespace hd
