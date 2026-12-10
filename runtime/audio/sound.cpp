// SF3PC: the platform's sound (P3, docs/ARCHITECTURE.md "Audio"): the SCSP model (runtime/audio/scsp) with the 68000
// driver's own C running natively on it (runtime/audio/drv), the PC mixer, and the outputs (audio_out: SDL3, WAV).
//
// Everything runs on the game thread on the scheduler's counted time, so runs repeat exactly: every display line
// (sched.cpp sound_line) the line's samples are rendered (44,100 a second of the master's counted clock), the
// driver's timer B interrupt taken at the sample the chip raises it (Scsp::render stops there), then one pass of the
// driver's main loop (on the Saturn the 68000 runs a pass every 50-80 us: about one a line), which takes the game's
// commands and polls timer A. At every V-blank-in (audio_frame) the frame's samples go through the mixer to the
// outputs. The SH-2 reaches the chip's registers through io.cpp (sound_reg_read/write) and sound RAM directly, as
// the hardware lets it; SMPC's SNDON/SNDOFF start and stop the sound CPU (sound_power).
//
// What the sound CPU runs at SNDON: the driver the C is (2.2.0: S2, S3, the PD) runs as the native build; the "nop;
// bra self" program 1ST's sound reset leaves there idles; anything else gets the silent stand-in for the host
// interface (sound_standin.cpp), so the game doesn't wait for a driver that isn't there.
//
// The PC mixer (the options menu's Master, Music, Effects, Voice and Films volumes, 0-100 %, perceptual: the gain is
// (percent / 100) squared, so 50 % is about -12 dB; the owner's choice, DECISIONS.md round 2): music, effects, voices
// and the films' sound are told apart by who owns each of the chip's 32 slots, which the driver keeps in its slot
// records (work area 0x8000 + 0x40 a slot): +0x34 bit 7 marks a slot of a PCM stream (command 0x85), else the word +6
// names the song player that keyed it (0x200 a player): the game plays music and jingles on players 0 and 1 and
// effects on 2-7 (1ST's sound pump, SF3Sync docs/MUSIC_AUDIT.md). A PCM stream's slot is a film's when its sample
// start (the chip's SA) is one of the movie library's rings (X009's and X049's mvp_open give it 0x25A70000 with 0x8000
// bytes a channel: measured, the left channel's slot starts at 0x70000, the right's at 0x78000), else a voice's
// (X039's ring is 0x7C000-0x7DFFF; films and voices never play together). Each slot's
// gain is applied where its output enters the direct send and the effect DSP (Scsp::set_slot_gain), so the DSP's echo
// follows its sources; at 100 % the chip's arithmetic is untouched. Master is a gain on the final mix.
//
// Fast forward (the window's Tab, held; [audio] fast_forward = music, the default): the game, and with it the driver
// it talks to, runs faster than real time, so its music would come in pieces at the game's speed. That driver stays
// as it is (the game waits on it, and the movie library paces its pictures by it): it takes every command at the same
// emulated sample as without fast forward. What the device hears comes from a copy instead (Copy below): at the first
// fast V-blank the whole sound state (sound RAM, the driver's data and stack, its registers, the chip model) is
// cloned into a second, output-only instance, which is stepped by the device's clock (what its queue needs, in the
// same lines of 2-3 samples and a pass) and gets only the game's music commands (song players 0 and 1, and the
// global ones: area, mixer, effect bank, volume), each as the game's driver takes it, with what the SH-2 has written
// to sound RAM since (the banks, the area map). Its slots other than players 0-1's are silent, and so is the game's
// driver's output, so the effects, voices and films are not heard. At the release the copy goes on in step with the
// game's lines, its music added to the game's driver's effects (which fade in; the game's driver's music slots stay at
// gain 0), until the next song start on player 0: both start it on the same line, and the music crosses over to the
// game's driver in 100 ms, the copy then dropped. With fast forward never held there is no copy and nothing here
// changes. fast_forward = drop: as before (frames past three times the latency dropped).
#include "sat.h"
#include "scsp.h"
#include "drv_native.h"
#include "audio_out.h"
#include "frontend.h"
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <string>
#include <vector>
#include <atomic>
#include <chrono>
#include <thread>

void standin_power(bool on);                              // sound_standin.cpp: the fallback for an unknown driver
void standin_line(u32 cycles);
void standin_report(void);

namespace {
const u32 RAM = 0x25A00000;
const u64 MASTER_HZ = 26846588;                           // the master's clock as the scheduler counts it
enum { MASTER, MUSIC, EFFECTS, VOICE, FILMS, VOLS };
const char *const VOL_NAMES[VOLS] = {"master", "music", "sfx", "voice", "films"};
const u32 FILM_RING = 0x70000, FILM_RING_END = 0x7C000;  // the movie library's PCM rings in sound RAM (X009, X049)

scsp::Scsp *g_scsp;

u64 g_timer_a, g_timer_b;                                 // the driver's timer reloads: timer A's work, timer B's ticks

// the chip-write log (--sound-chiplog DIR@FROM-TO, samples; a test of the SCSP model, tools/scsp/chiplog_case.py): at
// sample FROM sound RAM and the chip's registers are written to DIR (ram.bin, regs.bin), then every register write of
// the driver and the SH-2 until sample TO, with the sample it came before (writes.txt: sample, offset, size, value)
const char *g_clog_dir;
u64 g_clog_from, g_clog_to;
FILE *g_clog;
u64 g_clog_n;

void clog_write(u32 o, u32 v, int size)
{
    if (g_clog && g_scsp->samples() < g_clog_to) {
        fprintf(g_clog, "%llu %X %d %X\n", (unsigned long long)g_scsp->samples(), o & 0xFFF, size, v);
        g_clog_n++;
    }
}

void clog_start()
{
    std::string d = g_clog_dir;
    FILE *f = fopen((d + "/ram.bin").c_str(), "wb");
    if (!f) fatal("cannot write %s/ram.bin", g_clog_dir);
    fwrite(sat_ptr(RAM), 1, 0x80000, f);
    fclose(f);
    // the registers as the chip holds them (big-endian words): the slots' as written, MVOL and the ring's place, the
    // effect DSP's program and constants
    u8 r[0x1000] = {};
    const u16 *rf = g_scsp->regs();
    for (u32 a = 0; a < 0x1000; a += 2) {
        bool keep = a < 0x400 || a == 0x400 || a == 0x402 || (a >= 0x700 && a < 0xC00);
        u16 v = keep ? rf[a >> 1] : 0;
        r[a] = (u8)(v >> 8); r[a + 1] = (u8)v;
    }
    f = fopen((d + "/regs.bin").c_str(), "wb");
    if (!f) fatal("cannot write %s/regs.bin", g_clog_dir);
    fwrite(r, 1, sizeof r, f);
    fclose(f);
    g_clog = fopen((d + "/writes.txt").c_str(), "w");
    if (!g_clog) fatal("cannot write %s/writes.txt", g_clog_dir);
    fprintf(g_clog, "# from %llu\n", (unsigned long long)g_scsp->samples());
}

struct ModelChip : drv::Chip {
    u8 rd8(u32 o) override { return g_scsp->read8(o); }
    u16 rd16(u32 o) override { return g_scsp->read16(o); }
    void wr8(u32 o, u8 v) override { clog_write(o, v, 1); g_scsp->write8(o, v); }
    void wr16(u32 o, u16 v) override
    {
        if (o == 0x418) g_timer_a++;
        if (o == 0x41A) g_timer_b++;
        clog_write(o, v, 2);
        g_scsp->write16(o, v);
    }
};
ModelChip g_chip;

enum class Cpu { off, idle, driver, standin };
Cpu g_cpu = Cpu::off;
u64 g_acc;                                                // master cycles x 44100 not yet a sample
std::vector<s16> g_buf;                                   // this frame's samples (stereo)
bool g_main_irq;

// options
bool g_audio, g_pace = true, g_wallclock;
u32 g_latency_ms = 80, g_device_frames = 512;
const char *g_wav_path;
double g_wav_seconds;
const char *g_record_dir;
int g_vol[VOLS] = {100, 100, 100, 100, 100};
bool g_gains_on;

// what happened
u64 g_samples;
u32 g_peak, g_resets;
u64 g_dropped;                                            // samples not sent: the queue was full (fast forward)
u32 g_primes;                                             // times the queue was filled up with silence
bool g_reported;

// the recording of the host's side (--sound-record): the sound RAM at the driver's reset, then the commands as the
// driver takes them and the SH-2's other writes to sound RAM, with the sample they came at
FILE *g_rec;
u8 g_blocks[8][16];
u32 g_run_at = ~0u, g_run_sample;
std::vector<u8> g_run;
u64 g_rec_cmds, g_rec_writes;

void run_flush()
{
    if (!g_rec || g_run.empty()) return;
    fprintf(g_rec, "%u w %X ", g_run_sample, g_run_at);
    for (u8 b : g_run) fprintf(g_rec, "%02X", b);
    fprintf(g_rec, "\n");
    g_rec_writes++;
    g_run.clear();
    g_run_at = ~0u;
}

void record_start()
{
    std::string d = g_record_dir;
    FILE *f = fopen((d + "/ram_start.bin").c_str(), "wb");
    if (!f) fatal("cannot write %s/ram_start.bin", g_record_dir);
    fwrite(sat_ptr(RAM), 1, 0x80000, f);
    fclose(f);
    if (g_rec) fclose(g_rec);
    g_rec = fopen((d + "/host.log").c_str(), "w");
    if (!g_rec) fatal("cannot write %s/host.log", g_record_dir);
    memcpy(g_blocks, sat_ptr(RAM + 0x700), sizeof g_blocks);
    // the SH-2's accesses to sound RAM through the register path from now on (io.cpp hands its writes here); the chip
    // and the driver keep their direct view (sat_ptr and drv_memmap ignore the mark)
    pc_memmap[0x05A] |= 1;
    pc_memmap[0x25A] |= 1;
}

// before a pass: the command blocks with a command the driver hasn't seen yet
void record_commands()
{
    u8 *b = sat_ptr(RAM + 0x700);
    for (int k = 0; k < 8; k++, b += 16) {
        if (!b[0] || !memcmp(b, g_blocks[k], 16)) continue;
        run_flush();
        fprintf(g_rec, "%u cmd %X ", (u32)g_scsp->samples(), b[0]);
        for (int i = 2; i < 16; i++) fprintf(g_rec, "%02X", b[i]);
        fprintf(g_rec, "\n");
        g_rec_cmds++;
    }
}

void record_after_pass() { memcpy(g_blocks, sat_ptr(RAM + 0x700), sizeof g_blocks); }

// a slider's gain, Q12: (percent / 100) squared (perceptual: 50 % about -12 dB, 100 % the game's own level)
u16 gain_q12(int v) { return (u16)(v <= 0 ? 0 : v >= 100 ? 4096 : v * v * 4096 / 10000); }

// the game's driver's music slots' share (Q12) while the fast-forward copy has the music (0; the crossover back: up to
// 4096); 4096 without a copy
u16 g_game_music = 4096;

// each slot's gain by its owner (the file's head says how they are told apart)
void groups_apply()
{
    bool want = g_vol[MUSIC] != 100 || g_vol[EFFECTS] != 100 || g_vol[VOICE] != 100 || g_vol[FILMS] != 100 ||
                g_game_music != 4096;
    if (!want && !g_gains_on) return;
    g_gains_on = want;
    for (int s = 0; s < 32; s++) {
        int grp = MUSIC;
        if (g_cpu == Cpu::driver) {
            u32 rec = RAM + 0x8000 + 0x40 * s;
            if (rd8(rec + 0x34) & 0x80) {
                u32 sa = (u32)(g_scsp->read16(s * 0x20) & 0xF) << 16 | g_scsp->read16(s * 0x20 + 2);
                grp = sa >= FILM_RING && sa < FILM_RING_END ? FILMS : VOICE;
            } else grp = (rd16(rec + 6) >> 9) <= 1 ? MUSIC : EFFECTS;
        }
        u32 q = gain_q12(g_vol[grp]);
        if (grp == MUSIC) q = q * g_game_music >> 12;
        g_scsp->set_slot_gain(s, want ? (u16)q : 4096);
    }
}

// the 68000's interrupt, level-sensitive as on the CPU: taken whenever the chip's level is above the mask
void irq_take()
{
    int lv = g_scsp->sound_irq_level();
    if (lv > drv::sr_mask()) drv::interrupt(lv);
}

bool idle_program()
{
    u8 *r = sat_ptr(RAM);
    u32 pc = ((u32)r[4] << 24 | r[5] << 16 | r[6] << 8 | r[7]) & 0xFFFFFF;
    return pc < 0x7FFFE && r[pc] == 0x4E && r[pc + 1] == 0x71 && r[pc + 2] == 0x60 && r[pc + 3] == 0xFC;
}

// ---- fast forward: the music copy (the file's head) ----
enum class Ff { drop, music };
Ff g_ff = Ff::music;                    // [audio] fast_forward, --fast-forward
std::atomic<bool> g_fast{false};        // the window's key (sound_set_fast, from the window's thread)
u32 g_line_cycles = 1707;               // the scheduler's line (sound_line's cycles)
// TEST (--ff-test FROM-TO[xK], synthetic): fast forward held for frames FROM to TO with the game at K times real
// time, and the device simulated: its queue (samples) fed by the frames and drained at real time, a frame's samples
// at 1x, a K-th of them while fast. --wav-device FILE: what the device is given, as it plays it (its gaps as silence)
u32 g_fft_from, g_fft_to, g_fft_k;
double g_sim_q, g_sim_drained;
u64 g_sim_under, g_sim_short;
audio_out::Wav g_dev_wav;
const char *g_dev_wav_path;
enum class Resync { song, release };
Resync g_resync = Resync::song;         // TEST (--ff-resync): the music back to the game's driver at the next song start
                                        // on player 0 (the default) or at the release (it jumps ahead)
const u32 FADE = 441;                   // 10 ms: the effects out at the start, in after the release
const u32 XF_LINES = 1573, TAIL_LINES = 7867;   // the crossover (100 ms of lines), then the copy's echo (0.5 s)

struct Copy {
    bool on;
    enum Mode { FF, LOCK } mode;        // FF: stepped by the device's need; LOCK: in step with the game's lines
    scsp::Scsp *chip;
    u8 *ram;                            // its sound RAM (1 MB, as the platform's buffer)
    drv::State st;
    u64 acc;                            // its own lines while stepped by the device: master cycles x 44100 left over
    u32 line_left;                      // samples to its line's end (then a pass)
    u8 cmd[128], opt[2];                // the command blocks as the game's driver's pass found them
    std::vector<s16> buf;               // LOCK: its samples of this frame
    std::vector<s16> fade;              // FF's start: the game's driver's first fast frame, faded out over FADE
    u32 fade_pos;
    bool fade_wait;
    u32 fx_in;                          // after a release: the game's driver's samples faded in so far (to FADE)
    bool xf_on;                         // the crossover back to the game's driver
    u32 xf, tail;                       // its lines done, the echo's lines after it
    u16 music_q12;                      // the copy's music slots' share (Q12)
    u16 out_q12;                        // its output's (the echo's fade at the end)
    // what happened
    u64 made, forwarded, synced, stopped, samples, ff_frames, lock_frames, handbacks;
} g_copy;
std::vector<s16> g_out;                 // what the device gets this frame (the copy's samples or the mix)

struct CopyChip : drv::Chip {
    u8 rd8(u32 o) override { return g_copy.chip->read8(o); }
    u16 rd16(u32 o) override { return g_copy.chip->read16(o); }
    void wr8(u32 o, u8 v) override { g_copy.chip->write8(o, v); }
    void wr16(u32 o, u16 v) override { g_copy.chip->write16(o, v); }
};
CopyChip g_copy_chip;

// the copy's state active for its driver and its chip (its sound RAM where the chip model reads sound RAM), the game's
// again at the end. Nothing of the game runs meanwhile (the game's thread)
struct CopyActive {
    drv::State game;
    uintptr_t map;
    CopyActive()
    {
        drv::state_get(game);
        drv::state_set(g_copy.st);
        map = pc_memmap[RAM >> 20];
        pc_memmap[RAM >> 20] = (uintptr_t)g_copy.ram - RAM;
    }
    ~CopyActive()
    {
        drv::state_get(g_copy.st);
        drv::state_set(game);
        pc_memmap[RAM >> 20] = map;
    }
};

s16 sat16(s32 v) { return (s16)(v > 32767 ? 32767 : v < -32768 ? -32768 : v); }

// (the copy active) its slots' gains: players 0 and 1's at the music's volume, every other one silent
void copy_gains()
{
    u16 m = (u16)(gain_q12(g_vol[MUSIC]) * g_copy.music_q12 >> 12);
    for (int s = 0; s < 32; s++) {
        u32 rec = RAM + 0x8000 + 0x40 * s;
        bool music = !(rd8(rec + 0x34) & 0x80) && (rd16(rec + 6) >> 9) <= 1;
        g_copy.chip->set_slot_gain(s, music ? m : 0);
    }
}

void copy_irq_take()
{
    int lv = g_copy.chip->sound_irq_level();
    if (lv > drv::sr_mask()) drv::interrupt(lv);
}

// (the copy active) n samples with its interrupts at their samples, as sound_line renders
void copy_samples(s16 *out, u32 n)
{
    while (n) {
        copy_irq_take();
        u32 k = g_copy.chip->render(out, n, true);
        out += 2 * k;
        n -= k;
    }
}

void copy_pass()
{
    copy_irq_take();
    drv::pass();
    copy_irq_take();
}

void copy_drop()
{
    g_copy.on = false;
    g_game_music = 4096;
    g_copy.buf.clear();
    g_copy.fade.clear();
}

// the clone, at a V-blank (the game's driver between two lines)
void copy_make()
{
    if (!g_copy.chip) {
        g_copy.chip = new scsp::Scsp();
        g_copy.ram = (u8 *)calloc(1, 0x100000);
        g_copy.st.data = (u8 *)calloc(1, drv::DATA_SIZE);
        g_copy.st.stack = (u8 *)calloc(1, drv::STACK_SIZE);
        if (!g_copy.ram || !g_copy.st.data || !g_copy.st.stack) fatal("no memory for the fast-forward sound");
    }
    drv::State a;
    drv::state_get(a);
    memcpy(g_copy.ram, a.ram, 0x100000);
    memcpy(g_copy.st.data, a.data, drv::DATA_SIZE);
    memcpy(g_copy.st.stack, a.stack, drv::STACK_SIZE);
    g_copy.st.ram = g_copy.ram;
    g_copy.st.chip = &g_copy_chip;
    g_copy.st.sr = a.sr;
    g_copy.st.ssp = a.ssp;
    g_copy.st.stats = drv::Stats{};
    *g_copy.chip = *g_scsp;
    g_copy.chip->on_key = nullptr;      // (a tool's hook: the game's chip only)
    // a command the game's driver hasn't taken yet reaches the copy when that driver takes it (copy_after_pass)
    for (int k = 0; k < 8; k++) g_copy.ram[0x700 + 16 * k] = g_copy.ram[0x701 + 16 * k] = 0;
    g_copy.on = true;
    g_copy.mode = Copy::FF;
    g_copy.acc = g_acc;                 // its lines as the game's would come
    g_copy.line_left = 0;
    g_copy.buf.clear();
    g_copy.fade_wait = true;            // the first fast frame's own sound (its effects) fades out over the copy's
    g_copy.fade_pos = 0;
    g_copy.xf_on = false;
    g_copy.music_q12 = 4096;
    g_copy.out_q12 = 4096;
    g_game_music = 0;                   // the copy has the music
    g_copy.made++;
}

// the commands the copy takes: song players 0 and 1's (the music and the jingles) and the global ones; not the
// effects' players 2-7, the PCM streams (voices, films: 85, 86, 8A-8C), the hardware test (89) or the level reports
// (0A, 0B, 13)
bool copy_wants(const u8 *b)
{
    u8 p = b[2];
    switch (b[0]) {
    case 0x01: case 0x02: case 0x03: case 0x04: case 0x05: return p <= 1;
    case 0x07: case 0x0E: case 0x14: case 0x15: return (p & 7) <= 1;
    case 0x0A: case 0x0B: case 0x13: case 0x85: case 0x86: case 0x89: case 0x8A: case 0x8B: case 0x8C: return false;
    default: return true;
    }
}

// the copy's sound RAM brought up to what the SH-2 has written since (before a command it takes): the output mode
// (0x483), the area map (0x500-0x5FF) and the areas from 0xA000 (the area lists, the banks, the songs), both chips'
// DSP rings left out. A copy slot still sounding from a changed block is stopped (a stopped song's release reading a
// tone bank the game has since replaced)
void copy_sync()
{
    u8 *a = sat_ptr(RAM), *c = g_copy.ram;
    c[0x483] = a[0x483];
    memcpy(c + 0x500, a + 0x500, 0x100);
    u32 ring[2][2];
    const u16 w[2] = {g_scsp->regs()[0x201], g_copy.chip->regs()[0x201]};
    for (int i = 0; i < 2; i++) {
        ring[i][0] = (u32)(w[i] & 0x7F) << 13;
        ring[i][1] = ring[i][0] + (0x4000u << ((w[i] >> 7) & 3));
    }
    static u8 changed[0x80000 >> 8];
    bool any = false;
    for (u32 b = 0xA000; b < 0x80000; b += 0x100) {
        changed[b >> 8] = 0;
        if ((b >= ring[0][0] && b < ring[0][1]) || (b >= ring[1][0] && b < ring[1][1])) continue;
        if (memcmp(a + b, c + b, 0x100)) {
            memcpy(c + b, a + b, 0x100);
            changed[b >> 8] = 1;
            any = true;
            g_copy.synced++;
        }
    }
    if (!any) return;
    const u16 *r = g_copy.chip->regs();
    for (int s = 0; s < 32; s++) {
        scsp::Scsp::SlotView v = g_copy.chip->slot_view(s);
        if (!v.active) continue;
        u16 ctl = r[16 * s];
        u32 sa = (u32)(ctl & 15) << 16 | r[16 * s + 1], bytes = ((u32)r[16 * s + 3] + 1) * (ctl & 0x10 ? 1 : 2);
        bool hit = false;
        for (u32 x = sa & ~0xFFu; x < sa + bytes && !hit; x += 0x100) hit = changed[(x & 0x7FFFF) >> 8] != 0;
        if (hit) {
            g_copy.chip->set_slot_state(s, scsp::Scsp::SlotState{false, 3, 0x3FF, 0, 0, false, false, v.lfo_pos, 0});
            g_copy.stopped++;
        }
    }
}

// the crossover's start (the music back to the game's driver)
void copy_handback()
{
    if (g_copy.xf_on) return;
    g_copy.xf_on = true;
    g_copy.xf = g_copy.tail = 0;
    g_copy.handbacks++;
}

// (before the game's driver's pass) the blocks as it finds them
void copy_before_pass()
{
    memcpy(g_copy.cmd, sat_ptr(RAM + 0x700), 128);
    memcpy(g_copy.opt, sat_ptr(RAM + 0x4E0), 2);
}

// (after it) what it took that the copy wants, to the copy's blocks: taken at once while the copy is stepped by the
// device, at the end of this line's samples in step
void copy_after_pass()
{
    if ((g_copy.opt[1] & 0x80) && !(g_copy.opt[0] & 0x80)) return;      // the driver took none (the host filling them)
    u8 blk[128] = {};
    bool any = false, song0 = false;
    for (int k = 0; k < 8; k++) {
        const u8 *b = g_copy.cmd + 16 * k;
        if (!b[0] || !copy_wants(b)) continue;
        memcpy(blk + 16 * k, b, 16);
        any = true;
        if (b[0] == 0x01 && b[2] == 0) song0 = true;
        g_copy.forwarded++;
    }
    if (!any) return;
    copy_sync();
    memcpy(g_copy.ram + 0x700, blk, 128);
    memcpy(g_copy.ram + 0x4E0, g_copy.opt, 2);
    if (g_copy.mode == Copy::FF) {
        CopyActive on;
        copy_pass();
    } else if (song0 && g_resync == Resync::song) copy_handback();
}

// LOCK: the copy's line, in step with the game's (its n samples, then its pass); the crossover's step
void copy_line(u32 n)
{
    if (g_copy.xf_on) {
        if (g_copy.xf < XF_LINES) {
            g_copy.xf++;
            g_game_music = (u16)(4096 * g_copy.xf / XF_LINES);
            g_copy.music_q12 = (u16)(4096 - g_game_music);
        } else if (g_copy.tail < TAIL_LINES) {
            g_copy.tail++;
            g_copy.out_q12 = (u16)(4096 - 4096ull * g_copy.tail / TAIL_LINES);
        }
    }
    size_t at = g_copy.buf.size();
    g_copy.buf.resize(at + 2 * n);
    s16 *out = g_copy.buf.data() + at;
    {
        CopyActive on;
        copy_gains();
        copy_samples(out, n);
        copy_pass();
    }
    if (g_copy.out_q12 != 4096)
        for (u32 i = 0; i < 2 * n; i++) out[i] = (s16)(out[i] * g_copy.out_q12 >> 12);
    g_copy.samples += n;
}

// FF: n samples of the copy on its own lines (a pass at each line's end, as sound_line)
void copy_render(s16 *out, u32 n)
{
    CopyActive on;
    g_copy.samples += n;
    while (n) {
        if (!g_copy.line_left) {
            g_copy.acc += (u64)g_line_cycles * 44100;
            g_copy.line_left = (u32)(g_copy.acc / MASTER_HZ);
            g_copy.acc %= MASTER_HZ;
            copy_gains();
            if (!g_copy.line_left) { copy_pass(); continue; }
        }
        u32 k = n < g_copy.line_left ? n : g_copy.line_left;
        copy_samples(out, k);
        out += 2 * k;
        n -= k;
        g_copy.line_left -= k;
        if (!g_copy.line_left) copy_pass();
    }
}

bool fast_now(u32 frame) { return g_fft_k ? frame >= g_fft_from && frame <= g_fft_to : g_fast.load(std::memory_order_relaxed); }

// the simulated device (--ff-test): what it played since the last frame (a frame's length at 1x, a K-th fast); a
// queue that ran dry is a gap, silence in --wav-device
void sim_drain(u32 frames, bool fast)
{
    double d = fast ? (double)frames / g_fft_k : (double)frames;
    g_sim_drained += d;
    if (g_sim_q >= d) { g_sim_q -= d; return; }
    u32 gap = (u32)(d - g_sim_q + 0.5);
    g_sim_q = 0;
    if (!gap) return;
    g_sim_under++;
    g_sim_short += gap;
    g_dev_wav.silence(gap);
}

void dev_put(const s16 *p, u32 n)
{
    if (g_fft_k) g_sim_q += n;
    else audio_out::put(p, n);
    g_dev_wav.put(p, n);
}

void dev_silence(u32 ms)
{
    u32 n = ms * 44100 / 1000;
    if (g_fft_k) g_sim_q += n;
    else audio_out::put_silence(ms);
    g_dev_wav.silence(n);
}

u32 dev_queued_frames() { return g_fft_k ? (u32)g_sim_q : audio_out::queued_frames(); }
u32 dev_queued_ms() { return g_fft_k ? (u32)(g_sim_q / 44.1) : audio_out::queued_ms(); }
}  // namespace

// ---- the options (main.cpp hands over any it doesn't know) ----
bool sound_option(int argc, char **argv, int *i)
{
    const char *o = argv[*i];
    bool more = *i + 1 < argc;
    if (!strcmp(o, "--audio")) g_audio = true;
    else if (!strcmp(o, "--no-audio-pace")) g_pace = false;
    else if (!strcmp(o, "--audio-wallclock")) { g_pace = false; g_wallclock = true; }   // a test of steer(): the frames
                                                                                    // paced by the PC's clock instead
    else if (!strcmp(o, "--audio-latency") && more) g_latency_ms = (u32)atoi(argv[++*i]);
    else if (!strcmp(o, "--audio-buffer") && more) g_device_frames = (u32)atoi(argv[++*i]);
    else if (!strcmp(o, "--wav") && more) g_wav_path = argv[++*i];
    else if (!strcmp(o, "--wav-seconds") && more) g_wav_seconds = atof(argv[++*i]);
    else if (!strcmp(o, "--sound-record") && more) g_record_dir = argv[++*i];
    else if (!strcmp(o, "--fast-forward") && more) {        // music | drop ([audio] fast_forward)
        const char *v = argv[++*i];
        if (!strcmp(v, "music")) g_ff = Ff::music;
        else if (!strcmp(v, "drop")) g_ff = Ff::drop;
        else fatal("--fast-forward music | drop");
    }
    else if (!strcmp(o, "--ff-test") && more) {             // TEST: FROM-TO[xK] (frames; K times real time, default 8)
        unsigned f = 0, t = 0, k = 8;
        int got = sscanf(argv[++*i], "%u-%ux%u", &f, &t, &k);
        if (got < 2 || t < f || !k) fatal("--ff-test FROM-TO[xK] (frames, K times real time)");
        g_fft_from = f;
        g_fft_to = t;
        g_fft_k = k;
    }
    else if (!strcmp(o, "--ff-resync") && more) {           // TEST: song (default) | release
        const char *v = argv[++*i];
        if (!strcmp(v, "song")) g_resync = Resync::song;
        else if (!strcmp(v, "release")) g_resync = Resync::release;
        else fatal("--ff-resync song | release");
    }
    else if (!strcmp(o, "--wav-device") && more) g_dev_wav_path = argv[++*i];   // TEST: what the device is given
    else if (!strcmp(o, "--sound-chiplog") && more) {       // DIR@FROM-TO (samples)
        static std::string d;
        d = argv[++*i];
        size_t at = d.rfind('@');
        unsigned long long f = 0, t = 0;
        if (at == std::string::npos || sscanf(d.c_str() + at + 1, "%llu-%llu", &f, &t) != 2 || t <= f)
            fatal("--sound-chiplog DIR@FROM-TO (samples)");
        d.resize(at);
        g_clog_dir = d.c_str();
        g_clog_from = f;
        g_clog_to = t;
    }
    else if (!strcmp(o, "--vol") && more) {                 // master=N,music=N,sfx=N,voice=N,films=N (percent)
        std::string s = argv[++*i];
        size_t p = 0;
        while (p < s.size()) {
            size_t e = s.find(',', p);
            std::string kv = s.substr(p, e == std::string::npos ? std::string::npos : e - p);
            size_t q = kv.find('=');
            bool ok = false;
            for (int k = 0; k < VOLS && q != std::string::npos; k++)
                if (kv.substr(0, q) == VOL_NAMES[k]) { g_vol[k] = atoi(kv.c_str() + q + 1); ok = true; }
            if (!ok) fatal("--vol: '%s' (want master=, music=, sfx=, voice=, films=)", kv.c_str());
            if (e == std::string::npos) break;
            p = e + 1;
        }
    } else return false;
    return true;
}

// the volumes as config values (the options menu's vol_master, vol_music, vol_sfx, vol_voice, vol_films: 0-100)
void sound_set_volume(int which, int percent) { if (which >= 0 && which < VOLS) g_vol[which] = percent; }

// fast forward: the window's key, held or not (its thread, each pass of its loop), and what the sound does meanwhile
// ([audio] fast_forward: music, the file's head; drop, as before)
void sound_set_fast(bool on) { g_fast.store(on, std::memory_order_relaxed); }
void sound_set_fast_forward(bool music) { g_ff = music ? Ff::music : Ff::drop; }
static void device_open(void)
{
    char why[256];
    if (g_audio && !audio_out::is_open() && !audio_out::open((int)g_device_frames, why, sizeof why)) {
        fprintf(stderr, "sf3pc: no audio device (%s); going on without\n", why);
        g_audio = false;
    }
}

// the window's settings (frontend.h; [audio] in sf3pc.ini, read on the main thread before the game's starts): the
// device on or off and its latency. The window paces the frames by its own clock, so the device's play rate follows
// the queue (steer) instead of pacing the game
void sound_set_output(bool device, int latency_ms)
{
    g_audio = g_audio || device;
    if (latency_ms >= 10 && latency_ms <= 500) g_latency_ms = (u32)latency_ms;
    g_pace = false;
    device_open();
}

void sound_init(void)
{
    if (!g_scsp) g_scsp = new scsp::Scsp();
    drv::init(sat_ptr(RAM), &g_chip);
    device_open();
    if (g_wav_path && !audio_out::wav_open(g_wav_path)) fatal("cannot write %s", g_wav_path);
    if (g_dev_wav_path && !g_dev_wav.open(g_dev_wav_path)) fatal("cannot write %s", g_dev_wav_path);
    if (g_fft_k) {
        if (g_audio) fatal("--ff-test simulates the device: not with --audio");
        g_sim_q = (double)((g_latency_ms + 8) * 441 / 10);  // the queue as a window's run keeps it
        g_dev_wav.silence((u32)g_sim_q);
    }
}

// SMPC's SNDON / SNDOFF (io.cpp): the sound CPU out of reset and back
void sound_power(bool on)
{
    if (!g_scsp) return;                                  // (a test entry that never ran sound_init)
    if (!on) {
        if (g_copy.on) copy_drop();                       // the copy's driver is no longer the game's
        if (g_cpu == Cpu::standin) standin_power(false);
        g_cpu = Cpu::off;
        return;
    }
    if (g_cpu != Cpu::off) return;
    char why[256];
    if (drv::image_ok(why, sizeof why)) {
        if (g_record_dir) record_start();
        drv::reset();
        g_resets++;
        g_cpu = Cpu::driver;
    } else if (idle_program()) {
        g_cpu = Cpu::idle;
    } else {
        printf("sf3pc: the sound CPU's program is not the driver the C is (%s): the silent stand-in takes its "
               "commands\n", why);
        standin_power(true);
        g_cpu = Cpu::standin;
    }
}

// a display line went by (sched.cpp): its samples, the driver's interrupts and a main-loop pass
void sound_line(u32 cycles)
{
    if (!g_scsp) return;
    if (g_cpu == Cpu::standin) standin_line(cycles);
    g_acc += (u64)cycles * 44100;
    u32 n = (u32)(g_acc / MASTER_HZ);
    g_acc %= MASTER_HZ;
    bool drv_on = g_cpu == Cpu::driver;
    groups_apply();
    size_t at = g_buf.size();
    g_buf.resize(at + 2 * n);
    s16 *out = g_buf.data() + at;
    const u32 line_n = n;
    g_line_cycles = cycles;
    while (n) {
        if (drv_on) irq_take();
        u32 lim = n;
        if (g_clog_dir && !g_clog) {                      // the chip-write log starts at FROM
            if (g_scsp->samples() >= g_clog_from) clog_start();
            else if (g_scsp->samples() + n > g_clog_from) lim = (u32)(g_clog_from - g_scsp->samples());
        }
        u32 k = g_scsp->render(out, lim, drv_on);
        out += 2 * k;
        n -= k;
        g_samples += k;
    }
    if (drv_on) {
        irq_take();
        if (g_rec) record_commands();
        if (g_copy.on) copy_before_pass();
        drv::pass();
        if (g_rec) record_after_pass();
        irq_take();
        if (g_copy.on) copy_after_pass();
    }
    bool mi = g_scsp->main_irq();                         // the chip's request to the SCU (its sound interrupt)
    if (mi && !g_main_irq) irq_scu(6);
    g_main_irq = mi;
    if (g_copy.on && g_copy.mode == Copy::LOCK) copy_line(line_n);
}

namespace {
// the samples (stereo, `frames`) through the master volume, to the peak and the WAV
void master_peak_wav(s16 *p, u32 frames)
{
    if (g_vol[MASTER] != 100) {
        s32 m = gain_q12(g_vol[MASTER]);
        for (size_t i = 0; i < 2 * (size_t)frames; i++) p[i] = (s16)((p[i] * m) >> 12);
    }
    for (size_t i = 0; i < 2 * (size_t)frames; i++) {
        u32 a = (u32)(p[i] < 0 ? -p[i] : p[i]);
        if (a > g_peak) g_peak = a;
    }
    if (g_wav_path) {
        u64 limit = g_wav_seconds > 0 ? (u64)(g_wav_seconds * 44100) : ~0ull;
        u64 have = audio_out::wav_frames();
        u32 k = have >= limit ? 0 : (u32)(limit - have < frames ? limit - have : frames);
        audio_out::wav_put(p, k);
    }
}

// a frame's samples (a frame's length of sound) to the device
void device_frame(s16 *p, u32 frames, bool fast)
{
    if (g_audio) {
        // the queue held near the latency: headless (--audio), the game thread, faster than real time, waits for the
        // device, whose clock paces the frames. Under a window's clock (sound_set_output) the device's play rate
        // follows the queue within +-0.5 % (steer); frames that come faster than that (fast forward with
        // fast_forward = drop, pacing off) are dropped once the queue holds 3 times the latency, so the game never
        // waits for the sound there
        if (g_pace) {
            dev_put(p, frames);
            audio_out::wait_below(g_latency_ms);
        } else if (u32 q = audio_out::queued_ms(); q <= 3 * g_latency_ms) {
            // the queue filled to the latency with silence at the start and after the game's thread stalled (a file
            // read, the machine busy): the rate alone would take seconds to build it, underrunning meanwhile
            if (q < g_latency_ms / 4) { dev_silence(g_latency_ms - q); g_primes++; }
            dev_put(p, frames);
            audio_out::steer(g_latency_ms);
        } else g_dropped += frames;
    }
    if (g_fft_k) {                      // the simulated device (--ff-test), as a window's
        sim_drain(frames, fast);
        if (u32 q = dev_queued_ms(); q <= 3 * g_latency_ms) {
            if (q < g_latency_ms / 4) { dev_silence(g_latency_ms - q); g_primes++; }
            dev_put(p, frames);
        } else g_dropped += frames;
    }
}

// a frame while the music copy lives (the file's head): what the device gets, then what the next frame is
void copy_frame(bool fast)
{
    u32 frames = (u32)(g_buf.size() / 2), n;
    if (g_copy.mode == Copy::FF) {
        // the device's need from the copy (its queue to the latency and half a frame, as steer keeps it); nothing of
        // the game's driver but its first fast frame (its effects, its music muted), fading out over the copy's start
        if (g_copy.fade_wait) {
            g_copy.fade.assign(g_buf.begin(), g_buf.end());
            g_copy.fade_pos = 0;
            g_copy.fade_wait = false;
        }
        if (g_fft_k) sim_drain(frames, fast);         // (the release's frame went at 1x)
        u32 want = (g_latency_ms + 8) * 441 / 10, q = dev_queued_frames();
        n = q < want ? want - q : 0;
        if (n > 2 * want) n = 2 * want;
        g_out.resize(2 * (size_t)n);
        if (n) copy_render(g_out.data(), n);
        u32 have = (u32)(g_copy.fade.size() / 2);
        for (u32 i = 0; i < n && g_copy.fade_pos < FADE && g_copy.fade_pos < have; i++, g_copy.fade_pos++) {
            s32 r = (s32)(FADE - g_copy.fade_pos);
            for (int c = 0; c < 2; c++)
                g_out[2 * i + c] = sat16(g_out[2 * i + c] + g_copy.fade[2 * g_copy.fade_pos + c] * r / (s32)FADE);
        }
        master_peak_wav(g_out.data(), n);
        if (n && (g_fft_k || g_audio)) dev_put(g_out.data(), n);
        g_copy.ff_frames++;
    } else {
        // in step: the game's driver's frame (effects, voices, films; its music muted, or crossing over), fading in
        // after the release, and the copy's
        n = frames;
        g_out.resize(2 * (size_t)n);
        bool both = g_copy.buf.size() == g_buf.size();
        for (u32 i = 0; i < n; i++) {
            s32 l = g_buf[2 * i], r = g_buf[2 * i + 1];
            if (g_copy.fx_in < FADE) {
                l = l * (s32)g_copy.fx_in / (s32)FADE;
                r = r * (s32)g_copy.fx_in / (s32)FADE;
                g_copy.fx_in++;
            }
            if (both) { l += g_copy.buf[2 * i]; r += g_copy.buf[2 * i + 1]; }
            g_out[2 * i] = sat16(l);
            g_out[2 * i + 1] = sat16(r);
        }
        g_copy.buf.clear();
        master_peak_wav(g_out.data(), n);
        device_frame(g_out.data(), n, false);
        g_copy.lock_frames++;
    }
    g_buf.clear();
    // the next frame
    if (fast && g_copy.mode == Copy::LOCK) {            // held again: the copy has the music alone
        g_copy.mode = Copy::FF;
        g_game_music = 0;
        g_copy.music_q12 = g_copy.out_q12 = 4096;
        g_copy.xf_on = false;
        g_copy.fade_wait = true;
        g_copy.acc = g_acc;
        g_copy.line_left = 0;
    } else if (!fast && g_copy.mode == Copy::FF) {      // the release: the copy in step with the game's lines
        g_copy.mode = Copy::LOCK;
        g_copy.fx_in = 0;
        g_copy.buf.clear();
        if (g_resync == Resync::release) copy_handback();
    } else if (g_copy.mode == Copy::LOCK && g_copy.xf_on && g_copy.tail >= TAIL_LINES) copy_drop();
}

bool g_was_fast;
}  // namespace

// a V-blank-in (sched.cpp, the sound's one call per frame on the game thread): the frame's samples through the master
// volume to the outputs
void audio_frame(u32 frame)
{
    audio_out::set_frame(frame);
    bool fast = fast_now(frame);
    if (g_copy.on) {
        copy_frame(fast);
        g_was_fast = fast;
        return;
    }
    u32 frames = (u32)(g_buf.size() / 2);
    s16 *p = g_buf.data();
    bool music = g_ff == Ff::music && (g_fft_k || (g_audio && !g_pace));
    master_peak_wav(p, frames);
    if (music && fast && g_was_fast) {
        // held, with no copy (the sound CPU off or not the driver: a sound reset): nothing to the device
        if (g_fft_k) sim_drain(frames, true);
    } else device_frame(p, frames, fast);
    if (g_wallclock) {                  // --audio-wallclock (a test of steer): each frame its length by the PC's clock
        using clk = std::chrono::steady_clock;
        static clk::time_point t0 = clk::now();
        static u64 n;
        std::this_thread::sleep_until(t0 + std::chrono::nanoseconds((u64)(++n * (1e9 * 263 * 1707 / 26846588.0))));
    }
    g_buf.clear();
    // fast forward held from this V-blank on: the copy from the state the frame ends with (this frame went out as it
    // was, its sound the last before the copy's)
    if (music && fast && g_cpu == Cpu::driver) copy_make();
    g_was_fast = fast;
}

// the SH-2's view of the chip's registers (io.cpp: 0x25B00000-0x25B00FFF); a long access is two word accesses
u32 sound_reg_read(u32 off, int size)
{
    if (!g_scsp) return 0;
    if (size == 1) return g_scsp->read8(off);
    if (size == 2) return g_scsp->read16(off);
    return g_scsp->read32(off);
}

void sound_reg_write(u32 off, u32 v, int size)
{
    if (!g_scsp) return;
    if (size == 4) { clog_write(off, v >> 16, 2); clog_write(off + 2, v & 0xFFFF, 2); }
    else clog_write(off, v, size);
    if (size == 1) g_scsp->write8(off, (u8)v);
    else if (size == 2) g_scsp->write16(off, (u16)v);
    else g_scsp->write32(off, v);
}

// an SH-2 write to sound RAM (io.cpp, while --sound-record has sound RAM on the register path): logged, not done
void sound_ram_write(u32 off, u32 v, int size)
{
    if (!g_rec) return;
    off &= 0x7FFFF;
    if (off >= 0x700 && off < 0x780) return;              // the command blocks: the commands are logged as taken
    u32 s = (u32)g_scsp->samples();
    if (g_run_at == ~0u || off != g_run_at + g_run.size() || s != g_run_sample || g_run.size() > 4096) {
        run_flush();
        g_run_at = off;
        g_run_sample = s;
    }
    for (int i = size - 1; i >= 0; i--) g_run.push_back((u8)(v >> (8 * i)));
}

void sound_report(void)
{
    if (g_reported) return;
    g_reported = true;
    if (g_cpu == Cpu::standin) standin_report();
    const drv::Stats &st = drv::stats();
    printf("sf3pc: sound: %llu samples (%.1f s), driver reset %u times, %llu main-loop passes, %llu interrupts, "
           "%llu chip writes; peak %u\n", (unsigned long long)g_samples, g_samples / 44100.0, g_resets,
           (unsigned long long)st.passes, (unsigned long long)st.interrupts, (unsigned long long)st.chip_writes, g_peak);
    if (g_resets)
        printf("sf3pc: sound driver timers: timer B %llu ticks, timer A's work %llu times (%.1f a second; nominal "
               "44100 / 178 = 247.8)\n", (unsigned long long)g_timer_b, (unsigned long long)g_timer_a,
               g_timer_a * 44100.0 / (g_samples ? g_samples : 1));
    if (g_clog) {
        fclose(g_clog);
        g_clog = nullptr;
        printf("sf3pc: chip-write log: %llu writes from sample %llu (%s)\n", (unsigned long long)g_clog_n,
               (unsigned long long)g_clog_from, g_clog_dir);
    }
    if (g_rec) {
        run_flush();
        fclose(g_rec);
        g_rec = nullptr;
        printf("sf3pc: sound recording: %llu commands, %llu sound RAM writes (%s)\n", (unsigned long long)g_rec_cmds,
               (unsigned long long)g_rec_writes, g_record_dir);
    }
    if (g_wav_path) {
        printf("sf3pc: WAV: %llu samples (%.1f s) to %s\n", (unsigned long long)audio_out::wav_frames(),
               audio_out::wav_frames() / 44100.0, g_wav_path);
        audio_out::wav_close();
    }
    if (g_copy.made)
        printf("sf3pc: fast forward's music copy: made %llu times, %llu frames paced by the device and %llu in step, "
               "%llu samples, %llu commands taken, %llu blocks of sound RAM brought up to date, %llu slots stopped, "
               "%llu crossovers back%s\n", (unsigned long long)g_copy.made, (unsigned long long)g_copy.ff_frames,
               (unsigned long long)g_copy.lock_frames, (unsigned long long)g_copy.samples,
               (unsigned long long)g_copy.forwarded, (unsigned long long)g_copy.synced, (unsigned long long)g_copy.stopped,
               (unsigned long long)g_copy.handbacks, g_copy.on ? " (still on)" : "");
    if (g_fft_k)
        printf("sf3pc: --ff-test (synthetic) frames %u-%u at %ux, fast forward %s: the simulated device played %.0f "
               "samples, %llu gaps (%llu samples), %llu dropped, %u fills with silence\n", g_fft_from, g_fft_to, g_fft_k,
               g_ff == Ff::music ? "music" : "drop", g_sim_drained, (unsigned long long)g_sim_under,
               (unsigned long long)g_sim_short, (unsigned long long)g_dropped, g_primes);
    if (g_dev_wav.f) {
        printf("sf3pc: device WAV: %llu samples (%.1f s) to %s\n", (unsigned long long)g_dev_wav.frames,
               g_dev_wav.frames / 44100.0, g_dev_wav_path);
        g_dev_wav.close();
    }
    if (g_audio) {
        const audio_out::DeviceStats &ds = audio_out::stats();
        printf("sf3pc: audio device (%s, latency %u ms): %llu samples, %llu underruns (%llu bytes short), %llu dropped, "
               "%u fills with silence, queue %u-%u ms, rate %.4f-%.4f\n", g_pace ? "pacing the game" : "steered",
               g_latency_ms, (unsigned long long)ds.frames_put, (unsigned long long)ds.underruns,
               (unsigned long long)ds.short_bytes, (unsigned long long)g_dropped, g_primes,
               ds.queue_min_ms == ~0u ? 0 : ds.queue_min_ms, ds.queue_max_ms, ds.ratio_min, ds.ratio_max);
        if (ds.underruns) {
            printf("sf3pc: underruns at frames");
            for (int k = 0; k < 16 && k < (int)ds.underruns; k++) printf(" %u", audio_out::underrun_frame(k));
            printf("\n");
        }
        audio_out::close();
    }
}
