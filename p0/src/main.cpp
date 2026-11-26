// sf3pc: the native PC build's P0 spike (docs/PC_NATIVE.md): 1ST, X001 and X002's C on the Saturn's memory map.
//
//   sf3pc DISC.cue [--stop ADDR[:N] --dump PREFIX] [--trace FILE] [--frames N] [--vdp2 DIR] [--layout]
//                  [--dump-at N[-M][,...] --dump PREFIX] [--logic-log FILE --logic ADDR:LEN[,...]]
//                  [--poke FRAME:ADDR:VALUE[,...]] [--rng-seed SEED[@ADDR]] [--input FILE]
//                  [--headless | --window] [the window's options: runtime/app/frontend.cpp]
//
// Does what the BIOS does before 1ST runs (IP.BIN to 0x06002000, 1ST.BIN, file 2, to 0x06004000, from the player's
// disc), then 1ST's entry (0x06004000, hand-written: SR 0xF0, GBR 0x060FFC00, the cache control byte, the byte at
// 0x0600402C, then main 0x0601019C). --stop: at the N-th entry of the function at ADDR (default 1), work RAM goes to
// PREFIX.l.bin / PREFIX.h.bin and the run ends (compared with pc/tools/beetle_point.py's by pc/tools/ramcmp.py).
// --trace: every ORIG() function's entry as 32-bit addresses. --frames: stop after N frames; --vdp2: the VDP2 view
// each frame into DIR. --layout: the process's address layout after the mapping. --dump-at, --logic-log, --poke,
// --rng-seed: harness.cpp (work RAM and VDP snapshots at chosen frames; the game-logic ranges whenever they change,
// for lockstep; the emulator's random state for lockstep from power-on). --input FILE: scripted pad input (pad.cpp).
//
// The 64-bit program opens a window (runtime/app: the GPU renderer, real-time pacing, keyboard and pads) unless
// --headless is given, or a test output (--stop, --trace, --vdp2, --dump-at, --logic-log) is asked for without
// --window: then it runs headless on the counted clock, as fast as it goes. M2 (32-bit) is always headless.
#include "sat.h"
#include "frontend.h"
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <vector>
#include <windows.h>

void sched_frames(u32 n, const char *vdp2_dir);
void trace_last(int n);
#ifdef SF3PC_FRONTEND
int frontend_arg(int argc, char **argv, int i);                   // runtime/app/frontend.cpp: its options (args taken)
int frontend_run(const char *disc, void *(*start_game)(void));    // the window on this thread; the game on its own
#endif
bool sound_option(int argc, char **argv, int *i);                 // runtime/audio/sound.cpp: its options
void sound_init(void);

// a fault in the game's C: where, which address it touched, and the calls that led there
static LONG WINAPI on_fault(EXCEPTION_POINTERS *e)
{
    EXCEPTION_RECORD *r = e->ExceptionRecord;
    fprintf(stderr, "sf3pc: exception %08lX at %p", (unsigned long)r->ExceptionCode, r->ExceptionAddress);
    if (r->ExceptionCode == EXCEPTION_ACCESS_VIOLATION && r->NumberParameters >= 2)
        fprintf(stderr, " (%s 0x%08lX)", r->ExceptionInformation[0] ? "write" : "read", (unsigned long)r->ExceptionInformation[1]);
    fprintf(stderr, "\n");
    trace_last(24);
    fflush(stderr);
    return EXCEPTION_EXECUTE_HANDLER;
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

// 1ST's entry, then its main
static DWORD WINAPI game_thread(void *)
{
    pc_sr_set(0xF0);
    pc_gbr_set(0x060FFC00);
    pc_io_wr8(0xFFFFFE92, 0x11);
    wr8(0x0600402C, 0);
    ((void (*)(void))pc_fn(0x0601019C))();
    printf("sf3pc: 1ST's main returned\n");
    return 0;
}

// the game's thread in the 64-bit build: a thread of its own with a large stack (the game's C, the platform under it,
// and kept code with the host calls it makes nest deeply)
static void *start_game(void)
{
    return CreateThread(NULL, 32u << 20, game_thread, NULL, STACK_SIZE_PARAM_IS_A_RESERVATION, NULL);
}

// TEST HOOK: a test entry linked into the program (tests/pc_funcdiff) sets this; it answers -1 for a command line
// that isn't its own
int (*g_test_main)(int argc, char **argv);

int main(int argc, char **argv)
{
    if (g_test_main) { int r = g_test_main(argc, argv); if (r >= 0) return r; }   // TEST HOOK
    setvbuf(stdout, NULL, _IONBF, 0);
    SetUnhandledExceptionFilter(on_fault);
    const char *disc = 0, *dump = "pc", *vdp2 = 0, *dump_at = 0, *logic_log = 0, *logic = "";
    u32 stop = 0, nth = 1, frames = 0;
    bool layout = false, headless = false, window = false, test_out = false;
    for (int i = 1; i < argc; i++) {
        if (!strcmp(argv[i], "--stop") && i + 1 < argc) {
            char *e;
            stop = strtoul(argv[++i], &e, 16);
            if (*e == ':') nth = strtoul(e + 1, 0, 10);
        } else if (!strcmp(argv[i], "--dump") && i + 1 < argc) dump = argv[++i];
        else if (!strcmp(argv[i], "--trace") && i + 1 < argc) { trace_open(argv[++i]); test_out = true; }
        else if (!strcmp(argv[i], "--frames") && i + 1 < argc) frames = strtoul(argv[++i], 0, 10);
        else if (!strcmp(argv[i], "--vdp2") && i + 1 < argc) { vdp2 = argv[++i]; test_out = true; }
        else if (!strcmp(argv[i], "--layout")) layout = true;
        else if (!strcmp(argv[i], "--dump-at") && i + 1 < argc) dump_at = argv[++i];
        else if (!strcmp(argv[i], "--logic-log") && i + 1 < argc) logic_log = argv[++i];
        else if (!strcmp(argv[i], "--logic") && i + 1 < argc) logic = argv[++i];
        else if (!strcmp(argv[i], "--poke") && i + 1 < argc) { void harness_poke(const char *); harness_poke(argv[++i]); }
        else if (!strcmp(argv[i], "--rng-seed") && i + 1 < argc) { void harness_seed(const char *); harness_seed(argv[++i]); }
        else if (!strcmp(argv[i], "--input") && i + 1 < argc) {
            char why[512];
            if (!pad_script(argv[++i], why, sizeof why)) { fprintf(stderr, "sf3pc: %s\n", why); return 1; }
        }
        else if (!strcmp(argv[i], "--headless")) headless = true;
        else if (!strcmp(argv[i], "--window")) window = true;
        else if (sound_option(argc, argv, &i)) {}        // runtime/audio/sound.cpp: --audio, --wav, --vol, ...
#ifdef SF3PC_FRONTEND
        else if (int k = frontend_arg(argc, argv, i)) i += k - 1;
#endif
        else if (argv[i][0] == '-' && argv[i][1] == '-') { fprintf(stderr, "sf3pc: unknown option %s\n", argv[i]); return 1; }
        else disc = argv[i];
    }
    char why[512];
    if (!mem_init(why, sizeof why)) { fprintf(stderr, "sf3pc: %s\n", why); mem_report(); return 1; }
    if (layout) mem_report();
    if (!disc) { fprintf(stderr, "usage: sf3pc DISC.cue [--headless] [--frames N] [--input FILE] ... (p0/src/main.cpp)\n"); return 1; }
    if (!disc_open(disc, why, sizeof why)) { fprintf(stderr, "sf3pc: %s\n", why); return 1; }
    io_init();
    sound_init();
    void slave_init(void);
    slave_init();
    sched_init();
    disp_init();
    // the BIOS's part: the boot code (IP.BIN: the first 16 sectors) and the first file
    std::vector<u8> ip(16 * 2048);
    disc_read(0, 16, ip.data());
    u32 ipsize = (u32)ip[0xE0] << 24 | (u32)ip[0xE1] << 16 | (u32)ip[0xE2] << 8 | ip[0xE3];
    if (ipsize > ip.size()) ipsize = (u32)ip.size();
    memcpy(sat_ptr(0x06002000), ip.data(), ipsize);
    load_file("1ST.BIN", 0x06004000);
    bios_init();
    cd_init();
    if (stop) stop_at(stop, nth, dump);
    void harness_dump_at(const char *list, const char *prefix);
    void harness_logic(const char *path, const char *ranges);
    if (dump_at) harness_dump_at(dump_at, dump);
    if (logic_log) harness_logic(logic_log, logic);
    sched_frames(frames, vdp2);
    test_out |= stop || dump_at || logic_log;
#ifdef SF3PC_FRONTEND
    if (!headless && (window || !test_out)) return frontend_run(disc, start_game);
#endif
    (void)headless; (void)window; (void)test_out;
    // headless. M2 (32-bit) stays on its main thread: a pointer to one of its C's stack slots is a host address taken
    // as a Saturn one, so its stack must stay where P0 put it (64 KB, low)
#if UINTPTR_MAX > 0xFFFFFFFFu
    HANDLE t = (HANDLE)start_game();
    if (!t) { fprintf(stderr, "sf3pc: no game thread\n"); return 1; }
    WaitForSingleObject(t, INFINITE);
#else
    (void)start_game;
    game_thread(NULL);
#endif
    return 0;
}
