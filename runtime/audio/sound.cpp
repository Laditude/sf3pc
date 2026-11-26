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

// each slot's gain by its owner (the file's head says how they are told apart)
void groups_apply()
{
    bool want = g_vol[MUSIC] != 100 || g_vol[EFFECTS] != 100 || g_vol[VOICE] != 100 || g_vol[FILMS] != 100;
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
        g_scsp->set_slot_gain(s, want ? gain_q12(g_vol[grp]) : 4096);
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
}

// SMPC's SNDON / SNDOFF (io.cpp): the sound CPU out of reset and back
void sound_power(bool on)
{
    if (!g_scsp) return;                                  // (a test entry that never ran sound_init)
    if (!on) {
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
        drv::pass();
        if (g_rec) record_after_pass();
        irq_take();
    }
    bool mi = g_scsp->main_irq();                         // the chip's request to the SCU (its sound interrupt)
    if (mi && !g_main_irq) irq_scu(6);
    g_main_irq = mi;
}

// a V-blank-in (sched.cpp, the sound's one call per frame on the game thread): the frame's samples through the master
// volume to the outputs
void audio_frame(u32 frame)
{
    audio_out::set_frame(frame);
    u32 frames = (u32)(g_buf.size() / 2);
    s16 *p = g_buf.data();
    if (g_vol[MASTER] != 100) {
        s32 m = gain_q12(g_vol[MASTER]);
        for (size_t i = 0; i < g_buf.size(); i++) p[i] = (s16)((p[i] * m) >> 12);
    }
    for (size_t i = 0; i < g_buf.size(); i++) {
        u32 a = (u32)(p[i] < 0 ? -p[i] : p[i]);
        if (a > g_peak) g_peak = a;
    }
    if (g_wav_path) {
        u64 limit = g_wav_seconds > 0 ? (u64)(g_wav_seconds * 44100) : ~0ull;
        u64 have = audio_out::wav_frames();
        u32 k = have >= limit ? 0 : (u32)(limit - have < frames ? limit - have : frames);
        audio_out::wav_put(p, k);
    }
    if (g_audio) {
        // the queue held near the latency: headless (--audio), the game thread, faster than real time, waits for the
        // device, whose clock paces the frames. Under a window's clock (sound_set_output) the device's play rate
        // follows the queue within +-0.5 % (steer); frames that come faster than that (fast forward, pacing off) are
        // dropped once the queue holds 3 times the latency, so the game never waits for the sound there
        if (g_pace) {
            audio_out::put(p, frames);
            audio_out::wait_below(g_latency_ms);
        } else if (u32 q = audio_out::queued_ms(); q <= 3 * g_latency_ms) {
            // the queue filled to the latency with silence at the start and after the game's thread stalled (a file
            // read, the machine busy): the rate alone would take seconds to build it, underrunning meanwhile
            if (q < g_latency_ms / 4) { audio_out::put_silence(g_latency_ms - q); g_primes++; }
            audio_out::put(p, frames);
            audio_out::steer(g_latency_ms);
        } else g_dropped += frames;
    }
    if (g_wallclock) {                  // --audio-wallclock (a test of steer): each frame its length by the PC's clock
        using clk = std::chrono::steady_clock;
        static clk::time_point t0 = clk::now();
        static u64 n;
        std::this_thread::sleep_until(t0 + std::chrono::nanoseconds((u64)(++n * (1e9 * 263 * 1707 / 26846588.0))));
    }
    g_buf.clear();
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
