// Gate E2 (docs/SGL_PATH.md section 4, 9.6): the float front end's enhanced list against the exact records, every frame.
// A test tool: --sgl-e2 FILE (p0/src/main.cpp), with the scene list on (the tap, p0/src/sgltap.cpp, calls e2_frame at each
// frame's close). FILE gets the per-run summary; FILE.frames the detail of frames with a "worse" polygon or a "missing"
// one (a record or a polygon with no partner).
#pragma once
#include "enhanced.h"

namespace enh {

void e2_open(const char *path);
bool e2_on();
void e2_frame(const scene::SceneFrame &f, const Reader &r);     // build the enhanced list and compare it (timed)
void e2_report();                                               // the summary (stdout and FILE); at exit

}  // namespace enh
