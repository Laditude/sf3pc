// The GPU renderer (see gpu_renderer.h).
#include "gpu_renderer.h"
#include <iterator>
#include "gpu_shared.h"
#include "shaders_gen.h"
#include <algorithm>
#include <cmath>
#include <cstring>
#include <chrono>
#include <cstdlib>
#include <functional>

namespace vdpgpu {
using namespace vdpref;
int g_dbg_override = -1;     // hdxdots test hook: when >= 0 it replaces VDPGPU_DEBUG (the compare re-renders a frame in the shader's debug modes 5-8)

namespace {
struct Vdp1Params {
    uint32_t scale, area_w, area_h, tiles_x, er_x0, er_x1, er_y0, er_y1, ewdr, eos, mesh_parity, ec_lines, pad[4];
};
struct Vdp2Params {
    uint32_t scale, out_w, out_h, fb_w, fb_h, filter, pad0, plane;
    uint32_t wpad, core_w, bars, pad1;          // (W0 A) vdp2_common.hlsli q_wpad, q_core_w, q_bars
};
struct PresentParams {
    float src_w, src_h, base_w, base_h, dst_w, dst_h, crt, blend;
    uint32_t filter, film, ui;
    float ui_side;                              // (W0 A) present.hlsl ui_side
    float film_x0, film_y0, film_x1, film_y1;
};
const SDL_GPUBufferUsageFlags RO = SDL_GPU_BUFFERUSAGE_COMPUTE_STORAGE_READ;
const SDL_GPUBufferUsageFlags RW = SDL_GPU_BUFFERUSAGE_COMPUTE_STORAGE_READ | SDL_GPU_BUFFERUSAGE_COMPUTE_STORAGE_WRITE;
}  // namespace

const char *GpuRenderer::driver_name() const { return dev ? SDL_GetGPUDeviceDriver(dev) : "none"; }

SDL_GPUComputePipeline *GpuRenderer::make_compute(const unsigned char *dxil, size_t dxil_n, const unsigned char *spv,
                                                  size_t spv_n, int ro_bufs, int rw_bufs, int rw_tex, int tx,
                                                  const char *name, std::string &err)
{
    SDL_GPUComputePipelineCreateInfo ci;
    SDL_zero(ci);
    if (fmt & SDL_GPU_SHADERFORMAT_DXIL) { ci.code = dxil; ci.code_size = dxil_n; ci.format = SDL_GPU_SHADERFORMAT_DXIL; }
    else { ci.code = spv; ci.code_size = spv_n; ci.format = SDL_GPU_SHADERFORMAT_SPIRV; }
    ci.entrypoint = "main";
    ci.num_readonly_storage_buffers = (Uint32)ro_bufs;
    ci.num_readwrite_storage_buffers = (Uint32)rw_bufs;
    ci.num_readwrite_storage_textures = (Uint32)rw_tex;
    ci.num_uniform_buffers = 1;
    ci.threadcount_x = (Uint32)tx;
    ci.threadcount_y = tx == 16 ? 16 : 1;
    ci.threadcount_z = 1;
    SDL_GPUComputePipeline *p = SDL_CreateGPUComputePipeline(dev, &ci);
    if (!p) err = std::string(name) + ": " + SDL_GetError();
    return p;
}

bool GpuRenderer::init(const char *driver, bool debug, std::string &err)
{
    dev = SDL_CreateGPUDevice(SDL_GPU_SHADERFORMAT_DXIL | SDL_GPU_SHADERFORMAT_SPIRV, debug, driver);
    if (!dev) { err = std::string("SDL_CreateGPUDevice: ") + SDL_GetError(); return false; }
    fmt = SDL_GetGPUShaderFormats(dev);
    if (!SDL_GPUTextureSupportsFormat(dev, SDL_GPU_TEXTUREFORMAT_R8G8B8A8_UNORM, SDL_GPU_TEXTURETYPE_2D,
                                      SDL_GPU_TEXTUREUSAGE_SAMPLER | SDL_GPU_TEXTUREUSAGE_COMPUTE_STORAGE_WRITE)) {
        err = "RGBA8 storage textures not supported";
        return false;
    }
#define SH(n) sh_##n##_dxil, sizeof(sh_##n##_dxil), sh_##n##_spv, sizeof(sh_##n##_spv)
    p_lines = make_compute(SH(vdp1_lines), 3, 1, 0, 64, "vdp1_lines", err);
    if (!p_lines) return false;
    p_ec = make_compute(SH(vdp1_ec), 5, 1, 0, 64, "vdp1_ec", err);
    if (!p_ec) return false;
    p_raster = make_compute(SH(vdp1_raster), 8, 2, 0, 256, "vdp1_raster", err);
    if (!p_raster) return false;
    p_fill = make_compute(SH(vdp1_fill), 3, 2, 0, 64, "vdp1_fill", err);
    if (!p_fill) return false;
    p_compose = make_compute(SH(vdp2_compose), 7, 0, 1, 16, "vdp2_compose", err);
    if (!p_compose) return false;
    p_prep = make_compute(SH(vdp2_prep), 5, 1, 0, 16, "vdp2_prep", err);
    if (!p_prep) return false;
    SDL_GPUSamplerCreateInfo si;
    SDL_zero(si);
    si.min_filter = SDL_GPU_FILTER_LINEAR;
    si.mag_filter = SDL_GPU_FILTER_LINEAR;
    si.mipmap_mode = SDL_GPU_SAMPLERMIPMAPMODE_NEAREST;
    si.address_mode_u = si.address_mode_v = si.address_mode_w = SDL_GPU_SAMPLERADDRESSMODE_CLAMP_TO_EDGE;
    sampler = SDL_CreateGPUSampler(dev, &si);
    if (!sampler) { err = std::string("sampler: ") + SDL_GetError(); return false; }
    return true;
}

void GpuRenderer::shutdown()
{
    if (!dev) return;
    SDL_WaitForGPUIdle(dev);
    for (auto &b : bufs) if (b.b) { SDL_ReleaseGPUBuffer(dev, b.b); b = Buf(); }
    for (auto &t : out_tex) if (t) { SDL_ReleaseGPUTexture(dev, t); t = nullptr; }
    if (up) SDL_ReleaseGPUTransferBuffer(dev, up);
    if (p_ec) SDL_ReleaseGPUComputePipeline(dev, p_ec);
    if (p_lines) SDL_ReleaseGPUComputePipeline(dev, p_lines);
    if (p_raster) SDL_ReleaseGPUComputePipeline(dev, p_raster);
    if (p_fill) SDL_ReleaseGPUComputePipeline(dev, p_fill);
    if (p_compose) SDL_ReleaseGPUComputePipeline(dev, p_compose);
    if (p_prep) SDL_ReleaseGPUComputePipeline(dev, p_prep);
    if (p_present) SDL_ReleaseGPUGraphicsPipeline(dev, p_present);
    if (sampler) SDL_ReleaseGPUSampler(dev, sampler);
    SDL_DestroyGPUDevice(dev);
    dev = nullptr;
}

bool GpuRenderer::ensure_buf(int i, uint32_t size, SDL_GPUBufferUsageFlags usage)
{
    size = std::max<uint32_t>(size, 16);
    if (bufs[i].b && bufs[i].size >= size) return true;
    if (bufs[i].b) SDL_ReleaseGPUBuffer(dev, bufs[i].b);
    uint32_t n = std::max(size, bufs[i].size + bufs[i].size / 2);
    SDL_GPUBufferCreateInfo bi;
    SDL_zero(bi);
    bi.usage = usage;
    bi.size = n;
    bufs[i].b = SDL_CreateGPUBuffer(dev, &bi);
    bufs[i].size = bufs[i].b ? n : 0;
    bufs[i].fresh = true;
    return bufs[i].b != nullptr;
}

bool GpuRenderer::ensure_out(int w, int h)
{
    if (out_tex[0] && tex_w == w && tex_h == h) return true;
    for (auto &t : out_tex) if (t) { SDL_ReleaseGPUTexture(dev, t); t = nullptr; }
    SDL_GPUTextureCreateInfo ti;
    SDL_zero(ti);
    ti.type = SDL_GPU_TEXTURETYPE_2D;
    ti.format = SDL_GPU_TEXTUREFORMAT_R8G8B8A8_UNORM;
    ti.usage = SDL_GPU_TEXTUREUSAGE_SAMPLER | SDL_GPU_TEXTUREUSAGE_COMPUTE_STORAGE_WRITE;
    ti.width = (Uint32)w;
    ti.height = (Uint32)h;
    ti.layer_count_or_depth = 1;
    ti.num_levels = 1;
    for (auto &t : out_tex) if (!(t = SDL_CreateGPUTexture(dev, &ti))) return false;
    tex_w = w; tex_h = h;
    return true;
}

bool GpuRenderer::render(SDL_GPUCommandBuffer *cmd, const VdpSnapshot &s, const RenderOptions &o, FrameInfo *info)
{
    Uint64 t0 = SDL_GetPerformanceCounter();
    vdp2_setup(s, v2, o.fb_override ? 0 : o.wide_pad);
    int S = std::clamp(o.scale, 1, 8);
    if (o.fb_override) S = 1;
    if (o.fb_override) { v1 = Vdp1Frame(); plane_flags = 0; }
    else {
        Vdp1SetupOptions so;
        so.scale = S; so.disp_w = v2.width; so.disp_h = v2.height; so.filter = o.texture_filter;
        so.wide_pad = v2.pad;                                   // (W0 A) VDP1 drawn moved right by the left side's width
        so.vram_copies = o.vram_copies; so.cmd_copy = o.cmd_copy; so.max_cmds = o.max_cmds;
        so.fpolys = o.fpolys; so.nfpolys = o.nfpolys;
        // SG4c/SG4d: the 24-bit plane (Gouraud at 8 bits, HD textures) and the perspective-correct mapping. HD textures: the float
        // polygons' (fpoly_hd) and the exact commands' (hd_cmd); the plane is on whenever either is
        bool hd_on = o.hd_fetch && ((o.fpolys && o.fpoly_hd) || o.hd_cmd);
        plane_flags = 0;
        if (o.color24 || hd_on) plane_flags = PL_ON | (o.color24 ? PL_G24 : 0u) | (v2.fc[FC_SPMIXED] != 0 ? PL_RGB : 0u);
        so.persp = o.persp && o.fpolys;
        std::vector<uint32_t> hdslots;
        if (hd_on) {
            // the pool (one buffer, made once at its full size); a new one is empty
            if (!ensure_buf(B_HDPIX, hd_pool_mb * 0x100000u, RO)) return false;
            if (hd_pool_mb * 0x100000u < (HD_POOL_BASE + 0x10000) * 4u) return false;
            if (bufs[B_HDPIX].fresh || hd_flush) { bufs[B_HDPIX].fresh = hd_flush = false; hd_reset(); }
            hd_stats.pool_bytes = bufs[B_HDPIX].size;
            hd_frame++;
            hd_frame_words = 0;
            if (o.fpolys && o.fpoly_hd) {
                hdslots.assign(o.nfpolys, 0);
                for (uint32_t i = 0; i < o.nfpolys; i++)
                    if (o.fpoly_hd[i]) hdslots[i] = hd_acquire(o.fpoly_hd[i], o);
                so.fpoly_slot = hdslots.data();
            }
            if (o.hd_cmd)
                so.cmd_hd = [&](const uint8_t *c) -> uint32_t {
                    uint32_t id = o.hd_cmd(o.hd_ctx, c);
                    uint32_t fl = id & (HDC_OUTLINE | HDC_OUTLINE_L);
                    id &= ~fl;
                    return (id ? hd_acquire(id, o) : 0u) | fl;
                };
        }
        vdp1_setup(s, so, v1);
    }
    double cpu_ms = (double)(SDL_GetPerformanceCounter() - t0) * 1000.0 / (double)SDL_GetPerformanceFrequency();
    pad_w = v2.pad; core_w = v2.width;
    bars_on = v2.pad > 0 && o.wide_bars;                       // (W0 A)
    base_w = v2.width + 2 * v2.pad; base_h = v2.height;
    out_w = base_w * S; out_h = base_h * S;
    fb_w = v1.area_w; fb_h = v1.area_h;
    if (!ensure_out(out_w, out_h)) return false;

    // storage buffers and one upload
    struct Up { int buf; const void *data; uint32_t size; };
    std::vector<uint32_t> fbo;
    if (o.fb_override) {
        fbo.resize((size_t)fb_w * fb_h);
        for (size_t i = 0; i < fbo.size(); i++) fbo[i] = o.fb_override[i];
    }
    // VDP1 VRAM, followed by the test oracle's extra copies when there are any
    std::vector<uint8_t> v1all;
    const void *v1data = s.vdp1_vram.data();
    uint32_t v1size = 0x80000;
    if (!o.fb_override && !o.vram_copies.empty()) {
        v1all.assign(s.vdp1_vram.begin(), s.vdp1_vram.end());
        for (const uint8_t *cp : o.vram_copies) v1all.insert(v1all.end(), cp, cp + 0x80000);
        v1data = v1all.data();
        v1size = (uint32_t)v1all.size();
    }
    // the per-tile ranges, then the tiles with commands (one buffer: the rasteriser's read-only buffers are 8 at most)
    std::vector<uint32_t> rl = v1.tile_ranges;
    rl.insert(rl.end(), v1.tile_list.begin(), v1.tile_list.end());
    Up ups[] = {
        {B_VRAM1, v1data, v1size},
        {B_VRAM2, s.vdp2_vram.data(), 0x80000},
        {B_CRAM, s.cram.data(), 0x1000},
        {B_CMDS, v1.cmds.data(), (uint32_t)(v1.cmds.size() * 4)},
        {B_RANGES, rl.data(), (uint32_t)(rl.size() * 4)},
        {B_TILECMDS, v1.tile_cmds.data(), (uint32_t)(v1.tile_cmds.size() * 4)},
        {B_ECCMD, v1.ec_line_cmd.data(), (uint32_t)(v1.ec_line_cmd.size() * 4)},
        {B_LINEBASE, v1.line_base.data(), (uint32_t)(v1.line_base.size() * 4)},
        {B_FC, v2.fc.data(), (uint32_t)(v2.fc.size() * 4)},
        {B_LP, v2.lines.data(), (uint32_t)(v2.lines.size() * 4)},
        {B_FB, fbo.data(), (uint32_t)(fbo.size() * 4)},
    };
    bool ok = true;
    for (const Up &u : ups) ok &= ensure_buf(u.buf, u.size, u.buf == B_FB ? RW : RO);
    ok &= ensure_buf(B_ECEND, (uint32_t)v1.ec_line_cmd.size() * 4, RW);
    ok &= ensure_buf(B_LINES, (v1.line_base.empty() ? 0u : v1.line_base.back()) * LN_WORDS * 4, RW);
    ok &= ensure_buf(B_FB, (uint32_t)fb_w * fb_h * 4, RW);
    ok &= ensure_buf(B_PREP, S > 1 ? (uint32_t)(base_w * base_h * PR_WORDS * 4) : 16, RW);
    ok &= ensure_buf(B_FB24, plane_flags ? (uint32_t)fb_w * fb_h * 4 : 16, RW);
    ok &= ensure_buf(B_HDPIX, 16, RO);
    if (!ok) return false;
    // The three memories (VDP1 VRAM, VDP2 VRAM, colour RAM) go up as the 4 KB pages that changed since the last frame
    // only (a game frame changes a few: the command list, some textures and tables); their buffers keep the rest, as
    // both callers wait for a frame's fence before the next render. Everything else goes up whole.
    struct Range { int buf; const uint8_t *src; uint32_t dst, size; bool cycle; };
    std::vector<Range> ranges;
    uint32_t total = 0;
    for (const Up &u : ups) {
        if (!u.size) continue;
        int k = u.buf == B_VRAM1 ? 0 : u.buf == B_VRAM2 ? 1 : u.buf == B_CRAM ? 2 : -1;
        const uint8_t *d = (const uint8_t *)u.data;
        if (k < 0) { ranges.push_back({u.buf, d, 0, u.size, true}); total += (u.size + 15) & ~15u; continue; }
        std::vector<uint8_t> &last = shadow[k];
        bool whole = bufs[u.buf].fresh || last.size() != u.size || !partial_uploads;
        bufs[u.buf].fresh = false;
        const uint32_t PG = 0x1000;
        for (uint32_t a = 0; a < u.size;) {
            uint32_t n = std::min(PG, u.size - a);
            if (!whole && !memcmp(&last[a], d + a, n)) { a += n; continue; }
            uint32_t b = a + n;                                   // a run of changed pages
            while (!whole && b < u.size) {
                uint32_t m = std::min(PG, u.size - b);
                if (!memcmp(&last[b], d + b, m)) break;
                b += m;
            }
            if (whole) b = u.size;
            ranges.push_back({u.buf, d + a, a, b - a, false});
            total += (b - a + 15) & ~15u;
            a = b;
        }
        last.assign(d, d + u.size);
    }
    // SG4c: HD images fetched this frame, and the table when it changed (new slots; a new buffer)
    if (!hd_pending.empty()) {
        for (const HdPending &hp : hd_pending) {
            ranges.push_back({B_HDPIX, (const uint8_t *)&hd_stage[hp.stage_word], hp.pool_word * 4u, hp.words * 4u, false});
            total += (hp.words * 4u + 15) & ~15u;
            hd_stats.uploads++; hd_stats.upload_bytes += (uint64_t)hp.words * 4;
        }
    }
    if (hd_tab_dirty && !hd_tab.empty()) {
        ranges.push_back({B_HDPIX, (const uint8_t *)hd_tab.data(), 0, (uint32_t)hd_tab.size() * 4u, false});
        total += ((uint32_t)hd_tab.size() * 4u + 15) & ~15u;
        hd_stats.table_bytes = (uint32_t)hd_tab.size() * 4u;
    }
    hd_tab_dirty = false;
    hd_stats.used_bytes = hd_used_words * 4;
    hd_stats.images = (uint32_t)hd_img.size();
    upload_bytes = total;
    if (!up || up_size < total) {
        if (up) SDL_ReleaseGPUTransferBuffer(dev, up);
        SDL_GPUTransferBufferCreateInfo ti;
        SDL_zero(ti);
        ti.usage = SDL_GPU_TRANSFERBUFFERUSAGE_UPLOAD;
        ti.size = std::max<uint32_t>(total + total / 2, 0x120000);
        up = SDL_CreateGPUTransferBuffer(dev, &ti);
        if (!up) return false;
        up_size = ti.size;
    }
    if (!ranges.empty()) {
        uint8_t *map = (uint8_t *)SDL_MapGPUTransferBuffer(dev, up, true);
        if (!map) return false;
        uint32_t off = 0;
        std::vector<uint32_t> offs;
        for (const Range &r : ranges) {
            offs.push_back(off);
            memcpy(map + off, r.src, r.size);
            off += (r.size + 15) & ~15u;
        }
        SDL_UnmapGPUTransferBuffer(dev, up);
        hd_pending.clear();
        hd_stage.clear();
        SDL_GPUCopyPass *cp = SDL_BeginGPUCopyPass(cmd);
        for (size_t i = 0; i < ranges.size(); i++) {
            SDL_GPUTransferBufferLocation src = {up, offs[i]};
            SDL_GPUBufferRegion dst = {bufs[ranges[i].buf].b, ranges[i].dst, ranges[i].size};
            SDL_UploadToGPUBuffer(cp, &src, &dst, ranges[i].cycle);
        }
        SDL_EndGPUCopyPass(cp);
    }

    int skip = getenv("VDPGPU_SKIP") ? atoi(getenv("VDPGPU_SKIP")) : 0;     // profiling: 1 skips VDP1, 2 skips VDP2
    if (!o.fb_override && skip != 1) run_vdp1(cmd, 0);
    const uint32_t flt = o.texture_filter ? vdp2_filter_layers(v2.fc) : 0u;
    if (skip != 2) run_vdp2(cmd, 0, flt);
    last_mesh_blend = o.mesh_transparency && v1.has_mesh && !o.fb_override;
    if (last_mesh_blend) {
        run_vdp1(cmd, 1);
        run_vdp2(cmd, 1, flt);
    }
    if (info) {
        info->cpu_ms = cpu_ms;
        info->commands = v1.list_commands;
        info->records = (int)(v1.cmds.size() / CMD_WORDS);
        info->tile_entries = (int)v1.tile_cmds.size();
        info->ec_lines = (int)v1.ec_line_cmd.size();
        info->upload_bytes = upload_bytes;
        info->out_w = out_w; info->out_h = out_h; info->base_w = base_w; info->base_h = base_h;
        info->mesh = v1.has_mesh;
        info->fquads = v1.n_fquad; info->fquads_tex = v1.n_fquad_tex; info->persp_polys = v1.n_persp; info->hd_polys = v1.n_hd; info->hd_cmds = v1.n_hd_cmd;
        info->plane = plane_flags != 0;
    }
    return true;
}

// empty the pool: a new buffer (nothing in it is resident)
void GpuRenderer::hd_reset()
{
    hd_img.clear(); hd_lru.clear(); hd_free.clear(); hd_free_slots.clear(); hd_tab.clear(); hd_none.clear(); hd_pending.clear(); hd_stage.clear();
    uint64_t cap = (uint64_t)bufs[B_HDPIX].size / 4;
    hd_free[HD_POOL_BASE] = (uint32_t)(cap - HD_POOL_BASE);
    hd_used_words = 0;
    hd_tab_dirty = true;
    hd_stats.used_bytes = 0; hd_stats.images = 0;
    hd_stats.resets++;
}

// drop the least recently used image that this frame has not used; its span returns to the free spans (merged with its neighbours)
void GpuRenderer::hd_evict_one()
{
    for (auto lit = hd_lru.begin(); lit != hd_lru.end(); ++lit) {
        auto it = hd_img.find(*lit);
        if (it == hd_img.end()) continue;
        if (it->second.last_use == hd_frame) return;        // the rest were used in this frame too (the list is in order of use)
        const HdImg im = it->second;
        uint32_t first = im.first, words = im.words;
        auto nx = hd_free.lower_bound(first);
        if (nx != hd_free.end() && first + words == nx->first) { words += nx->second; nx = hd_free.erase(nx); }
        if (nx != hd_free.begin()) {
            auto pv = std::prev(nx);
            if (pv->first + pv->second == first) { first = pv->first; words += pv->second; hd_free.erase(pv); }
        }
        hd_free[first] = words;
        uint32_t *e = &hd_tab[(im.slot - 1) * HD_TAB_WORDS];
        e[0] = 0; e[1] = 0; e[2] = 0; e[3] = 1;
        hd_free_slots.push_back(im.slot);
        hd_used_words -= im.words;
        hd_lru.erase(lit);
        hd_img.erase(it);
        hd_tab_dirty = true;
        hd_stats.evicted++;
        return;
    }
}

// room for `words` pixels: the first free span that fits, evicting least recently used images until one does (false: none can)
bool GpuRenderer::hd_alloc(uint32_t words, uint32_t &first)
{
    for (;;) {
        for (auto it = hd_free.begin(); it != hd_free.end(); ++it)
            if (it->second >= words) {
                first = it->first;
                uint32_t left = it->second - words;
                hd_free.erase(it);
                if (left) hd_free[first + words] = left;
                return true;
            }
        size_t before = hd_img.size();
        hd_evict_one();
        if (hd_img.size() == before) return false;
    }
}

// the table slot + 1 of a host texture's HD image: fetched into the pool on first use, kept while it is used; 0: none, or no room
// (everything left in the pool is in use by this frame: the draw uses the original, and the image is tried again next frame)
uint32_t GpuRenderer::hd_acquire(uint32_t id, const RenderOptions &o)
{
    auto it = hd_img.find(id);
    if (it != hd_img.end()) {
        HdImg &im = it->second;
        if (im.last_use != hd_frame) { im.last_use = hd_frame; hd_lru.splice(hd_lru.end(), hd_lru, im.lru); }
        return im.slot;
    }
    if (hd_none.count(id)) return 0;
    // the frame's upload budget (hdstream): once the images copied in this frame reach it, the others wait for the next frame
    if (hd_upload_budget_mb && hd_frame_words >= (uint64_t)hd_upload_budget_mb * (0x100000u / 4)) { hd_stats.pending++; return 0; }
    struct Tm { uint64_t &acc; std::chrono::steady_clock::time_point t0 = std::chrono::steady_clock::now();
                ~Tm() { acc += (uint64_t)std::chrono::duration_cast<std::chrono::microseconds>(std::chrono::steady_clock::now() - t0).count(); } } tm_all{hd_stats.acquire_us};
    HdTexture t;
    int fr;
    {
        Tm tm_f{hd_stats.fetch_us};
        fr = o.hd_fetch(o.hd_ctx, id, t);
    }
    if (fr < 0) { hd_stats.pending++; return 0; }          // still being decoded: the original now, the image later
    if (!fr || !t.rgba || !t.w || !t.h) { hd_none[id] = true; return 0; }
    uint64_t words = (uint64_t)t.w * t.h;
    uint32_t levels = std::max(1u, t.levels);
    if (levels > 1) {                                         // hdmip: the chain's pixels follow level 0
        words = 0;
        uint32_t lw = t.w, lh = t.h;
        for (uint32_t k = 0; k < levels; k++) { words += (uint64_t)lw * lh; lw = std::max(1u, (lw + 1) / 2); lh = std::max(1u, (lh + 1) / 2); }
    }
    uint64_t cap = (uint64_t)bufs[B_HDPIX].size / 4;
    if (words + HD_POOL_BASE > cap) { hd_none[id] = true; return 0; }
    uint32_t slot = 0;
    if (!hd_free_slots.empty()) { slot = hd_free_slots.back(); hd_free_slots.pop_back(); }
    else if (hd_tab.size() / HD_TAB_WORDS < HD_TAB_SLOTS) { slot = (uint32_t)(hd_tab.size() / HD_TAB_WORDS) + 1; hd_tab.insert(hd_tab.end(), {0, 0, 0, 1}); }
    else {
        hd_evict_one();                                      // the table is full: a slot comes with an eviction
        if (hd_free_slots.empty()) { hd_stats.pool_full++; return 0; }
        slot = hd_free_slots.back(); hd_free_slots.pop_back();
    }
    uint32_t first = 0;
    if (!hd_alloc((uint32_t)words, first)) { hd_free_slots.push_back(slot); hd_stats.pool_full++; return 0; }
    uint32_t *e = &hd_tab[(slot - 1) * HD_TAB_WORDS];
    e[0] = first; e[1] = t.w; e[2] = t.h; e[3] = std::min(255u, std::max(1u, t.scale)) | (std::min(255u, levels) << 8) | ((t.flags & HDT_ALPHA) ? 1u << 24 : 0u);     // the scale, and (hdmip) the levels held
    hd_frame_words += words;
    if (hd_upload_budget_mb && hd_frame_words >= (uint64_t)hd_upload_budget_mb * (0x100000u / 4)) hd_stats.budget_frames++;
    hd_pending.push_back({first, (uint32_t)hd_stage.size(), (uint32_t)words});
    hd_stage.insert(hd_stage.end(), t.rgba, t.rgba + words);
    hd_lru.push_back(id);
    hd_img[id] = HdImg{slot, first, (uint32_t)words, hd_frame, std::prev(hd_lru.end())};
    hd_used_words += words;
    hd_tab_dirty = true;
    return slot;
}

void GpuRenderer::run_vdp1(SDL_GPUCommandBuffer *cmd, uint32_t mesh_parity)
{
    Vdp1Params P;
    SDL_zero(P);
    P.scale = (uint32_t)v1.scale; P.area_w = (uint32_t)v1.area_w; P.area_h = (uint32_t)v1.area_h;
    P.tiles_x = (uint32_t)v1.tiles_x;
    P.er_x0 = v1.er_x0; P.er_x1 = v1.er_x1; P.er_y0 = v1.er_y0; P.er_y1 = v1.er_y1; P.ewdr = v1.ewdr; P.eos = v1.eos;
    P.mesh_parity = mesh_parity;
    P.ec_lines = (uint32_t)v1.ec_line_cmd.size();
    if (const char *d = getenv("VDPGPU_DEBUG")) P.pad[0] = (uint32_t)atoi(d);
    if (g_dbg_override >= 0) P.pad[0] = (uint32_t)g_dbg_override;
    uint32_t nrec = (uint32_t)(v1.cmds.size() / CMD_WORDS), nlines = v1.line_base.empty() ? 0u : v1.line_base.back();
    P.pad[1] = nlines; P.pad[2] = nrec; P.pad[3] = plane_flags;
    if (nlines && mesh_parity == 0) {
        // every scan line set up once (vdp1_lines.hlsl; the mesh pass's second VDP1 run reuses them)
        SDL_GPUStorageBufferReadWriteBinding lw;
        SDL_zero(lw);
        lw.buffer = bufs[B_LINES].b;
        lw.cycle = true;
        SDL_GPUComputePass *lp = SDL_BeginGPUComputePass(cmd, nullptr, 0, &lw, 1);
        SDL_BindGPUComputePipeline(lp, p_lines);
        SDL_PushGPUComputeUniformData(cmd, 0, &P, sizeof P);
        SDL_GPUBuffer *lro[3] = {bufs[B_VRAM1].b, bufs[B_CMDS].b, bufs[B_LINEBASE].b};
        SDL_BindGPUComputeStorageBuffers(lp, 0, lro, 3);
        SDL_DispatchGPUCompute(lp, (nlines + 63) / 64, 1, 1);
        SDL_EndGPUComputePass(lp);
    }
    if (P.ec_lines && !(getenv("VDPGPU_SKIP") && atoi(getenv("VDPGPU_SKIP")) == 4)) {
        SDL_GPUStorageBufferReadWriteBinding rw;
        SDL_zero(rw);
        rw.buffer = bufs[B_ECEND].b;
        rw.cycle = false;
        SDL_GPUComputePass *pass = SDL_BeginGPUComputePass(cmd, nullptr, 0, &rw, 1);
        SDL_BindGPUComputePipeline(pass, p_ec);
        SDL_PushGPUComputeUniformData(cmd, 0, &P, sizeof P);
        SDL_GPUBuffer *ro[5] = {bufs[B_VRAM1].b, bufs[B_CMDS].b, bufs[B_ECCMD].b, bufs[B_LINES].b, bufs[B_LINEBASE].b};
        SDL_BindGPUComputeStorageBuffers(pass, 0, ro, 5);
        SDL_DispatchGPUCompute(pass, (P.ec_lines + 63) / 64, 1, 1);
        SDL_EndGPUComputePass(pass);
    }
    SDL_GPUStorageBufferReadWriteBinding rw[2];
    SDL_zero(rw);
    rw[0].buffer = bufs[B_FB].b;
    rw[0].cycle = true;
    rw[1].buffer = bufs[B_FB24].b;      // the 24-bit plane (SG4c); written only when plane_flags is set
    rw[1].cycle = true;
    SDL_GPUComputePass *pass = SDL_BeginGPUComputePass(cmd, nullptr, 0, rw, 2);
    // the tiles no command reaches: the erase value, one thread per dot (a grid: one row of groups per frame-buffer row)
    if (v1.tile_list.size() < (size_t)v1.tiles_x * v1.tiles_y) {
        SDL_BindGPUComputePipeline(pass, p_fill);
        SDL_PushGPUComputeUniformData(cmd, 0, &P, sizeof P);
        SDL_GPUBuffer *fro[3] = {bufs[B_VRAM1].b, bufs[B_CMDS].b, bufs[B_RANGES].b};
        SDL_BindGPUComputeStorageBuffers(pass, 0, fro, 3);
        SDL_DispatchGPUCompute(pass, ((Uint32)v1.area_w + 63) / 64, (Uint32)v1.area_h, 1);
    }
    // the tiles with commands: one workgroup each
    if (!v1.tile_list.empty()) {
        SDL_BindGPUComputePipeline(pass, p_raster);
        SDL_PushGPUComputeUniformData(cmd, 0, &P, sizeof P);
        SDL_GPUBuffer *ro[8] = {bufs[B_VRAM1].b, bufs[B_CMDS].b, bufs[B_RANGES].b, bufs[B_TILECMDS].b, bufs[B_ECEND].b,
                                bufs[B_HDPIX].b, bufs[B_LINES].b, bufs[B_LINEBASE].b};
        SDL_BindGPUComputeStorageBuffers(pass, 0, ro, 8);
        SDL_DispatchGPUCompute(pass, (Uint32)v1.tile_list.size(), 1, 1);
    }
    SDL_EndGPUComputePass(pass);
}

void GpuRenderer::run_vdp2(SDL_GPUCommandBuffer *cmd, int which, uint32_t filter)
{
    Vdp2Params Q;
    SDL_zero(Q);
    Q.scale = (uint32_t)(out_w / std::max(1, base_w)); Q.out_w = (uint32_t)out_w; Q.out_h = (uint32_t)out_h;
    Q.fb_w = (uint32_t)fb_w; Q.fb_h = (uint32_t)fb_h; Q.filter = filter; Q.plane = plane_flags & PL_ON;
    Q.wpad = (uint32_t)pad_w; Q.core_w = (uint32_t)core_w; Q.bars = bars_on ? 1u : 0u;
    if (Q.scale > 1 && filter != 0x1Fu && which == 0 && !(getenv("VDPGPU_SKIP") && atoi(getenv("VDPGPU_SKIP")) == 8)) {
        // above 1x: the 1x pre-pass (per 1x dot: flat scroll screens' dots, the rotation screen's position)
        SDL_GPUStorageBufferReadWriteBinding rw;
        SDL_zero(rw);
        rw.buffer = bufs[B_PREP].b;
        rw.cycle = true;
        SDL_GPUComputePass *pp = SDL_BeginGPUComputePass(cmd, nullptr, 0, &rw, 1);
        SDL_BindGPUComputePipeline(pp, p_prep);
        SDL_PushGPUComputeUniformData(cmd, 0, &Q, sizeof Q);
        SDL_GPUBuffer *pro[5] = {bufs[B_VRAM2].b, bufs[B_CRAM].b, bufs[B_FB].b, bufs[B_FC].b, bufs[B_LP].b};
        SDL_BindGPUComputeStorageBuffers(pp, 0, pro, 5);
        SDL_DispatchGPUCompute(pp, (Uint32)(base_w + 15) / 16, (Uint32)(base_h + 15) / 16, 1);
        SDL_EndGPUComputePass(pp);
    }
    if (getenv("VDPGPU_SKIP") && atoi(getenv("VDPGPU_SKIP")) == 8) Q.pad0 = 1;     // (timing: the pre-pass off)
    SDL_GPUStorageTextureReadWriteBinding tb;
    SDL_zero(tb);
    tb.texture = out_tex[which];
    tb.cycle = true;
    SDL_GPUComputePass *pass = SDL_BeginGPUComputePass(cmd, &tb, 1, nullptr, 0);
    SDL_BindGPUComputePipeline(pass, p_compose);
    SDL_PushGPUComputeUniformData(cmd, 0, &Q, sizeof Q);
    SDL_GPUBuffer *ro[7] = {bufs[B_VRAM2].b, bufs[B_CRAM].b, bufs[B_FB].b, bufs[B_FC].b, bufs[B_LP].b, bufs[B_PREP].b, bufs[B_FB24].b};
    SDL_BindGPUComputeStorageBuffers(pass, 0, ro, 7);
    SDL_DispatchGPUCompute(pass, (Uint32)(out_w + 15) / 16, (Uint32)(out_h + 15) / 16, 1);
    SDL_EndGPUComputePass(pass);
}

static bool download(SDL_GPUDevice *dev, uint32_t size, const std::function<void(SDL_GPUCopyPass *, SDL_GPUTransferBuffer *)> &rec,
                     std::vector<uint8_t> &out)
{
    SDL_GPUTransferBufferCreateInfo ti;
    SDL_zero(ti);
    ti.usage = SDL_GPU_TRANSFERBUFFERUSAGE_DOWNLOAD;
    ti.size = size;
    SDL_GPUTransferBuffer *dl = SDL_CreateGPUTransferBuffer(dev, &ti);
    if (!dl) return false;
    SDL_GPUCommandBuffer *cmd = SDL_AcquireGPUCommandBuffer(dev);
    SDL_GPUCopyPass *cp = SDL_BeginGPUCopyPass(cmd);
    rec(cp, dl);
    SDL_EndGPUCopyPass(cp);
    SDL_GPUFence *fence = SDL_SubmitGPUCommandBufferAndAcquireFence(cmd);
    if (!fence) { SDL_ReleaseGPUTransferBuffer(dev, dl); return false; }
    SDL_WaitForGPUFences(dev, true, &fence, 1);
    SDL_ReleaseGPUFence(dev, fence);
    const uint8_t *p = (const uint8_t *)SDL_MapGPUTransferBuffer(dev, dl, false);
    if (p) out.assign(p, p + size);
    SDL_UnmapGPUTransferBuffer(dev, dl);
    SDL_ReleaseGPUTransferBuffer(dev, dl);
    return p != nullptr;
}

bool GpuRenderer::read_output(std::vector<uint8_t> &rgb, int which)
{
    std::vector<uint8_t> raw;
    SDL_GPUTexture *t = out_tex[which];
    int w = out_w, h = out_h;
    if (!download(dev, (uint32_t)(w * h * 4), [&](SDL_GPUCopyPass *cp, SDL_GPUTransferBuffer *dl) {
            SDL_GPUTextureRegion src;
            SDL_zero(src);
            src.texture = t; src.w = (Uint32)w; src.h = (Uint32)h; src.d = 1;
            SDL_GPUTextureTransferInfo dst;
            SDL_zero(dst);
            dst.transfer_buffer = dl; dst.pixels_per_row = (Uint32)w; dst.rows_per_layer = (Uint32)h;
            SDL_DownloadFromGPUTexture(cp, &src, &dst);
        }, raw)) return false;
    rgb.resize((size_t)w * h * 3);
    for (size_t i = 0; i < (size_t)w * h; i++) {
        rgb[3 * i] = raw[4 * i]; rgb[3 * i + 1] = raw[4 * i + 1]; rgb[3 * i + 2] = raw[4 * i + 2];
    }
    return true;
}

bool GpuRenderer::read_fb(std::vector<uint16_t> &fb, int &w, int &h, std::vector<uint16_t> *fb_hi)
{
    if (fb_hi) fb_hi->assign((size_t)fb_w * fb_h, 0);
    std::vector<uint8_t> raw;
    w = fb_w; h = fb_h;
    uint32_t size = (uint32_t)(fb_w * fb_h * 4);
    if (!download(dev, size, [&](SDL_GPUCopyPass *cp, SDL_GPUTransferBuffer *dl) {
            SDL_GPUBufferRegion src = {bufs[B_FB].b, 0, size};
            SDL_GPUTransferBufferLocation dst = {dl, 0};
            SDL_DownloadFromGPUBuffer(cp, &src, &dst);
        }, raw)) return false;
    fb.resize((size_t)fb_w * fb_h);
    for (size_t i = 0; i < fb.size(); i++) { uint32_t v; memcpy(&v, &raw[4 * i], 4); fb[i] = (uint16_t)v; if (fb_hi) (*fb_hi)[i] = (uint16_t)(v >> 16); }
    return true;
}

bool GpuRenderer::read_ec(std::vector<uint32_t> &ec)
{
    std::vector<uint8_t> raw;
    uint32_t size = (uint32_t)v1.ec_line_cmd.size() * 4;
    ec.clear();
    if (!size) return true;
    if (!download(dev, size, [&](SDL_GPUCopyPass *cp, SDL_GPUTransferBuffer *dl) {
            SDL_GPUBufferRegion src = {bufs[B_ECEND].b, 0, size};
            SDL_GPUTransferBufferLocation dst = {dl, 0};
            SDL_DownloadFromGPUBuffer(cp, &src, &dst);
        }, raw)) return false;
    ec.resize(size / 4);
    memcpy(ec.data(), raw.data(), size);
    return true;
}

bool GpuRenderer::read_plane(std::vector<uint32_t> &pl)
{
    pl.clear();
    if (!plane_flags) return true;
    std::vector<uint8_t> raw;
    uint32_t size = (uint32_t)(fb_w * fb_h * 4);
    if (!download(dev, size, [&](SDL_GPUCopyPass *cp, SDL_GPUTransferBuffer *dl) {
            SDL_GPUBufferRegion src = {bufs[B_FB24].b, 0, size};
            SDL_GPUTransferBufferLocation dst = {dl, 0};
            SDL_DownloadFromGPUBuffer(cp, &src, &dst);
        }, raw)) return false;
    pl.resize(size / 4);
    memcpy(pl.data(), raw.data(), size);
    return true;
}

bool GpuRenderer::set_overlay(const uint32_t *rgba, uint32_t w, uint32_t h)
{
    if (!dev || !rgba || !w || !h) return false;
    if (!ui_tex || ui_w != w || ui_h != h) {
        if (ui_tex) SDL_ReleaseGPUTexture(dev, ui_tex);
        SDL_GPUTextureCreateInfo ti;
        SDL_zero(ti);
        ti.type = SDL_GPU_TEXTURETYPE_2D;
        ti.format = SDL_GPU_TEXTUREFORMAT_R8G8B8A8_UNORM;
        ti.usage = SDL_GPU_TEXTUREUSAGE_SAMPLER;
        ti.width = w; ti.height = h; ti.layer_count_or_depth = 1; ti.num_levels = 1;
        ui_tex = SDL_CreateGPUTexture(dev, &ti);
        ui_w = ui_tex ? w : 0; ui_h = ui_tex ? h : 0;
        if (!ui_tex) return false;
    }
    SDL_GPUTransferBufferCreateInfo tc;
    SDL_zero(tc);
    tc.usage = SDL_GPU_TRANSFERBUFFERUSAGE_UPLOAD;
    tc.size = w * h * 4;
    SDL_GPUTransferBuffer *tb = SDL_CreateGPUTransferBuffer(dev, &tc);
    if (!tb) return false;
    void *m = SDL_MapGPUTransferBuffer(dev, tb, false);
    if (!m) { SDL_ReleaseGPUTransferBuffer(dev, tb); return false; }
    memcpy(m, rgba, (size_t)w * h * 4);
    SDL_UnmapGPUTransferBuffer(dev, tb);
    SDL_GPUCommandBuffer *cmd = SDL_AcquireGPUCommandBuffer(dev);
    SDL_GPUCopyPass *cp = SDL_BeginGPUCopyPass(cmd);
    SDL_GPUTextureTransferInfo src;
    SDL_zero(src);
    src.transfer_buffer = tb; src.pixels_per_row = w; src.rows_per_layer = h;
    SDL_GPUTextureRegion dst;
    SDL_zero(dst);
    dst.texture = ui_tex; dst.w = w; dst.h = h; dst.d = 1;
    SDL_UploadToGPUTexture(cp, &src, &dst, false);
    SDL_EndGPUCopyPass(cp);
    SDL_GPUFence *f = SDL_SubmitGPUCommandBufferAndAcquireFence(cmd);
    if (f) { SDL_WaitForGPUFences(dev, true, &f, 1); SDL_ReleaseGPUFence(dev, f); }
    SDL_ReleaseGPUTransferBuffer(dev, tb);
    return true;
}

bool GpuRenderer::init_present(SDL_GPUTextureFormat target_format)
{
    SDL_GPUShaderCreateInfo vi, fi;
    SDL_zero(vi);
    SDL_zero(fi);
    bool dx = (fmt & SDL_GPU_SHADERFORMAT_DXIL) != 0;
    vi.code = dx ? sh_present_vs_dxil : sh_present_vs_spv;
    vi.code_size = dx ? sizeof sh_present_vs_dxil : sizeof sh_present_vs_spv;
    vi.entrypoint = "vs_main";
    vi.format = dx ? SDL_GPU_SHADERFORMAT_DXIL : SDL_GPU_SHADERFORMAT_SPIRV;
    vi.stage = SDL_GPU_SHADERSTAGE_VERTEX;
    fi.code = dx ? sh_present_ps_dxil : sh_present_ps_spv;
    fi.code_size = dx ? sizeof sh_present_ps_dxil : sizeof sh_present_ps_spv;
    fi.entrypoint = "ps_main";
    fi.format = vi.format;
    fi.stage = SDL_GPU_SHADERSTAGE_FRAGMENT;
    fi.num_samplers = 3;
    fi.num_uniform_buffers = 1;
    SDL_GPUShader *vs = SDL_CreateGPUShader(dev, &vi), *ps = SDL_CreateGPUShader(dev, &fi);
    if (!vs || !ps) {
        SDL_Log("present shaders: %s", SDL_GetError());
        return false;
    }
    SDL_GPUColorTargetDescription ctd;
    SDL_zero(ctd);
    ctd.format = target_format;
    SDL_GPUGraphicsPipelineCreateInfo gi;
    SDL_zero(gi);
    gi.vertex_shader = vs;
    gi.fragment_shader = ps;
    gi.primitive_type = SDL_GPU_PRIMITIVETYPE_TRIANGLELIST;
    gi.rasterizer_state.fill_mode = SDL_GPU_FILLMODE_FILL;
    gi.rasterizer_state.cull_mode = SDL_GPU_CULLMODE_NONE;
    gi.target_info.color_target_descriptions = &ctd;
    gi.target_info.num_color_targets = 1;
    p_present = SDL_CreateGPUGraphicsPipeline(dev, &gi);
    SDL_ReleaseGPUShader(dev, vs);
    SDL_ReleaseGPUShader(dev, ps);
    if (!p_present) SDL_Log("present pipeline: %s", SDL_GetError());
    return p_present != nullptr;
}

void GpuRenderer::viewport_for(int mode, int bw, int bh, uint32_t tw, uint32_t th, float vp[4], float aspect)
{
    float w = (float)tw, h = (float)th;
    if (mode == SCALE_INTEGER) {
        int k = std::max(1, (int)std::min(tw / (uint32_t)std::max(1, bw), th / (uint32_t)std::max(1, bh)));
        w = (float)(k * bw); h = (float)(k * bh);
    } else if (mode == SCALE_FIT) {
        // the Saturn's picture is 4:3 (wider with the widescreen's sides, W0 A)
        w = std::min((float)tw, (float)th * aspect);
        h = w / aspect;
    }
    vp[0] = std::floor(((float)tw - w) / 2); vp[1] = std::floor(((float)th - h) / 2); vp[2] = w; vp[3] = h;
}

void GpuRenderer::present(SDL_GPUCommandBuffer *cmd, SDL_GPUTexture *target, uint32_t tw, uint32_t th,
                          const PresentOptions &p)
{
    float vp[4];
    viewport_for(p.scale_mode, base_w, base_h, tw, th, vp, picture_aspect());
    SDL_GPUColorTargetInfo ct;
    SDL_zero(ct);
    ct.texture = target;
    ct.clear_color = {0, 0, 0, 1};
    ct.load_op = SDL_GPU_LOADOP_CLEAR;
    ct.store_op = SDL_GPU_STOREOP_STORE;
    SDL_GPURenderPass *rp = SDL_BeginGPURenderPass(cmd, &ct, 1, nullptr);
    SDL_GPUViewport v = {vp[0], vp[1], vp[2], vp[3], 0, 1};
    SDL_SetGPUViewport(rp, &v);
    SDL_BindGPUGraphicsPipeline(rp, p_present);
    bool ui = p.overlay && ui_tex;
    SDL_GPUTextureSamplerBinding tb[3] = {{out_tex[0], sampler}, {last_mesh_blend ? out_tex[1] : out_tex[0], sampler},
                                          {ui ? ui_tex : out_tex[0], sampler}};
    SDL_BindGPUFragmentSamplers(rp, 0, tb, 3);
    PresentParams pp;
    SDL_zero(pp);
    pp.src_w = (float)out_w; pp.src_h = (float)out_h; pp.base_w = (float)base_w; pp.base_h = (float)base_h;
    pp.dst_w = vp[2]; pp.dst_h = vp[3]; pp.crt = p.crt; pp.blend = last_mesh_blend ? 1.0f : 0.0f;
    pp.filter = (uint32_t)p.filter;
    pp.ui = ui ? 1 : 0;
    pp.ui_side = base_w > 0 ? (float)pad_w / (float)base_w : 0.0f;     // (W0 A) the overlay covers the 4:3 picture
    if (p.film) {      // the rectangle (the 4:3 picture's dots: moved by the left side), clipped to the frame; an empty one is no film scaler
        const float fx = (float)pad_w;
        pp.film_x0 = std::clamp(p.film_rect[0] + fx, 0.0f, (float)base_w); pp.film_x1 = std::clamp(p.film_rect[2] + fx, 0.0f, (float)base_w);
        pp.film_y0 = std::clamp(p.film_rect[1], 0.0f, (float)base_h); pp.film_y1 = std::clamp(p.film_rect[3], 0.0f, (float)base_h);
        pp.film = pp.film_x1 > pp.film_x0 && pp.film_y1 > pp.film_y0 ? (uint32_t)std::clamp(p.film_mode, 1, 2) : 0;
    }
    SDL_PushGPUFragmentUniformData(cmd, 0, &pp, sizeof pp);
    SDL_DrawGPUPrimitives(rp, 3, 1, 0, 0);
    SDL_EndGPURenderPass(rp);
}

}  // namespace vdpgpu
