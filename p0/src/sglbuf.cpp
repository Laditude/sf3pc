// PC-sized buffers for SGL's slave (L7 `pcbuffers`; docs/SGL_PATH.md section 9.5).
//
// SGL (the 3D library in 1ST.BIN) keeps its drawing buffers at fixed addresses, named by a static table of words in 1ST's data
// (0x06021480; the words are the variables the library reads, every frame or start, not once):
//   0x06021488 the SCU's indirect-DMA table  (its size: 0x06010154)       0x0602148C the depth lists
//   0x06021490 the polygon records           (its size: 0x06010158)       0x06021494 the vertex records
//   0x06021498 the shading tables                                          0x0602149C the draw-job queue
// On the Saturn they are 18 KB, 2 KB, 108 KB (two halves of 1,506 records of 36 bytes), 8 KB (512 points of 16 bytes), 3 KB
// and about 48 KB, packed between 0x060CC000 and the matrix stack. With --sgl-limits 1 (and only then) this file points those
// words (and the two size words) at buffers in the platform's part of the PC extension region (addrplan.h PC_SGLB_*), sized for
// 65,536 records a frame. The game's own caps (512 points, 1,500 polygons: request 34/47) are not touched here, so with them
// unchanged the records, the lists and the pixels are the Saturn's, only at other addresses.
//
// When: at every SSHON (the slave's power-on, in fs_system_reinit, before the screen's set-up and the slave's first work reads the
// words). The poke is idempotent: a reload of 1ST.BIN puts the original words back and the next SSHON moves them again. The
// table's contents are verified first (the S3 layout, which the PD shares, and the banked install's 1ST: addresses 0x06021480...);
// any other contents (another 1ST: S1's own, S2's own) leave everything as it is, with one log line.
//
// sgl_slv_nlists (the native slave's depth lists a window has, default 128) goes to 256 when the native slave runs: the bucket is
// the depth's high byte, 256 is the whole range, and the layout follows n (window 1's lists, window 0's, the sort lists). The
// interpreter's original slave has 128 built in, so it is left alone otherwise (and with the E1 check, whose two sides must agree).
//
// The SCU's indirect DMA (io.cpp scu_dma, through sglbuf_dma_*): for SGL's frame table, the 4,096-entry cap is lifted and every
// write that would land at or past the end of VDP1's command area is dropped and counted. The slave gives entry i the VDP1 slot
// 0x25C00060 + 32 i (sgl_slv_screen); the Saturn's table has 1,506 entries, so its slots end at 0x25C0BCA0 and 1ST keeps its own
// VDP1 data right after them (0x25C0BCC0 colours, 0x25C0BCF0 the backdrop sprite's 8 texels, 0x25C0BD00 a table), then the texture
// heap from 0x25C0C300. (wideview, 2 Dec 2026: the bound was VRAM's end, 0x25C80000; a frame of more than 1,506 records, a view window
// above 8 blocks, then wrote commands over the backdrop's texels, the 40-dot patches in the letterbox bars, and from 1,547 records over
// the texture heap.) A frame cut there gets the end command in its last slot, so VDP1's own list stops cleanly; the window draws such a
// frame from the scene list's host array (runtime/video/scene: longer than the area -> FROM_HOST; the frontend turns the scene list on
// with --sgl-limits 1).
#include "sat.h"
#include "snapshot.h"
#include "addrplan.h"
#include "units.h"
#include <cstdio>
#include <cstdlib>
#include <cstring>

extern "C" u32 sgl_cap_points, sgl_cap_polys, pc_model_polys;   // game_abi.cpp (decomp/include/sf3.h)

namespace {

const u32 TABLE = 0x06021480;
const u32 SZ_DMA = 0x06010154, SZ_REC = 0x06010158;
const u32 W_DMA = 0x06021488, W_LISTS = 0x0602148C, W_REC = 0x06021490, W_VERT = 0x06021494, W_SHADE = 0x06021498, W_QUEUE = 0x0602149C;
// the original contents of the entries +0 .. +0x28 (S3's 1ST, the PD's, the banked install's)
const u32 ORIG[11] = {0x060FFC00, 0x06001E00, 0x060CC000, 0x060D0698, 0x060D0E98, 0x060EB628,
                      0x060ED628, 0x060EE228, 0x25A78000, 0x060FA000, 0x060F9DA8};
const u32 ORIG_SZ_DMA = 0x4698, ORIG_SZ_REC = 0x1A790;
// The polygon cap with --sgl-limits 1. Not 65,535: the polygon cap is the high half of GBR+136 (0x060FFC88), and the SLAVE runs with the same GBR
// (0x060FFC00; measured, docs/SGL_PATH.md 9.10), so its 'facing away' counter (1st_sgl7.c:611) adds one to that very halfword for every dropped
// polygon until the master writes the cap again. A cap of 65,535 wraps to 0 on the first culled polygon and every later polygon is dropped.
// 32,767 leaves 32,768 culled polygons a frame (VDP1's command area holds 1,506 records a frame; the scene list draws the rest).
const u32 PC_CAP_POLYS_WIDE = 32767;
const u32 CAP_POINTS_W = 0x06010150, CAP_POLYS_W = 0x06010152;   // 1ST's cap words (points, polygons: the low and high halves of GBR+136)
// VDP1's command area as SGL lays it out on the Saturn (physical addresses): slots 0-2 (the clips and the local coordinates), then the
// 1,506 slots of the table's entries from 0x05C00060; the slot of entry 1,506 (0x05C0BCA0) is the first byte past it. The scene list's
// side of the same bound: runtime/video/scene/scene_exact.h SGL_CMD_AREA_SLOTS (1,509 slots; the self-test checks the two agree)
const u32 CMD_AREA_END = 0x05C0BCA0;
const u32 VDP1_VRAM_END = 0x05FFFFFF;             // (past VDP1 VRAM: the frame buffer, VDP1's registers, VDP2; the clip covers them too)

int g_cl = -1;                                    // --sgl-limits on the command line (it wins over the ini)
bool g_on;                                        // the switch
bool g_active;                                    // the buffers are moved (this 1ST's table verified)
bool g_registered, g_logged_bad;
u32 g_nlists_at;                                  // sgl_slv_nlists's address (the registry's dsyms)
u64 g_applies, g_moves;
u32 g_max_polys;                                  // the most polygons SGL queued in a frame (GBR+116 high half, read when the frame's DMA table is done)
bool g_caps_logged;
// the DMA path's counters
u64 g_dma_tables, g_dma_entries, g_dma_max_entries, g_dma_drop_entries, g_dma_drop_bytes, g_dma_tables_dropping;

// the highest non-zero byte of [base, base + size), or -1 (the platform's region is zeroed at start: what the library
// ever wrote, over the whole run)
inline bool nz8(const u8 *p) { u64 w; memcpy(&w, p, 8); return w != 0; }
s64 high_water(u32 base, u32 size)
{
    const u8 *p = sat_ptr(base);
    u32 i = size;
    while (i >= 8 && !nz8(p + i - 8)) i -= 8;
    while (i && !p[i - 1]) i--;
    return i ? (s64)i - 1 : -1;
}

void report(void)
{
    if (!g_active) return;
    s64 q = high_water(PC_SGLB_QUEUE, PC_SGLB_QUEUE_SIZE), v = high_water(PC_SGLB_VERT, PC_SGLB_VERT_SIZE);
    const u32 half = PC_SGLB_REC_SIZE / 2;
    char b[700];
    int n = snprintf(b, sizeof b, "sf3pc: SGL PC buffers (--sgl-limits): %llu SSHON, %llu moves; high water: queue %lld bytes (the Saturn's: 48,000), "
                     "vertex records %lld points (the Saturn's: 512), most polygons queued in a frame %u (the Saturn's cap: 1,500)", (unsigned long long)g_applies, (unsigned long long)g_moves,
                     (long long)(q + 1), (long long)((v + 16) / 16), g_max_polys);
    for (int h = 0; h < 2; h++) {
        // the slave's records go up from the half's base, the master's quads down from its top: look in each lower and upper half
        const u32 base = PC_SGLB_REC + h * half;
        s64 lo = high_water(base, half / 2);
        const u8 *p = sat_ptr(base);
        u32 i = half / 2;
        while (i < half && !nz8(p + i)) i += 8;
        u32 top_n = i >= half ? 0 : (half - i + 35) / 36;
        n += snprintf(b + n, sizeof b - n, "; records half %d: slave %lld (of 65,536), master quads %u", h, (long long)(lo < 0 ? 0 : lo / 36 + 1), top_n);
    }
    snprintf(b + n, sizeof b - n, "; SCU DMA: %llu SGL tables, most entries in one %llu (VDP1's command area holds 1,506), %llu entries / %llu bytes "
             "dropped past it in %llu tables (drawn from the scene list)", (unsigned long long)g_dma_tables, (unsigned long long)g_dma_max_entries,
             (unsigned long long)g_dma_drop_entries, (unsigned long long)g_dma_drop_bytes, (unsigned long long)g_dma_tables_dropping);
    printf("%s\n", b);
    fflush(stdout);
}

// the two caps (game_abi.cpp's variables, the game C's PLATFORM_PC reads of what the Saturn reads at 0x06010150 / 0x06010152): the words as 1ST
// holds them (--sgl-limits 0, or a table that is not verified), or the most a 16-bit half can hold (the buffers moved)
void caps_from_words(void)
{
    sgl_cap_points = rd16(CAP_POINTS_W);
    sgl_cap_polys = rd16(CAP_POLYS_W);
    pc_model_polys = 0;                                         // (47b) the Saturn's 512 a combat model
    if (!g_caps_logged) {
        g_caps_logged = true;
        printf("sf3pc: SGL's caps from 1ST's words: %u points a mesh (0x%08X), %u polygons a frame (0x%08X)%s\n", sgl_cap_points, CAP_POINTS_W,
               sgl_cap_polys, CAP_POLYS_W, sgl_cap_points && sgl_cap_polys ? "" : " (a zero cap: 1ST's words are not there yet?)");
    }
}

void find_dsym(void)
{
    if (g_nlists_at) return;
    for (int i = 0; i < pc_dsyms_n; i++)
        if (!strcmp(pc_dsyms[i].name, "sgl_slv_nlists")) g_nlists_at = pc_dsyms[i].at;
}

}  // namespace

bool sglnat_wants_native(void);                   // sglnative.cpp: the native slave is on (and not the E1 check)

void sglbuf_cl(int v) { g_cl = v; g_on = v != 0; }
bool sglbuf_cl_given(void) { return g_cl >= 0; }   // --sgl-limits on the command line (main.cpp: a view window above 8 blocks sets it when absent)
void sglbuf_set_ini(int v) { if (g_cl < 0) g_on = v != 0; }
bool sglbuf_on(void) { return g_on; }
bool sglbuf_active(void) { return g_active; }

// SSHON: move the buffers (once per 1ST load), with the table verified first
void sglbuf_apply(void)
{
    caps_from_words();                           // (a table that is not verified, or the switch off: the Saturn's caps)
    if (!g_on) return;
    g_applies++;
    u32 w[11];
    for (int i = 0; i < 11; i++) w[i] = rd32(TABLE + 4 * i);
    bool orig = !memcmp(w, ORIG, sizeof w) && rd32(SZ_DMA) == ORIG_SZ_DMA && rd32(SZ_REC) == ORIG_SZ_REC;
    bool moved = w[2] == PC_SGLB_DMA && w[3] == PC_SGLB_LISTS && w[4] == PC_SGLB_REC && w[5] == PC_SGLB_VERT && w[6] == PC_SGLB_SHADE &&
                 w[7] == PC_SGLB_QUEUE && rd32(SZ_DMA) == PC_SGLB_DMA_SIZE && rd32(SZ_REC) == PC_SGLB_REC_SIZE;
    if (!orig && !moved) {
        bool blank = true;
        for (int i = 0; i < 11; i++) blank &= w[i] == 0;
        if (!blank && !g_logged_bad) {
            g_logged_bad = true;
            printf("sf3pc: --sgl-limits: SGL's buffer table at 0x%08X holds other words than the S3/PD layout's (DMA table 0x%08X, records "
                   "0x%08X, sizes 0x%X/0x%X): the buffers stay where they are\n", TABLE, w[2], w[4], rd32(SZ_DMA), rd32(SZ_REC));
        }
        return;
    }
    if (!mem_mapped(PC_SGLB_LISTS) || !mem_mapped(PC_SGLB_REC + PC_SGLB_REC_SIZE - 1)) {
        if (!g_logged_bad) {
            g_logged_bad = true;
            printf("sf3pc: --sgl-limits: the platform's extension region 0x%08X is not mapped (--ram-cart 0?): the buffers stay where they are\n",
                   PC_EXT_PLATFORM_AT);
        }
        return;
    }
    if (orig) {
        wr32(W_DMA, PC_SGLB_DMA);
        wr32(W_LISTS, PC_SGLB_LISTS);
        wr32(W_REC, PC_SGLB_REC);
        wr32(W_VERT, PC_SGLB_VERT);
        wr32(W_SHADE, PC_SGLB_SHADE);
        wr32(W_QUEUE, PC_SGLB_QUEUE);
        wr32(SZ_DMA, PC_SGLB_DMA_SIZE);
        wr32(SZ_REC, PC_SGLB_REC_SIZE);
        g_moves++;
    }
    // (47b) the polygons a combat model may have stay the Saturn's 512 (pc_model_polys 0) also here. wideview (2 Dec 2026): 0xFFFF (the game's
    // clamp, 640) put the far side's colour records at VDP1 handle 0xFA00 + 640 = 0xFC80, so its records 384-479 landed on X014's / X044's
    // colour ramps at handles 0xFE00, 0xFE20, 0xFE40 (VDP1 0x25C7F000-0x25C7F2FF, rewritten every frame): those polygons of the far model drew
    // with a ramp's flat grey (the "darker metal" of the combat cut-ins with a view window above 8 blocks). 0xFA00-0xFDFF holds 2 x 512 records
    // and no more; a larger model needs the ramps moved in the game C first (docs/PC_NATIVE.md 24.4, the request in the wideview handover).
    pc_model_polys = 0;
    sgl_cap_points = 0xFFFF; sgl_cap_polys = PC_CAP_POLYS_WIDE;   // the buffers hold 65,536 records and points: the points cap is what its half holds; the polygon cap leaves room for the slave's counter (below)
    find_dsym();
    u32 nl = 128;
    if (g_nlists_at && sglnat_wants_native()) { nl = 256; wr32(g_nlists_at, 256); }
    if (!g_active) {
        g_active = true;
        if (!g_registered) { g_registered = true; atexit(report); }
        printf("sf3pc: --sgl-limits: SGL's slave buffers moved to the PC extension region: DMA table 0x%08X (%u KB), lists 0x%08X (%u lists a window), "
               "records 0x%08X (2 x %u), vertex records 0x%08X (%u points; caps 65,535 points, 32,767 polygons; a combat model 512 polygons, as on the Saturn), shading 0x%08X, queue 0x%08X (%u KB)\n", PC_SGLB_DMA,
               PC_SGLB_DMA_SIZE >> 10, PC_SGLB_LISTS, nl, PC_SGLB_REC, PC_SGLB_REC_SIZE / 2 / 36, PC_SGLB_VERT, PC_SGLB_VERT_SIZE / 16,
               PC_SGLB_SHADE, PC_SGLB_QUEUE, PC_SGLB_QUEUE_SIZE >> 10);
    }
}

// E1's compared windows (what the Saturn's caps can reach inside the moved buffers): base and size, up to max; returns how many
int sglbuf_windows(u32 *base, u32 *size, int max)
{
    if (!g_active) return 0;
    const u32 half = PC_SGLB_REC_SIZE / 2, rw = 0xD400;       // the Saturn's half: 1,506 records
    const u32 B[9] = {PC_SGLB_LISTS, PC_SGLB_SHADE, PC_SGLB_DMA, PC_SGLB_VERT, PC_SGLB_QUEUE, PC_SGLB_REC, PC_SGLB_REC + half - rw,
                      PC_SGLB_REC + half, PC_SGLB_REC + 2 * half - rw};
    const u32 S[9] = {0x1000, 0x1000, 0x4800, 0x2100, 0x10000, rw, rw, rw, rw};
    int n = 0;
    for (; n < 9 && n < max; n++) { base[n] = B[n]; size[n] = S[n]; }
    return n;
}

// ---- SCU DMA (io.cpp) ----
// is this indirect table SGL's frame table (with the switch on, moved)?
bool sglbuf_dma_is_frame_table(u32 t)
{
    return g_active && t == rd32(W_DMA);
}

// the entry cap of SGL's table (its size word / 12, and a few)
u32 sglbuf_dma_cap(void) { return rd32(SZ_DMA) / 12 + 16; }

void sglbuf_dma_table_done(u32 entries, bool dropped)
{
    // a cut table: its last slot inside the command area gets the end command (CMDCTRL bit 15), so VDP1's own list (the VDP1 path of a frame
    // without a scene list) ends there instead of reading 1ST's data past the area as commands
    if (dropped) bus_wr16(0x20000000u | (CMD_AREA_END - 32), 0x8000);
    g_dma_tables++;
    { u32 c = rd16(0x060FFC74); if (c > g_max_polys) g_max_polys = c; }   // the frame's polygon count (GBR+116's high half) at its table
    g_dma_entries += entries;
    if (entries > g_dma_max_entries) g_dma_max_entries = entries;
    if (dropped) g_dma_tables_dropping++;
}

// one entry of SGL's table (destination dst, n bytes): how many bytes may be written (everything below the command area's end);
// the rest is dropped and counted
u32 sglbuf_dma_clip(u32 dst, u32 n)
{
    u32 d = dst & 0x1FFFFFFF;
    if (d < 0x05C00000 || d >= VDP1_VRAM_END || (d < CMD_AREA_END && d + n <= CMD_AREA_END)) return n;   // (not a VDP1 slot: as before; a slot past the area
                                                                                // is 1ST's data, the texture heap, then the frame buffer, VDP1's registers, VDP2)
    u32 keep = d >= CMD_AREA_END ? 0 : CMD_AREA_END - d;
    g_dma_drop_entries++;
    g_dma_drop_bytes += n - keep;
    return keep;
}

// (PC saves, snapshot.cpp) SGL's buffers moved for this 1ST
void sglbuf_snap(SnapIO &io) { io.v(g_active); }
