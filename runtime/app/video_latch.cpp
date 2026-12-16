// The game thread's side of the window: at each V-blank-in, the frame's VdpSnapshot from the Saturn's memory (through
// the platform's accessors), handed to the window, then the sleep to the V-blank's wall-clock time.
//
// What the hardware shows at a V-blank, and so what the snapshot holds:
// - VDP2: its VRAM, colour RAM and registers as they are at the V-blank-in (it composes the frame from them);
// - VDP1: the frame buffer on screen, which VDP1 drew from its VRAM since the previous frame-buffer change. The
//   platform does not draw VDP1 (the renderers draw the command list), so this latch keeps a copy of VDP1 VRAM and its
//   registers taken where the drawing starts: at a frame-buffer change while PTMR is 2 (automatic drawing; SGL's
//   setting), or when PTMR is written with 1 (drawing at once). At the next change that copy goes on screen.
//   Frame-buffer changes, at the V-blank-in: every one in one-cycle mode (FBCR's FCM clear), else one after each write
//   of FCM and FCT set (manual change; SGL writes FBCR = 3 at the V-blank-out before the V-blank-in that changes, 2 at
//   the others, at its 30 frames a second). So the game's command list, sent by SGL's DMA at the V-blank-out, is drawn
//   from the next V-blank-in and shown from the change after that, as on the Saturn.
// - the SGL-level scene list (p0/src/sgltap.cpp, when the tap is on): the frame whose list SGL's DMA last put in VDP1
//   VRAM, taken with each VRAM copy, so it goes on screen with the list it was made from.
// SF3PC_VDP1_LOG=FILE logs VDP1's register writes and the changes (frame, line, what).
#include "app.h"
#include "sat.h"
#include "frontend.h"
#include "sgltap.h"
#include "snapshot.h"
#include <atomic>
#include <SDL3/SDL.h>
#include <cstdio>
#include <cstdlib>
#include <cstring>

namespace app {

Handover g_handover;
LatchControl g_ctl;

void Handover::publish()
{
    {
        std::lock_guard<std::mutex> lk(m);
        std::swap(w, ready);
        fresh = true;
        newest.store(slot[ready].frame);
    }
    cv.notify_one();
}

// (CR1 item 1, the outside review 14 Dec 2026) the slot take() returns is the window's until its next take(): the game writes
// only slot[w], and publish() swaps w with ready, never with r, so the game never writes the slot the window holds. One window
// thread calls take() (a second caller would swap r under the first); no reference counts are needed
FrameOut *Handover::take(int timeout_ms)
{
    std::unique_lock<std::mutex> lk(m);
    if (!fresh && timeout_ms > 0) cv.wait_for(lk, std::chrono::milliseconds(timeout_ms), [&] { return fresh; });
    if (!fresh) return nullptr;
    std::swap(r, ready);
    fresh = false;
    taken.store(slot[r].frame);
    return &slot[r];
}

extern "C" u32 sf3_pc_emblem_show;            // (p0/src/game_abi.cpp) the switch emblem on screen: its picture + 1, 0 none
extern "C" u32 sf3_pc_wide_pad, sf3_pc_wide_bars;     // (game_abi.cpp, W0 A) the widescreen's sides; their bars

namespace {

struct V1Copy {
    std::vector<u8> vram;
    vdpref::Vdp1Regs regs;
    std::shared_ptr<const scene::SceneFrame> scene;     // the scene list the list in vram came from (the SGL tap)
};

// Is a film playing, and where is its picture? 1ST's byte 0x06024600 (the "CD is streaming" flag: 1 a voice file, 2 a
// film) is set to 2 by both players for as long as they play (X009's mvp_play: the title's films, which also set
// 0x060FFC1B; X049's: the ending's clips). X009 copies each picture into a 320 x 224 bitmap on the whole screen
// (picture and the film's own black bars): the area is the frame. X049 draws each picture as VDP1 textures in a
// 240 x 110 area at (40, 20) of the 1x frame, with the credits' text on VDP2 below it (measured on the clips' frames:
// the output's differences with the scaler on cover exactly that rectangle). Nothing outside the area is touched.
// (13 Dec 2026) And the Synchronology's switch emblem: the picture the game's overlay shows (sf3_pc_emblem_show), for the window's
// large picture.
void film_state(FrameOut *o)
{
    o->emblem = (u8)(sf3_pc_emblem_show < 256 ? sf3_pc_emblem_show : 0);
    o->film = rd8(0x06024600) == 2;
    o->wide_pad = (u8)(sf3_pc_wide_pad <= 120 ? sf3_pc_wide_pad : 120);
    o->wide_bars = sf3_pc_wide_bars != 0 || o->film;           // (W0 A) the films are 4:3 pictures
    if (!o->film) return;
    if (rd8(0x060FFC1B) == 1) {
        o->film_rect[0] = 0; o->film_rect[1] = 0; o->film_rect[2] = 320; o->film_rect[3] = 240;
    } else {
        o->film_rect[0] = 40; o->film_rect[1] = 20; o->film_rect[2] = 280; o->film_rect[3] = 130;
    }
}

V1Copy g_drawing, g_shown;          // the list VDP1 draws now; the one the buffer on screen was drawn from
bool g_drawing_valid;
FILE *g_log;
Uint64 g_last_vblank, g_freq, g_target;
double g_sleep_ms;
std::mutex g_park_m;
std::condition_variable g_park_cv;
std::mutex g_tick_m;                // display lock: the window's ticks (at most one waiting)
std::condition_variable g_tick_cv;
int g_ticks;
std::atomic<Uint64> g_tick_at{0};   // when the window's last tick came
double g_wake_ms;
bool g_raised;
u32 g_fatal_at;
// (PC saves) the pause at the game's safe point: the window's request, its outcome, where the thread holds
std::atomic<int> g_hold_req{0}, g_hold_out{-1}, g_hold_at{HOLD_RUNNING};
int g_hold_tries;                   // the pause's V-blanks so far (the first asks for the safe point, the next holds there)
int g_hold_ok = -1;                 // PC saves work in this run (snap_available: asked once)
void park(void);

// the game thread at the safe point (snapshot.cpp snap_point, g_fe_snap_hold): held while paused; a save or a load the
// window asks for is handed back to snap_point, which does it and calls again with the outcome
int hold_at_safe_point(int outcome)
{
    if (outcome != SNAP_HELD) { g_hold_req = 0; g_hold_out = outcome; }
    g_hold_at = HOLD_SAFE;
    while (g_ctl.paused && !g_ctl.quit) {
        int r = g_hold_req.load();
        if (r == SNAP_SAVE) return SNAP_SAVE;
        if (r == SNAP_LOAD) return SNAP_LOAD;
        std::unique_lock<std::mutex> lk(g_park_m);
        g_park_cv.wait_for(lk, std::chrono::milliseconds(20));
    }
    g_hold_at = HOLD_RUNNING;
    if (g_ctl.quit) park();
    g_target = 0;
    return SNAP_GO;
}

void capture(V1Copy &c)
{
    memcpy(c.vram.data(), sat_ptr(0x25C00000), 0x80000);
    c.regs.tvmr = rd16(0x25D00000); c.regs.fbcr = rd16(0x25D00002); c.regs.ptmr = rd16(0x25D00004);
    c.regs.ewdr = rd16(0x25D00006); c.regs.ewlr = rd16(0x25D00008); c.regs.ewrr = rd16(0x25D0000A);
    c.scene = g_sgltap_on ? sgltap_vram_frame() : nullptr;
}

void on_vdp1_write(u32 off, u16 v)
{
    if (g_log) fprintf(g_log, "%u %u w %02X %04X\n", g_frames, sched_line(), off, v);
    if (off == 4 && (v & 3) == 1) {                 // PTMR 1: drawing starts now, into the buffer not on screen
        capture(g_drawing);
        g_drawing_valid = true;
        if (g_log) fprintf(g_log, "%u %u draw-now\n", g_frames, sched_line());
    }
}

double ms_since(Uint64 t) { return (double)(SDL_GetPerformanceCounter() - t) * 1000.0 / (double)g_freq; }

void park(void)
{
    g_ctl.parked = true;
    std::unique_lock<std::mutex> lk(g_park_m);
    g_park_cv.wait(lk, [] { return false; });       // the window ends the process
    // (CR1 item 2) never returns, and the thread is never joined: park() is called from on_vblank_in, inside the game's own
    // call stack, so the game thread can't unwind through the game's C to a join. A spurious wake-up finds the predicate false
    // and waits again; the window thread ends the process (exit), which ends this thread with it
}

void on_vblank_in(u32 frame)
{
    if (!g_raised) {
        g_raised = true;
        thread_priority_raise("game");
        if (const char *e = getenv("SF3PC_TEST_FATAL")) g_fatal_at = (u32)strtoul(e, nullptr, 10);
    }
    // TEST SWITCH: SF3PC_TEST_FATAL=FRAME forces a fatal stop at that V-blank (the crash log and the message box)
    if (g_fatal_at && frame >= g_fatal_at) fatal("test: a fatal stop forced at frame %u (SF3PC_TEST_FATAL)", frame);
    Uint64 t0 = SDL_GetPerformanceCounter();
    double emu_ms = g_last_vblank ? (double)(t0 - g_last_vblank) * 1000.0 / (double)g_freq : 0;   // (after the sleep)
    // VDP1: the frame-buffer change (the platform's decision: p0/src/vdp1fb.cpp, which also swaps the CPU's view)
    u16 fbcr = rd16(0x25D00002), ptmr = rd16(0x25D00004);
    bool change = vdp1fb_changed();
    if (change) {
        if (g_drawing_valid) std::swap(g_shown, g_drawing);
        g_drawing_valid = (ptmr & 3) == 2;
        if (g_drawing_valid) capture(g_drawing);
        if (g_log) fprintf(g_log, "%u %u change fbcr %04X ptmr %04X\n", frame, sched_line(), fbcr, ptmr);
    }
    // the frame
    FrameOut *o = g_handover.write_slot();
    vdpref::VdpSnapshot &s = o->snap;
    s.vdp1_vram = g_shown.vram;
    s.v1 = g_shown.regs;
    o->scene = g_shown.scene;
    s.vdp2_vram.assign(sat_ptr(0x25E00000), sat_ptr(0x25E00000) + 0x80000);
    s.cram.assign(sat_ptr(0x25F00000), sat_ptr(0x25F00000) + 0x1000);
    s.vdp2_regs.assign(sat_ptr(0x25F80000), sat_ptr(0x25F80000) + 0x200);
    o->frame = frame;
    o->game_frame = rd32(0x06029A18);
    o->pad = pad_get(0);
    o->vdp1_change = change;
    film_state(o);
    o->emu_ms = emu_ms;
    o->sleep_ms = g_sleep_ms;
    o->wake_ms = g_wake_ms;
    g_handover.publish();
    if (g_ctl.window_sync) {                        // TEST: wait until the window has taken this frame
        while (g_handover.taken_frame() < frame && !g_ctl.quit) SDL_Delay(0);
    }
    if (g_ctl.quit) park();
    // a pause: first the game's next safe point is asked for (the game goes on to it, a moment of the next frame); a pause
    // still running at the next V-blank (no safe point came) holds here, as before (no PC save then)
    if (g_hold_ok < 0) g_hold_ok = snap_available(nullptr);
    if (!g_ctl.paused) g_hold_tries = 0;
    else if (g_hold_ok && g_hold_tries++ == 0) g_snap_req |= SNAP_REQ_HOLD;
    else {
        g_snap_req &= ~SNAP_REQ_HOLD;               // (a game save's PC copy asked for stays asked: SL6)
        g_hold_at = HOLD_VBLANK;
        while (g_ctl.paused && !g_ctl.quit) {
            std::unique_lock<std::mutex> lk(g_park_m);
            g_park_cv.wait_for(lk, std::chrono::milliseconds(50));
            g_target = 0;
        }
        g_hold_at = HOLD_RUNNING;
        g_hold_tries = 0;
    }
    if (g_ctl.quit) park();
    // real time: the next V-blank's wall-clock time (no catching up after a stall: loading in the debugger, a pause)
    Uint64 now = SDL_GetPerformanceCounter();
    Uint64 period = (Uint64)(sched_frame_seconds() * (double)g_freq);
    g_sleep_ms = 0;
    g_wake_ms = 0;
    if (g_ctl.pacing && !g_ctl.fast) {
        if (!g_target || now > g_target + period * 6) g_target = now;
        g_target += period;
        if (g_ctl.display_lock) {
            // locked to the display: the next V-blank when the window has shown this frame (its tick), at the latest
            // half a period after the own clock's time (a window that stops ticking, e.g. while Windows moves it,
            // hands the pacing back to the own clock)
            Uint64 deadline = g_target + period / 2;
            std::unique_lock<std::mutex> lk(g_tick_m);
            while (!g_ticks && !g_ctl.quit && g_ctl.display_lock) {
                Uint64 t = SDL_GetPerformanceCounter();
                if (t >= deadline) break;
                g_tick_cv.wait_for(lk, std::chrono::microseconds((deadline - t) * 1000000ull / g_freq + 1));
            }
            if (g_ticks) {
                g_ticks--;
                g_target = SDL_GetPerformanceCounter();      // the own clock follows the display
                Uint64 at = g_tick_at.load();
                if (at && g_target > at) g_wake_ms = (double)(g_target - at) * 1000.0 / (double)g_freq;
            }
            g_sleep_ms = ms_since(now);
        } else if (now < g_target) {
            Uint64 ns = (g_target - now) * 1000000000ull / g_freq;
            SDL_DelayPrecise(ns);
            g_sleep_ms = ms_since(now);
        }
    } else g_target = 0;
    g_last_vblank = SDL_GetPerformanceCounter();
}

}  // namespace

void latch_install(void)
{
    g_freq = SDL_GetPerformanceFrequency();
    g_drawing.vram.assign(0x80000, 0);
    g_shown.vram.assign(0x80000, 0);
    g_shown.vram[0] = 0x80;                          // nothing drawn yet: a list that ends at once
    if (const char *p = getenv("SF3PC_VDP1_LOG")) g_log = fopen(p, "w");
    g_fe_vdp1_write = on_vdp1_write;
    g_fe_vblank_in = on_vblank_in;
    g_fe_snap_hold = hold_at_safe_point;
    g_snap_keep_clock = true;                       // a load from the menu keeps this run's clock (the game's saves' dates)
}

void latch_wake(void) { g_park_cv.notify_all(); g_tick_cv.notify_all(); }

int latch_hold_state(void) { return g_hold_at.load(); }
void latch_hold_do(int what) { g_hold_out = -1; g_hold_req = what; g_park_cv.notify_all(); }
int latch_hold_outcome(void) { return g_hold_out.exchange(-1); }

void latch_tick(void)
{
    g_tick_at = SDL_GetPerformanceCounter();
    {
        std::lock_guard<std::mutex> lk(g_tick_m);
        g_ticks = 1;
    }
    g_tick_cv.notify_one();
}

}  // namespace app
