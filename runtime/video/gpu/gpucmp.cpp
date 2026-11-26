// vdpgpu: the GPU renderer against the CPU reference on VDP snapshots (tools/vdpsnap.py), the GPU path's gate:
// GPU = CPU at 1x, dot for dot. Also timings per frame and pictures at higher internal resolutions.
//
//   vdpgpu SNAP.vdps... | --dir DIR  [--pick-vram] [--pick-fb] [--driver direct3d12|vulkan] [--debug]
//          [--out DIR] [--scales 2,4,8] [--time N] [--csv FILE] [--verbose] [--filter] [--mesh]
//
// Per snapshot, the inputs are prepared as vdpreplay prepares them (--pick-vram, --pick-fb: the VDP1 VRAM and displayed
// buffer the emulator's frame was made from, chosen with the CPU reference), then both renderers run on them:
//   fb    the GPU's VDP1 framebuffer against the CPU's (all 512 x 256 dots)
//   vdp2  the GPU's VDP2 composing the CPU's framebuffer against the CPU's composition (VDP2 alone)
//   full  the GPU frame (its own VDP1 + VDP2) against the CPU frame
// One CSV line per snapshot on stdout; a summary on stderr. --out writes NAME_gpu1x.png (and NAME_gpuSx.png for
// --scales, NAME_diff.png where the 1x frames differ). --time N renders each snapshot N times at 1x, 4x and 8x.
#include "gpu_renderer.h"
#include "../ref/png_write.h"
#include "../ref/vdp1_ref.h"
#include "../ref/vdp2_ref.h"
#include <algorithm>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <filesystem>
#include <string>
#include <vector>

using namespace vdpref;
using namespace vdpgpu;

static double now_ms() { return (double)SDL_GetPerformanceCounter() * 1000.0 / (double)SDL_GetPerformanceFrequency(); }

static long count_rgb_diff(const std::vector<u8> &a, const std::vector<u8> &b)
{
    if (a.size() != b.size()) return -1;
    long d = 0;
    for (size_t i = 0; i < a.size(); i += 3) d += a[i] != b[i] || a[i + 1] != b[i + 1] || a[i + 2] != b[i + 2];
    return d;
}

// vdpreplay's input preparation (runtime/video/ref/replay.cpp)
static void prepare(VdpSnapshot &s, bool pick_vram, bool pick_fb)
{
    int w, h;
    Vdp2Ref::frame_size(s, w, h);
    if (pick_fb && !s.vdp1_fb.empty() && s.ref_w > 0) {
        long best = -1;
        int pick = -1;
        for (int k = 0; k < 2; k++) {
            std::vector<u16> e(512 * 256);
            for (int i = 0; i < 512 * 256; i++) e[i] = be16(&s.vdp1_fb[(size_t)k * 0x40000 + 2 * i]);
            std::vector<u8> pic;
            Vdp2Ref t;
            t.compose(s, e.data(), pic);
            int ox = std::max(0, (s.ref_w - w) / 2), oy = std::max(0, (s.ref_h - h) / 2);
            long d = 0;
            for (int y = 0; y < h; y++)
                for (int x = 0; x < w; x++) {
                    int bx = x + ox, by = y + oy;
                    if (bx >= s.ref_w || by >= s.ref_h) continue;
                    const u8 *p = &pic[((size_t)y * w + x) * 3], *q = &s.ref_rgb[((size_t)by * s.ref_w + bx) * 3];
                    d += p[0] != q[0] || p[1] != q[1] || p[2] != q[2];
                }
            if (best < 0 || d < best) { best = d; pick = k; }
        }
        s.display_override = pick;
    }
    if (pick_vram && s.display_fb()) {
        long best = -1;
        int lag = 0;
        std::vector<u8> base = s.vdp1_vram;
        const u8 *dfb = s.display_fb();
        std::vector<u16> fb(512 * 256);
        for (int k = -1; k <= 1; k++) {
            const std::vector<u8> &cand = k == 0 ? base : s.vdp1_vram_alt[k < 0 ? 0 : 1];
            if (cand.size() != 0x80000) continue;
            s.vdp1_vram = cand;
            Vdp1Ref v1;
            v1.draw_frame(s, fb.data());
            long d = 0;
            for (int y = 0; y < std::min(h, 256); y++)
                for (int x = 0; x < std::min(w, 512); x++) d += fb[y * 512 + x] != be16(dfb + 2 * (y * 512 + x));
            if (best < 0 || d < best) { best = d; lag = k; }
        }
        s.vdp1_vram = lag == 0 ? base : s.vdp1_vram_alt[lag < 0 ? 0 : 1];
    }
}

static bool gpu_frame(GpuRenderer &g, const VdpSnapshot &s, const RenderOptions &o, FrameInfo *fi, double *total_ms)
{
    double t0 = now_ms();
    SDL_GPUCommandBuffer *cmd = SDL_AcquireGPUCommandBuffer(g.device());
    if (!cmd) return false;
    if (!g.render(cmd, s, o, fi)) { SDL_CancelGPUCommandBuffer(cmd); return false; }
    SDL_GPUFence *f = SDL_SubmitGPUCommandBufferAndAcquireFence(cmd);
    if (!f) return false;
    SDL_WaitForGPUFences(g.device(), true, &f, 1);
    SDL_ReleaseGPUFence(g.device(), f);
    if (total_ms) *total_ms = now_ms() - t0;
    return true;
}

static double median(std::vector<double> v)
{
    if (v.empty()) return 0;
    std::sort(v.begin(), v.end());
    return v[v.size() / 2];
}

int main(int argc, char **argv)
{
    std::vector<std::string> snaps;
    std::string out, csv, driver;
    bool pick_vram = false, pick_fb = false, debug = false, verbose = false, filter = false, mesh = false;
    std::vector<int> scales;
    int time_n = 0;
    for (int i = 1; i < argc; i++) {
        std::string a = argv[i];
        if (a == "--out" && i + 1 < argc) out = argv[++i];
        else if (a == "--csv" && i + 1 < argc) csv = argv[++i];
        else if (a == "--driver" && i + 1 < argc) driver = argv[++i];
        else if (a == "--pick-vram") pick_vram = true;
        else if (a == "--pick-fb") pick_fb = true;
        else if (a == "--debug") debug = true;
        else if (a == "--verbose") verbose = true;
        else if (a == "--filter") filter = true;
        else if (a == "--mesh") mesh = true;
        else if (a == "--time" && i + 1 < argc) time_n = atoi(argv[++i]);
        else if (a == "--scales" && i + 1 < argc) {
            std::string v = argv[++i];
            size_t p = 0;
            while (p < v.size()) { scales.push_back(atoi(v.c_str() + p)); size_t c = v.find(',', p); if (c == std::string::npos) break; p = c + 1; }
        } else if (a == "--dir" && i + 1 < argc) {
            std::vector<std::string> v;
            for (auto &e : std::filesystem::directory_iterator(argv[++i]))
                if (e.path().extension() == ".vdps") v.push_back(e.path().string());
            std::sort(v.begin(), v.end());
            snaps.insert(snaps.end(), v.begin(), v.end());
        } else snaps.push_back(a);
    }
    if (snaps.empty()) { fprintf(stderr, "usage: vdpgpu SNAP.vdps... | --dir DIR [options]\n"); return 2; }
    if (!SDL_Init(SDL_INIT_VIDEO)) { fprintf(stderr, "SDL_Init: %s\n", SDL_GetError()); return 1; }
    GpuRenderer g;
    std::string err;
    if (!g.init(driver.empty() ? nullptr : driver.c_str(), debug, err)) { fprintf(stderr, "%s\n", err.c_str()); return 1; }
    SDL_PropertiesID props = SDL_GetGPUDeviceProperties(g.device());
    const char *gpu_name = props ? SDL_GetStringProperty(props, SDL_PROP_GPU_DEVICE_NAME_STRING, "?") : "?";
    fprintf(stderr, "device: %s (%s)\n", gpu_name, g.driver_name());
    if (!out.empty()) std::filesystem::create_directories(out);
    FILE *cf = csv.empty() ? nullptr : fopen(csv.c_str(), "w");
    const char *hdr = "name,w,h,fb_diff,fb_area,vdp2_diff,full_diff,area,commands,records,ec_lines,cpu_ms_1x,total_ms_1x,"
                      "cpu_ms_4x,total_ms_4x,cpu_ms_8x,total_ms_8x";
    printf("%s\n", hdr);
    if (cf) fprintf(cf, "%s\n", hdr);
    int pass = 0, n = 0;
    for (const std::string &path : snaps) {
        VdpSnapshot s;
        if (!load_snapshot(path.c_str(), s, err)) { fprintf(stderr, "%s: %s\n", path.c_str(), err.c_str()); continue; }
        std::string name = std::filesystem::path(path).stem().string();
        prepare(s, pick_vram, pick_fb);
        // CPU reference
        std::vector<u16> cfb(512 * 256);
        Vdp1Ref r1;
        std::vector<int> owner;
        if (verbose) r1.owner = &owner;
        r1.draw_frame(s, cfb.data());
        Vdp2Ref r2;
        std::vector<u8> crgb;
        r2.compose(s, cfb.data(), crgb);
        int w = r2.width, h = r2.height;
        // GPU at 1x
        RenderOptions o;
        o.texture_filter = filter;
        o.mesh_transparency = mesh;
        FrameInfo fi;
        if (!gpu_frame(g, s, o, &fi, nullptr)) { fprintf(stderr, "%s: GPU frame failed: %s\n", name.c_str(), SDL_GetError()); continue; }
        std::vector<u16> gfb;
        int fw, fh;
        std::vector<u8> grgb;
        std::vector<u16> gdbg;
        g.read_fb(gfb, fw, fh, &gdbg);
        g.read_output(grgb);
        if (const char *dump = getenv("VDPGPU_DUMP_EC")) {
            std::vector<uint32_t> ec;
            g.read_ec(ec);
            FILE *df = fopen((std::string(dump) + "_" + name + ".txt").c_str(), "w");
            if (df) { for (size_t i = 0; i < ec.size(); i++) fprintf(df, "%zu %u\n", i, ec[i]); fclose(df); }
        }
        if (const char *pr = getenv("VDPGPU_PROBE")) {     // debugging: the GPU's dot values at x,y[;x,y...]
            for (const char *q = pr; *q;) {
                int px = 0, py = 0;
                if (sscanf(q, "%d,%d", &px, &py) == 2 && px >= 0 && px < 512 && py >= 0 && py < 256)
                    fprintf(stderr, "  probe %d,%d cpu %04X gpu %04X hi %04X\n", px, py, cfb[py * 512 + px], gfb[py * 512 + px],
                            gdbg[py * 512 + px]);
                const char *sc = strchr(q, ';');
                if (!sc) break;
                q = sc + 1;
            }
        }
        long fb_diff = 0;
        int shown = 0;
        for (int y = 0; y < 256; y++)
            for (int x = 0; x < 512; x++) {
                u16 a = cfb[y * 512 + x], b = (fw == 512 && fh == 256) ? gfb[y * 512 + x] : 0xFFFF;
                if (a != b) {
                    fb_diff++;
                    if (verbose && shown++ < 12) {
                        int oi = owner.empty() ? -1 : owner[y * 512 + x];
                        u32 ca = oi >= 0 ? r1.cmd_addr[oi] : 0;
                        const u8 *cc = &s.vdp1_vram[ca];
                        fprintf(stderr, "  fb %d,%d cpu %04X gpu %04X  cmd #%d @%05X ctrl %04X pmod %04X size %04X\n", x, y, a, b,
                                oi, ca, be16(cc), be16(cc + 4), be16(cc + 10));
                        if (getenv("VDPGPU_DEBUG")) fprintf(stderr, "     gpu debug %u\n", gdbg[y * 512 + x]);
                    }
                }
            }
        long full_diff = count_rgb_diff(crgb, grgb);
        // VDP2 alone: the GPU composing the CPU's framebuffer
        RenderOptions o2;
        o2.fb_override = cfb.data();
        std::vector<u8> g2;
        long vdp2_diff = -1;
        if (gpu_frame(g, s, o2, nullptr, nullptr) && g.read_output(g2)) vdp2_diff = count_rgb_diff(crgb, g2);
        if (verbose && full_diff) {
            shown = 0;
            for (int i = 0; i < w * h && shown < 12; i++)
                if (crgb[3 * i] != grgb[3 * i] || crgb[3 * i + 1] != grgb[3 * i + 1] || crgb[3 * i + 2] != grgb[3 * i + 2]) {
                    fprintf(stderr, "  rgb %d,%d cpu %02X%02X%02X gpu %02X%02X%02X\n", i % w, i / w, crgb[3 * i], crgb[3 * i + 1],
                            crgb[3 * i + 2], grgb[3 * i], grgb[3 * i + 1], grgb[3 * i + 2]);
                    shown++;
                }
        }
        bool ok = fb_diff == 0 && full_diff == 0 && vdp2_diff == 0;
        pass += ok;
        n++;
        if (!out.empty()) {
            write_png((out + "/" + name + "_gpu1x.png").c_str(), w, h, grgb.data());
            if (full_diff) {
                std::vector<u8> pic((size_t)w * h * 3);
                for (int i = 0; i < w * h; i++) {
                    bool d = crgb[3 * i] != grgb[3 * i] || crgb[3 * i + 1] != grgb[3 * i + 1] || crgb[3 * i + 2] != grgb[3 * i + 2];
                    pic[3 * i] = d ? 255 : crgb[3 * i] / 3; pic[3 * i + 1] = d ? 0 : crgb[3 * i + 1] / 3; pic[3 * i + 2] = d ? 0 : crgb[3 * i + 2] / 3;
                }
                write_png((out + "/" + name + "_diff.png").c_str(), w, h, pic.data());
            }
            for (int sc : scales) {
                RenderOptions oh = o;
                oh.scale = sc;
                std::vector<u8> hr;
                if (gpu_frame(g, s, oh, nullptr, nullptr) && g.read_output(hr))
                    write_png((out + "/" + name + "_gpu" + std::to_string(sc) + "x.png").c_str(), g.out_w, g.out_h, hr.data());
            }
        }
        double tm[3][2] = {{0, 0}, {0, 0}, {0, 0}};
        if (time_n > 0) {
            const int sc[3] = {1, 4, 8};
            for (int k = 0; k < 3; k++) {
                std::vector<double> cpu, tot;
                RenderOptions ot = o;
                ot.scale = sc[k];
                for (int it = 0; it < time_n + 2; it++) {
                    FrameInfo f2;
                    double t;
                    if (!gpu_frame(g, s, ot, &f2, &t)) break;
                    if (it >= 2) { cpu.push_back(f2.cpu_ms); tot.push_back(t); }
                }
                tm[k][0] = median(cpu); tm[k][1] = median(tot);
                if (verbose) { FrameInfo f3; gpu_frame(g, s, ot, &f3, nullptr); fprintf(stderr, "  %dx: records %d tile entries %d ec lines %d\n", sc[k], f3.records, f3.tile_entries, f3.ec_lines); }
            }
        }
        char line[512];
        snprintf(line, sizeof line, "%s,%d,%d,%ld,%d,%ld,%ld,%d,%d,%d,%d,%.3f,%.3f,%.3f,%.3f,%.3f,%.3f", name.c_str(), w, h, fb_diff,
                 512 * 256, vdp2_diff, full_diff, w * h, fi.commands, fi.records, fi.ec_lines, tm[0][0], tm[0][1], tm[1][0],
                 tm[1][1], tm[2][0], tm[2][1]);
        printf("%s\n", line);
        fflush(stdout);
        if (cf) fprintf(cf, "%s\n", line);
    }
    fprintf(stderr, "GPU = CPU at 1x (framebuffer, VDP2 alone, full frame): %d of %d\n", pass, n);
    if (cf) fclose(cf);
    g.shutdown();
    SDL_Quit();
    return pass == n ? 0 : 3;
}
