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
#include "plat.h"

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

extern "C" u32 sf3_pc_wide_pad, sf3_pc_wide_bars;     // game_abi.cpp (W0 A)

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
    // (W0 A) the widescreen's sides, for vdpview (written only when set: the 4:3 snapshots stay as they were)
    if ((sf3_pc_wide_pad || sf3_pc_wide_bars) && n > 0 && n < (int)sizeof meta)
        n += snprintf(meta + n, sizeof meta - n, "wide_pad=%u\nwide_bars=%u\n", sf3_pc_wide_pad <= 120 ? sf3_pc_wide_pad : 120,
                      sf3_pc_wide_bars ? 1u : 0u);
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
//   f ADDR A0..A3  (15 Dec 2026, SYNTHETIC) the game's function at ADDR (an ORIG address of a resident module) called now with up to four
//                  arguments (hex): "RCTL", u32 8, u32 1 (found; 0 not resident, nothing called), s32 its result; logged to the
//                  program's output ("sf3pc: SYNTHETIC call"). A test's own act, as `w`: the game never makes the call here
//   q              the run ends here ("frames done")
// End of input ends the run as `q`. The game's time is the counted clock throughout: a stop costs no game time, so a
// controlled run is the run a script giving the same presses at the same frames would make.
static FILE *g_ctl_out;
static u32 g_ctl_next = 1;
void *disp_unit_fn(u32 a);                           // dispatch.cpp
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
    int fd = plat_dup(1);
    if (fd < 0) fatal("--control: no stdout to report on");
    plat_binary(fd);
    plat_binary(0);
    g_ctl_out = plat_fdopen(fd, "wb");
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
        case 'f': {
            u32 a = strtoul(line + 1, &e, 16);
            s32 v[4] = {0, 0, 0, 0};
            for (int i = 0; i < 4; i++) v[i] = (s32)strtoul(e, &e, 16);
            void *fn = disp_unit_fn(a);
            s32 r = fn ? ((s32 (*)(s32, s32, s32, s32))fn)(v[0], v[1], v[2], v[3]) : 0;
            printf("sf3pc: SYNTHETIC call 0x%08X(%X, %X, %X, %X) at frame %u: %s %d\n", a, (u32)v[0], (u32)v[1], (u32)v[2], (u32)v[3], frame,
                   fn ? "returned" : "not resident, not called", (int)r);
            u32 h2[4] = {0x4C544352u, 8, fn ? 1u : 0u, (u32)r};      // "RCTL"
            fwrite(h2, 4, 4, g_ctl_out);
            fflush(g_ctl_out);
            break;
        }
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


// --pc-obj-watch / --pc-obj-fill FRAME (test only; wide ids phase 4, X005's object pool): the watch counts, every frame, the slots in use of
// the pool (the base is the game's own export-27 word 0x0603CA44, N slots = pc_objects, 0 = 80) and where the highest used slot is; the
// fill (SYNTHETIC: not a state the game makes) writes, at the end of FRAME, an idle record into every free slot below 80 (script word
// 0x0604156C, the paused byte +99 set: it runs nothing), so what the game allocates afterwards lands past 80 when the pool is wider
extern "C" u32 pc_objects;
static bool g_obj_watch;
static u32 g_obj_fill_frame;
static u32 g_obj_max_used, g_obj_hi_slot, g_obj_hi_frame, g_obj_frames, g_obj_pool_n, g_obj_last_used = 0xFFFFFFFFu, g_obj_log_n;
static bool g_obj_log;
void harness_obj_log(void) { g_obj_log = true; g_obj_watch = true; }   // --pc-obj-log: every change of the slots in use (the first 600)
void harness_obj_watch(void) { g_obj_watch = true; }
void harness_obj_fill(const char *frame) { g_obj_fill_frame = (u32)strtoul(frame, 0, 10); g_obj_watch = true; }
static void obj_frame(u32 frame)
{
    if (!g_obj_watch) return;
    u32 base = rd32(0x0603CA44), n = pc_objects == 0 ? 80 : (pc_objects > 256 ? 256 : pc_objects);
    if (!mem_mapped(base) || !mem_mapped(base + 116 * n - 1)) return;
    if (g_obj_fill_frame && frame == g_obj_fill_frame) {
        u32 k = 0;
        for (u32 i = 0; i < 80 && i < n; i++)
            if (!rd32(base + 116 * i)) { wr32(base + 116 * i, 0x0604156C); wr8(base + 116 * i + 99, 1); k++; }
        printf("sf3pc: --pc-obj-fill: frame %u, %u free slots below 80 filled (SYNTHETIC)%s", frame, k, "\n");
    }
    u32 used = 0, hi = 0;
    for (u32 i = 0; i < n; i++)
        if (rd32(base + 116 * i)) { used++; hi = i + 1; }
    if (g_obj_log && used != g_obj_last_used && g_obj_log_n++ < 600) printf("sf3pc: objects: frame %u: %u slots in use, highest used slot number %u%s", frame, used, hi, "\n");
    g_obj_last_used = used;
    g_obj_pool_n = n; g_obj_frames++;
    if (used > g_obj_max_used) g_obj_max_used = used;
    if (hi > g_obj_hi_slot) { g_obj_hi_slot = hi; g_obj_hi_frame = frame; }
}
static void obj_report(void)
{
    if (g_obj_watch)
        printf("sf3pc: objects: pool of %u, most slots in use %u, highest used slot number %u (first reached at frame %u), %u frames watched%s",
               g_obj_pool_n, g_obj_max_used, g_obj_hi_slot, g_obj_hi_frame, g_obj_frames, "\n");
}



// --pc-fx-set FRAME:spell|special:ID:BLOCK[,...] and --pc-fx-probe FRAME:K[,...] (test only; wide ids phase 4, the effect slot tables): the set writes
// the platform's data for one slot (PC_SZ_FX_SPELL 0x24048000 / PC_SZ_FX_SPECIAL 0x24068000, a block number a s16) at the end of FRAME, SYNTHETIC; the
// probe calls X014's x014_effect_slot (0x06098F28, resident in a combat) with K and prints the block it answers. A spell above the original's
// count (OPT_WIDE_SPELLS) takes its full id from X013's noted word (0x231E0000): K = id | 0x4000000 sets that word to id first, then calls with the byte
struct FxSet { u32 frame, kind, id, block; };
struct FxProbe { u32 frame, k; };
static std::vector<FxSet> g_fx_sets;
static std::vector<FxProbe> g_fx_probes;
void harness_fx_set(const char *list)
{
    for (const char *p = list; *p;) {
        char *e;
        FxSet f;
        f.frame = strtoul(p, &e, 10);
        f.kind = e[1] == 's' && e[2] == 'p' && e[3] == 'e' && e[4] == 'l' ? 0 : 1;
        e = strchr(e + 1, ':');
        if (!e) break;
        f.id = strtoul(e + 1, &e, 0);
        f.block = strtoul(e + 1, &e, 0);
        g_fx_sets.push_back(f);
        p = *e ? e + 1 : e;
    }
}
void harness_fx_probe(const char *list)
{
    for (const char *p = list; *p;) {
        char *e;
        FxProbe f;
        f.frame = strtoul(p, &e, 10);
        f.k = strtoul(e + 1, &e, 0);
        g_fx_probes.push_back(f);
        p = *e ? e + 1 : e;
    }
}
static void fx_frame(u32 frame)
{
    for (const FxSet &f : g_fx_sets)
        if (f.frame == frame) {
            u32 at = (f.kind ? 0x24068000u : 0x24048000u) + 2 * f.id;
            printf("sf3pc: --pc-fx-set: frame %u, %s slot %u: block %d -> %u (SYNTHETIC)%s", frame, f.kind ? "special" : "spell", f.id, (s16)rd16(at), f.block, "\n");
            wr16(at, (u16)f.block);
        }
    for (const FxProbe &f : g_fx_probes)
        if (f.frame == frame) {
            typedef s32 (*fn_t)(s32);
            fn_t fn = (fn_t)pc_fn(0x06098F28);
            if (!fn) { printf("sf3pc: --pc-fx-probe: frame %u: X014 is not resident%s", frame, "\n"); continue; }
            u32 k = f.k;
            if (k & 0x4000000u) { wr16(0x231E0000u, (u16)(k & 0xFFFF)); k &= 0xFF; }
            printf("sf3pc: --pc-fx-probe: frame %u, effect slot (word 0x%X) = block %d%s", frame, f.k, fn((s32)k), "\n");
        }
}

extern "C" u32 pc_view_blocks;

// --pc-atlas-watch (test only; wide ids phase 4, the view window's atlas): X006's cell atlas (texture handle 0x100: 4W x 4W cells of 8 bytes, 128 W W bytes)
// is allocated from 1ST's texture heap (TEX_MAP 0x06028320: 0x70D blocks of 256 bytes from 0x25C0C300, -1 free). Every frame its blocks are counted; when
// the count changes it logs the atlas's size, where it is, and the heap's free blocks and longest free run. A scene that finds no room would show 0 blocks
// with the window's header (the heap's longest run before the allocation is the one that matters; it is logged at each change too)
static bool g_atlas_watch;
void harness_atlas_watch(void) { g_atlas_watch = true; }
static u32 g_atlas_last = 0xFFFFFFFFu, g_atlas_free_before, g_atlas_run_before, g_atlas_max_blocks, g_atlas_changes;
static void atlas_frame(u32 frame)
{
    if (!g_atlas_watch) return;
    u32 n100 = 0, free_n = 0, run = 0, best = 0;
    for (u32 i = 0; i < 0x70D; i++) {
        s16 v = (s16)rd16(0x06028320 + 2 * i);
        if (v == 0x100) n100++;
        if (v == -1) { free_n++; run++; if (run > best) best = run; } else run = 0;
    }
    if (n100 != g_atlas_last) {
        if (n100) { g_atlas_changes++; if (n100 > g_atlas_max_blocks) g_atlas_max_blocks = n100; }
        printf("sf3pc: --pc-atlas-watch: frame %u: the atlas (handle 0x100) holds %u blocks (%u bytes) at 0x%08X; texture heap: %u of 1805 blocks free, longest free run %u blocks (%u bytes); window W = %u%s",
               frame, n100, n100 * 256, rd32(0x060489CC), free_n, best, best * 256, pc_view_blocks ? pc_view_blocks : 8u, "\n");
        g_atlas_last = n100;
    }
}

// the V-blank-in that ends frame `frame` (sched.cpp)
void harness_frame(u32 frame)
{
    obj_frame(frame);
    atlas_frame(frame);
    fx_frame(frame);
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
u32 crc32_of(const u8 *p, u32 n)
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
    obj_report();
    if (g_logic) { fclose(g_logic); g_logic = 0; }
    if (g_hash) { fclose(g_hash); g_hash = 0; }
}
