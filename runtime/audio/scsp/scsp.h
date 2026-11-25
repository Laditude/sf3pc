// SF3PC: a model of the Saturn's sound chip (the SCSP), stage 1 (docs/ARCHITECTURE.md "Audio").
//
// What it models: the 32 slots (16- and 8-bit PCM from sound RAM, loop off / normal / reverse / alternating, pitch
// from OCT and FNS with linear interpolation, the envelope generator with its four phases, key rate scaling, EGHOLD
// and LPSLNK, the per-slot LFO on amplitude and pitch, FM through the sound stack, TL, SDIR, the direct send's level
// and pan, the effect send into the DSP's mix stack), the timers A, B and C, both CPUs' interrupt registers and the
// sound CPU's interrupt level, the chip's DMA, the slot monitor, the MIDI ports as a chip with nothing connected, and
// the final mix (master volume, the effect returns). The effect DSP is stage 2: its registers are kept, its inputs
// (MIXS, EXTS) are collected each sample and its outputs (EFREG) mixed back through the slots' EFSDL/EFPAN, through
// the ScspDsp interface below; stage 1's DSP outputs silence.
//
// Sources: Sega's SCSP user's manual (ST-077) for the register layout and behaviour, read as a lead only; every
// constant the manual leaves open (envelope timing, the level and pan arithmetic, interpolation, LFO steps, the output
// stage) was measured against the reference emulator with our own test program and waveforms (tools/scsp, report in
// Work/sf3pc/scsp_report.md). Names are ours.
//
// Memory: sound RAM is the platform's (Saturn byte order, 0x25A00000) and is read and written only through the
// platform's accessors (p0/src/sat.h: rd8/rd16/wr16 on Saturn addresses), never through a host pointer.
//
// Time: one call of step() is one sample at 44,100 Hz. render() produces any number of samples; run_frame() the
// samples of one V-blank interval (a fractional accumulator at the configured field rate). Everything is
// deterministic: the same register writes at the same samples give the same output.
#pragma once
#include <cstdint>

namespace scsp {

typedef uint8_t u8;
typedef uint16_t u16;
typedef uint32_t u32;
typedef uint64_t u64;
typedef int8_t s8;
typedef int16_t s16;
typedef int32_t s32;
typedef int64_t s64;

// Stage 2's effect DSP. The chip hands it, every sample, the mix stack (16 inputs, 20-bit) and the two external
// inputs, and takes back the 16 effect outputs (16-bit). Its program and data are the chip's registers 0x700-0xEFF,
// which the chip stores (regs()) and the DSP reads; its work memory is the ring buffer in sound RAM (RBP, RBL), reached
// through the platform's accessors like the slots' reads.
struct DspIo {
    s32 mixs[16];       // this sample's mix stack (MIXS), 20 bits signed
    s16 exts[2];        // the external inputs (EXTS: CD audio on the Saturn)
    s16 efreg[16];      // out: the effect outputs (EFREG), mixed back with slots 0-15's EFSDL/EFPAN
};
class ScspDsp {
public:
    virtual ~ScspDsp() {}
    virtual void reset() = 0;
    // one sample: dsp_regs is the chip's register file from 0x700 (COEF, MADRS, MPRO, TEMP, MEMS as the CPU wrote
    // them), ring_base/ring_words the work buffer in sound RAM (Saturn address and length in words)
    virtual void step(DspIo &io, u16 *dsp_regs, u32 ring_base, u32 ring_words) = 0;
};
// stage 1: no effect (EFREG stays as the CPU last wrote it)
class NullDsp : public ScspDsp {
public:
    void reset() override {}
    void step(DspIo &, u16 *, u32, u32) override {}
};

struct Config {
    u32 sound_ram = 0x25A00000;     // the Saturn address of sound RAM (the platform's accessors take it)
    double field_rate = 59.8261;    // V-blanks per second (NTSC), for run_frame
    // The output stage as the reference emulator has it (measured: 27/32 with rounding, after the master volume).
    // out_gain_num/den 1/1 give the chip's own sum; out_bias adds a constant to the mix (0: none).
    s32 out_gain_num = 27, out_gain_den = 32, out_bias = 0;
};

class Scsp {
public:
    explicit Scsp(const Config &c = Config());
    void reset();                                  // power-on: registers 0, slots off, timers stopped
    void set_dsp(ScspDsp *d) { dsp_ = d ? d : &null_dsp_; }

    // the registers, at offsets 0x000-0xFFF from the chip's base (the sound CPU's 0x100000, the SH-2's 0x25B00000);
    // values in the CPU's order. A long access is two word accesses, high first.
    u16 read16(u32 off);
    u8 read8(u32 off);
    u32 read32(u32 off) { return (u32)read16(off) << 16 | read16(off + 2); }
    void write16(u32 off, u16 v) { write(off & 0xFFE, v, 0xFFFF); }
    void write8(u32 off, u8 v) { write(off & 0xFFE, (off & 1) ? v : (u16)(v << 8), (off & 1) ? 0x00FF : 0xFF00); }
    void write32(u32 off, u32 v) { write16(off, (u16)(v >> 16)); write16(off + 2, (u16)v); }

    // time: one sample (left, right as 16-bit), or many (stereo interleaved). stop_on_irq: render() returns early,
    // after the sample at which the sound CPU's interrupt level went up from 0 (the caller runs the driver's
    // interrupt, then calls again); the return value is the samples produced.
    void step(s16 &l, s16 &r);
    u32 render(s16 *out, u32 frames, bool stop_on_irq = false);
    u32 frame_samples();                           // the samples of the next V-blank interval (735 or 736)

    // interrupts
    int sound_irq_level() const;                   // the 68000's interrupt level (0: none), from SCIPD, SCIEB, SCILV
    bool main_irq() const { return (mcipd_ & mcieb_) != 0; }   // the request to the SCU (its sound interrupt)

    // a slot's state, for tools: the envelope phase (0 attack, 1 decay 1, 2 decay 2, 3 release), its attenuation
    // (0x000-0x3FF), whether it is playing, its key-on count
    struct SlotView { int phase; int level; bool active; u32 keyons; u32 pos; };
    SlotView slot_view(int s) const;
    // a hook told of every key-on and key-off as it happens (tools: per-note measures)
    void (*on_key)(void *ctx, int slot, bool on, u64 sample) = nullptr;
    void *on_key_ctx = nullptr;
    u64 samples() const { return sample_; }
    void set_samples(u64 n) { sample_ = n; }        // the sample counter (the envelope's slow steps follow it)
    s16 slot_out(int s) const { return slot_[s & 31].out; }   // a slot's output in the last sample (tools)
    u16 *regs() { return reg_; }                   // the register file as words (0x800 of them), for tools and the DSP

private:
    struct Slot {
        // the running state (the registers are in reg_)
        bool active;        // reading samples (from key-on until the loop ends without a loop or the release ends)
        bool keyed;         // the last key event was a key-on
        bool fresh;         // keyed on or off in this sample (the envelope does not step)
        int phase;          // envelope: 0 attack, 1 decay 1, 2 decay 2, 3 release
        s32 eg;             // attenuation 0 (loudest) .. 0x3FF (silent)
        u32 pos;            // sample offset from SA (integer part)
        u32 frac;           // its fraction (FRAC_BITS)
        int dir;            // +1 forward, -1 backward (reverse and alternating loops)
        bool looped;        // the read point has passed LSA once (LPSLNK) / reached LEA once (reverse loop)
        u32 lfo_count;      // samples to the LFO's next step
        u8 lfo_pos;         // the LFO's step (0-255)
        u32 keyons;
        s16 out;            // this sample's output (the sound stack's value)
    };

    void write(u32 off, u16 v, u16 mask);
    void key_execute();
    void key_on(int s);
    void key_off(int s);
    void slot_sample(int s, s32 &l, s32 &r);
    s32 fetch(int s, u32 pos);
    void eg_tick(int s);
    int eg_rate(int s, int r) const;
    void lfo_tick(int s);
    void timers_tick();
    void stack_pend(u64 when, int idx, s16 v);
    void stack_commit(u64 now);
    void dma_run();
    u16 reg(int s, int w) const { return reg_[s * 16 + w]; }

    Config cfg_;
    ScspDsp *dsp_;
    NullDsp null_dsp_;
    u16 reg_[0x800];          // the register file, word per 2 bytes of address (slots, common, stack, DSP)
    Slot slot_[32];
    s16 stack_[64];           // the sound stack (SOUS): two generations of the slots' outputs
    u32 stack_base_;          // 0 or 32: where this sample's generation goes
    struct Pending { u64 when; u8 idx; s16 v; };
    Pending pend_[8];         // outputs on their way into the stack (at most STACK_LAG at a time)
    u32 pend_n_, pend_done_;
    s32 mixs_[16];
    DspIo io_;
    // common
    u16 scieb_, scipd_, mcieb_, mcipd_;
    u8 scilv_[3];
    u8 timer_ctl_[3], timer_cnt_[3];
    u32 timer_pre_[3];
    u32 lfsr_;
    u64 sample_;
    double frame_acc_;
    int last_irq_;
};

}  // namespace scsp
