// The game's own saves in the Esc menu's one save bank (the owner's SL6 "A)", 13 Dec 2026: "the goal is to have a unified
// save bank that's easily accessible to the player whichever menu they're loading from"; docs/SAVES.md "The game's saves
// in the Load page"). Two ways a game save (internal memory, cartridge) loads from the menu:
//
// - its PC copy, at once: when the game saves (X002's x002_save calls pc_save_out, then X032 writes the file through
//   BUP_Write), a PC save (snapshot.cpp) is made at the game's next safe point and kept with that file
//   (pc/game/<device>/<NAME>.sf3pcsav), tied to it by device, name, date, size and two hashes of its bytes: a copy is
//   used only while the file is still that save and the copy is this build's;
// - a restart the program drives by itself, for a save with no usable copy (made on a Saturn or an emulator, imported,
//   made before this version or after a program update): the game's own soft reset (A+B+C, then Start with them) with
//   Start kept held, so X002's main loop loads "the newest save" (the original's Soft Reset Reload) and starts its place
//   as Continue does; meanwhile BUP_Dir lists of the game saves only the chosen one, so it is the newest.
#pragma once
#include "sat.h"
#include "saves.h"
#include <string>

struct SnapTie;                                     // snapshot.h
struct SnapIO;

// a game save's bytes are a save the game's lists load (its version word at +8 is 0xF31x, 0xF32x or 0xF33x; not the
// secret file, SF3GLOBAL or anything else kept in backup memory)
bool gamecopy_is_save(const std::vector<u8> &data);

// ---- the copies (game thread) ----
void gamecopy_save_out(void);                       // savewide.cpp pc_save_out: the game made a save's data (x002_save)
void gamecopy_written(int dev, const saves::File &f);   // bup.cpp: BUP_Write wrote f (after op_write's success)
void gamecopy_deleted(int dev, const char *name11);  // bup.cpp: BUP_Delete removed it (its copy moves to pc/game/deleted/)
bool gamecopy_take(std::string &path, SnapTie &tie);   // snapshot.cpp, at the safe point: the copy asked for (false: none)
bool gamecopy_test_copy(int dev, const char *name11);  // (SF3PC_SNAP_TEST copy) a copy of that file asked for, as a save would
void gamecopy_snap(SnapIO &io);                     // (snapshot.cpp's parts) the arm and the copy asked for

// ---- the copies (the window's lists) ----
std::string gamecopy_path(int dev, const char *name11);        // where its copy is ("" without a save folder)
// its copy, usable now: the path; "" and why when none (no copy, another save there now, another build's ...)
std::string gamecopy_usable(int dev, const saves::File &f, std::string *why);

// ---- the restart (the window starts it; the game thread drives it at each V-blank) ----
enum { RELOAD_IDLE = 0, RELOAD_RUNNING = 1, RELOAD_DONE = 2, RELOAD_FAILED = 3 };
bool gamecopy_reload_start(int dev, const char *name11, std::string *why);   // any thread, the game held or running
int gamecopy_reload_state(void);                    // RELOAD_*; DONE / FAILED stay until the next start
std::string gamecopy_reload_message(void);          // FAILED: what happened
bool gamecopy_reload_veiled(void);                  // the screen should be black now (from the start to the load + 20 frames)
// game thread hooks
void gamecopy_frame(u32 frame);                     // sched.cpp, each V-blank-in before pad_latch
bool gamecopy_pad(int port, u16 *bits);             // pad.cpp: the buttons the restart presses (true: in place of all others)
void gamecopy_restarted(void);                      // main.cpp game_restart: the game's soft reset took place
void gamecopy_read(int dev, const char *name11);    // bup.cpp: BUP_Read gave that file
void gamecopy_loaded(void);                         // savewide.cpp pc_save_in: x002_load loaded the file last read
bool gamecopy_dir_hidden(int dev, const saves::File &f);   // bup.cpp BUP_Dir: left out of the directory now
