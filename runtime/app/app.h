// The front end of the 64-bit program (M1): the window, the frame hand-over from the game's thread, real-time pacing,
// the display options, keyboard and gamepads. README.md in this folder describes it.
//
// Threads: the game's C runs on its own thread on the counted clock (p0/src/sched.cpp); at each V-blank-in it calls
// latch_vblank_in (through frontend.h's hook), which builds the frame's VdpSnapshot from the Saturn's memory (VDP1 as
// latched at its last frame-buffer change, VDP2 as it is now), hands it over and sleeps to the V-blank's wall-clock
// time. The main thread owns SDL: events, input, the GPU renderer (runtime/video/gpu) and the swapchain.
#pragma once
#include "../video/ref/vdp_snapshot.h"
#include "../video/scene/scene_list.h"
#include <atomic>
#include <condition_variable>
#include <cstdint>
#include <map>
#include <memory>
#include <mutex>
#include <string>
#include <vector>

namespace app {

using u8 = uint8_t;
using u16 = uint16_t;
using u32 = uint32_t;

// ---- one displayed frame, handed from the game's thread to the window ----
struct FrameOut {
    vdpref::VdpSnapshot snap;       // VDP1 VRAM and registers as the frame buffer on screen was drawn; VDP2 now
    // the SGL-level scene list that VDP1 list was made from (p0/src/sgltap.cpp; null when the tap is off or the list
    // did not come from SGL's stream), latched with that VRAM copy
    std::shared_ptr<const scene::SceneFrame> scene;
    u32 frame = 0;                  // the V-blank-in count (the harness's frame number)
    u32 game_frame = 0;             // the game's own frame counter (0x06029A18)
    u16 pad = 0;                    // the pad the next frame reads (frontend.h PAD_* bits)
    bool vdp1_change = false;       // VDP1 changed frame buffers at this V-blank-in
    // a film is playing (X009's or X049's player: 1ST's byte 0x06024600 is 2) and where its picture is, in dots of the
    // 1x frame (x0, y0, x1, y1; x1, y1 exclusive; the renderer clips it to the frame): the film scaler's area
    bool film = false;
    float film_rect[4] = {0, 0, 0, 0};
    // (13 Dec 2026) the Synchronology's switch emblem is on screen (SF3Sync decomp/s3/emblem.c, sf3_pc_emblem_show): its picture
    // + 1, 0 none; the window draws the install's large picture (banks/emblem_4x.bin) over the frame, with NBG0's colour offset
    u8 emblem = 0;
    // (16 Dec 2026, W0 A) the widescreen: the dots added on each side (the game's sf3_pc_wide_pad) and whether the sides are black (the
    // game's sf3_pc_wide_bars, or a film playing), latched with the frame
    u8 wide_pad = 0;
    bool wide_bars = false;
    double emu_ms = 0;              // the game's thread since the last V-blank-in, its sleep left out
    double sleep_ms = 0;            // the pacing's sleep before this frame
    double wake_ms = 0;             // display lock: from the window's tick to the game's thread running again
};

// a triple buffer: the game's thread fills one slot while the window reads another; the newest whole frame waits in
// the third. Neither side ever waits for the other (the window may skip frames, the game never stalls on it).
class Handover {
public:
    FrameOut *write_slot() { return &slot[w]; }                           // game thread
    void publish();                                                       // game thread
    // window: the newest frame if one came since the last call (waits up to timeout_ms for one), else nullptr
    FrameOut *take(int timeout_ms);
    u32 newest_frame() const { return newest.load(); }
    u32 taken_frame() const { return taken.load(); }                       // the last frame the window took (SG8's window sync)
private:
    FrameOut slot[3];
    int w = 0, ready = 1, r = 2;
    bool fresh = false;
    std::atomic<u32> newest{0};
    std::atomic<u32> taken{0};
    std::mutex m;
    std::condition_variable cv;
};

// ---- the game thread's side (video_latch.cpp) ----
struct LatchControl {
    std::atomic<bool> pacing{true};         // sleep to each V-blank's wall-clock time
    std::atomic<bool> fast{false};          // fast forward (held key): no sleep
    std::atomic<bool> paused{false};
    // TEST (SG8, --window-sync 1): the game's thread waits at each V-blank until the window has taken the frame it handed over, so a
    // run without pacing shows every frame (the window never skips one; the frame numbers and the scene lists are then the same every run)
    std::atomic<bool> window_sync{false};
    std::atomic<bool> quit{false};          // the window closes: the game's thread parks at its next V-blank
    std::atomic<bool> parked{false};
    // presentation locked to the display (vsync on, the display's refresh a whole multiple of the game's 59.8 Hz):
    // the window ticks once per frame it shows (latch_tick) and the game's thread runs one V-blank per tick instead
    // of sleeping to its own clock, so every refresh shows a new frame. The counted time is unchanged (one V-blank
    // of game per frame); only the wall-clock rate follows the display (60 Hz: 0.33% faster). Without ticks the
    // game's own clock takes over within half a period.
    std::atomic<bool> display_lock{false};
    // the game's wall-clock rate against its own clock while locked (display refresh / k / 59.8; 1 otherwise): the
    // ratio a sound stream drained at a fixed sample rate is to be played faster by (SDL_SetAudioStreamFrequencyRatio)
    std::atomic<float> rate_ratio{1.0f};
};
extern Handover g_handover;
extern LatchControl g_ctl;
void latch_install(void);                   // sets the platform's hooks (before the game's thread starts)
void latch_wake(void);                      // un-pause / quit: wakes a paused game thread
// (13 Dec 2026, PC saves: p0/src/snapshot.cpp) a pause holds the game thread at the game's next safe point (a function
// entry or loop of the game's C outside interrupts), where a whole-game save or load can be made; if none comes within a
// frame the pause holds at the V-blank as before, and saving waits for the next pause
enum { HOLD_RUNNING = 0, HOLD_SAFE = 1, HOLD_VBLANK = 2 };
int latch_hold_state(void);                 // where a pause holds the game thread now
void latch_hold_do(int what);               // (HOLD_SAFE only) SNAP_SAVE to snap_save_path, SNAP_LOAD from snap_load_path
int latch_hold_outcome(void);               // its outcome once (SNAP_SAVED ...), -1 while none
void latch_tick(void);                      // window (display lock): one frame shown, the game may run the next
// the threads' scheduling (frontend.cpp): the window's and the game's thread are raised above other programs' normal
// threads so a busy machine delays them less (SF3PC_PRIORITY=normal|high|mmcss, a test switch; default high)
void thread_priority_raise(const char *who);

// ---- input (input.cpp) ----
struct InputMap;
InputMap *input_load(const std::string &path, std::string &log);    // writes the default mapping when missing
void input_frame(InputMap *m);              // main thread: keyboard + every open gamepad -> pad_set_live / pad_tap
void input_key_down(InputMap *m, int scancode);         // events: taps
void input_pad_button_down(InputMap *m, int button);
void input_gamepad_added(InputMap *m, uint32_t id, std::string &log);
void input_gamepad_removed(InputMap *m, uint32_t id);
bool input_owns_scancode(InputMap *m, int scancode);    // the key is mapped to a Saturn button
bool input_owns_button(InputMap *m, int button);        // the gamepad button is mapped to a Saturn button
int input_button_from_name(const char *name);           // SDL's gamepad button names; south/east/west/north too

// ---- the configuration files (ini.cpp): "key = value" lines under [section]s, # comments ----
struct Ini {
    std::map<std::string, std::string> kv;              // "section.key" -> value
    bool load(const std::string &path);
    std::string get(const std::string &k, const std::string &def = "") const;
    int geti(const std::string &k, int def) const;
    double getf(const std::string &k, double def) const;
};
// rewrites the values of the keys given ("section.key") in the file, keeping its comments and order; appends missing
bool ini_update(const std::string &path, const std::map<std::string, std::string> &values);
// adds the keys of DEFAULTS (the default file's text) that the file lacks, with their comments; the number added, -1: not written
int ini_add_missing(const std::string &path, const char *defaults);
bool write_text(const std::string &path, const char *text);
std::string exe_dir(void);

}  // namespace app
