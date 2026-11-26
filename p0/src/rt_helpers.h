// 1ST's hand-written runtime helpers (0x06020C6C-0x0602118F) as host code, step for step (P1). The game's C calls them
// by address; bios.cpp registers these in their place, and p0/tests/rt_check.py proves each against the original bytes
// of the player's 1ST.BIN run in runtime/sh2's interpreter (shift counts 0-63 and beyond, negative values, division by
// zero, 0x80000000 / -1, random arguments, every size and alignment of the memory helpers).
//
// The divisions copy the originals' DIV0S/DIV0U/DIV1/ROTCL sequences, so every input gives the original's result:
// 0x06021024 (unsigned) gives 0xFFFFFFFF for a zero divisor; 0x06020E14 (signed) gives 0 there and 0x80000000 for
// 0x80000000 / -1. The shifts take their count unsigned: past 31 both give 0 (0x06020D3C is arithmetic).
//
// (P0 had a logical 0x06020D3C with the count masked by 31 and 0 for 0x06021024's zero divisor: both wrong.)
// When SF3Sync's PC runtime C (decomp/s3/1st_rt.c, branch pc-ground-1) is merged, these addresses are ORIG() C in the
// 1ST unit and the registrations in bios.cpp, which come first in dispatch, are to be dropped.
#pragma once
#include <cstdint>
#include <cstring>

namespace rt {

typedef uint32_t u32;
typedef int32_t s32;

struct Flags { u32 T = 0, Q = 0, M = 0; };

inline void rotcl(Flags &f, u32 &rn) { u32 t = rn >> 31; rn = rn << 1 | f.T; f.T = t; }

// DIV1 Rm,Rn (the SH-2 manual's definition)
inline void div1(Flags &f, u32 rm, u32 &rn)
{
    u32 old_q = f.Q, tmp0, tmp1;
    f.Q = rn >> 31;
    rn = rn << 1 | f.T;
    if (!old_q) {
        if (!f.M) { tmp0 = rn; rn -= rm; tmp1 = rn > tmp0; f.Q = f.Q ? tmp1 == 0 : tmp1; }
        else { tmp0 = rn; rn += rm; tmp1 = rn < tmp0; f.Q = f.Q ? tmp1 : tmp1 == 0; }
    } else {
        if (!f.M) { tmp0 = rn; rn += rm; tmp1 = rn < tmp0; f.Q = f.Q ? tmp1 == 0 : tmp1; }
        else { tmp0 = rn; rn -= rm; tmp1 = rn > tmp0; f.Q = f.Q ? tmp1 : tmp1 == 0; }
    }
    f.T = f.Q == f.M;
}

inline void div0s(Flags &f, u32 rm, u32 rn) { f.Q = rn >> 31; f.M = rm >> 31; f.T = f.Q ^ f.M; }

inline void subc(Flags &f, u32 rm, u32 &rn)
{
    u32 tmp1 = rn - rm, tmp0 = rn;
    rn = tmp1 - f.T;
    f.T = (tmp0 < tmp1) | (tmp1 < rn);
}

inline void addc(Flags &f, u32 rm, u32 &rn)
{
    u32 tmp1 = rn + rm, tmp0 = rn;
    rn = tmp1 + f.T;
    f.T = (tmp0 > tmp1) | (tmp1 > rn);
}

// 0x06021024: r4 / r5 unsigned
inline u32 udiv(u32 r4, u32 r5)
{
    Flags f;                                       // div0u: M = Q = T = 0
    u32 r0 = 0;
    for (int i = 0; i < 32; i++) { rotcl(f, r4); div1(f, r5, r0); }
    rotcl(f, r4);
    return r4;
}

// 0x06020E14: r4 / r5 signed
inline u32 sdiv(u32 r4, u32 r5)
{
    u32 r1 = r4, r0 = r5, r2 = 0, r3 = 0;
    if (r0 == 0) return 0;
    Flags f;
    div0s(f, r2, r1);
    subc(f, r3, r3);
    subc(f, r2, r1);
    div0s(f, r0, r3);
    for (int i = 0; i < 32; i++) { rotcl(f, r1); div1(f, r0, r3); }
    rotcl(f, r1);
    addc(f, r2, r1);
    return r1;
}

// 0x06020C6C: r4 << r5 (count unsigned; past 31: 0)
inline u32 shl(u32 r4, u32 r5) { return r5 > 31 ? 0 : r4 << r5; }

// 0x06020D3C: r4 >> r5 arithmetic (count unsigned; past 31: 0)
inline u32 ashr(u32 r4, u32 r5) { return r5 > 31 ? 0 : (u32)((s32)r4 >> r5); }

// 0x0602137C (1ST's copy of the BIOS's SCU-mask change, also served for SYS_CHGSCUIM 0x06000344): with interrupts
// masked, the mask's copy at 0x06000348 becomes (copy & andm) | orm and goes to the SCU's IMS (0x25FE00A0) as it is;
// when the halfword andm | orm is not negative, 1 to 0x25FE00A8 (the A-bus interrupt acknowledged); then the old level
struct ScuMask { u32 copy; bool ack; };
inline ScuMask chgscuim(u32 copy, u32 andm, u32 orm)
{
    return ScuMask{(copy & andm) | orm, (int16_t)(uint16_t)(andm | orm) >= 0};
}

// 0x06020EB4 memset(dst, c, n) on plain memory (host p = dst's bytes): n taken signed, none at or below 0; returns dst
inline u32 memset_host(uint8_t *p, u32 dst, u32 c, u32 n)
{
    if ((s32)n > 0) memset(p, (int)(c & 0xFF), n);
    return dst;
}

// 0x06020F08 memcpy(dst, src, n) for ranges that don't overlap (on overlapping ones the original's word steps show:
// the platform runs it then): n signed; returns dst
inline u32 memcpy_host(uint8_t *d, const uint8_t *s, u32 dst, u32 n)
{
    if ((s32)n > 0) memcpy(d, s, n);
    return dst;
}

} // namespace rt
