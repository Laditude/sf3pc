// Content keys for the textures VDP1 commands name, and the decoded texture cache (docs/SGL_PATH.md section 9.2, phase
// SG3 first half). A texture's identity is its content, not the VRAM address the game's allocator gave it:
//
//   key = 64-bit hash of { colour mode, width, height, the SPD / ECD draw bits, the texel block's bytes, the palette }
//
// The texel block is what CMDSRCA / CMDSIZE / CMDPMOD's colour mode say (4 bits, 8 bits or 16 bits a dot). The palette
// is the RESOLVED colours (RGBA as the sprite layer shows each dot value, tex_resolve), so a key means one picture
// whatever the VDP2 sprite type, colour RAM mode or colour offset in force (keys version 2):
//   mode 0   (4 bits, colour bank)  the 16 colours dots (CMDCOLR bank | n) show as
//   mode 1   (4 bits, look-up table) the 16 words of the table in VDP1 VRAM at CMDCOLR * 8, each resolved
//   modes 2-4 (6, 7, 8 bits, bank)  the 64 / 128 / 256 colours
//   mode 5   (16 bits RGB)          none when the sprite layer shows an RGB dot as itself (SPCTL bit 5); else the
//                                   resolved colour table (a dot without the MSB goes through colour RAM)
// The key does not hold CMDCOLR's own bits, the address or the frame: the same sprite drawn from two places, or with a
// bank that holds the same colours, has one key. It does hold the two draw bits that decide which dots show (CMDPMOD's
// SPD and ECD), so one key is one picture.
//
// Exactness (keys version 2): the keyer diffs VDP1 VRAM against a shadow copy at each drawing start (256-byte chunks,
// SSE2) and stamps the chunks that changed; a texel block is hashed again exactly when a chunk of it changed after its
// hash. No write is missed, whoever made it (DMA, CPU, a CD transfer).
//
// This code reads Saturn memory only through the pointers it is given (VDP1 VRAM 512 KB, colour RAM 4 KB, both in the
// Saturn's byte order); it is the consumer's (the frontend's or a test tool's), not the stream tap's.
#pragma once
#include <cstdint>
#include <list>
#include <memory>
#include <unordered_map>
#include <vector>

namespace scene {

using u8 = uint8_t;
using u16 = uint16_t;
using u32 = uint32_t;
using u64 = uint64_t;

// the VDP2 sprite layer's setting a palette dot is resolved with (SPCTL 0xE0, SPCAOS 0xE6, RAMCTL 0x0E)
struct TexCfg {
    u8 sptype = 0;              // SPCTL bits 3-0
    bool spmixed = false;       // SPCTL bit 5: an RGB dot (MSB set) shows as itself
    u8 spcaos = 0;              // the sprite colour offset (CRAM index += spcaos << 8)
    u8 cram_mode = 1;           // RAMCTL bits 13-12: 0 / 1 15-bit words (1,024 / 2,048), 2 32-bit entries
    static TexCfg from_regs(u16 spctl, u16 spcaos_reg, u16 ramctl);
};

// what a textured command says about its texture
struct TexRef {
    u8 mode = 0;                // CMDPMOD bits 5-3 (0-5)
    u16 w = 0, h = 0;           // dots
    u32 addr = 0;               // texel block's byte address in VDP1 VRAM (CMDSRCA * 8)
    u32 nbytes = 0;             // its size in bytes
    u16 colr = 0, pmod = 0;     // CMDCOLR, CMDPMOD
    u8 variant() const { return (u8)((pmod >> 6) & 3); }    // bit 0: transparent dots drawn (SPD), bit 1: end codes off (ECD)
};
// the texture a command's words name: false for a command that is not textured (types 0-3 are), a mode past 5 or a size of 0
bool tex_parse(const u8 *cmd, TexRef &out);

struct TexKey {
    u64 key = 0;                // the content key
    u64 texel_hash = 0, pal_hash = 0;
    TexRef ref;
};

struct TexKeyStats {
    u64 lookups = 0;            // commands asked for
    u64 frame_hits = 0;         // answered from this frame's table (the same texture drawn again in the frame)
    u64 first_seen = 0;         // a texel block (address, size) never seen before: hashed
    u64 clean = 0;              // seen before, no chunk of it changed since its hash: same
    u64 dirty = 0;              // a chunk changed: hashed again
    u64 hashed_bytes = 0, pal_hashes = 0;
    u64 diffs = 0, diff_chunks = 0;     // VRAM diffs run (one a drawing start), 256-byte chunks found changed in all
    u64 diff_ticks = 0;         // TSC ticks spent in the diffs
    u64 audit_stale = 0;        // (audit only) a clean verdict but the block's bytes differ from the copy of its last hash
    u64 audit_checks = 0, audit_dirty_same = 0;
    u64 audit_bytes = 0;        // bytes a whole-block compare at each use would have read (the cost of option (a))
    u64 evicted = 0;
};

class TexKeyer {
public:
    // entries kept (one per texel block address and size seen); older ones leave first
    explicit TexKeyer(size_t max_entries = 262144);
    // a drawing start: diffs VDP1 VRAM (512 KB) against the keyer's shadow copy; every key() of this drawing start sees it
    void begin_frame(u32 frame_no, const u8 *vram);
    // the key of the texture a command (32 bytes, Saturn order) names; false when it names none
    bool key(const u8 *cmd, const u8 *vram, const u8 *cram, const TexCfg &cfg, TexKey &out);
    // check mode: a copy of each block as last hashed is kept and compared (whole block) at every use that the diff calls
    // clean; a difference is counted in stats.audit_stale. Costs time (audit_ticks, to subtract) and memory.
    void set_audit(bool on) { audit_ = on; }
    TexKeyStats stats;
    u64 audit_ticks = 0;        // TSC ticks spent in the audit's whole-block compares
    // the 256-byte VRAM chunks the last begin_frame found changed (indices 0-2047), for tools
    const std::vector<u16> &changed_chunks() const { return changed_; }
    // the texel hash alone and the palette hash alone, for tools that name changes
    static u64 hash_bytes(const u8 *p, size_t n, u64 seed);
private:
    struct Ent {                // a texel block seen: address and size
        u64 hash = 0;
        u32 last_frame = 0;     // the drawing start it was last asked for
        u32 hash_frame = 0;     // the drawing start whose VRAM its hash is of
        std::vector<u8> copy;   // (audit only) the bytes hashed
    };
    struct FSlot { u32 stamp = 0; u32 addr = 0, nbytes = 0, colr = 0; u8 mode = 0, var = 0; u16 w = 0, h = 0; TexKey k; };
    struct PSlot { u32 stamp = 0; u32 id = 0; u64 hash = 0; };
    u64 texel_hash(const u8 *vram, const TexRef &r);
    u64 palette_hash(const TexRef &r, u32 colr_eff, const u8 *vram, const u8 *cram, const TexCfg &cfg);
    u64 cram_view_hash(const u8 *cram, const TexCfg &cfg);
    void trim();
    u32 frame_ = 0;
    bool audit_ = false;
    std::unordered_map<u64, Ent> ents_;     // addr << 20 | nbytes
    size_t max_entries_;
    std::vector<FSlot> table_;
    std::vector<PSlot> ptable_;
    std::vector<u8> tmp_, shadow_;
    std::vector<u32> chunk_stamp_;          // per 256-byte VRAM chunk: the drawing start that last saw it change
    std::vector<u16> changed_;
    u32 cram_view_stamp_ = 0;
    u64 cram_view_ = 0;
};

// ---- the decoded cache ----
// RGBA8 of a texture as the sprite layer would show an untransformed copy: a dot is VDP1's value (a colour code or an
// RGB word) resolved through the sprite layer's VDP2 setting; dots VDP1 leaves undrawn (transparent code, end code, the
// rest of a row after the second end code) and a resolved dot of 0 have alpha 0. Packed R | G << 8 | B << 16 | A << 24.
struct Decoded {
    u16 w = 0, h = 0;
    std::vector<u32> rgba;
    size_t bytes() const { return rgba.size() * 4 + sizeof(Decoded); }
};
// the sprite layer's colour for one VDP1 dot value (0 and nothing else: alpha 0)
u32 tex_resolve(u16 dot, const u8 *cram, const TexCfg &cfg);
// VDP1's dot value at (u, v) of the stored texture under the command's draw bits; false: not drawn; *end: an end code
bool tex_dot(const TexRef &r, const u8 *vram, int u, int v, u16 &out, bool &end);
bool tex_decode(const TexRef &r, const u8 *vram, const u8 *cram, const TexCfg &cfg, Decoded &out);

struct TexCacheStats {
    u64 lookups = 0, hits = 0, inserted = 0, evicted = 0, decoded_bytes = 0;
};
class TexCache {
public:
    explicit TexCache(size_t max_bytes = 64u << 20) : max_bytes_(max_bytes) {}
    // the entry for (key, the command's variant) or null
    const Decoded *find(u64 key, u8 variant);
    const Decoded *insert(u64 key, u8 variant, Decoded &&d);
    size_t bytes() const { return bytes_; }
    size_t entries() const { return map_.size(); }
    TexCacheStats stats;
private:
    struct Node { u64 id; Decoded d; };
    std::list<Node> lru_;                                   // most recent first
    std::unordered_map<u64, std::list<Node>::iterator> map_;
    size_t bytes_ = 0, max_bytes_;
};

}  // namespace scene
