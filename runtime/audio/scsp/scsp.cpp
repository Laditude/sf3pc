// SF3PC: the SCSP model, stages 1 to 3 (scsp.h says what is modelled and where each constant comes from).
#include "scsp.h"
#include "sat.h"            // the platform's accessors for Saturn memory (p0/src)
#include <cstring>

namespace scsp {

namespace {

// slot register words (scsp.h: reg(s, w))
enum { W_CTL = 0, W_SA = 1, W_LSA = 2, W_LEA = 3, W_EG1 = 4, W_EG2 = 5, W_TL = 6, W_MOD = 7, W_PITCH = 8, W_LFO = 9,
       W_ISEL = 10, W_PAN = 11 };

const int FRAC_BITS = 18;              // the read point's fraction: OCT -8 with FNS 0 moves 2^-8 of a sample a sample
const int STACK_LAG = 6;
const u32 EG_PHASE = 0;                // the envelope moves on samples of this parity
const int EG_KEYON_LEVEL = 0x280;      // where a key-on's attack starts
const int EG_END = 0x3C0;              // a release this far down stops the slot (heard with SDIR)
               // slot times from a slot's input read to its output in the sound stack

// The LFO's samples per step (256 steps a cycle), from the manual's frequency table (44100 / (f * 256)), checked
// against the reference
const u32 LFO_PERIOD[32] = {1020, 892, 764, 636, 508, 444, 380, 316, 252, 220, 188, 156, 124, 108, 92, 76,
                            60, 52, 44, 36, 28, 24, 20, 16, 12, 10, 8, 6, 4, 3, 2, 1};

inline int sext(int v, int bits) { int m = 1 << (bits - 1); return (v ^ m) - m; }

// the noise generator (measured on the reference's state, scsp3_report): a 17-bit shift register stepped once a slot
// time (32 times a sample), the new bit 16 being bit 0 xor bit 5 (maximal length: 131,071 steps)
inline u32 noise_step(u32 x) { return (x >> 1) | (((x ^ (x >> 5)) & 1) << 16); }

// level arithmetic (measured): an attenuation a in 1/64 octave (the envelope's unit; TL is 4 of them) multiplies by
// a 7-bit mantissa ((~a & 63) | 64) / 128 and shifts right by a / 64
inline s32 attenuate(s32 v, int a)
{
    if (a >= 0x3FF) a = 0x3FF;
    int m = (~a & 0x3F) | 0x40;
    return (v * m) >> (7 + (a >> 6));
}

// the sends' and master volume's steps of 3 dB (measured): half an octave is 3/4, an octave a shift
inline s32 half_octaves(s32 v, int h)
{
    if (h & 1) v = (v * 3) >> 2;
    return v >> (h >> 1);
}

// a level (DISDL, EFSDL: 0 off, 7 full, 6 dB a step) and a pan (bit 4: which side; 0-14 steps of 3 dB, 15 off) into
// the two outputs
inline void send(s32 v, int sdl, int pan, s32 &l, s32 &r)
{
    if (!sdl) return;
    int h = 2 * (7 - sdl), p = pan & 15;
    s32 full = half_octaves(v, h);
    s32 side = p == 15 ? 0 : half_octaves(v, h + p);
    if (pan & 16) { l += full; r += side; } else { l += side; r += full; }
}

}  // namespace

Scsp::Scsp(const Config &c) : cfg_(c) { reset(); }

void Scsp::reset()
{
    memset(reg_, 0, sizeof reg_);
    memset(slot_, 0, sizeof slot_);
    for (Slot &s : slot_) { s.eg = 0x3FF; s.phase = 3; s.dir = 1; }
    memset(stack_, 0, sizeof stack_);
    stack_base_ = 0;
    pend_n_ = pend_done_ = 0;
    scieb_ = scipd_ = mcieb_ = mcipd_ = 0;
    memset(scilv_, 0, sizeof scilv_);
    memset(timer_ctl_, 0, sizeof timer_ctl_);
    memset(timer_cnt_, 0, sizeof timer_cnt_);
    memset(timer_pre_, 0, sizeof timer_pre_);
    lfsr_ = 1;
    sample_ = 0;
    frame_acc_ = 0;
    last_irq_ = 0;
    for (u16 &g : gain_) g = 4096;
    dsp_.reset();
}

// ---- registers ----------------------------------------------------------------------------------------------------

u16 Scsp::read16(u32 off)
{
    off &= 0xFFE;
    if (off < 0x400) {
        u16 v = reg_[off >> 1];
        return (off & 0x1F) == 0 ? (u16)(v & ~0x1000) : v;          // KYONEX reads 0
    }
    switch (off) {
    case 0x400: return (u16)(reg_[0x200] & 0x030F);                  // MEM4MB, DAC18B, MVOL (VER 0)
    case 0x404: return 0x0900;                                       // MIDI: both FIFOs empty, nothing connected
    case 0x408: {
        int s = reg_[0x204] >> 11;
        const Slot &sl = slot_[s];
        return (u16)((reg_[0x204] & 0xF800) | ((sl.pos >> 12) & 15) << 7 | (sl.phase & 3) << 5 | (sl.eg >> 5));
    }
    case 0x418: case 0x41A: case 0x41C: {
        int t = (off - 0x418) >> 1;
        return (u16)(timer_ctl_[t] << 8 | timer_cnt_[t]);
    }
    case 0x41E: return scieb_;
    case 0x420: return scipd_;
    case 0x424: case 0x426: case 0x428: return scilv_[(off - 0x424) >> 1];
    case 0x42A: return mcieb_;
    case 0x42C: return mcipd_;
    }
    if (off >= 0x600 && off < 0x680) return (u16)stack_[(off - 0x600) >> 1];
    if (off >= 0xC00 && off < 0xEE0) return dsp_.read(off);       // TEMP, MEMS, MIXS, EFREG: the DSP's own
    if (off >= 0xEE0) return 0;                                      // EXTS: not readable
    return reg_[off >> 1];
}

u8 Scsp::read8(u32 off)
{
    u16 v = read16(off & ~1u);
    return (off & 1) ? (u8)v : (u8)(v >> 8);
}

void Scsp::write(u32 off, u16 v, u16 mask)
{
    u16 &r = reg_[off >> 1];
    u16 nv = (u16)((r & ~mask) | (v & mask));
    if (off < 0x400) {
        r = nv;
        if ((off & 0x1F) == 0 && (mask & 0xFF00) && (v & 0x1000)) {
            r &= ~0x1000;
            key_execute();
        }
        return;
    }
    switch (off) {
    case 0x418: case 0x41A: case 0x41C: {
        int t = (off - 0x418) >> 1;
        r = nv;
        if (mask & 0xFF00) timer_ctl_[t] = (nv >> 8) & 7;
        if (mask & 0x00FF) { timer_cnt_[t] = (u8)nv; timer_pre_[t] = 0; }
        return;
    }
    case 0x41E: scieb_ = (u16)((scieb_ & ~mask) | (v & mask & 0x7FF)); return;
    case 0x420: if (v & mask & 0x20) scipd_ |= 0x20; return;          // only the CPU's own request can be set
    case 0x422: scipd_ &= ~(v & mask); return;
    case 0x424: case 0x426: case 0x428: if (mask & 0xFF) scilv_[(off - 0x424) >> 1] = (u8)v; return;
    case 0x42A: mcieb_ = (u16)((mcieb_ & ~mask) | (v & mask & 0x7FF)); return;
    case 0x42C: if (v & mask & 0x20) mcipd_ |= 0x20; return;
    case 0x42E: mcipd_ &= ~(v & mask); return;
    case 0x406: r = nv; scipd_ |= 0x200; mcipd_ |= 0x200; return;     // MIDI out: sent at once, the FIFO empty again
    case 0x416:
        r = nv;
        if (nv & 0x1000) dma_run();
        return;
    }
    if (off >= 0x600 && off < 0x680) { stack_[(off - 0x600) >> 1] = (s16)nv; return; }
    if (off >= 0xC00 && off < 0xEE0) { dsp_.write(off, v, mask); return; }
    if (off >= 0xEE0) return;
    r = nv;
}

void Scsp::dma_run()
{
    u32 mem = (u32)(reg_[0x20A] >> 12) << 16 | (reg_[0x209] & 0xFFFE);
    u32 rga = reg_[0x20A] & 0xFFE;
    u32 len = reg_[0x20B] & 0xFFE;
    bool gate = reg_[0x20B] & 0x4000, to_mem = reg_[0x20B] & 0x2000;
    for (u32 i = 0; i < len; i += 2) {
        u32 ma = cfg_.sound_ram + ((mem + i) & 0x7FFFE);
        if (to_mem) wr16(ma, gate ? 0 : read16(rga + i));
        else write16(rga + i, gate ? 0 : rd16(ma));
    }
    reg_[0x20B] &= ~0x1000;
    scipd_ |= 0x10;
    mcipd_ |= 0x10;
}

int Scsp::sound_irq_level() const
{
    u16 p = scipd_ & scieb_;
    int lv = 0;
    for (int b = 0; p; b++, p >>= 1) {
        if (!(p & 1)) continue;
        int k = b < 7 ? b : 7;
        int l = ((scilv_[0] >> k) & 1) | ((scilv_[1] >> k) & 1) << 1 | ((scilv_[2] >> k) & 1) << 2;
        if (l > lv) lv = l;
    }
    return lv;
}

Scsp::SlotView Scsp::slot_view(int s) const
{
    const Slot &sl = slot_[s & 31];
    return SlotView{sl.phase, sl.eg, sl.active, sl.keyons, sl.pos, sl.frac >> (FRAC_BITS - 14), sl.lfo_pos};
}

void Scsp::set_slot_state(int s, const SlotState &st)
{
    Slot &sl = slot_[s & 31];
    sl.active = st.active;
    sl.phase = st.phase & 3;
    sl.keyed = sl.phase != 3;
    sl.fresh = false;
    sl.releasing = false;
    sl.eg = st.eg & 0x3FF;
    sl.pos = st.pos & 0xFFFF;
    sl.frac = (st.frac14 & 0x3FFF) << (FRAC_BITS - 14);
    sl.dir = st.backward ? -1 : 1;
    sl.looped = st.looped;
    sl.ended = false;
    sl.lfo_pos = st.lfo_pos;
    sl.lfo_count = st.lfo_count;
}

// ---- keys -----------------------------------------------------------------------------------------------------------

void Scsp::key_execute()
{
    for (int s = 0; s < 32; s++) {
        bool kb = reg(s, W_CTL) & 0x0800;
        if (kb && !slot_[s].keyed) key_on(s);
        else if (!kb && slot_[s].keyed) key_off(s);
    }
}

void Scsp::key_on(int s)
{
    Slot &sl = slot_[s];
    sl.active = true;
    sl.keyed = true;
    sl.phase = 0;
    // the attack starts at EG_KEYON_LEVEL; when key scaling takes its rate past 62 it starts at the top, and the first
    // envelope clock at or after the key-on ends it without a step (measured: u_ar63, u_keyclock; decay 1 then steps
    // from the next clock on)
    sl.eg = eg_rate(s, reg(s, W_EG1) & 31) >= 63 ? 0 : EG_KEYON_LEVEL;
    sl.fresh = true;
    sl.releasing = false;
    sl.pos = 0;
    sl.frac = 0;
    sl.dir = 1;
    sl.looped = false;
    sl.ended = false;
    sl.keyons++;
    if (on_key) on_key(on_key_ctx, s, true, sample_);
}

void Scsp::key_off(int s)
{
    Slot &sl = slot_[s];
    sl.keyed = false;
    if (sl.active) sl.releasing = true;   // the release starts after this sample's envelope clock (eg_tick)
    else sl.phase = 3;
    if (on_key) on_key(on_key_ctx, s, false, sample_);
}

// ---- the envelope ---------------------------------------------------------------------------------------------------

// the effective rate 0-63 of a 5-bit rate register value, with key rate scaling (measured: KRS 15 is off; otherwise
// 2 * (KRS + OCT) is added when it is above 0; FNS made no difference)
int Scsp::eg_rate(int s, int r) const
{
    if (!r) return 0;
    int krs = (reg(s, W_EG2) >> 10) & 15;
    int e = 2 * r;
    if (krs != 15) {
        int ks = 2 * (krs + sext((reg(s, W_PITCH) >> 11) & 15, 4));
        if (ks > 0) e += ks;
    }
    return e > 63 ? 63 : e;
}

// The envelope (measured against the reference). It moves on every second sample (the EG clock). A rate 4k + r
// (r 0 or 2) below 48 has a period of Q = 2^(12 - k) clocks and steps on the grid of Q/2 clocks: at the grid's odd
// points for r = 0, at three of every four (all but the multiples of 2Q) for r = 2; every period agrees on one
// clock count. From 48 it steps every clock, by more as the rate rises, and r = 2 doubles the step on even clocks.
// A decay or release step adds 1 << ((rate - 48) / 4) (1 below 48, 8 at most); an attack step takes off
// (level >> shift) + 1, shift 4 up to rate 48, one less for each 4 above (1 at least). A key-on starts the attack at
// EG_KEYON_LEVEL whatever the rate (at the top for rate 63), and neither a key-on nor a key-off steps in its own sample.
void Scsp::eg_tick(int s)
{
    Slot &sl = slot_[s];
    bool fresh = sl.fresh;                                           // a key-on in this sample
    sl.fresh = false;
    struct Release {             // a key-off in this sample: the release takes over after this sample's step
        Slot &sl;
        bool on;
        ~Release() { if (on) { sl.phase = 3; sl.releasing = false; } }
    } release{sl, sl.releasing};
    if (((u32)sample_ & 1) != EG_PHASE) return;
    u16 e1 = reg(s, W_EG1), e2 = reg(s, W_EG2);
    if (fresh) {                                                     // a key-on's own clock does not step
        // (an attack that starts at the top ends on this clock: rate 63)
        if (sl.phase == 0 && sl.eg == 0 && (!(e2 & 0x4000) || sl.looped)) sl.phase = 1;
        return;
    }
    u32 clock = (u32)(sample_ >> 1);
    // whether a rate steps on this clock, and by how much more from 48: quarters of a doubling, plus one on
    // doubled clocks
    auto steps = [&](int rate, int &up) {
        up = 0;
        if (rate >= 2 && rate < 48) {
            int k = rate >> 2;
            u32 half = 1u << (11 - k);             // Q/2 clocks
            if ((clock & (half - 1)) == 0) {
                u32 m = (clock >> (11 - k)) & 3;
                return (rate & 2) ? m != 0 : (m & 1) != 0;
            }
            return false;
        }
        if (rate >= 48) { up = ((rate - 48) >> 2) + ((rate & 2) && !(clock & 1) ? 1 : 0); return true; }
        return false;
    };
    int up;
    bool step = true;
    if (sl.phase == 0 && sl.eg == 0 && (!(e2 & 0x4000) || sl.looped)) {
        // an attack at the top when the clock comes (rate 63's) is over: decay 1 takes over on this clock without a
        // step, its decay level checked (measured: u_keyclock, a key-on between two clocks)
        sl.phase = 1;
        step = false;
    } else if (sl.phase == 0) {
        // (EGHOLD: the attack runs as usual, the output is held at full level meanwhile: slot_sample)
        if (steps(eg_rate(s, e1 & 31), up)) {
            int sh = 4 - up;
            if (sh < 1) sh = 1;
            sl.eg -= (sl.eg >> sh) + 1;
            if (sl.eg < 0) sl.eg = 0;
        }
        // at the top the attack ends, with LPSLNK not before the read point has passed the loop start
        if (sl.eg == 0 && (!(e2 & 0x4000) || sl.looped)) sl.phase = 1;
        return;
    }
    int rr;
    switch (sl.phase) {
    case 1: rr = (e1 >> 6) & 31; break;
    case 2: rr = (e1 >> 11) & 31; break;
    default: rr = e2 & 31; break;
    }
    if (step && steps(eg_rate(s, rr), up)) {
        int inc = 1 << (up > 3 ? 3 : up);
        sl.eg += inc;
        if (sl.eg >= 0x3FF) sl.eg = 0x3FF;
        // the release ends a little before silence; the read point has made this sample's step (measured: u_stop,
        // the stopped read points in the reference's state)
        if (sl.phase == 3 && sl.eg >= EG_END) sl.active = false;
    }
    // decay 1 ends at the decay level, checked on every clock, a step or not (measured: with DL 0 a slow D1R ends
    // on the clock after the attack with no step of its own, a fast one after its first step)
    if (sl.phase == 1 && (sl.eg >> 5) >= ((e2 >> 5) & 31)) sl.phase = 2;
}

// ---- the LFO ----------------------------------------------------------------------------------------------------------

void Scsp::lfo_tick(int s)
{
    // the LFO: a countdown of the frequency's period (measured: a new LFOF is taken at the next step, the count runs
    // on through LFORE), then a step of the 8-bit position; LFORE holds the position at 0
    Slot &sl = slot_[s];
    u16 lf = reg(s, W_LFO);
    if (sl.lfo_count <= 1) {
        sl.lfo_count = LFO_PERIOD[(lf >> 10) & 31];
        sl.lfo_pos++;
    } else sl.lfo_count--;
    if (lf & 0x8000) sl.lfo_pos = 0;
}

// ---- samples ----------------------------------------------------------------------------------------------------------

s32 Scsp::fetch(int s, u32 pos)
{
    u16 c = reg(s, W_CTL);
    u32 sa = (u32)(c & 15) << 16 | reg(s, W_SA);
    s32 v;
    if (c & 0x10) v = (s32)(s8)rd8(cfg_.sound_ram + ((sa + pos) & 0x7FFFF)) * 256;   // 8-bit: the high byte
    else v = (s16)rd16(cfg_.sound_ram + ((sa + 2 * pos) & 0x7FFFE));
    // SBCTL (measured: on the 16-bit value, for 8-bit data too): bit 0 inverts the bits below the sign, bit 1 the sign
    if (c & 0x200) v ^= 0x7FFF;
    if (c & 0x400) v ^= 0x8000;
    v = (s16)v;
    return v;
}

// what a slot reads with no sample under its read point (stopped, or its loop-less sample over): 0, which SBCTL still
// turns over; with SSCTL 1 the noise instead
s32 Scsp::empty_word(int s) const
{
    u16 ctl = reg(s, W_CTL);
    if (((ctl >> 7) & 3) == 1) return noise_word();
    s32 v = 0;
    if (ctl & 0x200) v ^= 0x7FFF;
    if (ctl & 0x400) v ^= 0x8000;
    return (s16)v;
}

// a stopped slot (its release over) puts out what it reads (empty_word) at the lowest level: a slot with SBCTL's sign
// bit set puts out -1 (measured: the reference's silence is -2 with two such slots; it adds to the mix like any slot's
// output); with SDIR the word itself, for as long as the slot stays stopped (measured: u_noise, u_loopend: SBCTL's
// 0x7FFF, the noise)
void Scsp::stopped_sample(int s, s32 &l, s32 &r)
{
    Slot &sl = slot_[s];
    s32 v = empty_word(s);
    s32 out = (reg(s, W_TL) & 0x100) ? v : attenuate(v, 0x3FF);
    sl.out = (s16)out;
    sends(s, out, l, r);
}

void Scsp::slot_sample(int s, s32 &l, s32 &r)
{
    Slot &sl = slot_[s];
    u8 p_before = sl.lfo_pos;                      // the pitch side takes the LFO before this sample's step (measured)
    lfo_tick(s);
    if (!sl.active) { stopped_sample(s, l, r); return; }
    u16 ctl = reg(s, W_CTL), lf = reg(s, W_LFO);
    int lp = (ctl >> 5) & 3;
    u32 lsa = reg(s, W_LSA), lea = reg(s, W_LEA);

    // the loop, before the read, with LSA, LEA and LPCTL as they are now (measured: a new LEA counts from the sample
    // it is written in). The end counts once the read point was past the loop start at an earlier sample; then one
    // loop length at most comes off a sample (a step longer than the loop runs past it). Modes: 0 off, the read stops
    // at LEA (below); 1 normal, LSA..LEA again and again; 2 reverse, from the loop start the loop backwards from LEA,
    // again and again; 3 alternating, forwards to LEA, backwards to LSA, and so on
    if (sl.dir > 0) {
        bool was = sl.looped;
        if (!sl.looped && sl.pos >= lsa) {
            sl.looped = true;
            if (lp == 2) { sl.pos = lea - (sl.pos - lsa); sl.dir = -1; }
        }
        if (was && sl.dir > 0 && sl.pos >= lea) {
            switch (lp) {
            case 0: sl.ended = true; sl.pos = lea; break;
            case 1: case 2: sl.pos -= lea - lsa; break;
            case 3: sl.pos = lea - (sl.pos - lea); sl.dir = -1; break;
            }
        }
    } else if ((s32)sl.pos <= (s32)lsa || sl.pos > lea) {
        if (lp == 3) { sl.pos = 2 * lsa - sl.pos; sl.dir = 1; }
        else sl.pos += lea - lsa;
    }

    // the LFO's two outputs: amplitude 0..254 (attenuation), pitch -128..126
    int alfo = 0, plfo = 0;
    {
        u8 p = sl.lfo_pos, q = p_before;
        int aw = (lf >> 3) & 3, pw = (lf >> 8) & 3;
        // the noise waveform, 7 bits as the other waveforms and new every sample whatever the LFO's frequency
        // (measured): the amplitude side takes the generator one step after the slot's own time, the pitch side at it
        // (as the pitch side takes the LFO's position before this sample's step)
        int anoise = (int)(noise_step(lfsr_) & 0xFE), pnoise = (int)(lfsr_ & 0xFE);
        switch (aw) {
        case 0: alfo = p & 0xFE; break;                                // (measured: 7 bits)
        case 1: alfo = p < 128 ? 0 : 0xFE; break;
        case 2: alfo = p < 128 ? 2 * p : 510 - 2 * p; break;
        default: alfo = anoise; break;
        }
        switch (pw) {
        case 0: plfo = (s8)(q & 0xFE); break;                          // (measured: 7 bits, as the AM side)
        case 1: plfo = q < 128 ? 126 : -128; break;
        case 2: plfo = q < 64 ? 2 * q : q < 192 ? 254 - 2 * q : 2 * q - 512; break;
        default: plfo = (s8)pnoise; break;
        }
    }

    // the read point: the pitch (OCT, FNS) and the pitch LFO (measured: the LFO's value is first shifted down by
    // 7 - PLFOS, floored, then moves the 11-bit 1024 + FNS by its top 7 bits times that, >> 6, floored, before the
    // octave's shift: +-1/8 at PLFOS 7, half as much a step down; the manual's table has larger depths; u_plfo3)
    u16 pt = reg(s, W_PITCH);
    int oct = sext((pt >> 11) & 15, 4);
    s32 fn = 0x400 + (pt & 0x3FF);
    int plfos = (lf >> 5) & 7;
    if (plfos) fn += ((fn >> 4) * (plfo >> (7 - plfos))) >> 6;
    // (measured: the step keeps 14 bits of fraction, the lower ones are lost at the low octaves)
    u32 inc = ((u32)fn << (8 + oct)) & ~((1u << (FRAC_BITS - 14)) - 1);

    // FM (measured): the sound stack's two inputs, added, times 2^(MDL - 1) in 2^-15 samples (their average times
    // 2^MDL, its half kept: from MDL 11 an odd sum moves the offset by 1/32; u_song2), 2^MDL samples at full scale, of
    // which 5 bits of fraction count (rounded down); the whole samples wrap as an 11-bit signed number (the manual: 10
    // bits of shift and a sign)
    s32 mod = 0;
    u32 modf = 0;                                  // the offset's fraction, FRAC_BITS
    u16 md = reg(s, W_MOD);
    bool fm = (md >> 12) >= 5;
    if (fm) {
        s32 x = stack_[(stack_base_ + s + ((md >> 6) & 63)) & 63];
        s32 y = stack_[(stack_base_ + s + (md & 63)) & 63];
        s32 m15 = ((x + y) * (1 << ((md >> 12) - 1))) & ~0x3FF;
        mod = sext((m15 >> 15) & 2047, 11);
        modf = (u32)(m15 & 0x7FFF) << (FRAC_BITS - 15);
    }

    // the sample, interpolated (6 bits of the fraction) between the read point and the next. Backward the read point
    // is pos - frac, read as sample pos - 1 with the fraction's ones' complement (measured: 1/64 short of pos itself
    // when the fraction is 0). With FM forward (measured on the reference): the first point is the position plus the
    // offset, its fraction's carry included; the second is the slot's whole position + 1 + the offset with the carry of
    // the offset's fraction and the NEXT slot's fraction (so it is the first + 1 only when the two carries agree; the
    // reference takes the next slot's read point there, unit case fm7). Each offset, carry included, is an 11-bit
    // signed number: one that a carry takes to 1,024 reads 1,024 samples back (u_fm8)
    // A sample without a loop that has run out (LPCTL 0 at LEA) reads nothing (empty_word) while its envelope goes on
    // as usual: the slot sounds SBCTL's word (or the noise) at its level, LFO included, until its release ends
    // (measured: u_loopend)
    s32 v;
    if (sl.ended) v = empty_word(s);
    else {
        s32 p0;
        u32 fr = sl.frac + modf;
        s32 carry = (s32)(fr >> FRAC_BITS);
        u32 f6 = (fr & ((1u << FRAC_BITS) - 1)) >> (FRAC_BITS - 6);
        s32 o0 = fm ? sext((mod + carry) & 2047, 11) : carry;
        if (sl.dir < 0) { p0 = (s32)sl.pos - 1 + o0; f6 = 63 - f6; }
        else p0 = (s32)sl.pos + o0;
        s32 p1 = p0 + 1;
        if (fm && sl.dir > 0)
            p1 = (s32)sl.pos + 1 + sext((mod + (s32)((slot_[(s + 1) & 31].frac + modf) >> FRAC_BITS)) & 2047, 11);
        s32 a = fetch(s, (u32)p0), b = fetch(s, (u32)p1);
        v = a + (((b - a) * (s32)f6) >> 6);
    }
    int ssctl = (ctl >> 7) & 3;
    if (ssctl == 1) v = noise_word();
    else if (ssctl >= 2 && !sl.ended) v = 0;

    // the envelope and the level
    bool audible = sl.eg < EG_END;                 // before this sample's step
    eg_tick(s);
    s32 out;
    if (reg(s, W_TL) & 0x100) out = v;                                // SDIR: the sample as it is
    else {
        int alfos = lf & 7;
        int eg = (sl.phase == 0 && (reg(s, W_EG1) & 0x20)) ? 0 : sl.eg;   // EGHOLD: full level during the attack
        int att = eg + ((reg(s, W_TL) & 0xFF) << 2) + (alfos ? (alfo >> (7 - alfos)) : 0);
        // an envelope at EG_END or below is silent (measured: 0, not the -1 a negative sample would round to), as
        // the release stops there; the sample whose step takes it there still comes out attenuated (measured: -1
        // for a negative sample, in decay and release alike)
        out = (sl.eg >= EG_END && !audible) ? 0 : attenuate(v, att);
    }
    sl.out = (s16)out;

    // move the read point (the loop's ends are dealt with at the next sample's start, above; an ended sample's stays)
    if (!sl.ended) {
        u32 f = sl.frac + (inc & ((1u << FRAC_BITS) - 1));
        u32 step = (inc >> FRAC_BITS) + (f >> FRAC_BITS);
        sl.frac = f & ((1u << FRAC_BITS) - 1);
        if (sl.dir > 0) sl.pos = (sl.pos + step) & 0xFFFF;   // a 16-bit count from SA (measured: a runaway read wraps)
        else sl.pos = (sl.pos - step) & 0xFFFF;
    }

    sends(s, out, l, r);
}

// a slot's output to the direct send and the DSP's input mixer (a stopped slot's too: measured, its -1 with SBCTL's
// sign bit reaches MIXS)
void Scsp::sends(int s, s32 out, s32 &l, s32 &r)
{
    if (gain_[s] != 4096) out = (out * gain_[s]) >> 12;           // the PC mixer (set_slot_gain)
    u16 pan = reg(s, W_PAN);
    send(out, pan >> 13, (pan >> 8) & 31, l, r);
    u16 is = reg(s, W_ISEL);
    if (is & 7) dsp_.mixs_acc[(is >> 3) & 15] += (out << 4) >> (7 - (is & 7));
}

// ---- the sound stack ----------------------------------------------------------------------------------------------------

void Scsp::stack_pend(u64 when, int idx, s16 v)
{
    Pending &p = pend_[pend_n_++ & 7];
    p.when = when; p.idx = (u8)idx; p.v = v;
}

void Scsp::stack_commit(u64 now)
{
    while (pend_done_ != pend_n_ && pend_[pend_done_ & 7].when <= now) {
        const Pending &p = pend_[pend_done_ & 7];
        stack_[p.idx] = p.v;
        pend_done_++;
    }
}

// ---- time -------------------------------------------------------------------------------------------------------------

void Scsp::timers_tick()
{
    for (int t = 0; t < 3; t++) {
        if (++timer_pre_[t] < (1u << timer_ctl_[t])) continue;
        timer_pre_[t] = 0;
        if (++timer_cnt_[t] == 0) { scipd_ |= 0x40 << t; mcipd_ |= 0x40 << t; }
    }
    scipd_ |= 0x400;                                                  // one sample
    mcipd_ |= 0x400;
}

void Scsp::step(s16 &lo, s16 &ro)
{
    s32 l = 0, r = 0;
    // the input mixer: the DSP reads the sums of the sample before (measured: the effect path is one sample behind
    // the direct one)
    for (int i = 0; i < 16; i++) dsp_.mixs[i] = sext(dsp_.mixs_acc[i], 20);
    memset(dsp_.mixs_acc, 0, sizeof dsp_.mixs_acc);
    for (int s = 0; s < 32; s++) {
        // the sound stack: a slot's output reaches it STACK_LAG slot times after the slot reads its own inputs
        // (the manual's pipeline: the inputs are read in the slot's second step, the output written in its seventh),
        // so slot c sees slot s's output of this sample when s <= c - STACK_LAG, else the one of the sample before
        stack_commit((u64)sample_ * 32 + s);
        slot_sample(s, l, r);
        lfsr_ = noise_step(lfsr_);                    // the noise generator: one step a slot time
        if (!(reg(s, W_TL) & 0x200)) stack_pend((u64)sample_ * 32 + s + STACK_LAG, (stack_base_ + s) & 63, slot_[s].out);
    }
    stack_base_ ^= 32;
    // the effect DSP and its returns through slots 0-15's EFSDL/EFPAN, EXTS through slots 16 and 17's
    if (cfg_.effects) {
        u32 rbp = (u32)(reg_[0x201] & 0x7F) << 12, rbl = 0x2000u << ((reg_[0x201] >> 7) & 3);
        dsp_.run(reg_, cfg_.sound_ram, rbp, rbl, 0x7FFFF);
    }
    for (int i = 0; i < 16; i++) {
        u16 p = reg(i, W_PAN);
        send(dsp_.efreg[i], (p >> 5) & 7, p & 31, l, r);
    }
    for (int i = 0; i < 2; i++) {
        u16 p = reg(16 + i, W_PAN);
        send(dsp_.exts[i], (p >> 5) & 7, p & 31, l, r);
    }
    // the output: the master volume (3 dB steps, 0 off), then the output stage
    int mvol = reg_[0x200] & 15;
    s32 o[2] = {l + cfg_.out_bias, r + cfg_.out_bias};
    for (s32 &x : o) {
        if (x > 32767) x = 32767;
        if (x < -32768) x = -32768;
        x = mvol ? half_octaves(x, 15 - mvol) : 0;
        s32 n = x * cfg_.out_gain_num + cfg_.out_gain_den / 2;         // rounded (floor of + 1/2)
        x = n >= 0 ? n / cfg_.out_gain_den : -((-n + cfg_.out_gain_den - 1) / cfg_.out_gain_den);
    }
    lo = (s16)o[0];
    ro = (s16)o[1];
    // the timers
    timers_tick();
    sample_++;
}

u32 Scsp::render(s16 *out, u32 frames, bool stop_on_irq)
{
    for (u32 i = 0; i < frames; i++) {
        step(out[2 * i], out[2 * i + 1]);
        if (stop_on_irq) {
            int lv = sound_irq_level();
            bool rise = lv > last_irq_;
            last_irq_ = lv;
            if (rise) return i + 1;
        }
    }
    return frames;
}

u32 Scsp::frame_samples()
{
    frame_acc_ += 44100.0 / cfg_.field_rate;
    u32 n = (u32)frame_acc_;
    frame_acc_ -= n;
    return n;
}

}  // namespace scsp
