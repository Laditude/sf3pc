// vdpview: shows VDP snapshots through the GPU renderer in an SDL3 window, with its options switched live.
//
//   vdpview SNAP.vdps... | --dir DIR  [--driver direct3d12|vulkan] [--shots DIR] [--size WxH]
//   vdpview SNAP.vdps --shot "scale=4,mode=1,filter=1,crt=0.6,mesh=1,tex=1" [--size WxH] [--shots DIR]
//
// Keys: 1-8 internal resolution; S scale mode (integer, fit, stretch); F filter (sharp pixels, sharp bilinear,
// smooth); C CRT on/off; [ and ] CRT strength; M mesh as transparency; T texture filtering; Left/Right previous/next
// snapshot; P or F12 screenshot (PNG to the shots folder, default Work/sf3pc/gpu/screenshots); Esc quits. The window title shows
// the settings and the frame's times. --shot renders one picture offscreen at --size and exits.
#include "gpu_renderer.h"
#include "../ref/png_write.h"
#include <algorithm>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <filesystem>
#include <string>
#include <vector>

using namespace vdpref;
using namespace vdpgpu;

namespace {

struct State {
    int scale = 4;
    PresentOptions p;
    float crt_level = 0.6f;
    bool mesh = false, tex = false;
    int bench = 0;                  // --shot: also the output pass's time over this many repeats
    int wide = -1, bars = -1;       // (W0 A) the widescreen's side width and bars (-1: the snapshot's META wide_pad / wide_bars)
};

// (W0 A) the snapshot's widescreen, or the --shot spec's
void wide_options(const State &st, const VdpSnapshot &s, RenderOptions &o)
{
    auto num = [&](const char *k) { auto it = s.meta.find(k); return it == s.meta.end() ? 0 : atoi(it->second.c_str()); };
    o.wide_pad = st.wide >= 0 ? st.wide : num("wide_pad");
    o.wide_bars = (st.bars >= 0 ? st.bars : num("wide_bars")) != 0;
}

const char *mode_name(int m) { return m == SCALE_INTEGER ? "integer" : m == SCALE_FIT ? "fit" : "stretch"; }
const char *filter_name(int f) { return f == FILTER_SHARP ? "sharp" : f == FILTER_SHARP_BILINEAR ? "sharp-bilinear" : "smooth"; }

SDL_GPUTexture *make_target(SDL_GPUDevice *dev, uint32_t w, uint32_t h)
{
    SDL_GPUTextureCreateInfo ti;
    SDL_zero(ti);
    ti.type = SDL_GPU_TEXTURETYPE_2D;
    ti.format = SDL_GPU_TEXTUREFORMAT_R8G8B8A8_UNORM;
    ti.usage = SDL_GPU_TEXTUREUSAGE_COLOR_TARGET | SDL_GPU_TEXTUREUSAGE_SAMPLER;
    ti.width = w; ti.height = h; ti.layer_count_or_depth = 1; ti.num_levels = 1;
    return SDL_CreateGPUTexture(dev, &ti);
}

bool save_target(SDL_GPUDevice *dev, SDL_GPUTexture *t, uint32_t w, uint32_t h, const std::string &path)
{
    SDL_GPUTransferBufferCreateInfo ti;
    SDL_zero(ti);
    ti.usage = SDL_GPU_TRANSFERBUFFERUSAGE_DOWNLOAD;
    ti.size = w * h * 4;
    SDL_GPUTransferBuffer *dl = SDL_CreateGPUTransferBuffer(dev, &ti);
    if (!dl) return false;
    SDL_GPUCommandBuffer *cmd = SDL_AcquireGPUCommandBuffer(dev);
    SDL_GPUCopyPass *cp = SDL_BeginGPUCopyPass(cmd);
    SDL_GPUTextureRegion src;
    SDL_zero(src);
    src.texture = t; src.w = w; src.h = h; src.d = 1;
    SDL_GPUTextureTransferInfo dst;
    SDL_zero(dst);
    dst.transfer_buffer = dl; dst.pixels_per_row = w; dst.rows_per_layer = h;
    SDL_DownloadFromGPUTexture(cp, &src, &dst);
    SDL_EndGPUCopyPass(cp);
    SDL_GPUFence *f = SDL_SubmitGPUCommandBufferAndAcquireFence(cmd);
    SDL_WaitForGPUFences(dev, true, &f, 1);
    SDL_ReleaseGPUFence(dev, f);
    const uint8_t *p = (const uint8_t *)SDL_MapGPUTransferBuffer(dev, dl, false);
    bool ok = false;
    if (p) {
        std::vector<uint8_t> rgb((size_t)w * h * 3);
        for (size_t i = 0; i < (size_t)w * h; i++) { rgb[3 * i] = p[4 * i]; rgb[3 * i + 1] = p[4 * i + 1]; rgb[3 * i + 2] = p[4 * i + 2]; }
        ok = write_png(path.c_str(), (int)w, (int)h, rgb.data());
    }
    SDL_UnmapGPUTransferBuffer(dev, dl);
    SDL_ReleaseGPUTransferBuffer(dev, dl);
    return ok;
}

std::string shot_name(const std::string &snap, const State &st)
{
    char b[256];
    snprintf(b, sizeof b, "%s_%dx_%s_%s_crt%02d%s%s%s", std::filesystem::path(snap).stem().string().c_str(), st.scale,
             mode_name(st.p.scale_mode), filter_name(st.p.filter), (int)(st.p.crt * 10 + 0.5f), st.mesh ? "_meshT" : "",
             st.tex ? "_texf" : "", st.p.film ? "_film" : "");
    return b;
}

void parse_spec(const std::string &spec, State &st)
{
    size_t p = 0;
    while (p < spec.size()) {
        size_t c = spec.find(',', p);
        std::string kv = spec.substr(p, c == std::string::npos ? std::string::npos : c - p);
        size_t eq = kv.find('=');
        if (eq != std::string::npos) {
            std::string k = kv.substr(0, eq);
            float v = (float)atof(kv.c_str() + eq + 1);
            if (k == "scale") st.scale = std::clamp((int)v, 1, 8);
            else if (k == "mode") st.p.scale_mode = std::clamp((int)v, 0, 2);
            else if (k == "filter") st.p.filter = std::clamp((int)v, 0, 2);
            else if (k == "crt") st.p.crt = std::clamp(v, 0.0f, 1.0f);
            else if (k == "mesh") st.mesh = v != 0;
            else if (k == "tex") st.tex = v != 0;
            else if (k == "film") st.p.film = v != 0;                      // the film scaler over the rectangle below
            else if (k == "fx0") st.p.film_rect[0] = v;                    // (dots of the 1x frame; default the frame)
            else if (k == "fy0") st.p.film_rect[1] = v;
            else if (k == "fx1") st.p.film_rect[2] = v;
            else if (k == "fy1") st.p.film_rect[3] = v;
            else if (k == "bench") st.bench = (int)v;
            else if (k == "wide") st.wide = std::clamp((int)v, 0, 120);  // (W0 A) the dots on each side
            else if (k == "bars") st.bars = v != 0;
        }
        if (c == std::string::npos) break;
        p = c + 1;
    }
}

}  // namespace

int main(int argc, char **argv)
{
    std::vector<std::string> snaps;
    std::string driver, shots, shot_spec;
    uint32_t win_w = 1280, win_h = 960;
    for (int i = 1; i < argc; i++) {
        std::string a = argv[i];
        if (a == "--driver" && i + 1 < argc) driver = argv[++i];
        else if (a == "--shots" && i + 1 < argc) shots = argv[++i];
        else if (a == "--shot" && i + 1 < argc) shot_spec = argv[++i];
        else if (a == "--size" && i + 1 < argc) sscanf(argv[++i], "%ux%u", &win_w, &win_h);
        else if (a == "--dir" && i + 1 < argc) {
            std::vector<std::string> v;
            for (auto &e : std::filesystem::directory_iterator(argv[++i]))
                if (e.path().extension() == ".vdps") v.push_back(e.path().string());
            std::sort(v.begin(), v.end());
            snaps.insert(snaps.end(), v.begin(), v.end());
        } else snaps.push_back(a);
    }
    if (snaps.empty()) { fprintf(stderr, "usage: vdpview SNAP.vdps... | --dir DIR [--shot SPEC]\n"); return 2; }
    if (shots.empty()) {
        const char *bp = SDL_GetBasePath();     // the programs sit in Work/sf3pc/gpu/bin
        shots = bp ? (std::filesystem::path(bp) / ".." / "screenshots").lexically_normal().string() : "screenshots";
    }
    std::filesystem::create_directories(shots);
    if (!SDL_Init(SDL_INIT_VIDEO)) { fprintf(stderr, "SDL_Init: %s\n", SDL_GetError()); return 1; }
    GpuRenderer g;
    std::string err;
    if (!g.init(driver.empty() ? nullptr : driver.c_str(), false, err)) { fprintf(stderr, "%s\n", err.c_str()); return 1; }
    if (!g.init_present(SDL_GPU_TEXTUREFORMAT_R8G8B8A8_UNORM)) { fprintf(stderr, "present pipeline failed\n"); return 1; }
    SDL_GPUDevice *dev = g.device();
    State st;
    size_t cur = 0;
    VdpSnapshot snap;
    auto load = [&](size_t i) {
        snap = VdpSnapshot();
        if (!load_snapshot(snaps[i].c_str(), snap, err)) fprintf(stderr, "%s: %s\n", snaps[i].c_str(), err.c_str());
    };
    load(cur);

    if (!shot_spec.empty()) {
        parse_spec(shot_spec, st);
        SDL_GPUTexture *t = make_target(dev, win_w, win_h);
        SDL_GPUCommandBuffer *cmd = SDL_AcquireGPUCommandBuffer(dev);
        RenderOptions o;
        o.scale = st.scale; o.mesh_transparency = st.mesh; o.texture_filter = st.tex;
        wide_options(st, snap, o);
        g.render(cmd, snap, o, nullptr);
        g.present(cmd, t, win_w, win_h, st.p);
        SDL_GPUFence *f = SDL_SubmitGPUCommandBufferAndAcquireFence(cmd);
        SDL_WaitForGPUFences(dev, true, &f, 1);
        SDL_ReleaseGPUFence(dev, f);
        if (st.bench > 0) {     // the output pass alone, one fence wait per run (what the window's frame pays for it)
            std::vector<double> ms;
            for (int r = 0; r < st.bench + 5; r++) {
                Uint64 a = SDL_GetPerformanceCounter();
                SDL_GPUCommandBuffer *c2 = SDL_AcquireGPUCommandBuffer(dev);
                g.present(c2, t, win_w, win_h, st.p);
                SDL_GPUFence *f2 = SDL_SubmitGPUCommandBufferAndAcquireFence(c2);
                SDL_WaitForGPUFences(dev, true, &f2, 1);
                SDL_ReleaseGPUFence(dev, f2);
                if (r >= 5) ms.push_back((double)(SDL_GetPerformanceCounter() - a) * 1000.0 / (double)SDL_GetPerformanceFrequency());
            }
            std::sort(ms.begin(), ms.end());
            printf("output pass %ux%u film=%d: median %.3f ms, min %.3f, 95%% %.3f (%d runs)\n", win_w, win_h, st.p.film ? 1 : 0,
                   ms[ms.size() / 2], ms[0], ms[ms.size() * 95 / 100], st.bench);
        }
        std::string path = shots + "/" + shot_name(snaps[cur], st) + ".png";
        bool ok = save_target(dev, t, win_w, win_h, path);
        printf("%s %s\n", ok ? "saved" : "failed", path.c_str());
        SDL_ReleaseGPUTexture(dev, t);
        g.shutdown();
        SDL_Quit();
        return ok ? 0 : 1;
    }

    SDL_Window *win = SDL_CreateWindow("vdpview", (int)win_w, (int)win_h, SDL_WINDOW_RESIZABLE | SDL_WINDOW_HIGH_PIXEL_DENSITY);
    if (!win || !SDL_ClaimWindowForGPUDevice(dev, win)) { fprintf(stderr, "window: %s\n", SDL_GetError()); return 1; }
    SDL_GPUTexture *target = nullptr;
    uint32_t tw = 0, th = 0;
    bool quit = false, want_shot = false;
    double frame_ms = 0;
    FrameInfo fi;
    Uint64 last_title = 0;
    while (!quit) {
        SDL_Event e;
        while (SDL_PollEvent(&e)) {
            if (e.type == SDL_EVENT_QUIT) quit = true;
            else if (e.type == SDL_EVENT_KEY_DOWN) {
                SDL_Keycode k = e.key.key;
                if (k == SDLK_ESCAPE) quit = true;
                else if (k >= SDLK_1 && k <= SDLK_8) st.scale = (int)(k - SDLK_1) + 1;
                else if (k == SDLK_S) st.p.scale_mode = (st.p.scale_mode + 1) % 3;
                else if (k == SDLK_F) st.p.filter = (st.p.filter + 1) % 3;
                else if (k == SDLK_C) st.p.crt = st.p.crt > 0 ? 0 : st.crt_level;
                else if (k == SDLK_LEFTBRACKET) { st.crt_level = std::max(0.1f, st.crt_level - 0.1f); if (st.p.crt > 0) st.p.crt = st.crt_level; }
                else if (k == SDLK_RIGHTBRACKET) { st.crt_level = std::min(1.0f, st.crt_level + 0.1f); if (st.p.crt > 0) st.p.crt = st.crt_level; }
                else if (k == SDLK_M) st.mesh = !st.mesh;
                else if (k == SDLK_T) st.tex = !st.tex;
                else if (k == SDLK_RIGHT) { cur = (cur + 1) % snaps.size(); load(cur); }
                else if (k == SDLK_LEFT) { cur = (cur + snaps.size() - 1) % snaps.size(); load(cur); }
                else if (k == SDLK_P || k == SDLK_F12) want_shot = true;
            }
        }
        SDL_GPUCommandBuffer *cmd = SDL_AcquireGPUCommandBuffer(dev);
        SDL_GPUTexture *sc = nullptr;
        uint32_t sw = 0, sh = 0;
        if (!SDL_WaitAndAcquireGPUSwapchainTexture(cmd, win, &sc, &sw, &sh) || !sc) {
            SDL_SubmitGPUCommandBuffer(cmd);
            continue;
        }
        if (!target || tw != sw || th != sh) {
            if (target) SDL_ReleaseGPUTexture(dev, target);
            target = make_target(dev, sw, sh);
            tw = sw; th = sh;
        }
        Uint64 t0 = SDL_GetPerformanceCounter();
        RenderOptions o;
        o.scale = st.scale; o.mesh_transparency = st.mesh; o.texture_filter = st.tex;
        wide_options(st, snap, o);
        g.render(cmd, snap, o, &fi);
        g.present(cmd, target, tw, th, st.p);
        SDL_GPUBlitInfo bi;
        SDL_zero(bi);
        bi.source.texture = target; bi.source.w = tw; bi.source.h = th;
        bi.destination.texture = sc; bi.destination.w = sw; bi.destination.h = sh;
        bi.load_op = SDL_GPU_LOADOP_DONT_CARE;
        bi.filter = SDL_GPU_FILTER_NEAREST;
        SDL_BlitGPUTexture(cmd, &bi);
        SDL_GPUFence *f = SDL_SubmitGPUCommandBufferAndAcquireFence(cmd);
        if (f) { SDL_WaitForGPUFences(dev, true, &f, 1); SDL_ReleaseGPUFence(dev, f); }
        frame_ms = (double)(SDL_GetPerformanceCounter() - t0) * 1000.0 / (double)SDL_GetPerformanceFrequency();
        if (want_shot) {
            want_shot = false;
            std::string path = shots + "/" + shot_name(snaps[cur], st) + ".png";
            printf("%s %s\n", save_target(dev, target, tw, th, path) ? "saved" : "failed", path.c_str());
        }
        Uint64 nowt = SDL_GetTicks();
        if (nowt - last_title > 250) {
            last_title = nowt;
            char title[512];
            snprintf(title, sizeof title, "vdpview  %s  |  %dx (%dx%d)  %s  %s  CRT %.1f%s%s  |  setup %.2f ms, frame %.2f ms  [%s]",
                     std::filesystem::path(snaps[cur]).filename().string().c_str(), st.scale, fi.out_w, fi.out_h,
                     mode_name(st.p.scale_mode), filter_name(st.p.filter), st.p.crt, st.mesh ? "  mesh=transparency" : "",
                     st.tex ? "  texture filter" : "", fi.cpu_ms, frame_ms, g.driver_name());
            SDL_SetWindowTitle(win, title);
        }
    }
    if (target) SDL_ReleaseGPUTexture(dev, target);
    SDL_ReleaseWindowFromGPUDevice(dev, win);
    SDL_DestroyWindow(win);
    g.shutdown();
    SDL_Quit();
    return 0;
}
