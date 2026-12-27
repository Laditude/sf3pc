// The window (M1): SDL3 window, the GPU renderer (runtime/video/gpu) over each frame the game's thread hands over
// (video_latch.cpp), the v1 display options from sf3pc.ini and hotkeys, keyboard and gamepads (input.cpp),
// window / borderless / fullscreen, screenshots and a per-frame log.
//
//   sf3pc64 DISC.cue [--config FILE] [--input-map FILE] [--scale N] [--vsync 0|1] [--pacing 0|1]
//                    [--mode windowed|borderless|fullscreen] [--size WxH] [--driver direct3d12|vulkan]
//                    [--shots DIR] [--shot-at N[,N...]] [--frame-log FILE] [--virtual-pad FILE] [--no-save]
//                    [--scene-list 0|1] [--scene-check FILE] [--dump-frames DIR]
//
// --config / --input-map: the settings and pad mapping files (default sf3pc.ini and input.ini next to the program,
// written with the defaults in defaults/ when missing). --shot-at: a screenshot of the first frame drawn at or after
// each of those frame numbers. --frame-log: one CSV line per frame drawn (the frame, the game's own frame counter, the
// pad the game reads, VDP1's frame-buffer change, the frames the window skipped, the game thread's work since its last
// V-blank, the pacing's sleep, the renderer's CPU setup and the frame's render time (setup, upload, passes, output
// pass, submit to fence), the interval between new frames on screen, the wait for a swapchain image, the display lock
// (refreshes per game frame, 0: own clock), the display's refresh rate, the refreshes that showed the previous frame
// again before this one while locked; then where the time went: the game's thread's wake after the window's tick,
// the window's event and input pass, its wait for the frame, the render up to the submit, the wait for its fence).
// --virtual-pad FILE (tests): an SDL
// virtual gamepad pressed by a script, so the whole gamepad path runs (SDL's gamepad state, the mapping file, the SMPC):
// lines "FRAME[-LAST] BUTTONS", BUTTONS SDL gamepad button names (south, east, start, dpdown, ...) joined by + or
// spaces, held while the game's newest frame is in the range. --no-save: hotkey changes are not written back.
// --dump-frames DIR (test): with --shot-at, each frame's snapshot (.vdps) and which commands come from SGL's 3D output (.cls) for vdpgpu.
// --scene-list: sf3pc.ini's video.scene_list for this run (1: the 3D drawn from the SGL-level scene list by the exact
// back end, runtime/video/scene; 0: from VDP1's memory). --scene-check FILE (test): for every new frame the window
// draws, the exact back end's list against the latched one, then at 1x the GPU's VDP1 frame buffer and picture from the
// VDP1 path and from the exact back end, and the CPU reference's from the exact back end, compared dot for dot (one
// line per frame in FILE, the totals at the end). --scene-host 1 (test): draw every scene-list frame from the host
// command array (VdpSnapshot::host_cmds) instead of the latched VRAM, also for lists that fit; --scene-check then
// compares that path too (GPU and CPU reference from the array against the same from VRAM).
#include "app.h"
#include "sat.h"
#include "frontend.h"
#include "../video/gpu/gpu_renderer.h"
#include "../video/gpu/gpu_selftest.h"
#include "gpu_vendor.h"
#include "../video/ref/png_write.h"
#include "../video/ref/vdp1_ref.h"
#include "../video/ref/vdp2_ref.h"
#include "../video/scene/scene_exact.h"
#include "../video/enhanced/enhanced.h"
#include "../video/enhanced/interp.h"
#include "../video/hd/texsvc.h"
#include "fontpack.h"
#include "iconpack.h"
#include "spriteedge.h"
#include "menu.h"
#include "snapshot.h"
#include "saves.h"
#include "gamecopy.h"
#include <functional>
#include "sgltap.h"
#include <memory>
#include "app_defaults_gen.h"
#include "menu_switches_gen.h"
#include <SDL3/SDL.h>
#include <algorithm>
#include <cmath>
#include <cstdarg>
#include <cstdio>
#include <cstdlib>
#include <chrono>
#include <cstring>
#include <filesystem>
#include <map>
#include <sstream>
#include <thread>
#include "plat.h"

void texrep_finish(void);        // p0/src/texrep.cpp (SG4d)

using namespace app;
using namespace vdpgpu;
namespace vdpgpu { extern uint32_t g_dbg_rec; extern int g_dbg_override; }
void sglnat_set_ini(int);                   // p0/src/sglnative.cpp, sglbuf.cpp: sf3pc.ini's sgl_native, sgl_limits (a command line's wins)
void sglbuf_set_ini(int);
void sgltap_look_log(FILE *f);              // p0/src/sgltap.cpp: TEST (P25/P26, --interp-test) 1ST's look-at calls to f
void sgltap_look_on(void);                  // p0/src/sgltap.cpp: (R7) 1ST's look-at kept with each scene list (the in-between camera)

namespace {

enum { MODE_WINDOWED = 0, MODE_BORDERLESS = 1, MODE_FULLSCREEN = 2 };
const char *MODE_NAMES[] = {"windowed", "borderless", "fullscreen"};
const char *SCALING_NAMES[] = {"integer", "fit", "stretch"};
const char *FILTER_NAMES[] = {"sharp", "sharp-bilinear", "smooth"};

struct CmdLine {
    std::string config, input_map, driver, shots, frame_log, vpad, mode, scene_check;
    int scene_host = 0, scene_time = 0, sgl_limits = -1;
    int scale = 0, vsync = -1, pacing = -1, w = 0, h = 0, scene_list = -1, film_scaler = -1, sgl_enhanced = -1;
    int sgl_persp = -1, sgl_color24 = -1, hd_pool_mb = 0;     // SG4c: --sgl-persp, --sgl-color24, --hd-pool-mb
    int hd_mipmaps = -1;                    // hdmip: --hd-mipmaps 0|1
    int frame_rate = -1;                    // SG8: --frame-rate 30|60|120
    float interp_jump = 0;                  // SG8 (test): --interp-jump D, the view-space jump limit
    float interp_sprite_jump = 0;           // SG8 (test): --interp-sprite-jump D, the sprite limit in dots
    int interp_camera = 1;                  // SG8 (test): --interp-camera 0, no camera model (phase 1's nearest-block matching)
    int interp_at_a = 0;                    // SG8 (test): --interp-at-a 1, every decision at its real t with every place at A's
    int interp_pair_old = 0;                // SG8 (test): --interp-pair-old 1, the phase 2 record pairing
    int interp_monotonic = 1;               // SG8 (test): --interp-monotonic 0, a refresh may show an earlier game moment than the one before
    int interp_delay = 1;                   // SG8 (test): --interp-delay 0, VDP2 of the V-blank now instead of the delayed one
    int interp_zoom = 1;                    // SG8 (test): --interp-zoom 0, a focal change is a cut (phase 3)
    float interp_zoom_limit = 0;            // SG8 (test): --interp-zoom-limit F, the focal factor above which a change is a cut
    int interp_enter = 1;                   // SG8 (test): --interp-enter 0, objects entering the view come with the next pair (phase 3)
    int interp_hold = 0;                    // TEST (--interp-hold 1): an in-between refresh that leaves polygons out keeps the last picture (a stutter:
                                            // not for players, the owner 13 Dec 2026; B's memory draws them instead, interp_b_mem)
    int interp_b_mem = 1;                   // (13 Dec 2026) the in-between pictures draw the polygons A's VDP1 memory can't serve from B's memory
                                            // (enh::InterpParams::b_mem); --interp-b-mem 0: left out, as before
    int interp_game_camera = 1;             // (R7) the camera from 1ST's look-at (enh::InterpParams::game_camera); --interp-game-camera 0: the vote alone
    int interp_sprite_regroup = 1;          // (R9) unpaired sprites pair in any group, mirrored or not (enh::InterpParams::sprite_regroup); 0: as R9
    int interp_sprite_depth = 1;            // (R9) crossed units' pairs undone, units without a partner move with a neighbour (sprite_depth); 0: as R9
    int interp_sprite_window = 1;           // (R9) a sliding window is paired by its slide (sprite_window); 0: as R9
    float interp_pose_skew = 0.25f;         // (R9) poses of matrices this far off square turn (enh::InterpParams::pose_skew); 0.03: as R9
    float interp_model_cut = 90.0f;         // (R9) a part turning more than this holds its model at A's pose (model_cut); 0: as R9
    int interp_vdp2 = 1;                    // SG8 (test): --interp-vdp2 0, VDP2's planes move only with their own steps (phase 3)
    float interp_vdp2_limit = 0;            // SG8 (test): --interp-vdp2-limit D, the scroll move (dots) above which a plane cuts
    std::string interp_log;                 // SG8 (test): --interp-log FILE
    std::string interp_test;                // TEST (P25/P26): --interp-test FILE in a headless run (frontend_interp_test)
    int window_sync = 0;                    // SG8 (test): --window-sync 1, the game waits for the window to take each frame
    int hd_preload = -1, hd_sync = -1, hd_threads = 0, hd_budget_mb = -1;   // hdstream: --hd-preload 0|1, --hd-sync 0|1, --hd-threads N, --hd-upload-mb N
    std::string hd_pack;                    // --hd-pack DIR (main.cpp hands it over; the window's own texture service loads it)
    std::string enh_cmp, enh_cmp_file;      // --enh-compare MODE FILE (test): the enhanced picture with the SG4c switch MODE (persp | color24 | hd | all) against without
    std::string enh_check, enh_pics;        // --sgl-enhanced-check FILE, --enh-pics DIR (tests)
    std::vector<u32> enh_pic_at;
    int enh_pic_scale = 4;
    bool no_save = false;
    std::vector<u32> shot_at;
    std::string dump_dir;                   // --dump-frames DIR (test, r23): each --shot-at frame's snapshot (.vdps) and command classes (.cls)
    bool update_ini = false;                // --update-ini (launcher phase 3): sf3pc.ini's missing keys added with their defaults, then exit
    bool gpu_check = false;                 // --gpu-check (26 Dec 2026): the graphics driver chosen and checked as a start does, then exit
    std::string gpu_fail;                   // --gpu-check-fail DRIVER[,DRIVER] (TEST): the check reports those drivers' frames wrong
    std::string gpu_vendor;                 // --gpu-vendor-test HEX|none (TEST): the card's maker as if DXGI gave that PCI vendor id
    std::string gpu_nostart;                // --gpu-no-start DRIVER[,DRIVER] (TEST): those drivers fail to start, as a missing one does
    int text_font = -1;                     // --text-font 0-5 (over [text] font)
    int text_icons = -1;                    // --text-icons 0|1 (over [text] icons)
    int spr_outl = -1;                      // --sprite-outlines 0|1|2 (over [video] sprite_outlines)
    std::string font_pack;                  // --font-pack DIR (default: the install's derived/fontpack)
    u32 menu_at = 0;                        // TEST --menu-at FRAME[:KEYS]: the options menu opened at FRAME, KEYS pressed (up, down,
    std::string menu_keys;                  // left, right, ok, back, erase, comma-separated), one screenshot, then the program ends
                                            // (13 Dec 2026: a key a pass of the window's loop, none while a PC save or load runs)
                                            // (18 Dec 2026, DC-PC A's checks) "menu" opens the menu again when it is closed (a PC
                                            // save's Load closes it): a page read after the load
} g_cl;

struct Settings {
    int scale = 4, scaling = SCALE_FIT, filter = FILTER_SHARP_BILINEAR, mode = MODE_WINDOWED, w = 1280, h = 960;
    float crt = 0, crt_level = 0.6f;
    bool mesh = false, tex = false, vsync = true, pacing = true, save = true;
    // (11 Dec 2026, the owner: upscaled intro films) the films' picture while one plays: 0 as the filter draws it, 1 a bicubic,
    // 2 the edge-directed upscale (sharp across edges, smooth along them; present.hlsl film_sample_edge). Default 1 (the owner, 12 Dec)
    int film_scaler = 1;
    bool scene_list = false;        // the 3D from the SGL-level scene list (the exact back end); off: VDP1's memory
    bool sgl_limits = false;        // SG6: the PC-raised drawing limits (the scene list's frame is trusted over VDP1's list)
    bool sgl_enhanced = false;      // SG4b: the 3D drawn from the float front end's polygons (needs the scene list; default off)
    bool sgl_persp = false;         // SG4c: perspective-correct texture mapping of the float polygons (needs sgl_enhanced)
    bool sgl_color24 = false;       // SG4c: Gouraud at 8 bits in the 24-bit colour plane (needs sgl_enhanced)
    int hd_pool_mb = 128;           // SG4c: the GPU pixel pool of the HD textures
    int frame_rate = 60;            // SG8: 30 (the game's own rate), 60 (the default: the owner, 12 Dec 2026) or 120 refreshes a second drawn between the game's pictures (turns sgl_enhanced on)
    int hd_mipmaps = 1;             // hdmip: mip levels for the HD images, chosen by the screen footprint (1 on, 0 off)
    int hd_preload = -1;            // hdstream: -1 auto (decode the pack ahead when it fits the pool), 0 stream only, 1 decode ahead what fits
    bool sgl_native = false;        // SGL's slave as the game's own C instead of the SH-2 interpreter (SG5)
    std::string driver, shots;
    std::string hd_pack;            // SG3b: the HD texture pack folder (empty: none); --hd-pack wins
    int text_font = 1;              // FT1/FT2: 0 the original font, 1 smooth (fontlib style d, the default), 2 smooth pixel (style b), 3 Japanese English, 4 Japanese English Smooth (FT3), 5 Japanese English Smooth pixel
    int text_icons = 1;             // the menu icons: 1 smooth (app/iconpack.h, the default), 0 the original
    int spr_outl = 1;               // the outlines of the character sprites and their round shadows (app/spriteedge.h): 0 the original, 1 light (the default), 2 smooth
    // [audio] vol_master, vol_music, vol_sfx, vol_voice, vol_films, vol_menu, vol_battle (the menu's; sound.cpp's order). (12 Dec
    // 2026, the owner: menu sounds and battle sounds each their own slider) vol_sfx: the other effects (towns, the field)
    int vol[7] = {100, 100, 100, 100, 100, 100, 100};
} g_set;

int index_of(const char *const *names, int n, const std::string &v, int def)
{
    for (int i = 0; i < n; i++)
        if (v == names[i]) return i;
    return def;
}

std::string fmt(const char *f, ...)
{
    char b[1024];
    va_list ap;
    va_start(ap, f);
    vsnprintf(b, sizeof b, f, ap);
    va_end(ap);
    return b;
}

std::atomic<const char *> g_finish_why{nullptr};

void on_finish(const char *why)                     // game thread (sched.cpp's finish): the window ends the process
{
    g_finish_why = why;
    g_ctl.parked = true;
    for (;;) plat_sleep_ms(1000);
}

// A fatal stop with a window (dispatch.cpp's fatal, through g_fe_fatal): the report is already in the crash log; the
// player is shown the message and the log's path in a message box, then the process ends (exit code 2, as headless).
// The box belongs to the window's thread: the game's thread hands it over and parks; if the window's thread does not
// take it within 3 s (stuck), the game's thread shows it itself, with no parent window.
std::string g_fatal_text;
std::atomic<bool> g_fatal_pending{false}, g_fatal_taken{false};
uint64_t g_main_tid;
SDL_Window *g_win;

[[noreturn]] void fatal_box(SDL_Window *parent)
{
    SDL_ShowSimpleMessageBox(SDL_MESSAGEBOX_ERROR, "SF3PC", g_fatal_text.c_str(), parent);
    fflush(stdout);
    fflush(stderr);
    _exit(2);
}

void on_fatal(const char *msg, const char *log_path)
{
    g_fatal_text = std::string("The game stopped because of an error:\n\n") + msg + "\n\n" +
                   (*log_path ? std::string("A report was written to\n") + log_path
                              : std::string("The report could not be written to a file (it went to the console)."));
    printf("sf3pc: crash log %s\n", *log_path ? log_path : "(not written)");
    if (plat_thread_id() == g_main_tid) fatal_box(g_win);
    g_ctl.parked = true;
    g_fatal_pending = true;
    for (int i = 0; i < 300 && !g_fatal_taken; i++) plat_sleep_ms(10);
    if (!g_fatal_taken) fatal_box(nullptr);
    for (;;) plat_sleep_ms(1000);
}

// ---- the test pad ----
struct VStep { u32 first, last; std::vector<int> buttons; };
std::vector<VStep> g_vsteps;
SDL_Joystick *g_vjoy;

bool vpad_load(const std::string &path, std::string &err)
{
    FILE *f = fopen(path.c_str(), "r");
    if (!f) { err = "cannot read " + path; return false; }
    char line[512];
    while (fgets(line, sizeof line, f)) {
        char *h = strchr(line, '#');
        if (h) *h = 0;
        char *e;
        VStep s;
        s.first = strtoul(line, &e, 10);
        if (e == line) continue;
        s.last = s.first;
        if (*e == '-') s.last = strtoul(e + 1, &e, 10);
        std::string rest(e), tok;
        for (char &c : rest) if (c == '+' || c == '\t' || c == '\r' || c == '\n') c = ' ';
        std::stringstream ss(rest);
        while (ss >> tok) {
            SDL_GamepadButton b = (SDL_GamepadButton)input_button_from_name(tok.c_str());
            if (b == SDL_GAMEPAD_BUTTON_INVALID) { err = "virtual pad: unknown button " + tok; fclose(f); return false; }
            s.buttons.push_back(b);
        }
        g_vsteps.push_back(s);
    }
    fclose(f);
    SDL_VirtualJoystickDesc d;
    SDL_INIT_INTERFACE(&d);
    d.type = SDL_JOYSTICK_TYPE_GAMEPAD;
    d.naxes = SDL_GAMEPAD_AXIS_COUNT;
    d.nbuttons = SDL_GAMEPAD_BUTTON_COUNT;
    d.button_mask = (Uint32)((1ull << SDL_GAMEPAD_BUTTON_COUNT) - 1);
    d.axis_mask = (Uint32)((1u << SDL_GAMEPAD_AXIS_COUNT) - 1);
    d.name = "SF3PC virtual test pad";
    SDL_JoystickID id = SDL_AttachVirtualJoystick(&d);
    if (!id) { err = std::string("virtual pad: ") + SDL_GetError(); return false; }
    g_vjoy = SDL_OpenJoystick(id);
    return g_vjoy != nullptr;
}

void vpad_step(u32 frame)
{
    if (!g_vjoy) return;
    bool down[SDL_GAMEPAD_BUTTON_COUNT] = {};
    for (auto &s : g_vsteps)
        if (frame >= s.first && frame <= s.last)
            for (int b : s.buttons) down[b] = true;
    for (int b = 0; b < SDL_GAMEPAD_BUTTON_COUNT; b++) SDL_SetJoystickVirtualButton(g_vjoy, b, down[b]);
}

// ---- pictures ----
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

// Screenshots: the target is read back here (a fence wait of a millisecond or two), then compressed and written by a
// thread of its own with SDL's PNG writer (deflate; a 1280 x 960 frame takes about 0.1 s), so the window keeps
// pumping its events and presenting. g_shots_busy counts the writers still running; the end waits for them.
std::atomic<int> g_shots_busy{0};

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
    std::vector<uint8_t> rgba;
    if (p) rgba.assign(p, p + (size_t)w * h * 4);
    SDL_UnmapGPUTransferBuffer(dev, dl);
    SDL_ReleaseGPUTransferBuffer(dev, dl);
    if (rgba.empty()) return false;
    g_shots_busy++;
    std::thread([rgba = std::move(rgba), w, h, path]() mutable {
        // opaque: the target's alpha is 1 everywhere; RGB24 keeps the file small
        std::vector<uint8_t> rgb((size_t)w * h * 3);
        for (size_t i = 0; i < (size_t)w * h; i++) { rgb[3 * i] = rgba[4 * i]; rgb[3 * i + 1] = rgba[4 * i + 1]; rgb[3 * i + 2] = rgba[4 * i + 2]; }
        SDL_Surface *s = SDL_CreateSurfaceFrom((int)w, (int)h, SDL_PIXELFORMAT_RGB24, rgb.data(), (int)w * 3);
        bool ok = s && SDL_SavePNG(s, path.c_str());
        if (s) SDL_DestroySurface(s);
        if (!ok) ok = vdpref::write_png(path.c_str(), (int)w, (int)h, rgb.data());   // (uncompressed, as before)
        printf("sf3pc: %s %s\n", ok ? "screenshot" : "screenshot failed:", path.c_str());
        g_shots_busy--;
    }).detach();
    return true;
}

// The swapchain's refresh against the game's 59.8 Hz: k > 0 when the display shows k refreshes per game frame within
// 1% (60 Hz: 1; 120 Hz: 2), else 0 (own clock)
// a display mode's refresh rate in Hz (its exact fraction when SDL has one: 59.94, not 60); 0 when unknown
static float mode_hz(const SDL_DisplayMode *dm)
{
    if (!dm) return 0;
    if (dm->refresh_rate_numerator > 0 && dm->refresh_rate_denominator > 0)
        return (float)dm->refresh_rate_numerator / (float)dm->refresh_rate_denominator;
    return dm->refresh_rate;
}

int lock_ratio(SDL_Window *win, float *hz)
{
    float r = mode_hz(SDL_GetCurrentDisplayMode(SDL_GetDisplayForWindow(win)));
    *hz = r;
    double game = 1.0 / sched_frame_seconds();
    for (int k = 1; k <= 4; k++)
        if (r > 0 && std::fabs(r / k - game) / game < 0.01) return k;
    return 0;
}

// Before the window shows: one frame through every pipeline the window uses (the renderer's passes at the set
// internal resolution, the output pass, and SDL's blit into the swapchain's format, whose pipeline SDL makes on
// first use), so the driver's pipeline work (6.6 s once under load, M1) happens while no window waits for its events
double warm_up(GpuRenderer &g, SDL_GPUDevice *dev, SDL_Window *win, int scale)
{
    Uint64 t0 = SDL_GetPerformanceCounter();
    vdpref::VdpSnapshot s;
    s.vdp1_vram.assign(0x80000, 0);
    s.vdp1_vram[0] = 0x80;                                    // a list that ends at once
    s.vdp2_vram.assign(0x80000, 0);
    s.cram.assign(0x1000, 0);
    s.vdp2_regs.assign(0x200, 0);
    s.vdp2_regs[0] = 0x80;                                    // display on, 320 x 224
    SDL_GPUTexture *t = make_target(dev, 320, 240);
    SDL_GPUTextureCreateInfo ti;
    SDL_zero(ti);
    ti.type = SDL_GPU_TEXTURETYPE_2D;
    ti.format = SDL_GetGPUSwapchainTextureFormat(dev, win);
    ti.usage = SDL_GPU_TEXTUREUSAGE_COLOR_TARGET;
    ti.width = 320; ti.height = 240; ti.layer_count_or_depth = 1; ti.num_levels = 1;
    SDL_GPUTexture *sc = SDL_CreateGPUTexture(dev, &ti);
    SDL_GPUCommandBuffer *cmd = SDL_AcquireGPUCommandBuffer(dev);
    RenderOptions o;
    o.scale = scale;
    FrameInfo fi;
    g.render(cmd, s, o, &fi);
    PresentOptions po;
    if (t) g.present(cmd, t, 320, 240, po);
    if (t && sc) {
        SDL_GPUBlitInfo bi;
        SDL_zero(bi);
        bi.source.texture = t; bi.source.w = 320; bi.source.h = 240;
        bi.destination.texture = sc; bi.destination.w = 320; bi.destination.h = 240;
        bi.load_op = SDL_GPU_LOADOP_DONT_CARE;
        bi.filter = SDL_GPU_FILTER_NEAREST;
        SDL_BlitGPUTexture(cmd, &bi);
    }
    SDL_GPUFence *f = SDL_SubmitGPUCommandBufferAndAcquireFence(cmd);
    if (f) { SDL_WaitForGPUFences(dev, true, &f, 1); SDL_ReleaseGPUFence(dev, f); }
    if (t) SDL_ReleaseGPUTexture(dev, t);
    if (sc) SDL_ReleaseGPUTexture(dev, sc);
    return (double)(SDL_GetPerformanceCounter() - t0) * 1000.0 / (double)SDL_GetPerformanceFrequency();
}

// (26 Dec 2026) The graphics driver ([video] driver, --driver; empty: by the card's maker, DXGI's vendor id before any device:
// NVIDIA Direct3D 12 first, any other card Vulkan first), checked before the window shows with the
// renderer's test frame (runtime/video/gpu/gpu_selftest.cpp: drawn by the GPU and by the CPU reference, compared at 1x and at
// the internal resolution set). A player's AMD card on D3D12 drew a black picture while the sound and the Esc menu worked; a
// driver that draws the frame wrong, or does not start, is left for this run and the other one taken when it draws the frame
// right; when neither does, the first that started is kept. The log names the card, each driver tried and what the check
// found; the setting itself is not changed (the Esc menu's Graphics Driver row changes it).
std::string g_gpu_now;          // the driver in use (SDL's name: direct3d12, vulkan)
std::string g_gpu_why;          // why it is not the one set ("" when it is)

void gpu_say(GpuRenderer &g)
{
    SDL_PropertiesID p = SDL_GetGPUDeviceProperties(g.device());
    const char *name = p ? SDL_GetStringProperty(p, SDL_PROP_GPU_DEVICE_NAME_STRING, "") : "";
    const char *dn = p ? SDL_GetStringProperty(p, SDL_PROP_GPU_DEVICE_DRIVER_NAME_STRING, "") : "";
    const char *ver = p ? SDL_GetStringProperty(p, SDL_PROP_GPU_DEVICE_DRIVER_VERSION_STRING, "") : "";
    printf("sf3pc: graphics card %s, %s%s%s%s%s\n", *name ? name : "(no name given)", g.driver_name(), *dn ? ", driver " : "", dn,
           *ver ? " " : "", ver);
}

// the name a message gives a driver
const char *driver_label(const std::string &d) { return d == "direct3d12" ? "Direct3D 12" : d == "vulkan" ? "Vulkan" : d.c_str(); }

std::string other_driver(const std::string &d) { return d == "direct3d12" ? "vulkan" : d == "vulkan" ? "direct3d12" : ""; }

// D in the comma list LIST (the test switches)
bool listed(const std::string &list, const std::string &d)
{
    return !d.empty() && (std::string(",") + list + ",").find(std::string(",") + d + ",") != std::string::npos;
}

std::string device_name(GpuRenderer &g)
{
    SDL_PropertiesID p = SDL_GetGPUDeviceProperties(g.device());
    const char *name = p ? SDL_GetStringProperty(p, SDL_PROP_GPU_DEVICE_NAME_STRING, "") : "";
    return name ? name : "";
}

bool gpu_check(GpuRenderer &g, int scale)
{
    Uint64 t0 = SDL_GetTicksNS();
    gpucheck::Result r = gpucheck::run(g, std::max(1, scale));
    double ms = (SDL_GetTicksNS() - t0) / 1e6;
    bool forced = listed(g_cl.gpu_fail, g.driver_name());
    printf("sf3pc: graphics check on %s: %s (%s) in %.0f ms%s\n", g.driver_name(), r.ok && !forced ? "right" : "WRONG", r.report.c_str(),
           ms, forced ? " (made wrong by --gpu-check-fail, a test)" : "");
    return r.ok && !forced;
}

// one driver started ("": SDL's choice); --gpu-no-start (TEST) makes the listed ones fail as a driver that is missing does
bool gpu_start(GpuRenderer &g, const std::string &d, std::string &err)
{
    if (listed(g_cl.gpu_nostart, d)) { err = "made not to start by --gpu-no-start (a test)"; return false; }
    return g.init(d.empty() ? nullptr : d.c_str(), false, err);
}

// (26 Dec 2026, the R9 hotfix) the message the start shows in a box (frontend_run; --gpu-check prints it): no driver drew the
// check's frame right (the game starts, its picture may be wrong), or none started (g_gpu_box_stop: the start ends). "": none
std::string g_gpu_box;
bool g_gpu_box_stop;

bool gpu_open(GpuRenderer &g, const std::string &want, int scale, std::string &err)
{
    g_gpu_box.clear();
    g_gpu_box_stop = false;
    std::string card;                                      // the card's name: DXGI's, else the first device's
    unsigned vid = gpu_vendor_id(card);
    std::string vtest;
    if (!g_cl.gpu_vendor.empty()) {                         // (--gpu-vendor-test HEX|none, a test)
        vid = g_cl.gpu_vendor == "none" ? 0u : (unsigned)strtoul(g_cl.gpu_vendor.c_str(), nullptr, 16);
        vtest = "; made so by --gpu-vendor-test, a test";
    }
    std::string a, b;                                       // the drivers in the order they are tried
    if (!want.empty()) {
        a = want;
        b = other_driver(want);                             // (an unknown name set: then SDL's choice)
        printf("sf3pc: graphics driver %s first, as set (sf3pc.ini [video] driver, or --driver)\n", want.c_str());
    } else {
        // with no driver set: an NVIDIA card on Direct3D 12 first, any other card (or a maker not read) on Vulkan first. A
        // player's AMD card drew a black picture on Direct3D 12 and the right one on Vulkan; the fixed Direct3D 12 path has not
        // been seen on another maker's card yet
        bool nv = vid == 0x10DE;
        a = nv ? "direct3d12" : "vulkan";
        b = other_driver(a);
        printf("sf3pc: graphics driver: none set; the card's maker %s (PCI vendor id 0x%04X%s%s%s): %s first, then %s%s\n",
               gpu_vendor_name(vid), vid, card.empty() ? "" : ", ", card.c_str(), vtest.c_str(), a.c_str(), b.c_str(),
               nv ? "" : " (Direct3D 12 is not yet seen to draw right on other makers' cards)");
    }
    bool started = gpu_start(g, a, err);
    std::string first;
    if (started) {
        first = g.driver_name();
        if (card.empty()) card = device_name(g);
        gpu_say(g);
        if (gpu_check(g, scale)) { g_gpu_now = first; return true; }
        g.shutdown();
        g = GpuRenderer();
    } else printf("sf3pc: graphics driver %s did not start: %s\n", a.c_str(), err.c_str());
    if (card.empty()) card = "this computer's graphics card";
    std::string err2;
    if (gpu_start(g, b, err2)) {
        if (card == "this computer's graphics card" && !device_name(g).empty()) card = device_name(g);
        gpu_say(g);
        bool ok = gpu_check(g, scale);
        if (ok || !started) {
            g_gpu_now = g.driver_name();
            g_gpu_why = started ? first + " drew the check's frame wrong"
                      : ok ? a + " did not start" : a + " did not start and " + g_gpu_now + " drew the check's frame wrong";
            printf("sf3pc: graphics driver %s taken for this run: %s (the setting: sf3pc.ini [video] driver, or the Esc menu's "
                   "Display page)\n", g_gpu_now.c_str(), g_gpu_why.c_str());
            if (!ok)
                g_gpu_box = "Before the game starts, SF3PC draws a test picture to check its graphics. On " + card + ", " +
                            driver_label(a) + " did not start and " + driver_label(g_gpu_now) + " drew the test picture wrong.\n\n"
                            "The game will start with " + driver_label(g_gpu_now) + ", but its picture may be black or wrong. "
                            "Updating the graphics card's driver may help.";
            return true;
        }
        g.shutdown();
        g = GpuRenderer();
    } else printf("sf3pc: graphics driver %s did not start: %s\n", b.empty() ? "SDL's choice" : b.c_str(), err2.c_str());
    if (!started) {
        g_gpu_box_stop = true;
        g_gpu_box = "SF3PC could not start Direct3D 12 or Vulkan on " + card + ", so the game cannot start.\n\n"
                    "Updating the graphics card's driver may help.";
        err += "; " + err2;
        return false;
    }
    if (!gpu_start(g, first, err)) return false;
    g_gpu_now = g.driver_name();
    g_gpu_why = "no driver drew the check's frame right";
    printf("sf3pc: no graphics driver drew the check's frame right: %s kept (the picture may be wrong)\n", g_gpu_now.c_str());
    g_gpu_box = "Before the game starts, SF3PC draws a test picture to check its graphics. On " + card + ", neither Direct3D 12 "
                "nor Vulkan drew it right.\n\nThe game will start with " + driver_label(g_gpu_now) + ", but its picture may be "
                "black or wrong. Updating the graphics card's driver may help; the Esc menu's Display page can set the other "
                "driver for the next start.";
    return true;
}

}  // namespace

// The threads' scheduling. Once a frame the window's thread (events, render, present) and the game's thread each wait
// for the other (the hand-over, the display lock's tick); when every core is busy with other programs, a thread of
// normal priority that wakes waits behind their normal threads for its turn, and frames are missed (P5 media: 193 of
// 3,420 at 88-100 % CPU). Raised above normal, they run when they wake. Both wait for most of each frame, so this takes
// little from other programs. SF3PC_PRIORITY (a test switch): high (THREAD_PRIORITY_HIGHEST, the default), mmcss (the
// Multimedia Class Scheduler's "Games" task), normal (as before).
void app::thread_priority_raise(const char *who)
{
    const char *m = getenv("SF3PC_PRIORITY");
    std::string mode = m && *m ? m : "high";
    bool ok = true;
    if (mode == "high") ok = plat_priority_high();
    else if (mode == "mmcss") ok = plat_priority_mmcss();
    else mode = "normal";
    printf("sf3pc: %s thread priority %s%s\n", who, mode.c_str(), ok ? "" : " (refused)");
}

namespace {

// ---- settings ----
int norm_rate(int r) { return r >= 120 ? 120 : r >= 60 ? 60 : 30; }

void load_settings(const std::string &path)
{
    Ini ini;
    ini.load(path);
    Settings &s = g_set;
    s.scale = std::clamp(ini.geti("video.scale", s.scale), 1, 8);
    s.scaling = index_of(SCALING_NAMES, 3, ini.get("video.scaling", "fit"), SCALE_FIT);
    s.filter = index_of(FILTER_NAMES, 3, ini.get("video.filter", "sharp-bilinear"), FILTER_SHARP_BILINEAR);
    s.crt = std::clamp((float)ini.getf("video.crt", 0), 0.0f, 1.0f);
    s.crt_level = std::clamp((float)ini.getf("video.crt_level", 0.6), 0.1f, 1.0f);
    s.mesh = ini.get("video.mesh", "dots") == "transparency";
    s.tex = ini.geti("video.texture_filter", 0) == 1;   // (2 and 3 were R3's outline modes, gone: off)
    s.vsync = ini.geti("video.vsync", 1) != 0;
    s.driver = ini.get("video.driver", "");
    s.scene_list = ini.geti("video.scene_list", 0) != 0;
    s.sgl_native = ini.geti("video.sgl_native", 0) != 0;
    s.sgl_enhanced = ini.geti("video.sgl_enhanced", 0) != 0;
    s.sgl_persp = ini.geti("video.sgl_persp", 0) != 0;
    s.sgl_color24 = ini.geti("video.sgl_color24", 0) != 0;
    // (26 Dec 2026) at most 512: the pool is one raw view of 32-bit words, and D3D12 allows 2^27 elements a view
    s.hd_pool_mb = std::clamp(ini.geti("video.hd_pool_mb", 128), 1, 512);
    s.hd_mipmaps = ini.geti("video.hd_mipmaps", 1) != 0;
    s.frame_rate = norm_rate(ini.geti("video.frame_rate", 60));
    {   // hd_preload: empty = auto, 0 | 1
        std::string v = ini.get("video.hd_preload", "");
        s.hd_preload = v.empty() ? -1 : (atoi(v.c_str()) != 0 || v == "on" || v == "true" || v == "yes") ? 1 : 0;
    }
    s.sgl_limits = ini.geti("video.sgl_limits", 0) != 0;
    s.hd_pack = ini.get("video.hd_pack", "");
    s.text_font = std::clamp(ini.geti("text.font", 1), 0, fontpk::STYLES - 1);
    s.text_icons = std::clamp(ini.geti("text.icons", 1), 0, 1);
    s.spr_outl = std::clamp(ini.geti("video.sprite_outlines", 1), 0, 2);
    {   // film_upscale = off | bicubic | sharp (0 | 1 | 2 too). The old key film_scaler (off | on, written "off" by every save
        // before 11 Dec 2026, so not a choice) is not read: an install updated to this program has the films upscaled
        std::string v = ini.get("video.film_upscale", "bicubic");
        s.film_scaler = v == "off" || v == "0" ? 0 : v == "sharp" || v == "2" ? 2 : 1;
    }
    s.mode = index_of(MODE_NAMES, 3, ini.get("window.mode", "windowed"), MODE_WINDOWED);
    s.w = std::max(320, ini.geti("window.width", 1280));
    s.h = std::max(224, ini.geti("window.height", 960));
    s.pacing = ini.geti("run.pacing", 1) != 0;
    s.save = ini.geti("run.save_on_exit", 1) != 0;
    s.shots = ini.get("run.shots", "");
    // the sound (runtime/audio/sound.cpp): the device, its latency, the mixer's volumes
    sound_set_output(ini.geti("audio.enabled", 1) != 0, ini.geti("audio.latency_ms", 80));
    sound_set_fast_forward(ini.get("audio.fast_forward", "music") != "drop");   // music | drop
    const char *vol[7] = {"audio.vol_master", "audio.vol_music", "audio.vol_sfx", "audio.vol_voice", "audio.vol_films",
                          "audio.vol_menu", "audio.vol_battle"};
    for (int k = 0; k < 7; k++) { s.vol[k] = std::clamp(ini.geti(vol[k], 100), 0, 100); sound_set_volume(k, s.vol[k]); }
    // the command line over the file
    if (g_cl.scale) s.scale = std::clamp(g_cl.scale, 1, 8);
    if (g_cl.vsync >= 0) s.vsync = g_cl.vsync != 0;
    if (g_cl.pacing >= 0) s.pacing = g_cl.pacing != 0;
    if (!g_cl.mode.empty()) s.mode = index_of(MODE_NAMES, 3, g_cl.mode, s.mode);
    if (g_cl.w) { s.w = g_cl.w; s.h = g_cl.h; }
    if (!g_cl.driver.empty()) s.driver = g_cl.driver;
    if (!g_cl.shots.empty()) s.shots = g_cl.shots;
    if (g_cl.no_save) s.save = false;
    if (g_cl.scene_list >= 0) s.scene_list = g_cl.scene_list != 0;
    if (g_cl.sgl_limits >= 0) s.sgl_limits = g_cl.sgl_limits != 0;
    if (g_cl.sgl_enhanced >= 0) s.sgl_enhanced = g_cl.sgl_enhanced != 0;
    if (g_cl.sgl_persp >= 0) s.sgl_persp = g_cl.sgl_persp != 0;
    if (g_cl.sgl_color24 >= 0) s.sgl_color24 = g_cl.sgl_color24 != 0;
    if (g_cl.hd_pool_mb > 0) s.hd_pool_mb = std::clamp(g_cl.hd_pool_mb, 1, 512);
    if (!g_cl.hd_pack.empty()) s.hd_pack = g_cl.hd_pack;
    if (g_cl.text_font >= 0) s.text_font = std::clamp(g_cl.text_font, 0, fontpk::STYLES - 1);
    if (g_cl.text_icons >= 0) s.text_icons = std::clamp(g_cl.text_icons, 0, 1);
    if (g_cl.spr_outl >= 0) s.spr_outl = std::clamp(g_cl.spr_outl, 0, 2);
    if (g_cl.hd_preload >= 0) s.hd_preload = g_cl.hd_preload;
    if (g_cl.hd_mipmaps >= 0) s.hd_mipmaps = g_cl.hd_mipmaps;
    if (g_cl.frame_rate >= 0) s.frame_rate = norm_rate(g_cl.frame_rate);
    if (g_cl.film_scaler >= 0) s.film_scaler = std::clamp(g_cl.film_scaler, 0, 2);
    // 60 and 120 are drawn from the float polygons: choosing one turns them on (the Config page's Frame Rate row is one setting)
    if (s.frame_rate > 30 && g_cl.sgl_enhanced != 0) s.sgl_enhanced = true;
}

void save_settings(const std::string &path, SDL_Window *win)
{
    const Settings &s = g_set;
    std::map<std::string, std::string> v;
    v["video.scale"] = std::to_string(s.scale);
    v["video.scaling"] = SCALING_NAMES[s.scaling];
    v["video.filter"] = FILTER_NAMES[s.filter];
    v["video.crt"] = fmt("%.1f", s.crt);
    v["video.crt_level"] = fmt("%.1f", s.crt_level);
    v["video.mesh"] = s.mesh ? "transparency" : "dots";
    v["video.texture_filter"] = s.tex ? "1" : "0";
    v["video.film_upscale"] = s.film_scaler == 0 ? "off" : s.film_scaler == 1 ? "bicubic" : "sharp";
    v["video.vsync"] = s.vsync ? "1" : "0";
    v["video.driver"] = s.driver;
    v["text.font"] = std::to_string(s.text_font);
    v["text.icons"] = std::to_string(s.text_icons);
    v["video.sprite_outlines"] = std::to_string(s.spr_outl);
    {
        const char *vol[7] = {"audio.vol_master", "audio.vol_music", "audio.vol_sfx", "audio.vol_voice", "audio.vol_films",
                              "audio.vol_menu", "audio.vol_battle"};
        for (int k = 0; k < 7; k++) v[vol[k]] = std::to_string(s.vol[k]);
    }
    v["window.mode"] = MODE_NAMES[s.mode];
    if (s.mode == MODE_WINDOWED && win) {
        int w = 0, h = 0;
        SDL_GetWindowSize(win, &w, &h);
        if (w > 0 && h > 0) { v["window.width"] = std::to_string(w); v["window.height"] = std::to_string(h); }
    }
    ini_update(path, v);
}

// (27 Dec 2026, a player's second-monitor report) windowed: SDL puts a window that leaves fullscreen back at its last windowed
// place, on whichever monitor that was. A borderless or fullscreen window moved to another monitor (Win+Shift+arrow) therefore
// came back windowed on the first one: with a borderless or fullscreen start, always the primary monitor (the SF3PC test runs
// d12_bl, d12_fs, vk_bl, vk_fs of 27 Dec, both drivers). The window now stays on the monitor it was on: centred there when
// its windowed place is on another one
void apply_mode(SDL_Window *win, int mode)
{
    if (mode == MODE_WINDOWED) {
        const SDL_DisplayID on = SDL_GetDisplayForWindow(win);
        const bool was_full = (SDL_GetWindowFlags(win) & SDL_WINDOW_FULLSCREEN) != 0;
        SDL_SetWindowFullscreen(win, false);
        if (was_full && on) {
            SDL_SyncWindow(win);
            if (SDL_GetDisplayForWindow(win) != on)
                SDL_SetWindowPosition(win, (int)SDL_WINDOWPOS_CENTERED_DISPLAY(on), (int)SDL_WINDOWPOS_CENTERED_DISPLAY(on));
        }
    } else if (mode == MODE_BORDERLESS) {
        SDL_SetWindowFullscreenMode(win, nullptr);
        SDL_SetWindowFullscreen(win, true);
    } else {
        const SDL_DisplayMode *dm = SDL_GetDesktopDisplayMode(SDL_GetDisplayForWindow(win));
        SDL_SetWindowFullscreenMode(win, dm);
        SDL_SetWindowFullscreen(win, true);
    }
}

void apply_vsync(SDL_GPUDevice *dev, SDL_Window *win, bool vsync)
{
    SDL_GPUPresentMode pm = SDL_GPU_PRESENTMODE_VSYNC;
    if (!vsync) {
        if (SDL_WindowSupportsGPUPresentMode(dev, win, SDL_GPU_PRESENTMODE_IMMEDIATE)) pm = SDL_GPU_PRESENTMODE_IMMEDIATE;
        else if (SDL_WindowSupportsGPUPresentMode(dev, win, SDL_GPU_PRESENTMODE_MAILBOX)) pm = SDL_GPU_PRESENTMODE_MAILBOX;
    }
    SDL_SetGPUSwapchainParameters(dev, win, SDL_GPU_SWAPCHAINCOMPOSITION_SDR, pm);
}

const char *HOTKEYS =
    "sf3pc hotkeys: F2 / Shift+F2 internal resolution up / down, Ctrl+1..8 that resolution; F3 scaling; F4 filter,\n"
    "  Shift+F4 the films' upscaling (sharp, off, bicubic) while one plays;\n"
    "  F5 CRT on/off, F6 / F7 CRT weaker / stronger; F8 mesh as transparency; F9 texture filtering; F10 vsync;\n"
    "  F11 or Alt+Enter window / borderless / fullscreen; Esc (or the pad's Back) the options menu; F12 screenshot; Tab (held) fast\n"
    "  forward; Pause or Ctrl+P pause. The pad: input.ini (keyboard: arrows, Z X C = A B C, A S D = X Y Z, Q W = L R,\n"
    "  Return = Start)\n";

std::vector<u32> parse_frames(const char *s)
{
    std::vector<u32> v;
    for (const char *p = s; *p;) {
        char *e;
        u32 a = strtoul(p, &e, 10), b = a;
        if (*e == '-') b = strtoul(e + 1, &e, 10);
        for (u32 k = a; k <= b && v.size() < 100000; k++) v.push_back(k);
        p = *e ? e + 1 : e;
    }
    std::sort(v.begin(), v.end());
    return v;
}

// ---- the 3D from the scene list (runtime/video/scene: the exact back end) ----
struct ScenePath {
    scene::ExactList list;
    u64 drawn = 0, vdp1 = 0, none = 0, differ = 0;          // frames from the scene list; from VDP1's memory (why)
    u64 host = 0, host_long = 0, host_lim = 0;                           // of those, from the host array (and past 512 KB)
    // --scene-time 1 (test): the step's cost per frame, TSC ticks: exact_prepare (what runs) and, on a scratch copy of
    // the latched VRAM, exact_apply (the step before the host array existed)
    u64 t_n = 0, t_new = 0, t_old = 0;
    // --scene-check
    FILE *chk = nullptr;
    u64 c_host_fb = 0, c_host_pic = 0, c_host_cpu = 0;
    u64 c_frames = 0, c_none = 0, c_differ = 0, c_path_fb = 0, c_path_pic = 0, c_cpu_fb = 0, c_cpu_pic = 0;
} g_scene;

void class_hand_over(FrameOut *f, const std::vector<u8> &cls);      // (r23, below)

// the exact back end for the frame about to be drawn: the scene list's VDP1 list over the latched one when they agree
void scene_apply(FrameOut *f)
{
    if (!f->scene) { g_scene.vdp1++; g_scene.none++; return; }
    scene::ExactMatch m;
    // --scene-time: the old step on a scratch copy of the latched VRAM, before the real one on even frames and after it
    // on odd ones (the first of the two meets colder memory)
    auto time_old = [&]() {
        static std::vector<u8> scratch_vram;
        static scene::ExactList scratch_list;
        scene::ExactMatch m2;
        scratch_vram = f->snap.vdp1_vram;
        u64 t0 = SDL_GetPerformanceCounter();
        scene::exact_apply(*f->scene, scratch_vram.data(), scratch_list, &m2);
        g_scene.t_old += SDL_GetPerformanceCounter() - t0;
    };
    if (g_cl.scene_time && !(g_scene.t_n & 1)) time_old();
    u64 tn0 = SDL_GetPerformanceCounter();
    scene::ExactUse use = scene::exact_prepare(*f->scene, f->snap.vdp1_vram.data(), g_scene.list, &m, g_cl.scene_host != 0, g_set.sgl_limits);
    if (g_cl.scene_time) g_scene.t_new += SDL_GetPerformanceCounter() - tn0;
    if (g_cl.scene_time && (g_scene.t_n & 1)) time_old();
    if (g_cl.scene_time) g_scene.t_n++;
    if (use == scene::ExactUse::FROM_HOST) {
        f->snap.host_cmds = g_scene.list.bytes.data();      // the renderer's commands; textures and tables: the latch
        f->snap.host_slots = g_scene.list.slots;
        g_scene.drawn++;
        g_scene.host++;
        g_scene.host_long += m.too_long;
        g_scene.host_lim += !m.too_long && !m.equal && g_cl.scene_host == 0;   // (not equal to VDP1's, by sgl_limits)
        class_hand_over(f, g_scene.list.cls);
    }
    else if (use == scene::ExactUse::FROM_VRAM) { g_scene.drawn++; class_hand_over(f, g_scene.list.cls); }
    else {
        g_scene.vdp1++;
        if (g_scene.differ++ < 5)
            printf("sf3pc: scene list: frame %u's list differs from VDP1's at slot %d: drawn from VDP1's memory\n",
                   f->frame, m.first_diff);
    }
}

bool render_sync(GpuRenderer &g, const vdpref::VdpSnapshot &s, std::vector<u16> &fb, std::vector<u8> &pic,
                 const enh::List *el = nullptr)
{
    RenderOptions o;
    o.scale = 1;
    if (el) { o.fpolys = el->polys.data(); o.nfpolys = (u32)el->polys.size(); }
    FrameInfo fi;
    SDL_GPUCommandBuffer *cmd = SDL_AcquireGPUCommandBuffer(g.device());
    if (!cmd) return false;
    if (!g.render(cmd, s, o, &fi)) { SDL_CancelGPUCommandBuffer(cmd); return false; }
    SDL_GPUFence *fence = SDL_SubmitGPUCommandBufferAndAcquireFence(cmd);
    if (!fence) return false;
    SDL_WaitForGPUFences(g.device(), true, &fence, 1);
    SDL_ReleaseGPUFence(g.device(), fence);
    int w = 0, h = 0;
    return g.read_fb(fb, w, h) && w == 512 && h == 256 && g.read_output(pic);
}

long count_diff16(const std::vector<u16> &a, const std::vector<u16> &b)
{
    if (a.size() != b.size()) return -1;
    long d = 0;
    for (size_t i = 0; i < a.size(); i++) d += a[i] != b[i];
    return d;
}

long count_diff_rgb(const std::vector<u8> &a, const std::vector<u8> &b)
{
    if (a.size() != b.size()) return -1;
    long d = 0;
    for (size_t i = 0; i + 2 < a.size(); i += 3) d += a[i] != b[i] || a[i + 1] != b[i + 1] || a[i + 2] != b[i + 2];
    return d;
}

// --scene-check: one new frame (before it is drawn as set)
void scene_check(GpuRenderer &g, FrameOut *f)
{
    g_scene.c_frames++;
    if (!f->scene) { g_scene.c_none++; fprintf(g_scene.chk, "%u none\n", f->frame); return; }
    vdpref::VdpSnapshot b = f->snap;                    // the exact back end's input; f->snap stays the VDP1 path's
    scene::ExactMatch m;
    if (!scene::exact_apply(*f->scene, b.vdp1_vram.data(), g_scene.list, &m)) {
        g_scene.c_differ++;
        fprintf(g_scene.chk, "%u DIFFER slot %d of %u\n", f->frame, m.first_diff, m.slots);
        return;
    }
    std::vector<u16> fa, fb, cfb(512 * 256);
    std::vector<u8> pa, pb, cpic;
    bool ok = render_sync(g, f->snap, fa, pa) && render_sync(g, b, fb, pb);
    vdpref::Vdp1Ref r1;
    r1.draw_frame(b, cfb.data());
    vdpref::Vdp2Ref r2;
    r2.compose(b, cfb.data(), cpic);
    long d_path_fb = ok ? count_diff16(fa, fb) : -1, d_path_pic = ok ? count_diff_rgb(pa, pb) : -1;
    long d_cpu_fb = ok ? count_diff16(fb, cfb) : -1, d_cpu_pic = ok ? count_diff_rgb(pb, cpic) : -1;
    g_scene.c_path_fb += d_path_fb != 0;
    g_scene.c_path_pic += d_path_pic != 0;
    g_scene.c_cpu_fb += d_cpu_fb != 0;
    g_scene.c_cpu_pic += d_cpu_pic != 0;
    // the same list drawn from the host array (the latched VRAM untouched, the list not in it): GPU and CPU reference,
    // each against the same renderer's picture from the list in VRAM
    vdpref::VdpSnapshot h = f->snap;
    h.host_cmds = g_scene.list.bytes.data();
    h.host_slots = g_scene.list.slots;
    std::vector<u16> fh, hfb(512 * 256);
    std::vector<u8> ph, hpic;
    bool okh = render_sync(g, h, fh, ph);
    vdpref::Vdp1Ref h1;
    h1.draw_frame(h, hfb.data());
    vdpref::Vdp2Ref h2;
    h2.compose(h, hfb.data(), hpic);
    long d_h_fb = okh && ok ? count_diff16(fb, fh) : -1, d_h_pic = okh && ok ? count_diff_rgb(pb, ph) : -1;
    long d_h_cpu = count_diff16(cfb, hfb) + count_diff_rgb(cpic, hpic);
    g_scene.c_host_fb += d_h_fb != 0;
    g_scene.c_host_pic += d_h_pic != 0;
    g_scene.c_host_cpu += d_h_cpu != 0;
    fprintf(g_scene.chk, "%u serial %u entries %zu records %zu slots %u: VDP1 path vs scene list (GPU) fb %ld picture "
            "%ld; GPU vs CPU (scene list) fb %ld picture %ld (%dx%d); host array vs VRAM list: GPU fb %ld picture %ld, "
            "CPU fb+picture %ld\n", f->frame, f->scene->serial,
            f->scene->entries.size(), f->scene->recs.size(), m.slots, d_path_fb, d_path_pic, d_cpu_fb, d_cpu_pic,
            r2.width, r2.height, d_h_fb, d_h_pic, d_h_cpu);
}

// ---- the 3D from the float front end (runtime/video/enhanced; SG4b, docs/SGL_PATH.md section 9.8) ----
struct EnhPath {
    enh::List list;
    u64 drawn = 0, none = 0;                                // frames drawn from float polygons; without a scene list / front-end frame
    // --sgl-enhanced-check (test): at 1x, the exact list against the enhanced list, dot by dot (the VDP1 frame buffer, then the picture)
    FILE *chk = nullptr;
    u64 frames = 0, same_frames = 0, fb_dots = 0, pic_dots = 0, cls[6] = {};
    u64 polys = 0, paired = 0, unpaired = 0;
    u32 next_pic = 0;
    u64 pics = 0;
} g_enh;

// r23 (docs/SGL_PATH.md 9.17): where each command of the frame's list comes from, for the renderer's 2D / 3D split (filtering and
// the 1x texel rule apply by it). The scene list's own frames hand their list's classes over in scene_apply / enhanced_apply; with
// the scene list off the VDP1 path's list is the same list when the tap's rebuilt list equals it, slot for slot (gate E0), and then
// the rebuilt list's classes are the latched list's. A list the stream does not explain (a frame without a scene list, the first
// boot frame, a list that differs) has no classes: the renderer draws it as before the split.
scene::ExactList g_cls_list;
u64 g_cls_frames = 0, g_cls_none = 0;

void class_hand_over(FrameOut *f, const std::vector<u8> &cls)
{
    f->snap.cmd_cls = cls.data();
    f->snap.cmd_cls_slots = (u32)cls.size();
}

void class_apply(FrameOut *f)
{
    if (!f->scene) { g_cls_none++; return; }
    scene::exact_build(*f->scene, g_cls_list);
    if (!scene::exact_compare(g_cls_list, f->snap.vdp1_vram.data()).equal) { g_cls_none++; return; }
    class_hand_over(f, g_cls_list.cls);
    g_cls_frames++;
}

// TEST (--dump-frames DIR, with --shot-at): the first frame drawn at or after each --shot-at frame, as the renderer had it, written as
// DIR/fNNNNN.vdps (the snapshot format tools/vdpsnap.py describes: VDP1 and VDP2 memories, colour RAM, registers) and, when the frame has
// command classes, DIR/fNNNNN.cls (one byte per 32-byte slot of the list: 1 = 2D, 2 = SGL 3D). vdpgpu reads the .cls beside the .vdps.
// Frames drawn from the host list (past VDP1's room) are skipped: their list is not in the VRAM copy.
size_t g_dump_next = 0;
void dump_frame(FrameOut *f)
{
    if (g_dump_next >= g_cl.shot_at.size() || g_cl.shot_at[g_dump_next] > f->frame) return;
    while (g_dump_next < g_cl.shot_at.size() && g_cl.shot_at[g_dump_next] <= f->frame) g_dump_next++;
    if (f->snap.host_cmds) { printf("sf3pc: dump: frame %u is drawn from the host list: skipped\n", f->frame); return; }
    SDL_CreateDirectory(g_cl.dump_dir.c_str());
    char nm[64];
    snprintf(nm, sizeof nm, "/f%05u", f->frame);
    std::string base = g_cl.dump_dir + nm;
    const vdpref::VdpSnapshot &s = f->snap;
    std::vector<u8> out;
    auto le32 = [&](u32 v) { for (int i = 0; i < 4; i++) out.push_back((u8)(v >> (8 * i))); };
    auto block = [&](const char *tag, const u8 *d, size_t n) {
        out.insert(out.end(), tag, tag + 4); le32((u32)n); out.insert(out.end(), d, d + n);
        while (out.size() % 4) out.push_back(0);
    };
    std::string meta = fmt("tvmr=%d\nfbcr=%d\nptmr=%d\newdr=%d\newlr=%d\newrr=%d\nfb_draw=%d\n", s.v1.tvmr, s.v1.fbcr, s.v1.ptmr, s.v1.ewdr,
                           s.v1.ewlr, s.v1.ewrr, s.fb_draw);
    if (f->wide_pad || f->wide_bars) meta += fmt("wide_pad=%u\nwide_bars=%d\n", f->wide_pad, f->wide_bars ? 1 : 0);    // (W0 A)
    out.insert(out.end(), "SF3VDPS1", "SF3VDPS1" + 8);
    le32(5);
    block("V1RM", s.vdp1_vram.data(), s.vdp1_vram.size());
    block("V2RM", s.vdp2_vram.data(), s.vdp2_vram.size());
    block("V2CR", s.cram.data(), s.cram.size());
    block("V2RG", s.vdp2_regs.data(), s.vdp2_regs.size());
    block("META", (const u8 *)meta.data(), meta.size());
    if (FILE *fp = fopen((base + ".vdps").c_str(), "wb")) { fwrite(out.data(), 1, out.size(), fp); fclose(fp); }
    if (s.cmd_cls) {
        if (FILE *fp = fopen((base + ".cls").c_str(), "wb")) { fwrite(s.cmd_cls, 1, s.cmd_cls_slots, fp); fclose(fp); }
    }
    printf("sf3pc: dump: frame %u -> %s.vdps%s\n", f->frame, base.c_str(), s.cmd_cls ? " + .cls" : " (no classes)");
}

// ---- SG8: 60 / 120 frames a second by interpolation (docs/SGL_PATH.md 9.18, 9.19) ----
// The window keeps the last two scene lists (A older, B newer, B the one on the frame) and, at each refresh between B's arrival and the
// next list's, draws a picture one list behind: A with its objects and sprites moved t of the way towards B (enhanced/interp.h). To
// make every layer show the same game moment, that refresh is drawn with A's VDP1 memory and scene list and with the VDP2 state of the
// V-blank `span` before (the ring below keeps the VDP2 state of the last V-blanks): at t = 0 it is exactly the picture the game showed
// when A was new. Only the enhanced path takes it.
struct InterpPath {
    enh::Interpolator ip;
    std::shared_ptr<const scene::SceneFrame> A, B;
    std::shared_ptr<const enh::Frame> fr_a, fr_b;       // the float frames of A and B (A's pairs the records of its objects)
    u32 vb_a = 0, vb_b = 0;                 // the V-blank numbers at which A and B first came to the window
    u32 span = 0;                           // vb_b - vb_a: the V-blanks the pair stands for
    bool pair = false;                      // A and B form a pair that can be interpolated
    enh::Frame fr;                          // the interpolated frame's float polygons and marker list (this refresh)
    enh::List L;
    const scene::SceneFrame *scene = nullptr;   // the scene list at t (valid until the next build), null: this refresh draws B as it is
    bool active = false;
    float t = 0;
    FILE *log = nullptr;
    u32 max_span = 8;                       // a list that stood longer than this many V-blanks is not interpolated (a scene that draws seldom)
    // VDP1's memory and registers with each list (copied when the list arrives), VDP2's with each V-blank (a ring)
    struct Vdp1Keep { std::vector<u8> vram; vdpref::Vdp1Regs v1; int fb_draw = 0; } va, vb;
    struct Vdp2Slot { u32 frame = 0; bool ok = false; std::vector<u8> vram, cram, regs; };
    static constexpr int RING = 16;
    Vdp2Slot ring[RING];
    // this refresh's swap (interp_swap_in / interp_swap_out): which parts of the frame on screen stand in for others
    bool sw_vdp1 = false, sw_scene = false;
    Vdp2Slot *sw_slot = nullptr;
    // phase 4: the planes' places t of the way from A's V-blank to B's, written into the drawn slot for this draw and put back after it
    std::vector<enh::Vdp2Undo> v2undo;
    enh::Vdp2MixResult v2res;
    bool v2mixed = false;
    u64 v2_layers[5][4] = {};               // per layer NBG0-3, RBG0: refreshes off / still / moved / cut
    u64 zoom_pairs = 0, reused = 0, rebased = 0, entering = 0, replaced = 0, replaced_kept = 0, entering_left = 0, b_recs = 0, b_recs_usable = 0, from_b = 0, dropped = 0,
        entering_b_mem = 0, from_b_mem = 0;     // (13 Dec 2026) objects and polygons drawn from B's memory
    u32 last_slot = 0;
    bool freeze = false, moment_valid = false;      // this refresh repeats the last picture (the moment would go backwards)
    double moment = 0, last_moment = 0;
    u64 freezes = 0;
    bool last_valid = false;
    // totals
    u64 pairs = 0, pairs_used = 0, cuts = 0, gaps = 0, too_long = 0, refreshes = 0, interp_refreshes = 0, plain_refreshes = 0, hold_refreshes = 0;
    u64 objects = 0, matched = 0, statics = 0, interpolated = 0, jumped = 0, unmatched = 0, points = 0, polys = 0, polys_interp = 0, fallback = 0;
    u64 sprites = 0, sprites_matched = 0, sprites_moved = 0, sprites_far = 0, cam_known = 0, slots_missing = 0;
    u64 build_us = 0, build_n = 0;
    u32 n_cut_why[4] = {};
} g_ip;

bool interp_wanted() { return g_set.frame_rate > 30 && g_set.sgl_enhanced; }
// (13 Dec 2026) B's VDP1 memory for this refresh's draw (the copy kept as the list became B), when the refresh is an in-between one and
// the records it takes from B may read it (--interp-b-mem); null otherwise
const u8 *interp_b_vram() { return g_ip.active && g_ip.scene && g_cl.interp_b_mem && g_ip.vb.vram.size() == 0x80000 ? g_ip.vb.vram.data() : nullptr; }

// the enhanced frame for a scene frame: the marker list and its float polygons
bool enhanced_prepare(FrameOut *f, enh::List &L, std::shared_ptr<const enh::Frame> &fr)
{
    if (!f->scene) return false;
    if (g_ip.active && g_ip.scene) {           // SG8: this refresh's interpolated list
        L = std::move(g_ip.L);
        fr = std::make_shared<enh::Frame>(std::move(g_ip.fr));
        return true;
    }
    fr = enh::enhanced_take(f->scene->serial);
    if (!fr) return false;
    enh::build_list(*f->scene, *fr, L);
    return true;
}

// a frame newly taken (every V-blank the window sees): VDP2's state goes into the ring
void interp_note_vblank(FrameOut *f)
{
    InterpPath &P = g_ip;
    InterpPath::Vdp2Slot &s = P.ring[f->frame % InterpPath::RING];
    s.frame = f->frame; s.ok = true;
    s.vram = f->snap.vdp2_vram; s.cram = f->snap.cram; s.regs = f->snap.vdp2_regs;
}

// a scene list newly on the frame: it becomes B, the old B becomes A, and the pair is matched
void interp_new_frame(FrameOut *f)
{
    InterpPath &P = g_ip;
    if (!f->scene) { P.A.reset(); P.B.reset(); P.pair = false; P.ip = enh::Interpolator(); return; }
    if (P.B && P.B->serial == f->scene->serial) return;
    P.A = P.B; P.vb_a = P.vb_b; P.va = std::move(P.vb); P.fr_a = std::move(P.fr_b);
    P.B = f->scene; P.vb_b = f->frame;
    P.vb.vram = f->snap.vdp1_vram; P.vb.v1 = f->snap.v1; P.vb.fb_draw = f->snap.fb_draw;
    P.fr_b = enh::enhanced_take(f->scene->serial);
    P.pair = false; P.span = 0;
    if (!P.A) return;
    P.span = P.vb_b - P.vb_a;
    P.pairs++;
    if (P.B->serial != P.A->serial + 1) P.gaps++;       // lists closed between the two that VDP1 never drew
    P.ip.params.jump = g_cl.interp_jump;
    P.ip.params.sprite_jump = g_cl.interp_sprite_jump;
    P.ip.params.camera = g_cl.interp_camera;
    P.ip.params.at_a = g_cl.interp_at_a;
    P.ip.params.pair_old = g_cl.interp_pair_old;
    P.ip.params.zoom = g_cl.interp_zoom;
    P.ip.params.zoom_limit = g_cl.interp_zoom_limit;
    P.ip.params.enter = g_cl.interp_enter;
    P.ip.params.b_mem = g_cl.interp_b_mem;
    P.ip.params.game_camera = g_cl.interp_game_camera;
    P.ip.params.sprite_regroup = g_cl.interp_sprite_regroup;
    P.ip.params.sprite_depth = g_cl.interp_sprite_depth;
    P.ip.params.sprite_window = g_cl.interp_sprite_window;
    P.ip.params.pose_skew = g_cl.interp_pose_skew;
    P.ip.params.model_cut = g_cl.interp_model_cut;
    const bool vram_ok = !P.va.vram.empty() && P.va.vram.size() == P.vb.vram.size();
    const enh::InterpPair &pr = P.ip.set_pair(P.A, P.B, P.fr_a, P.fr_b, vram_ok ? P.va.vram.data() : nullptr, vram_ok ? P.vb.vram.data() : nullptr,
                                              vram_ok ? P.vb.vram.size() : 0);
    P.zoom_pairs += pr.zoom; P.entering += pr.entering; P.b_recs += pr.b_recs; P.b_recs_usable += pr.b_recs_usable;
    P.replaced += pr.replaced; P.reused += pr.reused; P.rebased += pr.rebased; P.replaced_kept += pr.replaced_kept; P.entering_left += pr.entering_left; P.entering_b_mem += pr.entering_b_mem;
    P.objects += pr.objects; P.matched += pr.matched; P.statics += pr.statics; P.interpolated += pr.interpolated; P.jumped += pr.jumped; P.unmatched += pr.unmatched;
    P.points += pr.points; P.polys += pr.polys_total; P.polys_interp += pr.polys_interp; P.fallback += pr.fallback;
    P.sprites += pr.sprites; P.sprites_matched += pr.sprites_matched; P.sprites_moved += pr.sprites_moved; P.sprites_far += pr.sprites_far;
    P.cam_known += pr.cam_known;
    if (pr.cut) P.cuts++;
    else if (P.span > P.max_span) P.too_long++;
    P.pair = P.span >= 1 && P.span <= P.max_span;          // (a cut pair is drawn as A, one list behind, like the others)
    if (P.pair && !pr.cut) P.pairs_used++;
    if (P.log)
        fprintf(P.log, "P frame=%u serial=%u..%u vblanks=%u..%u span=%u objects=%u matched=%u interp=%u jumped=%u unmatched=%u points=%u fallback=%u "
                        "polys=%u/%u cut=%d%s%s maxmove=%.1f maxdeg=%.1f statics=%u cam=%d camgame=%d caminl=%u camuniq=%u cammove=%.1f camdeg=%.2f sprites=%u spr_matched=%u spr_moved=%u spr_far=%u spr_held=%u "
                        "focal=%d..%d fkinds=%u zoom=%d reused=%u rebased=%u variants=%u enter=%u replaced=%u rkept=%u enter_left=%u brecs=%u/%u gmoved=%u bfail=%u,%u,%u enter_bmem=%u spr_regroup=%u spr_mirror=%u spr_depth=%u spr_near=%u spr_uheld=%u win_slid=%u win_held=%u,%u skewed=%u models_held=%u,%u\n",
                f->frame, pr.serial_a, pr.serial_b, P.vb_a, P.vb_b, P.span, pr.objects, pr.matched, pr.interpolated, pr.jumped, pr.unmatched,
                pr.points, pr.fallback, pr.polys_interp, pr.polys_total, pr.cut ? 1 : 0, pr.cut ? " why=" : "", pr.why, pr.max_move, pr.max_degrees,
                pr.statics, pr.cam_known ? 1 : 0, pr.cam_game ? 1 : 0, pr.cam_inliers, pr.cam_unique, pr.cam_move, pr.cam_degrees, pr.sprites, pr.sprites_matched, pr.sprites_moved, pr.sprites_far, pr.sprites_text_held,
                pr.focal_a, pr.focal_b, pr.focal_kinds, pr.zoom ? 1 : 0, pr.reused, pr.rebased, pr.variants, pr.entering, pr.replaced, pr.replaced_kept, pr.entering_left, pr.b_recs_usable, pr.b_recs, pr.b_gouraud_moved,
                pr.b_fail_tex, pr.b_fail_lut, pr.b_fail_gouraud, pr.entering_b_mem, pr.sprites_regrouped, pr.sprites_mirrored,
                pr.sprites_depth_refused, pr.sprites_unit_near, pr.sprites_unit_held, pr.sprite_windows_slid, pr.sprite_windows_held,
                pr.sprites_window_held, pr.poses_skewed, pr.models_held, pr.parts_held);
}

// the VDP2 ring's slot for the V-blank `want`: the newest one not after it (else the oldest after it); null when the ring is empty
InterpPath::Vdp2Slot *interp_slot(u32 want)
{
    InterpPath &P = g_ip;
    InterpPath::Vdp2Slot *le = nullptr, *gt = nullptr;
    for (auto &s : P.ring) {
        if (!s.ok) continue;
        if (s.frame <= want) { if (!le || s.frame > le->frame) le = &s; }
        else if (!gt || s.frame < gt->frame) gt = &s;
    }
    if (le && le->frame == want) return le;
    P.slots_missing++;
    return le ? le : gt;
}

// the refresh `sub` of `per` shown for the frame on screen: the scene list at its t, or none (B as it is). Sets the swap that interp_swap_in does
void interp_plan(FrameOut *cur, int sub, int per)
{
    InterpPath &P = g_ip;
    P.active = false; P.scene = nullptr; P.t = 0; P.freeze = false;
    P.sw_vdp1 = P.sw_scene = false; P.sw_slot = nullptr;
    P.v2mixed = false; P.v2res = enh::Vdp2MixResult(); P.v2undo.clear();
    P.refreshes++;
    // the game moment this refresh shows (in V-blanks): an interpolated picture A's moment plus t of the pair's span; a list held past its pair B's moment;
    // a plain picture its own V-blank
    const bool plain = !interp_wanted() || !P.pair || !cur->scene || P.B != cur->scene || (u64)P.span * (u64)per <= 1;
    double t = plain ? 0.0 : ((double)(cur->frame - P.vb_b) + (double)sub / per) / (double)P.span;
    double moment = plain ? (double)cur->frame : t >= 1.0 ? (double)P.vb_b : (double)P.vb_a + std::max(0.0, t) * (double)P.span;
    // the shown moment never goes backwards: where the delay would start (a plain run of lists, then a pair that stands for 2 V-blanks) the
    // last picture stays on screen until the pair's moment has caught up
    if (g_cl.interp_monotonic && P.moment_valid && moment < P.last_moment - 1e-6) {
        P.freeze = true; P.freezes++;
        P.moment = moment;
        return;
    }
    P.last_moment = moment; P.moment_valid = true; P.moment = moment;
    if (plain) { P.plain_refreshes++; P.last_slot = cur->frame; P.last_valid = true; return; }
    // VDP2: the state of the V-blank whose picture this one shows (the game's moment of A at t = 0): `span` before; never backwards
    // (also after a plain refresh, which showed the V-blank itself: the layer waits the moments out instead of jumping back)
    u32 want = cur->frame - P.span;
    if (P.last_valid && want < P.last_slot) want = P.last_slot;
    if (g_cl.interp_delay) {
        P.sw_slot = interp_slot(want);
        if (P.sw_slot) { P.last_slot = P.sw_slot->frame; P.last_valid = true; }
    }
    if (t >= 1.0) {                         // the list stands longer than the pair's span: B as it is (with the VDP2 state of its own moment)
        P.hold_refreshes++;
        return;
    }
    t = std::max(0.0, t);
    P.sw_vdp1 = P.sw_scene = true;
    auto t0 = std::chrono::steady_clock::now();
    P.scene = &P.ip.build((float)t, sgltap_enh_reader(), P.fr, P.L);
    P.build_us += (u64)std::chrono::duration_cast<std::chrono::microseconds>(std::chrono::steady_clock::now() - t0).count();
    P.build_n++;
    // (13 Dec 2026, review: the owner's one-refresh flicker in towns and on the world map) the in-between list leaves out the polygons A
    // didn't draw that A's VDP1 memory can't serve, and the objects coming into view whose records it can't (interp.cpp); drawn, the
    // backdrop showed through them for this refresh while the camera turned. Such a refresh keeps the last picture instead (the
    // monotonic rule's freeze, above): the scene list is built first for that, the VDP2 mix after it. Only a refresh between A and B
    // (t > 0): the one at t = 0 always draws A, so a run of such pairs plays at the game's own rate instead of standing still
    if (g_cl.interp_hold && t > 1e-6 && (P.ip.dropped() || P.ip.pair().entering_left)) {
        P.sw_vdp1 = P.sw_scene = false; P.sw_slot = nullptr; P.scene = nullptr;
        P.freeze = true; P.freezes++;
        return;
    }
    // phase 4: the scroll planes t of the way from their places at A's V-blank to B's (written into the drawn V-blank's state for this draw;
    // a plane whose move is larger than its limit keeps that V-blank's own place). The A-position check keeps every place as the V-blank's own.
    // A cut pair (the 3D drawn as A) leaves the planes at the V-blank's own places too, as before.
    if (g_cl.interp_vdp2 && P.sw_slot && !P.ip.pair().cut) {
        auto exact = [&](u32 v) -> InterpPath::Vdp2Slot * { InterpPath::Vdp2Slot &s = P.ring[v % InterpPath::RING]; return s.ok && s.frame == v ? &s : nullptr; };
        InterpPath::Vdp2Slot *sa = exact(P.vb_a), *sb = exact(P.vb_b);
        if (sa && sb && sa->regs.size() >= 0x120 && sb->regs.size() >= 0x120 && P.sw_slot->regs.size() >= 0x120
            && sa->vram.size() >= 0x80000 && sb->vram.size() >= 0x80000 && P.sw_slot->vram.size() >= 0x80000) {
            enh::Vdp2MixParams mp;
            if (g_cl.interp_vdp2_limit > 0) mp.nbg_limit = mp.rbg_limit = g_cl.interp_vdp2_limit;
            mp.own = g_cl.interp_at_a != 0;
            P.v2undo.clear();
            P.v2res = enh::vdp2_mix(sa->regs.data(), sa->vram.data(), sb->regs.data(), sb->vram.data(), t,
                                    P.sw_slot->regs.data(), P.sw_slot->vram.data(), P.v2undo, mp);
            P.v2mixed = true;
            for (int k = 0; k < 5; k++) P.v2_layers[k][P.v2res.layer[k] & 3]++;
        }
    }
    P.active = true; P.t = (float)t;
    P.interp_refreshes++;
}

// the frame on screen takes A's VDP1 memory and scene list and the ring's VDP2 state for one draw (interp_swap_out puts them back)
void interp_swap_in(FrameOut *cur)
{
    InterpPath &P = g_ip;
    if (P.sw_vdp1) {
        std::swap(cur->snap.vdp1_vram, P.va.vram); std::swap(cur->snap.v1, P.va.v1); std::swap(cur->snap.fb_draw, P.va.fb_draw);
    }
    if (P.sw_scene) std::swap(cur->scene, P.A);
    if (P.sw_slot) {
        std::swap(cur->snap.vdp2_vram, P.sw_slot->vram); std::swap(cur->snap.cram, P.sw_slot->cram); std::swap(cur->snap.vdp2_regs, P.sw_slot->regs);
    }
}
void interp_swap_out(FrameOut *cur)
{
    InterpPath &P = g_ip;
    if (P.sw_slot) {
        std::swap(cur->snap.vdp2_vram, P.sw_slot->vram); std::swap(cur->snap.cram, P.sw_slot->cram); std::swap(cur->snap.vdp2_regs, P.sw_slot->regs);
        // phase 4: the slot's own scroll places back (last written first)
        for (size_t k = P.v2undo.size(); k-- > 0;) {
            const enh::Vdp2Undo &u = P.v2undo[k];
            std::vector<u8> &m = (u.at & 0x80000000u) ? P.sw_slot->vram : P.sw_slot->regs;
            u32 at = u.at & 0x7FFFFFFFu;
            for (u8 i = 0; i < u.n && at + i < m.size(); i++) m[at + i] = u.bytes[i];
        }
        P.v2undo.clear();
    }
    if (P.sw_scene) std::swap(cur->scene, P.A);
    if (P.sw_vdp1) {
        std::swap(cur->snap.vdp1_vram, P.va.vram); std::swap(cur->snap.v1, P.va.v1); std::swap(cur->snap.fb_draw, P.va.fb_draw);
    }
    P.sw_vdp1 = P.sw_scene = false; P.sw_slot = nullptr;
}

void interp_report()
{
    InterpPath &P = g_ip;
    if (!interp_wanted()) return;
    auto pc = [](u64 a, u64 b) { return b ? 100.0 * (double)a / (double)b : 0.0; };
    char b[1536];
    snprintf(b, sizeof b,
             "sf3pc: interpolation (%d fps): %llu list pairs (%llu gaps), %llu interpolated, %llu cuts, %llu too long; refreshes %llu: %llu interpolated, %llu held at B, %llu as the game's list; "
             "objects %llu: matched %llu (%.1f%%; by the camera alone %llu), moved %llu, jumped %llu, unmatched %llu; points %llu; fallback matrices %llu; polygons moved %.1f%%; camera found in %llu pairs; "
             "sprites %llu: matched %llu (%.1f%%), moved %llu, far %llu; VDP2 slots missing %llu; build %.0f us each\n",
             g_set.frame_rate, (unsigned long long)P.pairs, (unsigned long long)P.gaps, (unsigned long long)P.pairs_used, (unsigned long long)P.cuts,
             (unsigned long long)P.too_long, (unsigned long long)P.refreshes, (unsigned long long)P.interp_refreshes, (unsigned long long)P.hold_refreshes,
             (unsigned long long)P.plain_refreshes,
             (unsigned long long)P.objects, (unsigned long long)P.matched, pc(P.matched, P.objects), (unsigned long long)P.statics, (unsigned long long)P.interpolated,
             (unsigned long long)P.jumped, (unsigned long long)P.unmatched, (unsigned long long)P.points, (unsigned long long)P.fallback,
             pc(P.polys_interp, P.polys), (unsigned long long)P.cam_known, (unsigned long long)P.sprites, (unsigned long long)P.sprites_matched,
             pc(P.sprites_matched, P.sprites), (unsigned long long)P.sprites_moved, (unsigned long long)P.sprites_far, (unsigned long long)P.slots_missing,
             P.build_n ? (double)P.build_us / (double)P.build_n : 0.0);
    printf("%s", b);
    if (P.log) fprintf(P.log, "T %s", b + 7);
    // phase 4: zooms, entering objects, VDP2's planes
    static const char *LN[5] = {"NBG0", "NBG1", "NBG2", "NBG3", "RBG0"};
    std::string v2;
    for (int k = 0; k < 5; k++)
        if (P.v2_layers[k][1] + P.v2_layers[k][2] + P.v2_layers[k][3])
            v2 += fmt(" %s still %llu moved %llu cut %llu;", LN[k], (unsigned long long)P.v2_layers[k][1], (unsigned long long)P.v2_layers[k][2], (unsigned long long)P.v2_layers[k][3]);
    snprintf(b, sizeof b, "sf3pc: interpolation, phase 4: zoom pairs %llu; map objects whose object data holds another block %llu, the same block re-based %llu; entering objects %llu (left out %llu); B's versions replacing A's %llu (A's kept %llu); records of B looked at %llu, "
                          "served by A's memory %llu); polygons drawn with B's records %llu (from B's memory %llu; objects %llu), left out %llu; VDP2 planes:%s\n",
             (unsigned long long)P.zoom_pairs, (unsigned long long)P.reused, (unsigned long long)P.rebased, (unsigned long long)P.entering, (unsigned long long)P.entering_left, (unsigned long long)P.replaced, (unsigned long long)P.replaced_kept,
             (unsigned long long)P.b_recs, (unsigned long long)P.b_recs_usable,
             (unsigned long long)P.from_b, (unsigned long long)P.from_b_mem, (unsigned long long)P.entering_b_mem, (unsigned long long)P.dropped,
             v2.empty() ? " none moved" : v2.c_str());
    printf("%s", b);
    if (P.log) { fprintf(P.log, "T %s", b + 7); fclose(P.log); P.log = nullptr; }
}

// TEST (P25/P26, 15 Dec 2026): --interp-test FILE in a headless run (--headless): the in-between pictures' path without a window. The
// settings come from --config (read only; none: the defaults) and the command line, as a window run's would (frame_rate over 30 needed).
// Each V-blank's frame is taken as the window takes it with --window-sync 1 (the game waits for it; no pacing), its list matched with
// the last (interp_new_frame) and each refresh of it planned at its t (interp_plan; the in-between list built, nothing drawn). FILE gets
// the camera candidates of each pair and the pick (interp.cpp's C and K lines) and each call of 1ST's look-at (sgltap.cpp's L lines: the
// camera the game set); --interp-log FILE the P and R lines of a window run. Same frames, lists and plans as a window run with
// --window-sync 1 and an unlocked display (vsync 0): no window is made, nothing is shown.
// TEST (R7, the owner's 60 fps reports: a white surface, a house flickering into view, a grass tile not drawn): the in-between picture's
// 3D coverage against A's and B's. The screen (352 x 224 dots about the window centre) in cells of 4 x 4 dots; a cell is covered by a
// frame when the centre of the cell lies in one of its drawn polygons. A V line (interp.log) for an in-between refresh with HOLES (cells
// both A and B cover that the in-between does not: something left out) or FRESH cells (the in-between covers them, neither A nor B: something
// drawn that the game's pictures do not show), at least 4 of either; and BIG polygons (over 16,000 square dots, more than twice the
// same polygon's area in A). Per kind, the bounding box in dots and the entries behind it: seq, submitter, role (0 the camera's, 1 moves by
// itself, 2 its points move, 4 hidden, E entering from B), cells.
namespace {
struct Cover {
    static constexpr int W = 88, H = 56, X0 = -176, Y0 = -112, C = 4;
    std::vector<s32> who;                   // per cell: the last covering polygon's entry seq + 1 (0: none)
    void clear() { who.assign(W * H, 0); }
    void add(const enh::Frame &fr)
    {
        for (const enh::Item &it : fr.items) {
            if (it.poly < 0 || (size_t)it.poly >= fr.polys.size()) continue;
            const enh::Poly &p = fr.polys[(size_t)it.poly];
            float x0 = 1e9f, x1 = -1e9f, y0 = 1e9f, y1 = -1e9f;
            for (int k = 0; k < 4; k++) { x0 = std::min(x0, p.v[k].x); x1 = std::max(x1, p.v[k].x); y0 = std::min(y0, p.v[k].y); y1 = std::max(y1, p.v[k].y); }
            int cx0 = std::max(0, (int)std::floor((x0 - X0) / C)), cx1 = std::min(W - 1, (int)std::floor((x1 - X0) / C));
            int cy0 = std::max(0, (int)std::floor((y0 - Y0) / C)), cy1 = std::min(H - 1, (int)std::floor((y1 - Y0) / C));
            for (int cy = cy0; cy <= cy1; cy++)
                for (int cx = cx0; cx <= cx1; cx++) {
                    const float px = X0 + cx * C + C * 0.5f, py = Y0 + cy * C + C * 0.5f;
                    auto in_tri = [&](const enh::Vert &a, const enh::Vert &b, const enh::Vert &c) {
                        float d1 = (b.x - a.x) * (py - a.y) - (b.y - a.y) * (px - a.x);
                        float d2 = (c.x - b.x) * (py - b.y) - (c.y - b.y) * (px - b.x);
                        float d3 = (a.x - c.x) * (py - c.y) - (a.y - c.y) * (px - c.x);
                        bool neg = d1 < 0 || d2 < 0 || d3 < 0, pos = d1 > 0 || d2 > 0 || d3 > 0;
                        return !(neg && pos);
                    };
                    if (in_tri(p.v[0], p.v[1], p.v[2]) || in_tri(p.v[0], p.v[2], p.v[3])) who[(size_t)(cy * W + cx)] = (s32)p.entry + 1;
                }
        }
    }
};
Cover g_cov_a, g_cov_b, g_cov_i;
float poly_area(const enh::Poly &p)
{
    float s = 0;
    for (int k = 0; k < 4; k++) { const enh::Vert &a = p.v[k], &b = p.v[(k + 1) & 3]; s += a.x * b.y - b.x * a.y; }
    return std::fabs(s) * 0.5f;
}
}  // namespace
void interp_cover_check(const FrameOut *f, int sub)
{
    InterpPath &P = g_ip;
    if (!P.log || !P.active || !P.scene || !P.fr_a || !P.fr_b || !P.A) return;
    g_cov_a.clear(); g_cov_b.clear(); g_cov_i.clear();
    g_cov_a.add(*P.fr_a); g_cov_b.add(*P.fr_b); g_cov_i.add(P.fr);
    std::map<u32, size_t> a_index, b_index;         // the entry seq -> its index (the interpolator's roles are by A's index)
    for (size_t i = 0; i < P.A->entries.size(); i++) a_index[P.A->entries[i].seq] = i;
    if (P.B) for (size_t i = 0; i < P.B->entries.size(); i++) b_index[P.B->entries[i].seq] = i;
    // side 0: a polygon of A or of the in-between (an entering one: 0x40000000 + B's index); side 1: of B
    auto submitter_of = [&](u32 seq, int side) -> u32 {
        if (side == 0 && seq >= 0x40000000u) { u32 j = seq - 0x40000000u; return P.B && j < P.B->entries.size() ? P.B->entries[j].submitter : 0; }
        const std::map<u32, size_t> &ix = side ? b_index : a_index;
        const scene::SceneFrame *F = side ? P.B.get() : P.A.get();
        auto it = ix.find(seq);
        return F && it != ix.end() ? F->entries[it->second].submitter : 0;
    };
    auto who_str = [&](std::map<u32, int> &m, bool b_side) {
        std::vector<std::pair<int, u32>> v;
        for (auto &kv : m) v.push_back({kv.second, kv.first});
        std::sort(v.rbegin(), v.rend());
        std::string s;
        for (size_t k = 0; k < v.size() && k < 4; k++) {
            const u32 seq = v[k].second;
            const bool ent = !b_side && seq >= 0x40000000u;
            char r[8];
            if (b_side) snprintf(r, sizeof r, "B");
            else if (ent) snprintf(r, sizeof r, "E");
            else { auto it = a_index.find(seq); snprintf(r, sizeof r, "%u", it != a_index.end() ? (unsigned)P.ip.role_of(it->second) : 9u); }
            s += fmt(" %u:%08X:%s:%d", seq, submitter_of(seq, b_side ? 1 : 0), r, v[k].first);
        }
        return s;
    };
    int holes = 0, fresh = 0, hb[4] = {999, 999, -999, -999}, fb[4] = {999, 999, -999, -999};
    std::map<u32, int> hole_a, hole_b, fresh_i;
    for (int cy = 0; cy < Cover::H; cy++)
        for (int cx = 0; cx < Cover::W; cx++) {
            const size_t c = (size_t)(cy * Cover::W + cx);
            const s32 a = g_cov_a.who[c], b = g_cov_b.who[c], i = g_cov_i.who[c];
            const int x = Cover::X0 + cx * Cover::C, y = Cover::Y0 + cy * Cover::C;
            if (a && b && !i) {
                holes++; hole_a[(u32)(a - 1)]++; hole_b[(u32)(b - 1)]++;
                hb[0] = std::min(hb[0], x); hb[1] = std::min(hb[1], y); hb[2] = std::max(hb[2], x + Cover::C); hb[3] = std::max(hb[3], y + Cover::C);
            }
            if (i && !a && !b) {
                fresh++; fresh_i[(u32)(i - 1)]++;
                fb[0] = std::min(fb[0], x); fb[1] = std::min(fb[1], y); fb[2] = std::max(fb[2], x + Cover::C); fb[3] = std::max(fb[3], y + Cover::C);
            }
        }
    // big polygons: the in-between's against the same polygon of A (entry seq, polygon number)
    std::map<u64, float> area_a;
    for (const enh::Item &it : P.fr_a->items)
        if (it.poly >= 0) { const enh::Poly &p = P.fr_a->polys[(size_t)it.poly]; area_a[(u64)p.entry << 32 | p.index] = poly_area(p); }
    std::string big;
    int nbig = 0;
    for (const enh::Item &it : P.fr.items) {
        if (it.poly < 0) continue;
        const enh::Poly &p = P.fr.polys[(size_t)it.poly];
        const float ar = poly_area(p);
        if (ar < 16000.f) continue;
        auto ia = area_a.find((u64)p.entry << 32 | p.index);
        const float aa = ia != area_a.end() ? ia->second : 0.f;
        if (aa > 0 && ar <= 2 * aa) continue;
        if (++nbig <= 3) {
            bool near = false;
            for (int k = 0; k < 4; k++) near |= (p.v[k].flags & enh::V_NEAR) != 0;
            const bool ent = p.entry >= 0x40000000u;
            big += fmt(" %u:%08X:%u:area=%.0f,a=%.0f%s%s%s", p.entry, submitter_of(p.entry, 0), p.index, ar, aa, ent ? ",E" : "", near ? ",near" : "", p.textured ? "" : ",flat");
        }
    }
    if (holes < 4 && fresh < 4 && !nbig) return;
    fprintf(P.log, "V frame=%u sub=%d t=%.3f serial=%u..%u holes=%d", f->frame, sub, P.t, P.A->serial, f->scene ? f->scene->serial : 0, holes);
    if (holes >= 4) fprintf(P.log, " hbox=%d,%d,%d,%d hA=%s hB=%s", hb[0], hb[1], hb[2], hb[3], who_str(hole_a, false).c_str(), who_str(hole_b, true).c_str());
    fprintf(P.log, " fresh=%d", fresh);
    if (fresh >= 4) fprintf(P.log, " fbox=%d,%d,%d,%d fI=%s", fb[0], fb[1], fb[2], fb[3], who_str(fresh_i, false).c_str());
    fprintf(P.log, " big=%d%s\n", nbig, big.c_str());
}

// TEST (R7; --interp-test with --dump-frames DIR --shot-at N,...): each refresh of the frames listed, as the window would draw it, written
// as DIR/fNNNNN_sK.vdps (K the refresh, t in the file's META): an in-between refresh with A's VDP1 memory whose command table holds the
// in-between list, each float polygon (a marker) turned back into its VDP1 command with the corners rounded down (vdpview draws it at
// 1x precision), and the VDP2 state the refresh shows; any other refresh as the frame on screen. A list longer than A's command area
// overwrites what follows it in the copy (the file says so: cmd_bytes)
// (17 Dec 2026, R9: RG2's Saturn check) a float polygon may keep a corner far off screen (SGL's fit pulls only the record's corner into
// +-512, the float keeps its place: the E2 gate's reason), and a VDP1 word keeps 13 bits, so written as it is such a corner wraps (31170
// reads as -1598) and the piece lies across the picture, which the window never draws (vdp1_setup.cpp fquad draws the floats unwrapped).
// R7's "path piece over the spell circle" was this. Such a polygon wholly outside the system clip (after the local coordinates) gets the
// skip bit, as the window shows nothing of it; one that reaches the clip is written as before and counted (META wrap13_skipped and
// wrap13_kept: a kept one makes the picture unlike the window's there)
void interp_dump(const FrameOut *f, int sub)
{
    if (g_cl.dump_dir.empty() || g_cl.shot_at.empty()) return;
    if (!std::binary_search(g_cl.shot_at.begin(), g_cl.shot_at.end(), f->frame)) return;
    InterpPath &P = g_ip;
    const vdpref::VdpSnapshot &s = f->snap;
    std::vector<u8> v1 = s.vdp1_vram;
    u32 cmd_bytes = 0;
    u32 bm_cmds = 0, bm_moved = 0, bm_skipped = 0;
    u32 wrap_skipped = 0, wrap_kept = 0;
    if (P.active && P.scene && v1.size() >= 0x80000) {
        const enh::List &L = P.L;
        cmd_bytes = (u32)std::min<size_t>(L.bytes.size(), v1.size());
        memcpy(v1.data(), L.bytes.data(), cmd_bytes);
        // the records the window draws from B's VDP1 memory (Interpolator::b_mem, enhanced_apply's second copy): their texture, colour
        // table and Gouraud table copied from B's memory into gaps of the snapshot's memory that no command reads (nor the command
        // table), and the command pointed there (one memory for vdpview)
        const u8 *bv = interp_b_vram();
        const std::vector<char> &bm = P.ip.b_mem();
        auto be = [](const u8 *c, int o) { return (u32)(c[o] << 8 | c[o + 1]); };
        auto put = [](u8 *c, int o, u32 v) { c[o] = (u8)(v >> 8); c[o + 1] = (u8)v; };
        auto tex_bytes = [&](const u8 *c) {
            const u32 pmod = be(c, 4), size = be(c, 0x0A), mode = (pmod >> 3) & 7;
            const u32 w = ((size >> 8) & 0x3F) * 8u, h = size & 0xFFu;
            return mode <= 1 ? w * h / 2 : mode <= 4 ? w * h : w * h * 2;
        };
        std::vector<std::pair<u32, u32>> gaps;               // [start, end) no command reads
        if (bv && !bm.empty()) {
            std::vector<std::pair<u32, u32>> used{{0, (cmd_bytes + 31u) & ~31u}};
            for (u32 at = 0; at + 32 <= cmd_bytes; at += 32) {
                const u8 *c = v1.data() + at;
                const u32 ctrl = be(c, 0);
                if (ctrl & 0x8000) continue;
                const u32 cmd = (ctrl & 15) == 12 ? (be(c, 0x0C) & 15) : (ctrl & 15), pmod = be(c, 4);
                if (cmd <= 2) { used.emplace_back(be(c, 8) * 8u, be(c, 8) * 8u + tex_bytes(c)); if (((pmod >> 3) & 7) == 1) used.emplace_back(be(c, 6) * 8u, be(c, 6) * 8u + 32); }
                if (cmd <= 7 && (pmod & 4)) used.emplace_back(be(c, 0x1C) * 8u, be(c, 0x1C) * 8u + 8);
            }
            std::sort(used.begin(), used.end());
            u32 end = 0;
            for (const auto &u : used) {
                const u32 g0 = (end + 31u) & ~31u;
                if (u.first > g0 && u.first - g0 >= 32) gaps.emplace_back(g0, u.first);
                end = std::max(end, u.second);
            }
            const u32 g0 = (end + 31u) & ~31u;
            if (g0 < (u32)v1.size()) gaps.emplace_back(g0, (u32)v1.size());
        }
        auto take = [&](u32 n) -> s64 {                      // first fit, 32-byte aligned
            n = (n + 31u) & ~31u;
            for (auto &g : gaps) if (g.second - g.first >= n) { const u32 a = g.first; g.first += n; return a; }
            return -1;
        };
        double loc_x = 0, loc_y = 0, clip_x = 1023, clip_y = 511;     // (the list's local coordinates and system clip so far, in list order)
        // (R9) the polygon P lies wholly outside the clip rectangle: its box is apart, or one of its edges' lines has the rectangle's four
        // corners strictly on one side and P's other two corners on the other side or on the line (P is inside the hull of its corners)
        auto outside = [&](const double *px, const double *py) {
            const double rx[4] = {0, clip_x + 1, clip_x + 1, 0}, ry[4] = {0, 0, clip_y + 1, clip_y + 1};
            double x0 = px[0], x1 = px[0], y0 = py[0], y1 = py[0];
            for (int i = 1; i < 4; i++) { x0 = std::min(x0, px[i]); x1 = std::max(x1, px[i]); y0 = std::min(y0, py[i]); y1 = std::max(y1, py[i]); }
            if (x1 < 0 || y1 < 0 || x0 > clip_x + 1 || y0 > clip_y + 1) return true;
            for (int i = 0; i < 4; i++) {
                const int j = (i + 1) & 3;
                const double ex = px[j] - px[i], ey = py[j] - py[i];
                if (ex == 0 && ey == 0) continue;
                auto side = [&](double x, double y) { return ex * (y - py[i]) - ey * (x - px[i]); };
                const double a = side(px[(i + 2) & 3], py[(i + 2) & 3]), b = side(px[(i + 3) & 3], py[(i + 3) & 3]);
                for (double sg : {1.0, -1.0}) {
                    if (sg * a < 0 || sg * b < 0) continue;
                    bool apart = true;
                    for (int r = 0; r < 4 && apart; r++) apart = sg * side(rx[r], ry[r]) < 0;
                    if (apart) return true;
                }
            }
            return false;
        };
        for (u32 at = 0; at + 32 <= cmd_bytes; at += 32) {
            u8 *c = v1.data() + at;
            const u16 ctrl = (u16)(c[0] << 8 | c[1]);
            if (ctrl & 0x8000) continue;
            if ((ctrl & 15) == 10) { loc_x = (s16)be(c, 0x0C); loc_y = (s16)be(c, 0x0E); }                 // local coordinates
            if ((ctrl & 15) == 9) { clip_x = be(c, 0x14) & 0x3FF; clip_y = be(c, 0x16) & 0x1FF; }         // system clip
            if ((ctrl & 15) != 12) continue;
            const u16 orig = (u16)(c[0x0C] << 8 | c[0x0D]), k = (u16)(c[0x1E] << 8 | c[0x1F]);
            if (k >= L.polys.size()) continue;
            const enh::FPoly &fp = L.polys[k];
            c[0] = (u8)(orig >> 8); c[1] = (u8)orig;
            bool fits = true;
            double px[4], py[4];
            for (int i = 0; i < 4; i++) {
                const int fx = (int)std::floor(fp.x[i]), fy = (int)std::floor(fp.y[i]);
                if (fx < -4096 || fx > 4095 || fy < -4096 || fy > 4095) fits = false;
                px[i] = fp.x[i] + loc_x; py[i] = fp.y[i] + loc_y;
                const s16 x = (s16)std::clamp(fx, -32768, 32767), y = (s16)std::clamp(fy, -32768, 32767);
                c[0x0C + 4 * i] = (u8)((u16)x >> 8); c[0x0D + 4 * i] = (u8)x;
                c[0x0E + 4 * i] = (u8)((u16)y >> 8); c[0x0F + 4 * i] = (u8)y;
            }
            if (!fits) {
                if (outside(px, py)) { c[0] |= 0x40; wrap_skipped++; continue; }      // (JP bit 2: VDP1 skips the command)
                wrap_kept++;
            }
            const s32 r = k < L.src_rec.size() ? L.src_rec[k] : -1;
            if (!bv || r < 0 || (size_t)r >= bm.size() || !bm[(size_t)r]) continue;
            bm_cmds++;
            const u32 cmd = orig & 15, pmod = be(c, 4);
            struct Part { int field; u32 bytes, unit; };
            Part parts[3]; int n = 0;
            if (cmd <= 2) { parts[n++] = {8, tex_bytes(c), 8}; if (((pmod >> 3) & 7) == 1) parts[n++] = {6, 32, 8}; }
            if (pmod & 4) parts[n++] = {0x1C, 8, 8};
            bool all = true;
            for (int p = 0; p < n; p++) {
                const u32 src = be(c, parts[p].field) * 8u;
                const s64 dst = take(parts[p].bytes);
                if (dst < 0 || src + parts[p].bytes > 0x80000) { all = false; continue; }
                memcpy(v1.data() + dst, bv + src, parts[p].bytes);
                put(c, parts[p].field, (u32)dst / 8u);
            }
            if (all) bm_moved++; else bm_skipped++;
        }
    }
    SDL_CreateDirectory(g_cl.dump_dir.c_str());
    std::string base = g_cl.dump_dir + fmt("/f%05u_s%d", f->frame, sub);
    std::vector<u8> out;
    auto le32 = [&](u32 v) { for (int i = 0; i < 4; i++) out.push_back((u8)(v >> (8 * i))); };
    auto block = [&](const char *tag, const u8 *d, size_t n) {
        out.insert(out.end(), tag, tag + 4); le32((u32)n); out.insert(out.end(), d, d + n);
        while (out.size() % 4) out.push_back(0);
    };
    std::string meta = fmt("tvmr=%d\nfbcr=%d\nptmr=%d\newdr=%d\newlr=%d\newrr=%d\nfb_draw=%d\ninterp_t=%.4f\nactive=%d\nserial_a=%u\ncmd_bytes=%u\n"
                           "bmem_cmds=%u\nbmem_moved=%u\nbmem_skipped=%u\nwrap13_skipped=%u\nwrap13_kept=%u\n",
                           s.v1.tvmr, s.v1.fbcr, s.v1.ptmr, s.v1.ewdr, s.v1.ewlr, s.v1.ewrr, s.fb_draw, P.t, P.active ? 1 : 0,
                           P.A ? P.A->serial : 0, cmd_bytes, bm_cmds, bm_moved, bm_skipped, wrap_skipped, wrap_kept);
    if (f->wide_pad || f->wide_bars) meta += fmt("wide_pad=%u\nwide_bars=%d\n", f->wide_pad, f->wide_bars ? 1 : 0);    // (W0 A)
    static const char MAGIC[] = "SF3VDPS1";
    out.insert(out.end(), MAGIC, MAGIC + 8);
    le32(5);
    block("V1RM", v1.data(), v1.size());
    block("V2RM", s.vdp2_vram.data(), s.vdp2_vram.size());
    block("V2CR", s.cram.data(), s.cram.size());
    block("V2RG", s.vdp2_regs.data(), s.vdp2_regs.size());
    block("META", (const u8 *)meta.data(), meta.size());
    if (FILE *fp = fopen((base + ".vdps").c_str(), "wb")) { fwrite(out.data(), 1, out.size(), fp); fclose(fp); }
}

bool interp_test_on() { return !g_cl.interp_test.empty(); }
int interp_test_run(void *(*start_game)(void))
{
    load_settings(g_cl.config);
    if (!interp_wanted()) { fprintf(stderr, "sf3pc: --interp-test needs frame_rate over 30 (--frame-rate 60) and sgl_enhanced\n"); return 1; }
    FILE *cand = fopen(g_cl.interp_test.c_str(), "w");
    if (!cand) { fprintf(stderr, "sf3pc: --interp-test: cannot write %s\n", g_cl.interp_test.c_str()); return 1; }
    if (!g_cl.interp_log.empty()) {
        g_ip.log = fopen(g_cl.interp_log.c_str(), "w");
        if (!g_ip.log) { fprintf(stderr, "sf3pc: --interp-log: cannot write %s\n", g_cl.interp_log.c_str()); return 1; }
    }
    sglnat_set_ini(g_set.sgl_native ? 1 : 0);
    sglbuf_set_ini(g_set.sgl_limits ? 1 : 0);
    g_set.scene_list = true;
    enh::interp_cand_log(cand);
    sgltap_look_log(cand);
    enh::enhanced_set(true);
    sgltap_enable();
    latch_install();
    g_ctl.pacing = false;
    g_ctl.window_sync = true;
    g_fe_finish = on_finish;
    const int per = g_set.frame_rate / 60;
    printf("sf3pc: interp test (%d fps, %d refresh%s a V-blank, no window): candidates and look-at calls to %s\n", g_set.frame_rate, per,
           per > 1 ? "es" : "", g_cl.interp_test.c_str());
    void *game = start_game();
    if (!game) { fprintf(stderr, "sf3pc: no game thread\n"); return 1; }
    for (;;) {
        FrameOut *f = g_handover.take(20);
        if (!f) {
            if (g_finish_why || plat_thread_done(game)) break;
            continue;
        }
        interp_note_vblank(f);
        interp_new_frame(f);
        for (int sub = 0; sub < per; sub++) {
            interp_plan(f, sub, per);
            interp_cover_check(f, sub);
            const bool frozen = g_ip.freeze, act = g_ip.active;
            const float t = g_ip.t;
            interp_swap_in(f);
            interp_dump(f, sub);
            interp_swap_out(f);
            if (act) { g_ip.from_b += g_ip.ip.from_b(); g_ip.dropped += g_ip.ip.dropped(); g_ip.from_b_mem += g_ip.ip.from_b_mem(); }
            if (g_ip.log) {
                char v2[8] = "-";
                if (g_ip.v2mixed) { for (int k = 0; k < 5; k++) v2[k] = "-smc"[g_ip.v2res.layer[k] & 3]; v2[5] = 0; }
                fprintf(g_ip.log, "R frame=%u sub=%d/%d t=%.4f active=%d serial=%u drop=%u fromb=%u m=%.4f fz=%d v2=%s v2mv=%.1f\n", f->frame, sub, per, t, act ? 1 : 0,
                        f->scene ? f->scene->serial : 0, act ? g_ip.ip.dropped() : 0u, act ? g_ip.ip.from_b() : 0u, g_ip.moment, frozen ? 1 : 0, v2,
                        g_ip.v2mixed ? std::max({g_ip.v2res.move[0], g_ip.v2res.move[1], g_ip.v2res.move[2], g_ip.v2res.move[3], g_ip.v2res.move[4]}) : 0.0f);
            }
            g_ip.active = false; g_ip.scene = nullptr;
        }
    }
    interp_report();
    printf("sf3pc: interp test ended%s%s\n", g_finish_why ? ": " : "", g_finish_why ? (const char *)g_finish_why : "");
    enh::interp_cand_log(nullptr);
    fclose(cand);
    if (g_ip.log) fclose(g_ip.log);
    fflush(stdout);
    fflush(stderr);
    _exit(0);
}

// ---- FT2: the smooth text fonts (app/fontpack.h) ----
// the install's pack: FOLDER/derived/fontpack beside the disc folder in use (as wcdata.cpp finds derived/weapon_colours.bin)
std::string font_pack_dir()
{
    if (!g_cl.font_pack.empty()) return g_cl.font_pack;
    if (g_folder_dir.empty()) return "";
    namespace fs = std::filesystem;
    fs::path p = fs::path(g_folder_dir).lexically_normal();
    if (p.filename().empty()) p = p.parent_path();
    return (p.parent_path() / "derived" / "fontpack").string();
}

// ---- (13 Dec 2026) the Synchronology's switch emblem, large (SF3Sync decomp/include/sync_emblem.h; the owner's EM10 B) ----
// While the game's overlay shows an emblem (FrameOut::emblem: its picture + 1), the window draws the install's large picture of it
// over the frame, in the overlay's place (the Escape menu's, which goes first): banks/emblem_4x.bin beside the folder in use
// (tools/installer/banks.py EMBLEM_PC_FILE; SF3Sync tools/decomp/emblem_build.py pc_file: "EM4X", then big-endian u16 version 1,
// count, width, height, then each picture's RGB rows; 1280 x 896: the film's still frames averaged and enlarged 4x with Lanczos).
// U = width / 320 dots a 1x dot: the Saturn's 320 x 224 picture is rows 8-231 of NBG0's bitmap, so the large one starts 8 x U rows
// down, the rest of the frame black; NBG0's colour offset (the overlay's fades: CLOFEN bit 0, CLOFSL bit 0 picks B, 9-bit signed
// values) is added to every dot and clamped as VDP2 adds it, the image made again when the offset changes. Without the file (an
// install made before it, or a damaged one) the Saturn's picture shows as the game draws it.
namespace {
struct EmblemPics {
    bool tried = false;
    int n = 0, w = 0, h = 0, up = 0;
    std::vector<uint8_t> rgb;               // n pictures of w x h RGB
};
EmblemPics g_emb;
std::vector<uint32_t> g_emb_img;            // the overlay's image (0xAABBGGRR, opaque)
uint64_t g_emb_key = 0;                     // what the overlay holds of the emblem (0: not the emblem: the menu's, or nothing)

bool emblem_load()
{
    if (g_emb.tried) return g_emb.n > 0;
    g_emb.tried = true;
    if (g_folder_dir.empty()) return false;
    namespace fs = std::filesystem;
    fs::path p = fs::path(g_folder_dir).lexically_normal();
    if (p.filename().empty()) p = p.parent_path();
    const std::string path = (p.parent_path() / "banks" / "emblem_4x.bin").string();
    FILE *f = fopen(path.c_str(), "rb");
    if (!f) return false;
    uint8_t h[12];
    bool ok = fread(h, 1, 12, f) == 12 && !memcmp(h, "EM4X", 4) && (h[4] << 8 | h[5]) == 1;
    const int n = h[6] << 8 | h[7], w = h[8] << 8 | h[9], hh = h[10] << 8 | h[11];
    ok = ok && n > 0 && w >= 320 && w % 320 == 0 && hh == 224 * (w / 320);
    if (ok) {
        g_emb.rgb.resize((size_t)n * w * hh * 3);
        ok = fread(g_emb.rgb.data(), 1, g_emb.rgb.size(), f) == g_emb.rgb.size();
    }
    fclose(f);
    if (!ok) {
        g_emb.rgb.clear();
        printf("sf3pc: %s: not the switch emblem's pictures this program reads: the game's own emblem shows\n", path.c_str());
        return false;
    }
    g_emb.n = n; g_emb.w = w; g_emb.h = hh; g_emb.up = w / 320;
    return true;
}
}

// the large emblem into the renderer's overlay for the frame CUR (its picture, NBG0's colour offset, the frame's size BW x BH);
// uploaded only when one of those changed. false: none (no file, or not a picture it has): the overlay is not drawn
static bool emblem_overlay(GpuRenderer &g, const FrameOut *cur, int bw, int bh)
{
    if (!cur->emblem || !emblem_load() || cur->emblem > g_emb.n) return false;
    const std::vector<u8> &r = cur->snap.vdp2_regs;
    auto reg = [&](int o) { return (int)(r[o] << 8 | r[o + 1]); };
    int off[3] = {0, 0, 0};
    if (r.size() >= 0x120 && (reg(0x110) & 1)) {
        const int base = (reg(0x112) & 1) ? 0x11A : 0x114;
        for (int c = 0; c < 3; c++) { const int v = reg(base + 2 * c) & 0x1FF; off[c] = v >= 256 ? v - 512 : v; }
    }
    const uint64_t key = 1ull | (uint64_t)cur->emblem << 1 | (uint64_t)(off[0] & 0x1FF) << 9 | (uint64_t)(off[1] & 0x1FF) << 18
                       | (uint64_t)(off[2] & 0x1FF) << 27 | (uint64_t)(bw & 0x3FFF) << 36 | (uint64_t)(bh & 0x3FFF) << 50;
    if (key == g_emb_key) return true;
    uint8_t lut[3][256];
    for (int c = 0; c < 3; c++)
        for (int v = 0; v < 256; v++) lut[c][v] = (uint8_t)std::min(255, std::max(0, v + off[c]));
    const int u = g_emb.up, W = bw * u, H = bh * u, y0 = 8 * u;
    const uint32_t black = 0xFF000000u | lut[0][0] | (uint32_t)lut[1][0] << 8 | (uint32_t)lut[2][0] << 16;
    g_emb_img.assign((size_t)W * H, black);
    const uint8_t *src = g_emb.rgb.data() + (size_t)(cur->emblem - 1) * g_emb.w * g_emb.h * 3;
    const int cw = std::min(W, g_emb.w);
    for (int y = 0; y < g_emb.h && y0 + y < H; y++) {
        const uint8_t *s = src + (size_t)y * g_emb.w * 3;
        uint32_t *d = g_emb_img.data() + (size_t)(y0 + y) * W;
        for (int x = 0; x < cw; x++, s += 3)
            d[x] = 0xFF000000u | lut[0][s[0]] | (uint32_t)lut[1][s[1]] << 8 | (uint32_t)lut[2][s[2]] << 16;
    }
    if (!g.set_overlay(g_emb_img.data(), (uint32_t)W, (uint32_t)H)) { g_emb_key = 0; return false; }
    g_emb_key = key;
    return true;
}

// the text font as STYLE (0 the original; fontpk::load's 1-5): the pack loaded (or dropped); with a pack the window's texture service
// is on (its 24-bit plane carries the glyphs' colours and coverage). false: the original font (the reason printed)
bool font_apply(int style);

// ---- SG4c: the window's HD texture service and the new switches' options per frame ----
struct HdPath {
    hd::TexService svc;
    bool on = false;                        // a pack is loaded (the window's own texture service)
    bool flush = false;                     // the text font changed: the letters already fetched are the old font's
    std::vector<u32> poly_hd;               // per float polygon: the host id of its pack image (0: none)
    u64 frames = 0, polys = 0, textured = 0, with_pack = 0;
    // SG4d: the exact path's textured commands (sprites, distorted sprites), keyed as the renderer's records are made
    const u8 *vram = nullptr, *cram = nullptr;
    scene::TexCfg cfg;
    u64 cmds = 0, cmds_tex = 0, cmds_pack = 0;
    FILE *trace = nullptr;
    u32 frame_no = 0;
    HdStats last;
    std::unordered_map<u64, std::pair<u64, u32>> kc;    // per texture key: the polygons drawn with it, its size (w << 16 | h)
    // hdstream: how the pack's images come: decoded by worker threads (async) or on the render thread when first drawn (sync: the
    // deterministic mode of the tests, and the old behaviour)
    bool async = false;
    int threads = 0;
    u64 begin_us = 0, bind_us = 0, fpoly_bind_us = 0, frame_us = 0, fetch_calls = 0;
} g_hd;

u64 hd_now_us()
{
    return (u64)std::chrono::duration_cast<std::chrono::microseconds>(std::chrono::steady_clock::now().time_since_epoch()).count();
}

int hd_fetch_cb(void *, uint32_t id, HdTexture &out)
{
    bool pending = false;
    g_hd.fetch_calls++;
    if (fontpk::on() && fontpk::image(g_hd.svc.ids().key_of(id), out)) return 1;     // FT2: a smooth glyph (made here, at once)
    if (iconpk::on() && iconpk::image(g_hd.svc.ids().key_of(id), out)) return 1;     // a smooth menu icon (made at its bind)
    const hd::HdImage *im = g_hd.svc.hd_poll(g_hd.svc.ids().key_of(id), pending);
    if (pending) return -1;
    if (!im || im->rgba.empty()) return 0;
    out.w = im->w; out.h = im->h; out.scale = im->scale; out.levels = im->levels; out.rgba = im->rgba.data();
    return 1;
}

// SG4d: a textured exact-path command's host id when the pack has its image (the renderer calls this while it makes the frame's records)
uint32_t hd_cmd_cb(void *, const uint8_t *cmd)
{
    HdPath &H = g_hd;
    scene::TexHandle h;
    H.cmds++;
    u64 tb = hd_now_us();
    bool bound = H.svc.bind(cmd, H.vram, H.cram, H.cfg, h);
    H.bind_us += hd_now_us() - tb;
    if (!bound || !h.host_id) return 0;
    H.cmds_tex++;
    if (H.trace) {      // test hook: SF3PC_HD_TRACE=FILE lists each keyed exact-path command: frame, key, size, command type, x, y
        short x = (short)(cmd[0x0C] << 8 | cmd[0x0D]), y = (short)(cmd[0x0E] << 8 | cmd[0x0F]);
        fprintf(H.trace, "%u %016llX %ux%u type %d at %d,%d rec %u", H.frame_no, (unsigned long long)h.key, h.w, h.h, (cmd[1] & 15), (x << 3) >> 3, (y << 3) >> 3, vdpgpu::g_dbg_rec);
        for (int k = 0; k < 32; k++) fprintf(H.trace, "%s%02X", k == 0 ? " cmd " : (k & 1) ? "" : " ", cmd[k]);   // hdxdots: the command itself
        fprintf(H.trace, "\n");
    }
    auto &e = H.kc[h.key];
    e.first++; e.second = (u32)h.w << 16 | h.h;
    if (fontpk::on() && fontpk::bind(cmd, H.vram, H.cram, H.cfg, h.key)) { H.cmds_pack++; return h.host_id | (fontpk::style() >= 3 ? HDC_OWNSHAPE : 0u); }    // FT2: X003's glyph (the Japanese English letters: their own shape)
    if (iconpk::on() && iconpk::bind(cmd, H.vram, H.cram, H.cfg, h.key)) { H.cmds_pack++; return h.host_id; }    // a menu icon the game noted
    if (!H.svc.pack().has(h.key))
        return sproutl::on() && sproutl::is(cmd, H.vram, h.key) ? HDC_OUTLINE | (g_set.spr_outl == 1 ? HDC_OUTLINE_L : 0u) : 0u;    // a character sprite
    H.cmds_pack++;
    return h.host_id;
}

bool font_apply(int style)
{
    if (style == fontpk::style()) return style == 0 || fontpk::on();
    fontpk::unload();
    g_hd.flush = true;
    if (style == 0) { printf("sf3pc: text font: the original\n"); return true; }
    std::string dir = font_pack_dir(), err;
    if (dir.empty() || !fontpk::load(dir, style, err)) {
        printf("sf3pc: text font: %s: the original font is drawn\n", dir.empty() ? "no install folder" : err.c_str());
        return false;
    }
    g_hd.on = true;
    printf("sf3pc: text font: %s (%zu glyph textures, %s)\n", fontpk::style_name(style), fontpk::stats().cells, dir.c_str());
    return true;
}

// a drawn frame's texture keys: the VRAM it was latched with (the diff makes the keys exact), its colour RAM and the sprite layer's mode
void hd_begin(FrameOut *f)
{
    HdPath &H = g_hd;
    H.vram = f->snap.vdp1_vram.data(); H.cram = f->snap.cram.data();
    H.cfg = scene::TexCfg::from_regs(f->snap.reg(0xE0), f->snap.reg(0xE6), f->snap.reg(0x0E));
    u64 tb = hd_now_us();
    H.svc.begin_frame(f->frame, H.vram);
    H.begin_us += hd_now_us() - tb;
    H.frames++;
    H.frame_no = f->frame;
    if (!H.trace && getenv("SF3PC_HD_TRACE")) H.trace = fopen(getenv("SF3PC_HD_TRACE"), "w");
}

// the texture key of each float polygon's record partner, looked up in the pack: poly_hd[i] = its host id when the pack has the image
void hd_bind(FrameOut *f, const enh::List &L)
{
    HdPath &H = g_hd;
    H.poly_hd.assign(L.polys.size(), 0);
    if (!H.on || !f->scene) return;
    u64 tb = hd_now_us();
    struct Done { u64 &acc, t; ~Done() { acc += hd_now_us() - t; } } tm_done{H.fpoly_bind_us, tb};
    const u8 *vram = H.vram, *cram = H.cram;
    scene::TexCfg cfg = H.cfg;
    // SG8: an interpolated refresh's list names the records of its own scene list (A's, and those of B it draws: phase 4)
    const scene::SceneFrame &S = (g_ip.active && g_ip.scene) ? *g_ip.scene : *f->scene;
    const u8 *bv = interp_b_vram();
    const std::vector<char> &bm = g_ip.ip.b_mem();
    for (size_t i = 0; i < L.polys.size() && i < L.src_rec.size(); i++) {
        s32 r = L.src_rec[i];
        if (r < 0 || (size_t)r >= S.recs.size()) continue;
        scene::TexHandle h;
        H.polys++;
        const u8 *v = bv && (size_t)r < bm.size() && bm[(size_t)r] ? bv : vram;     // (13 Dec 2026: a record read from B's memory, b_mem)
        if (!H.svc.bind(S.recs[r].w, v, cram, cfg, h) || !h.host_id) continue;
        H.textured++;
        auto &e = H.kc[h.key];
        e.first++; e.second = (u32)h.w << 16 | h.h;
        if (!H.svc.pack().has(h.key)) continue;
        H.with_pack++;
        H.poly_hd[i] = h.host_id;
    }
}

// the options the SG4c switches add for the enhanced frame (L: its marker list)
void enhanced_extras(FrameOut *f, const enh::List &L, RenderOptions &o, bool persp, bool color24, bool hd)
{
    o.persp = persp;
    o.color24 = color24;
    if (hd && g_hd.on) {
        hd_begin(f);
        hd_bind(f, L);
        o.fpoly_hd = g_hd.poly_hd.data();
        o.hd_fetch = hd_fetch_cb;
        o.hd_cmd = hd_cmd_cb;               // SG4d: and the sprites of the exact list
    }
}

// SG4d: a frame drawn from the exact list (the VDP1 list or the scene list's): HD images for its sprites and distorted sprites. With
// a pack loaded the 24-bit plane is on (the renderer's rule); the switch sgl_color24 only adds the Gouraud rounding.
void hd_exact(FrameOut *f, RenderOptions &o)
{
    if (!g_hd.on) return;
    hd_begin(f);
    o.hd_fetch = hd_fetch_cb;
    o.hd_cmd = hd_cmd_cb;
}

void enhanced_apply(FrameOut *f, RenderOptions &o)
{
    std::shared_ptr<const enh::Frame> fr;
    if (!enhanced_prepare(f, g_enh.list, fr)) { g_enh.none++; return; }
    f->snap.host_cmds = g_enh.list.bytes.data();            // the renderer's commands; textures and tables: the latch
    f->snap.host_slots = g_enh.list.slots;
    class_hand_over(f, g_enh.list.cls);
    o.fpolys = g_enh.list.polys.data();
    o.nfpolys = (u32)g_enh.list.polys.size();
    // (13 Dec 2026, the owner's one-refresh flicker) an in-between refresh: the records the builder took from B that A's VDP1 memory does
    // not serve (Interpolator::b_mem) read their textures, colour tables and Gouraud tables from B's own memory, the renderer's second copy
    // (data only: the marker's words are the list's). The copy goes up on every in-between refresh, so the buffer keeps its size
    if (const u8 *bv = interp_b_vram()) {
        o.vram_copies.assign(1, bv);
        const std::vector<char> &bm = g_ip.ip.b_mem();
        const enh::List &L = g_enh.list;
        if (!bm.empty())
            for (u32 k = 0; k + 1 < L.slots; k++) {
                const u8 *c = &L.bytes[(size_t)k * 32];
                if ((vdpref::be16(c) & 15) != 12) continue;
                u32 idx = vdpref::be16(c + 0x1E);
                if (idx >= L.src_rec.size()) continue;
                s32 r = L.src_rec[idx];
                if (r >= 0 && (size_t)r < bm.size() && bm[(size_t)r]) o.cmd_copy[k * 32] = std::make_pair(1, true);
            }
    }
    enhanced_extras(f, g_enh.list, o, g_set.sgl_persp, g_set.sgl_color24, true);
    g_enh.drawn++;
}

// a marker's polygon in frame buffer dots, for the pixel report's classes
struct ClsPoly {
    double x[4], y[4], lox, hix, loy, hiy;
    bool tex, gour, fit;
};

void cls_polys(const enh::List &L, const enh::Frame &fr, std::vector<ClsPoly> &out)
{
    out.clear();
    int lx = 0, ly = 0;
    auto coord = [](const u8 *c, int off) { int v = (int16_t)vdpref::be16(c + off); return (v << 19) >> 19; };
    for (u32 k = 0; k + 1 < L.slots; k++) {
        const u8 *c = &L.bytes[(size_t)k * 32];
        int cmd = vdpref::be16(c) & 15;
        if (cmd == 10) { lx = coord(c, 0x0C); ly = coord(c, 0x0E); continue; }
        if (cmd != 12) continue;
        u32 idx = vdpref::be16(c + 0x1E);
        if (idx >= L.polys.size()) continue;
        const enh::FPoly &p = L.polys[idx];
        ClsPoly q;
        q.lox = q.loy = 1e30; q.hix = q.hiy = -1e30;
        for (int i = 0; i < 4; i++) {
            q.x[i] = (double)p.x[i] + lx; q.y[i] = (double)p.y[i] + ly;
            q.lox = std::min(q.lox, q.x[i]); q.hix = std::max(q.hix, q.x[i]);
            q.loy = std::min(q.loy, q.y[i]); q.hiy = std::max(q.hiy, q.y[i]);
        }
        q.tex = (vdpref::be16(c + 0x0C) & 15) != 4;
        q.gour = (vdpref::be16(c + 4) & 7) >= 4;
        q.fit = false;
        if (idx < L.src_poly.size() && L.src_poly[idx] < fr.polys.size())
            for (int i = 0; i < 4; i++) q.fit |= (fr.polys[L.src_poly[idx]].v[i].flags & enh::V_FIT) != 0;
        out.push_back(q);
    }
}

double seg_dist(double px, double py, double ax, double ay, double bx, double by)
{
    double dx = bx - ax, dy = by - ay, l2 = dx * dx + dy * dy;
    double t = l2 > 0 ? std::clamp(((px - ax) * dx + (py - ay) * dy) / l2, 0.0, 1.0) : 0.0;
    double ex = ax + t * dx - px, ey = ay + t * dy - py;
    return std::sqrt(ex * ex + ey * ey);
}

bool in_quad(const ClsPoly &q, double px, double py)
{
    // inside A-B-C or A-C-D, either winding
    auto tri = [&](int a, int b, int c) {
        auto cr = [&](int i, int j) { return (q.x[j] - q.x[i]) * (py - q.y[i]) - (q.y[j] - q.y[i]) * (px - q.x[i]); };
        double d0 = cr(a, b), d1 = cr(b, c), d2 = cr(c, a);
        return (d0 >= 0 && d1 >= 0 && d2 >= 0) || (d0 <= 0 && d1 <= 0 && d2 <= 0);
    };
    return tri(0, 1, 2) || tri(0, 2, 3);
}

// class of a differing dot: 0 near a polygon SGL's fit moved, 1 along a polygon edge (within a dot), 2 inside a textured polygon,
// 3 inside a Gouraud-shaded one, 4 other (flat polygon interior, 2D records, a dot no polygon touches)
int classify(const std::vector<ClsPoly> &P, int x, int y)
{
    bool fit = false, edge = false, tex = false, gour = false;
    for (const ClsPoly &q : P) {
        if (x < q.lox - 1.5 || x > q.hix + 1.5 || y < q.loy - 1.5 || y > q.hiy + 1.5) continue;
        bool near_e = false;
        for (int i = 0; i < 4 && !near_e; i++) near_e = seg_dist(x, y, q.x[i], q.y[i], q.x[(i + 1) & 3], q.y[(i + 1) & 3]) <= 1.0;
        bool in = near_e || in_quad(q, x, y);
        if (!in) continue;
        if (q.fit) fit = true;
        if (near_e) edge = true;
        else { tex |= q.tex; gour |= q.gour; }
    }
    return fit ? 0 : edge ? 1 : tex ? 2 : gour ? 3 : 4;
}

// one picture of the frame at scale S (the output texture's RGB)
bool render_pic(GpuRenderer &g, const vdpref::VdpSnapshot &s, int S, const enh::List *el, std::vector<u8> &rgb, int &w, int &h)
{
    RenderOptions o;
    o.scale = S;
    if (el) { o.fpolys = el->polys.data(); o.nfpolys = (u32)el->polys.size(); }
    FrameInfo fi;
    SDL_GPUCommandBuffer *cmd = SDL_AcquireGPUCommandBuffer(g.device());
    if (!cmd) return false;
    if (!g.render(cmd, s, o, &fi)) { SDL_CancelGPUCommandBuffer(cmd); return false; }
    SDL_GPUFence *fence = SDL_SubmitGPUCommandBufferAndAcquireFence(cmd);
    if (!fence) return false;
    SDL_WaitForGPUFences(g.device(), true, &fence, 1);
    SDL_ReleaseGPUFence(g.device(), fence);
    w = g.out_w; h = g.out_h;
    return g.read_output(rgb);
}

// --sgl-enhanced-check: one new frame, before it is drawn as set
void enhanced_check(GpuRenderer &g, FrameOut *f)
{
    std::shared_ptr<const enh::Frame> fr;
    enh::List L;
    if (!enhanced_prepare(f, L, fr)) return;
    scene::ExactList ex;
    scene::exact_build(*f->scene, ex);
    vdpref::VdpSnapshot a = f->snap, b = f->snap;
    a.host_cmds = ex.bytes.data(); a.host_slots = ex.slots;
    b.host_cmds = L.bytes.data(); b.host_slots = L.slots;
    std::vector<u16> fa, fb;
    std::vector<u8> pa, pb;
    if (!render_sync(g, a, fa, pa) || !render_sync(g, b, fb, pb, &L)) return;
    EnhPath &E = g_enh;
    E.frames++;
    E.polys += L.polys.size(); E.paired += L.paired; E.unpaired += L.unpaired;
    long d = count_diff16(fa, fb), dp = count_diff_rgb(pa, pb);
    E.pic_dots += dp > 0 ? (u64)dp : 0;
    u64 cls[6] = {};
    if (d > 0) {
        std::vector<ClsPoly> P;
        cls_polys(L, *fr, P);
        int sample = 0;
        for (size_t i = 0; i < fa.size(); i++) {
            if (fa[i] == fb[i]) continue;
            int x = (int)(i % 512), y = (int)(i / 512), c = classify(P, x, y);
            cls[c]++;
            if (c == 4 && sample < 3 && E.chk && E.frames % 50 == 1) {
                fprintf(E.chk, "  other: frame %u dot (%d,%d) exact %04X enhanced %04X\n", f->frame, x, y, fa[i], fb[i]);
                sample++;
            }
        }
        for (int c = 0; c < 5; c++) E.cls[c] += cls[c];
        E.fb_dots += (u64)d;
    } else E.same_frames++;
    if (E.chk)
        fprintf(E.chk, "%u serial %u polys %zu (paired %u) fb dots %ld picture dots %ld: fit %llu edge %llu texture %llu gouraud %llu other %llu\n",
                f->frame, f->scene->serial, L.polys.size(), L.paired, d, dp, (unsigned long long)cls[0], (unsigned long long)cls[1],
                (unsigned long long)cls[2], (unsigned long long)cls[3], (unsigned long long)cls[4]);
    // the review pictures: exact | enhanced at the picture scale
    while (!g_cl.enh_pics.empty() && E.next_pic < g_cl.enh_pic_at.size() && g_cl.enh_pic_at[E.next_pic] <= f->frame) {
        E.next_pic++;
        std::vector<u8> ra, rb, both;
        int w = 0, h = 0, w2 = 0, h2 = 0;
        if (!render_pic(g, a, g_cl.enh_pic_scale, nullptr, ra, w, h) || !render_pic(g, b, g_cl.enh_pic_scale, &L, rb, w2, h2) ||
            w != w2 || h != h2) continue;
        SDL_CreateDirectory(g_cl.enh_pics.c_str());
        both.resize((size_t)2 * w * h * 3);
        for (int y = 0; y < h; y++) {
            memcpy(&both[(size_t)y * 2 * w * 3], &ra[(size_t)y * w * 3], (size_t)w * 3);
            memcpy(&both[((size_t)y * 2 + 1) * w * 3], &rb[(size_t)y * w * 3], (size_t)w * 3);
        }
        std::string base = g_cl.enh_pics + "/" + fmt("f%05u_%dx", f->frame, g_cl.enh_pic_scale);
        vdpref::write_png((base + "_exact.png").c_str(), w, h, ra.data());
        vdpref::write_png((base + "_enhanced.png").c_str(), w, h, rb.data());
        vdpref::write_png((base + "_pair.png").c_str(), 2 * w, h, both.data());
        E.pics++;
    }
}

// ---- --enh-compare MODE FILE (test, SG4c): the enhanced frame without the SG4c switches against the same frame with MODE's ----
// MODE: persp | color24 | hd | all. At 1x, each drawn frame is rendered twice (the frame buffer and the picture read back) and compared
// dot by dot: the 16-bit words (hd and color24 must leave them as they are), the picture (dots that differ, by the largest channel
// difference), and the dots that carry a plane colour. With --enh-pics DIR and --enh-pic-at, pictures at --enh-pic-scale.
struct CmpPath {
    FILE *f = nullptr;
    FILE *dots = nullptr;
    bool persp = false, c24 = false, hd = false, hdx = false;      // hdx (SG4d): the VRAM's exact list, no float polygons: only the sprites take the pack
    u64 frames = 0, fb_same = 0, fb_dots = 0, pic_dots = 0, pic_same = 0, hist[5] = {};     // by max channel difference: 1-7, 8-15, 16-31, 32-63, 64+
    u64 plane_dots = 0, plane_frames = 0, polys = 0, tex = 0, persp_polys = 0, hd_polys = 0, hd_cmds = 0, pics = 0;
    // SG4d, --enh-compare with --hd-pool-mb: a second renderer with the default pool draws the same frame; its picture against this one's
    GpuRenderer *ref = nullptr;
    u64 ref_frames = 0, ref_same = 0, ref_dots = 0;
    u64 crc = 0xCBF29CE484222325ull;      // SG4d: a hash of every compared picture (the 'with' side), to see that two runs drew the same pictures
    u32 next_pic = 0;
} g_cmp;

bool render_o(GpuRenderer &g, const vdpref::VdpSnapshot &s, const RenderOptions &o, std::vector<u16> *fb, std::vector<u8> &pic,
              int &w, int &h, FrameInfo *fi, std::vector<u32> *plane)
{
    SDL_GPUCommandBuffer *cmd = SDL_AcquireGPUCommandBuffer(g.device());
    if (!cmd) return false;
    if (!g.render(cmd, s, o, fi)) { SDL_CancelGPUCommandBuffer(cmd); return false; }
    SDL_GPUFence *fence = SDL_SubmitGPUCommandBufferAndAcquireFence(cmd);
    if (!fence) return false;
    SDL_WaitForGPUFences(g.device(), true, &fence, 1);
    SDL_ReleaseGPUFence(g.device(), fence);
    w = g.out_w; h = g.out_h;
    int fw = 0, fh = 0;
    if (fb && !g.read_fb(*fb, fw, fh)) return false;
    if (plane && !g.read_plane(*plane)) return false;
    return g.read_output(pic);
}

void enhanced_compare(GpuRenderer &g, FrameOut *f)
{
    CmpPath &C = g_cmp;
    std::shared_ptr<const enh::Frame> fr;
    enh::List L;
    vdpref::VdpSnapshot b = f->snap;
    RenderOptions oa, ob;
    oa.scale = ob.scale = 1;
    if (C.hdx) hd_exact(f, ob);                 // the list in VDP1's memory, the sprites only
    else {
        if (!enhanced_prepare(f, L, fr)) return;
        b.host_cmds = L.bytes.data(); b.host_slots = L.slots;
        oa.fpolys = ob.fpolys = L.polys.data();
        oa.nfpolys = ob.nfpolys = (u32)L.polys.size();
        enhanced_extras(f, L, ob, C.persp, C.c24, C.hd);
    }
    std::vector<u16> fa, fbb;
    std::vector<u8> pa, pb;
    std::vector<u32> plane;
    int w = 0, h = 0, w2 = 0, h2 = 0;
    FrameInfo ia, ib;
    if (!render_o(g, b, oa, &fa, pa, w, h, &ia, nullptr) || !render_o(g, b, ob, &fbb, pb, w2, h2, &ib, &plane)) return;
    C.frames++;
    long d = count_diff16(fa, fbb);
    C.fb_dots += d > 0 ? (u64)d : 0;
    C.fb_same += d == 0;
    u64 pd = 0, h5[5] = {};
    std::vector<size_t> dot_at;
    std::vector<u16> dbg_hi, dbg_tmp;       // hdxdots hook (VDPGPU_DEBUG=1): the record + 1 of the dot's last writer
    int dbg_w = 0, dbg_h = 0;
    if (C.dots) g.read_fb(dbg_tmp, dbg_w, dbg_h, &dbg_hi);
    for (size_t i = 0; i + 2 < pa.size() && i < pb.size(); i += 3) {
        int m = 0;
        for (int k = 0; k < 3; k++) m = std::max(m, std::abs((int)pa[i + k] - (int)pb[i + k]));
        if (!m) continue;
        pd++;
        if (m >= 8 && C.dots) {      // hdxdots test hook: SF3PC_HDX_DOTS=FILE lists the dots at 8 and more: frame x y diff, rgb without, rgb with
            size_t dd = i / 3;
            int dx = (int)(dd % (size_t)w), dy = (int)(dd / (size_t)w);
            unsigned rec = dbg_hi.empty() ? 0u : dbg_hi[(size_t)dy * dbg_w + dx];
            fprintf(C.dots, "%u %d %d %d %02X%02X%02X %02X%02X%02X rec %u", f->frame, dx, dy, m,
                    pa[i], pa[i + 1], pa[i + 2], pb[i], pb[i + 1], pb[i + 2], rec);
            dot_at.push_back(i);
            fprintf(C.dots, "\n");
        }
        h5[m < 8 ? 0 : m < 16 ? 1 : m < 32 ? 2 : m < 64 ? 3 : 4]++;
    }
    if (C.dots && !dot_at.empty()) {     // the same frame in the shader's debug modes 5-8 (the HD texel, the original texel, the Gouraud value, column/row/dot)
        for (int mode = 5; mode <= 8; mode++) {
            std::vector<u8> pm;
            int mw = 0, mh = 0;
            g_dbg_override = mode;
            bool ok = render_o(g, b, ob, nullptr, pm, mw, mh, nullptr, nullptr);
            g_dbg_override = -1;
            if (!ok) continue;
            fprintf(C.dots, "# %u mode %d:", f->frame, mode);
            for (size_t i : dot_at) {
                size_t dd = i / 3;
                fprintf(C.dots, " %d,%d=%02X%02X%02X", (int)(dd % (size_t)w), (int)(dd / (size_t)w), pm[i], pm[i + 1], pm[i + 2]);
            }
            fprintf(C.dots, "\n");
        }
    }
    if (C.ref) {
        std::vector<u8> pr;
        int rw = 0, rh = 0;
        if (render_o(*C.ref, b, ob, nullptr, pr, rw, rh, nullptr, nullptr)) {
            long dd = count_diff_rgb(pb, pr);
            C.ref_frames++; C.ref_same += dd == 0; C.ref_dots += dd > 0 ? (u64)dd : 0;
        }
    }
    C.pic_dots += pd; C.pic_same += pd == 0;
    u64 fh = 0xCBF29CE484222325ull;
    for (size_t i = 0; i < pb.size(); i++) fh = (fh ^ pb[i]) * 0x100000001B3ull;
    C.crc = (C.crc ^ fh) * 0x100000001B3ull;
    for (int k = 0; k < 5; k++) C.hist[k] += h5[k];
    u64 pl = 0;
    for (u32 v : plane) pl += v != 0;
    C.plane_dots += pl; C.plane_frames += pl != 0;
    C.polys += (u64)ib.fquads; C.tex += (u64)ib.fquads_tex; C.persp_polys += (u64)ib.persp_polys; C.hd_polys += (u64)ib.hd_polys; C.hd_cmds += (u64)ib.hd_cmds;
    if (C.f)
        fprintf(C.f, "%u polys %d (textured %d, persp %d, hd %d; exact commands from an HD image %d) fb dots %ld picture dots %llu (max diff <8: %llu, <16: %llu, <32: %llu, <64: %llu, more: %llu) plane dots %llu hash %016llX\n",
                f->frame, ib.fquads, ib.fquads_tex, ib.persp_polys, ib.hd_polys, ib.hd_cmds, d, (unsigned long long)pd, (unsigned long long)h5[0],
                (unsigned long long)h5[1], (unsigned long long)h5[2], (unsigned long long)h5[3], (unsigned long long)h5[4], (unsigned long long)pl, (unsigned long long)fh);
    while (!g_cl.enh_pics.empty() && C.next_pic < g_cl.enh_pic_at.size() && g_cl.enh_pic_at[C.next_pic] <= f->frame) {
        C.next_pic++;
        oa.scale = ob.scale = g_cl.enh_pic_scale;
        std::vector<u8> ra, rb, both;
        int pw = 0, ph = 0, pw2 = 0, ph2 = 0;
        if (!render_o(g, b, oa, nullptr, ra, pw, ph, nullptr, nullptr) || !render_o(g, b, ob, nullptr, rb, pw2, ph2, nullptr, nullptr) ||
            pw != pw2 || ph != ph2) continue;
        SDL_CreateDirectory(g_cl.enh_pics.c_str());
        both.resize((size_t)2 * pw * ph * 3);
        for (int y = 0; y < ph; y++) {
            memcpy(&both[(size_t)y * 2 * pw * 3], &ra[(size_t)y * pw * 3], (size_t)pw * 3);
            memcpy(&both[((size_t)y * 2 + 1) * pw * 3], &rb[(size_t)y * pw * 3], (size_t)pw * 3);
        }
        std::string base = g_cl.enh_pics + "/" + fmt("f%05u_%dx_%s", f->frame, g_cl.enh_pic_scale, g_cl.enh_cmp.c_str());
        vdpref::write_png((base + "_without.png").c_str(), pw, ph, ra.data());
        vdpref::write_png((base + "_with.png").c_str(), pw, ph, rb.data());
        vdpref::write_png((base + "_pair.png").c_str(), 2 * pw, ph, both.data());
        C.pics++;
    }
}

void compare_report(void)
{
    CmpPath &C = g_cmp;
    if (!C.f) return;
    char b[1600];
    snprintf(b, sizeof b, "enhanced compare (%s, 1x): %llu frames; 16-bit frame buffer identical in %llu frames (%llu dots differ); picture identical in %llu frames, "
             "%llu dots differ (largest channel difference below 8: %llu, 8-15: %llu, 16-31: %llu, 32-63: %llu, 64 and more: %llu); the plane held %llu dots in %llu frames; "
             "float polygons %llu (textured %llu, perspective-mapped %llu, from an HD image %llu); exact-path commands from an HD image %llu; %llu pictures; picture hash %016llX; against the default pool: %llu frames, %llu identical, %llu dots differ",
             g_cl.enh_cmp.c_str(), (unsigned long long)C.frames, (unsigned long long)C.fb_same, (unsigned long long)C.fb_dots, (unsigned long long)C.pic_same,
             (unsigned long long)C.pic_dots, (unsigned long long)C.hist[0], (unsigned long long)C.hist[1], (unsigned long long)C.hist[2],
             (unsigned long long)C.hist[3], (unsigned long long)C.hist[4], (unsigned long long)C.plane_dots, (unsigned long long)C.plane_frames,
             (unsigned long long)C.polys, (unsigned long long)C.tex, (unsigned long long)C.persp_polys, (unsigned long long)C.hd_polys,
             (unsigned long long)C.hd_cmds, (unsigned long long)C.pics, (unsigned long long)C.crc,
             (unsigned long long)C.ref_frames, (unsigned long long)C.ref_same, (unsigned long long)C.ref_dots);
    printf("sf3pc: %s\n", b);
    fprintf(C.f, "# %s\n", b);
    fclose(C.f);
    C.f = nullptr;
    if (C.dots) { fclose(C.dots); C.dots = nullptr; }
}

void hd_report(void)
{
    HdPath &H = g_hd;
    if (!H.on) return;
    if (H.trace) { fclose(H.trace); H.trace = nullptr; }
    const HdStats &s = H.last;
    const hd::PackStats &ps = H.svc.pack().stats;
    printf("sf3pc: HD pack %s: %zu entries; %llu frames, %llu marker polygons with a record, %llu textured (a host id), %llu with a pack image; "
           "exact-path commands: %llu keyed, %llu textured, %llu with a pack image; "
           "images decoded %llu (evicted %llu, failed %llu); GPU pool %.1f MB, %.1f MB in use (%u images, table %u bytes), uploaded %llu images "
           "(%.1f MB), pool emptied %u times, %llu images dropped for room, %llu draws fell back (no room)\n",
           H.svc.pack().dir().c_str(), H.svc.pack().entries(), (unsigned long long)H.frames, (unsigned long long)H.polys,
           (unsigned long long)H.textured, (unsigned long long)H.with_pack, (unsigned long long)H.cmds, (unsigned long long)H.cmds_tex,
           (unsigned long long)H.cmds_pack, (unsigned long long)ps.decoded, (unsigned long long)ps.evicted,
           (unsigned long long)ps.failed, (double)s.pool_bytes / 1048576.0, (double)s.used_bytes / 1048576.0, s.images, s.table_bytes,
           (unsigned long long)s.uploads, (double)s.upload_bytes / 1048576.0, s.resets, (unsigned long long)s.evicted, (unsigned long long)s.pool_full);
    {   // hdstream: where the render thread's time goes (the totals of the run, ms)
        const hd::PackStats &p = H.svc.pack().stats;
        printf("sf3pc: HD load: %s, %d decoder threads; pack files on the render thread: read %.1f ms, decoded %.1f ms (%llu images); on the workers: read %.1f ms, decoded %.1f ms; "
               "render thread in pack lookups %.1f ms; texture keying: VRAM diff %.1f ms, exact commands %.1f ms, polygons %.1f ms; "
               "mip chains: %s, %llu images with levels (%.1f MB of them); renderer: HD acquire %.1f ms (of it fetch %.1f ms), %llu draws used the original for an image not ready or past the frame's "
               "budget, %u frames spent the budget; %llu images still outstanding; preloaded %llu, requested %llu\n",
               H.async ? "workers" : "render thread", H.threads, (double)p.sync_io_us / 1000.0, (double)p.sync_decode_us / 1000.0, (unsigned long long)(H.async ? 0 : p.decoded),
               (double)p.worker_io_us / 1000.0, (double)p.worker_decode_us / 1000.0, (double)p.call_us / 1000.0, (double)H.begin_us / 1000.0, (double)H.bind_us / 1000.0,
               (double)H.fpoly_bind_us / 1000.0, H.svc.pack().mipmaps() ? "on" : "off", (unsigned long long)p.mipped, (double)p.mip_words * 4.0 / 1048576.0, (double)s.acquire_us / 1000.0, (double)s.fetch_us / 1000.0, (unsigned long long)s.pending,
               s.budget_frames, (unsigned long long)H.svc.pack().outstanding(), (unsigned long long)p.preloaded, (unsigned long long)p.queued);
    }
    // the textures the enhanced polygons used most (for pack makers): key, size, polygons
    std::vector<std::pair<u64, u64>> top;
    for (auto &kv : H.kc) top.push_back({kv.second.first, kv.first});
    std::sort(top.rbegin(), top.rend());
    for (size_t i = 0; i < top.size() && i < 12; i++)
        printf("sf3pc: HD top %zu: %016llX %ux%u %llu polygons\n", i + 1, (unsigned long long)top[i].second, H.kc[top[i].second].second >> 16,
               H.kc[top[i].second].second & 0xFFFF, (unsigned long long)top[i].first);
}

void enhanced_report(void)
{
    EnhPath &E = g_enh;
    hd_report();
    compare_report();
    if (g_set.sgl_enhanced)
        printf("sf3pc: enhanced 3D: %llu frames drawn from float polygons, %llu from the exact list (no front-end frame)\n",
               (unsigned long long)E.drawn, (unsigned long long)E.none);
    if (!E.chk) return;
    char b[900];
    snprintf(b, sizeof b, "enhanced check (1x): %llu frames, %llu identical in the frame buffer; polygons %llu (%llu with a record partner, "
             "%llu without); frame buffer dots that differ %llu (fit %llu, edge %llu, textured %llu, gouraud %llu, other %llu); picture "
             "dots that differ %llu; %llu pictures",
             (unsigned long long)E.frames, (unsigned long long)E.same_frames, (unsigned long long)E.polys, (unsigned long long)E.paired,
             (unsigned long long)E.unpaired, (unsigned long long)E.fb_dots, (unsigned long long)E.cls[0], (unsigned long long)E.cls[1],
             (unsigned long long)E.cls[2], (unsigned long long)E.cls[3], (unsigned long long)E.cls[4], (unsigned long long)E.pic_dots,
             (unsigned long long)E.pics);
    printf("sf3pc: %s\n", b);
    fprintf(E.chk, "# %s\n", b);
    fclose(E.chk);
    E.chk = nullptr;
}

void scene_report(void)
{
    sgltap_report();
    enhanced_report();                                    // the tap's totals (the process ends with _exit)
    texrep_finish();                                      // SG4d: --tex-dump's manifest and the counting report (atexit never runs after _exit)
    if (g_set.scene_list)
        printf("sf3pc: scene list: %llu frames drawn from the scene list, %llu from VDP1's memory (%llu without a scene "
               "list, %llu whose list differed)\n", (unsigned long long)g_scene.drawn, (unsigned long long)g_scene.vdp1,
               (unsigned long long)g_scene.none, (unsigned long long)g_scene.differ);
    if (g_scene.t_n) {
        double tick = 1e6 / (double)SDL_GetPerformanceFrequency();
        printf("sf3pc: scene list step per frame over %llu frames: build + compare + write (exact_prepare) %.2f us, "
               "before the host array (exact_apply) %.2f us\n", (unsigned long long)g_scene.t_n,
               (double)g_scene.t_new * tick / (double)g_scene.t_n, (double)g_scene.t_old * tick / (double)g_scene.t_n);
    }
    if (g_set.scene_list && g_set.sgl_limits)
        printf("sf3pc: scene list: sgl_limits on: %llu frames from the host array because the list was not VDP1's, %llu "
               "frames whose list differed (VDP1 path)\n", (unsigned long long)g_scene.host_lim, (unsigned long long)g_scene.differ);
    if (g_set.scene_list && g_scene.host)
        printf("sf3pc: scene list: %llu of the frames drawn from the host command array (%llu past VDP1's room: its 512 KB, or with "
               "sgl_limits SGL's command area)\n",
               (unsigned long long)g_scene.host, (unsigned long long)g_scene.host_long);
    if (g_scene.chk) {
        char b[900];
        snprintf(b, sizeof b, "scene check: %llu frames: %llu without a scene list, %llu whose list differed; frames with "
                 "any dot different: VDP1 path vs scene list (GPU, 1x) fb %llu picture %llu; GPU vs CPU (scene list, 1x) "
                 "fb %llu picture %llu; host array vs VRAM list: GPU fb %llu picture %llu, CPU %llu", (unsigned long long)g_scene.c_frames, (unsigned long long)g_scene.c_none,
                 (unsigned long long)g_scene.c_differ, (unsigned long long)g_scene.c_path_fb,
                 (unsigned long long)g_scene.c_path_pic, (unsigned long long)g_scene.c_cpu_fb,
                 (unsigned long long)g_scene.c_cpu_pic, (unsigned long long)g_scene.c_host_fb,
                 (unsigned long long)g_scene.c_host_pic, (unsigned long long)g_scene.c_host_cpu);
        printf("sf3pc: %s\n", b);
        fprintf(g_scene.chk, "# %s\n", b);
        fclose(g_scene.chk);
        g_scene.chk = nullptr;
    }
}

}  // namespace

// a path read from the ini CFG: kept when empty or absolute (a drive, a root or a network share), else the ini's folder's
// (not the working folder's: a portable program's working folder is not always its own, and a moved install keeps working)
static std::string ini_relative(const std::string &cfg, const std::string &f)
{
    if (f.empty() || f[0] == '/' || f[0] == '\\' || (f.size() > 1 && f[1] == ':')) return f;
    size_t sl = cfg.find_last_of("/\\");
    return sl == std::string::npos ? f : cfg.substr(0, sl + 1) + f;
}

// the save folder and the backup cartridge (p0/src/saves.h) from sf3pc.ini's [saves] (folder, cartridge), headless
// runs too; an empty folder: the default below. (sreset, 10 Dec 2026) A relative folder is the ini's folder's, as [run]
// opts is (it was the working folder's): a moved portable install keeps a profile's saves folder written relative
std::string frontend_saves_ini(int *cartridge)
{
    std::string cfg = g_cl.config.empty() ? exe_dir() + "sf3pc.ini" : g_cl.config;
    Ini ini;
    ini.load(cfg);
    if (cartridge) *cartridge = ini.geti("saves.cartridge", 1);
    return ini_relative(cfg, ini.get("saves.folder", ""));
}

// (launcher, 9 Dec 2026) sf3pc.ini's [run] opts: the switches file of the launcher's last profile (docs/INSTALL.md "The
// launcher"), which main applies as a --opts FILE when the command line names none; "" when the key is missing or empty. A
// relative path is the ini's folder's. Its folder key is read the same way (frontend_saves_ini), so a direct start runs
// the last profile with its saves
std::string frontend_run_opts_ini(void)
{
    std::string cfg = g_cl.config.empty() ? exe_dir() + "sf3pc.ini" : g_cl.config;
    Ini ini;
    ini.load(cfg);
    return ini_relative(cfg, ini.get("run.opts", ""));
}

// (launcher phase 3, 9 Dec 2026) sf3pc.ini's [run] banks: the folder of the launcher's last profile's own data (its banks,
// INSTALL/banks-<profile>: the files its build-step mods change, the rest named from the install's banks/), which main
// opens in place of the install's banks/ when the program is started with no disc or folder (docs/INSTALL.md "The
// launcher"); "" when the key is missing or empty. A relative path is the install folder's (main resolves it)
std::string frontend_run_banks_ini(void)
{
    std::string cfg = g_cl.config.empty() ? exe_dir() + "sf3pc.ini" : g_cl.config;
    Ini ini;
    ini.load(cfg);
    return ini.get("run.banks", "");
}

// the settings file with every setting: the default file when there is none; else the keys it lacks (an older program's
// file, or one the launcher wrote first) added with their defaults and comments, every line it has kept
static void ini_defaults(const std::string &cfg)
{
    if (!SDL_GetPathInfo(cfg.c_str(), nullptr)) {
        if (write_text(cfg, def_sf3pc_ini)) printf("sf3pc: wrote the default settings to %s\n", cfg.c_str());
        return;
    }
    int n = ini_add_missing(cfg, def_sf3pc_ini);
    if (n > 0) printf("sf3pc: added %d setting%s the file lacked, with their defaults, to %s\n", n, n == 1 ? "" : "s", cfg.c_str());
    else if (n < 0) fprintf(stderr, "sf3pc: %s could not be written (its missing settings are not added)\n", cfg.c_str());
}

// --update-ini: the same, then exit (no disc, no window: the launcher and tests); -1 when not asked
int frontend_update_ini(void)
{
    if (!g_cl.update_ini) return -1;
    ini_defaults(g_cl.config.empty() ? exe_dir() + "sf3pc.ini" : g_cl.config);
    return 0;
}

// --gpu-check (26 Dec 2026): the graphics driver chosen and checked as a play start does (gpu_open: sf3pc.ini [video] driver
// and scale, or --driver / --scale), the log lines a start writes, then exit (no disc, no window: tests, and a player's report).
// 0: the first driver (the one set, or the maker's) drew the check's frame right; 4: the other was taken; 5: neither drew it
// right (the first kept); 1: none started. The message box a start would show is printed ("the message a start shows").
// -1 when not asked
int frontend_gpu_check(void)
{
    if (!g_cl.gpu_check) return -1;
    if (!SDL_Init(SDL_INIT_VIDEO)) { fprintf(stderr, "sf3pc: --gpu-check: SDL_Init: %s\n", SDL_GetError()); return 1; }
    load_settings(g_cl.config.empty() ? exe_dir() + "sf3pc.ini" : g_cl.config);
    GpuRenderer g;
    std::string err;
    bool ok = gpu_open(g, g_set.driver, g_set.scale, err);
    printf("sf3pc: --gpu-check: %s%s%s\n", ok ? g_gpu_now.c_str() : "no graphics driver started", g_gpu_why.empty() ? "" : ": ",
           g_gpu_why.c_str());
    if (!g_gpu_box.empty()) printf("sf3pc: --gpu-check: the message a start shows (%s): %s\n", g_gpu_box_stop ? "error" : "warning",
                                   g_gpu_box.c_str());
    fflush(stdout);
    g.shutdown();
    SDL_Quit();
    return !ok ? 1 : g_gpu_why.empty() ? 0 : g_gpu_why == "no driver drew the check's frame right" || !g_gpu_box.empty() ? 5 : 4;
}

// (2 Dec 2026, bankguard) a play start refused before the game runs (p0/src/main.cpp: the install could not be opened,
// e.g. its scenario files are of another version than the program): the reason in a box, as the console closes with
// the program; no window is open yet (main thread, before frontend_run)
static bool g_no_boxes;            // --play-settings (TEST, p0/src/main.cpp): a refused start said in the console only
void frontend_no_boxes(void) { g_no_boxes = true; }

// --display-rates (p0/src/main.cpp; the launcher's Config tab, the owner's F3 "A)", 3 Dec 2026: the Frame Rate row offers only
// the rates a display can show): each display's current mode as JSON on stdout, then the program ends. The rates are the ones
// lock_ratio reads when the window is on that display. No disc, no window
int frontend_display_rates(void)
{
    if (!SDL_Init(SDL_INIT_VIDEO)) { fprintf(stderr, "sf3pc: --display-rates: %s\n", SDL_GetError()); return 1; }
    int n = 0;
    SDL_DisplayID *ids = SDL_GetDisplays(&n);
    SDL_DisplayID prim = SDL_GetPrimaryDisplay();
    printf("{\"format\": \"sf3pc-displays\", \"displays\": [");
    for (int i = 0; ids && i < n; i++) {
        const SDL_DisplayMode *dm = SDL_GetCurrentDisplayMode(ids[i]);
        printf("%s{\"id\": %u, \"primary\": %s, \"w\": %d, \"h\": %d, \"hz\": %.3f}", i ? ", " : "", (unsigned)ids[i],
               ids[i] == prim ? "true" : "false", dm ? dm->w : 0, dm ? dm->h : 0, mode_hz(dm));
    }
    printf("]}\n");
    fflush(stdout);
    SDL_free(ids);
    SDL_Quit();
    return 0;
}

void frontend_start_refused(const char *why)
{
    if (g_no_boxes) { fprintf(stderr, "sf3pc: the game cannot start: %s\n", why); return; }
    std::string t = std::string("The game cannot start:\n\n") + why;
    SDL_ShowSimpleMessageBox(SDL_MESSAGEBOX_ERROR, "SF3PC", t.c_str(), nullptr);
}

// sf3pc.ini's [run] cpu_budget for play (p0/src/main.cpp; headless runs don't read it): 1-16, or -1 when the key is
// missing or empty (the program's default then)
int frontend_cpu_budget_ini(void)
{
    std::string cfg = g_cl.config.empty() ? exe_dir() + "sf3pc.ini" : g_cl.config;
    Ini ini;
    ini.load(cfg);
    int n = ini.geti("run.cpu_budget", -1);
    if (n != -1 && (n < 1 || n > 16)) {
        fprintf(stderr, "sf3pc: sf3pc.ini's cpu_budget is 1 to 16, not %d: the default is used\n", n);
        n = -1;
    }
    return n;
}

// sf3pc.ini's [run] quick_enemy_turns for play (p0/src/main.cpp; headless runs don't read it): 0 or 1, or -1 when the key
// is missing or empty (on then)
int frontend_quick_turns_ini(void)
{
    std::string cfg = g_cl.config.empty() ? exe_dir() + "sf3pc.ini" : g_cl.config;
    Ini ini;
    ini.load(cfg);
    int n = ini.geti("run.quick_enemy_turns", -1);
    if (n != -1 && n != 0 && n != 1) {
        fprintf(stderr, "sf3pc: sf3pc.ini's quick_enemy_turns is 0 or 1, not %d: the default is used\n", n);
        n = -1;
    }
    return n;
}

// (P1b A) sf3pc.ini's [run] depot_most for play (p0/src/main.cpp; headless runs don't read it): the most of one item the depot and the
// deals keep, 9 to 99 (the launcher writes 9 for the Base editions), or -1 when the key is missing or empty (99 then)
// (16 Dec 2026, W0 A) sf3pc.ini's [video] shape: the picture's shape, as the dots the game adds on each side of its 320-dot 4:3
// picture (the game's sf3_pc_wide_pad, read when a scene sets its screen): 4:3 0, 16:10 32, 16:9 53, 21:9 120 (a number: those dots,
// 0 to 120). Read at the start: the game's screens are set for one shape
int frontend_wide_pad_ini(void)
{
    std::string cfg = g_cl.config.empty() ? exe_dir() + "sf3pc.ini" : g_cl.config;
    Ini ini;
    ini.load(cfg);
    std::string v = ini.get("video.shape", "4:3");
    if (v == "4:3") return 0;
    if (v == "16:10") return 32;
    if (v == "16:9") return 53;
    if (v == "21:9") return 120;
    char *e = nullptr;
    long n = strtol(v.c_str(), &e, 10);
    if (e && !*e && !v.empty() && n >= 0 && n <= 120) return (int)n;
    fprintf(stderr, "sf3pc: sf3pc.ini's shape is 4:3, 16:10, 16:9, 21:9 or 0 to 120, not %s: 4:3 is used\n", v.c_str());
    return 0;
}

int frontend_depot_most_ini(void)
{
    std::string cfg = g_cl.config.empty() ? exe_dir() + "sf3pc.ini" : g_cl.config;
    Ini ini;
    ini.load(cfg);
    int n = ini.geti("run.depot_most", -1);
    if (n != -1 && (n < 9 || n > 99)) {
        fprintf(stderr, "sf3pc: sf3pc.ini's depot_most is 9 to 99, not %d: the default is used\n", n);
        n = -1;
    }
    return n;
}

// the default save folder: SDL's per-user preference path + "saves" (%APPDATA%\SF3Sync\SF3PC\saves on Windows; SDL
// creates the folder, so it is asked for only when the game first uses its saves)
std::string frontend_saves_default(void)
{
    char *p = SDL_GetPrefPath("SF3Sync", "SF3PC");
    if (!p) return exe_dir() + "saves/";
    std::string s = std::string(p) + "saves/";
    SDL_free(p);
    return s;
}

void frontend_hd_pack(const char *dir) { g_cl.hd_pack = dir ? dir : ""; }       // main.cpp: --hd-pack DIR (SG3b / SG4c)

int frontend_arg(int argc, char **argv, int i)
{
    std::string a = argv[i];
    bool v = i + 1 < argc;
    const char *n = v ? argv[i + 1] : "";
    if (a == "--config" && v) { g_cl.config = n; return 2; }
    if (a == "--update-ini") { g_cl.update_ini = true; return 1; }
    if (a == "--gpu-check") { g_cl.gpu_check = true; return 1; }
    if (a == "--gpu-check-fail" && v) { g_cl.gpu_fail = n; return 2; }
    if (a == "--gpu-vendor-test" && v) { g_cl.gpu_vendor = n; return 2; }
    if (a == "--gpu-no-start" && v) { g_cl.gpu_nostart = n; return 2; }
    if (a == "--input-map" && v) { g_cl.input_map = n; return 2; }
    if (a == "--scale" && v) { g_cl.scale = atoi(n); return 2; }
    if (a == "--text-font" && v) { g_cl.text_font = atoi(n); return 2; }
    if (a == "--text-icons" && v) { g_cl.text_icons = atoi(n); return 2; }
    if (a == "--sprite-outlines" && v) { g_cl.spr_outl = atoi(n); return 2; }
    if (a == "--font-pack" && v) { g_cl.font_pack = n; return 2; }
    if (a == "--menu-at" && v) {
        std::string m = n;
        size_t c = m.find(':');
        g_cl.menu_at = (u32)strtoul(m.substr(0, c).c_str(), nullptr, 10);
        if (c != std::string::npos) g_cl.menu_keys = m.substr(c + 1);
        return 2;
    }
    if (a == "--vsync" && v) { g_cl.vsync = atoi(n); return 2; }
    if (a == "--pacing" && v) { g_cl.pacing = atoi(n); return 2; }
    if (a == "--mode" && v) { g_cl.mode = n; return 2; }
    if (a == "--size" && v) { sscanf(n, "%dx%d", &g_cl.w, &g_cl.h); return 2; }
    if (a == "--driver" && v) { g_cl.driver = n; return 2; }
    if (a == "--shots" && v) { g_cl.shots = n; return 2; }
    if (a == "--shot-at" && v) { g_cl.shot_at = parse_frames(n); return 2; }
    if (a == "--dump-frames" && v) { g_cl.dump_dir = n; return 2; }
    if (a == "--frame-log" && v) { g_cl.frame_log = n; return 2; }
    if (a == "--virtual-pad" && v) { g_cl.vpad = n; return 2; }
    if (a == "--no-save") { g_cl.no_save = true; return 1; }
    if (a == "--scene-list" && v) { g_cl.scene_list = atoi(n); return 2; }
    if (a == "--film-scaler" && v) { g_cl.film_scaler = atoi(n); return 2; }
    if (a == "--scene-time" && v) { g_cl.scene_time = atoi(n); return 2; }
    if (a == "--sgl-limits" && v) { void sglbuf_cl(int); g_cl.sgl_limits = atoi(n); sglbuf_cl(g_cl.sgl_limits); return 2; }   // (p0/src/sglbuf.cpp: the PC-sized slave buffers)
    if (a == "--scene-host" && v) { g_cl.scene_host = atoi(n); return 2; }
    if (a == "--scene-check" && v) { g_cl.scene_check = n; return 2; }
    if (a == "--sgl-enhanced" && v) { g_cl.sgl_enhanced = atoi(n); return 2; }
    if (a == "--sgl-persp" && v) { g_cl.sgl_persp = atoi(n); return 2; }
    if (a == "--sgl-color24" && v) { g_cl.sgl_color24 = atoi(n); return 2; }
    if (a == "--hd-pool-mb" && v) { g_cl.hd_pool_mb = atoi(n); return 2; }
    if (a == "--frame-rate" && v) { g_cl.frame_rate = atoi(n); return 2; }
    if (a == "--interp-jump" && v) { g_cl.interp_jump = (float)atof(n); return 2; }
    if (a == "--interp-log" && v) { g_cl.interp_log = n; return 2; }
    if (a == "--interp-test" && v) { g_cl.interp_test = n; return 2; }
    if (a == "--interp-sprite-jump" && v) { g_cl.interp_sprite_jump = (float)atof(n); return 2; }
    if (a == "--interp-camera" && v) { g_cl.interp_camera = atoi(n); return 2; }
    if (a == "--interp-at-a" && v) { g_cl.interp_at_a = atoi(n); return 2; }
    if (a == "--interp-pair-old" && v) { g_cl.interp_pair_old = atoi(n); return 2; }
    if (a == "--interp-monotonic" && v) { g_cl.interp_monotonic = atoi(n); return 2; }
    if (a == "--interp-delay" && v) { g_cl.interp_delay = atoi(n); return 2; }
    if (a == "--interp-zoom" && v) { g_cl.interp_zoom = atoi(n); return 2; }
    if (a == "--interp-zoom-limit" && v) { g_cl.interp_zoom_limit = (float)atof(n); return 2; }
    if (a == "--interp-enter" && v) { g_cl.interp_enter = atoi(n); return 2; }
    if (a == "--interp-hold" && v) { g_cl.interp_hold = atoi(n); return 2; }
    if (a == "--interp-b-mem" && v) { g_cl.interp_b_mem = atoi(n); return 2; }
    if (a == "--interp-game-camera" && v) { g_cl.interp_game_camera = atoi(n); return 2; }
    if (a == "--interp-sprite-regroup" && v) { g_cl.interp_sprite_regroup = atoi(n); return 2; }
    if (a == "--interp-sprite-depth" && v) { g_cl.interp_sprite_depth = atoi(n); return 2; }
    if (a == "--interp-sprite-window" && v) { g_cl.interp_sprite_window = atoi(n); return 2; }
    if (a == "--interp-pose-skew" && v) { g_cl.interp_pose_skew = (float)atof(n); return 2; }
    if (a == "--interp-model-cut" && v) { g_cl.interp_model_cut = (float)atof(n); return 2; }
    if (a == "--interp-vdp2" && v) { g_cl.interp_vdp2 = atoi(n); return 2; }
    if (a == "--interp-vdp2-limit" && v) { g_cl.interp_vdp2_limit = (float)atof(n); return 2; }
    if (a == "--window-sync" && v) { g_cl.window_sync = atoi(n); return 2; }
    if (a == "--hd-mipmaps" && v) { g_cl.hd_mipmaps = atoi(n) != 0; return 2; }
    if (a == "--hd-preload" && v) { g_cl.hd_preload = atoi(n) != 0; return 2; }
    if (a == "--hd-sync" && v) { g_cl.hd_sync = atoi(n); return 2; }
    if (a == "--hd-threads" && v) { g_cl.hd_threads = std::clamp(atoi(n), 0, 16); return 2; }
    if (a == "--hd-upload-mb" && v) { g_cl.hd_budget_mb = std::clamp(atoi(n), 0, 1024); return 2; }
    if (a == "--enh-compare" && i + 2 < argc) { g_cl.enh_cmp = n; g_cl.enh_cmp_file = argv[i + 2]; return 3; }
    if (a == "--sgl-enhanced-check" && v) { g_cl.enh_check = n; return 2; }
    if (a == "--enh-pics" && v) { g_cl.enh_pics = n; return 2; }
    if (a == "--enh-pic-at" && v) { g_cl.enh_pic_at = parse_frames(n); return 2; }
    if (a == "--enh-pic-scale" && v) { g_cl.enh_pic_scale = std::clamp(atoi(n), 1, 8); return 2; }
    return 0;
}

// (r2pc O1, 11 Dec 2026) the window to the front when it first shows, when the start asks for it: SF3PC_FRONT=1 in the
// environment. pcapp's Launch sets it (tools/installer/pcapp/core.py launch): the app's Python starts the program after
// a click that went to the app's page, so Windows' foreground lock leaves the new window behind the page (its taskbar
// button flashing). Tests and other starts don't set it, so a test's window never takes the foreground from the person at
// the machine; a start from a shortcut needs nothing (Explorer, the window in front, started it). SDL_RaiseWindow asks as
// the system allows; a window still not in front is brought by the platform layer (p0/src/plat_win.cpp plat_window_front)
static void window_to_front(SDL_Window *win)
{
    const char *v = getenv("SF3PC_FRONT");
    if (!v || strcmp(v, "1") != 0) return;
    SDL_RaiseWindow(win);
    void *native = SDL_GetPointerProperty(SDL_GetWindowProperties(win), SDL_PROP_WINDOW_WIN32_HWND_POINTER, nullptr);
    if (!native) { printf("sf3pc: the window to the front (SF3PC_FRONT): asked of the window manager\n"); return; }
    int r = plat_window_front(native);
    printf("sf3pc: the window to the front (SF3PC_FRONT): %s\n",
           r == 0 ? "in front" : r > 0 ? "in front (Windows' foreground lock had refused it: taken through the foreground window's input)"
                  : "refused by the system (the window stays behind)");
}

// (IC1 A, the owner 15 Dec 2026, DECISIONS.md round 33) the game window gets the app icon, the same picture as the launcher's,
// from the same files: art\app-icon.ico beside the program, which the launcher puts there from the setup's art at each launch
// (tools/installer/pcapp/core.py place_icon). It is the owner's art, never in the repository: without the file the window keeps
// the system's default icon. Set before the window shows, so its taskbar button has it from the start
static void window_icon(SDL_Window *win)
{
    const std::string path = exe_dir() + "art/app-icon.ico";
    void *native = SDL_GetPointerProperty(SDL_GetWindowProperties(win), SDL_PROP_WINDOW_WIN32_HWND_POINTER, nullptr);
    if (!native) return;
    const int r = plat_window_icon(native, path.c_str());
    if (r) printf("sf3pc: the window's icon: %s\n", r > 0 ? "art/app-icon.ico" : "art/app-icon.ico could not be read (the default icon)");
}

// ---- the options menu (Escape; runtime/app/menu.h): the settings the program can change during play ----
struct Sf3OptRow { const char *name; int *v; int def; };
extern "C" const Sf3OptRow sf3_opt_table[];
extern "C" const int sf3_opt_count;
extern "C" const char *const sf3_opt_class[];
extern "C" int sf3_opt_is_fixed(const char *name);
void switch_set_live(int *v, int value);            // p0/src/switches.cpp: a switch and what it brings

namespace {

// ---- (13 Dec 2026, E1; the owner's answers SL1-SL4; the picture approved 13 Dec) the Save and Load pages: whole-game
// PC saves (p0/src/snapshot.cpp, as many as wanted, newest first) and the game's own saves (internal memory, cartridge)
// on one list with icons. A PC save is made or loaded on the game thread at its safe point (video_latch.cpp holds a pause
// there); writing over one asks first (SL2); one this program can't load stays listed and says why, offering the game's
// newest save (SL3). The game's own saves are written and erased in the game's menus; (SL6, 13 Dec 2026: one save bank)
// they load from the Load page too: one the game saved on this program loads its PC copy at once, any other by a restart
// the program drives by itself behind a black screen (p0/src/gamecopy.cpp)
struct SaveRow {
    SnapInfo i;
    int dev = -1;                   // -1 a PC save, else saves::DEV_INTERNAL / DEV_CART
    std::string name;               // a game save's file name
    uint32_t date = 0;              // a game save's date (the BIOS's packed minutes)
    std::string copy, copy_why;     // (SL6) a game save's usable PC copy (empty: none, and why)
};
struct SaveLists {
    std::vector<SaveRow> rows;      // the PC saves newest first, then the game's (internal, cartridge)
    int pending = 0;                // SNAP_SAVE / SNAP_LOAD asked of the game thread, its outcome not in yet
    int page = -1;                  // the page that asked
    std::string what;               // what it is ("Synbios, Saraband church")
    // (SL6) the restart that loads a game save: asked for on the Load page (the window's loop starts it and closes the
    // menu), then running (the screen black)
    bool reload_go = false, reloading = false;
    int reload_dev = -1;
    std::string reload_name;
    int copy_dev = -1;              // (SL6) the load asked for is this game save's PC copy: if it fails, the restart
    std::string copy_name;
} g_sl;

std::string play_time(uint32_t s) { char b[24]; snprintf(b, sizeof b, "%u:%02u", s / 3600, s / 60 % 60); return b; }
std::string when_text(int y, int mo, int d, int h, int mi)
{
    static const char *M[12] = {"Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"};
    char b[40];
    snprintf(b, sizeof b, "%d %s %d %02d:%02d", d, M[(mo + 11) % 12], y, h, mi);
    return b;
}
std::string when_unix(int64_t t)
{
    time_t tt = (time_t)t;
    struct tm lt;
#ifdef _WIN32
    if (localtime_s(&lt, &tt)) return "?";
#else
    if (!localtime_r(&tt, &lt)) return "?";
#endif
    return when_text(lt.tm_year + 1900, lt.tm_mon + 1, lt.tm_mday, lt.tm_hour, lt.tm_min);
}
const char *dev_name(int d) { return d < 0 ? "PC save" : d == saves::DEV_INTERNAL ? "Internal memory" : "Cartridge"; }
std::string row_what(const SaveRow &r)
{
    std::string s = r.i.leader.empty() ? (r.dev < 0 ? std::string("PC save") : r.name) : r.i.leader;
    std::string at = !r.i.detail.empty() ? r.i.detail : r.i.place;
    return at.empty() ? s : s + ", " + at;
}
std::string row_note(const SaveRow &r)
{
    if (r.dev < 0 && !r.i.readable) return "PC save: " + (r.i.why.empty() ? std::string("it can't be loaded") : r.i.why);
    std::string s = dev_name(r.dev);
    if (!r.i.leader.empty()) s += ", " + r.i.leader + (r.i.level ? " level " + std::to_string(r.i.level) : std::string());
    if (r.dev < 0 && r.i.saved) s += ", saved " + when_unix(r.i.saved);
    if (r.dev >= 0 && r.date) {
        u8 t[6];
        saves::date_unpack(r.date, t);
        s += ", saved " + when_text(1980 + t[0], t[1], t[2], t[3], t[4]);
    }
    return s + ", play time " + play_time(r.i.play_seconds);
}

void save_lists_scan(void)
{
    g_sl.rows.clear();
    std::string dir = snap_dir();
    std::error_code ec;
    if (!dir.empty())
        for (const auto &e : std::filesystem::directory_iterator(std::filesystem::u8path(dir), ec)) {
            if (!e.is_regular_file(ec) || e.path().extension() != ".sf3pcsav") continue;
            SaveRow r;
            snap_read_info(e.path().u8string(), r.i);    // (one it can't read stays listed, its note says why: SL3)
            r.i.path = e.path().u8string();
            g_sl.rows.push_back(r);
        }
    std::stable_sort(g_sl.rows.begin(), g_sl.rows.end(), [](const SaveRow &a, const SaveRow &b) { return a.i.saved > b.i.saved; });
    for (int d = 0; d < saves::NDEV; d++) {
        if (!saves::present(d)) continue;
        for (const saves::File &f : saves::dev(d).files) {
            if (!gamecopy_is_save(f.data)) continue;   // (SL6) the saves the game loads (not SF3GLOBAL, the secret file)
            SaveRow r;
            r.copy = gamecopy_usable(d, f, &r.copy_why);
            r.dev = d;
            r.name.assign(f.name, strnlen(f.name, 11));
            r.date = f.date;
            snap_game_save_info(f.data, r.i);
            g_sl.rows.push_back(r);
        }
    }
}

// the game's newest save (SL3: offered where a PC save can't be loaded); null: none
const SaveRow *newest_game_save(void)
{
    const SaveRow *best = nullptr;
    for (const SaveRow &r : g_sl.rows)
        if (r.dev >= 0 && (!best || r.date > best->date)) best = &r;
    return best;
}

std::string new_save_path(void)
{
    std::string dir = snap_dir();
    if (dir.empty()) return "";
    time_t t = time(nullptr);
    struct tm lt;
#ifdef _WIN32
    localtime_s(&lt, &t);
#else
    localtime_r(&t, &lt);
#endif
    char b[64];
    strftime(b, sizeof b, "pc_%Y%m%d_%H%M%S", &lt);
    std::string p = dir + b + ".sf3pcsav";
    std::error_code ec;
    for (int k = 2; std::filesystem::exists(std::filesystem::u8path(p), ec); k++) p = dir + b + "_" + std::to_string(k) + ".sf3pcsav";
    return p;
}

void save_page_fill(menu::Menu *mp, int pg, bool saving);
void snap_ask(menu::Menu *mp, int pg, int what, std::string path, const std::string &label);

// (SL6) a game save loaded from the Load page: its PC copy at once, else the restart (the window's loop starts it)
void game_save_load(menu::Menu *mp, int pg, const SaveRow &r)
{
    std::string what = row_what(r);
    // (a copy is loaded at the game's safe point, as a PC save; a pause that had to hold at the V-blank instead, where no
    // PC save loads, takes the restart; one not held yet says to try again in a moment, as a PC save's load does)
    if (!r.copy.empty() && latch_hold_state() != HOLD_VBLANK) {
        snap_ask(mp, pg, SNAP_LOAD, r.copy, what);
        if (g_sl.pending == SNAP_LOAD) { g_sl.copy_dev = r.dev; g_sl.copy_name = r.name; }
        return;
    }
    if (g_sl.pending || g_sl.reloading) { mp->status = "Wait: the last one is still going"; return; }
    g_sl.reload_go = true;
    g_sl.reload_dev = r.dev;
    g_sl.reload_name = r.name;
    g_sl.what = what;
    g_sl.page = pg;
    mp->status = "Loading...";
}
std::string game_save_line(const SaveRow &r)
{
    return r.copy.empty() ? "Unsaved progress is lost. The game restarts to load it (a short black screen)" : "Unsaved progress is lost";
}

// a save to PATH (empty: a new one) or a load from it, asked of the game thread; its outcome comes to the window's loop
void snap_ask(menu::Menu *mp, int pg, int what, std::string path, const std::string &label)
{
    if (g_sl.pending || g_sl.reloading) { mp->status = "Wait: the last one is still going"; return; }
    if (latch_hold_state() != HOLD_SAFE) {
        mp->status = "The game hasn't stopped at a point it can be saved yet: try again in a moment";
        return;
    }
    g_sl.copy_dev = -1;                             // (a game save's copy: game_save_load marks it after this)
    if (what == SNAP_SAVE && path.empty()) path = new_save_path();
    if (path.empty()) { mp->status = "No save folder"; return; }
    (what == SNAP_SAVE ? snap_save_path : snap_load_path) = path;
    g_sl.pending = what;
    g_sl.page = pg;
    g_sl.what = label;
    mp->status = what == SNAP_SAVE ? "Saving..." : "Loading...";
    latch_hold_do(what);
}

void save_page_fill(menu::Menu *mp, int pg, bool saving)
{
    save_lists_scan();
    menu::Page &P = mp->pages[pg];
    P.items.clear();
    if (saving) {
        menu::Item it;
        it.label = "New save";
        it.value = [] { return std::string("PC save"); };
        it.change = [mp, pg](int d) { if (d == 0) snap_ask(mp, pg, SNAP_SAVE, "", "a new PC save"); };
        it.enter_only = true;
        it.note = "New save adds one at the top; choosing a save writes over it (asks first)";
        P.items.push_back(it);
    }
    for (const SaveRow &r : g_sl.rows) {
        menu::Item it;
        it.icon = r.dev < 0 ? menu::ICON_PC : r.dev == saves::DEV_INTERNAL ? menu::ICON_INTERNAL : menu::ICON_CART;
        it.label = r.i.leader.empty() ? (r.dev < 0 ? std::string("PC save") : r.name) : r.i.leader;
        it.mid = !r.i.detail.empty() ? r.i.detail : r.i.place;
        std::string pt = play_time(r.i.play_seconds), path = r.i.path, what = row_what(r);
        it.value = [pt] { return pt; };
        it.enter_only = true;
        it.note = row_note(r);
        if (r.dev < 0)
            it.erase = [mp, pg, path, saving] {
                mp->ask("Erase this PC save?", "It moves to the folder pc/deleted", [mp, pg, path, saving] {
                    std::error_code ec;
                    std::filesystem::path p = std::filesystem::u8path(path), d = p.parent_path() / "deleted";
                    std::filesystem::create_directories(d, ec);
                    std::filesystem::rename(p, d / p.filename(), ec);
                    save_page_fill(mp, pg, saving);
                    mp->status = ec ? "It could not be moved: " + ec.message() : std::string("Erased (in pc/deleted)");
                });
            };
        else it.erase = [mp] { mp->status = "The game's own saves are erased in the game's own save menu"; };
        if (saving) {
            if (r.dev < 0)
                it.change = [mp, pg, path, what](int d) {
                    if (d == 0) mp->ask("Write over this save?", "The save there is replaced", [mp, pg, path, what] { snap_ask(mp, pg, SNAP_SAVE, path, what); });
                };
            else {
                it.enabled = [] { return false; };
                it.note += " (the game's own: saved in the game)";
            }
        } else if (r.dev < 0 && r.i.readable) {
            it.change = [mp, pg, path, what](int d) {
                if (d == 0) mp->ask("Load this save?", "Unsaved progress is lost", [mp, pg, path, what] { snap_ask(mp, pg, SNAP_LOAD, path, what); });
            };
        } else if (r.dev < 0) {
            std::string why = r.i.why.empty() ? std::string("it can't be loaded") : r.i.why;
            it.change = [mp, pg, why](int d) {             // (SL3 A) the game's newest save offered in its place
                if (d != 0) return;
                const SaveRow *g = newest_game_save();
                if (!g) { mp->status = "This save can't be loaded (" + why + "). The game has no save of its own"; return; }
                SaveRow gr = *g;
                mp->ask("Load the game's newest save instead?",
                        row_what(gr) + " (" + dev_name(gr.dev) + ")", [mp, pg, gr] { game_save_load(mp, pg, gr); });
                mp->status = "This save can't be loaded (" + why + ")";
            };
        } else {
            SaveRow gr = r;                                 // (SL6) the game's own: its PC copy, or the restart
            it.change = [mp, pg, gr](int d) {
                if (d == 0) mp->ask("Load this save?", game_save_line(gr), [mp, pg, gr] { game_save_load(mp, pg, gr); });
            };
        }
        P.items.push_back(it);
    }
    if (P.items.empty()) {
        menu::Item it;
        it.label = "No saves yet";
        it.enabled = [] { return false; };
        P.items.push_back(it);
    }
    if (P.sel >= (int)P.items.size()) P.sel = (int)P.items.size() - 1;
}

struct MenuCtx {
    SDL_Window *win = nullptr;
    SDL_GPUDevice *dev = nullptr;
    std::function<void(const char *)> relock;
    bool *quit = nullptr;
};

std::string onoff(bool v) { return v ? "On" : "Off"; }
int step(int v, int d, int lo, int hi) { return std::clamp(v + d, lo, hi); }
int cycle(int v, int d, int n) { return ((v + (d == 0 ? 1 : d)) % n + n) % n; }

// ---- (18 Dec 2026, the owner's DC-PC "A)") Menu > Game > Difficulty: Difficulty Config's page, only in an install with the item on
// (DIFFICULTY_CONFIG). The Saturn page's rows, names and steps (SF3Sync decomp/s3/x018.c, its Difficulty page; the words from its
// config_page_text.h, gen/menu_switches_gen.h DCFG_WORDS). The values are the game's own, as on the Saturn: event flag bytes
// 0x1FB-0x1FF (config_page.h CFG_FB_DC1-5) and, for the AI row, the difficulty flags 0x11C / 0x11D. The page reads them as it draws
// (a new game or a save from before: all 0, the defaults) and writes them at each change while the menu holds the game, so the
// next save keeps them (the flags are saved whole) and X012 applies them to the enemies set up after (x012_dcfg: the decomp's
// PLATFORM_PC arm, called while DIFFICULTY_CONFIG is on and the AI row is Custom)
const u32 DC_FLAGS = 0x06030FA0;                // X002's event flag array (config_page.h CFG_FLAGS)
const u32 DC_CUSTOM_AT = DC_FLAGS + 0x1FF;      // the AI row's Custom: bit 3 of flag byte 0x1FF (CFG_DC_CUSTOM)
const u8 DC_CUSTOM = 8;
enum { DC_AI, DC_ALL, DC_FIELD };
struct DcRow { int kind, byte, shift, width, def; };
// each row's place (config_page.h CFG_F_DC_*): the AI row's two flags (0x11C bit 4, 0x11D bit 5 of flag byte 0x23); a percent or points
// field holds its value XOR its default (5: 0 % or 0), a regen field its points (its default 0); All Stats has no value of its own
// (left / right step the five percent rows by one, its knob back in the middle; bits 4-5 of 0x1FF are never written, and bit 7,
// flag 0xFFF, must stay clear: no row writes it)
const DcRow DC_ROWS[11] = {
    {DC_AI, 0x023, 4, 2, 0}, {DC_ALL, 0, 0, 0, 1},
    {DC_FIELD, 0x1FB, 0, 4, 5}, {DC_FIELD, 0x1FB, 4, 4, 5},    // HP, MP
    {DC_FIELD, 0x1FC, 0, 4, 5}, {DC_FIELD, 0x1FC, 4, 4, 5},    // Attack, Defence
    {DC_FIELD, 0x1FD, 0, 4, 5}, {DC_FIELD, 0x1FD, 4, 4, 5},    // Agility, Luck
    {DC_FIELD, 0x1FE, 0, 4, 5}, {DC_FIELD, 0x1FE, 4, 3, 0},    // Move, HP Regen
    {DC_FIELD, 0x1FF, 0, 3, 0}};                                // MP Regen
const int DC_PCT_FIRST = 2, DC_PCT_N = 5;       // the rows All Stats steps: HP, MP, Attack, Defence, Agility

int *opt_ptr(const char *name)
{
    for (int k = 0; k < sf3_opt_count; k++)
        if (!strcmp(sf3_opt_table[k].name, name)) return sf3_opt_table[k].v;
    return nullptr;
}

// the menu's value of row K from the game's bytes: the AI row as the Saturn's options read it (FIX_DIFFICULTY_ORDER: 0x11D is bit 0 of
// the value), Custom over it while its bit is set; a field past the row's last reads as the last (x018_cfg_open)
int dc_get(int k)
{
    const DcRow &r = DC_ROWS[k];
    const int last = DCFG_WORDS[k].n - 1;
    if (r.kind == DC_ALL) return r.def;
    int v = rd8(DC_FLAGS + (u32)r.byte) >> r.shift & ((1 << r.width) - 1);
    if (r.kind == DC_AI) {
        const int *fix = opt_ptr("FIX_DIFFICULTY_ORDER");
        if (fix && *fix) v = (v >> 1 | v << 1) & 3;
        if (rd8(DC_CUSTOM_AT) & DC_CUSTOM) v = 4;
    } else v ^= r.def;
    return std::min(v, last);
}

// row K's value V into the game's bytes (x018_cfg_store): the AI row's Custom is Standard's flags and the Custom bit
void dc_set(int k, int v)
{
    const DcRow &r = DC_ROWS[k];
    int x = v;
    if (r.kind == DC_ALL) return;
    if (r.kind == DC_AI) {
        wr8(DC_CUSTOM_AT, (u8)((rd8(DC_CUSTOM_AT) & ~DC_CUSTOM) | (v == 4 ? DC_CUSTOM : 0)));
        if (v == 4) x = 0;
        const int *fix = opt_ptr("FIX_DIFFICULTY_ORDER");
        if (fix && *fix) x = (x >> 1 | x << 1) & 3;
    } else x ^= r.def;
    const u8 m = (u8)(((1 << r.width) - 1) << r.shift);
    const u32 a = DC_FLAGS + (u32)r.byte;
    wr8(a, (u8)((rd8(a) & ~m) | ((x << r.shift) & m)));
}

// the page's rows: Left / Right one step within the row's values (no wrap, as the Saturn's), Enter as Right; All Stats moves each of
// the five percent rows one step (one already at its end stays). A change waits until the game is held under the menu
void difficulty_page(menu::Menu *mp, std::vector<menu::Item> &rows)
{
    for (int k = 0; k < DCFG_ROW_COUNT && k < 11; k++) {
        menu::Item it;
        it.label = DCFG_WORDS[k].label;
        it.value = [k] { return std::string(DCFG_WORDS[k].names[dc_get(k)]); };
        it.change = [k, mp](int d) {
            if (latch_hold_state() == HOLD_RUNNING) { mp->status = "One moment: the game is pausing. Press again"; return; }
            const int dir = d == 0 ? 1 : d;
            if (DC_ROWS[k].kind == DC_ALL) {
                for (int j = DC_PCT_FIRST; j < DC_PCT_FIRST + DC_PCT_N; j++) {
                    const int nv = dc_get(j) + dir;
                    if (nv >= 0 && nv <= DCFG_WORDS[j].n - 1) dc_set(j, nv);
                }
            } else {
                const int v = dc_get(k), nv = std::clamp(v + dir, 0, DCFG_WORDS[k].n - 1);
                if (nv == v) return;
                dc_set(k, nv);
            }
            printf("sf3pc: menu: Difficulty %s %s: flag bytes 0x1FB-0x1FF %02X %02X %02X %02X %02X, flag byte 0x23 %02X\n", DCFG_WORDS[k].label,
                   DC_ROWS[k].kind == DC_ALL ? (dir < 0 ? "left" : "right") : DCFG_WORDS[k].names[dc_get(k)], rd8(DC_FLAGS + 0x1FB),
                   rd8(DC_FLAGS + 0x1FC), rd8(DC_FLAGS + 0x1FD), rd8(DC_FLAGS + 0x1FE), rd8(DC_FLAGS + 0x1FF), rd8(DC_FLAGS + 0x23));
        };
        it.note = std::string(DCFG_WORDS[k].help) + " Kept in the save";
        rows.push_back(it);
    }
}

void menu_build(menu::Menu &m, MenuCtx c)
{
    using menu::Item;
    m.pages.assign(7, menu::Page());
    m.pages.reserve(64);                       // (the Game folders are added below: the pages stay where they are)
    enum { P_MAIN, P_TEXT, P_DISPLAY, P_SOUND, P_GAME, P_SAVE, P_LOAD };
    m.pages[P_MAIN].title = "Menu";
    m.pages[P_SAVE].title = "Save";
    m.pages[P_LOAD].title = "Load";
    m.pages[P_TEXT].title = "Text";
    m.pages[P_DISPLAY].title = "Display";
    m.pages[P_SOUND].title = "Sound";
    m.pages[P_GAME].title = "Game";
    auto &M = m.pages[P_MAIN].items;
    menu::Menu *mp = &m;
    M.push_back({"Resume", {}, [mp](int d) { if (d == 0) mp->leave(); }, {}, "Back to the game"});
    // (E1) Save and Load: whole-game PC saves, and the game's own saves listed with them
    {
        std::string why;
        bool ok = snap_available(&why);
        std::function<bool()> en = [ok] { return ok; };
        M.push_back({"Save", {}, {}, en, ok ? "Save the whole game as a PC save, even mid-battle. Each save is a new entry" : "PC saves: " + why, P_SAVE});
        // (SL6) Load lists every save, the game's own too: they load here even where PC saves are off (by the restart)
        M.push_back({"Load", {}, {}, {}, ok ? "Load any save: the PC saves and the game's own" : "Load the game's own saves (PC saves: " + why + ")", P_LOAD});
        m.pages[P_SAVE].enter = [mp] { save_page_fill(mp, P_SAVE, true); };
        m.pages[P_LOAD].enter = [mp] { save_page_fill(mp, P_LOAD, false); };
        m.pages[P_SAVE].keys = "Enter: save  Del: erase  Esc: back";
        m.pages[P_LOAD].keys = "Enter: load  Del: erase  Esc: back";
        m.header = [] { SnapInfo i; std::string h; snap_info_now(i, &h); return h; };
    }
    M.push_back({"Text", {}, {}, {}, "The text font", P_TEXT});
    M.push_back({"Display", {}, {}, {}, "Window, resolution, filters", P_DISPLAY});
    M.push_back({"Sound", {}, {}, {}, "The mixer's volumes", P_SOUND});
    M.push_back({"Game", {}, {}, {}, "The game's options that can change during play", P_GAME});
    bool *quit = c.quit;
    M.push_back({"Quit the game", {}, [quit, mp](int d) {
        if (d != 0) return;
        // (14 Dec 2026, R5) the line as it stood before this press: Menu::act clears status before the change runs, so
        // reading status here never saw the first press and the second Enter armed it again
        if (mp->prev_status == "Press Enter again to quit (unsaved progress is lost)") *quit = true;
        else mp->status = "Press Enter again to quit (unsaved progress is lost)";
    }, {}, "Close SF3PC (save in the game first)"});

    auto &T = m.pages[P_TEXT].items;
    T.push_back({"Text Font", [] {
        return std::string(fontpk::style_name(g_set.text_font));
    }, [mp](int d) {
        int want = cycle(g_set.text_font, d, fontpk::STYLES);
        while (want > 2 && !fontpk::has(font_pack_dir(), want)) want = cycle(want, d, fontpk::STYLES);    // (FT3: only with their pictures)
        g_set.text_font = want;
        if (!font_apply(want)) mp->status = "No smooth font in this install (run setup again): the original is drawn";
    }, {}, "SF3 Japanese: the English letters of the Japanese discs"});
    T.push_back({"Menu icons", [] { return std::string(g_set.text_icons ? "Smooth" : "Original"); }, [](int d) {
        g_set.text_icons = cycle(g_set.text_icons, d, 2);
        iconpk::set_on(g_set.text_icons != 0);
        if (g_set.text_icons) g_hd.on = true;
    }, {}, "Shop, church, battle and HQ icons: Smooth as the text, or Original (the Saturn's)"});

    auto &D = m.pages[P_DISPLAY].items;
    auto rel = c.relock;
    SDL_Window *win = c.win;
    SDL_GPUDevice *dev = c.dev;
    D.push_back({"Window Mode", [] { static const char *n[3] = {"Windowed", "Borderless", "Fullscreen"}; return std::string(n[g_set.mode]); },
                 [win, rel](int d) { g_set.mode = cycle(g_set.mode, d, 3); apply_mode(win, g_set.mode); rel(MODE_NAMES[g_set.mode]); },
                 {}, "F11 or Alt+Enter too"});
    D.push_back({"Internal Resolution", [] { return std::to_string(g_set.scale) + "x"; },
                 [](int d) { g_set.scale = d == 0 ? g_set.scale % 8 + 1 : step(g_set.scale, d, 1, 8); }, {},
                 "How finely the 3D and the sprites are drawn (F2, Ctrl+1..8)"});
    D.push_back({"Output Scaling", [] { static const char *n[3] = {"Integer", "Fit", "Stretch"}; return std::string(n[g_set.scaling]); },
                 [](int d) { g_set.scaling = cycle(g_set.scaling, d, 3); }, {}, "F3"});
    D.push_back({"Output Filter", [] { static const char *n[3] = {"Sharp pixels", "Sharp bilinear", "Smooth"}; return std::string(n[g_set.filter]); },
                 [](int d) { g_set.filter = cycle(g_set.filter, d, 3); }, {}, "F4"});
    D.push_back({"CRT Shader", [] { return onoff(g_set.crt > 0); }, [](int) { g_set.crt = g_set.crt > 0 ? 0 : g_set.crt_level; }, {}, "F5"});
    D.push_back({"CRT Strength", [] { return std::to_string((int)std::lround(g_set.crt_level * 100)) + "%"; },
                 [](int d) {
                     g_set.crt_level = std::clamp(g_set.crt_level + (d < 0 ? -0.1f : 0.1f), 0.1f, 1.0f);
                     if (g_set.crt > 0) g_set.crt = g_set.crt_level;
                 }, {}, "F6 / F7"});
    D.push_back({"Mesh as Transparency", [] { return onoff(g_set.mesh); }, [](int) { g_set.mesh = !g_set.mesh; }, {},
                 "Off: mesh shadows and effects as the Saturn's dots (F8)"});
    D.push_back({"Sprite outlines", [] { static const char *n[3] = {"Original", "Light", "Smooth"}; return std::string(n[std::clamp(g_set.spr_outl, 0, 2)]); },
                 [](int d) {
                     g_set.spr_outl = cycle(g_set.spr_outl, d, 3);
                     sproutl::set_on(g_set.spr_outl != 0);
                     if (g_set.spr_outl) g_hd.on = true;
                 }, {}, "Outlines the character sprites and their round shadows, at 2x resolution and up"});
    D.push_back({"Texture Filtering", [] { return std::string(g_set.tex ? "Bilinear" : "Off"); }, [](int) { g_set.tex = !g_set.tex; }, {},
                 "Smooths the 3D and the backgrounds (F9)"});
    D.push_back({"VSync", [] { return onoff(g_set.vsync); },
                 [win, dev, rel](int) { g_set.vsync = !g_set.vsync; apply_vsync(dev, win, g_set.vsync); rel("vsync"); }, {}, "F10"});
    D.push_back({"Film upscaling", [] { static const char *n[3] = {"Off", "Bicubic", "Sharp"}; return std::string(n[std::clamp(g_set.film_scaler, 0, 2)]); },
                 [](int d) { g_set.film_scaler = cycle(g_set.film_scaler, d, 3); }, {},
                 "Upscales the films: Bicubic is smooth, Sharp keeps edges crisp (Shift+F4)"});
    // (26 Dec 2026) the graphics driver, from the next start (gpu_open checks it and may take the other one for a run)
    D.push_back({"Graphics Driver", [] {
                     static const char *lab[3] = {"Automatic", "Direct3D 12", "Vulkan"};
                     int k = g_set.driver == "direct3d12" ? 1 : g_set.driver == "vulkan" ? 2 : 0;
                     std::string now = g_gpu_now == "direct3d12" ? "Direct3D 12" : g_gpu_now == "vulkan" ? "Vulkan" : g_gpu_now;
                     return std::string(lab[k]) + (k == 0 || now != lab[k] ? " (" + now + " now)" : "");
                 },
                 [mp](int d) {
                     static const char *val[3] = {"", "direct3d12", "vulkan"};
                     int k = g_set.driver == "direct3d12" ? 1 : g_set.driver == "vulkan" ? 2 : 0;
                     g_set.driver = val[cycle(k, d, 3)];
                     mp->status = "The graphics driver changes when the game starts again";
                 }, {},
                 g_gpu_why.empty() ? std::string("From the next start. Automatic: Direct3D 12 on an NVIDIA card, Vulkan on any other. "
                                                 "Each start checks the driver with a test picture and takes the other one if the "
                                                 "picture comes out wrong")
                                   : "This run: " + g_gpu_why + ", so " + g_gpu_now + " was taken. From the next start"});

    auto &S = m.pages[P_SOUND].items;
    // the rows' order and words; k is the volume's index (sound.cpp: master, music, sfx, voice, films, menu, battle)
    static const struct { int k; const char *name, *note; } vn[7] = {
        {0, "Master Volume", "Everything. \x83\x84: 5% a step"},
        {1, "Music Volume", "Music and jingles. \x83\x84: 5% a step"},
        {5, "Menu Volume", "The cursor, choosing, refusals, windows and the message click. \x83\x84: 5% a step"},
        {6, "Battle Sounds Volume", "Battles: the map's and the combat scenes' sounds. \x83\x84: 5% a step"},
        {2, "Town/Field Volume", "Towns and the field: doors, chests, footsteps. \x83\x84: 5% a step"},
        {3, "Voice Volume", "\x83\x84: 5% a step"},
        {4, "Film Volume", "The films' sound. \x83\x84: 5% a step"}};
    for (const auto &r : vn) {
        int k = r.k;
        S.push_back({r.name, [k] { return std::to_string(g_set.vol[k]) + "%"; },
                     [k](int d) { g_set.vol[k] = step(g_set.vol[k], d == 0 ? 5 : d * 5, 0, 100); sound_set_volume(k, g_set.vol[k]); },
                     {}, r.note});
    }

    // (11 Dec 2026, the owner: "every active switch that can be adjusted within gameplay safely, ... prompting the player to save
    // and reload if the changes require a reload") the Game page: one page per Builder folder (gen/menu_switches_gen.h, made by
    // m3/build.py from rt_classes.json and the SF3Sync catalog), each switch of class Live or On load this build lets change
    // (not one it keeps fixed; a film switch only where the install placed its film: the build's value on). Live changes apply
    // at once; an On load change sets the menu's reload reminder. For this session only (the launcher's profile keeps its own)
    struct Opt { int *v; int def; const char *cls; };
    auto find_opt = [](const char *name, Opt &o) {
        for (int k = 0; k < sf3_opt_count; k++)
            if (!strcmp(sf3_opt_table[k].name, name)) { o = {sf3_opt_table[k].v, sf3_opt_table[k].def, sf3_opt_class[k]}; return true; }
        return false;
    };
    std::vector<std::string> page_names;
    std::vector<int> page_of;
    for (int r = 0; r < MENU_SWITCH_COUNT; r++) {
        const MenuSwitch &w = MENU_SWITCH_TABLE[r];
        Opt o;
        if (!find_opt(w.name, o) || sf3_opt_is_fixed(w.name)) continue;
        if (!strncmp(w.name, "FILM_", 5) && !o.def) continue;
        Opt need;
        if (*w.needs && find_opt(w.needs, need) && !*need.v) continue;      // (a Config row whose feature this install leaves out)
        std::string pg = w.page;
        auto it = std::find(page_names.begin(), page_names.end(), pg);
        int pi;
        if (it == page_names.end()) {
            pi = (int)m.pages.size();
            m.pages.emplace_back();
            m.pages[pi].title = pg;
            page_names.push_back(pg);
            page_of.push_back(pi);
        } else pi = page_of[it - page_names.begin()];
        // the values: the catalog's names (0 is Off when the catalog names only the others), else Off / On, else 0..the most seen
        std::vector<std::pair<int, std::string>> vals;
        for (std::string rest = w.values; !rest.empty();) {
            size_t bar = rest.find('|'), eq = rest.find('=');
            std::string one = rest.substr(0, bar);
            if (eq != std::string::npos && eq < one.size()) vals.push_back({atoi(one.substr(0, eq).c_str()), one.substr(eq + 1)});
            rest = bar == std::string::npos ? "" : rest.substr(bar + 1);
        }
        if (!vals.empty() && std::none_of(vals.begin(), vals.end(), [](auto &q) { return q.first == 0; })) vals.insert(vals.begin(), {0, "Off"});
        int hi = std::max({1, o.def, *o.v});
        if (vals.empty()) {
            if (hi == 1) vals = {{0, "Off"}, {1, "On"}};
            else for (int k = 0; k <= hi; k++) vals.push_back({k, std::to_string(k)});
        }
        bool on_load = !strcmp(w.cls, "On load");
        std::string name = w.name;
        int *v = o.v;
        m.pages[pi].items.push_back({w.label, [v, vals] {
            for (auto &q : vals) if (q.first == *v) return q.second;
            return std::to_string(*v);
        }, [v, vals, name, mp, on_load](int d) {
            int at = 0;
            for (int k = 0; k < (int)vals.size(); k++) if (vals[k].first == *v) at = k;
            int n = (int)vals.size();
            at = d < 0 ? (at + n - 1) % n : (at + 1) % n;
            switch_set_live(v, vals[at].first);
            printf("sf3pc: menu: %s = %d\n", name.c_str(), *v);
            if (on_load) { mp->reload_needed = true; mp->status = "Applies after a reload: save, then load the save"; }
        }, {}, on_load ? "Applies after a reload: save, then load the save. This session only" : "Applies at once. This session only"});
    }
    auto &G = m.pages[P_GAME].items;
    for (size_t k = 0; k < page_names.size(); k++)
        G.push_back({page_names[k], [mp, pi = page_of[k]] { return std::to_string(mp->pages[pi].items.size()); }, {}, {},
                     "Settings that can change during play, for this session only", page_of[k]});
    // (18 Dec 2026, DC-PC A) the Difficulty page, after the folders: only with Difficulty Config on (the install's switches; a program
    // made from an export without the page's words has none)
    if (const int *dc = opt_ptr("DIFFICULTY_CONFIG"); dc && *dc && DCFG_ROW_COUNT == 11) {
        const int pi = (int)m.pages.size();
        m.pages.emplace_back();
        m.pages[pi].title = "Difficulty";
        difficulty_page(mp, m.pages[pi].items);
        m.pages[P_GAME].items.push_back({"Difficulty", [mp, pi] { return std::to_string(mp->pages[pi].items.size()); }, {}, {},
                     "Enemy AI and stats (Difficulty Config), kept in the save", pi});
    }
    if (G.empty()) G.push_back({"(none in this program)", {}, {}, [] { return false; }, ""});
}

}  // namespace

// TEST (P25/P26): main.cpp's headless run with --interp-test (interp_test_run above)
bool frontend_interp_test_on(void) { return interp_test_on(); }
int frontend_interp_test(void *(*start_game)(void)) { return interp_test_run(start_game); }

int frontend_run(const char *disc, void *(*start_game)(void))
{
    (void)disc;
    std::string dir = exe_dir();
    std::string cfg = g_cl.config.empty() ? dir + "sf3pc.ini" : g_cl.config;
    std::string imap = g_cl.input_map.empty() ? dir + "input.ini" : g_cl.input_map;
    if (!g_cl.vpad.empty()) SDL_SetHint(SDL_HINT_JOYSTICK_ALLOW_BACKGROUND_EVENTS, "1");
    if (!SDL_Init(SDL_INIT_VIDEO | SDL_INIT_GAMEPAD)) { fprintf(stderr, "sf3pc: SDL_Init: %s\n", SDL_GetError()); return 1; }
    ini_defaults(cfg);
    load_settings(cfg);
    std::string log;
    InputMap *imp = input_load(imap, log);
    if (!g_cl.vpad.empty()) {
        std::string err;
        if (!vpad_load(g_cl.vpad, err)) { fprintf(stderr, "sf3pc: %s\n", err.c_str()); return 1; }
    }
    GpuRenderer g;
    std::string err;
    bool gpu_ok = gpu_open(g, g_set.driver, g_set.scale, err);
    if (!g_gpu_box.empty()) {          // (26 Dec 2026) no driver drew the check's frame right, or none started: said in plain words
        printf("sf3pc: the message shown: %s\n", g_gpu_box.c_str());
        if (!g_no_boxes)
            SDL_ShowSimpleMessageBox(g_gpu_box_stop ? SDL_MESSAGEBOX_ERROR : SDL_MESSAGEBOX_WARNING, "SF3PC", g_gpu_box.c_str(), nullptr);
    }
    if (!gpu_ok) {
        fprintf(stderr, "sf3pc: no graphics driver started: %s\n", err.c_str());
        return 1;
    }
    SDL_GPUDevice *dev = g.device();
    if (!g.init_present(SDL_GPU_TEXTUREFORMAT_R8G8B8A8_UNORM)) { fprintf(stderr, "sf3pc: present pipeline failed\n"); return 1; }
    // the window is made hidden and shown only after a first frame went through every pipeline (warm_up)
    SDL_Window *win = SDL_CreateWindow("SF3PC", g_set.w, g_set.h,
                                       SDL_WINDOW_RESIZABLE | SDL_WINDOW_HIGH_PIXEL_DENSITY | SDL_WINDOW_HIDDEN);
    if (!win || !SDL_ClaimWindowForGPUDevice(dev, win)) { fprintf(stderr, "sf3pc: window: %s\n", SDL_GetError()); return 1; }
    apply_vsync(dev, win, g_set.vsync);
    window_icon(win);
    double warm_ms = warm_up(g, dev, win, g_set.scale);
    SDL_ShowWindow(win);
    if (g_set.mode != MODE_WINDOWED) apply_mode(win, g_set.mode);
    printf("sf3pc: GPU warm-up %.0f ms before the window showed\n", warm_ms);
    window_to_front(win);
    float refresh = 0;
    int lock_k = 0;                                     // display lock: refreshes per game frame (0: own clock)
    auto relock = [&](const char *why) {
        lock_k = g_set.vsync && g_set.pacing ? lock_ratio(win, &refresh) : 0;
        if (!g_set.vsync || !g_set.pacing) lock_ratio(win, &refresh);
        g_ctl.display_lock = lock_k > 0;
        g_ctl.rate_ratio = lock_k ? (float)(refresh / lock_k * sched_frame_seconds()) : 1.0f;
        printf("sf3pc: presentation (%s): display %.2f Hz, %s\n", why, refresh,
               lock_k ? fmt("locked, one game frame per %d refresh%s (the game's wall-clock rate %.2f%% %s)", lock_k,
                            lock_k > 1 ? "es" : "", std::fabs(refresh / lock_k * sched_frame_seconds() - 1) * 100,
                            refresh / lock_k * sched_frame_seconds() >= 1 ? "faster" : "slower").c_str()
                      : "the game's own clock");
    };
    relock("start");
    if (g_set.frame_rate > 30) {
        if (!g_set.sgl_enhanced) printf("sf3pc: frame_rate %d needs sgl_enhanced = 1: the game's own rate is drawn\n", g_set.frame_rate);
        else {
            int per = g_set.frame_rate / 60;
            printf("sf3pc: frame rate %d: %d refresh%s drawn for each game V-blank, between the game's pictures%s\n", g_set.frame_rate, per, per > 1 ? "es" : "",
                   lock_k && lock_k < per ? fmt(" (the display shows %d: drawn at its rate)", lock_k).c_str() : "");
        }
    }
    if (!g_cl.interp_log.empty()) {
        g_ip.log = fopen(g_cl.interp_log.c_str(), "w");
        if (!g_ip.log) { fprintf(stderr, "sf3pc: --interp-log: cannot write %s\n", g_cl.interp_log.c_str()); return 1; }
    }
    g_ctl.window_sync = g_cl.window_sync != 0;
    std::string shots = g_set.shots.empty() ? dir + "screenshots" : g_set.shots;
    FILE *flog = nullptr;
    if (!g_cl.frame_log.empty()) {
        flog = fopen(g_cl.frame_log.c_str(), "w");
        if (flog) fprintf(flog, "frame,game_frame,pad,vdp1_change,skipped,work_ms,sleep_ms,setup_ms,frame_gpu_ms,interval_ms,"
                                "acquire_ms,scale,out_w,out_h,commands,lock,refresh_hz,repeats,wake_ms,poll_ms,take_ms,"
                                "submit_ms,fence_ms\n");
    }
    printf("sf3pc: window: %s, settings %s, pad mapping %s\n%s", g.driver_name(), cfg.c_str(), imap.c_str(), log.c_str());
    log.clear();
    printf("%s", HOTKEYS);
    g_ctl.pacing = g_set.pacing;
    thread_priority_raise("window");
    if (!g_cl.scene_check.empty()) {
        g_scene.chk = fopen(g_cl.scene_check.c_str(), "w");
        if (!g_scene.chk) { fprintf(stderr, "sf3pc: --scene-check: cannot write %s\n", g_cl.scene_check.c_str()); return 1; }
    }
    { void sglnat_set_ini(int); sglnat_set_ini(g_set.sgl_native ? 1 : 0); }       // (a command line --sgl-native wins)
    { void sglbuf_set_ini(int); sglbuf_set_ini(g_set.sgl_limits ? 1 : 0); }       // (a command line --sgl-limits wins)
    if (!g_cl.enh_check.empty()) {
        g_enh.chk = fopen(g_cl.enh_check.c_str(), "w");
        if (!g_enh.chk) { fprintf(stderr, "sf3pc: --sgl-enhanced-check: cannot write %s\n", g_cl.enh_check.c_str()); return 1; }
    }
    if (!g_cl.enh_cmp.empty()) {        // SG4c: --enh-compare MODE FILE
        const std::string &m = g_cl.enh_cmp;
        if (getenv("SF3PC_HDX_DOTS")) g_cmp.dots = fopen(getenv("SF3PC_HDX_DOTS"), "w");
        g_cmp.persp = m == "persp" || m == "all"; g_cmp.c24 = m == "color24" || m == "all"; g_cmp.hd = m == "hd" || m == "all";
        g_cmp.hdx = m == "hdx";
        if (!g_cmp.persp && !g_cmp.c24 && !g_cmp.hd && !g_cmp.hdx) { fprintf(stderr, "sf3pc: --enh-compare MODE: persp, color24, hd, hdx or all\n"); return 1; }
        g_cmp.f = fopen(g_cl.enh_cmp_file.c_str(), "w");
        if (!g_cmp.f) { fprintf(stderr, "sf3pc: --enh-compare: cannot write %s\n", g_cl.enh_cmp_file.c_str()); return 1; }
    }
    // the HD pack: the enhanced 3D's own texture service (this thread), else texrep.cpp's counting service on the game's thread (SG3b)
    if (!g_set.hd_pack.empty()) {
        {   // SG4d: the window always loads it itself: sprites and menus take HD images as well as the enhanced 3D
            std::string herr;
            if (!g_hd.svc.load_pack(g_set.hd_pack, herr)) { fprintf(stderr, "sf3pc: --hd-pack: %s\n", herr.c_str()); return 1; }
            g_hd.on = true;
            printf("sf3pc: HD texture pack %s: %zu textures\n", g_set.hd_pack.c_str(), g_hd.svc.pack().entries());
        }
    }
    font_apply(g_set.text_font);           // FT2: the smooth font's pack (the window's texture service draws it, as a pack's images)
    iconpk::set_on(g_set.text_icons != 0);  // the smooth menu icons (made from the game's own textures: no files)
    if (g_set.text_icons) g_hd.on = true;
    sproutl::set_on(g_set.spr_outl != 0);   // the character sprites' smooth outlines
    if (g_set.spr_outl) g_hd.on = true;
    g.hd_pool_mb = (uint32_t)g_set.hd_pool_mb;
    GpuRenderer gref;
    if (g_cmp.f && g_cl.hd_pool_mb > 0) {       // SG4d: the same frames from a second renderer with the default 128 MB pool
        if (!gref.init(g.driver_name(), false, err)) { fprintf(stderr, "sf3pc: second renderer: %s\n", err.c_str()); return 1; }
        gref.hd_pool_mb = 128;
        gref.hd_upload_budget_mb = 0;
        g_cmp.ref = &gref;
    }
    const bool enh_test = g_enh.chk || (!g_cl.enh_pics.empty() && g_cl.enh_cmp.empty());
    const bool cmp_test = g_cmp.f != nullptr;
    if ((g_set.sgl_enhanced || enh_test || cmp_test) && !g_set.scene_list) {
        g_set.scene_list = true;
        printf("sf3pc: the enhanced 3D needs the scene list: it is on\n");
    }
    // wideview (2 Dec 2026): with the PC-raised limits a frame may hold more records than VDP1's command area (SGL's 1,506 slots; a view
    // window above 8 blocks): the platform keeps them out of 1ST's data and the texture heap (p0/src/sglbuf.cpp), so VDP1's own list holds only
    // the frame's first ones and the whole frame comes from the scene list's host array (scene_exact.h SGL_CMD_AREA_SLOTS)
    if (g_set.sgl_limits && !g_set.scene_list) {
        g_set.scene_list = true;
        printf("sf3pc: --sgl-limits 1: a frame past VDP1's command area is drawn from the scene list: it is on\n");
    }
    if (g_hd.on) {
        // hdstream: how the pack's images come. The tests that compare pictures (--enh-compare, --sgl-enhanced-check, --enh-pics) and
        // --hd-sync 1 decode each image on the render thread the moment it is first drawn and copy it in without a budget: every
        // frame then has its images, the same each run. Otherwise worker threads decode (streaming: what the frames ask for; preload:
        // the whole pack, or what fits the pool, from the start) and a frame copies in at most hd_upload_budget_mb of ready images;
        // until an image is ready the original texture is drawn.
        bool sync = g_cl.hd_sync > 0 || ((g_cmp.f || enh_test || !g_cl.enh_pics.empty()) && g_cl.hd_sync != 0);
        hd::HdPack &pk = g_hd.svc.pack();
        {   // hdmip: the mip chains are built as the images are decoded; images of a scale below 2 get none (a scale-1 image holds no more than the original does); SF3PC_HD_MIP_MINSCALE=N (test) changes that
            const char *ms = getenv("SF3PC_HD_MIP_MINSCALE");
            pk.set_mipmaps(g_set.hd_mipmaps != 0, ms ? (uint32_t)std::max(1, atoi(ms)) : 2u);
            printf("sf3pc: HD mipmaps %s\n", g_set.hd_mipmaps ? "on" : "off");
        }
        const uint64_t pool = (uint64_t)g_set.hd_pool_mb << 20;
        const bool fits = pk.decoded_bytes() <= pool;
        if (!sync) {
            int hw = (int)std::thread::hardware_concurrency();
            g_hd.threads = g_cl.hd_threads > 0 ? g_cl.hd_threads : std::clamp(hw / 2, 2, 8);      // mostly waiting for the disk: threads cost little CPU
            int pre = g_set.hd_preload < 0 ? (fits ? 1 : 0) : g_set.hd_preload;
            if (pre) pk.set_cache_bytes((size_t)std::max<uint64_t>(256u << 20, pool + (16u << 20)));
            pk.start_workers(g_hd.threads);
            g_hd.async = true;
            g.hd_upload_budget_mb = g_cl.hd_budget_mb >= 0 ? (uint32_t)g_cl.hd_budget_mb : 16;
            size_t q = pre ? pk.preload(pool) : 0;
            printf("sf3pc: HD pack: %d decoder threads, %s (%zu images queued; pack %.1f MB decoded, pool %u MB), %u MB a frame copied in\n",
                   g_hd.threads, pre ? "preload" : "streaming", q, (double)pk.decoded_bytes() / 1048576.0, (unsigned)g_set.hd_pool_mb,
                   g.hd_upload_budget_mb);
        } else {
            g.hd_upload_budget_mb = 0;
            printf("sf3pc: HD pack: images decoded on the render thread when first drawn (deterministic), no upload budget\n");
        }
    }
    if (g_set.sgl_enhanced || enh_test || cmp_test) enh::enhanced_set(true);        // the float front end runs at each frame's close
    sgltap_enable();      // the SGL tap (p0/src/sgltap.cpp) feeds the scene list, and (r23) tells the renderer which commands are SGL's 3D output
    if (interp_wanted()) sgltap_look_on();      // (R7) the camera the game set, for the in-between pictures (interp.cpp)
    if (g_set.scene_list) printf("sf3pc: the 3D from the SGL-level scene list (%s)\n", g_set.sgl_enhanced ? "the float polygons: sgl_enhanced" : "the exact back end");
    latch_install();
    g_fe_finish = on_finish;
    // crash logs (a fatal stop): SDL's per-user folder (%APPDATA%\SF3Sync\SF3PC on Windows, the default save folder's
    // parent; SDL creates it), else next to the program; a portable install: its logs folder
    {
        std::string pd = portable_dir();
        char *pp = pd.empty() ? SDL_GetPrefPath("SF3Sync", "SF3PC") : nullptr;
        std::string cd = !pd.empty() ? pd + "logs\\" : pp ? pp : dir;
        if (!pd.empty()) SDL_CreateDirectory(cd.c_str());
        if (pp) SDL_free(pp);
        snprintf(g_fe_crash_dir, sizeof g_fe_crash_dir, "%s", cd.c_str());
    }
    g_main_tid = plat_thread_id();
    g_win = win;
    g_fe_fatal = on_fatal;
    void *game = start_game();
    if (!game) { fprintf(stderr, "sf3pc: no game thread\n"); return 1; }

    SDL_GPUTexture *target = nullptr;
    uint32_t tw = 0, th = 0;
    FrameOut *cur = nullptr;
    bool quit = false, redraw = false, rerender = false, want_shot = false, finishing = false, hidden = false;
    size_t next_shot = 0;
    FrameInfo fi;
    double render_ms = 0;
    Uint64 last_new = 0, last_title = 0, fps_t0 = SDL_GetPerformanceCounter();
    u32 fps_f0 = 0, last_drawn = 0, repeats = 0, presents = 0;
    int sub_cur = 0, sub_pending = 0;       // SG8: the refresh within the frame's V-blank, and those still to draw (not display-locked)
    u32 shot_frame = ~0u;                   // the frame a screenshot was asked for (every refresh of it is taken when interpolating)
    double fps = 0;
    const double freq = (double)SDL_GetPerformanceFrequency();
    // the options menu (Escape, or the pad's Back when it presses no Saturn button): the game paused while it is open
    menu::Menu mnu;
    {
        MenuCtx mc;
        mc.win = win; mc.dev = dev; mc.relock = [&](const char *why) { relock(why); }; mc.quit = &quit;
        menu_build(mnu, mc);
        std::string dirm = font_pack_dir(), merr;
        if (dirm.empty() || !menu::font_load(dirm, merr))
            printf("sf3pc: options menu: %s: its rows are drawn without text\n", dirm.empty() ? "no install folder" : merr.c_str());
    }
    bool menu_dirty = false, menu_paused_before = false;
    int menu_test = 0;                      // TEST --menu-at: 1 opened, its keys going; 3 a screenshot asked; 2 taken (the program ends)
    std::vector<std::string> menu_keyq;     // TEST --menu-at: the keys still to press
    std::vector<uint32_t> menu_img;
    auto menu_open = [&] {
        if (mnu.is_open() || g_sl.reloading) return;   // (SL6: not while the restart that loads a game save runs)
        menu_paused_before = g_ctl.paused;
        g_ctl.paused = true;
        mnu.open();
        pad_set_live(0, 0);
        menu_dirty = redraw = rerender = true;
    };
    auto menu_close = [&] {
        mnu.close();
        g_ctl.paused = menu_paused_before;
        latch_wake();
        menu_dirty = redraw = rerender = true;
        if (!g_cl.no_save) save_settings(cfg, win);    // (the menu's choices are kept at once, whatever save_on_exit says; not with
                                                       // --no-save: 13 Dec 2026, review)
    };
    auto menu_act = [&](menu::Action a) {
        if (!mnu.act(a)) menu_close();
        menu_dirty = redraw = rerender = true;
    };
    while (!quit) {
        if (g_fatal_pending) { g_fatal_taken = true; fatal_box(win); }
        if (g_sl.pending) {                             // (PC saves) the game thread's outcome
            int r = latch_hold_outcome();
            if (r >= 0) {
                int pg = g_sl.page;
                g_sl.pending = 0;
                if (r == SNAP_SAVED) {
                    printf("sf3pc: PC save made: %s (%s)\n", snap_save_path.c_str(), g_sl.what.c_str());
                    if (mnu.is_open() && pg >= 0) { save_page_fill(&mnu, pg, true); mnu.pages[pg].sel = 1; }
                    mnu.status = "Saved";
                } else if (r == SNAP_LOADED) {
                    printf("sf3pc: PC save loaded: %s (%s)\n", snap_load_path.c_str(), g_sl.what.c_str());
                    g_ip.A.reset(); g_ip.B.reset(); g_ip.pair = false; g_ip.ip = enh::Interpolator();   // (no pair across the load)
                    if (mnu.is_open()) menu_close();
                } else if (r == SNAP_LOAD_FAILED && g_sl.copy_dev >= 0) {
                    // (SL6) a game save's PC copy that didn't load (refused before anything was replaced): the save
                    // loads by the restart instead
                    printf("sf3pc: the PC copy of game save %s didn't load (%s): the restart instead\n", g_sl.copy_name.c_str(), snap_error.c_str());
                    g_sl.reload_go = true;
                    g_sl.reload_dev = g_sl.copy_dev;
                    g_sl.reload_name = g_sl.copy_name;
                } else {
                    printf("sf3pc: PC %s failed: %s\n", r == SNAP_SAVE_FAILED ? "save" : "load", snap_error.c_str());
                    mnu.status = std::string(r == SNAP_SAVE_FAILED ? "The save failed: " : "The load failed: ") + snap_error;
                }
                g_sl.copy_dev = -1;
                menu_dirty = redraw = rerender = true;
            }
        }
        if (g_sl.reload_go) {                           // (SL6) the restart that loads a game save: started, the menu closed
            g_sl.reload_go = false;
            char nm[12] = {};
            memcpy(nm, g_sl.reload_name.data(), std::min<size_t>(11, g_sl.reload_name.size()));
            std::string why;
            if (!gamecopy_reload_start(g_sl.reload_dev, nm, &why)) mnu.status = "The save can't be loaded: " + why;
            else {
                g_sl.reloading = true;
                sound_set_volume(0, 0);                 // (the black screen is silent too)
                if (mnu.is_open()) menu_close();
            }
            menu_dirty = redraw = rerender = true;
        }
        if (g_sl.reloading) {                           // (SL6) its end: the picture back, or the menu saying what happened
            int st = gamecopy_reload_state();
            if (st == RELOAD_DONE || st == RELOAD_FAILED) {
                g_sl.reloading = false;
                sound_set_volume(0, g_set.vol[0]);
                g_ip.A.reset(); g_ip.B.reset(); g_ip.pair = false; g_ip.ip = enh::Interpolator();   // (no pair across the load)
                if (st == RELOAD_DONE) printf("sf3pc: game save loaded by the restart (%s)\n", g_sl.what.c_str());
                else {
                    menu_open();
                    int pg = g_sl.page;
                    if (mnu.is_open() && pg >= 0 && pg < (int)mnu.pages.size()) {
                        mnu.stack.push_back(pg);
                        if (mnu.pages[pg].enter) mnu.pages[pg].enter();
                    }
                    mnu.status = "The save couldn't be loaded: " + gamecopy_reload_message();
                }
                menu_dirty = redraw = rerender = true;
            }
        }
        Uint64 tl0 = SDL_GetPerformanceCounter();
        SDL_Event e;
        while (SDL_PollEvent(&e)) {
            switch (e.type) {
            case SDL_EVENT_QUIT: quit = true; break;
            case SDL_EVENT_GAMEPAD_ADDED: input_gamepad_added(imp, e.gdevice.which, log); printf("sf3pc: %s", log.c_str()); log.clear(); break;
            case SDL_EVENT_GAMEPAD_REMOVED: input_gamepad_removed(imp, e.gdevice.which); break;
            case SDL_EVENT_GAMEPAD_BUTTON_DOWN: {
                int b = e.gbutton.button;
                if (mnu.is_open()) {                    // the menu's buttons: the D-pad, south (confirm), east / Back (back)
                    int a = b == SDL_GAMEPAD_BUTTON_DPAD_UP ? menu::UP : b == SDL_GAMEPAD_BUTTON_DPAD_DOWN ? menu::DOWN :
                            b == SDL_GAMEPAD_BUTTON_DPAD_LEFT ? menu::LEFT : b == SDL_GAMEPAD_BUTTON_DPAD_RIGHT ? menu::RIGHT :
                            b == SDL_GAMEPAD_BUTTON_SOUTH ? menu::OK :
                            b == SDL_GAMEPAD_BUTTON_EAST || b == SDL_GAMEPAD_BUTTON_BACK ? menu::BACK :
                            b == SDL_GAMEPAD_BUTTON_WEST ? menu::ERASE : -1;
                    if (a >= 0) menu_act((menu::Action)a);
                } else if (b == SDL_GAMEPAD_BUTTON_BACK && !input_owns_button(imp, b)) menu_open();
                else input_pad_button_down(imp, b);
                break;
            }
            case SDL_EVENT_WINDOW_PIXEL_SIZE_CHANGED: case SDL_EVENT_WINDOW_EXPOSED: redraw = true; break;
            // nothing to present to: the own clock paces the game until the window shows again. (r2pc O2) Which event and
            // when are logged: the program never minimizes or hides its window, so the line names what the system did
            case SDL_EVENT_WINDOW_MINIMIZED: case SDL_EVENT_WINDOW_HIDDEN: case SDL_EVENT_WINDOW_OCCLUDED:
                if (!hidden)
                    printf("sf3pc: the window %s at %.1f s (frame %u)\n", e.type == SDL_EVENT_WINDOW_MINIMIZED ? "minimized" :
                           e.type == SDL_EVENT_WINDOW_HIDDEN ? "hidden" : "occluded", SDL_GetTicks() / 1000.0, g_handover.newest_frame());
                hidden = true; g_ctl.display_lock = false; g_ctl.rate_ratio = 1.0f; break;
            case SDL_EVENT_WINDOW_RESTORED: case SDL_EVENT_WINDOW_SHOWN:
                if (hidden) { hidden = false; relock(e.type == SDL_EVENT_WINDOW_RESTORED ? "shown again: restored" : "shown again: shown"); }
                redraw = true;
                break;
            case SDL_EVENT_WINDOW_DISPLAY_CHANGED: relock("display changed"); break;
            case SDL_EVENT_KEY_DOWN: {
                SDL_Keycode k = e.key.key;
                SDL_Keymod mod = e.key.mod;
                bool shift = mod & SDL_KMOD_SHIFT, ctrl = mod & SDL_KMOD_CTRL, alt = mod & SDL_KMOD_ALT;
                bool changed = true;
                if (mnu.is_open() && !ctrl && !alt) {     // the menu's keys (arrows, Enter / Space / Z, Esc / Backspace / X)
                    int a = -1;
                    if (k == SDLK_UP) a = menu::UP;
                    else if (k == SDLK_DOWN) a = menu::DOWN;
                    else if (k == SDLK_LEFT) a = menu::LEFT;
                    else if (k == SDLK_RIGHT) a = menu::RIGHT;
                    else if (!e.key.repeat && (k == SDLK_RETURN || k == SDLK_KP_ENTER || k == SDLK_SPACE || k == SDLK_Z)) a = menu::OK;
                    else if (!e.key.repeat && (k == SDLK_ESCAPE || k == SDLK_BACKSPACE || k == SDLK_X)) a = menu::BACK;
                    else if (!e.key.repeat && k == SDLK_DELETE) a = menu::ERASE;
                    if (a >= 0) { menu_act((menu::Action)a); break; }
                }
                if (!ctrl && !alt && !e.key.repeat && !mnu.is_open()) input_key_down(imp, e.key.scancode);
                if (k == SDLK_F1) printf("%s", HOTKEYS), changed = false;
                else if (k == SDLK_F2) g_set.scale = std::clamp(g_set.scale + (shift ? -1 : 1), 1, 8);
                else if (ctrl && k >= SDLK_1 && k <= SDLK_8) g_set.scale = (int)(k - SDLK_1) + 1;
                else if (k == SDLK_F3) g_set.scaling = (g_set.scaling + 1) % 3;
                else if (k == SDLK_F4 && shift) g_set.film_scaler = (g_set.film_scaler + 1) % 3;
                else if (k == SDLK_F4) g_set.filter = (g_set.filter + 1) % 3;
                else if (k == SDLK_F5) g_set.crt = g_set.crt > 0 ? 0 : g_set.crt_level;
                else if (k == SDLK_F6 || k == SDLK_F7) {
                    g_set.crt_level = std::clamp(g_set.crt_level + (k == SDLK_F6 ? -0.1f : 0.1f), 0.1f, 1.0f);
                    if (g_set.crt > 0) g_set.crt = g_set.crt_level;
                } else if (k == SDLK_F8) g_set.mesh = !g_set.mesh;
                else if (k == SDLK_F9) g_set.tex = !g_set.tex;
                else if (k == SDLK_F10) { g_set.vsync = !g_set.vsync; apply_vsync(dev, win, g_set.vsync); relock("vsync"); }
                else if (k == SDLK_F11 || (alt && k == SDLK_RETURN)) { g_set.mode = (g_set.mode + 1) % 3; apply_mode(win, g_set.mode); relock(MODE_NAMES[g_set.mode]); }
                else if (k == SDLK_ESCAPE && !e.key.repeat) { menu_open(); changed = false; }
                else if (k == SDLK_F12) want_shot = true, changed = false;
                else if (k == SDLK_PAUSE || (ctrl && k == SDLK_P)) { g_ctl.paused = !g_ctl.paused; latch_wake(); }
                else changed = false;
                if (changed) redraw = rerender = true;
                if (changed && mnu.is_open()) menu_dirty = true;     // (a hotkey changed what a row shows)
                if (changed) printf("sf3pc: key %s: %dx %s %s CRT %.1f%s%s%s%s %s\n", SDL_GetKeyName(k), g_set.scale,
                                    SCALING_NAMES[g_set.scaling], FILTER_NAMES[g_set.filter], g_set.crt,
                                    g_set.mesh ? " mesh=transparency" : "", g_set.tex ? " texture-filter" : "",
                                    g_set.vsync ? "" : " no-vsync", g_set.film_scaler == 2 ? " film-sharp" : g_set.film_scaler ? " film-bicubic" : "", MODE_NAMES[g_set.mode]);
                break;
            }
            default: break;
            }
        }
        int nk = 0;
        const bool *ks = SDL_GetKeyboardState(&nk);
        g_ctl.fast = SDL_SCANCODE_TAB < nk && ks[SDL_SCANCODE_TAB];
        sound_set_fast(g_ctl.fast);
        vpad_step(g_handover.newest_frame());
        if (quit && mnu.is_open()) menu_close();        // (Quit from the menu: the game thread un-paused to end)
        if (mnu.is_open()) pad_set_live(0, 0);          // (the menu has the keys and the pads: the game sees nothing held)
        else input_frame(imp);
        if (g_cl.menu_at && menu_test == 0 && cur && cur->frame >= g_cl.menu_at) {     // TEST --menu-at
            menu_open();
            std::stringstream ks(g_cl.menu_keys);
            std::string kname;
            while (std::getline(ks, kname, ',')) menu_keyq.push_back(kname);
            printf("sf3pc: --menu-at: the menu at frame %u, keys %s\n", cur->frame, g_cl.menu_keys.c_str());
            menu_test = 1;
        }
        // (the keys one a pass; a PC save or load waited for; the game's thread given time to reach its safe point first)
        static Uint64 menu_key_t = 0;
        if (menu_test == 1 && !g_sl.pending && !g_sl.reload_go && !g_sl.reloading && SDL_GetTicks() >= menu_key_t) {
            if (menu_keyq.empty()) { want_shot = true; menu_test = 3; redraw = rerender = menu_dirty = true; }
            else {
                static const char *AN[7] = {"up", "down", "left", "right", "ok", "back", "erase"};
                std::string kname = menu_keyq.front();
                menu_keyq.erase(menu_keyq.begin());
                for (int k = 0; k < 7; k++) if (kname == AN[k] && mnu.is_open()) menu_act((menu::Action)k);
                if (kname == "menu" && !mnu.is_open()) menu_open();
                printf("sf3pc: --menu-at: %s (%s)\n", kname.c_str(), mnu.status.c_str());
                menu_key_t = SDL_GetTicks() + 150;
            }
        }
        if (g_finish_why && !finishing) finishing = true;      // the run's end: draw what is left, then close
        // display lock: a present at every refresh; a new game frame is due at the first of each lock_k refreshes
        // (the game's thread was ticked after the last one and runs a V-blank in about a millisecond); when it is
        // late, the frame on screen is presented again and counted as a repeat
        bool locked = lock_k > 0 && g_ctl.display_lock && !g_ctl.fast && !g_ctl.paused && !hidden;
        bool due = !locked || presents % (u32)lock_k == 0;
        // SG8: refreshes drawn for each game V-blank (1: the game's own rate): the frame rate asked for over 60, no more than the display shows
        const int per = interp_wanted() ? (locked ? std::min(g_set.frame_rate / 60, lock_k) : g_set.frame_rate / 60) : 1;
        const bool sub_wait = per > 1 && !locked && sub_pending > 0;
        Uint64 tt0 = SDL_GetPerformanceCounter();
        FrameOut *f = sub_wait ? nullptr : g_handover.take(!cur ? 10 : locked ? (due ? 12 : 0) : 3);
        Uint64 tt1 = SDL_GetPerformanceCounter();
        double poll_ms = (double)(tt0 - tl0) * 1000.0 / freq, take_ms = (double)(tt1 - tt0) * 1000.0 / freq;
        bool sub_draw = false;                  // a refresh drawn from the frame already on screen, at another t
        if (f) {
            cur = f;
            redraw = rerender = true;
            if (interp_wanted()) { interp_note_vblank(cur); interp_new_frame(cur); }
            sub_cur = locked && per > 1 ? (int)((presents % (u32)lock_k) * (u32)per / (u32)lock_k) : 0;
            sub_pending = locked ? 0 : per - 1;
        } else if (cur && per > 1) {
            int sn = sub_cur;
            if (sub_wait) { sn = sub_cur + 1; sub_pending--; }
            else if (locked) sn = (int)((presents % (u32)lock_k) * (u32)per / (u32)lock_k);
            if (sn != sub_cur) { sub_cur = sn; sub_draw = redraw = rerender = true; }
        }
        if (!f && finishing) quit = true;
        if (plat_thread_done(game) && !f) quit = true;
        if (!cur || (!redraw && !locked)) continue;
        redraw = false;
        // one frame: the renderer's passes into the target at the window's size, then onto the swapchain
        SDL_GPUCommandBuffer *cmd = SDL_AcquireGPUCommandBuffer(dev);
        SDL_GPUTexture *sc = nullptr;
        uint32_t sw = 0, sh = 0;
        Uint64 ta = SDL_GetPerformanceCounter();
        if (!SDL_WaitAndAcquireGPUSwapchainTexture(cmd, win, &sc, &sw, &sh) || !sc) {
            SDL_SubmitGPUCommandBuffer(cmd);
            if (locked) SDL_Delay(1);
            continue;
        }
        double acquire_ms = (double)(SDL_GetPerformanceCounter() - ta) * 1000.0 / freq;
        if (!target || tw != sw || th != sh) {
            if (target) SDL_ReleaseGPUTexture(dev, target);
            target = make_target(dev, sw, sh);
            tw = sw; th = sh;
        }
        Uint64 t0 = SDL_GetPerformanceCounter();
        RenderOptions o;
        o.scale = g_set.scale; o.mesh_transparency = g_set.mesh; o.texture_filter = g_set.tex;
        if (cur) { o.wide_pad = cur->wide_pad; o.wide_bars = cur->wide_bars; }      // (W0 A)
        PresentOptions po;
        po.scale_mode = g_set.scaling; po.filter = g_set.filter; po.crt = g_set.crt;
        // (W0 A) the overlays (the menu, the restart's black, the emblem) cover the 4:3 picture: core_w, not the wide frame's base_w
        if (menu_dirty && mnu.is_open()) {              // the menu's image, drawn again when it changed (2 pixels a 1x dot)
            int bw = g.core_w > 0 ? g.core_w : 320, bh = g.base_h > 0 ? g.base_h : 224;
            menu::draw(mnu, menu_img, bw * 2, bh * 2);
            if (!g.set_overlay(menu_img.data(), (uint32_t)bw * 2, (uint32_t)bh * 2)) printf("sf3pc: options menu: no overlay\n");
        }
        menu_dirty = false;
        po.overlay = mnu.is_open();
        // (SL6) the restart that loads a game save runs behind a black screen: the overlay, opaque black (the menu draws
        // its own image again when it next opens: menu_open marks it so)
        static bool veil_set = false;
        if (gamecopy_reload_veiled() || (g_sl.reloading && gamecopy_reload_state() == RELOAD_RUNNING)) {
            if (!veil_set) {
                int bw = g.core_w > 0 ? g.core_w : 320, bh = g.base_h > 0 ? g.base_h : 224;
                menu_img.assign((size_t)bw * 2 * bh * 2, 0xFF000000u);
                veil_set = g.set_overlay(menu_img.data(), (uint32_t)bw * 2, (uint32_t)bh * 2);
            }
            po.overlay = veil_set;
        } else if (veil_set) { veil_set = false; menu_dirty = true; }
        if (po.overlay) g_emb_key = 0;                  // (the menu's or the restart's black image is the overlay's now)
        else if (cur->emblem)                           // the switch emblem, large (EM10 B)
            po.overlay = emblem_overlay(g, cur, g.core_w > 0 ? g.core_w : 320, g.base_h > 0 ? g.base_h : 240);
        if (g_set.film_scaler && cur->film) {       // the film scaler: only while a film plays, only over its picture
            po.film = true;
            po.film_mode = g_set.film_scaler;
            for (int k = 0; k < 4; k++) po.film_rect[k] = cur->film_rect[k];
        }
        if (f && g_scene.chk) scene_check(g, cur);              // TEST: the scene list against the VDP1 path
        if (f && enh_test) enhanced_check(g, cur);              // TEST: the exact list against the enhanced list, at 1x
        if (f && cmp_test) enhanced_compare(g, cur);            // TEST (SG4c): the enhanced list without against with a new switch
        bool ip_act = false, ip_frozen = false;
        float ip_t = 0;
        if (rerender) {                                         // SG8: this refresh's scene list at its t
            if (interp_wanted()) interp_plan(cur, sub_cur, per);
            else g_ip.active = false, g_ip.scene = nullptr, g_ip.freeze = false;
            if (g_ip.freeze) { rerender = false; ip_frozen = true; }       // SG8: the last picture stays
            ip_act = g_ip.active; ip_t = g_ip.t;
            interp_swap_in(cur);                                // SG8: A's VDP1 memory and scene list, VDP2 of the same moment, for this draw
        }
        if (rerender && g_set.scene_list) scene_apply(cur);     // the exact back end: the scene list's VDP1 list
        else if (rerender && (g_set.scale > 1 || g_set.tex || !g_cl.dump_dir.empty())) class_apply(cur);      // r23: the 2D / 3D classes of VDP1's own list
        if (rerender && g_set.sgl_enhanced) enhanced_apply(cur, o);    // SG4b: the float polygons over it
        if (rerender && g_set.sgl_color24) o.color24 = true;
        if (rerender && g_hd.on && !o.hd_cmd) hd_exact(cur, o);        // SG4d: HD images for the exact list's sprites (and, if no float frame, only those)
        if (rerender && g_hd.flush) { g.hd_flush = true; g_hd.flush = false; }
        if (rerender) { g.render(cmd, cur->snap, o, &fi); g_hd.last = g.hd_stats; }    // a repeat only presents the last frame again
        if (rerender && !g_cl.dump_dir.empty()) dump_frame(cur);   // TEST (r23): the frame as the renderer had it
        if (rerender) interp_swap_out(cur);
        if ((rerender || ip_frozen) && interp_wanted()) {
            if (ip_act) { g_ip.from_b += g_ip.ip.from_b(); g_ip.dropped += g_ip.ip.dropped(); g_ip.from_b_mem += g_ip.ip.from_b_mem(); }
            if (g_ip.log) {
                char v2[8] = "-";
                if (g_ip.v2mixed) { for (int k = 0; k < 5; k++) v2[k] = "-smc"[g_ip.v2res.layer[k] & 3]; v2[5] = 0; }
                fprintf(g_ip.log, "R frame=%u sub=%d/%d t=%.4f active=%d serial=%u drop=%u fromb=%u m=%.4f fz=%d v2=%s v2mv=%.1f\n", cur->frame, sub_cur, per, ip_t, ip_act ? 1 : 0,
                        cur->scene ? cur->scene->serial : 0, ip_act ? g_ip.ip.dropped() : 0u, ip_act ? g_ip.ip.from_b() : 0u, g_ip.moment, ip_frozen ? 1 : 0, v2,
                        g_ip.v2mixed ? std::max({g_ip.v2res.move[0], g_ip.v2res.move[1], g_ip.v2res.move[2], g_ip.v2res.move[3], g_ip.v2res.move[4]}) : 0.0f);
            }
        }
        g_ip.active = false; g_ip.scene = nullptr;
        cur->snap.host_cmds = nullptr; cur->snap.host_slots = 0;    // the array is the scene list's scratch: one draw
        cur->snap.cmd_cls = nullptr; cur->snap.cmd_cls_slots = 0;
        rerender = false;
        g.present(cmd, target, tw, th, po);
        SDL_GPUBlitInfo bi;
        SDL_zero(bi);
        bi.source.texture = target; bi.source.w = tw; bi.source.h = th;
        bi.destination.texture = sc; bi.destination.w = sw; bi.destination.h = sh;
        bi.load_op = SDL_GPU_LOADOP_DONT_CARE;
        bi.filter = SDL_GPU_FILTER_NEAREST;
        SDL_BlitGPUTexture(cmd, &bi);
        SDL_GPUFence *fence = SDL_SubmitGPUCommandBufferAndAcquireFence(cmd);
        Uint64 tsub = SDL_GetPerformanceCounter();
        if (fence) { SDL_WaitForGPUFences(dev, true, &fence, 1); SDL_ReleaseGPUFence(dev, fence); }
        Uint64 t1 = SDL_GetPerformanceCounter();
        presents++;
        if (locked && presents % (u32)lock_k == 0) latch_tick();
        if (!f && !sub_draw && !want_shot) {   // (F12 while the menu has the game paused: the shot is taken all the same)
            if (locked && due) repeats++;
            continue;
        }
        render_ms = (double)(t1 - t0) * 1000.0 / freq;
        double interval = last_new ? (double)(t1 - last_new) * 1000.0 / freq : 0;
        last_new = t1;
        if (flog && cur->frame != last_drawn) {
            char pb[64];
            pad_format(cur->pad, pb, sizeof pb);
            fprintf(flog, "%u,%u,%s,%d,%u,%.3f,%.3f,%.3f,%.3f,%.3f,%.3f,%d,%d,%d,%d,%d,%.2f,%u,%.3f,%.3f,%.3f,%.3f,%.3f\n",
                    cur->frame, cur->game_frame, pb, cur->vdp1_change ? 1 : 0,
                    last_drawn && cur->frame > last_drawn ? cur->frame - last_drawn - 1 : 0, cur->emu_ms, cur->sleep_ms,
                    fi.cpu_ms, render_ms, interval, acquire_ms, g_set.scale, fi.out_w, fi.out_h, fi.commands,
                    locked ? lock_k : 0, refresh, repeats, cur->wake_ms, poll_ms, take_ms,
                    (double)(tsub - t0) * 1000.0 / freq, (double)(t1 - tsub) * 1000.0 / freq);
        }
        repeats = 0;
        last_drawn = cur->frame;
        bool auto_shot = false;
        while (next_shot < g_cl.shot_at.size() && g_cl.shot_at[next_shot] <= cur->frame) { next_shot++; auto_shot = true; shot_frame = cur->frame; }
        if (sub_draw && shot_frame == cur->frame) auto_shot = true;        // SG8: every refresh of a frame asked for
        if (want_shot || auto_shot) {
            want_shot = false;
            SDL_CreateDirectory(shots.c_str());
            std::string path = shots + "/" + fmt("sf3pc_f%05u%s_%dx_%s_%s_crt%02d%s%s%s.png", cur->frame,
                                                 interp_wanted() ? fmt("_r%d_t%03d", sub_cur, (int)(ip_t * 100 + 0.5f)).c_str() : "", g_set.scale,
                                                 SCALING_NAMES[g_set.scaling], FILTER_NAMES[g_set.filter],
                                                 (int)(g_set.crt * 10 + 0.5f), g_set.mesh ? "_meshT" : "",
                                                 g_set.tex ? "_texf" : "", po.film ? "_film" : "");
            if (!save_target(dev, target, tw, th, path)) printf("sf3pc: screenshot failed: %s\n", path.c_str());
            if (menu_test == 3) { menu_test = 2; quit = true; printf("sf3pc: --menu-at: %s\n", path.c_str()); }
        }
        Uint64 nowt = SDL_GetTicks();
        if (nowt - last_title > 250) {
            double dt = (double)(t1 - fps_t0) / freq;
            if (dt > 0.5) { fps = (cur->frame - fps_f0) / dt; fps_t0 = t1; fps_f0 = cur->frame; }
            last_title = nowt;
            std::string t = fmt("SF3PC  |  %dx (%dx%d)  %s  %s  CRT %.1f%s%s%s  |  frame %u  %.1f fps  render %.2f ms  [%s]%s%s%s",
                                g_set.scale, fi.out_w, fi.out_h, SCALING_NAMES[g_set.scaling], FILTER_NAMES[g_set.filter],
                                g_set.crt, g_set.mesh ? "  mesh=transparency" : "", g_set.tex ? "  texture filter" : "",
                                g_set.vsync ? "" : "  no vsync", cur->frame, fps, render_ms, g.driver_name(),
                                locked ? fmt("  locked %.2f Hz", refresh).c_str() : "", g_ctl.paused ? "  PAUSED" : "",
                                g_ctl.fast ? "  FAST" : "");
            SDL_SetWindowTitle(win, t.c_str());
        }
    }
    // the end: the game's thread parks at its next V-blank (or already has), then the process ends from here
    g_ctl.quit = true;
    g_ctl.display_lock = false;
    latch_wake();
    for (int i = 0; i < 200 && !g_ctl.parked && !plat_thread_done(game); i++) plat_sleep_ms(10);
    for (int i = 0; i < 500 && g_shots_busy > 0; i++) plat_sleep_ms(10);      // screenshots still being written
    if (g_set.save) save_settings(cfg, win);
    if (flog) fclose(flog);
    scene_report();
    interp_report();
    printf("sf3pc: window closed%s%s\n", g_finish_why ? ": " : "", g_finish_why ? (const char *)g_finish_why : "");
    if (target) SDL_ReleaseGPUTexture(dev, target);
    SDL_ReleaseWindowFromGPUDevice(dev, win);
    SDL_DestroyWindow(win);
    g.shutdown();
    SDL_Quit();
    fflush(stdout);
    fflush(stderr);
    _exit(0);
}
