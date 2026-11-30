// The texture service: see texsvc.h.
#include "texsvc.h"
#include "png.h"
#include <algorithm>
#include <cstdio>
#include <filesystem>

namespace hd {

uint32_t HostIds::get(uint64_t key)
{
    auto it = map_.find(key);
    if (it != map_.end()) return it->second;
    keys_.push_back(key);
    uint32_t id = (uint32_t)keys_.size();
    map_[key] = id;
    return id;
}

uint32_t HostIds::find(uint64_t key) const
{
    auto it = map_.find(key);
    return it == map_.end() ? 0 : it->second;
}

TexService::TexService() {}

bool TexService::load_pack(const std::string &dir, std::string &err) { return pack_.load(dir, err); }

bool TexService::set_dump(const std::string &dir, std::string &err)
{
    std::error_code ec;
    std::filesystem::create_directories(dir, ec);
    if (ec) { err = "cannot create " + dir + ": " + ec.message(); return false; }
    dump_dir_ = dir;
    dump_on_ = true;
    return true;
}

void TexService::finish()
{
    if (!dump_on_) return;
    std::vector<std::pair<uint64_t, PackEntry>> v = dump_order_;
    std::sort(v.begin(), v.end(), [](auto &a, auto &b) { return a.first < b.first; });
    std::string err;
    if (!manifest_write(dump_dir_ + "/manifest.txt", v, err)) fprintf(stderr, "sf3pc: --tex-dump: %s\n", err.c_str());
    dump_on_ = false;
}

const scene::Decoded *TexService::decoded(const scene::TexKey &k, const uint8_t *vram, const uint8_t *cram, const scene::TexCfg &cfg)
{
    const scene::Decoded *d = cache_.find(k.key, k.ref.variant());
    if (d) return d;
    scene::Decoded nd;
    scene::tex_decode(k.ref, vram, cram, cfg, nd);
    return cache_.insert(k.key, k.ref.variant(), std::move(nd));
}

bool TexService::bind(const uint8_t *cmd, const uint8_t *vram, const uint8_t *cram, const scene::TexCfg &cfg, scene::TexHandle &h,
                      scene::TexKey *kout)
{
    scene::TexKey k;
    h = scene::TexHandle();
    uint16_t ctrl = (uint16_t)(cmd[0] << 8 | cmd[1]);
    if ((ctrl & 0x8000) || (ctrl >> 12 & 4)) return false;           // the end command; a skipped command draws nothing
    if (!keyer_.key(cmd, vram, cram, cfg, k)) return false;
    h.vram = k.ref.addr;
    h.w = k.ref.w; h.h = k.ref.h;
    h.mode = k.ref.mode;
    h.variant = k.ref.variant();
    h.palette = k.ref.colr;
    h.key = k.key;
    h.host_id = ids_.get(k.key);
    if (dump_on_ && !dumped_.count(k.key)) {
        const scene::Decoded *d = decoded(k, vram, cram, cfg);
        Image im;
        im.w = d->w; im.h = d->h; im.rgba = d->rgba;
        std::string err;
        if (png_write(dump_dir_ + "/" + key_name(k.key) + ".png", im, err)) {
            PackEntry e{k.ref.w, k.ref.h, 1};
            dumped_[k.key] = e;
            dump_order_.push_back({k.key, e});
        } else if (dump_fail_++ < 5) fprintf(stderr, "sf3pc: --tex-dump: %s\n", err.c_str());
    }
    if (kout) *kout = k;
    return true;
}

void TexService::bind_frame(const scene::SceneFrame &f, const uint8_t *vram, const uint8_t *cram, const scene::TexCfg &cfg,
                            std::vector<scene::TexHandle> &out, scene::TexHandle *backdrop)
{
    out.assign(f.recs.size(), scene::TexHandle());
    if (backdrop) {
        *backdrop = scene::TexHandle();
        if (f.st.backdrop) bind(f.st.backdrop_cmd.w, vram, cram, cfg, *backdrop);
    }
    for (size_t i = 0; i < f.recs.size(); i++) bind(f.recs[i].w, vram, cram, cfg, out[i]);
}

const HdImage *TexService::hd(uint64_t key)
{
    if (!pack_.loaded() || !key) return nullptr;
    HitInfo &hi = hits_[key];
    hi.lookups++;
    const HdImage *im = pack_.lookup(key);
    if (im) hi.hits++;
    return im;
}

const HdImage *TexService::hd_poll(uint64_t key, bool &pending)
{
    pending = false;
    if (!pack_.loaded() || !key) return nullptr;
    if (!pack_.async()) return hd(key);
    HitInfo &hi = hits_[key];
    hi.lookups++;
    const HdImage *im = pack_.poll(key, pending);
    if (im) hi.hits++;
    return im;
}

const HdImage *TexService::hd(const scene::TexHandle &h)
{
    const HdImage *im = hd(h.key);
    if (im) { HitInfo &hi = hits_[h.key]; hi.w = h.w; hi.h = h.h; }
    return im;
}

}  // namespace hd
