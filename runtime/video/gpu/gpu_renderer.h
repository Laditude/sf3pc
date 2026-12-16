// The GPU renderer (SDL3 GPU API: D3D12 or Vulkan): a VdpSnapshot in, a composed frame out (an RGBA8 texture at the
// internal resolution), then an output pass that scales it into a target with filters and a CRT look.
//
// Per frame: the CPU walks the VDP1 command list and bins it into tiles (vdp1_setup), decodes VDP2's registers and
// per-line parameters (vdp2_setup) and uploads them with VDP1 VRAM, VDP2 VRAM and colour RAM (Saturn byte order) as
// storage buffers; three compute passes follow: VDP1 end codes (only when a texture holds end codes), the VDP1 tile
// rasteriser, VDP2 composition. See README.md.
#pragma once
#include "../ref/vdp_snapshot.h"
#include "vdp1_setup.h"
#include "vdp2_setup.h"
#include <SDL3/SDL.h>
#include <algorithm>
#include <list>
#include <map>
#include <string>
#include <vector>

namespace vdpgpu {

// SG4c: an HD texture image as the renderer takes it (hd::HdImage's layout): w x h pixels R | G << 8 | B << 16 | A << 24, `scale` pixels
// to an original dot. The pointer need only live until the call returns (the renderer copies what it keeps).
struct HdTexture {
    uint32_t w = 0, h = 0, scale = 1;
    uint32_t levels = 1;            // hdmip: mip levels after level 0 in rgba: level k is ceil(prev / 2) a side, down to 1 x 1 (hd::mip_dim)
    const uint32_t *rgba = nullptr; // w * h pixels of level 0, then the other levels (levels > 1)
    uint32_t flags = 0;             // HDT_ALPHA: the image's alpha is drawn as coverage (the smooth fonts, app/fontpack.h)
};
// an HD image whose alpha is coverage: its dots blend with the VDP2 layer below (vdp2_compose.hlsl); the others use alpha 0 only for
// "keep the original's colour"
#define HDT_ALPHA 1u
// returns 1: `out` is the image; 0: the pack has none (the renderer remembers that); -1: not ready yet (still being decoded: the draw uses the
// original now and the renderer asks again in a later frame)
typedef int (*HdFetch)(void *ctx, uint32_t host_id, HdTexture &out);

// hd_cmd's result may carry these beside the host id (bits 0-29): a character sprite whose outline is drawn smooth (2: the lighter cut)
#define HDC_OUTLINE   0x80000000u
#define HDC_OUTLINE_L 0x40000000u
// HDC_OUTLINE_L alone, with an HDT_ALPHA image: the dots drawn are the image's own (its shape differs from the original's: the Japanese English letters)
#define HDC_OWNSHAPE  0x40000000u

struct RenderOptions {
    int scale = 1;                  // internal resolution 1-8
    bool mesh_transparency = false; // mesh drawn as 50% transparency (two compositions averaged by the output pass)
    bool texture_filter = false;    // bilinear filtering of VDP1's RGB textures
    const uint16_t *fb_override = nullptr;   // 1x only: compose over this 512 x 256 framebuffer (VDP1 skipped)
    // the replay's test oracles only (see Vdp1SetupOptions): extra VDP1 VRAM copies, per-command copy, list cut-off
    std::vector<const uint8_t *> vram_copies;
    std::map<uint32_t, std::pair<int, bool>> cmd_copy;
    int max_cmds = 1 << 30;
    // SG4b: float polygons for the list's marker commands (Vdp1SetupOptions)
    const enh::FPoly *fpolys = nullptr;
    uint32_t nfpolys = 0;
    // SG4c (docs/SGL_PATH.md section 9.9; all need fpolys):
    bool persp = false;             // perspective-correct mapping of the textured float polygons whose corners are coplanar
    bool color24 = false;           // Gouraud at 8 bits in the 24-bit colour plane
    // (16 Dec 2026, W0 A) the PC's widescreen: the dots added on each side of the 4:3 picture (the game's sf3_pc_wide_pad, at most
    // 120; none in the 640-dot modes: Vdp2Frame::pad). The frame is that much wider (base_w), VDP1 drawn moved right by it and VDP2's
    // layers over the sides. wide_bars: the sides black (the game's sf3_pc_wide_bars, a picture whose background ends at the 4:3 edge;
    // also while a film plays). Neither with fb_override
    int wide_pad = 0;
    bool wide_bars = false;
    // HD textures: per float polygon the host texture id whose pack image replaces the polygon's colours (0: none), and the fetch
    // for an id the renderer has not got resident (called once an id; the 24-bit plane is on when this is set)
    const uint32_t *fpoly_hd = nullptr;
    HdFetch hd_fetch = nullptr;
    void *hd_ctx = nullptr;
    // SG4d: the same for the exact path's textured commands: called once a textured command with its 32 bytes (as the list holds
    // them) while the frame's records are made; returns the host texture id whose pack image replaces its colours (0: none).
    // Needs hd_fetch; works with or without float polygons.
    uint32_t (*hd_cmd)(void *ctx, const uint8_t *cmd) = nullptr;
};

// what the HD texture pool holds (GpuRenderer::hd_stats)
struct HdStats {
    uint64_t pool_bytes = 0;        // the GPU pixel pool's size
    uint64_t used_bytes = 0;        // pixels resident now
    uint32_t images = 0;            // images resident now
    uint64_t uploads = 0, upload_bytes = 0;     // images (and their bytes) uploaded in all
    uint32_t resets = 0;            // times the pool was emptied (a new buffer)
    uint64_t evicted = 0;           // images dropped for room (least recently used first; SG4d)
    uint64_t pool_full = 0;         // draws that fell back to the original because no room could be made (all that is left is in use this frame)
    uint32_t table_bytes = 0;
    uint64_t pending = 0;           // draws that used the original because the image was not decoded yet, or the frame's upload budget was spent
    uint64_t acquire_us = 0;        // time in hd_acquire in all (the fetch, the copy into the staging array and the pool's bookkeeping)
    uint64_t fetch_us = 0;          // of it: inside the fetch callback
    uint32_t budget_frames = 0;     // frames that spent their whole upload budget
};

struct FrameInfo {
    double cpu_ms = 0;              // command list, binning, VDP2 decode
    int commands = 0, records = 0, tile_entries = 0, ec_lines = 0;
    uint32_t upload_bytes = 0;      // bytes uploaded (the memories' changed pages and the frame's own data)
    int out_w = 0, out_h = 0, base_w = 0, base_h = 0;
    bool mesh = false;
    int fquads = 0, fquads_tex = 0, persp_polys = 0, hd_polys = 0, hd_cmds = 0;   // SG4c: float polygons; textured; perspective-mapped; drawn from an HD image; exact commands drawn from one
    bool plane = false;             // the 24-bit plane was on
};

enum ScaleMode { SCALE_INTEGER = 0, SCALE_FIT = 1, SCALE_STRETCH = 2 };
enum FilterMode { FILTER_SHARP = 0, FILTER_SHARP_BILINEAR = 1, FILTER_SMOOTH = 2 };

struct PresentOptions {
    int scale_mode = SCALE_INTEGER;
    int filter = FILTER_SHARP;
    float crt = 0;                  // CRT strength 0..1
    // the film scaler: a bicubic over the film's picture (rectangle in dots of the 1x frame) instead of the filter;
    // nothing outside the rectangle changes. Off: the pass is exactly as without it
    bool film = false;
    int film_mode = 1;                   // (11 Dec 2026) 1 the bicubic, 2 the edge-directed upscale (present.hlsl film_sample_edge)
    float film_rect[4] = {0, 0, 0, 0};   // x0, y0, x1, y1 (x1, y1 exclusive)
    bool overlay = false;           // the PC's own menu (set_overlay's image) over the picture, after the filter and the CRT look
};

class GpuRenderer {
public:
    // driver: nullptr (SDL's choice), "direct3d12" or "vulkan"
    bool init(const char *driver, bool debug, std::string &err);
    void shutdown();
    SDL_GPUDevice *device() const { return dev; }
    const char *driver_name() const;
    // upload only the changed pages of VRAM and colour RAM (default); false: everything every frame (comparisons)
    bool partial_uploads = true;
    bool hd_flush = false;          // the images changed under their ids (another text font): the next frame fetches them again
    uint32_t hd_pool_mb = 128;      // SG4c: the HD pixel pool (a linear atlas in one GPU buffer); set before the first HD frame
    HdStats hd_stats;
    uint32_t hd_upload_budget_mb = 0;   // hdstream: most MB of new HD images copied into the pool in one frame (0: no limit); the rest wait for the next
    uint64_t hd_frame_words = 0;        // words fetched this frame

    // records uploads and the compute passes for one frame into cmd
    bool render(SDL_GPUCommandBuffer *cmd, const vdpref::VdpSnapshot &s, const RenderOptions &o, FrameInfo *info);
    SDL_GPUTexture *output(int i) const { return out_tex[i]; }
    bool output_blended() const { return last_mesh_blend; }
    int out_w = 0, out_h = 0, base_w = 0, base_h = 0;

    // synchronous readbacks of the last frame (own command buffers): RGB 8 bits per channel; the framebuffer
    bool read_output(std::vector<uint8_t> &rgb, int which = 0);
    bool read_fb(std::vector<uint16_t> &fb, int &w, int &h, std::vector<uint16_t> *fb_hi = nullptr);
    bool read_ec(std::vector<uint32_t> &ec);     // debugging: the end-code table of the last frame
    bool read_plane(std::vector<uint32_t> &pl);  // SG4c: the 24-bit plane of the last frame (0 or bit 31 | 0x00BBGGRR a dot; empty when it was off)

    // output pass into target (RGBA8 or the format given to init_present) of tw x th
    bool init_present(SDL_GPUTextureFormat target_format);
    void present(SDL_GPUCommandBuffer *cmd, SDL_GPUTexture *target, uint32_t tw, uint32_t th, const PresentOptions &p);
    // aspect: the picture's shape for SCALE_FIT (4:3, wider with the widescreen's sides: picture_aspect())
    static void viewport_for(int mode, int base_w, int base_h, uint32_t tw, uint32_t th, float vp[4], float aspect = 4.0f / 3.0f);
    // (W0 A) the last frame's sides (1x dots, each side) and its 4:3 picture's width: base_w = core_w + 2 pad_w
    int pad_w = 0, core_w = 320;
    bool bars_on = false;
    float picture_aspect() const { return 4.0f / 3.0f * (float)(core_w + 2 * pad_w) / (float)std::max(1, core_w); }
    // the overlay (the Escape menu, runtime/app/menu.cpp): W x H pixels 0xAABBGGRR, premultiplied, stretched over the picture's
    // viewport when PresentOptions::overlay is set; uploaded now (its own command buffer). false: no device or no memory
    bool set_overlay(const uint32_t *rgba, uint32_t w, uint32_t h);

private:
    SDL_GPUDevice *dev = nullptr;
    SDL_GPUShaderFormat fmt = 0;
    SDL_GPUComputePipeline *p_lines = nullptr, *p_ec = nullptr, *p_raster = nullptr, *p_fill = nullptr, *p_compose = nullptr, *p_prep = nullptr;
    SDL_GPUGraphicsPipeline *p_present = nullptr;
    SDL_GPUTexture *ui_tex = nullptr;   // the overlay's image (set_overlay)
    uint32_t ui_w = 0, ui_h = 0;
    SDL_GPUSampler *sampler = nullptr;
    struct Buf { SDL_GPUBuffer *b = nullptr; uint32_t size = 0; bool fresh = false; };
    std::vector<uint8_t> shadow[3];     // VDP1 VRAM, VDP2 VRAM, colour RAM as last uploaded (partial uploads)
    uint32_t upload_bytes = 0;
    enum { B_VRAM1, B_VRAM2, B_CRAM, B_CMDS, B_RANGES, B_TILECMDS, B_TILELIST, B_ECCMD, B_ECEND, B_LINEBASE, B_LINES, B_FB, B_FC,
           B_LP, B_PREP, B_FB24, B_HDPIX, B_COUNT };
    Buf bufs[B_COUNT];
    SDL_GPUTransferBuffer *up = nullptr;
    uint32_t up_size = 0;
    SDL_GPUTexture *out_tex[2] = {nullptr, nullptr};
    int tex_w = 0, tex_h = 0;
    int fb_w = 0, fb_h = 0;
    bool last_mesh_blend = false;
    Vdp1Frame v1;
    Vdp2Frame v2;
    uint32_t plane_flags = 0;           // PL_* of the frame being rendered (0: the 24-bit plane is off)
    // SG4c/SG4d HD pool: the images resident (host id -> image), the table, the free spans, what is waiting for upload.
    // An image is evicted (least recently used first) only when it was not used in the frame being made: that frame's records
    // name its slot.
    struct HdImg { uint32_t slot, first, words, last_use; std::list<uint32_t>::iterator lru; };
    std::map<uint32_t, HdImg> hd_img;
    std::list<uint32_t> hd_lru;         // ids, least recently used first
    std::map<uint32_t, uint32_t> hd_free;   // free spans of the pool: first word -> words
    std::vector<uint32_t> hd_free_slots;    // table slots (1-based) of evicted images
    std::vector<uint32_t> hd_tab;       // HD_TAB_WORDS a slot
    std::vector<uint32_t> hd_stage;     // pixels fetched this frame, waiting for the upload
    struct HdPending { uint32_t pool_word, stage_word, words; };
    std::vector<HdPending> hd_pending;
    std::map<uint32_t, bool> hd_none;   // ids with no image
    uint32_t hd_frame = 0;              // frames made with HD on (an image used in this one is not evicted)
    uint64_t hd_used_words = 0;
    bool hd_tab_dirty = false;
    uint32_t hd_acquire(uint32_t id, const RenderOptions &o);
    bool hd_alloc(uint32_t words, uint32_t &first);
    void hd_evict_one();
    void hd_reset();

    SDL_GPUComputePipeline *make_compute(const unsigned char *dxil, size_t dxil_n, const unsigned char *spv, size_t spv_n,
                                         int ro_bufs, int rw_bufs, int rw_tex, int tx, const char *name, std::string &err);
    bool ensure_buf(int i, uint32_t size, SDL_GPUBufferUsageFlags usage);
    bool ensure_out(int w, int h);
    void run_vdp1(SDL_GPUCommandBuffer *cmd, uint32_t mesh_parity);
    void run_vdp2(SDL_GPUCommandBuffer *cmd, int which, uint32_t filter);
};

}  // namespace vdpgpu
