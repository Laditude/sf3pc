// What the game's C names under PLATFORM_PC (SF3Sync decomp/include/sf3.h, options.h; P1), and the memory intrinsics
// the IR rewrite turns into platform calls.
//
// - sf3_pc_sr_get / sf3_pc_sr_set: SF3_SR_GET / SF3_SR_SET, the SH-2's status register (the interrupt level, bits
//   4-7): the platform's (sched.cpp), so a lowered level delivers what is pending, as the rewrite's own stc/ldc rule.
// - sf3_pc_caller_r13: SF3_CALLER_R13, the r13 effects 31 and 34 read from their caller (an uninitialised local the
//   original reads). On the Saturn that is 1ST's frame wait's loop counter when its jobs run its tasks: 0 in a one-frame
//   wait, the only kind the effects run under. A platform variable, 0; a frame wait of more frames would set it.
// - sf3_pc_trap: SF3_TRAPA(n), the original's "this must not happen" stop (effect 2's trapa #9): reported, the run ends.
// - the switches (sf3_opt_<NAME>, OPT(X)) are generated with the build from options.h (opts.cpp).
// - pc_memcpy / pc_memmove / pc_memset: the game's structure copies (clang's llvm.memcpy and friends) on Saturn
//   addresses, a byte at a time through the bus where either side is a register, else on the host buffers.
#include "sat.h"
#include "snapshot.h"
#include <cstdio>
#include <cstring>

extern "C" {
u32 sf3_pc_sr_get(void) { return pc_sr_get(); }
void sf3_pc_sr_set(u32 v) { pc_sr_set(v); }
s32 sf3_pc_caller_r13 = 0;
// (wide ids phase 1) SGL's two caps, PLATFORM_PC variables the game C reads (sf3.h; HOST_VAR in m3/tools/ir_m3.py): the platform sets them at
// SSHON, before the first sgl_screen_init (sglbuf.cpp sglbuf_apply: the Saturn's words, or 65,535 with --sgl-limits 1)
u32 sgl_cap_points = 0;
u32 sgl_cap_polys = 0;
// (wide ids phase 2, 47b; decomp/include/sf3.h) the polygons one combat model may have, X014's and X044's colour records a side:
// 0 = the Saturn's 512; the game clamps it to PC_MODEL_POLYS_MAX (640). Set with the caps (sglbuf.cpp): 0 with either --sgl-limits value
// since wideview (2 Dec 2026): above 512 the far side's records overlap the game's colour ramps at VDP1 handle 0xFE00 (PC_NATIVE.md 24.4)
u32 pc_model_polys = 0;
// the title's music after Start (SF3Sync decomp/include/title_wait.h): 1ST's frame count + 1 as the title's scene took Start, 0 none;
// the four title scenes write it, X002 reads it before the next scene's song
u32 sf3_pc_title_out = 0;
// the old song's last notes (SF3Sync decomp/s3/1st.c song_rings): 1ST's frame count + 1 as a song was let go, 0 none
u32 sf3_pc_song_out = 0;
// (13 Dec 2026) the Synchronology's switch emblem on screen (SF3Sync decomp/s3/emblem.c): its picture + 1, 0 none; the window draws
// the install's large picture over the frame while it is set (runtime/app/frontend.cpp emblem_overlay)
u32 sf3_pc_emblem_show = 0;
// (14 Dec 2026, the owner's EM13 B) the switch emblem's tune is being started: set by the overlay right before it queues the song
// start on player 0 (cleared by it when that could not be queued); the sound takes it with the next song start on player 0 the
// driver takes, and counts player 0 as effects until the one after (runtime/audio/sound.cpp emblem_watch)
u32 sf3_pc_emblem_tune = 0;
// (wide ids phase 4, 46b; decomp/include/pc_sizes.h) the table sizes the game reads by name, set before the game starts
// (main.cpp: --pc-size NAME=V, or --pc-objects / --pc-view-blocks / --pc-fx-slots-own). 0 = the game's own value. PLACEHOLDERS:
// what the PC ships is the owner's choice (the SF3PC question sheet, rows S3 and P3); today every default is 0
u32 pc_objects = 0;          // X005's object pool: 0 = 80, at most 256
u32 pc_view_blocks = 0;      // the field map's window, blocks across: 0 = 8, 1 to 16 (above 8: see pc_atlas.cpp, the atlas room)
u32 pc_fx_slots_own = 0;     // 0 = the game fills the effect slot tables at each models_init, 1 = the platform's data
// (15 Dec 2026, P1b A; SF3 Decomp pc_sizes.h PC_DEPOT_MOST) the most of one item without a rare byte in the depot and the deals: 0 (and
// below 9) the Saturn's 9, up to 99. main.cpp sets 99 at a play start unless sf3pc.ini's [run] depot_most (the launcher writes 9 for the
// Base editions) or --pc-size depot_most=N says otherwise; other starts keep the Saturn's 9 (the reference runs)
u32 sf3_pc_depot_most = 0;
// (16 Dec 2026, W0 A; SF3 Decomp widescreen.h "the PC's widescreen", pc_sizes.h pc_wide_pad_now) the PC's widescreen:
// sf3_pc_wide_pad   the dots added on each side of the 4:3 picture (0 = 4:3, 53 = 16:9, 120 = 21:9; the game reads at most 120). The
//                   platform sets it, the game only reads it: SGL's window at each window call (a map's or a scene's start, each
//                   combat), the effects at their start, the rain at a particle's restart, the corner boxes as they open, X003's
//                   shading spans at each rebuild. 0 = today's picture exactly
// sf3_pc_wide_bars  the game writes it: 1 while the picture is one whose background ends at the 4:3 edge (the battle preparation,
//                   the switch emblem, the PD's illustrations): the window draws the 4:3 picture with black side bars. Kept in
//                   the PC's saves (game_abi_snap) and cleared at a soft reset (main.cpp game_restart)
u32 sf3_pc_wide_pad = 0;
u32 sf3_pc_wide_bars = 0;
// (12 Dec 2026, the icon pack) PC_ICON_TEX(src, w, h): a menu icon's image, w x h bytes at src, about to be uploaded: noted for the
// window's smooth icons (runtime/app/iconpack.cpp)
void iconpk_note(const u8 *bytes, u32 w, u32 h);
void sf3_pc_icon_tex(u32 src, s32 w, s32 h)
{
    if (w > 0 && h > 0 && w <= 64 && h <= 64 && (src >> 24 & 0xF) == 6) iconpk_note(sat_ptr(src), (u32)w, (u32)h);   // work RAM-H only
}
// (12 Dec 2026, the character sprites' outlines) PC_SPRITE_TEX(id, src, w, h): a frame of sprite set id, w x h 16-bit dots at src, about to be
// uploaded: noted for the window's smooth outlines (runtime/app/spriteedge.cpp)
void sproutl_note(int id, const u8 *bytes, u32 w, u32 h);
void sf3_pc_sprite_tex(s32 id, u32 src, s32 w, s32 h)
{
    if (w > 0 && h > 0 && w <= 504 && h <= 255 && (src >> 24 & 0xF) == 6 && (src & 0xFFFFF) + (u32)w * (u32)h * 2 <= 0x100000) sproutl_note(id, sat_ptr(src), (u32)w, (u32)h);   // work RAM-H only
}
void sf3_pc_trap(u32 n) { fatal("trapa #%u in the game's C (the original's stop for what must not happen)", n); }
// (P8) a function the runtime-switch transform wrote once per combination of its switch conditions met a combination
// it did not expect (m3/tools/rt_transform.py; the id is a CRC-32 of the file and the function's name)
void sf3_pc_rt_none(u32 id) { fatal("a combination of switch values the runtime transform did not expect (function 0x%08X)", id); }
extern u32 pc_cyc_pending;
// (SF3Sync request 39) a graphical-only wait gave up after PC_WAIT_CAP_FRAMES frames (the owner's round 3 answer: PC
// give-ups only for waits shown graphical only; Work/sf3pc/waits). The site's name is a string in the game's data (a
// Saturn address, as every game pointer): logged once per call (each capped wait calls once); the game carries on.
void sf3_pc_wait_capped(u32 site)
{
    char nm[96];
    u32 i = 0;
    for (; i < sizeof nm - 1 && mem_mapped(site + i); i++)
        if (!(nm[i] = (char)bus_rd8(site + i))) break;
    nm[i] = 0;
    fprintf(stderr, "sf3pc: a wait gave up (PC wait cap) at %s\n", i ? nm : "?");
}
}

// a plain memory range (no register, inside one host buffer: the same MB word throughout)
static bool plain(u32 a, u32 n)
{
    if (!n) return true;
    u32 last = a + n - 1;
    if (last < a || !mem_mapped(a) || !mem_mapped(last)) return false;
    for (u32 mb = a >> 20; mb <= last >> 20; mb++)
        if (is_io(mb << 20) || pc_memmap[mb] != pc_memmap[a >> 20]) return false;
    return true;
}

// --pc-vacated-watch (vacated.cpp, test only): a copy's two ranges noted for the game function that made it (the copy itself then runs as
// always; vw_quiet keeps a byte-wise copy's bus accesses from being noted a second time, as the platform's)
void vw_c_range(u32 a, u32 n, bool wr, const void *ra);
extern int g_vw_quiet;

static void memmove_(u32 dst, u32 src, u32 n)
{
    pc_cyc_pending += 8 * ((n + 3) / 4);                  // as the loads and stores of a word copy
    if (plain(dst, n) && plain(src, n)) { memmove(sat_ptr(dst), sat_ptr(src), n); return; }
    g_vw_quiet++;
    // (CR1 item 6d) src + n could wrap only for a range at the top of the 4 GB space, which no Saturn address reaches
    if (dst <= src || dst >= src + n)
        for (u32 i = 0; i < n; i++) bus_wr8(dst + i, bus_rd8(src + i));
    else
        for (u32 i = n; i-- > 0;) bus_wr8(dst + i, bus_rd8(src + i));
    g_vw_quiet--;
}

extern "C" void pc_memmove(u32 dst, u32 src, u32 n)
{
    if (g_vw_on) { vw_c_range(src, n, false, __builtin_return_address(0)); vw_c_range(dst, n, true, __builtin_return_address(0)); }
    memmove_(dst, src, n);
}

extern "C" void pc_memcpy(u32 dst, u32 src, u32 n)
{
    if (g_vw_on) { vw_c_range(src, n, false, __builtin_return_address(0)); vw_c_range(dst, n, true, __builtin_return_address(0)); }
    memmove_(dst, src, n);
}

extern "C" void pc_memset(u32 dst, u8 v, u32 n)
{
    pc_cyc_pending += 4 * ((n + 3) / 4);
    if (g_vw_on) vw_c_range(dst, n, true, __builtin_return_address(0));
    if (plain(dst, n)) { memset(sat_ptr(dst), v, n); return; }
    g_vw_quiet++;
    for (u32 i = 0; i < n; i++) bus_wr8(dst + i, v);
    g_vw_quiet--;
}

// --pc-size NAME=V (and the three named switches): sets one of the variables above. Returns false for a name or value it does not know
extern "C" bool pc_size_set(const char *name, unsigned long v)
{
    if (!strcmp(name, "objects") || !strcmp(name, "pc_objects")) { pc_objects = (u32)v; return v <= 0xFFFF; }
    if (!strcmp(name, "view_blocks") || !strcmp(name, "pc_view_blocks")) { pc_view_blocks = (u32)v; return v <= 0xFFFF; }
    if (!strcmp(name, "fx_slots_own") || !strcmp(name, "pc_fx_slots_own")) { pc_fx_slots_own = (u32)v; return v <= 1; }
    if (!strcmp(name, "depot_most") || !strcmp(name, "sf3_pc_depot_most")) { sf3_pc_depot_most = (u32)v; return v <= 99; }
    if (!strcmp(name, "wide_pad") || !strcmp(name, "sf3_pc_wide_pad")) { sf3_pc_wide_pad = (u32)v; return v <= 120; }   // (the window: sf3pc.ini's [video] shape)
    return false;
}

// (PC saves, snapshot.cpp) the platform variables the game's C reads and writes
void game_abi_snap(SnapIO &io)
{
    io.v(sf3_pc_caller_r13); io.v(sgl_cap_points); io.v(sgl_cap_polys); io.v(pc_model_polys);
    io.v(sf3_pc_title_out); io.v(sf3_pc_song_out); io.v(sf3_pc_emblem_show); io.v(sf3_pc_emblem_tune);
    io.v(sf3_pc_wide_bars);
}
