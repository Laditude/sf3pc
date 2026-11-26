// The headless run's outputs (P1): what a run leaves for the comparisons with the emulator (p0/tools/lockstep_pc.py).
//
// At the V-blank-in that ends frame N (the scheduler's frame count, from 1ST's entry):
// - --dump-at N[,N...] --dump PREFIX: work RAM (PREFIX_fNNNNN.l.bin / .h.bin, 1 MB each, the Saturn's byte order) and the
//   video state as a VDP snapshot (PREFIX_fNNNNN.vdps, the format of tools/vdpsnap.py that runtime/video's renderers read:
//   VDP1 VRAM, VDP2 VRAM, colour RAM, VDP2's registers, VDP1's registers in META);
// - --rng-seed SEED[@ADDR]: the emulator's random state before the start-up's random rolls (below), for lockstep from
//   power-on;
// - --logic-log FILE --logic ADDR:LEN[,ADDR:LEN...]: the game-logic ranges (lockstep's LOGIC, passed by the tool)
//   whenever they changed since the last frame: records {u32 frame, u32 game frame counter, bytes of every range}, after
//   a header "SF3LOGIC", u32 range count, {u32 addr, u32 len} per range. Lockstep's rule compares the sequences of
//   distinct states.
#include "sat.h"
#include "frontend.h"
#include <cctype>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <string>
#include <set>
#include <vector>
#include <fcntl.h>
#include <io.h>

static std::set<u32> g_dump_frames;
static std::string g_dump_prefix = "pc";
static FILE *g_logic;
static std::vector<std::pair<u32, u32>> g_ranges;
static std::vector<u8> g_last;
static bool g_have_last;
struct Poke { u32 frame, addr, value; };
static std::vector<Poke> g_pokes;

// --rng-seed SEED[@ADDR] (test only; docs/DECISIONS.md, "the boot's random seed"): lockstep from power-on with the
// emulator. ADDR is the function that leads to the start-up's random rolls (default 0x0602BBB4, X002's export 10, a
// new game's data: the rolls follow in the next frame); SEED is SGL's random state (0x060FFF3C; sgl_rand16's linear
// congruence) as the emulator had it at the end of the frame in which ADDR was first entered (p0/tools/lockstep_pc.py
// beetle records it). It is written here at the end of the same frame (the V-blank-in after ADDR's first entry), so
// the rolls start from the emulator's numbers whatever the two boots' lengths (the CD's timing decides them). Play
// never uses it: there the boot's length moves the seed, as a drive's timing does on the Saturn.
// SEED,SEED2,...[@ADDR]: the k-th seed at the end of the k-th frame that enters ADDR (a new game enters X002's new-game
// data again, and its rolls follow the frame timing the same way: runtime/scu_dsp/tests/lockstep_input.py).
static const u32 SGL_RANDOM = 0x060FFF3C;
u32 g_seed_addr;                                // sched.cpp's pc_enter compares every entry with it (0: off)
static u32 g_seed_values[8], g_seed_count, g_seed_next, g_seed_fn;
static bool g_seed_armed;

void harness_seed(const char *spec)
{
    char *e = (char *)spec;
    do g_seed_values[g_seed_count++] = strtoul(e + (*e == ','), &e, 16);
    while (*e == ',' && g_seed_count < 8);
    g_seed_addr = g_seed_fn = *e == '@' ? strtoul(e + 1, &e, 16) : 0x0602BBB4u;
}

void harness_seed_entry(void)
{
    g_seed_armed = true;
    g_seed_addr = 0;
}

// --rng-seed-at SEED@ADDR (test only; M2): a second point, as --rng-seed's: SGL's random state SEED written at the end
// of the frame that first enters ADDR (e.g. a battle's start, x007_battle 0x0605A1D0: the emulator's random state
// there, from lockstep_input.py beetle --seed-fn), so a battle continued from a save starts from the emulator's
// numbers whatever frames the two took to reach it
u32 g_seed2_addr;                               // sched.cpp's pc_enter compares every entry with it too (0: off)
static u32 g_seed2_value, g_seed2_fn;
static bool g_seed2_armed;
void harness_seed_at(const char *spec)
{
    char *e;
    g_seed2_value = strtoul(spec, &e, 16);
    g_seed2_addr = g_seed2_fn = *e == '@' ? strtoul(e + 1, &e, 16) : 0;
}
void harness_seed2_entry(void)
{
    g_seed2_armed = true;
    g_seed2_addr = 0;
}

// --poke FRAME:ADDR:VALUE[,...]: a 32-bit word written at the end of FRAME (a test's own change, e.g. the random seed
// the emulator had, to show what a difference comes from)
void harness_poke(const char *list)
{
    for (const char *p = list; *p;) {
        char *e;
        Poke k;
        k.frame = strtoul(p, &e, 10);
        k.addr = strtoul(e + 1, &e, 16);
        k.value = strtoul(e + 1, &e, 16);
        g_pokes.push_back(k);
        p = *e ? e + 1 : e;
    }
}

// --ai-vs-ai FROM (test only; SF3Sync's emu/combat_test.py and autobattle.py rule, there done by the emulator host):
// from frame FROM on, each character on the battlefield (record 0x06033BE0 + 0xB0 x id, id 0-59: +0x99 set, side
// +0x97 = 0, HP +0x82 not 0) gets the AI-controlled flag +0x96 = 1, as S3's side-0 guests have it, so the force
// fights without menus. Written at the end of every frame (SF3Sync's tools write every 30 frames): a unit gets it at
// the frame it becomes eligible, a moment of the game's own, so Beetle's side of a comparison (lockstep_input.py,
// the same rule after each frame) writes it in the same game state.
static u32 g_ai_from;
void harness_ai(const char *spec) { g_ai_from = (u32)strtoul(spec, 0, 10); if (!g_ai_from) g_ai_from = 1; }
void harness_ai_set(bool on) { g_ai_from = on ? 1 : 0; }   // --macro's "ai on|off" (macro.cpp)

static void ai_flags(u32 frame)
{
    if (!g_ai_from || frame < g_ai_from) return;
    for (u32 id = 0; id < 60; id++) {
        u32 r = 0x06033BE0 + 0xB0 * id;
        if (rd8(r + 0x99) && rd8(r + 0x97) == 0 && rd16(r + 0x82)) wr8(r + 0x96, 1);
    }
}

// --hang-frames N (test only; tools/m2_runs.py): the run stops as a hang when for N frames in a row nothing that shows
// the game going on changed: 1ST's game-frame counter (0x06029A18), the game state (0x06030C50, 0x350 bytes), the
// message shown (0x06023B04), the scene's first words (0x0605E000), the field's state (0x060304B0, 0x20 bytes: its
// menu), the player's place (0x06023AD0, 12 bytes) and X003's window table (0x0603BEC0, 12 x 56 bytes: menus and
// messages). A script's presses then show as progress wherever the game takes input (a field left idle with the menu
// opened and closed by the taps is not a hang); a screen that takes no input and never moves on is (1ST's loader
// stalled with the CD buffer full: a black picture that no button changes).
static u32 g_hang_frames, g_hang_last_change;
static u64 g_hang_sig;
void harness_hang(const char *spec) { g_hang_frames = (u32)strtoul(spec, 0, 10); }

static void hang_check(u32 frame)
{
    if (!g_hang_frames) return;
    u64 h = 1469598103934665603ull;
    auto mix = [&](u32 a, u32 n) { const u8 *p = sat_ptr(a); for (u32 i = 0; i < n; i++) h = (h ^ p[i]) * 1099511628211ull; };
    mix(0x06029A18, 4); mix(0x06030C50, 0x350); mix(0x06023B04, 4); mix(0x0605E000, 16);
    mix(0x060304B0, 0x20); mix(0x06023AD0, 12); mix(0x0603BEC0, 12 * 56);
    if (h != g_hang_sig || !g_hang_last_change) { g_hang_sig = h; g_hang_last_change = frame; return; }
    if (frame - g_hang_last_change >= g_hang_frames)
        fatal("hang: no game progress for %u frames (since frame %u: game frame %u, scene %u.%u, message 0x%X)",
              frame - g_hang_last_change, g_hang_last_change, rd32(0x06029A18), rd16(0x06030C60), rd16(0x06030C62),
              rd32(0x06023B04));
}

static void wr_block(FILE *f, const char *tag, const void *p, u32 n)
{
    fwrite(tag, 1, 4, f);
    u8 len[4] = {(u8)n, (u8)(n >> 8), (u8)(n >> 16), (u8)(n >> 24)};
    fwrite(len, 1, 4, f);
    fwrite(p, 1, n, f);
    static const u8 zero[4] = {};
    fwrite(zero, 1, (4 - n % 4) % 4, f);
}

void vdps_write(const char *path, u32 frame)
{
    FILE *f = fopen(path, "wb");
    if (!f) fatal("cannot write %s", path);
    fwrite("SF3VDPS1", 1, 8, f);
    u8 cnt[4] = {6, 0, 0, 0};
    fwrite(cnt, 1, 4, f);
    wr_block(f, "V1RM", sat_ptr(0x25C00000), 0x80000);
    // V1FB: the two frame buffers as the CPU sees them (vdp1fb.cpp: what the CPU wrote and the erase left; the
    // platform doesn't draw VDP1, the renderers draw the snapshot's command list themselves)
    std::vector<u8> fb(vdp1fb_buffer(0), vdp1fb_buffer(0) + 0x40000);
    fb.insert(fb.end(), vdp1fb_buffer(1), vdp1fb_buffer(1) + 0x40000);
    wr_block(f, "V1FB", fb.data(), (u32)fb.size());
    wr_block(f, "V2RM", sat_ptr(0x25E00000), 0x80000);
    wr_block(f, "V2CR", sat_ptr(0x25F00000), 0x1000);
    wr_block(f, "V2RG", sat_ptr(0x25F80000), 0x200);
    char meta[512];
    int n = snprintf(meta, sizeof meta,
                     "tvmr=%u\nfbcr=%u\nptmr=%u\newdr=%u\newlr=%u\newrr=%u\nfb_draw=%d\nsource=sf3pc\nframe=%u\n"
                     "fb_changes=%u\n",
                     rd16(0x25D00000), rd16(0x25D00002), rd16(0x25D00004), rd16(0x25D00006), rd16(0x25D00008),
                     rd16(0x25D0000A), vdp1fb_draw_index(), frame, vdp1fb_change_count());
    wr_block(f, "META", meta, (u32)n);
    fclose(f);
}

void harness_dump_at(const char *list, const char *prefix)
{
    for (const char *p = list; *p;) {
        char *e;
        u32 a = strtoul(p, &e, 10), b = a;
        if (*e == '-') b = strtoul(e + 1, &e, 10);
        for (u32 k = a; k <= b; k++) g_dump_frames.insert(k);
        p = *e ? e + 1 : e;
    }
    g_dump_prefix = prefix;
}

void harness_logic(const char *path, const char *ranges)
{
    for (const char *p = ranges; *p;) {
        char *e;
        u32 a = strtoul(p, &e, 16), n = 0;
        if (*e == ':') n = strtoul(e + 1, &e, 16);
        if (n) g_ranges.push_back({a, n});
        p = *e ? e + 1 : e;
    }
    g_logic = fopen(path, "wb");
    if (!g_logic) fatal("cannot write %s", path);
    fwrite("SF3LOGIC", 1, 8, g_logic);
    u32 k = (u32)g_ranges.size();
    fwrite(&k, 4, 1, g_logic);
    for (auto &r : g_ranges) { fwrite(&r.first, 4, 1, g_logic); fwrite(&r.second, 4, 1, g_logic); }
}

// --control LOG [--control-watch ADDR:LEN,...] (test only; P5, tools/pc_host.py): another program drives the run
// frame by frame, as a test drives an emulator through its host (tools/p5_story.py's story runs: taps that answer the
// screen, the force's battles, a field's exits, walks steered by the leader's place). The program's own output goes to
// LOG; the original stdout carries the reports, stdin the commands. At the end of each frame where a stop is due (the
// first frame, then as the last `c` asked), after the run's own checks (pokes, AI flags, the hang check, the logic
// log) and before the pad's latch, the program writes a report: "FCTL", u32 frame, u32 1ST's game-frame counter, u32 N,
// then the N bytes of the watched ranges (the Saturn's byte order), and reads command lines until a `c`:
//   c N            go on, the next stop at the end of frame + N (N >= 1)
//   r ADDR LEN     read (hex): "RCTL", u32 LEN, the bytes
//   w ADDR HEX     write the bytes (work RAM: a test's own change, as --poke)
//   b PORT BITS    the pad PORT (1, 2) holds BITS (hex, pad.cpp's PAD_* bits) from this latch on, until changed
//   s RANGES       the watched ranges (ADDR:LEN, hex, comma-separated)
//   d PREFIX       work RAM and the VDP snapshot now (PREFIX.l.bin, .h.bin, .vdps: as --dump-at)
//   v PATH         the VDP snapshot alone (a screenshot to render: runtime/video's vdpreplay)
//   q              the run ends here ("frames done")
// End of input ends the run as `q`. The game's time is the counted clock throughout: a stop costs no game time, so a
// controlled run is the run a script giving the same presses at the same frames would make.
static FILE *g_ctl_out;
static u32 g_ctl_next = 1;
static std::vector<std::pair<u32, u32>> g_ctl_watch;

static void ranges_parse(const char *p, std::vector<std::pair<u32, u32>> &out)
{
    out.clear();
    while (*p == ' ') p++;
    while (*p && *p != '\n' && *p != '\r') {
        char *e;
        u32 a = strtoul(p, &e, 16), n = 0;
        if (*e == ':') n = strtoul(e + 1, &e, 16);
        if (n) out.push_back({a, n});
        if (e == p) break;
        p = *e == ',' ? e + 1 : e;
    }
}

void harness_control(const char *log)
{
    fflush(stdout);
    int fd = _dup(1);
    if (fd < 0) fatal("--control: no stdout to report on");
    _setmode(fd, _O_BINARY);
    _setmode(0, _O_BINARY);
    g_ctl_out = _fdopen(fd, "wb");
    if (!freopen(log, "w", stdout)) fatal("--control: cannot write %s", log);
    setvbuf(stdout, NULL, _IONBF, 0);
}

void harness_control_watch(const char *ranges) { ranges_parse(ranges, g_ctl_watch); }

void sched_quit_at(u32 frame);                       // sched.cpp
void dump_ram(const char *prefix);

static void control_stop(u32 frame)
{
    u32 n = 0;
    for (auto &r : g_ctl_watch) n += r.second;
    u32 hdr[4] = {0x4C544346u, frame, rd32(0x06029A18), n};          // "FCTL"
    fwrite(hdr, 4, 4, g_ctl_out);
    for (auto &r : g_ctl_watch) fwrite(sat_ptr(r.first), 1, r.second, g_ctl_out);
    fflush(g_ctl_out);
    static char line[1 << 16];
    for (;;) {
        if (!fgets(line, sizeof line, stdin)) { sched_quit_at(frame); return; }
        char *e;
        switch (line[0]) {
        case 'c': {
            u32 k = strtoul(line + 1, &e, 10);
            g_ctl_next = frame + (k ? k : 1);
            return;
        }
        case 'r': {
            u32 a = strtoul(line + 1, &e, 16), len = strtoul(e, &e, 16);
            u32 h2[2] = {0x4C544352u, len};                           // "RCTL"
            fwrite(h2, 4, 2, g_ctl_out);
            if (len) fwrite(sat_ptr(a), 1, len, g_ctl_out);
            fflush(g_ctl_out);
            break;
        }
        case 'w': {
            u32 a = strtoul(line + 1, &e, 16);
            while (*e == ' ') e++;
            for (; isxdigit((unsigned char)e[0]) && isxdigit((unsigned char)e[1]); e += 2, a++) {
                char hx[3] = {e[0], e[1], 0};
                wr8(a, (u8)strtoul(hx, 0, 16));
            }
            break;
        }
        case 'b': {
            int port = (int)strtoul(line + 1, &e, 10);
            pad_set_live(port == 2 ? 1 : 0, (u16)strtoul(e, &e, 16));
            break;
        }
        case 's': ranges_parse(line + 1, g_ctl_watch); break;
        case 'd': {
            char *p = line + 1;
            while (*p == ' ') p++;
            p[strcspn(p, "\r\n")] = 0;
            dump_ram(p);
            std::string v = std::string(p) + ".vdps";
            vdps_write(v.c_str(), frame);
            break;
        }
        case 'v': {
            char *p = line + 1;
            while (*p == ' ') p++;
            p[strcspn(p, "\r\n")] = 0;
            vdps_write(p, frame);
            break;
        }
        case 'q': sched_quit_at(frame); return;
        default: break;
        }
    }
}

// the V-blank-in that ends frame `frame` (sched.cpp)
void harness_frame(u32 frame)
{
    for (const Poke &k : g_pokes)
        if (k.frame == frame) wr32(k.addr, k.value);
    ai_flags(frame);
    void macro_frame(u32 frame);                    // --macro (macro.cpp, test only)
    macro_frame(frame);
    hang_check(frame);
    if (g_seed_armed) {
        u32 k = g_seed_next++;
        printf("sf3pc: --rng-seed: SGL's random state %08X (was %08X) at the end of frame %u, the frame of 0x%08X's %s "
               "entry\n", g_seed_values[k], rd32(SGL_RANDOM), frame, g_seed_fn, k ? "next" : "first");
        wr32(SGL_RANDOM, g_seed_values[k]);
        g_seed_armed = false;
        if (g_seed_next < g_seed_count) g_seed_addr = g_seed_fn;   // watched again from the next frame on
    }
    if (g_seed2_armed) {
        printf("sf3pc: --rng-seed-at: SGL's random state %08X (was %08X) at the end of frame %u, the frame of 0x%08X's "
               "first entry\n", g_seed2_value, rd32(SGL_RANDOM), frame, g_seed2_fn);
        wr32(SGL_RANDOM, g_seed2_value);
        g_seed2_armed = false;
    }
    if (g_logic) {
        std::vector<u8> cur;
        for (auto &r : g_ranges) { const u8 *p = sat_ptr(r.first); cur.insert(cur.end(), p, p + r.second); }
        if (!g_have_last || cur != g_last) {
            u32 gf = rd32(0x06029A18);
            fwrite(&frame, 4, 1, g_logic);
            fwrite(&gf, 4, 1, g_logic);
            fwrite(cur.data(), 1, cur.size(), g_logic);
            fflush(g_logic);
            g_last.swap(cur);
            g_have_last = true;
        }
    }
    void harness_hash_frame(u32 frame);
    harness_hash_frame(frame);
    if (g_dump_frames.count(frame)) {
        char p[700];
        snprintf(p, sizeof p, "%s_f%05u", g_dump_prefix.c_str(), frame);
        dump_ram(p);
        snprintf(p, sizeof p, "%s_f%05u.vdps", g_dump_prefix.c_str(), frame);
        vdps_write(p, frame);
    }
    if (g_ctl_out && frame >= g_ctl_next) control_stop(frame);
}

// --hash-log FILE --hash ADDR:LEN[,...] (test only; tools/p5_media): the CRC-32 (zlib's) of each range at the end of
// every frame where one changed, a text line "FRAME GAMEFRAME crc crc ..." (a film's decoded picture in work RAM: which
// picture is up at each frame, compared with Beetle's by tools/p5_media/media.py, which hashes the same ranges)
static FILE *g_hash;
static std::vector<std::pair<u32, u32>> g_hash_ranges;
static std::vector<u32> g_hash_last;
static u32 crc32_of(const u8 *p, u32 n)
{
    static u32 t[256];
    if (!t[1]) for (u32 i = 0; i < 256; i++) { u32 c = i; for (int k = 0; k < 8; k++) c = c & 1 ? 0xEDB88320u ^ (c >> 1) : c >> 1; t[i] = c; }
    u32 c = 0xFFFFFFFFu;
    for (u32 i = 0; i < n; i++) c = t[(c ^ p[i]) & 0xFF] ^ (c >> 8);
    return c ^ 0xFFFFFFFFu;
}
void harness_hash(const char *path, const char *ranges)
{
    for (const char *p = ranges; *p;) {
        char *e;
        u32 a = strtoul(p, &e, 16), n = 0;
        if (*e == ':') n = strtoul(e + 1, &e, 16);
        if (n) g_hash_ranges.push_back({a, n});
        p = *e ? e + 1 : e;
    }
    g_hash = fopen(path, "w");
    if (!g_hash) fatal("cannot write %s", path);
}
void harness_hash_frame(u32 frame)
{
    if (!g_hash) return;
    std::vector<u32> cur;
    for (auto &r : g_hash_ranges) cur.push_back(crc32_of(sat_ptr(r.first), r.second));
    if (cur == g_hash_last) return;
    fprintf(g_hash, "%u %u", frame, rd32(0x06029A18));
    for (u32 c : cur) fprintf(g_hash, " %08x", c);
    fputc('\n', g_hash);
    g_hash_last.swap(cur);
}

void harness_close(void)
{
    if (g_logic) { fclose(g_logic); g_logic = 0; }
    if (g_hash) { fclose(g_hash); g_hash = 0; }
}
