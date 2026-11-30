// --tex-report FILE (test; docs/SGL_PATH.md section 9.2, SG3 first half): the texture content keys of every drawing
// start, the decoded cache, the upload registry and the stability report. Nothing here runs without the option.
//
// At each drawing start (a frame-buffer change with PTMR 2: where the window's latch and gate E0 take the frame) the
// scene frame whose list SGL's DMA put in VDP1 VRAM gives the commands (its records); every textured one gets its
// content key from the texel block in VDP1 VRAM and the palette in colour RAM / the look-up table
// (runtime/video/scene/texkey.h). The keys are then looked up in the decoded cache (a miss decodes the texture) and the
// first decodes of each colour mode are compared with the CPU reference drawing an untransformed copy of the sprite.
// FILE gets the report; FILE.keys the sorted stable part (key, mode, size) so two runs of a scene can be diffed.
#include "sat.h"
#include "frontend.h"
#include "sgltap.h"
#include "upreg.h"
#include "../../runtime/video/scene/scene_list.h"
#include "../../runtime/video/scene/texkey.h"
#include "../../runtime/video/hd/texsvc.h"
#include "../../runtime/video/ref/vdp1_ref.h"
#include <x86intrin.h>
#include <algorithm>
#include <chrono>
#include <cstdio>
#include <cstring>
#include <map>
#include <string>
#include <unordered_map>
#include <vector>

bool g_texrep_on;
void texrep_open(const char *path);
void texrep_pack(const char *dir);
void texrep_dump(const char *dir);
void texrep_vblank_in(u32 frame);

namespace {

using namespace scene;

struct KeyInfo {
    u8 mode = 0;
    u16 w = 0, h = 0;
    u32 first_draw = 0, last_draw = 0, draws = 0, cmds = 0;
    std::vector<u32> addrs;             // distinct VRAM byte addresses seen (the first 32)
    u32 naddr = 0;
    std::vector<u32> scenes;            // distinct scene ids (the first 32)
    u32 nscene = 0;
    int src_state = 0;                  // upload registry at first sight: 0 none, 1 part, 2 whole block from one upload
    UpSrc src;
};
struct Slot {                           // one texel block address and shape / one palette place: what it held last
    u64 hash = 0, key = 0;
    u32 scene = 0;
    u32 changes = 0;
    bool seen = false;
};

FILE *g_out;
std::string g_path;
hd::TexService *g_svc;
TexKeyer *g_keyer;
TexCache *g_cache;
u64 g_prev_seq;                         // the upload registry's number at the previous drawing start
u64 g_chunks_cpu, g_chunks_dma, g_pages_cpu, g_pages_all, g_pages_cpu_max;
std::vector<u64> g_t_diff;
std::unordered_map<u64, KeyInfo> g_keys;
std::unordered_map<u64, Slot> g_tex_slots, g_pal_slots;
std::map<u32, u32> g_scene_draws;
std::unordered_map<u64, std::vector<u64>> g_slot_keys;         // animated texel slots: their distinct keys
u64 g_draws, g_none, g_empty, g_cmds, g_distinct_sum, g_distinct_max;
std::vector<u64> g_t_key, g_t_cache, g_t_all;                  // TSC per drawing start (key stage; decoded cache stage; both)
u64 g_t_audit;
u64 g_t_decode, g_decodes;
double g_tsc_ns;
std::chrono::steady_clock::time_point g_clock0;
u64 g_tsc0;
u64 g_verified, g_verify_bad, g_verify_dots;
u32 g_verify_mode[6];
std::vector<std::string> g_verify_msgs;
const u32 VERIFY_PER_MODE = 48;
bool g_reported;

// untransformed copy of the sprite drawn by the CPU reference, compared with the decode
bool verify(const TexKey &k, const Decoded &d, const u8 *vram, const u8 *cram, const TexCfg &cfg)
{
    static vdpref::VdpSnapshot snap;
    static vdpref::Vdp1Ref ref;
    static std::vector<u16> fb(512 * 256);
    static std::vector<int> owner;
    static u8 cmds[96];
    if (snap.vdp1_vram.empty()) { snap.vdp1_vram.resize(0x80000); snap.vdp2_regs.resize(512); }
    memcpy(snap.vdp1_vram.data(), vram, 0x80000);
    memset(cmds, 0, sizeof cmds);
    auto w16 = [&](int o, u16 v) { cmds[o] = (u8)(v >> 8); cmds[o + 1] = (u8)v; };
    w16(0, 9); w16(0x14, 511); w16(0x16, 255);                           // system clip: the whole frame buffer
    u16 pmod = (u16)((k.ref.pmod & 0xC0) | (k.ref.mode << 3));         // the draw bits that decide which dots draw
    w16(32 + 0, 0); w16(32 + 4, pmod); w16(32 + 6, k.ref.colr); w16(32 + 8, (u16)(k.ref.addr / 8));
    w16(32 + 10, (u16)((k.ref.w / 8) << 8 | k.ref.h));                  // normal sprite at (0, 0)
    w16(64, 0x8000);
    snap.host_cmds = cmds;
    snap.host_slots = 3;
    snap.v1 = vdpref::Vdp1Regs();
    ref.owner = &owner;
    ref.draw_frame(snap, fb.data());
    snap.host_cmds = nullptr;
    bool ok = d.w == k.ref.w && d.h == k.ref.h;
    u64 bad = 0;
    for (int y = 0; ok && y < k.ref.h; y++)
        for (int x = 0; x < k.ref.w; x++) {
            u32 want = owner[(size_t)y * 512 + x] >= 0 ? tex_resolve(fb[(size_t)y * 512 + x], cram, cfg) : 0;
            g_verify_dots++;
            if (want != d.rgba[(size_t)y * k.ref.w + x]) {
                if (!bad && g_verify_msgs.size() < 8) {
                    char b[200];
                    snprintf(b, sizeof b, "key %016llX mode %d %dx%d at %05X: dot (%d,%d) reference %08X decode %08X",
                             (unsigned long long)k.key, k.ref.mode, k.ref.w, k.ref.h, k.ref.addr, x, y, want,
                             d.rgba[(size_t)y * k.ref.w + x]);
                    g_verify_msgs.push_back(b);
                }
                bad++;
            }
        }
    return ok && !bad;
}

std::string stats(std::vector<u64> v, double ns_per_tick, const char *what)
{
    char b[300];
    if (v.empty()) { snprintf(b, sizeof b, "%s: none", what); return b; }
    std::sort(v.begin(), v.end());
    double sum = 0;
    for (u64 x : v) sum += (double)x;
    double k = ns_per_tick / 1000.0;
    snprintf(b, sizeof b, "%s: %zu, mean %.1f us, median %.1f, p99 %.1f, max %.1f", what, v.size(), sum / v.size() * k,
             v[v.size() / 2] * k, v[std::min(v.size() - 1, v.size() * 99 / 100)] * k, v.back() * k);
    return b;
}

void add_small(std::vector<u32> &v, u32 &n, u32 x)
{
    if (std::find(v.begin(), v.end(), x) != v.end()) return;
    n++;
    if (v.size() < 32) v.push_back(x);
}

void write_hd_summary(FILE *to);

void write_report(void)
{
    if (g_reported) return;
    g_reported = true;
    if (g_svc) g_svc->finish();
    if (!g_out) { write_hd_summary(stdout); return; }
    u64 ticks = __rdtsc() - g_tsc0;
    double ns = (double)std::chrono::duration_cast<std::chrono::nanoseconds>(std::chrono::steady_clock::now() - g_clock0).count();
    g_tsc_ns = ticks ? ns / (double)ticks : 0;
    std::string r;
    char b[600];
    auto line = [&](const char *fmt, auto... a) { snprintf(b, sizeof b, fmt, a...); r += b; r += '\n'; };
    // keys
    u64 nkeys = g_keys.size(), multi_addr = 0, multi_scene = 0, both = 0, one_draw = 0, by_mode[6] = {};
    for (auto &kv : g_keys) {
        const KeyInfo &k = kv.second;
        by_mode[k.mode % 6]++;
        bool a = k.naddr > 1, s = k.nscene > 1;
        multi_addr += a; multi_scene += s; both += a && s;
        one_draw += k.draws == 1;
    }
    u64 anim_slots = 0, anim_changes = 0, anim_keys = 0, pal_slots = 0, pal_changes = 0;
    for (auto &kv : g_tex_slots) if (kv.second.changes) { anim_slots++; anim_changes += kv.second.changes; }
    for (auto &kv : g_slot_keys) anim_keys += kv.second.size();
    for (auto &kv : g_pal_slots) if (kv.second.changes) { pal_slots++; pal_changes += kv.second.changes; }
    line("# texture content keys (SG3 first half), %s", g_path.c_str());
    line("drawing starts %llu: %llu without a scene list, %llu with no textured command; %llu textured commands; "
         "%.1f distinct textures a drawing start (max %llu)", (unsigned long long)(g_draws + g_none), (unsigned long long)g_none,
         (unsigned long long)g_empty, (unsigned long long)g_cmds, g_draws ? (double)g_distinct_sum / (double)g_draws : 0.0,
         (unsigned long long)g_distinct_max);
    line("scenes seen: %zu", g_scene_draws.size());
    line("distinct keys: %llu (4-bit bank %llu, 4-bit table %llu, 6-bit %llu, 7-bit %llu, 8-bit %llu, RGB %llu); %llu seen in "
         "one drawing start only", (unsigned long long)nkeys, (unsigned long long)by_mode[0], (unsigned long long)by_mode[1],
         (unsigned long long)by_mode[2], (unsigned long long)by_mode[3], (unsigned long long)by_mode[4],
         (unsigned long long)by_mode[5], (unsigned long long)one_draw);
    line("keys at more than one VRAM address: %llu; keys in more than one scene: %llu; both: %llu", (unsigned long long)multi_addr,
         (unsigned long long)multi_scene, (unsigned long long)both);
    line("animated textures (the texels at a fixed address and size change within a scene): %llu addresses, %llu changes, "
         "%llu distinct keys", (unsigned long long)anim_slots, (unsigned long long)anim_changes, (unsigned long long)anim_keys);
    line("palette changes at a fixed place within a scene (colour cycling, fades): %llu places, %llu changes",
         (unsigned long long)pal_slots, (unsigned long long)pal_changes);
    // the keyer
    const TexKeyStats &s = g_keyer->stats;
    line("keyer: %llu lookups, %llu answered from the frame's table, %llu new blocks hashed, re-checks: %llu clean (no chunk changed "
         "since the hash) / %llu dirty (hashed again); %.1f KB hashed, %llu palette hashes, %llu blocks evicted",
         (unsigned long long)s.lookups, (unsigned long long)s.frame_hits, (unsigned long long)s.first_seen, (unsigned long long)s.clean,
         (unsigned long long)s.dirty, s.hashed_bytes / 1024.0, (unsigned long long)s.pal_hashes, (unsigned long long)s.evicted);
    line("exactness: VRAM diffed at each drawing start in 256-byte chunks: %llu diffs, %llu changed chunks (%.1f a drawing start); "
         "%s", (unsigned long long)s.diffs, (unsigned long long)s.diff_chunks, s.diffs ? (double)s.diff_chunks / (double)s.diffs : 0.0,
         stats(g_t_diff, g_tsc_ns, "diff time a drawing start").c_str());
    line("  audit (check mode: a copy of each block as last hashed, whole-block compare at every first use in a drawing start): %llu "
         "checks, %llu STALE (a clean verdict with changed bytes), %llu dirty verdicts whose bytes were the same; the whole-block "
         "compares read %.1f MB (option (a)'s cost) and took %.1f ms in all (%.1f us a drawing start)", (unsigned long long)s.audit_checks,
         (unsigned long long)s.audit_stale, (unsigned long long)s.audit_dirty_same, s.audit_bytes / 1048576.0, g_t_audit * g_tsc_ns / 1e6,
         s.diffs ? g_t_audit * g_tsc_ns / 1000.0 / (double)s.diffs : 0.0);
    line("  write tracking by page protection (option (b)) would fault on each 4 KB page a CPU write changes once a drawing start: "
         "%llu changed chunks had no upload (DMA) recorded since the previous drawing start, %llu had one; pages (4 KB) with a CPU-only "
         "change: %llu in all (%.1f a drawing start, max %llu) of %llu changed pages", (unsigned long long)g_chunks_cpu,
         (unsigned long long)g_chunks_dma, (unsigned long long)g_pages_cpu, s.diffs ? (double)g_pages_cpu / (double)s.diffs : 0.0,
         (unsigned long long)g_pages_cpu_max, (unsigned long long)g_pages_all);
    const TexCacheStats &c = g_cache->stats;
    line("decoded cache: %llu lookups, %llu hits, %llu decoded (%.1f MB decoded in all), %llu evicted, now %zu entries, %.1f MB",
         (unsigned long long)c.lookups, (unsigned long long)c.hits, (unsigned long long)c.inserted, c.decoded_bytes / 1048576.0,
         (unsigned long long)c.evicted, g_cache->entries(), g_cache->bytes() / 1048576.0);
    line("decode against the CPU reference (an untransformed copy of the sprite, same dots drawn, same colours): %llu textures "
         "checked (%u / %u / %u / %u / %u / %u by colour mode 0-5), %llu dots, %llu textures differ", (unsigned long long)g_verified,
         g_verify_mode[0], g_verify_mode[1], g_verify_mode[2], g_verify_mode[3], g_verify_mode[4], g_verify_mode[5],
         (unsigned long long)g_verify_dots, (unsigned long long)g_verify_bad);
    for (auto &m : g_verify_msgs) line("  %s", m.c_str());
    if (g_svc) line("host texture ids: %zu (one a key, from 1, in order of first sight)", g_svc->ids().size());
    // uploads
    UpStats u = upreg_stats();
    u64 whole = 0, part = 0, none = 0, with_file = 0, via[4] = {};
    std::map<std::string, u64> files;
    for (auto &kv : g_keys) {
        const KeyInfo &k = kv.second;
        (k.src_state == 2 ? whole : k.src_state == 1 ? part : none)++;
        if (k.src_state) {
            via[k.src.via & 3]++;
            if (k.src.file >= 0) {
                with_file++;
                char nm[256] = "?";
                upreg_file_name(k.src.file, nm, sizeof nm);
                files[nm]++;
            }
        }
    }
    line("upload registry: %llu DMAs seen, %llu into VDP1 VRAM (%.1f MB), %llu with a known disc file, %llu file loads into work RAM",
         (unsigned long long)u.dmas, (unsigned long long)u.vram_dmas, u.bytes / 1048576.0, (unsigned long long)u.with_file,
         (unsigned long long)u.loads);
    line("  keys by how their block reached VRAM (at first sight): %llu whole block by one DMA (%llu SCU, %llu SH-2, %llu CD "
         "direct), %llu partly covered, %llu none seen (the game's own CPU writes are not observed); %llu with a disc file",
         (unsigned long long)whole, (unsigned long long)via[1], (unsigned long long)via[2], (unsigned long long)via[3],
         (unsigned long long)part, (unsigned long long)none, (unsigned long long)with_file);
    std::vector<std::pair<u64, std::string>> fv;
    for (auto &kv : files) fv.push_back({kv.second, kv.first});
    std::sort(fv.rbegin(), fv.rend());
    std::string fl;
    for (size_t i = 0; i < fv.size() && i < 12; i++) fl += " " + fv[i].second + ":" + std::to_string(fv[i].first);
    if (!fl.empty()) line("  files named (keys): %s", fl.c_str());
    // cost
    u64 audit = g_t_audit;
    line("cost per drawing start with a scene list (TSC; the audit's own time taken out):");
    line("  %s", stats(g_t_key, g_tsc_ns, "keys").c_str());
    line("  %s", stats(g_t_cache, g_tsc_ns, "decoded cache lookups and decodes").c_str());
    line("  %s", stats(g_t_all, g_tsc_ns, "both").c_str());
    line("  decodes: %llu, %.1f us each on average; audit time in all %.1f ms", (unsigned long long)g_decodes,
         g_decodes ? g_t_decode * g_tsc_ns / 1000.0 / (double)g_decodes : 0.0, audit * g_tsc_ns / 1e6);
    fputs(r.c_str(), g_out);
    fflush(g_out);
    printf("sf3pc: texture report: %llu keys (%llu at more than one address, %llu in more than one scene), %llu animated "
           "addresses, decode check %llu textures %llu differ, keys per drawing start %.1f us mean\n",
           (unsigned long long)nkeys, (unsigned long long)multi_addr, (unsigned long long)multi_scene,
           (unsigned long long)anim_slots, (unsigned long long)g_verified, (unsigned long long)g_verify_bad,
           [&] { double sum = 0; for (u64 x : g_t_key) sum += (double)x; return g_t_key.empty() ? 0.0 : sum / g_t_key.size() * g_tsc_ns / 1000.0; }());
    fflush(stdout);
    // the keys, sorted, and the details one per line
    std::vector<std::pair<u64, const KeyInfo *>> sorted;
    for (auto &kv : g_keys) sorted.push_back({kv.first, &kv.second});
    std::sort(sorted.begin(), sorted.end(), [](auto &a, auto &b) { return a.first < b.first; });
    FILE *kf = fopen((g_path + ".keys").c_str(), "w");
    FILE *df = fopen((g_path + ".detail").c_str(), "w");
    for (auto &p : sorted) {
        const KeyInfo &k = *p.second;
        if (kf) fprintf(kf, "%016llX %d %d %d\n", (unsigned long long)p.first, k.mode, k.w, k.h);
        if (df) {
            fprintf(df, "%016llX mode %d %dx%d draws %u cmds %u first %u last %u addrs", (unsigned long long)p.first, k.mode, k.w,
                    k.h, k.draws, k.cmds, k.first_draw, k.last_draw);
            for (u32 a : k.addrs) fprintf(df, " %05X", a);
            if (k.naddr > k.addrs.size()) fprintf(df, " (+%u)", k.naddr - (u32)k.addrs.size());
            fprintf(df, " scenes");
            for (u32 sc : k.scenes) fprintf(df, " %u.%u", sc >> 16, sc & 0xFFFF);
            if (k.src_state) {
                fprintf(df, " src %s via %d vram %05X+%X from %08X frame %u", k.src_state == 2 ? "whole" : "part", k.src.via,
                        k.src.vram, k.src.len, k.src.src, k.src.frame);
                if (k.src.file >= 0) {
                    char nm[256] = "?";
                    upreg_file_name(k.src.file, nm, sizeof nm);
                    fprintf(df, " file %s+%X", nm, k.src.file_off);
                }
            }
            fputc('\n', df);
        }
    }
    if (kf) fclose(kf);
    if (df) fclose(df);
    fclose(g_out);
    g_out = nullptr;
}

}  // namespace

namespace {
void texrep_enable(void)
{
    if (g_svc) return;
    g_svc = new hd::TexService();
    g_keyer = &g_svc->keyer();
    g_cache = &g_svc->cache();
    g_upreg_on = true;
    g_texrep_on = true;
    g_tsc0 = __rdtsc();
    g_clock0 = std::chrono::steady_clock::now();
    sgltap_enable();                      // the scene frames come from the tap
    atexit(write_report);
}
}  // namespace

void texrep_open(const char *path)
{
    texrep_enable();
    g_path = path;
    g_out = fopen(path, "w");
    if (!g_out) fatal("--tex-report: cannot write %s", path);
    g_keyer->set_audit(true);
}

// --hd-pack DIR (the HD texture pack; the lookups are counted per key and reported at exit)
void texrep_pack(const char *dir)
{
    texrep_enable();
    std::string err;
    if (!g_svc->load_pack(dir, err)) fatal("--hd-pack: %s", err.c_str());
    printf("sf3pc: HD texture pack %s: %zu textures\n", dir, g_svc->pack().entries());
    fflush(stdout);
}

// sf3pc.ini's video.hd_pack (the frontend calls it after reading the settings; --hd-pack on the command line wins)
void texrep_pack_ini(const char *dir)
{
    if (g_svc && g_svc->pack_on()) return;
    texrep_pack(dir);
}

// --tex-dump DIR (every texture keyed in the run as DIR/<key>.png and DIR/manifest.txt)
void texrep_dump(const char *dir)
{
    texrep_enable();
    std::string err;
    if (!g_svc->set_dump(dir, err)) fatal("--tex-dump: %s", err.c_str());
}

// SG4d: the report and the dump's manifest now, for a run that ends with _exit (a window run: the atexit hook never runs). Safe to
// call twice (the report is written once). The game's thread must be parked or done.
void texrep_finish(void)
{
    if (g_svc) write_report();
}

namespace {
// the pack lookups of the run (per key, as a back end asks): what the pack answered
void write_hd_summary(FILE *to)
{
    if (!g_svc) return;
    if (g_svc->dumped()) fprintf(to, "sf3pc: texture dump: %llu textures written\n", (unsigned long long)g_svc->dumped());
    if (!g_svc->pack_on()) return;
    const hd::PackStats &ps = g_svc->pack().stats;
    u64 keys = 0, hit_keys = 0, cmds = 0, hit_cmds = 0;
    for (auto &kv : g_svc->hit_info()) { keys++; cmds += kv.second.lookups; if (kv.second.hits) { hit_keys++; hit_cmds += kv.second.hits; } }
    fprintf(to, "HD pack %s: %zu entries; %llu keys looked up (%llu textured commands), %llu keys found in the pack (%llu commands); "
            "pack files decoded %llu, failed %llu, evicted %llu\n", g_svc->pack().dir().c_str(), g_svc->pack().entries(),
            (unsigned long long)keys, (unsigned long long)cmds, (unsigned long long)hit_keys, (unsigned long long)hit_cmds,
            (unsigned long long)ps.decoded, (unsigned long long)ps.failed, (unsigned long long)ps.evicted);
    std::vector<std::pair<u64, hd::HitInfo>> v;
    for (auto &kv : g_svc->hit_info()) if (kv.second.hits) v.push_back({kv.first, kv.second});
    std::sort(v.begin(), v.end(), [](auto &a, auto &b) { return a.first < b.first; });
    for (auto &p : v)
        fprintf(to, "  hit key %016llX %ux%u: %llu of %llu lookups\n", (unsigned long long)p.first, p.second.w, p.second.h,
                (unsigned long long)p.second.hits, (unsigned long long)p.second.lookups);
    for (auto &w : g_svc->pack().warnings()) fprintf(to, "  pack warning: %s\n", w.c_str());
    fflush(to);
}
}  // namespace

void texrep_vblank_in(u32 frame)
{
    if (!(vdp1fb_changed() && (rd16(0x25D00004) & 3) == 2)) return;
    std::shared_ptr<const SceneFrame> f = sgltap_vram_frame();
    if (!f) { g_none++; return; }
    g_draws++;
    const u8 *vram = sat_ptr(0x25C00000), *cram = sat_ptr(0x25F00000);
    TexCfg cfg = TexCfg::from_regs(rd16(0x25F800E0), rd16(0x25F800E6), rd16(0x25F8000E));
    u32 scene_id = (u32)rd16(0x06030C60) << 16 | rd16(0x06030C62);
    g_scene_draws[scene_id]++;

    // stage 1: the keys of every textured command of the frame
    static std::vector<TexKey> keys;
    keys.clear();
    u64 a0 = g_keyer->audit_ticks, t0 = __rdtsc();
    g_keyer->begin_frame(frame, vram);
    g_t_diff.push_back(__rdtsc() - t0 - (g_keyer->audit_ticks - a0));
    {   // what write tracking would have to catch: chunks (256 bytes) changed since the previous drawing start, and whether an
        // upload (DMA, CD transfer) the registry saw explains them (else the game's CPU wrote them)
        static std::vector<u8> page_cpu(128), page_any(128);
        std::fill(page_cpu.begin(), page_cpu.end(), 0);
        std::fill(page_any.begin(), page_any.end(), 0);
        for (u16 c : g_keyer->changed_chunks()) {
            UpSrc us;
            bool dma = upreg_find((u32)c * 256, &us) && us.seq > g_prev_seq;
            (dma ? g_chunks_dma : g_chunks_cpu)++;
            page_any[c >> 4] = 1;
            if (!dma) page_cpu[c >> 4] = 1;
        }
        u64 pc = 0, pa = 0;
        for (int i = 0; i < 128; i++) { pc += page_cpu[i]; pa += page_any[i]; }
        g_pages_cpu += pc; g_pages_all += pa;
        g_pages_cpu_max = std::max(g_pages_cpu_max, pc);
        g_prev_seq = upreg_seq();
    }
    {
        static TexHandle h;
        TexKey k;
        auto one = [&](const u8 *cmd) {
            if (g_svc->bind(cmd, vram, cram, cfg, h, &k)) { keys.push_back(k); if (g_svc->pack_on()) g_svc->hd(h); }
        };
        if (f->st.backdrop) one(f->st.backdrop_cmd.w);
        for (const Rec &r : f->recs) one(r.w);
    }
    u64 t1 = __rdtsc();
    u64 audit = g_keyer->audit_ticks - a0;
    g_t_audit += audit;
    u64 key_ticks = t1 - t0 - audit;

    // stage 2: the decoded cache (a miss decodes; the first of each colour mode is checked against the CPU reference)
    u64 t2 = __rdtsc();
    u64 verify_ticks = 0;
    for (const TexKey &k : keys) {
        const Decoded *d = g_cache->find(k.key, k.ref.variant());
        if (!d) {
            u64 d0 = __rdtsc();
            Decoded nd;
            tex_decode(k.ref, vram, cram, cfg, nd);
            g_t_decode += __rdtsc() - d0;
            g_decodes++;
            d = g_cache->insert(k.key, k.ref.variant(), std::move(nd));
            if (g_verify_mode[k.ref.mode] < VERIFY_PER_MODE) {
                u64 v0 = __rdtsc();
                g_verify_mode[k.ref.mode]++;
                g_verified++;
                if (!verify(k, *d, vram, cram, cfg)) g_verify_bad++;
                verify_ticks += __rdtsc() - v0;
            }
        }
    }
    u64 cache_ticks = __rdtsc() - t2 - verify_ticks;

    g_cmds += keys.size();
    if (keys.empty()) g_empty++;
    else {
        g_t_key.push_back(key_ticks);
        g_t_cache.push_back(cache_ticks);
        g_t_all.push_back(key_ticks + cache_ticks);
    }
    {
        static std::vector<u64> ids;
        ids.clear();
        for (const TexKey &k : keys) ids.push_back(k.key ^ ((u64)k.ref.variant() + 1) * 0x9E3779B97F4A7C15ull);
        std::sort(ids.begin(), ids.end());
        u64 n = (u64)(std::unique(ids.begin(), ids.end()) - ids.begin());
        g_distinct_sum += n;
        g_distinct_max = std::max<u64>(g_distinct_max, n);
    }

    // bookkeeping for the report (not part of the cost): which key where, in which scene, changing or not
    for (const TexKey &k : keys) {
        KeyInfo &ki = g_keys[k.key];
        bool fresh = ki.draws == 0 && ki.cmds == 0;
        if (fresh) {
            ki.mode = k.ref.mode; ki.w = k.ref.w; ki.h = k.ref.h; ki.first_draw = (u32)g_draws;
            // the upload registry: the upload that covers the block's first byte, and whether it covers the last too
            UpSrc a, z;
            bool fa = upreg_find(k.ref.addr & 0x7FFFF, &a), fz = upreg_find((k.ref.addr + k.ref.nbytes - 1) & 0x7FFFF, &z);
            ki.src_state = fa ? (fz && a.vram == z.vram && a.frame == z.frame && a.len >= k.ref.nbytes ? 2 : 1) : fz ? 1 : 0;
            if (fa) ki.src = a; else if (fz) ki.src = z;
        }
        ki.cmds++;
        if (ki.last_draw != (u32)g_draws || fresh) { ki.draws++; ki.last_draw = (u32)g_draws; }
        add_small(ki.addrs, ki.naddr, k.ref.addr);
        add_small(ki.scenes, ki.nscene, scene_id);
        // the same address holding other texels within the scene: an animated (or reloaded) texture
        u64 sid = (u64)k.ref.addr << 32 | (u64)k.ref.mode << 28 | (u64)(k.ref.w / 8) << 8 | (k.ref.h & 0xFF);
        Slot &sl = g_tex_slots[sid];
        if (sl.seen && sl.scene == scene_id && sl.hash != k.texel_hash) {
            sl.changes++;
            auto &v = g_slot_keys[sid];
            if (std::find(v.begin(), v.end(), sl.key) == v.end()) v.push_back(sl.key);
            if (std::find(v.begin(), v.end(), k.key) == v.end()) v.push_back(k.key);
        }
        sl.seen = true; sl.hash = k.texel_hash; sl.key = k.key; sl.scene = scene_id;
        if (k.ref.mode != 5) {
            u64 pid = sid ^ ((u64)k.ref.colr * 0x9E3779B97F4A7C15ull);
            Slot &ps = g_pal_slots[pid];
            if (ps.seen && ps.scene == scene_id && ps.hash != k.pal_hash) ps.changes++;
            ps.seen = true; ps.hash = k.pal_hash; ps.scene = scene_id;
        }
    }
}
