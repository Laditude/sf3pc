// The game's own saves in the Esc menu's one save bank (SL6): their PC copies and the restart (gamecopy.h).
//
// When the game saves. Every save the player makes goes through X002's x002_save (export 30; under the unified save
// through su_save), whose PC branch calls pc_save_out (savewide.cpp) once the save's data is in its buffer, and then
// X032's x032_save_write, which writes the file through BUP_Write (bup.cpp) and verifies it: the priests' and the HQ's
// "save here?" (x032_save_now), the lost battle's save menu, the file menu's save into a new file. The file menu's copies,
// SF3GLOBAL (the options) and the secret file reach BUP_Write with no pc_save_out before them. So pc_save_out arms, and the
// next BUP_Write takes the arm: when it wrote a game save (gamecopy_is_save), the copy is asked for and made at the game's
// next safe point (snapshot.cpp snap_point, SNAP_REQ_COPY): the game is then still in x032_save_write, between the write
// and its verify, so a copy loaded later goes on from there (the verify reads the same file, the save's message goes on).
//
// The restart. The original's Soft Reset Reload (S2, S3, the PD; the switch SOFT_RESET_RELOAD gives it to S1): after the
// game's soft reset (A+B+C held, then Start with them: 1ST's frame interrupt runs the reset a scene armed, or the BIOS's
// reset, which the PC takes to the same place, SR1) with Start still held, X002's main loop (x002_main) lists the saves
// (X032 export 17, newest first) and loads the first (export 25), then starts its place as Continue does. The program
// presses those buttons itself (gamecopy_pad, in place of the player's), and while it runs BUP_Dir leaves out every other
// game save, so the chosen one is "the newest". It ends when x002_load (pc_save_in) follows a read of the chosen file.
#include "gamecopy.h"
#include "frontend.h"
#include "snapshot.h"
#include <atomic>
#include <cstdio>
#include <cstring>
#include <ctime>
#include <filesystem>
#include <string>

namespace fs = std::filesystem;

struct Sf3Opt { const char *name; int *v; int def; };          // (switches.cpp's, the build's opts.cpp)
extern "C" const Sf3Opt sf3_opt_table[];
extern "C" const int sf3_opt_count;
void pad_override_now(int port, u16 bits);                    // pad.cpp

namespace {

u32 be32(const u8 *p) { return (u32)p[0] << 24 | (u32)p[1] << 16 | (u32)p[2] << 8 | p[3]; }

// ---- the copies ----
bool g_armed;                       // pc_save_out since the last BUP_Write
bool g_want;                        // a copy asked for: of g_tie's file
SnapTie g_tie;

void tie_of(int dev, const saves::File &f, SnapTie &t)
{
    t = SnapTie();
    t.dev = dev;
    memcpy(t.name, f.name, 11);
    t.date = f.date;
    t.size = (u32)f.data.size();
    t.crc = snap_crc32(f.data.data(), f.data.size());
    t.fnv = snap_fnv64(f.data.data(), f.data.size());
}

std::string name_text(const char *name11) { return std::string(name11, strnlen(name11, 11)); }

// NAME.sf3pcsav (saves.cpp's file name, whose ".sf3sav" is 7 characters)
std::string copy_file(const char *name11)
{
    std::string s = saves::file_name_for(name11);
    return s.substr(0, s.size() - 7) + ".sf3pcsav";
}

// ---- the restart ----
std::atomic<int> g_rstate{RELOAD_IDLE};
std::atomic<bool> g_rveil{false};
int g_rphase;                       // 1 A+B+C, 2 A+B+C+Start, 3 Start held after the reset, 4 the black screen's tail
u32 g_rt;                           // frames in the phase
int g_rdev;
char g_rname[12];
bool g_rread, g_rloaded;            // the chosen file was read (the list's read, then the load's); x002_load followed it
int *g_rswitch, g_rswitch_was;      // SOFT_RESET_RELOAD, set for the restart (S1's saves), and what it was
std::string g_rmsg;

const u32 ABC_FRAMES = 6;           // A+B+C held first (the frame interrupt arms the reset on seeing them)
const u32 RESET_WAIT = 120;         // then with Start: the reset within 2 s, or the game doesn't take it here
const u32 LOAD_WAIT = 1200;         // after the reset: the load within 20 s, or the save didn't load (the title follows)
const u32 TAIL = 20;                // the black screen stays so long after the load (the place's own fade from black)

void switch_put_back(void)
{
    if (g_rswitch) *g_rswitch = g_rswitch_was;
    g_rswitch = nullptr;
}

void reload_end(int state, const std::string &msg)
{
    switch_put_back();
    g_rphase = 0;
    g_rmsg = msg;
    g_rveil = false;
    if (state == RELOAD_FAILED) printf("sf3pc: game save %s: the restart failed: %s\n", name_text(g_rname).c_str(), msg.c_str());
    g_rstate.store(state);
}

bool chosen(int dev, const char *name11) { return dev == g_rdev && !strncmp(name11, g_rname, 11); }

}  // namespace

bool gamecopy_is_save(const std::vector<u8> &d)
{
    if (d.size() < 12 + 0x1A0) return false;
    u32 w = be32(&d[8]), n = (w >> 4) & 15;
    return (w & 0xFFFFFF00u) == 0xF300u && n >= 1 && n <= 3;
}

// ---- the copies ----
void gamecopy_save_out(void) { g_armed = true; }

void gamecopy_written(int dev, const saves::File &f)
{
    bool armed = g_armed;
    g_armed = false;
    if (!armed || !gamecopy_is_save(f.data)) return;
    if (!snap_available(nullptr)) return;          // (no PC saves this run: the save loads by the restart)
    tie_of(dev, f, g_tie);
    g_want = true;
    g_snap_req |= SNAP_REQ_COPY;
}

bool gamecopy_test_copy(int dev, const char *name11)
{
    const saves::File *f = saves::op_find(dev, name11);
    if (!f || !gamecopy_is_save(f->data)) return false;
    g_armed = true;
    gamecopy_written(dev, *f);
    return g_want;
}

bool gamecopy_take(std::string &path, SnapTie &tie)
{
    if (!g_want) return false;
    g_want = false;
    tie = g_tie;
    path = gamecopy_path(tie.dev, tie.name);
    if (path.empty()) return false;
    std::error_code ec;
    fs::create_directories(fs::u8path(path).parent_path(), ec);
    return true;
}

void gamecopy_deleted(int dev, const char *name11)
{
    std::string p = gamecopy_path(dev, name11);
    std::error_code ec;
    if (p.empty() || !fs::exists(fs::u8path(p), ec)) return;
    fs::path to = fs::u8path(snap_dir() + "game/deleted/" + saves::GEO[dev].name);
    fs::create_directories(to, ec);
    char stamp[32];
    time_t t = time(nullptr);
    strftime(stamp, sizeof stamp, "%Y%m%d-%H%M%S", localtime(&t));
    std::string base = copy_file(name11);
    fs::rename(fs::u8path(p), to / fs::u8path(base.substr(0, base.size() - 9) + "." + stamp + ".sf3pcsav"), ec);
    if (ec) fprintf(stderr, "sf3pc: the PC copy %s could not be moved to pc/game/deleted (%s)\n", p.c_str(), ec.message().c_str());
}

void gamecopy_snap(SnapIO &io)
{
    io.v(g_armed);
    io.v(g_want);
    io.v(g_tie);
}

std::string gamecopy_path(int dev, const char *name11)
{
    if (dev < 0 || dev >= saves::NDEV) return "";
    std::string d = snap_dir();
    if (d.empty()) return "";
    return d + "game/" + saves::GEO[dev].name + "/" + copy_file(name11);
}

std::string gamecopy_usable(int dev, const saves::File &f, std::string *why)
{
    std::string p = gamecopy_path(dev, f.name), w;
    std::error_code ec;
    SnapTie t, now;
    SnapInfo info;
    if (p.empty()) w = "no save folder";
    else if (!fs::exists(fs::u8path(p), ec)) w = "no PC copy";
    else if (!snap_read_tie(p, t)) w = "its PC copy can't be read";
    else if (tie_of(dev, f, now), !t.same(now)) w = "its PC copy is of an earlier save there";
    else if (!snap_read_info(p, info) || !info.readable) w = "its PC copy can't be loaded: " + info.why;
    if (why) *why = w;
    return w.empty() ? p : std::string();
}

// ---- the restart ----
bool gamecopy_reload_start(int dev, const char *name11, std::string *why)
{
    auto no = [&](const char *w) { if (why) *why = w; return false; };
    if (g_rstate.load() == RELOAD_RUNNING) return no("a restart is already under way");
    const saves::File *f = saves::op_find(dev, name11);
    if (!f) return no("that save is no longer there");
    if (!gamecopy_is_save(f->data)) return no("that file is not a save the game loads");
    g_rdev = dev;
    memset(g_rname, 0, sizeof g_rname);
    memcpy(g_rname, f->name, 11);
    g_rphase = 1;
    g_rt = 0;
    g_rread = g_rloaded = false;
    g_rswitch = nullptr;
    g_rmsg.clear();
    g_rveil = true;
    printf("sf3pc: game save %s (%s): loading it by a restart\n", name_text(g_rname).c_str(), saves::GEO[dev].name);
    g_rstate.store(RELOAD_RUNNING);
    return true;
}

int gamecopy_reload_state(void) { return g_rstate.load(); }
std::string gamecopy_reload_message(void) { return g_rstate.load() == RELOAD_FAILED ? g_rmsg : std::string(); }
bool gamecopy_reload_veiled(void) { return g_rveil.load(); }

void gamecopy_frame(u32 frame)
{
    (void)frame;
    if (g_rstate.load() != RELOAD_RUNNING) return;
    switch (g_rphase) {
    case 1:
        if (g_rt == 0 && !g_rswitch)                // (the game thread's own: the switch the reload branch tests for S1)
            for (int i = 0; i < sf3_opt_count; i++)
                if (!strcmp(sf3_opt_table[i].name, "SOFT_RESET_RELOAD")) {
                    g_rswitch = sf3_opt_table[i].v;
                    g_rswitch_was = *g_rswitch;
                    *g_rswitch = 1;
                }
        if (++g_rt >= ABC_FRAMES) { g_rphase = 2; g_rt = 0; }
        break;
    case 2:
        if (++g_rt > RESET_WAIT) reload_end(RELOAD_FAILED, "the game didn't restart there: try again in a moment");
        break;
    case 3:
        if (g_rloaded) {
            switch_put_back();
            printf("sf3pc: game save %s: loaded by the restart\n", name_text(g_rname).c_str());
            g_rphase = 4;
            g_rt = 0;
        } else if (++g_rt > LOAD_WAIT)
            reload_end(RELOAD_FAILED, "that save didn't load (the game went on to its title screen)");
        break;
    case 4:
        if (++g_rt >= TAIL) reload_end(RELOAD_DONE, "");
        break;
    }
}

bool gamecopy_pad(int port, u16 *bits)
{
    if (port != 0 || g_rstate.load() != RELOAD_RUNNING) return false;
    *bits = g_rphase == 1 ? (u16)(PAD_A | PAD_B | PAD_C) : g_rphase == 2 ? (u16)(PAD_A | PAD_B | PAD_C | PAD_START)
          : g_rphase == 3 ? (u16)PAD_START : (u16)0;
    return true;
}

void gamecopy_restarted(void)
{
    if (g_rstate.load() != RELOAD_RUNNING || (g_rphase != 2 && g_rphase != 3)) return;
    // Start alone from now: all four still held after the reset would reset again (1ST's frame interrupt), and the pad's
    // next answer may come before the next latch
    g_rphase = 3;
    g_rt = 0;
    g_rread = false;                                // (only the restarted game's reads count)
    pad_override_now(0, PAD_START);
}

void gamecopy_read(int dev, const char *name11)
{
    // (the list holds the chosen save alone, so a load after its read is its load: any read the unified save's own
    // loading makes in between doesn't matter)
    if (g_rstate.load() == RELOAD_RUNNING && chosen(dev, name11)) g_rread = true;
}

void gamecopy_loaded(void)
{
    if (g_rstate.load() == RELOAD_RUNNING && g_rphase == 3 && g_rread) g_rloaded = true;
}

bool gamecopy_dir_hidden(int dev, const saves::File &f)
{
    if (g_rstate.load() != RELOAD_RUNNING || g_rphase < 1 || g_rphase > 3) return false;
    return gamecopy_is_save(f.data) && !chosen(dev, f.name);
}
