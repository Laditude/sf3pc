// SF3PC: the SCSP's effect DSP (stage 2 of the SCSP model, scsp.h).
//
// The program: 128 steps a sample, each a 64-bit word MPRO (the chip's 0x800 + 8 * step: four words, high first).
// The fields, by their names in Sega's manual (ST-077 figure 5.1, the signal names), at the bit positions measured
// on the reference (tools/scsp/dsp_ref.py; Work/sf3pc/scsp2_report.md):
//   word 0: TRA 14-8 (TEMP read), TWT 7 (TEMP write), TWA 6-0
//   word 1: XSEL 15, YSEL 14-13, IRA 11-6 (input select), IWT 5 (MEMS write), IWA 4-0
//   word 2: TABLE 15, MWT 14, MRD 13, EWT 12, EWA 11-8, ADRL 7, FRCL 6, SHIFT 5-4, YRL 3, NEGB 2, ZERO 1, BSEL 0
//   word 3: COEF 14-9 (the coefficient's number), NOFL 8 (measured), MASA 6-2, ADREB 1, NXADR 0
// What a step does, measured where the manual is silent (constants, widths, order, pipeline: see the report):
//   INPUTS  IRA 0-31 MEMS, 32-47 MIXS << 4, 48-49 EXTS << 8, 50-63 none (INPUTS keeps the last step's)
//   X       XSEL ? INPUTS : TEMP[(TRA + MDEC_CT) & 127]
//   Y       YSEL 0 FRC_REG, 1 COEF (13 bits signed), 2 Y_REG[23:11], 3 Y_REG[15:4] (unsigned)
//   B       ZERO ? 0 : (BSEL ? ACC : TEMP), negated with NEGB
//   SHIFTED the accumulator before this step's sum through the shifter: SHIFT 0 saturated to 24 bits, 1 doubled and
//           saturated, 2 doubled, 3 as it is (2, 3 wrap at 24 bits)
//   ACC     (X * Y >> 12) + B, 26 bits
//   TEMP[(TWA + MDEC_CT) & 127] = SHIFTED (TWT); FRC_REG (FRCL) = SHIFT 3 ? SHIFTED[11:0] : SHIFTED[23:11];
//   Y_REG = INPUTS (YRL); ADRS_REG (ADRL) = SHIFT 3 ? SHIFTED[23:12] : INPUTS[23:16], signed; EFREG[EWA] =
//   SHIFTED >> 8 (EWT)
//   memory  MRD / MWT at the word MADRS[MASA] + (TABLE ? 0 : MDEC_CT) + (ADREB ? ADRS_REG : 0) + NXADR, within the
//           ring (TABLE 0) or 64K words (TABLE 1), from RBP; 16-bit words, floating point unless NOFL
//           (sign, 4-bit exponent, 11-bit mantissa; 0x6000 is zero, 0x0000 half scale); a read reaches IWT two
//           steps later, a write lands a step later (the pipeline in run())
// MDEC_CT counts down one a sample through the ring's length. In the chip: the DSP reads the input mixer's sums of
// the sample before, and EFREG goes out in the sample it is written (Scsp::step). Checked: random programs state for
// state against the reference (tools/scsp/dsp_ref.py fuzz: TEMP, MEMS, EFREG, MDEC_CT and all of sound RAM after a
// frame), and through the chip's output (tools/scsp/dsp_cases.py, the game's DELAY.EXB among them).
#include "scsp.h"
#include "sat.h"            // the platform's accessors for Saturn memory (p0/src)
#include <cstring>

namespace scsp {

namespace {

inline s32 sx(s32 v, int bits) { int sh = 32 - bits; return (s32)((u32)v << sh) >> sh; }

// a 24-bit value to the ring's 16-bit floating point: the sign, an exponent (how many bits after the sign repeat it,
// up to 12) and the 11 bits after those
u16 to_float(s32 v)
{
    v = sx(v, 24);
    u32 sign = (u32)(v >> 23) & 1;
    u32 u = (u32)v & 0xFFFFFF;
    int e = 0;
    // the bits after the sign that equal it
    while (e < 12 && (((u >> (22 - e)) & 1) == sign)) e++;
    u32 m;
    if (e < 12) m = (u << e) >> 11 & 0x7FF;          // the 11 bits after the first one that differs from the sign
    else m = (u << 11) >> 11 & 0x7FF;
    return (u16)(sign << 15 | (u32)e << 11 | m);
}

// the ring's floating point to 24 bits: the sign, the bit that differs from it (not for exponent 12 and up), the
// mantissa, shifted right by the exponent
s32 from_float(u16 f)
{
    u32 sign = f >> 15, e = (f >> 11) & 15, m = f & 0x7FF;
    u32 u = m << 11;
    if (e > 11) { e = 11; u |= sign << 22; }
    else u |= (sign ^ 1) << 22;
    u |= sign << 23;
    s32 v = sx((s32)u, 24);
    return v >> e;
}

inline s32 sat24(s32 v) { return v > 0x7FFFFF ? 0x7FFFFF : v < -0x800000 ? -0x800000 : v; }

}  // namespace

void EffectDsp::reset()
{
    memset(this, 0, sizeof *this);
}

u16 EffectDsp::read(u32 off) const
{
    off &= 0xFFE;
    if (off >= 0xC00 && off < 0xE00) {
        s32 t = temp[(off - 0xC00) >> 2];
        return (off & 2) ? (u16)(t >> 8) : (u16)(t & 0xFF);
    }
    if (off >= 0xE00 && off < 0xE80) {
        s32 t = mems[(off - 0xE00) >> 2];
        return (off & 2) ? (u16)(t >> 8) : (u16)(t & 0xFF);
    }
    if (off >= 0xE80 && off < 0xEC0) {
        s32 t = mixs[(off - 0xE80) >> 2];
        return (off & 2) ? (u16)(t >> 4) : (u16)(t & 0xF);
    }
    if (off >= 0xEC0 && off < 0xEE0) return (u16)efreg[(off - 0xEC0) >> 1];
    return 0;
}

void EffectDsp::write(u32 off, u16 v, u16 mask)
{
    off &= 0xFFE;
    u16 old = read(off);
    u16 nv = (u16)((old & ~mask) | (v & mask));
    if (off >= 0xC00 && off < 0xE00) {
        s32 &t = temp[(off - 0xC00) >> 2];
        t = (off & 2) ? sx((s32)nv << 8 | (t & 0xFF), 24) : (t & ~0xFF) | (nv & 0xFF);
    } else if (off >= 0xE00 && off < 0xE80) {
        s32 &t = mems[(off - 0xE00) >> 2];
        t = (off & 2) ? sx((s32)nv << 8 | (t & 0xFF), 24) : (t & ~0xFF) | (nv & 0xFF);
    } else if (off >= 0xE80 && off < 0xEC0) {
        s32 &t = mixs[(off - 0xE80) >> 2];
        t = (off & 2) ? sx((s32)nv << 4 | (t & 0xF), 20) : (t & ~0xF) | (nv & 0xF);
    } else if (off >= 0xEC0 && off < 0xEE0) efreg[(off - 0xEC0) >> 1] = (s16)nv;
}

void EffectDsp::run(const u16 *regs, u32 ram, u32 rbp, u32 rbl, u32 mem_mask)
{
    const u16 *coef = regs + (0x700 >> 1), *madrs = regs + (0x780 >> 1), *mpro = regs + (0x800 >> 1);
    if (dfr_pend) {                                // (a read-and-write step's write still waiting: lands now)
        wr16(ram + ((rw_addr * 2) & mem_mask), dfr_val);
        dfr_pend = false;
    }
    for (int step = 0; step < 128; step++) {
        const u16 *w = mpro + 4 * step;
        u16 w0 = w[0], w1 = w[1], w2 = w[2], w3 = w[3];
        int tra = (w0 >> 8) & 0x7F, twt = (w0 >> 7) & 1, twa = w0 & 0x7F;
        int xsel = w1 >> 15, ysel = (w1 >> 13) & 3, ira = (w1 >> 6) & 0x3F, iwt = (w1 >> 5) & 1, iwa = w1 & 0x1F;
        int table = w2 >> 15, mwt = (w2 >> 14) & 1, mrd = (w2 >> 13) & 1, ewt = (w2 >> 12) & 1, ewa = (w2 >> 8) & 15;
        int adrl = (w2 >> 7) & 1, frcl = (w2 >> 6) & 1, shift = (w2 >> 4) & 3, yrl = (w2 >> 3) & 1;
        int negb = (w2 >> 2) & 1, zero = (w2 >> 1) & 1, bsel = w2 & 1;
        int nofl = (w3 >> 8) & 1, cra = (w3 >> 9) & 0x3F, masa = (w3 >> 2) & 0x1F, adreb = (w3 >> 1) & 1, nxadr = w3 & 1;

        // the memory pipeline (measured): every step works out a memory address (rw_addr), whether it reads or
        // writes or not; a read asked for at step n reads at n + 1 (the address of step n), before a write asked for
        // at n lands, and its value reaches IWT from step n + 2. A step asking for both (the game's program never
        // does) reads first; its write waits for a step from n + 2 on that writes something itself (TWT, IWT, MRD,
        // MWT, EWT, FRCL, ADRL or YRL), or for the next sample's start, and goes to the address of the step before,
        // unless a write asked for at n + 1 replaces it (the reference's behaviour, measured)
        if (dfr_pend && ++dfr_age >= 2 && (twt | iwt | mrd | mwt | ewt | frcl | adrl | yrl)) {
            wr16(ram + ((rw_addr * 2) & mem_mask), dfr_val);
            dfr_pend = false;
        }
        if (rd_ready) { rd_val = rd_next; rd_ready = false; }
        if (rd_pend) {
            u16 m = rd16(ram + ((rw_addr * 2) & mem_mask));
            rd_next = rd_nofl ? sx((s32)(s16)m << 8, 24) : from_float(m);
            rd_ready = true;
            rd_pend = false;
        }
        if (wr_pend) {
            wr16(ram + ((rw_addr * 2) & mem_mask), wr_val);
            wr_pend = false;
        }

        // inputs
        s32 in;
        if (ira < 0x20) in = mems[ira];
        else if (ira < 0x30) in = sx(mixs[ira - 0x20] << 4, 24);
        else if (ira < 0x32) in = sx((s32)exts[ira - 0x30] << 8, 24);
        else in = inputs;                          // (measured: 50-63 select nothing, INPUTS holds)
        inputs = in;
        if (iwt) mems[iwa] = rd_val;

        s32 t = temp[(tra + mdec) & 0x7F];
        s32 b;
        if (zero) b = 0;
        else { b = bsel ? acc : t; if (negb) b = -b; }
        s32 x = xsel ? in : t;
        s32 y;
        switch (ysel) {
        case 0: y = sx(frc, 13); break;
        case 1: y = sx(coef[cra] >> 3, 13); break;
        case 2: y = sx(yreg >> 11, 13); break;
        default: y = (yreg >> 4) & 0xFFF; break;
        }
        if (yrl) yreg = in;

        s32 sh;
        switch (shift) {
        case 0: sh = sat24(acc); break;
        case 1: sh = sat24(acc * 2); break;
        case 2: sh = sx(acc * 2, 24); break;
        default: sh = sx(acc, 24); break;
        }
        acc = sx((s32)(((s64)x * y) >> 12) + b, 26);

        if (twt) temp[(twa + mdec) & 0x7F] = sh;
        if (frcl) frc = shift == 3 ? (sh & 0xFFF) : ((sh >> 11) & 0x1FFF);
        {
            u32 a = madrs[masa];
            if (!table) a += mdec;
            if (adreb) a += (u32)adrs;
            if (nxadr) a++;
            a &= table ? 0xFFFFu : rbl - 1;
            rw_addr = rbp + a;
        }
        if (mrd) { rd_pend = true; rd_nofl = nofl; }
        if (mwt) {
            u16 wv = nofl ? (u16)(sh >> 8) : to_float(sh);
            if (mrd) { dfr_pend = true; dfr_age = 0; dfr_val = wv; }
            else { wr_pend = true; wr_val = wv; dfr_pend = false; }
        }
        if (adrl) adrs = shift == 3 ? (sh >> 12) : (in >> 16);     // (measured: signed, 12 and 8 bits)
        if (ewt) efreg[ewa] = (s16)(sh >> 8);
    }
    mdec = (mdec - 1) & (rbl - 1);
}

}  // namespace scsp
