// The SGL stream tap (p0/src/sgltap.cpp; docs/SGL_PATH.md phase SG1): the scene list per frame, read beside the
// original slave from the command stream 1ST's builders write.
#pragma once
#include "sat.h"
#include <memory>

namespace scene { struct SceneFrame; }

extern bool g_sgltap_on;                       // slave.cpp, io.cpp, sched.cpp test it
void sgltap_enable(void);                      // the tap on (the window's setting video.scene_list; --sgl-check)
void sgltap_check_open(const char *path);      // --sgl-check FILE (test): gate E0 at every drawing start, the tap's cost
void sgltap_signal(void);                      // slave.cpp: the master signalled, before the slave runs
void sgltap_list_dma(u32 table);               // io.cpp: an indirect SCU DMA reads its table here
void sgltap_vblank_in(u32 frame);              // sched.cpp: each V-blank-in, after the frame-buffer decision
// the scene frame whose list SGL's DMA put in VDP1 VRAM last (null: none yet): what VDP1 draws from the next drawing
// start; the window's latch takes it with its VRAM copy
std::shared_ptr<const scene::SceneFrame> sgltap_vram_frame(void);
void sgltap_report(void);                      // the totals (stdout, the check's file); at exit too (headless)
