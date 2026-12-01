// The video hardware state a frame is made from: what the game leaves in VDP1 and VDP2 at a frame change. The
// renderers (this CPU reference and, later, the GPU path) read only this, never Saturn memory: the platform layer fills
// it by copying through its accessors (sat_ptr on VDP1 VRAM 0x25C00000, VDP2 VRAM 0x25E00000, colour RAM 0x25F00000,
// the VDP2 registers 0x25F80000 and its latched VDP1 registers), and the replay tool fills it from a .vdps file
// (tools/vdpsnap.py). All memories are kept in the Saturn's byte order.
#pragma once
#include <cstdint>
#include <map>
#include <string>
#include <vector>

namespace vdpref {

using u8 = uint8_t;
using u16 = uint16_t;
using u32 = uint32_t;
using s32 = int32_t;
using s64 = int64_t;

enum : u8 { CMD_UNKNOWN = 0, CMD_FROM_2D = 1, CMD_FROM_SGL3D = 2 };

struct Vdp1Regs {
    u16 tvmr = 0, fbcr = 0, ptmr = 0, ewdr = 0, ewlr = 0, ewrr = 0;
};

struct VdpSnapshot {
    std::vector<u8> vdp1_vram;      // 512 KB
    std::vector<u8> vdp1_vram_alt[2];   // optional (replay only): VDP1 VRAM a frame earlier and a frame later
    std::vector<u8> vdp1_fb;        // optional: two 256 KB framebuffers (512 x 256 x 16 bit) as the emulator left them
    std::vector<u8> vdp2_vram;      // 512 KB
    std::vector<u8> cram;           // 4 KB
    std::vector<u8> vdp2_regs;      // 512 bytes
    Vdp1Regs v1;
    // A command list kept in host memory instead of VDP1 VRAM (docs/SGL_PATH.md section 9, "drawing past VDP1's
    // room"): host_slots 32-byte commands in draw order (Saturn byte order) from host_cmds; slot k stands for VDP1
    // address 32 * k, so CMDLINK words (address / 8) keep their meaning, and a jump past the array ends the list.
    // Textures, colour tables and Gouraud tables are still read from vdp1_vram. The pointer is valid for one draw
    // (the owner clears it after); copies of the snapshot copy only the pointer. host_slots 0 or null: the list is
    // walked in vdp1_vram as always.
    const u8 *host_cmds = nullptr;
    u32 host_slots = 0;
    // Where each command of the list comes from (docs/SGL_PATH.md 9.17): one byte per 32-byte slot (slot k = the command at
    // address 32 * k, in VRAM and in a host list alike), CMD_FROM_SGL3D for a polygon SGL's slave made from a 3D object (walls,
    // floors, models), CMD_FROM_2D for every other command (the master's ready 2D commands: windows, text, the HUD, characters;
    // sprites; SGL's own head and backdrop), 0 where nothing is known (a snapshot without the SGL stream, a list the stream
    // does not explain). The renderer filters textures and samples them finely only for the 3D ones; a command with no
    // class is drawn as it was before the split. Valid for one draw, like host_cmds; copies of the snapshot copy the pointer.
    const u8 *cmd_cls = nullptr;
    u32 cmd_cls_slots = 0;
    int fb_draw = 0;                // the buffer VDP1 draws into; the other one is on screen
    int ref_w = 0, ref_h = 0;       // optional reference frame (RGB, 8 bits per channel)
    std::vector<u8> ref_rgb;
    std::map<std::string, std::string> meta;

    u16 reg(u32 off) const { return (u16)(vdp2_regs[off & 0x1FE] << 8 | vdp2_regs[(off & 0x1FE) + 1]); }
    // the buffer on screen in the next frame, from the emulator's copy (empty when the snapshot has none): the one
    // the state does not draw into, unless display_override says otherwise. In one-cycle mode (FBCR change bits clear,
    // VDP1 changes buffers by itself) the emulator sometimes shows the other one next (measured), so the replay
    // decides between the two against the reference frame (--pick-fb)
    int display_override = -1;
    int display_index() const { return display_override >= 0 ? display_override : fb_draw ^ 1; }
    const u8 *display_fb() const { return vdp1_fb.empty() ? nullptr : &vdp1_fb[(size_t)display_index() * 0x40000]; }
};

bool load_snapshot(const char *path, VdpSnapshot &out, std::string &err);

static inline u16 be16(const u8 *p) { return (u16)(p[0] << 8 | p[1]); }
static inline u32 be32(const u8 *p) { return (u32)p[0] << 24 | (u32)p[1] << 16 | (u32)p[2] << 8 | p[3]; }

}  // namespace vdpref
