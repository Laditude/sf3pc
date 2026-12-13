// Whole-game saves (the Esc menu's Save and Load, E1; snapshot.cpp). Each part of the platform that keeps game state
// outside the Saturn's memory hands it over through one function that both writes it (a save) and reads it back (a load):
//
//     void sched_snap(SnapIO &io) { io.v(g_cyc); io.v(g_line); io.vec(g_list); }
//
// snapshot.cpp lists those functions (snap_parts); the Saturn's memory and the game thread's stack it copies itself.
#pragma once
#include <cstddef>
#include <cstdint>
#include <cstring>
#include <string>
#include <vector>

struct SnapIO {
    bool loading = false;
    std::vector<uint8_t> *out = nullptr;    // a save: the bytes so far
    const uint8_t *in = nullptr;            // a load: the part's bytes
    size_t pos = 0, len = 0;
    bool bad = false;                       // a load ran past the part's end

    void raw(void *p, size_t n)
    {
        if (!n) return;
        if (!loading) { const uint8_t *b = (const uint8_t *)p; out->insert(out->end(), b, b + n); return; }
        if (n > len - pos || pos > len) { bad = true; memset(p, 0, n); return; }
        memcpy(p, in + pos, n);
        pos += n;
    }
    template <class T> void v(T &x) { raw(&x, sizeof x); }
    template <class T, size_t N> void arr(T (&a)[N]) { raw(a, sizeof a); }
    template <class T> void vec(std::vector<T> &x)
    {
        uint64_t n = x.size();
        v(n);
        if (loading) { if (n > (len - pos) / (sizeof(T) ? sizeof(T) : 1)) { bad = true; return; } x.resize((size_t)n); }
        raw(x.data(), (size_t)n * sizeof(T));
    }
    void str(std::string &s)
    {
        uint64_t n = s.size();
        v(n);
        if (loading) { if (n > len - pos) { bad = true; return; } s.assign((const char *)in + pos, (size_t)n); pos += (size_t)n; }
        else raw(&s[0], (size_t)n);
    }
};

// what the Esc menu lists for a PC save (read from the file's head alone)
struct SnapInfo {
    std::string path;                       // the file
    std::string leader, place, detail;      // e.g. "Synbios", "Saraband", "Battle 3, turn 4"
    uint32_t play_seconds = 0;              // the game's play time
    int level = 0;                          // the leader's level (0: unknown)
    int64_t saved = 0;                      // when (seconds since 1970, local clock's time as the SMPC's is)
    int scenario = 0;                       // 1-3, 4 the Premium Disc, 0 unknown
    bool readable = false;                  // made by this program (the same build): it can be loaded
    std::string why;                        // when not readable: why (shown on the row's note)
};

// the game thread's safe point (sched.cpp pc_enter / pc_tick): a request from the window (or a test) is served there.
// Bits: SNAP_REQ_HOLD the window's pause or a test's save / load; SNAP_REQ_COPY a game save's PC copy (gamecopy.cpp: the
// game has just written a save). Set and cleared on the game thread only
enum { SNAP_REQ_HOLD = 1, SNAP_REQ_COPY = 2 };
extern volatile int g_snap_req;
void snap_point(void);

// (SL6, gamecopy.h) a game save's PC copy: the game save it was made with, the copy file's first payload section ("GSAV");
// a load skips it, so the copy is an ordinary PC save
struct SnapTie {
    int dev = -1;                           // saves::DEV_INTERNAL / DEV_CART
    char name[12] = {};                     // the Saturn file name (11, NUL-padded)
    uint32_t date = 0, size = 0, crc = 0;   // its packed date, its size, CRC-32 of its bytes
    uint64_t fnv = 0;                       // FNV-1a (64) of its bytes
    bool same(const SnapTie &o) const
    {
        return dev == o.dev && !memcmp(name, o.name, 11) && date == o.date && size == o.size && crc == o.crc && fnv == o.fnv;
    }
};
bool snap_read_tie(const std::string &path, SnapTie &t);    // false: not a copy (no GSAV section) or not readable
uint32_t snap_crc32(const uint8_t *p, size_t n);
uint64_t snap_fnv64(const uint8_t *p, size_t n);

// the window's side: called on the game thread at the safe point while the game is held there; it returns what to do
// next (SNAP_GO: carry on; SNAP_SAVE / SNAP_LOAD: snap_save_path / snap_load_path) and is called again with the outcome
enum { SNAP_GO = 0, SNAP_SAVE = 1, SNAP_LOAD = 2 };
enum { SNAP_HELD = 0, SNAP_SAVED = 1, SNAP_SAVE_FAILED = 2, SNAP_LOADED = 3, SNAP_LOAD_FAILED = 4 };
extern int (*g_fe_snap_hold)(int outcome);
extern std::string snap_save_path, snap_load_path, snap_error;
extern SnapInfo snap_save_info;             // the caller fills leader / place / detail / play time / scenario for a save
extern bool g_snap_keep_clock;              // a load keeps this run's SMPC clock (the window's; a test's runs take the save's)

bool snap_available(std::string *why);      // PC saves can be made and loaded in this run (the fixed layout)

// (the Esc menu) the game now, from its memory: leader and level, place, battle and turn (detail: "Battle 3, turn 4"),
// play time, scenario; HEADER (if given) the menu's title-bar line in a battle ("Battle 3  Turn 4", else empty)
void snap_info_now(SnapInfo &i, std::string *header);
// a game save's line in the same terms (saves.h's file data: the unified layout's leader and place when it has them)
bool snap_game_save_info(const std::vector<uint8_t> &data, SnapInfo &i);
const char *snap_place(int bank, int scene);  // the scene's place name (tools/places), null: none
bool snap_read_info(const std::string &path, SnapInfo &info);
std::string snap_dir(void);                 // the save folder's pc/ (made if missing)
