// The upload registry (docs/SGL_PATH.md section 9.2): every DMA the platform sees that writes VDP1's VRAM, with where the
// bytes came from, and where residency knows the source, the disc file and offset. A texture's content key
// (runtime/video/scene/texkey.h) can then be named by its source.
// Seen: the SCU's DMA (io.cpp), the SH-2's DMA controller (onchip.cpp), the CD block's direct transfers into VDP1 VRAM
// (residency_load's callers). NOT seen: the game's own CPU writes into VRAM (no hook there), so a texture it copies or
// decompresses by CPU shows no entry here. Active only with --tex-report (g_upreg_on); off, nothing is recorded.
#pragma once
#include "sat.h"

extern bool g_upreg_on;
// a DMA wrote [dst, dst + n) from src: via 1 SCU, 2 SH-2 DMAC. dst is the first address written; contiguous: the writes
// were contiguous bytes (else n is the count of bytes moved and the range is only the first extent)
void upreg_dma(int via, u32 src, u32 dst, u32 n, bool contiguous);
// residency_load: bytes [pos, pos + n) of file `id` are now at [to, to + n) (work RAM, or VDP1 VRAM directly)
void upreg_load(int id, u32 pos, u32 to, u32 n);

struct UpSrc {
    u32 vram = 0, len = 0;      // the upload's range (byte offset in VDP1 VRAM)
    u32 src = 0;                // the source address (work RAM, ...), 0 for a CD transfer straight in
    u32 frame = 0;
    u8 via = 0;                 // 1 SCU DMA, 2 SH-2 DMAC, 3 CD block straight in
    int file = -1;              // the disc file the source bytes were loaded from (-1: not known)
    u32 file_off = 0;           // ... and the byte offset in it of the upload's first byte
    u64 seq = 0;                // the upload's number (from 1): upreg_seq() at a later time tells which came after
};
// the latest upload that covers VDP1 VRAM byte `off` (granularity 32 bytes: an upload that touches the granule counts)
bool upreg_find(u32 off, UpSrc *out);
// the number of the latest upload (0: none yet)
u64 upreg_seq(void);
// totals for the report
struct UpStats { u64 dmas = 0, vram_dmas = 0, bytes = 0, with_file = 0, loads = 0; };
UpStats upreg_stats(void);
// the file's name on the disc (for a report)
bool upreg_file_name(int id, char *name, size_t n);
