// SF3PC: a model of the Saturn's sound chip (the SCSP), stages 1 to 3 (docs/ARCHITECTURE.md "Audio").
//
// What it models: the 32 slots (16- and 8-bit PCM from sound RAM, loop off / normal / reverse / alternating, pitch
// from OCT and FNS with linear interpolation, the envelope generator with its four phases, key rate scaling, EGHOLD
// and LPSLNK, the per-slot LFO on amplitude and pitch, FM through the sound stack (feedback included), TL, SDIR, the
// direct send's level and pan, the effect send into the DSP's input mixer), the noise generator (SSCTL 1 and the
// LFOs' noise waveform, stage 3), the effect DSP (stage 2, EffectDsp below and scsp_dsp.cpp:
// the 128-step program, TEMP, MEMS, the ring buffer in sound RAM, EFREG back through slots 0-15's EFSDL/EFPAN, EXTS
// through slots 16-17's), the timers A, B and C, both CPUs' interrupt registers and the sound CPU's interrupt level,
// the chip's DMA, the slot monitor, the MIDI ports as a chip with nothing connected, and the final mix (master volume).
//
// Sources: Sega's SCSP user's manual (ST-077) for the register layout and behaviour, read as a lead only; every
// constant the manual leaves open (envelope timing, the level and pan arithmetic, interpolation, LFO steps, the output
// stage, the noise generator, FM's read points) was measured against the reference emulator with our own test
// program and waveforms (tools/scsp, reports in Work/sf3pc/scsp_report.md, scsp2_report.md, scsp3_report.md). Names
// are ours.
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

// The effect DSP (stage 2, scsp_dsp.cpp says what is modelled and how it was measured). Its program and constants
// are the chip's registers 0x700-0xBFF (COEF, MADRS, MPRO), which the chip stores and the DSP reads each step; its
// own storage (TEMP, MEMS, MIXS, EFREG, 0xC00-0xEDF) is here and the chip's register interface reaches it through
// read()/write(); its work memory is the ring buffer in sound RAM (RBP, RBL), through the platform's accessors.
// One run() is one sample: the 128 steps of the program.
class EffectDsp {
public:
    void reset();
    // one sample. regs: the chip's register file as words (0x700 is regs[0x380]); ram: sound RAM's Saturn address;
    // rbp: the ring's start in words (RBP << 12); rbl: its length in words (8K << RBL); mem_mask: sound RAM's size - 1
    void run(const u16 *regs, u32 ram, u32 rbp, u32 rbl, u32 mem_mask);
    // the CPU's view of TEMP, MEMS, MIXS and EFREG (offsets 0xC00-0xEDF from the chip's base)
    u16 read(u32 off) const;
    void write(u32 off, u16 v, u16 mask);

    // the state (public for tools)
    s32 temp[128];          // TEMP, 24 bits signed, addressed through MDEC_CT
    s32 mems[32];           // MEMS, 24 bits signed
    s32 mixs[16];           // MIXS: the input mixer's sums the program reads (20 bits signed)
    s32 mixs_acc[16];       // the input mixer's sums being made for the next sample
    s16 exts[2];            // EXTS: the external inputs (CD audio), 16 bits
    s16 efreg[16];          // EFREG: the effect outputs, mixed back through slots 0-15's EFSDL/EFPAN
    u32 mdec;               // MDEC_CT: counts down one a sample, through the ring's length
    s32 acc;                // the accumulator (SFT_REG), 26 bits signed
    s32 frc;                // FRC_REG, 13 bits
    s32 yreg;               // Y_REG, 24 bits signed
    s32 adrs;               // ADRS_REG, 12 bits signed
    s32 inputs;             // INPUTS of the last step
    // the memory pipeline: a read's data reaches MEMS by IWT a step later than it is asked for; a write lands a step
    // later (measured: scsp_dsp.cpp)
    bool rd_pend, wr_pend;
    u32 rw_addr;            // the last step's memory address in words (ring start included)
    u16 wr_val;             // the pending write's 16-bit word
    s32 rd_next;            // a read's value on its way (24 bits)
    bool rd_ready;          // rd_next holds one
    s32 rd_val;             // the value IWT stores (24 bits)
    bool rd_nofl;           // the pending read's NOFL
    bool dfr_pend;          // a write from a step that also read, waiting (scsp_dsp.cpp)
    u32 dfr_age;
    u16 dfr_val;
};

struct Config {
    u32 sound_ram = 0x25A00000;     // the Saturn address of sound RAM (the platform's accessors take it)
    double field_rate = 59.8261;    // V-blanks per second (NTSC), for run_frame
    // The output stage as the reference emulator has it (measured: 27/32 with rounding, after the master volume).
    // out_gain_num/den 1/1 give the chip's own sum; out_bias adds a constant to the mix (0: none).
    s32 out_gain_num = 27, out_gain_den = 32, out_bias = 0;
    bool effects = true;            // run the effect DSP (false: EFREG stays as the CPU last wrote it)
};

class Scsp {
public:
    explicit Scsp(const Config &c = Config());
    void reset();                                  // power-on: registers 0, slots off, timers stopped
    EffectDsp &dsp() { return dsp_; }              // the effect DSP's state (tools)
    // the external inputs (EXTS: CD audio on the Saturn), as the platform's CD side delivers them for the next sample;
    // they reach the mix through slots 16 and 17's EFSDL/EFPAN and the DSP through IRA 48-49 (not measured: the
    // reference's CD input could not be driven in the tests)
    void set_exts(s16 l, s16 r) { dsp_.exts[0] = l; dsp_.exts[1] = r; }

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
    struct SlotView { int phase; int level; bool active; u32 keyons; u32 pos; u32 frac14; u8 lfo_pos; };
    SlotView slot_view(int s) const;
    // a slot's running state put in place (tools: a case starting from the reference's state): playing or not, the
    // envelope's phase and attenuation, the read point (whole samples from SA and a 14-bit fraction), backwards,
    // past the loop start, the LFO's step and countdown
    struct SlotState { bool active; int phase; int eg; u32 pos; u32 frac14; bool backward; bool looped; u8 lfo_pos;
                       u32 lfo_count; };
    void set_slot_state(int s, const SlotState &st);
    // a hook told of every key-on and key-off as it happens (tools: per-note measures)
    void (*on_key)(void *ctx, int slot, bool on, u64 sample) = nullptr;
    void *on_key_ctx = nullptr;
    u64 samples() const { return sample_; }
    void set_samples(u64 n) { sample_ = n; }        // the sample counter (the envelope's slow steps follow it)
    s16 slot_out(int s) const { return slot_[s & 31].out; }   // a slot's output in the last sample (tools)
    u16 *regs() { return reg_; }                   // the register file as words (0x800 of them), for tools and the DSP
    // the PC mixer (runtime/audio/sound.cpp): a gain on one slot's output where it enters the direct send and the
    // DSP's input mixer, 4096 = unity (the chip's own arithmetic, bit for bit); the slot's output in the sound stack
    // (FM) is not touched
    void set_slot_gain(int s, u16 q12) { gain_[s & 31] = q12; }
    // the noise generator's 17-bit state at the next sample's start (tools: a case starting from the reference's)
    void set_noise(u32 x) { lfsr_ = (x & 0x1FFFF) ? (x & 0x1FFFF) : 1; }
    u32 noise() const { return lfsr_; }

private:
    struct Slot {
        // the running state (the registers are in reg_)
        bool active;        // reading samples (from key-on until the loop ends without a loop or the release ends)
        bool keyed;         // the last key event was a key-on
        bool fresh;         // keyed on in this sample (the envelope does not step)
        bool releasing;     // keyed off in this sample (the release starts after this sample's step)
        int phase;          // envelope: 0 attack, 1 decay 1, 2 decay 2, 3 release
        s32 eg;             // attenuation 0 (loudest) .. 0x3FF (silent)
        u32 pos;            // sample offset from SA (integer part)
        u32 frac;           // its fraction (FRAC_BITS)
        int dir;            // +1 forward, -1 backward (reverse and alternating loops)
        bool looped;        // the read point has passed LSA once (LPSLNK) / reached LEA once (reverse loop)
        bool ended;         // a sample without a loop ran out: the slot reads nothing, its envelope goes on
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
    void stopped_sample(int s, s32 &l, s32 &r);
    s32 empty_word(int s) const;
    // SSCTL 1's sample: the noise generator's low 8 bits as the top of a 16-bit word, as the generator stands at the
    // slot's own time (measured)
    s32 noise_word() const { return (s16)(u16)((lfsr_ & 0xFF) << 8); }
    void sends(int s, s32 out, s32 &l, s32 &r);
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
    EffectDsp dsp_;
    u16 reg_[0x800];          // the register file, word per 2 bytes of address (slots, common, stack, DSP)
    Slot slot_[32];
    s16 stack_[64];           // the sound stack (SOUS): two generations of the slots' outputs
    u32 stack_base_;          // 0 or 32: where this sample's generation goes
    struct Pending { u64 when; u8 idx; s16 v; };
    Pending pend_[8];         // outputs on their way into the stack (at most STACK_LAG at a time)
    u32 pend_n_, pend_done_;
    // common
    u16 scieb_, scipd_, mcieb_, mcipd_;
    u8 scilv_[3];
    u8 timer_ctl_[3], timer_cnt_[3];
    u32 timer_pre_[3];
    u32 lfsr_;                // the noise generator (17 bits), stepped once a slot time
    u64 sample_;
    double frame_acc_;
    int last_irq_;
    u16 gain_[32];            // the PC mixer's per-slot gains (set_slot_gain)
};

}  // namespace scsp
