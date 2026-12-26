// sf3pc: the native PC build's P0 spike (docs/PC_NATIVE.md): 1ST, X001 and X002's C on the Saturn's memory map.
//
//   sf3pc DISC.cue|FOLDER [--stop ADDR[:N] --dump PREFIX] [--trace FILE] [--frames N] [--vdp2 DIR] [--layout]
//                  [--dump-at N[-M][,...] --dump PREFIX] [--logic-log FILE --logic ADDR:LEN[,...]]
//                  [--poke FRAME:ADDR:VALUE[,...]] [--rng-seed SEED[,SEED...][@ADDR]] [--input FILE]
//                  [--ai-vs-ai FROM] [--hang-frames N] [--control LOG [--control-watch RANGES]] [--low-log]
//                  [--headless | --window] [the window's options: runtime/app/frontend.cpp]
//
// DISC.cue: the player's disc image; FOLDER: an installed folder (tools/installer, docs/INSTALL.md: the disc as files,
// cdfile.cpp's folder mode; an install folder runs its S3). Does what the BIOS does before 1ST runs (IP.BIN to
// 0x06002000, 1ST.BIN, file 2, to 0x06004000, from the player's disc), then 1ST's entry (0x06004000, hand-written: SR 0xF0, GBR 0x060FFC00, the cache control byte, the byte at
// 0x0600402C, then main 0x0601019C). --stop: at the N-th entry of the function at ADDR (default 1), work RAM goes to
// PREFIX.l.bin / PREFIX.h.bin and the run ends (compared with pc/tools/beetle_point.py's by pc/tools/ramcmp.py).
// --trace: every ORIG() function's entry as 32-bit addresses. --frames: stop after N frames; --vdp2: the VDP2 view
// each frame into DIR. --layout: the process's address layout after the mapping. --dump-at, --logic-log, --poke,
// --rng-seed: harness.cpp (work RAM and VDP snapshots at chosen frames; the game-logic ranges whenever they change,
// for lockstep; the emulator's random state for lockstep from power-on). --input FILE: scripted pad input (pad.cpp).
// --ai-vs-ai, --hang-frames (test only, harness.cpp): the force's units AI-controlled from a frame on, as SF3Sync's
// AI-vs-AI test battles have them; a stop when nothing shows the game going on for N frames (tools/m2_runs.py).
// --control (test only, harness.cpp): another program drives the run frame by frame over stdin/stdout (tools/pc_host.py).
// --low-log (test only, io.cpp): every access to the BIOS's area (0x00000000-0x0007FFFF and its bus mirrors) logged.
//
// The 64-bit program opens a window (runtime/app: the GPU renderer, real-time pacing, keyboard and pads) unless
// --headless is given, or a test output (--stop, --trace, --vdp2, --dump-at, --logic-log) is asked for without
// --window: then it runs headless on the counted clock, as fast as it goes. M2 (32-bit) is always headless.
//
// Saves (saves.h, docs/SAVES.md): --saves DIR (default sf3pc.ini's [saves] folder, else the per-user folder:
// SDL_GetPrefPath("SF3Sync", "SF3PC") + "saves", %APPDATA%\SF3Sync\SF3PC\saves on Windows; a portable program (portable.txt
// beside it): its own saves folder), --cartridge 0|1 (the backup
// cartridge beside the internal memory; default on), --rtc now|YYYY-MM-DD[THH:MM[:SS]] (the SMPC clock's start: play
// the local time, headless 2026-11-22 12:00). Without a disc:
//   sf3pc64 --import-saves FILE [--import-saves FILE ...] [--to internal|cartridge] [--replace] [--saves DIR]
//   sf3pc64 --list-saves FILE          (what an image holds; nothing imported)
//   sf3pc64 --export-saves FILE --format bkr|bcr|bkr-expanded|internal-interleaved|cart-interleaved
//           [--from internal|cartridge] [--saves DIR]
// --disc-cache 0|1: the disc image read through its RAM copy (default 1; cdfile.cpp).
//
// --cpu-budget N (1-16; sched.cpp, PC_NATIVE.md 17): the master's counted work at 1/N, so a frame whose work exceeds
// the Saturn's budget waits for fewer V-blanks (the Saturn's slowdown, less of it). Play (the window) takes it from the
// command line, else sf3pc.ini's [run] cpu_budget, else CPU_BUDGET_PLAY; headless runs (tests, the nightly, parity
// runs) only from the command line, else 1. --fn-log FILE --fn ADDR[,...] and --profile FILE[@ADDR:MASK] (test only,
// sched.cpp): the listed functions' entries with the frame and line; the counted work by function.
//
// --quick-enemy-turns 0|1 (quickturns.cpp, PC_NATIVE.md 17): the AI's own one-frame waits in x012_ai_set_points,
// x012_ai_choose and the target scans skipped. Play: the command line, else sf3pc.ini's [run] quick_enemy_turns, else 1;
// headless runs only from the command line, else 0.
//
// Switches (P8, switches.cpp, PC_NATIVE.md 19): --opt NAME[=N][,...] and --opts FILE (a preset or an image's
// .sf3sync.json) set the game C's switches' runtime flags before the game starts. Without a --opts FILE the 64-bit
// program takes sf3pc.ini's [run] opts as one (the launcher's last profile, docs/INSTALL.md "The launcher"): a file that
// can't be read is said on stdout and the start goes on with the install's own switches. --list-switches: every switch
// of this build as JSON (name, default, fixed or runtime, class), no disc needed (switches.cpp).
// The translation's engine values (transl_values.cpp): --trv-dir DIR (trv_<S3|S1|S2|PD>.json; default: translation/ beside the install's
// disc folder), --no-trv (the originals' values).
#include "sgltap.h"
#include "sat.h"
#include "frontend.h"
#include "saves.h"
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <ctime>
#include <string>
#include <vector>
#include "plat.h"
extern "C" u32 pc_view_blocks;
extern "C" u32 sf3_pc_depot_most;                                // game_abi.cpp (P1b A)
extern "C" u32 sf3_pc_wide_bars;                                 // game_abi.cpp (W0 A): cleared at a soft reset
extern "C" bool pc_size_set(const char *, unsigned long);   // game_abi.cpp: --pc-size (wide ids phase 4)

void sched_frames(u32 n, const char *vdp2_dir);
void trace_last(int n);
void disc_cache_mode(int m);                                      // cdfile.cpp
void rtc_set_start(int y, int mo, int d, int h, int mi, int s);   // io.cpp
#ifdef SF3PC_FRONTEND
int frontend_arg(int argc, char **argv, int i);                   // runtime/app/frontend.cpp: its options (args taken)
int frontend_run(const char *disc, void *(*start_game)(void));    // the window on this thread; the game on its own
bool frontend_interp_test_on(void);                               // TEST (P25/P26): --interp-test FILE given
int frontend_interp_test(void *(*start_game)(void));             // the in-between path in a headless run, no window
std::string frontend_saves_ini(int *cartridge);                   // sf3pc.ini's [saves] folder ("": none) and cartridge
std::string frontend_saves_default(void);                         // SDL's preference path + "saves"
std::string frontend_run_opts_ini(void);                          // sf3pc.ini's [run] opts ("": none): the launcher's last profile
std::string frontend_run_banks_ini(void);                         // sf3pc.ini's [run] banks ("": none): that profile's own data
int frontend_update_ini(void);                                    // --update-ini: sf3pc.ini's missing settings added (-1: not asked)
int frontend_cpu_budget_ini(void);                                // sf3pc.ini's [run] cpu_budget (-1: none, empty)
int frontend_quick_turns_ini(void);                               // sf3pc.ini's [run] quick_enemy_turns (-1: none, empty)
int frontend_depot_most_ini(void);                                // sf3pc.ini's [run] depot_most (-1: none, empty)
int frontend_wide_pad_ini(void);                                  // (W0 A) sf3pc.ini's [video] shape: the widescreen's side width
extern "C" u32 sf3_pc_wide_pad;                                   // game_abi.cpp (W0 A)
void frontend_start_refused(const char *why);                     // a play start refused before the game: the message in a box
void frontend_no_boxes(void);                                     // --play-settings (TEST): those messages in the console only
int frontend_display_rates(void);                                 // --display-rates (the launcher, F3): the displays' refresh rates as JSON
int frontend_gpu_check(void);                                     // --gpu-check: the graphics driver chosen and checked, then exit (-1: not asked)
#endif
extern "C" const char *sf3_opt_conflict(void);                    // the build's opts.cpp: the message of a dropped #error check that holds, else 0
bool sound_option(int argc, char **argv, int *i);                 // runtime/audio/sound.cpp: its options
void sound_init(void);
void shop_test_set(const char *spec);                              // shoptest.cpp (TEST, SYNTHETIC)
void quick_turns_set(int on);                                     // quickturns.cpp
void backdrop_pal_set(int on);                                    // bdpal.cpp: the combat backdrop's palette kept for its V-blank
void sched_profile(const char *spec);                             // sched.cpp (test only)
void sched_fn_log(const char *path);
void sched_fn_list(const char *list);

// the play-time CPU budget when neither --cpu-budget nor sf3pc.ini sets one: 4, the owner's call (DECISIONS.md, 26 Nov
// 2026 round 3; PC_NATIVE.md 17). Headless runs always default to 1 (the Saturn's slowdown, as the tests compare it).
static const int CPU_BUDGET_PLAY = 4;
// (P29 A, the owner 15 Dec 2026, DECISIONS.md round 33) a play start's field map window, blocks across, when the command line gives
// none (--pc-view-blocks, --pc-size view_blocks): 16. The game's own 8 leaves far ground the camera sees undrawn, the sea under the
// map showing (the Synchronology's opening flyover, S3's ship 43.4). Headless runs keep the game's own 8 unless given.
static const u32 PC_VIEW_BLOCKS_PLAY = 16;
// (P1b A, the owner 15 Dec 2026, DECISIONS.md rounds 9 and 33: 99 of one item in the depot and the deals in every edition but Base) a play
// start's depot most when the command line gives none (--pc-size depot_most) and sf3pc.ini's [run] depot_most is empty: 99. The launcher
// writes 9 for the Base editions. Headless runs keep the Saturn's 9 unless given (SF3 Decomp pc_sizes.h PC_DEPOT_MOST)
static const u32 PC_DEPOT_MOST_PLAY = 99;
#ifndef SF3PC_VERSION
#define SF3PC_VERSION "sf3pc (unknown build)"
#endif
#ifndef SF3SYNC_COMMIT
#define SF3SYNC_COMMIT "unknown"
#endif

// A portable install (docs/INSTALL.md "Portable installs"): the file portable.txt beside the program. Then the install
// folder (the program's own) holds everything the player's data is: the game's files, sf3pc.ini and input.ini, saves/,
// logs/ (crash logs) and screenshots/, and nothing is read from or written to the user's APPDATA. "" when the program
// is not portable; else the folder with its trailing backslash. The command line (--saves, --install-pointer,
// --config, --input-map, --shots) and the environment (SF3PC_INSTALL_POINTER) still win.
std::string portable_dir(void)
{
    static std::string dir;
    static bool done = false;
    if (done) return dir;
    done = true;
    std::string d = plat_exe_dir();
    if (d.empty() || !plat_exists(d + "portable.txt")) return dir;
    dir = d;
    return dir;
}

// the save folder when neither --saves nor the ini names one, asked for when the game first uses its saves (the
// 32-bit build has no SDL: the same place by hand)
static std::string saves_default(void)
{
    if (!portable_dir().empty()) return portable_dir() + "saves" PLAT_SEP;
#ifdef SF3PC_FRONTEND
    return frontend_saves_default();
#else
    std::string d = plat_user_data_dir();
    if (d.empty()) return "saves/";
    return d + "saves" PLAT_SEP;
#endif
}

// The install the program runs from when it is started with no disc or folder: the installer's pointer file
// (tools/installer/sf3install.py, docs/INSTALL.md), JSON {"format": 1, "install": "FOLDER", ...}. Named by
// --install-pointer FILE, else the environment's SF3PC_INSTALL_POINTER, else (a portable program: its own folder, no pointer)
// %APPDATA%\SF3Sync\SF3PC\install.json
// (beside the default save folder). Only the "install" string is read (JSON's escapes: \\ \" \/ \n \t \uXXXX).
static std::string install_pointer_path(const std::string &arg)
{
    if (!arg.empty()) return arg;
    const char *e = getenv("SF3PC_INSTALL_POINTER");
    if (e && *e) return e;
    std::string d = plat_user_data_dir();
    if (d.empty()) return "install.json";
    return d + "install.json";
}

static bool install_from_pointer(const std::string &arg, std::string &folder, std::string &why)
{
    // a portable program's install is its own folder, unless a pointer is named (--install-pointer, the environment)
    const char *pe = getenv("SF3PC_INSTALL_POINTER");
    if (arg.empty() && !(pe && *pe) && !portable_dir().empty()) {
        folder = portable_dir();
        while (folder.size() > 3 && (folder.back() == '\\' || folder.back() == '/')) folder.pop_back();
        fprintf(stderr, "sf3pc: no disc given: the portable install %s (portable.txt beside the program)\n", folder.c_str());
        return true;
    }
    std::string path = install_pointer_path(arg);
    FILE *f = fopen(path.c_str(), "rb");
    if (!f) { why = "no disc or folder given and no install pointer at " + path + " (the installer writes it; or name a disc or an install folder)"; return false; }
    std::string t;
    char buf[4096];
    size_t n;
    while ((n = fread(buf, 1, sizeof buf, f)) > 0) t.append(buf, n);
    fclose(f);
    size_t k = t.find("\"install\"");
    size_t c = k == std::string::npos ? k : t.find(':', k + 9);
    size_t q = c == std::string::npos ? c : t.find('"', c + 1);
    if (q == std::string::npos) { why = path + ": no \"install\" in the pointer"; return false; }
    std::string r;
    for (size_t i = q + 1; i < t.size() && t[i] != '"'; i++) {
        if (t[i] != '\\' || i + 1 >= t.size()) { r += t[i]; continue; }
        char ch = t[++i];
        if (ch == 'u' && i + 4 < t.size()) {
            unsigned v = (unsigned)strtoul(t.substr(i + 1, 4).c_str(), 0, 16);
            i += 4;
            if (v < 0x80) r += (char)v;
            else if (v < 0x800) { r += (char)(0xC0 | v >> 6); r += (char)(0x80 | (v & 63)); }
            else { r += (char)(0xE0 | v >> 12); r += (char)(0x80 | ((v >> 6) & 63)); r += (char)(0x80 | (v & 63)); }
        } else r += ch == 'n' ? '\n' : ch == 't' ? '\t' : ch;
    }
    if (r.empty()) { why = path + ": the pointer's \"install\" is empty"; return false; }
    folder = r;
    fprintf(stderr, "sf3pc: no disc given: the install %s (pointer %s)\n", r.c_str(), path.c_str());
    return true;
}

static int device_arg(const char *s)
{
    if (!strcmp(s, "internal")) return saves::DEV_INTERNAL;
    if (!strcmp(s, "cartridge") || !strcmp(s, "cart")) return saves::DEV_CART;
    fprintf(stderr, "sf3pc: a device is internal or cartridge, not %s\n", s);
    exit(1);
}

// a fault in the game's C: where, which address it touched, and the calls that led there
static void on_fault(const PlatFault &f)
{
    fprintf(stderr, "sf3pc: exception %08lX at %p", f.code, f.pc);
    if (f.has_addr) fprintf(stderr, " (%s %p)", f.write ? "write" : "read", (void *)f.addr);
    fprintf(stderr, "\n");
    trace_last(24);
    fflush(stderr);
}

static void load_file(const char *name, u32 to)
{
    u32 lba, size;
    int id;
    if (!disc_file(name, &lba, &size, &id)) fatal("%s is not on the disc", name);
    std::vector<u8> buf((size + 2047) & ~2047u);
    disc_read(lba, (u32)buf.size() / 2048, buf.data());
    memcpy(sat_ptr(to), buf.data(), size);
    void residency_load(int id, u32 pos, u32 to, u32 n);   // dispatch.cpp
    residency_load(id, 0, to, size);
}

// the BIOS's part: the boot code (IP.BIN: the first 16 sectors) and the first file
static void boot_files(void)
{
    std::vector<u8> ip(16 * 2048);
    disc_read(0, 16, ip.data());
    u32 ipsize = (u32)ip[0xE0] << 24 | (u32)ip[0xE1] << 16 | (u32)ip[0xE2] << 8 | ip[0xE3];
    if (ipsize > ip.size()) ipsize = (u32)ip.size();
    memcpy(sat_ptr(0x06002000), ip.data(), ipsize);
    load_file("1ST.BIN", 0x06004000);
}

// ---- 1ST's entry, at the start and at the game's soft reset ----
// 1ST's entry (0x06004000, hand-written; the BIOS jumps there once 1ST.BIN is in) sets SR 0xF0, its stack, the cache
// control byte, the byte at 0x0600402C and GBR, then jumps to main 0x0601019C, never to come back. The game jumps there
// again for its soft reset: A+B+C held, then Start with them (1ST's frame interrupt s1st_frame_irq, 0x06010EDC; armed
// by a scene that sets s1st_restart, 0x06011684, at 0x060214C8, as Gabriel's room does) ends in s1st_restart, which
// stops the sound and the DSP, clears VDP1's VRAM and calls 0x06004000 from inside the V-blank-in interrupt: the old
// stack is left as it is and main starts over, the work RAM as the game left it (main clears what it clears; the byte
// 0x060214D0, set by the frame interrupt, is how X002's main loop knows a reset happened: Start still held continues the
// last saved game, released goes to the title). With no function set there (the title, the opening films; all four
// still held when the frame interrupt reads the pad again after a reset) the frame interrupt calls the BIOS's
// 0x0600026C instead (the Saturn's system menu; the PC has none: bios.cpp sys_reset takes the soft reset a released
// reset takes, to the title, SR1).
// On the PC the entry is a host function at 0x06004000 (bios.cpp) and game_restart leaves the game thread's host stack
// as the Saturn's jump leaves its stack: a non-local jump back to game_thread (no unwinding: nothing on the frames left
// behind holds a lock, and what they would have put back on their way out is put back here), which runs the entry
// and main again.
extern "C" u32 pc_ssp;                    // the PC stack's pointer (m3/src/memmap.cpp; M2: 0, its C uses the host stack)
static void *g_entry_jb[5];               // __builtin_setjmp's buffer: game_thread's own frame, which never returns
static bool g_entry_ready;
static u32 g_entry_ssp;                   // the PC stack's pointer as the game began
static unsigned g_restarts[2];            // soft resets (the game's jumps to its entry), of them through the BIOS's reset

void restart_report(void)                 // sched.cpp's run report
{
    if (g_restarts[0] || g_restarts[1])
        printf("sf3pc: soft resets: %u to 1ST's entry, %u through the BIOS (to the title)\n", g_restarts[0], g_restarts[1]);
}

// bios.cpp sys_reset: the BIOS's reset from the frame interrupt, about to take the game's soft reset to the title
void restart_from_bios(void)
{
    g_restarts[1]++;
    printf("sf3pc: the BIOS's reset (0x0600026C) at frame %u: the game's soft reset to the title (the PC has no system "
           "menu)\n", g_frames);
}

[[noreturn]] void game_restart(void)
{
    if (!g_entry_ready) fatal("1ST's entry (0x06004000) called before the game started");
    g_restarts[0]++;
    printf("sf3pc: soft reset: 1ST's entry (0x06004000) again at frame %u\n", g_frames);
    void sched_restart(void), kept_restart(void);
    sched_restart();                      // no interrupt in service: the handlers left behind never return
    kept_restart();                       // no kept code running: its interpreted frames are left behind too
    sgltap_restart();                     // no scene list holds: the old game's lists are not what VDP1 will draw
    void gamecopy_restarted(void);
    gamecopy_restarted();                 // (SL6) the restart that loads a game save from the Esc menu: Start alone from here
    sf3_pc_wide_bars = 0;                 // (W0 A) the side bars belong to the screen the reset left (battle preparation, the emblem)
    pc_ssp = g_entry_ssp;                 // the C's escaping slots of the frames left behind
    __builtin_longjmp(g_entry_jb, 1);
}

// 1ST's entry, then its main (again after a soft reset: game_restart)
static void game_thread(void *)
{
    g_entry_ssp = pc_ssp;
    if (__builtin_setjmp(g_entry_jb)) {
        // (back from game_restart: this frame is the entry's again)
    }
    g_entry_ready = true;
    pc_sr_set(0xF0);
    pc_gbr_set(0x060FFC00);
    pc_io_wr8(0xFFFFFE92, 0x11);
    wr8(0x0600402C, 0);
    ((void (*)(void))pc_fn(img_fn(0x0601019C)))();
    printf("sf3pc: 1ST's main returned\n");
}

// the game's thread in the 64-bit build: a thread of its own with a large stack (the game's C, the platform under it,
// and kept code with the host calls it makes nest deeply)
// (13 Dec 2026, PC saves) with the fixed-address layout (m3/src/memmap.cpp) the game's C runs on a native stack at a fixed
// address (snapshot.cpp copies it into a save, and puts it back in the next run where it was): the thread starts on a
// small system stack and moves there at once (snapshot.cpp snap_stack_call); the restore's own stack is that area's
// lowest MB
static void game_thread_fixed(void *)
{
    size_t size;
    u8 *lo = (u8 *)mem_game_stack(&size);
    void snap_stack_call(void *top, void (*fn)(void *), void *arg, void *limit);
    if (lo) snap_stack_call(lo + size, game_thread, NULL, lo);
    else game_thread(NULL);
}

static void *start_game(void)
{
    size_t size;
    bool fixed = mem_fixed() && mem_game_stack(&size);
    return plat_thread_start(fixed ? game_thread_fixed : game_thread, NULL, fixed ? 1u << 20 : 32u << 20);
}

// TEST HOOK: a test entry linked into the program (tests/pc_funcdiff) sets this; it answers -1 for a command line
// that isn't its own
int (*g_test_main)(int argc, char **argv);

int main(int argc, char **argv)
{
    if (g_test_main) { int r = g_test_main(argc, argv); if (r >= 0) return r; }   // TEST HOOK
    setvbuf(stdout, NULL, _IONBF, 0);
    plat_fault_handler(on_fault);
    const char *disc = 0, *dump = "pc", *vdp2 = 0, *dump_at = 0, *logic_log = 0, *logic = "";
    u32 stop = 0, nth = 1, frames = 0;
    bool cart_check = false, layout = false, headless = false, window = false, test_out = false;
    bool play_settings = false;                               // --play-settings (TEST)
    bool view_given = false;                                  // --pc-view-blocks or --pc-size view_blocks on the command line
    bool depot_given = false;                                 // --pc-size depot_most on the command line
    bool wide_given = false;                                  // --pc-size wide_pad on the command line
    std::string saves_dir, export_path, export_fmt, rtc, pointer_arg, install_dir, trv_dir, wc_file, itx_file, snow_file;
    bool no_trv = false;
    std::vector<std::pair<bool, const char *>> opt_args;      // --opt / --opts in order (a file: true)
    std::vector<std::string> imports, lists;
    int to = -1, from = -1, cart = -1, budget = -1, quick = -1, pal_guard = 1;
    bool replace = false;
    const char *sgl_cap = 0, *sgl_mode = 0, *sgl_frames = 0, *sgl_check = 0, *tex_report = 0, *sgl_nat_check = 0, *hd_pack = 0, *tex_dump = 0, *sgl_e2 = 0, *shop_spec = 0;
    int sgl_native = -1;
    bool sgl_tap_selftest = false, vacated_watch = false;
    const char *check_install = 0;
    for (int i = 1; i < argc; i++) {
        if (!strcmp(argv[i], "--saves") && i + 1 < argc) saves_dir = argv[++i];
        else if (!strcmp(argv[i], "--list-switches")) { int switches_list(const char *); return switches_list(SF3PC_VERSION); }   // (launcher) switches.cpp
        else if (!strcmp(argv[i], "--display-rates")) {          // (launcher, F3) each display's refresh rate as JSON, no disc needed
#ifdef SF3PC_FRONTEND
            return frontend_display_rates();
#else
            fprintf(stderr, "sf3pc: --display-rates needs the window's build\n");
            return 1;
#endif
        }
        else if (!strcmp(argv[i], "--check-install") && i + 1 < argc) check_install = argv[++i];   // (bankguard) the installer's check
        else if (!strcmp(argv[i], "--install-pointer") && i + 1 < argc) pointer_arg = argv[++i];
        else if (!strcmp(argv[i], "--cpu-budget") && i + 1 < argc) {
            budget = atoi(argv[++i]);
            if (budget < 1 || budget > 16) { fprintf(stderr, "sf3pc: --cpu-budget is 1 to 16\n"); return 1; }
        }
        else if (!strcmp(argv[i], "--quick-enemy-turns") && i + 1 < argc) {
            quick = atoi(argv[++i]);
            if (quick < 0 || quick > 1) { fprintf(stderr, "sf3pc: --quick-enemy-turns is 0 or 1\n"); return 1; }
        }
        else if (!strcmp(argv[i], "--palette-guard") && i + 1 < argc) {   // TEST (bdpal.cpp): 0 leaves X014's queued backdrop palette as the game made it
            pal_guard = atoi(argv[++i]);
            if (pal_guard < 0 || pal_guard > 1) { fprintf(stderr, "sf3pc: --palette-guard is 0 or 1\n"); return 1; }
        }
        else if (!strcmp(argv[i], "--profile") && i + 1 < argc) sched_profile(argv[++i]);
        else if (!strcmp(argv[i], "--test-shop-id") && i + 1 < argc) shop_spec = argv[++i];   // TEST, SYNTHETIC (shoptest.cpp)
        else if (!strcmp(argv[i], "--fn-log") && i + 1 < argc) sched_fn_log(argv[++i]);
        else if (!strcmp(argv[i], "--fn") && i + 1 < argc) sched_fn_list(argv[++i]);
        else if (!strcmp(argv[i], "--import-saves") && i + 1 < argc) imports.push_back(argv[++i]);
        else if (!strcmp(argv[i], "--list-saves") && i + 1 < argc) lists.push_back(argv[++i]);
        else if (!strcmp(argv[i], "--export-saves") && i + 1 < argc) export_path = argv[++i];
        else if (!strcmp(argv[i], "--format") && i + 1 < argc) export_fmt = argv[++i];
        else if (!strcmp(argv[i], "--to") && i + 1 < argc) to = device_arg(argv[++i]);
        else if (!strcmp(argv[i], "--from") && i + 1 < argc) from = device_arg(argv[++i]);
        else if (!strcmp(argv[i], "--replace")) replace = true;
        else if (!strcmp(argv[i], "--cartridge") && i + 1 < argc) cart = atoi(argv[++i]) != 0;
        else if (!strcmp(argv[i], "--rtc") && i + 1 < argc) rtc = argv[++i];
        else if (!strcmp(argv[i], "--disc-cache") && i + 1 < argc) disc_cache_mode(atoi(argv[++i]));
        else if (!strcmp(argv[i], "--cd-speed") && i + 1 < argc) { void cd_speed_set(int); cd_speed_set(atoi(argv[++i])); }
        else if (!strcmp(argv[i], "--film-delay") && i + 1 < argc) { void cd_film_delay_set(int); cd_film_delay_set(atoi(argv[++i])); }
        else if (!strcmp(argv[i], "--cd-buffer") && i + 1 < argc) { void cd_buffer_set(int); cd_buffer_set(atoi(argv[++i])); }
        else if (!strcmp(argv[i], "--stop") && i + 1 < argc) {
            char *e;
            stop = strtoul(argv[++i], &e, 16);
            if (*e == ':') nth = strtoul(e + 1, 0, 10);
        } else if (!strcmp(argv[i], "--dump") && i + 1 < argc) dump = argv[++i];
        else if (!strcmp(argv[i], "--trace") && i + 1 < argc) { trace_open(argv[++i]); test_out = true; }
        else if (!strcmp(argv[i], "--frames") && i + 1 < argc) frames = strtoul(argv[++i], 0, 10);
        else if (!strcmp(argv[i], "--sgl-capture") && i + 1 < argc) { sgl_cap = argv[++i]; test_out = true; }   // TEST HOOK (sglcap.cpp)
        else if (!strcmp(argv[i], "--sgl-mode") && i + 1 < argc) sgl_mode = argv[++i];
        else if (!strcmp(argv[i], "--sgl-frames") && i + 1 < argc) sgl_frames = argv[++i];
        else if (!strcmp(argv[i], "--sgl-check") && i + 1 < argc) sgl_check = argv[++i];   // TEST (sgltap.cpp: gate E0, the tap's cost)
        else if (!strcmp(argv[i], "--sgl-e2") && i + 1 < argc) sgl_e2 = argv[++i];        // TEST (runtime/video/enhanced/e2.cpp: gate E2)
        else if (!strcmp(argv[i], "--tex-report") && i + 1 < argc) tex_report = argv[++i]; // TEST (texrep.cpp: texture content keys, SG3)
        else if (!strcmp(argv[i], "--hd-pack") && i + 1 < argc) hd_pack = argv[++i];       // SG3b: the HD texture pack folder (texrep.cpp)
        else if (!strcmp(argv[i], "--tex-dump") && i + 1 < argc) tex_dump = argv[++i];     // TEST/authoring: every texture as a PNG by key
        else if (!strcmp(argv[i], "--sgl-native") && i + 1 < argc) {   // SG5: SGL's slave as the game's C (sglnative.cpp)
            sgl_native = atoi(argv[++i]);
            if (sgl_native < 0 || sgl_native > 1) { fprintf(stderr, "sf3pc: --sgl-native is 0 or 1\n"); return 1; }
        }
        else if (!strcmp(argv[i], "--sgl-tap-selftest")) sgl_tap_selftest = true;     // SG6 TEST: the tap's caps, SYNTHETIC
        else if (!strcmp(argv[i], "--sgl-native-check") && i + 1 < argc) sgl_nat_check = argv[++i];   // TEST: gate E1
        else if (!strcmp(argv[i], "--vdp2") && i + 1 < argc) { vdp2 = argv[++i]; test_out = true; }
        else if (!strcmp(argv[i], "--layout")) layout = true;
        else if (!strcmp(argv[i], "--cart-check")) cart_check = true;
        else if (!strcmp(argv[i], "--ram-cart") && i + 1 < argc) { extern bool g_ramcart; g_ramcart = atoi(argv[++i]) != 0; }   // TEST: the 4 MB RAM cartridge + extension region (M3; default 1)
        else if ((!strcmp(argv[i], "--pc-size") || !strcmp(argv[i], "--pc-objects") || !strcmp(argv[i], "--pc-view-blocks") ||
                  !strcmp(argv[i], "--pc-fx-slots-own")) && i + 1 < argc) {     // TEST (wide ids phase 4): the table sizes; default off (0 = the game's own)
            std::string nm = argv[i], val = argv[i + 1];
            if (nm == "--pc-size") { size_t e = val.find('='); if (e == std::string::npos) { fprintf(stderr, "sf3pc: --pc-size NAME=V\n"); return 1; } nm = val.substr(0, e); val = val.substr(e + 1); }
            else nm = nm.substr(5);
            for (auto &c : nm) if (c == '-') c = '_';
            if (nm == "view_blocks" || nm == "pc_view_blocks") view_given = true;
            if (nm == "depot_most" || nm == "sf3_pc_depot_most") depot_given = true;
            if (nm == "wide_pad" || nm == "sf3_pc_wide_pad") wide_given = true;
            if (!pc_size_set(nm.c_str(), strtoul(val.c_str(), 0, 0))) { fprintf(stderr, "sf3pc: --pc-size: unknown name or value out of range: %s=%s\n", nm.c_str(), val.c_str()); return 1; }
            i++;
        }
        else if (!strcmp(argv[i], "--pc-fx-set") && i + 1 < argc) { void harness_fx_set(const char *); harness_fx_set(argv[++i]); }       // TEST, SYNTHETIC (harness.cpp)
        else if (!strcmp(argv[i], "--pc-fx-probe") && i + 1 < argc) { void harness_fx_probe(const char *); harness_fx_probe(argv[++i]); }   // TEST (harness.cpp)
        else if (!strcmp(argv[i], "--pc-atlas-watch")) { void harness_atlas_watch(void); harness_atlas_watch(); }   // TEST (harness.cpp): the cell atlas's room
        else if (!strcmp(argv[i], "--pc-vacated-watch")) vacated_watch = true;   // TEST (vacated.cpp): who uses the moved tables' Saturn places
        else if (!strcmp(argv[i], "--pc-obj-log")) { void harness_obj_log(void); harness_obj_log(); }   // TEST (harness.cpp): every change of X005's slots in use
        else if (!strcmp(argv[i], "--pc-obj-watch")) { void harness_obj_watch(void); harness_obj_watch(); }   // TEST (harness.cpp): X005's pool use
        else if (!strcmp(argv[i], "--pc-obj-fill") && i + 1 < argc) { void harness_obj_fill(const char *); harness_obj_fill(argv[++i]); }   // TEST, SYNTHETIC
        else if (!strcmp(argv[i], "--dump-at") && i + 1 < argc) dump_at = argv[++i];
        else if (!strcmp(argv[i], "--logic-log") && i + 1 < argc) logic_log = argv[++i];
        else if (!strcmp(argv[i], "--logic") && i + 1 < argc) logic = argv[++i];
        else if (!strcmp(argv[i], "--poke") && i + 1 < argc) { void harness_poke(const char *); harness_poke(argv[++i]); }
        else if (!strcmp(argv[i], "--rng-seed") && i + 1 < argc) { void harness_seed(const char *); harness_seed(argv[++i]); }
        else if (!strcmp(argv[i], "--ai-vs-ai") && i + 1 < argc) { void harness_ai(const char *); harness_ai(argv[++i]); }
        else if (!strcmp(argv[i], "--rng-seed-at") && i + 1 < argc) { void harness_seed_at(const char *); harness_seed_at(argv[++i]); }
        else if (!strcmp(argv[i], "--hang-frames") && i + 1 < argc) { void harness_hang(const char *); harness_hang(argv[++i]); }
        else if (!strcmp(argv[i], "--low-read") && i + 1 < argc) { void io_low_read(const char *); io_low_read(argv[++i]); }
        else if (!strcmp(argv[i], "--low-log")) { void io_low_log(void); io_low_log(); }
        else if (!strcmp(argv[i], "--control") && i + 1 < argc) { void harness_control(const char *); harness_control(argv[++i]); }
        else if (!strcmp(argv[i], "--control-watch") && i + 1 < argc) { void harness_control_watch(const char *); harness_control_watch(argv[++i]); }
        else if (!strcmp(argv[i], "--macro") && i + 1 < argc) { void macro_load(const char *); macro_load(argv[++i]); test_out = true; }
        else if (!strcmp(argv[i], "--macro-log") && i + 1 < argc) { void macro_log(const char *); macro_log(argv[++i]); }
        else if (!strcmp(argv[i], "--hash-log") && i + 2 < argc && !strcmp(argv[i + 2], "--hash") && i + 3 < argc) {
            void harness_hash(const char *, const char *); harness_hash(argv[i + 1], argv[i + 3]); i += 3; test_out = true;
        }
        else if ((!strcmp(argv[i], "--opt") || !strcmp(argv[i], "--opts")) && i + 1 < argc) {   // (P8) switches.cpp
            opt_args.push_back({argv[i][5] != 0, argv[i + 1]});      // (set once the disc is open: an install's own first)
            i++;
        }
        else if (!strcmp(argv[i], "--trv-dir") && i + 1 < argc) trv_dir = argv[++i];     // (transl_values.cpp) the translation's engine values
        else if (!strcmp(argv[i], "--no-trv")) no_trv = true;
        else if (!strcmp(argv[i], "--wc-file") && i + 1 < argc) wc_file = argv[++i];                  // (wcdata.cpp) weapon colours' tables file (default: the install's derived/)
        else if (!strcmp(argv[i], "--item-text") && i + 1 < argc) itx_file = argv[++i];              // (itemtext.cpp) the item text table (default: the install's banks/)
        else if (!strcmp(argv[i], "--snow-table") && i + 1 < argc) snow_file = argv[++i];           // (snowtab.cpp) the snow ground's table (default: the install's banks/)
        else if (!strcmp(argv[i], "--input") && i + 1 < argc) {
            char why[512];
            if (!pad_script(argv[++i], why, sizeof why)) { fprintf(stderr, "sf3pc: %s\n", why); return 1; }
        }
        else if (!strcmp(argv[i], "--headless")) headless = true;
        else if (!strcmp(argv[i], "--play-settings")) play_settings = true;   // TEST: a play start's settings printed, no window
        else if (!strcmp(argv[i], "--window")) window = true;
        else if (sound_option(argc, argv, &i)) {}        // runtime/audio/sound.cpp: --audio, --wav, --vol, ...
#ifdef SF3PC_FRONTEND
        else if (int k = frontend_arg(argc, argv, i)) i += k - 1;
#endif
        else if (argv[i][0] == '-' && argv[i][1] == '-') { fprintf(stderr, "sf3pc: unknown option %s\n", argv[i]); return 1; }
        else disc = argv[i];
    }
#ifdef SF3PC_FRONTEND
    {   // (launcher phase 3) --update-ini: the settings file's missing keys with their defaults and comments, then exit
        int r = frontend_update_ini();
        if (r >= 0) return r;
    }
    {   // (26 Dec 2026, the lead) the program's own line, before the graphics check: the launcher's Log pane then has it beside
        // the card, the driver order and the check's result, even when the picture stays black (R9 printed none)
        const char *v = SF3PC_VERSION;
        if (!strncmp(v, "sf3pc ", 6)) v += 6;
        printf("SF3PC %s, SF3 Decomp %.8s\n", v, SF3SYNC_COMMIT);
        fflush(stdout);
    }
    {   // (26 Dec 2026) --gpu-check: the graphics driver chosen and checked as a start does, then exit (no disc, no window)
        int r = frontend_gpu_check();
        if (r >= 0) return r;
    }
#endif
#ifdef SF3PC_FRONTEND
    // (P29 A) a play start (as decided below: no --headless, and a window or no test output) takes PC_VIEW_BLOCKS_PLAY
    if (!view_given && !headless && (window || !(test_out || stop || dump_at || logic_log))) pc_view_blocks = PC_VIEW_BLOCKS_PLAY;
#endif
    // (wide ids phase 4) a view window above 8 blocks draws W x W x 16 map polygons (4,096 at 16, past SGL's 1,500 a frame): it needs the PC-sized
    // slave buffers and caps (sglbuf.cpp, --sgl-limits 1), so they come with it unless the command line said --sgl-limits itself
    {
        bool sglbuf_cl_given(void);
        if (pc_view_blocks > 8 && !sglbuf_cl_given()) {
            printf("sf3pc: --pc-view-blocks %u: the window's %u map polygons a frame need the PC-sized SGL buffers: --sgl-limits 1 is set\n", pc_view_blocks,
                   (pc_view_blocks > 16 ? 16 : pc_view_blocks) * (pc_view_blocks > 16 ? 16 : pc_view_blocks) * 16);
#ifdef SF3PC_FRONTEND
            char a0[] = "--sgl-limits", a1[] = "1";
            char *fa[] = {a0, a1};
            frontend_arg(2, fa, 0);
#else
            void sglbuf_cl(int);
            sglbuf_cl(1);
#endif
        }
    }
    // the save folder and the cartridge: the command line, else sf3pc.ini's [saves], else the defaults
    {
        int ini_cart = 1;
        std::string ini_folder;
#ifdef SF3PC_FRONTEND
        ini_folder = frontend_saves_ini(&ini_cart);
#endif
        if (!saves_dir.empty()) saves::set_folder(saves_dir);
        else if (!ini_folder.empty()) saves::set_folder(ini_folder);
        else saves::set_folder_resolver(saves_default);
        saves::set_cartridge(cart >= 0 ? cart != 0 : ini_cart != 0);
        saves::set_build_info(SF3PC_VERSION, SF3SYNC_COMMIT);
    }
    if (!lists.empty()) return saves::import_images(lists, to, false, true);
    if (!imports.empty()) return saves::import_images(imports, to, replace, false);
    if (!export_path.empty()) {
        if (export_fmt.empty()) { fprintf(stderr, "sf3pc: --export-saves needs --format\n"); return 1; }
        return saves::export_image(export_path, export_fmt, from);
    }
    char why[512];
    if (check_install) {         // (2 Dec 2026) the folder opened as a start opens it (its layout, its files' sizes, the bank
        disc_cache_mode(0);      // guard), no game run: exit 0 when it would start, 1 with the reason (tools/installer)
        if (!disc_open(check_install, why, sizeof why)) { printf("sf3pc: check-install: refused: %s\n", why); return 1; }
        printf("sf3pc: check-install: ok: this program starts %s\n", check_install);
        return 0;
    }
#ifdef SF3PC_FRONTEND
    if (play_settings) frontend_no_boxes();                   // (a check: no message box, nothing on screen)
#endif
    if (!mem_init(why, sizeof why)) { fprintf(stderr, "sf3pc: %s\n", why); mem_report(); return 1; }
    if (vacated_watch) { void vw_enable(void); vw_enable(); }   // (before anything is loaded: the watch sees every load)
    if (layout) mem_report();
    if (cart_check) { int io_cart_check(void); void io_init(void), sched_init(void); io_init(); sched_init(); return io_cart_check() ? 1 : 0; }   // TEST
    if (!disc) {
        std::string pw;
        if (!install_from_pointer(pointer_arg, install_dir, pw)) { fprintf(stderr, "sf3pc: %s\n", pw.c_str()); return 1; }
#ifdef SF3PC_FRONTEND
        // (launcher phase 3, 9 Dec 2026) sf3pc.ini's [run] banks: the last profile's own data folder (INSTALL/banks-<profile>,
        // its build-step mods' files; a relative path is the install's) in place of the install's banks/. A folder with no
        // layout.txt refuses the start (the profile's switches file names mods whose files are not there): the launcher
        // makes the folder again
        std::string b = frontend_run_banks_ini();
        if (!b.empty()) {
            if (!(b[0] == '/' || b[0] == '\\' || (b.size() > 1 && b[1] == ':'))) b = install_dir + "/" + b;
            FILE *t = fopen((b + "/layout.txt").c_str(), "rb");
            if (!t) {
                fprintf(stderr, "sf3pc: sf3pc.ini's [run] banks: %s has no layout.txt: the last profile's own data is not there "
                        "(open the launcher and use or launch the profile again, which makes it)\n", b.c_str());
                if (!headless) frontend_start_refused(("sf3pc.ini's [run] banks: " + b + " has no layout.txt: the last profile's own "
                                                       "data is not there. Open the launcher and use or launch the profile again, which makes it.").c_str());
                return 1;
            }
            fclose(t);
            printf("sf3pc: the last profile's own data from sf3pc.ini's [run] banks: %s\n", b.c_str());
            install_dir = b;
        }
#endif
        disc = install_dir.c_str();
    }
    if (!disc) { fprintf(stderr, "usage: sf3pc DISC.cue|FOLDER [--headless] [--frames N] [--input FILE] ... (p0/src/main.cpp)\n"); return 1; }
    if (!disc_open(disc, why, sizeof why)) {
        fprintf(stderr, "sf3pc: %s\n", why);
#ifdef SF3PC_FRONTEND
        // (2 Dec 2026, bankguard) a play start (a window would open) refused here: the player sees the reason in a box,
        // not only in the console that closes with the program (headless runs and tests: the console only)
        if (!headless && (window || !(test_out || stop || dump_at || logic_log))) frontend_start_refused(why);
#endif
        return 1;
    }
    {   // (wcpc, p0/src/wcdata.cpp) weapon colours' tables from the install's derived/weapon_colours.bin (--wc-file), once the disc is open
        bool wc_init(const char *);
        wc_init(wc_file.empty() ? nullptr : wc_file.c_str());
    }
    {   // (p0/src/itemtext.cpp) the items' texts in their other forms, from the install's banks/itemtext.txt (--item-text): Item descriptions
        void itx_init(const char *);
        itx_init(itx_file.empty() ? nullptr : itx_file.c_str());
    }
    {   // (p0/src/snowtab.cpp, PSN1 A) the snow ground's table, from the install's banks/snow_table.bin (--snow-table), at PC_SNOWTAB_AT
        void snow_tab_init(const char *);
        snow_tab_init(snow_file.empty() ? nullptr : snow_file.c_str());
    }
    {   // the translation's engine values (p0/src/transl_values.cpp): the install's translation/trv_<scenario>.json, if it has them
        bool trv_init(const char *, bool, char *, size_t);
        char w[300];
        if (!trv_init(trv_dir.empty() ? nullptr : trv_dir.c_str(), no_trv, w, sizeof w)) { fprintf(stderr, "sf3pc: %s\n", w); return 1; }
    }
    {   // (P8) the switches: an install's own (its banks' preset, P6) first, then the command line's
        bool switches_arg(const char *, char *, size_t), switches_file(const char *, char *, size_t);
        char w[300];
        if (!g_install_opts.empty() && !switches_file(g_install_opts.c_str(), w, sizeof w)) {
            fprintf(stderr, "sf3pc: the install's switches: %s\n", w); return 1;
        }
#ifdef SF3PC_FRONTEND
        // (launcher, 9 Dec 2026) no --opts FILE: sf3pc.ini's [run] opts, the launcher's last profile, as --opts would take
        // it (before any --opt). A file that can't be read is no reason to refuse the start: the install's switches then
        bool opts_file_given = false;
        for (auto &o : opt_args) opts_file_given |= o.first;
        if (!opts_file_given) {
            std::string f = frontend_run_opts_ini();
            if (!f.empty()) {
                FILE *t = fopen(f.c_str(), "rb");
                if (!t) printf("sf3pc: sf3pc.ini's [run] opts: %s cannot be read: the install's own switches are used\n", f.c_str());
                else {
                    fclose(t);
                    int switches_set_count(void);
                    int n0 = switches_set_count();
                    if (!switches_file(f.c_str(), w, sizeof w)) { fprintf(stderr, "sf3pc: sf3pc.ini's [run] opts: %s\n", w); return 1; }
                    printf("sf3pc: switches from sf3pc.ini's [run] opts (the last profile): %s: %d set\n", f.c_str(), switches_set_count() - n0);
                }
            }
        }
#endif
        for (auto &o : opt_args)
            if (!(o.first ? switches_file(o.second, w, sizeof w) : switches_arg(o.second, w, sizeof w))) {
                fprintf(stderr, "sf3pc: %s\n", w); return 1;
            }
        // (optimp, 8 Dec 2026) options.h's implications, in its order, once every switch is set: a switch that brings
        // another (FIX_STATUS_CASTERS_ALL -> FIX_STATUS_CASTERS; CART_CODE_TEST, EXTENDED_SPELLS, SKILL_TREE -> CART_CODE)
        // or one forced off without the one it needs (TURN_STRIP_ANIM without TURN_ORDER_STRIP), as the Saturn's
        // preprocessor applies them after the defaults (m3/tools/rt_model.py implications, the build's opts.cpp; switches.cpp
        // names each switch they change on stderr)
        void switches_imply(void);
        switches_imply();
        // (rtgate, 4 Dec 2026) the game C's `#error` checks (options.h's value ranges, the conflicts), dropped by the switch
        // rewrite and written into the build's opts.cpp: the start is refused with the check's message when one holds
        if (const char *bad = sf3_opt_conflict()) {
            fprintf(stderr, "sf3pc: refused: the options do not go together: %s\n", bad);
#ifdef SF3PC_FRONTEND
            if (!headless && (window || !(test_out || stop || dump_at || logic_log))) {
                char m[500];
                snprintf(m, sizeof m, "the options do not go together: %s", bad);
                frontend_start_refused(m);
            }
#endif
            return 1;
        }
        { const char *wc_report(void); if (const char *why = wc_report()) fprintf(stderr, "sf3pc: weapon colours is on, but %s: no weapon colour changes\n", why); }
    }
    io_init();
    sound_init();
    void slave_init(void);
    slave_init();
    sched_init();
    disp_init();
    boot_files();
    bios_init();
    cd_init();
    if (stop) stop_at(stop, nth, dump);
    void harness_dump_at(const char *list, const char *prefix);
    void harness_logic(const char *path, const char *ranges);
    if (dump_at) harness_dump_at(dump_at, dump);
    void macro_prefix(const char *);
    macro_prefix(dump);
    if (logic_log) harness_logic(logic_log, logic);
    void sglcap_open(const char *prefix, const char *mode, const char *frames);
    if (sgl_cap) sglcap_open(sgl_cap, sgl_mode, sgl_frames);
    void sgltap_check_open(const char *path);
    if (sgl_check) sgltap_check_open(sgl_check);
    void sgltap_e2_open(const char *path);
    if (sgl_e2) sgltap_e2_open(sgl_e2);
    void texrep_open(const char *path);
    if (tex_report) texrep_open(tex_report);
    {   void texrep_dump(const char *);
#ifdef SF3PC_FRONTEND
        // SG4c: the window loads the pack itself (its own texture service, for the enhanced 3D) or hands it to texrep.cpp's counting
        // service (frontend.cpp); a run with no window (below) does the latter here
        void frontend_hd_pack(const char *);
        if (hd_pack) frontend_hd_pack(hd_pack);
#endif
        if (tex_dump) texrep_dump(tex_dump); }
    {   // SG5 (sglnative.cpp): the slave's C instead of the interpreter; the command line wins over sf3pc.ini's [video] sgl_native
        void sglnat_set(int), sglnat_cl(int), sglnat_check_open(const char *);
        if (sgl_native >= 0) { sglnat_cl(sgl_native); sglnat_set(sgl_native); }
        if (sgl_nat_check) sglnat_check_open(sgl_nat_check);
        if (sgl_cap && (sgl_native > 0 || sgl_nat_check)) { fprintf(stderr, "sf3pc: --sgl-capture traces the interpreter: not with the native slave\n"); return 1; }
    }
    if (sgl_tap_selftest) { int sgltap_selftest(void); int rc = sgltap_selftest(); fflush(stdout); fflush(stderr); _exit(rc); }
    sched_frames(frames, vdp2);
    test_out |= stop || dump_at || logic_log;
    bool play = false;
#ifdef SF3PC_FRONTEND
    play = !headless && (window || !test_out);
    if (budget < 0 && play) budget = frontend_cpu_budget_ini();
#endif
    if (quick < 0 && play) quick = frontend_quick_turns_ini();
    if (!depot_given && play) {                               // (P1b A) sf3pc.ini's [run] depot_most, else 99
        int n = frontend_depot_most_ini();
        sf3_pc_depot_most = n < 0 ? PC_DEPOT_MOST_PLAY : (u32)n;
    }
    if (!wide_given && play) sf3_pc_wide_pad = (u32)frontend_wide_pad_ini();     // (W0 A) the screen's shape: 4:3 unless set
    if (hd_pack && !play) { void texrep_pack(const char *); texrep_pack(hd_pack); }    // (SG3b: the counting service; the window's runs: frontend.cpp)
    if (quick < 0) quick = play ? 1 : 0;
    quick_turns_set(quick);
    backdrop_pal_set(pal_guard);
    if (shop_spec) shop_test_set(shop_spec);
    if (budget < 0) budget = play ? CPU_BUDGET_PLAY : 1;
    sched_budget_set((u32)budget);
    if (budget > 1) printf("sf3pc: CPU budget %d (the game's counted work at 1/%d)\n", budget, budget);
    else printf("sf3pc: CPU budget 1 (the Saturn's)\n");
    if (quick) printf("sf3pc: quick enemy turns on\n");
    // the SMPC clock's start: --rtc, else the local time in play (headless runs keep io.cpp's fixed start)
    if (rtc == "now" || (rtc.empty() && play)) {
        time_t t = time(nullptr);
        struct tm lt;
        localtime_s(&lt, &t);
        rtc_set_start(lt.tm_year + 1900, lt.tm_mon + 1, lt.tm_mday, lt.tm_hour, lt.tm_min, lt.tm_sec);
    } else if (!rtc.empty()) {
        int y = 0, mo = 0, d = 0, h = 0, mi = 0, s = 0;
        if (sscanf(rtc.c_str(), "%d-%d-%d%*c%d:%d:%d", &y, &mo, &d, &h, &mi, &s) < 3 || mo < 1 || mo > 12 || d < 1 || d > 31) {
            fprintf(stderr, "sf3pc: --rtc now or YYYY-MM-DD[THH:MM[:SS]]\n");
            return 1;
        }
        rtc_set_start(y, mo, d, h, mi, s);
    }
#ifdef SF3PC_FRONTEND
    // (15 Dec 2026, TEST) --play-settings: the settings a play start resolved above from the command line and sf3pc.ini
    // ([run] quick_enemy_turns: the launcher's 0 in a Base edition; cpu_budget), printed; the program ends before the window
    if (play_settings) {
        printf("sf3pc: play settings: %s, quick enemy turns %d, CPU budget %d, view window %u blocks, depot most %u\n", play ? "a play start" : "not a play start (headless or a test run)",
               quick, budget, pc_view_blocks ? pc_view_blocks : 8u, sf3_pc_depot_most < 9 ? 9u : (sf3_pc_depot_most > 99 ? 99u : sf3_pc_depot_most));
        return 0;
    }
    if (play) return frontend_run(disc, start_game);
    if (frontend_interp_test_on()) return frontend_interp_test(start_game);     // TEST (P25/P26): headless only (a play start took the window above)
#endif
    (void)headless; (void)window; (void)test_out;
    // headless. M2 (32-bit) stays on its main thread: a pointer to one of its C's stack slots is a host address taken
    // as a Saturn one, so its stack must stay where P0 put it (64 KB, low)
#if UINTPTR_MAX > 0xFFFFFFFFu
    void *t = start_game();
    if (!t) { fprintf(stderr, "sf3pc: no game thread\n"); return 1; }
    plat_thread_wait(t);
#else
    (void)start_game;
    game_thread(NULL);
#endif
    return 0;
}
