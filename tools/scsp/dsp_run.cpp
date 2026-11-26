// SF3PC: the effect DSP alone, from a given state for a given number of samples (tools/scsp/dsp_ref.py compares the
// result with the reference's state after the same samples).
//
//     dsp_run IN OUT
//
// IN (little-endian): u32 samples, u32 rbp (words), u32 rbl (words), u32 mdec, s32 exts[2], u64 mpro[128] (word 0 in
// the high 16 bits), u16 coef[64] (13 bits), u16 madrs[32], s32 temp[128], s32 mems[32], s32 mixs[16], then sound RAM
// (512 KB, Saturn byte order). OUT: u32 mdec, s32 acc, s32 frc, s32 yreg, s32 adrs, s32 temp[128], s32 mems[32],
// s16 efreg[16], then sound RAM. MIXS stays as given every sample (the input mixer is the chip's, not run here).
#include "scsp.h"
#include "sat.h"
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <vector>

using namespace scsp;

int main(int argc, char **argv)
{
    if (argc < 3) { fprintf(stderr, "usage: dsp_run IN OUT\n"); return 2; }
    char why[256];
    if (!mem_init(why, sizeof why)) { fprintf(stderr, "memory: %s\n", why); return 1; }
    FILE *f = fopen(argv[1], "rb");
    if (!f) { fprintf(stderr, "cannot read %s\n", argv[1]); return 1; }
    u32 hdr[4]; s32 exts[2]; u64 mpro[128]; u16 coef[64], madrs[32]; s32 temp[128], mems[32], mixs[16];
    static unsigned char ram[0x80000];
    bool ok = fread(hdr, 4, 4, f) == 4 && fread(exts, 4, 2, f) == 2 && fread(mpro, 8, 128, f) == 128 &&
              fread(coef, 2, 64, f) == 64 && fread(madrs, 2, 32, f) == 32 && fread(temp, 4, 128, f) == 128 &&
              fread(mems, 4, 32, f) == 32 && fread(mixs, 4, 16, f) == 16 && fread(ram, 1, sizeof ram, f) == sizeof ram;
    fclose(f);
    if (!ok) { fprintf(stderr, "short input\n"); return 1; }
    const u32 RAM = 0x25A00000;
    for (u32 i = 0; i < sizeof ram; i += 2) wr16(RAM + i, (u16)(ram[i] << 8 | ram[i + 1]));
    static u16 regs[0x800];
    for (int i = 0; i < 64; i++) regs[(0x700 >> 1) + i] = (u16)(coef[i] << 3);
    for (int i = 0; i < 32; i++) regs[(0x780 >> 1) + i] = madrs[i];
    for (int i = 0; i < 128; i++)
        for (int k = 0; k < 4; k++) regs[(0x800 >> 1) + 4 * i + k] = (u16)(mpro[i] >> (48 - 16 * k));
    EffectDsp d;
    d.reset();
    for (int i = 0; i < 128; i++) d.temp[i] = temp[i];
    for (int i = 0; i < 32; i++) d.mems[i] = mems[i];
    d.exts[0] = (s16)exts[0]; d.exts[1] = (s16)exts[1];
    d.mdec = hdr[3];
    for (u32 n = 0; n < hdr[0]; n++) {
        for (int i = 0; i < 16; i++) d.mixs[i] = mixs[i];
        d.run(regs, RAM, hdr[1], hdr[2], 0x7FFFF);
    }
    f = fopen(argv[2], "wb");
    if (!f) { fprintf(stderr, "cannot write %s\n", argv[2]); return 1; }
    s32 o[5] = {(s32)d.mdec, d.acc, d.frc, d.yreg, d.adrs};
    fwrite(o, 4, 5, f);
    fwrite(d.temp, 4, 128, f);
    fwrite(d.mems, 4, 32, f);
    fwrite(d.efreg, 2, 16, f);
    for (u32 i = 0; i < sizeof ram; i += 2) { u16 v = rd16(RAM + i); ram[i] = (unsigned char)(v >> 8); ram[i + 1] = (unsigned char)v; }
    fwrite(ram, 1, sizeof ram, f);
    fclose(f);
    return 0;
}
