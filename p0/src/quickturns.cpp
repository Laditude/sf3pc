// Quick enemy turns (--quick-enemy-turns 0|1, sf3pc.ini [run] quick_enemy_turns; PC_NATIVE.md 17): the AI's own
// deliberate one-frame pauses skipped, the game's C untouched.
//
// An enemy's turn spends about 15 V-blanks inside x012_ai_turn in `s1st_frame_wait(1)` calls the AI makes on purpose
// (cpubudget_report.md, "What caused the AI pause"): x012_ai_set_points (0x06070688) waits a frame first,
// x012_ai_choose (0x06077DA8) one before each strategy class it tries, and x012_ai_wander (0x060782DC) one every four
// candidates of a target scan. Nothing a player sees waits there: the camera's flight, the status window, the move range
// and every other wait are other callers.
//
// The platform takes 1ST's frame wait (0x060111C0) as its own function (disp_hle) and asks who called it: the host
// return address lies inside one of the three functions (from the function's start to the next function's start among
// the units') or it does not. A call from those three returns at once; any other call, and every call with the option
// off, goes on to the game's C. What a skipped wait would have run is the frame's own work only (1ST's level 0x100
// jobs, SGL's frame synch and drawing, the pad's edges): the game's frame counter and SGL's random state step fewer
// times, so a battle's later random draws come out otherwise (the drift the timing rule allows), and nothing else
// differs. Off by default for headless runs and tests; in play the launcher writes sf3pc.ini's [run] quick_enemy_turns = 0
// for a Base edition's profile (tools/installer/pcapp/core.py quick_turns_value), so Base plays with it off.
#include "sat.h"
#include <cstdio>
#include <cstdlib>
#include <cstdint>

void *disp_unit_fn(u32 a);                                    // dispatch.cpp
void *disp_fn_next(void *f);

namespace {

const u32 FRAME_WAIT = 0x060111C0;
const u32 CALLERS[3] = {0x06070688, 0x06077DA8, 0x060782DC};  // x012_ai_set_points, x012_ai_choose, x012_ai_wander
uintptr_t g_lo[3], g_hi[3];                                   // their host code's range (0: not found yet)
bool g_have;
void (*g_orig)(s32);
u64 g_skipped[3], g_calls;

__attribute__((noinline)) void frame_wait_hle(s32 n)
{
    if (!g_orig) g_orig = (void (*)(s32))disp_unit_fn(img_fn(FRAME_WAIT));
    if (!g_have) {                                            // the callers' units are resident by the first AI turn
        bool all = true;
        for (int i = 0; i < 3; i++) {
            if (!g_lo[i]) {
                void *f = disp_unit_fn(CALLERS[i]);
                if (f) { g_lo[i] = (uintptr_t)f; g_hi[i] = (uintptr_t)disp_fn_next(f); }
            }
            all = all && g_lo[i] && g_hi[i];
        }
        g_have = all;
    }
    g_calls++;
    if (n == 1 && g_have) {
        uintptr_t r = (uintptr_t)__builtin_return_address(0);
        for (int i = 0; i < 3; i++)
            if (r > g_lo[i] && r < g_hi[i]) { g_skipped[i]++; return; }
    }
    g_orig(n);
}

} // namespace

// on: the three callers' waits are skipped (called once before the game runs)
void quick_turns_set(int on)
{
    if (on) disp_hle(img_fn(FRAME_WAIT), (hostfn)frame_wait_hle, "1ST frame wait (quick enemy turns)");
}

void quick_turns_report(void)
{
    if (g_calls)
        printf("sf3pc: quick enemy turns: %llu of %llu frame waits skipped (set_points %llu, choose %llu, scans %llu; "
               "callers found: %d)\n", (unsigned long long)(g_skipped[0] + g_skipped[1] + g_skipped[2]),
               (unsigned long long)g_calls, (unsigned long long)g_skipped[0], (unsigned long long)g_skipped[1],
               (unsigned long long)g_skipped[2], g_have ? 1 : 0);
}
