// The texture service (docs/SGL_PATH.md section 9.7): what a back end calls to identify a frame's textures and ask for
// their HD replacements. It owns the exact keyer (texkey.h), the decoded cache, the host texture ids, the pack and the
// dump. Pure consumer code: it reads VDP1 VRAM and colour RAM only through the pointers it is given.
//
//   svc.begin_frame(n, vram);                            once at the drawing start (diffs VRAM: keys are exact)
//   svc.bind_frame(frame, vram, cram, cfg, handles);     a TexHandle per record (scene_list.h), or per command:
//   svc.bind(cmd, vram, cram, cfg, handle);
//   const hd::HdImage *img = svc.hd(handle);             the pack's replacement (null: draw the original)
//
// The exact back end and the original slave never see handles or host ids.
#pragma once
#include "hdpack.h"
#include "../scene/scene_list.h"
#include "../scene/texkey.h"
#include <string>
#include <unordered_map>
#include <vector>

namespace hd {

// key -> host texture id (from 1, in order of first sight, stable within a run)
class HostIds {
public:
    uint32_t get(uint64_t key);                 // assigns on first sight
    uint32_t find(uint64_t key) const;          // 0: none yet
    size_t size() const { return keys_.size(); }
    uint64_t key_of(uint32_t id) const { return id && id <= keys_.size() ? keys_[id - 1] : 0; }
private:
    std::unordered_map<uint64_t, uint32_t> map_;
    std::vector<uint64_t> keys_;
};

struct HitInfo { uint64_t lookups = 0, hits = 0; uint32_t w = 0, h = 0; };

class TexService {
public:
    TexService();
    bool load_pack(const std::string &dir, std::string &err);
    bool set_dump(const std::string &dir, std::string &err);     // --tex-dump: every key's PNG and the manifest
    void finish();                                               // writes the dump's manifest
    bool pack_on() const { return pack_.loaded(); }
    bool dump_on() const { return dump_on_; }

    void begin_frame(uint32_t n, const uint8_t *vram) { keyer_.begin_frame(n, vram); }
    // the key and host id of the texture a command names (false: it names none)
    bool bind(const uint8_t *cmd, const uint8_t *vram, const uint8_t *cram, const scene::TexCfg &cfg, scene::TexHandle &h,
              scene::TexKey *kout = nullptr);
    // a handle for each of the frame's records (parallel to recs; a non-textured or end/skipped command: host_id 0) and the
    // backdrop's. Also stored in the frame when it is not const (frame.tex / backdrop_tex).
    void bind_frame(const scene::SceneFrame &f, const uint8_t *vram, const uint8_t *cram, const scene::TexCfg &cfg,
                    std::vector<scene::TexHandle> &out, scene::TexHandle *backdrop = nullptr);
    // the decoded picture of a texture as keyed now (cached by key and variant)
    const scene::Decoded *decoded(const scene::TexKey &k, const uint8_t *vram, const uint8_t *cram, const scene::TexCfg &cfg);
    // the pack's replacement for the texture (counts the lookup per key); null: none
    const HdImage *hd(const scene::TexHandle &h);
    const HdImage *hd(uint64_t key);
    // hdstream: the same without waiting; with decoder threads running (pack().start_workers) a missing image is queued and the
    // answer is null with `pending` set; without them it is decoded here, as hd() does
    const HdImage *hd_poll(uint64_t key, bool &pending);

    scene::TexKeyer &keyer() { return keyer_; }
    scene::TexCache &cache() { return cache_; }
    HostIds &ids() { return ids_; }
    HdPack &pack() { return pack_; }
    const std::unordered_map<uint64_t, HitInfo> &hit_info() const { return hits_; }
    uint64_t dumped() const { return dumped_.size(); }
private:
    scene::TexKeyer keyer_;
    scene::TexCache cache_;
    HostIds ids_;
    HdPack pack_;
    std::unordered_map<uint64_t, HitInfo> hits_;
    bool dump_on_ = false;
    std::string dump_dir_;
    std::unordered_map<uint64_t, PackEntry> dumped_;
    std::vector<std::pair<uint64_t, PackEntry>> dump_order_;
    uint32_t dump_fail_ = 0;
};

}  // namespace hd
