// The exact back end (docs/SGL_PATH.md section 4, gate E0): the VDP1 command list made again from a scene list, with
// the original slave's own records attributed to their entries, in the order SGL's frame end (stream type 4) puts
// them; the existing rasterisers (CPU reference and GPU) then draw it, so the pixels are today's by construction.
//
// The list, as type 4 and SGL's SCU DMA lay it out from VDP1 VRAM 0x25C00000 in 32-byte slots:
//   0-2   SGL's system clip, the user clip, the local coordinates (FrameState::head)
//   then  1ST's backdrop sprite when GBR+0xB0 bit 7 is set (FrameState::backdrop_cmd)
//         the records of bucket group 0: depth key descending, equal keys in the order the slave pushed them
//         (type 4's radix sort: 128 buckets by the key's high byte, pushed at the front as the handlers emit; each
//         bucket moved onto 256 lists by the low byte, again at the front, so equal keys come back in push order)
//         with a second group (type 56): its clip and local commands, then its records the same way
//   last  the end command (0x8000)
#pragma once
#include "scene_list.h"

namespace scene {

struct ExactList {
    std::vector<u8> bytes;          // the list from VDP1 VRAM 0x25C00000 (Saturn order)
    u32 slots = 0;                  // 32-byte commands, the end command included
    std::vector<u8> cls;            // per slot: CLS_3D for the records of OBJECT entries, CLS_2D for all others (scene_list.h)
};

void exact_build(const SceneFrame &f, ExactList &out);

// VDP1's command area as SGL lays it out on the Saturn: slots 0-2 (SGL's clips, the local coordinates), then one slot per entry of the SCU
// table's 1,506 from 0x25C00060, so 0x25C00000-0x25C0BC9F. Past it 1ST keeps its own VDP1 data (the backdrop sprite's texels at 0x25C0BCF0)
// and the texture heap (0x25C0C300). With --sgl-limits 1 the platform drops SGL's slot writes past the area and puts the end command into
// its last slot (p0/src/sglbuf.cpp CMD_AREA_END, the same bound); a longer frame is drawn from the host array (wideview, 2 Dec 2026)
constexpr u32 SGL_CMD_AREA_SLOTS = 1509;
constexpr u32 VDP1_VRAM_SLOTS = 0x80000 / 32;

struct ExactMatch {
    bool equal = false;
    bool too_long = false;          // the list is longer than the room compared (max_slots): VRAM holds at most its first slots
    int first_diff = -1;            // the first slot that differs (-1: none); for a list too long, within its first max_slots - 1 slots
    u32 slots = 0;
};
// the list against a VDP1 VRAM image (512 KB, Saturn order): every slot whole, the end command's first halfword. A list longer than
// max_slots (default: all of VRAM) is too_long; then only its first max_slots - 1 slots are compared (first_diff), the room's last slot
// being the end command the cut put there
ExactMatch exact_compare(const ExactList &l, const u8 *vram, u32 max_slots = VDP1_VRAM_SLOTS);

// The back end's step for a frame: the list built from the scene list is checked against the list already in the
// latched VRAM copy (the VDP1 path's input, kept as the check) and, when equal, written over it, so the renderer draws
// the scene list's list. On a difference vram is left as it is (the VDP1 path) and false comes back.
bool exact_apply(const SceneFrame &f, u8 *vram, ExactList &scratch, ExactMatch *m = nullptr);

// The same step with the list kept in host memory (docs/SGL_PATH.md section 9, "drawing past VDP1's room"): scratch
// holds the built list afterwards whatever comes back, as an array of 32-byte commands in draw order (scratch.bytes,
// scratch.slots; slot k is VDP1 address 32 * k). What comes back says where the frame is drawn from:
//   FROM_VRAM  the list fits and equals the latched one: written over it, as exact_apply does (host list not needed)
//   FROM_HOST  the list is longer than VDP1's 512 KB (or force_host, the gate's switch), or, with limits_raised, longer
//              than SGL's command area (SGL_CMD_AREA_SLOTS: it is never written over 1ST's data and the texture heap in
//              the copy, wideview): the renderer takes the commands from scratch (VdpSnapshot::host_cmds); vram is not
//              touched, textures and tables are read from it
//   DIFFERS    the list fits but is not the latched one: the VDP1 path (vram as it is), as exact_apply; with
//              limits_raised (SG6: the PC-raised drawing limits, sgl_limits) a frame that has a scene list is trusted
//              instead: not equal to the latched list -> FROM_HOST (the VRAM list may be the capped one), so DIFFERS
//              is then never returned
enum class ExactUse { FROM_VRAM, FROM_HOST, DIFFERS };
ExactUse exact_prepare(const SceneFrame &f, u8 *vram, ExactList &scratch, ExactMatch *m = nullptr,
                       bool force_host = false, bool limits_raised = false);

}  // namespace scene
