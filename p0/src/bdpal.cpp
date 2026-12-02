// The combat backdrop's palette, kept for its V-blank (PC_NATIVE.md 29; branch speckle, 2 Dec 2026). The game's C is untouched.
//
// X014's export 64, x014_backdrop_load (S3 0x06090550; X007 calls it at every battle's start, X046's viewer too), reads the
// battle's BTLENKEI entry (S1's bank: _SK0000.DAT) to 0x060B0000 (0x060A0000 with the debug flag 0x120), QUEUES its 256
// colours for colour RAM 0x500 (palette 5, NBG0's bitmap palette: s1st_cram_queue, 1ST's transfer queue, copied by the
// next V-blank's interrupt, s1st_dmaq_flush), then decompresses the picture and sends it to VDP2 bank B1. The queue copies
// the colours from 0x060B0000 as they are at that V-blank. On the Saturn that V-blank comes while the picture is
// decompressed and the CD reads that follow take frames, so the colours are still there. On the PC the CD's reads complete
// at once and a CPU budget above 1 shortens the decompression: X005's start (x005_init, 0x0603D7CC) can decompress its 32 x 32
// RGB marker (handle 0x27E) over 0x060B0000's first 2 KB before that V-blank, and palette 5 is then the marker's first 256
// words. Every backdrop dot shows the marker's colour at its index: orange, yellow, white and black dots in the buildings'
// outlines (measured: S1 battle 1 at CPU budget 4, frames 27,989-27,990; at budget 1 the V-blank fell between, a frame
// apart). X014 saves colour RAM 0x500 at each combat's start (x014_scenery_init: to *0x0609A24C) and puts it back after
// every effect, so the whole battle keeps it.
//
// The platform's guard: X014's export slot is a platform function that calls x014_backdrop_load and then, when 1ST's
// queue still holds the palette's transfer from the function's buffer (that V-blank has not come yet), copies the 256
// colours to a page of the platform's own (PC_BDPAL_AT) and points the transfer there. The V-blank's copy then writes the
// colours the function read, at the moment it would have, with the game's own work unchanged (the same queue entries, the
// same copies: no counted cycle differs, so headless runs keep their frames). When the V-blank came inside the function the
// transfer is gone and nothing is done. --palette-guard 0 (test only) leaves the queue as the game made it.
#include "sat.h"
#include "addrplan.h"
#include <cstdio>
#include <cstring>

void *disp_unit_fn(u32 a);                                    // dispatch.cpp
const char *unit_resident_at(u32 a);

namespace {

const u32 X014_EXPORT64 = 0x06088300;          // X014's export table (0x06088000) entry 64: x014_backdrop_load
const u32 DMAQ_N = 0x060224E4;                 // 1ST's transfer queue (1st.c DMAQ_*): count, then 20 sources, destinations, sizes
const u32 DMAQ_SRC = 0x060238CC, DMAQ_DST = 0x0602391C, DMAQ_SIZE = 0x0602396C;
const u32 DMAQ_MAX = 20;
const u32 PAL5 = 0x25F00A00, PAL5_BYTES = 0x200;   // colour RAM 0x500-0x5FF

bool g_on = true;
u64 g_calls, g_kept, g_flushed;

__attribute__((noinline)) void backdrop_load_hle(void)
{
    void *f;
    if (rd16(X014_EXPORT64) == 0xD001 && rd16(X014_EXPORT64 + 2) == 0x402B && rd16(X014_EXPORT64 + 4) == 0x0009)
        f = pc_fn(rd32(X014_EXPORT64 + 8));        // the entry's jump: the function itself
    else
        f = disp_unit_fn(X014_EXPORT64);
    if (!f) fatal("a call to 0x%08X, which has no host function (the backdrop palette guard)", X014_EXPORT64);
    ((void (*)(void))f)();
    const char *u = unit_resident_at(X014_EXPORT64);
    if (!u || strcmp(u, "s3_x014")) return;          // another overlay's export 64: not ours to look at
    g_calls++;
    u32 n = rd32(DMAQ_N);
    if (n > DMAQ_MAX) return;
    for (u32 i = 0; i < n; i++) {
        u32 src = rd32(DMAQ_SRC + 4 * i);
        if (rd32(DMAQ_DST + 4 * i) != PAL5 || rd32(DMAQ_SIZE + 4 * i) != PAL5_BYTES) continue;
        if (src != 0x060B0000 && src != 0x060A0000) continue;     // the function's two buffers (x014_backdrop_load)
        if (!g_on || !mem_mapped(PC_BDPAL_AT)) return;
        for (u32 k = 0; k < PAL5_BYTES; k += 4) wr32(PC_BDPAL_AT + k, rd32(src + k));
        wr32(DMAQ_SRC + 4 * i, PC_BDPAL_AT);
        g_kept++;
        return;
    }
    g_flushed++;                                     // the V-blank came inside the function: the colours are in already
}

} // namespace

// (main.cpp) the guard on X014's export 64; on: the palette's transfer kept (--palette-guard, default 1)
void backdrop_pal_set(int on)
{
    g_on = on != 0;
    disp_hle(X014_EXPORT64, (hostfn)backdrop_load_hle, "X014 export 64 (backdrop palette guard)");
}

void backdrop_pal_report(void)
{
    if (g_calls)
        printf("sf3pc: backdrop palette guard%s: %llu loads, %llu palettes kept for their V-blank, %llu already in\n",
               g_on ? "" : " (off)", (unsigned long long)g_calls, (unsigned long long)g_kept, (unsigned long long)g_flushed);
}
