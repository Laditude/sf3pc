// The SGL stream tap (p0/src/sgltap.cpp; docs/SGL_PATH.md phase SG1): the scene list per frame, read beside the
// original slave from the command stream 1ST's builders write.
#pragma once
#include "sat.h"
#include <memory>

namespace scene { struct SceneFrame; }
namespace enh { struct Reader; }

extern bool g_sgltap_on;                       // slave.cpp, io.cpp, sched.cpp test it
void sgltap_enable(void);                      // the tap on (the window's setting video.scene_list; --sgl-check)
void sgltap_check_open(const char *path);      // --sgl-check FILE (test): gate E0 at every drawing start, the tap's cost
void sgltap_e2_open(const char *path);         // --sgl-e2 FILE (test): gate E2, the float front end against the records (runtime/video/enhanced)
void sgltap_signal(void);                      // slave.cpp: the master signalled, before the slave runs
void sgltap_list_dma(u32 table);               // io.cpp: an indirect SCU DMA reads its table here
void sgltap_vblank_in(u32 frame);              // sched.cpp: each V-blank-in, after the frame-buffer decision
// main.cpp game_restart: a soft reset; the frame being built and the lists before it are the old game's (the restarted
// 1ST writes VDP1 VRAM itself before SGL's next list), so no scene list holds until the next one is DMAed
void sgltap_restart(void);
// the scene frame whose list SGL's DMA put in VDP1 VRAM last (null: none yet): what VDP1 draws from the next drawing
// start; the window's latch takes it with its VRAM copy
std::shared_ptr<const scene::SceneFrame> sgltap_vram_frame(void);
int sgltap_selftest(void);                      // SYNTHETIC unit test of the caps (--sgl-tap-selftest); 0 = ok
const enh::Reader &sgltap_enh_reader(void);    // the float front end's reads of Saturn memory (the window's interpolation builds frames with it)
void sgltap_report(void);                      // the totals (stdout, the check's file); at exit too (headless)

// the native slave (SG5, sglnative.cpp): no watches; the wrappers of the dispatcher's handlers give each command's start
// (its type word's address) and end (the pointer the handler returned), sgl_pc_record's hook each record as it goes into
// its list (the 36-byte record's address, the command's, the polygon's number)
void sgltap_native(bool on);
void sgltap_native_begin(u32 cmd);
void sgltap_native_end(u32 next);
void sgltap_native_record(u32 rec, u32 cmd, u32 k);
u64 sgltap_native_stats(u64 *checked, u64 *bad);      // commands with hooked records; --sgl-check: compared, differing
