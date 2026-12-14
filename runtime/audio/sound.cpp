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
// The Synchronology's switch emblem's 'dong' (14 Dec 2026, the owner's EM13 B: it follows the Effects volume, not Music) is a
// one-note song SF3Sync's overlay (decomp/s3/emblem.c tune) starts on song player 0 with the music's own banks (tone bank 2,
// SEQ bank 3: the same command 01 bytes a scene's song can have), so nothing in the driver's records tells it from music. The
// overlay says it: sf3_pc_emblem_tune (p0/src/game_abi.cpp) is set right before it queues that song start, and cleared by it
// when the start could not be queued. Here (emblem_watch, before each pass of the driver's main loop) the blocks the pass will
// take are read by the driver's own rule (decomp/drv68k top.c main_loop_pass: unless 0x4E1 bit 7 is set and 0x4E0 bit 7 clear,
// every block at 0x700 with a code is dispatched in that pass, and the game's thread can't write between): the first command 01
// for player 0 taken while the flag is set is the tune's (with the library locked, SND_LOCK, no other song start can be queued
// between: the overlay has stopped the music and waited for the queue before), and it takes the flag. From then player 0's
// slots count as EFFECTS (g_vol[EFFECTS], not the fast-forward share g_game_music) until the next command 01 for player 0 the
// driver takes: the next scene's song (on the PC after the overlay's wait for the tune's ring and 1ST's song_rings), whose start
// first stops the player (lv3.c player_command), so the tune's notes are gone as player 0 is music again. Not a timer: the
// driver's taking of the two song starts. The fast-forward copy leaves the tune's start (it would play it as its music during
// a crossover). Master and the game's Mute (command 82: the chip's MVOL 0) act on it as on everything.
//
// Fast forward (the window's Tab, held; [audio] fast_forward = music, the default): the game, and with it the driver
// it talks to, runs faster than real time, so its music would come in pieces at the game's speed. That driver stays
// as it is (the game waits on it, and the movie library paces its pictures by it): it takes every command at the same
// emulated sample as without fast forward. What the device hears comes from a copy instead (Copy below): at the first
// fast V-blank the whole sound state (sound RAM, the driver's data and stack, its registers, the chip model) is
// cloned into a second, output-only instance, which is stepped by the device's clock (what its queue needs, in the
// same lines of 2-3 samples and a pass). Its slots other than song players 0 and 1's are silent (the effects' players
// and streams it had are stopped), and so is the game's driver's output, so the effects, voices and films are not
// heard. While held it takes none of the game's commands (the owner, F2 (a) and F3 (a), 10 Dec 2026): the song heard
// plays on through the game's song changes (a battle's two songs as the turns change; a new scene's song, the old one
// playing on until the release), and no jingle (level up, victory, item fanfares: player 1 from SEQ bank 1) is heard,
// nor are its pause, stop or release of the music; a jingle playing at the press fades out like the effects
// (copy_ff_start). At the release the copy goes on in step with the game's lines, its music added to the game's
// driver's effects (which fade in; the game's driver's music slots stay at gain 0). On the game's song (or the copy
// took nothing while held) it takes the game's music commands (song players 0 and 1, and the global ones: area, mixer,
// effect bank, volume) as the game's driver takes them, with what the SH-2 has written to sound RAM since (the banks,
// the area map), until the next song start on player 0: both start it on the same line, and the music crosses over to
// the game's driver in 100 ms, the copy then dropped. On another song it crosses over at once (copy_release). With
// fast forward never held there is no copy and nothing here changes. fast_forward = drop: as before (frames past
// three times the latency dropped).
#include "sat.h"
#include "snapshot.h"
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
extern "C" u32 sf3_pc_emblem_tune;                        // p0/src/game_abi.cpp: the switch emblem's tune is being started
void standin_line(u32 cycles);
void standin_report(void);

namespace {
const u32 RAM = 0x25A00000;
const u64 MASTER_HZ = 26846588;                           // the master's clock as the scheduler counts it
enum { MASTER, MUSIC, EFFECTS, VOICE, FILMS, MENU, BATTLE, VOLS };
const char *const VOL_NAMES[VOLS] = {"master", "music", "sfx", "voice", "films", "menu", "battle"};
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
int g_vol[VOLS] = {100, 100, 100, 100, 100, 100, 100};    // (13 Dec 2026, review) all seven: Menu and Battle were 0 in runs without the window
bool g_gains_on;
// what the command line gave (--audio-latency, --vol's keys, --fast-forward): the window's settings from sf3pc.ini
// (sound_set_output, sound_set_volume, sound_set_fast_forward, applied after the command line was read) leave them
bool g_cl_latency, g_cl_vol[VOLS], g_cl_ff;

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
//
// What a slot's gain below 4096 changes besides the sound (the sliders, and this while the copy has the music): the
// effect DSP's input, so its ring and its outputs. Nothing the game reads comes from them today, but one thing could:
// the driver's level meter (level_meter_update, run by its timer tick once command 0A has turned it on; SF3Sync
// decomp/drv68k lv1_b.c) averages three of the DSP's output words (EFREG, 0xED2-0xED6; with the CD inputs 0xEE0,
// 0xEE2) into the host words 0x790-0x79E, which the game could read. S3 never sends 0A (decomp/s3/1st_sound.c: the
// library's 0A is called by no S3 file), so it's safe; a game or a mod that sends it would see levels that the gains
// change. (The streams' level poll, which does run, reads the slots' envelopes, which the gains don't touch.)
u16 g_game_music = 4096;

// (12 Dec 2026, the owner: menu sounds and battle sounds each their own slider) an effect's group by the game's own rule for
// its sound rows (SF3Sync decomp/s3/1st.c s1st_sound_off; ENGINE_NOTES "Sound effects by context"): while a combat scene
// runs (0x0601621C) BATTLE; the four interface effects 0x200-0x203 (cursor, choose / a message advanced, refused, a
// window) MENU; in a battle (story flag 0x103) BATTLE; else EFFECTS. 1ST's pump starts an effect on its song player 2-7
// and keeps the id in SND_CUR (0x06023850 + 4 x player): a player's group is taken when its id or the context changes
int effect_group(u32 id, bool combat, bool battle)
{
    if (combat) return BATTLE;
    if (id >= 0x200 && id <= 0x203) return MENU;
    return battle ? BATTLE : EFFECTS;
}
u32 g_pl_id[8];
u8 g_pl_grp[8] = {MUSIC, MUSIC, EFFECTS, EFFECTS, EFFECTS, EFFECTS, EFFECTS, EFFECTS};
u8 g_pl_ctx = 0xFF;
void players_classify()
{
    bool combat = rd32(0x0601621C) != 0, battle = (rd8(0x06030FA0 + (0x103 >> 3)) >> (0x103 & 7)) & 1;
    u8 ctx = (u8)(combat | battle << 1);
    for (int p = 2; p < 8; p++) {
        u32 id = rd32(0x06023850 + 4 * p);
        if (id == g_pl_id[p] && ctx == g_pl_ctx) continue;
        g_pl_id[p] = id;
        g_pl_grp[p] = (u8)effect_group(id, combat, battle);
    }
    g_pl_ctx = ctx;
}

// (14 Dec 2026, EM13 B) the switch emblem's tune on song player 0 (the file's head): from the song start the driver takes while
// sf3_pc_emblem_tune is set to the next song start on player 0
bool g_emb_p0;                          // player 0 plays the tune: its slots are EFFECTS
int g_emb_blk = -1;                     // this pass: the block of the tune's start (the fast-forward copy leaves it), -1 none
void emblem_watch()
{
    g_emb_blk = -1;
    const u8 *o = sat_ptr(RAM + 0x4E0);
    if ((o[1] & 0x80) && !(o[0] & 0x80)) return;          // the pass takes no block (the host filling them: top.c)
    const u8 *b = sat_ptr(RAM + 0x700);
    for (int k = 0; k < 8; k++, b += 16) {
        if (b[0] != 0x01 || b[2] != 0) continue;           // command 01 (cmd_song_start) for player 0
        g_emb_p0 = sf3_pc_emblem_tune != 0;
        g_emb_blk = g_emb_p0 ? k : -1;
        sf3_pc_emblem_tune = 0;
    }
}

// each slot's gain by its owner (the file's head says how they are told apart)
void groups_apply()
{
    bool want = g_vol[MUSIC] != 100 || g_vol[EFFECTS] != 100 || g_vol[VOICE] != 100 || g_vol[FILMS] != 100 ||
                g_vol[MENU] != 100 || g_vol[BATTLE] != 100 || g_game_music != 4096;
    if (!want && !g_gains_on) return;
    g_gains_on = want;
    if (g_cpu == Cpu::driver) players_classify();
    for (int s = 0; s < 32; s++) {
        int grp = MUSIC;
        if (g_cpu == Cpu::driver) {
            u32 rec = RAM + 0x8000 + 0x40 * s;
            if (rd8(rec + 0x34) & 0x80) {
                u32 sa = (u32)(g_scsp->read16(s * 0x20) & 0xF) << 16 | g_scsp->read16(s * 0x20 + 2);
                grp = sa >= FILM_RING && sa < FILM_RING_END ? FILMS : VOICE;
            } else {
                int pl = rd16(rec + 6) >> 9;
                grp = pl == 0 && g_emb_p0 ? EFFECTS : pl <= 1 ? MUSIC : pl < 8 ? g_pl_grp[pl] : EFFECTS;
            }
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
u32 g_fft_from, g_fft_to, g_fft_k, g_fft_from2, g_fft_to2;    // (a second hold: to2 > 0)
double g_sim_q, g_sim_drained;
u64 g_sim_under, g_sim_short;
audio_out::Wav g_dev_wav;
const char *g_dev_wav_path;
enum class Resync { song, release };
Resync g_resync = Resync::song;         // TEST (--ff-resync): the music back to the game's driver at the next song start
                                        // on player 0 (the default) or at the release (it jumps ahead)
const u32 FADE = 441;                   // 10 ms: the effects out at the start, in after the release
const u32 XF_LINES = 1573, TAIL_LINES = 7867;   // the crossover (100 ms of lines), then the copy's echo (0.5 s)
const u64 FRAME_SAMPLES = 738;          // a frame's samples, rounded up (263 lines of 1,707 master cycles: 737.5)
// how long after a jingle's start the copy didn't take (held) its end is dropped (the stop of player 1, the release of
// player 0: copy_after_pass): the pump's 0x1C2-frame timer, and 8 frames
const u64 JINGLE_END = (0x1C2 + 8) * FRAME_SAMPLES;
const u32 SEQ_JINGLES = 1;              // the jingles' SEQ bank (1ST's pump: snd_start(1, 1, id & 0xFF, 2))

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
    // the game's driver's effects around a press and a release, without a step: at a hold's start the next frame's
    // first FADE samples fade out over the copy's (fx_tail, scaled as taken); a release before that tail is done (a
    // short tap: fast frames take few samples each) leaves the rest to play on, fading still, while the effects of the
    // frames in step fade in from 0
    std::vector<s32> fx_tail;           // (stereo)
    u32 fx_tail_pos;
    bool fade_wait;                     // the next frame's effects start the fade-out
    u32 fx_in;                          // after a release: the game's driver's effects' level (of FADE; +1 a sample)
    bool xf_on;                         // the crossover back to the game's driver
    u32 xf, tail;                       // its lines done, the echo's lines after it
    u16 music_q12;                      // the copy's music slots' share (Q12)
    u16 out_q12;                        // its output's (the echo's fade at the end)
    u16 xf_from;                        // music_q12 at the crossover's start (4096 but during a ramp)
    // while held (copy_after_pass): the commands for it not taken this hold; the game sample until which a jingle's end
    // is dropped (0: none); a jingle playing at a hold's start fading out in it (player 1's slots: samples left)
    u32 skipped;
    u64 j_until;
    u32 j_fade;
    // the release onto another song than the game's (copy_release): the copy takes nothing more, its music crossing
    // over to the game's driver's at once. Its music's share rising over ramp_n lines from ramp_from (a hold again
    // during that crossover: the new copy's music coming in as the old one's goes)
    bool frozen;
    u32 ramp, ramp_n;
    u16 ramp_from;
    // what happened
    u64 made, forwarded, synced, stopped, samples, ff_frames, lock_frames, handbacks;
    u64 held_skipped, songs_kept, jingles, j_dropped, j_faded, rel_same, rel_xfade, re_clones;
    u64 fx_players, fx_streams, fx_lines, fx_last;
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

// (the copy active) its slots' gains: players 0 and 1's at the music's volume, every other one silent; player 1's
// fading out over FADE while a jingle that played at a hold's start fades (j_fade). Counted: the lines with a slot
// sounding that isn't the music's (the effects' and streams' the clone had: stopped by copy_ff_start, so only their
// notes' release, at gain 0)
void copy_gains()
{
    u16 m = (u16)(gain_q12(g_vol[MUSIC]) * g_copy.music_q12 >> 12);
    u16 m1 = g_copy.j_fade ? (u16)(m * g_copy.j_fade / FADE) : m;
    bool fx = false;
    for (int s = 0; s < 32; s++) {
        u32 rec = RAM + 0x8000 + 0x40 * s;
        u32 p = rd16(rec + 6) >> 9;
        bool music = !(rd8(rec + 0x34) & 0x80) && p <= 1;
        g_copy.chip->set_slot_gain(s, !music ? 0 : p == 1 ? m1 : m);
        if (!music && !fx && g_copy.chip->slot_view(s).active) fx = true;
    }
    if (fx) {
        g_copy.fx_lines++;
        g_copy.fx_last = g_copy.samples;
    }
}

// (the copy active) a jingle fading out (j_fade): n more samples; at the fade's end player 1's slots still sounding
// (its notes' release) are stopped, silent already
void copy_j_fade(u32 n)
{
    if (!g_copy.j_fade) return;
    g_copy.j_fade = g_copy.j_fade > n ? g_copy.j_fade - n : 0;
    if (g_copy.j_fade) return;
    for (int s = 0; s < 32; s++) {
        u32 rec = RAM + 0x8000 + 0x40 * s;
        if ((rd8(rec + 0x34) & 0x80) || (rd16(rec + 6) >> 9) != 1) continue;
        scsp::Scsp::SlotView v = g_copy.chip->slot_view(s);
        if (v.active)
            g_copy.chip->set_slot_state(s, scsp::Scsp::SlotState{false, 3, 0x3FF, 0, 0, false, false, v.lfo_pos, 0});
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
    g_copy.fx_tail.clear();
    g_copy.fx_tail_pos = 0;
    g_copy.skipped = 0;
    g_copy.j_until = 0;
    g_copy.j_fade = 0;
    g_copy.frozen = false;
    g_copy.ramp = g_copy.ramp_n = 0;
}

// a driver's sound RAM (the game's, sat_ptr(RAM) outside CopyActive, or the copy's): a big-endian long
u32 be32(const u8 *m, u32 a) { return (u32)m[a] << 24 | (u32)m[a + 1] << 16 | (u32)m[a + 2] << 8 | m[a + 3]; }

// the SEQ bank holding sound RAM address a, as a driver's area map at 0x500 places it (8 bytes an area: the type in
// bits 4-6 of the first byte, 1 a SEQ bank, the bank in its low nibble, the offset in the low 20 bits of that long;
// the size in the low 24 bits of the second; drv68k lv0_a.c area_song_find): the bank (-1: none), its offset and size
int seq_area(const u8 *m, u32 a, u32 *base, u32 *size)
{
    for (u32 e = 0x500; e < 0x600; e += 8) {
        u8 b = m[e];
        if (b & 0x80) break;
        if ((b & 0x70) != 0x10) continue;
        u32 o = be32(m, e) & 0xFFFFF, z = be32(m, e + 4) & 0xFFFFFF;
        if (a >= o && a < o + z) {
            *base = o;
            *size = z;
            return b & 0xF;
        }
    }
    return -1;
}

// a driver's song player p (its record at 0x9900 + 96 p): its song's header (+0x10) while it has one (bit 7), else 0
u32 player_song(const u8 *m, int p)
{
    u32 r = 0x9900 + 96 * p;
    return (m[r] & 0x80) ? be32(m, r + 0x10) & 0xFFFFF : 0;
}

bool jingle_song(const u8 *m, u32 hdr)
{
    u32 b, z;
    return hdr && seq_area(m, hdr, &b, &z) == (int)SEQ_JINGLES;
}

// a driver's background song: player 1's when it plays one that isn't a jingle (an overlay song, Unbroken Music's
// combat songs), else player 0's (held or not); 0 none
u32 bg_song(const u8 *m, int *player)
{
    u32 h1 = player_song(m, 1);
    if (h1 && !jingle_song(m, h1)) {
        *player = 1;
        return h1;
    }
    *player = 0;
    return player_song(m, 0);
}

// commands straight to the copy's driver (between its lines: at a hold's start), in order, 8 blocks a pass, each pass at
// once
void copy_direct(const u8 (*cmds)[16], u32 n)
{
    CopyActive on;
    for (u32 i = 0; i < n; i += 8) {
        u8 *b = g_copy.ram + 0x700;
        memset(b, 0, 128);
        for (u32 k = 0; k < 8 && i + k < n; k++) memcpy(b + 16 * k, cmds[i + k], 16);
        copy_pass();
    }
}

// a hold's start in the copy (the clone, and held again after a release). At the clone: the effects' players (2-7) and
// the PCM streams still running in it stopped (the copy never takes their commands, so the game's own stops wouldn't
// reach it; at gain 0 they'd still take the chip's slots). Then a jingle it plays (F2 (a): silent while held) stopped,
// its slots fading out over FADE like the effects (copy_gains), player 0 resumed when it is held (the jingle's hold),
// and that jingle's end dropped when the game sends it
void copy_ff_start(bool clone)
{
    g_copy.skipped = 0;
    u8 c[18][16] = {};
    u32 n = 0;
    if (clone) {
        for (u32 p = 2; p <= 7; p++)
            if (g_copy.ram[0x9900 + 96 * p] & 0x80) {
                c[n][0] = 0x02;
                c[n++][2] = (u8)p;
                g_copy.fx_players++;
            }
        for (u32 s = 0; s < 8; s++)                         // (drv68k lv1_b.c: STREAM_TABLE, bit 7 a slot running)
            if ((g_copy.ram[0x8890 + 2 * s] | g_copy.ram[0x8891 + 2 * s]) & 0x80) {
                c[n][0] = 0x86;
                c[n++][2] = (u8)s;
                g_copy.fx_streams++;
            }
    }
    if (jingle_song(g_copy.ram, player_song(g_copy.ram, 1))) {
        c[n][0] = 0x02;
        c[n++][2] = 1;
        if ((g_copy.ram[0x9900] & 0xC0) == 0xC0) {         // player 0 has a song, held
            c[n][0] = 0x04;
            c[n++][2] = 0;
        }
        g_copy.j_fade = FADE;
        g_copy.j_until = g_scsp->samples() + JINGLE_END;
        g_copy.j_faded++;
    }
    if (n) copy_direct(c, n);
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
    g_copy.fx_tail.clear();
    g_copy.fx_tail_pos = 0;
    g_copy.fade_wait = true;            // the first fast frame's own sound (its effects) fades out over the copy's
    g_copy.fx_in = FADE;
    g_copy.xf_on = false;
    g_copy.music_q12 = 4096;
    g_copy.out_q12 = 4096;
    g_copy.xf_from = 4096;
    g_copy.j_until = 0;
    g_copy.j_fade = 0;
    g_copy.frozen = false;
    g_copy.ramp = g_copy.ramp_n = 0;
    g_game_music = 0;                   // the copy has the music
    g_copy.made++;
    copy_ff_start(true);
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
    g_copy.xf_from = g_copy.music_q12;
    g_copy.ramp = g_copy.ramp_n;        // (a ramp ends: the crossover goes on from its level)
    g_copy.handbacks++;
}

// (before the game's driver's pass) the blocks as it finds them
void copy_before_pass()
{
    memcpy(g_copy.cmd, sat_ptr(RAM + 0x700), 128);
    memcpy(g_copy.opt, sat_ptr(RAM + 0x4E0), 2);
}

// While held the copy takes none of the game's commands (the owner's F2 (a) and F3 (a), 10 Dec 2026): it keeps the
// song it plays through the game's song changes (a battle's songs as the turns change; a new scene's song, its old one
// playing on until the release), and plays no jingle. The game's commands around a jingle (1ST's pump, decomp/s3/1st.c
// s1st_sound_pump, as the driver took them in the M2 battle run's --sound-record host.log): with its start (01, player
// 1, SEQ bank 1) the pump sends the hold of player 0 (03) and player 1's volume (05) just before it, in the same call;
// X014's level up also stops the music first (request 0: 02 for players 0 and 1), a frame before. When the jingle ends
// the pump stops player 1 (02, at its timer's 5; not when the jingle ended early) and lets player 0 go (04, at 1; not
// when no music was current, as after the level up's stop): those two are dropped after the release too, for
// JINGLE_END after the start, or until the copy takes a song start on player 0 or 1. In step (after a release onto
// the game's song) it takes them as the game's driver does; after a release onto another song (frozen), nothing.
bool is_jingle(const u8 *b) { return b[0] == 0x01 && b[2] == 1 && b[3] == SEQ_JINGLES; }
bool jingle_end(const u8 *b) { return (b[0] == 0x02 && b[2] == 1) || (b[0] == 0x04 && b[2] == 0); }

// (after it) what it took that the copy wants: to the copy's blocks (with the sound RAM brought up to date first), for
// its pass at the end of this line in step; none while held (counted)
void copy_after_pass()
{
    u64 now = g_scsp->samples();
    if (g_copy.j_until && now >= g_copy.j_until) g_copy.j_until = 0;
    if (g_copy.frozen) return;
    if ((g_copy.opt[1] & 0x80) && !(g_copy.opt[0] & 0x80)) return;      // the driver took none (the host filling them)
    bool ff = g_copy.mode == Copy::FF, song0 = false;
    u8 blk[128] = {};
    u32 n = 0;
    for (int k = 0; k < 8; k++) {
        const u8 *b = g_copy.cmd + 16 * k;
        if (k == g_emb_blk) continue;                     // the switch emblem's tune: the game's driver plays it, as an effect
        if (!b[0] || !copy_wants(b)) continue;
        if (ff) {
            g_copy.skipped++;
            g_copy.held_skipped++;
            if (is_jingle(b)) {
                g_copy.jingles++;
                g_copy.j_until = now + JINGLE_END;
            } else if (b[0] == 0x01 && b[2] <= 1) {
                g_copy.songs_kept++;
                g_copy.j_until = 0;
            }
            continue;
        }
        if (g_copy.j_until && jingle_end(b)) {            // the end of a jingle the copy didn't take
            g_copy.j_dropped++;
            continue;
        }
        memcpy(blk + 16 * n++, b, 16);
        if (b[0] == 0x01 && b[2] <= 1) g_copy.j_until = 0; // a new song on player 0 or 1: what follows is its own
        if (b[0] == 0x01 && b[2] == 0) song0 = true;
    }
    if (!n) return;
    copy_sync();
    memcpy(g_copy.ram + 0x700, blk, 128);
    memcpy(g_copy.ram + 0x4E0, g_copy.opt, 2);
    g_copy.forwarded += n;
    if (song0 && g_resync == Resync::song) copy_handback();
}

// the copy's music's share rising (ramp): a line's step
void copy_ramp_line()
{
    if (g_copy.ramp >= g_copy.ramp_n) return;
    g_copy.ramp++;
    g_copy.music_q12 = (u16)(g_copy.ramp_from + (4096u - g_copy.ramp_from) * g_copy.ramp / g_copy.ramp_n);
}

// a line's step of the crossover to the game's driver (its music's share, then the copy's echo's), or of the ramp
void copy_step_line()
{
    if (g_copy.xf_on) {
        if (g_copy.xf < XF_LINES) {
            g_copy.xf++;
            g_game_music = (u16)(4096 * g_copy.xf / XF_LINES);
            g_copy.music_q12 = g_copy.xf_from == 4096 ? (u16)(4096 - g_game_music)
                                                      : (u16)(g_copy.xf_from * (XF_LINES - g_copy.xf) / XF_LINES);
        } else if (g_copy.tail < TAIL_LINES) {
            g_copy.tail++;
            g_copy.out_q12 = (u16)(4096 - 4096ull * g_copy.tail / TAIL_LINES);
        }
    } else copy_ramp_line();
}

// LOCK: the copy's line, in step with the game's (its n samples, then its pass); the crossover's step
void copy_line(u32 n)
{
    copy_step_line();
    size_t at = g_copy.buf.size();
    g_copy.buf.resize(at + 2 * n);
    s16 *out = g_copy.buf.data() + at;
    {
        CopyActive on;
        copy_gains();
        copy_samples(out, n);
        copy_j_fade(n);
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
    while (n) {
        if (!g_copy.line_left) {
            g_copy.acc += (u64)g_line_cycles * 44100;
            g_copy.line_left = (u32)(g_copy.acc / MASTER_HZ);
            g_copy.acc %= MASTER_HZ;
            copy_step_line();
            copy_gains();
            if (!g_copy.line_left) { copy_pass(); continue; }
        }
        u32 k = n < g_copy.line_left ? n : g_copy.line_left;
        copy_samples(out, k);
        copy_j_fade(k);
        g_copy.samples += k;
        out += 2 * k;
        n -= k;
        g_copy.line_left -= k;
        if (!g_copy.line_left) copy_pass();
    }
}

bool fast_now(u32 frame)
{
    if (!g_fft_k) return g_fast.load(std::memory_order_relaxed);
    return (frame >= g_fft_from && frame <= g_fft_to) || (g_fft_to2 && frame >= g_fft_from2 && frame <= g_fft_to2);
}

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
    else if (!strcmp(o, "--audio-latency") && more) { g_latency_ms = (u32)atoi(argv[++*i]); g_cl_latency = true; }
    else if (!strcmp(o, "--audio-buffer") && more) g_device_frames = (u32)atoi(argv[++*i]);
    else if (!strcmp(o, "--wav") && more) g_wav_path = argv[++*i];
    else if (!strcmp(o, "--wav-seconds") && more) g_wav_seconds = atof(argv[++*i]);
    else if (!strcmp(o, "--sound-record") && more) g_record_dir = argv[++*i];
    else if (!strcmp(o, "--fast-forward") && more) {        // music | drop ([audio] fast_forward)
        const char *v = argv[++*i];
        if (!strcmp(v, "music")) g_ff = Ff::music;
        else if (!strcmp(v, "drop")) g_ff = Ff::drop;
        else fatal("--fast-forward music | drop");
        g_cl_ff = true;
    }
    else if (!strcmp(o, "--ff-test") && more) {             // TEST: FROM-TO[xK][,FROM2-TO2] (frames; K times real
        unsigned f = 0, t = 0, k = 8, f2 = 0, t2 = 0;       // time, default 8; a second hold after the first)
        const char *v = argv[++*i], *c = strchr(v, ',');
        int got = sscanf(v, "%u-%ux%u", &f, &t, &k);
        if (got < 2 || t < f || !k || (c && (sscanf(c + 1, "%u-%u", &f2, &t2) != 2 || t2 < f2 || f2 <= t + 1)))
            fatal("--ff-test FROM-TO[xK][,FROM2-TO2] (frames, K times real time; the second hold after the first)");
        g_fft_from = f;
        g_fft_to = t;
        g_fft_k = k;
        g_fft_from2 = f2;
        g_fft_to2 = t2;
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
    else if (!strcmp(o, "--vol") && more) {                 // master=N,music=N,sfx=N,voice=N,films=N,menu=N,battle=N (percent)
        std::string s = argv[++*i];
        size_t p = 0;
        while (p < s.size()) {
            size_t e = s.find(',', p);
            std::string kv = s.substr(p, e == std::string::npos ? std::string::npos : e - p);
            size_t q = kv.find('=');
            bool ok = false;
            for (int k = 0; k < VOLS && q != std::string::npos; k++)
                if (kv.substr(0, q) == VOL_NAMES[k]) { g_vol[k] = atoi(kv.c_str() + q + 1); g_cl_vol[k] = ok = true; }
            if (!ok) fatal("--vol: '%s' (want master=, music=, sfx=, voice=, films=, menu=, battle=)", kv.c_str());
            if (e == std::string::npos) break;
            p = e + 1;
        }
    } else return false;
    return true;
}

// the volumes as config values (the options menu's vol_master, vol_music, vol_sfx, vol_voice, vol_films: 0-100); a
// volume --vol gave stays (the command line over sf3pc.ini)
void sound_set_volume(int which, int percent)
{
    if (which >= 0 && which < VOLS && !g_cl_vol[which]) g_vol[which] = percent;
}

// fast forward: the window's key, held or not (its thread, each pass of its loop), and what the sound does meanwhile
// ([audio] fast_forward: music, the file's head; drop, as before; --fast-forward over it)
void sound_set_fast(bool on) { g_fast.store(on, std::memory_order_relaxed); }
void sound_set_fast_forward(bool music) { if (!g_cl_ff) g_ff = music ? Ff::music : Ff::drop; }
static void device_open(void)
{
    char why[256];
    if (g_audio && !audio_out::is_open() && !audio_out::open((int)g_device_frames, why, sizeof why)) {
        fprintf(stderr, "sf3pc: no audio device (%s); going on without\n", why);
        g_audio = false;
    }
}

// the window's settings (frontend.h; [audio] in sf3pc.ini, read on the main thread before the game's starts): the
// device on or off and its latency (--audio-latency over it). The window paces the frames by its own clock, so the
// device's play rate follows the queue (steer) instead of pacing the game
void sound_set_output(bool device, int latency_ms)
{
    g_audio = g_audio || device;
    if (!g_cl_latency && latency_ms >= 10 && latency_ms <= 500) g_latency_ms = (u32)latency_ms;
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
        g_emb_p0 = false;                                 // (the players start stopped: no tune)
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
        emblem_watch();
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
// the samples (stereo, `frames`) through the master volume
void master_apply(s16 *p, u32 frames)
{
    if (g_vol[MASTER] != 100) {
        s32 m = gain_q12(g_vol[MASTER]);
        for (size_t i = 0; i < 2 * (size_t)frames; i++) p[i] = (s16)((p[i] * m) >> 12);
    }
}

// the peak of what the device gets
void peak_take(const s16 *p, u32 frames)
{
    for (size_t i = 0; i < 2 * (size_t)frames; i++) {
        u32 a = (u32)(p[i] < 0 ? -p[i] : p[i]);
        if (a > g_peak) g_peak = a;
    }
}

// a frame of the game's own sound at game time to the WAV (--wav; up to --wav-seconds)
void wav_frame(const s16 *p, u32 frames)
{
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

// a hold's start: this frame's first FADE samples of the game's driver (its effects: its music muted) fading out,
// scaled now, added to what is left in fx_tail (copy_reclone's)
void fx_tail_start()
{
    u32 pos = g_copy.fx_tail_pos, left = (u32)(g_copy.fx_tail.size() / 2) - pos;
    u32 k = (u32)(g_buf.size() / 2);
    if (k > FADE) k = FADE;
    std::vector<s32> t(2 * (size_t)(left > k ? left : k), 0);
    for (u32 i = 0; i < 2 * left; i++) t[i] = g_copy.fx_tail[2 * pos + i];
    for (u32 i = 0; i < k; i++)
        for (int c = 0; c < 2; c++) t[2 * i + c] += g_buf[2 * i + c] * (s32)(FADE - i) / (s32)FADE;
    g_copy.fx_tail.swap(t);
    g_copy.fx_tail_pos = 0;
}

// The release after commands the copy didn't take while held (F3 (a)). The game's driver on the song the copy plays
// (the same player and header, and its SEQ bank's bytes the same in both: not a new scene's bank in the same place),
// or on none while a jingle plays or its time runs (the level up's stop belongs to its jingle: F2, the copy carries
// on): in step as built, the music back to the game's driver at its next song start. Else (a battle's other song, a
// new scene's, or none): the copy takes nothing more (frozen) and its music crosses over to the game's driver's at once
// (XF_LINES, as a hand-back's; then its echo fades, and it is dropped)
void copy_release()
{
    const u8 *g = sat_ptr(RAM), *c = g_copy.ram;
    int pg, pc;
    u32 sg = bg_song(g, &pg), sc = bg_song(c, &pc);
    bool same;
    if (!sg) same = !sc || jingle_song(g, player_song(g, 1)) || g_copy.j_until;
    else {
        u32 bg = 0, zg = 0, bc = 0, zc = 0;
        int kg = seq_area(g, sg, &bg, &zg), kc = seq_area(c, sc, &bc, &zc);
        same = sg == sc && pg == pc && kg >= 0 && kg == kc && bg == bc && zg == zc && bg + zg <= 0x80000 &&
               !memcmp(g + bg, c + bc, zg);
    }
    if (same) {
        g_copy.rel_same++;
        return;
    }
    g_copy.rel_xfade++;
    g_copy.frozen = true;
    copy_handback();
}

// Held again while the copy crosses over to the game's sound (frozen): the rest of its crossover (its music's share
// falling as in step, on its own lines) and FADE samples more (its echo, fading out) rendered now into fx_tail; then a
// new copy from the game's state (its song, in step with the game's driver's), its music rising over the same lines
// from where the game's driver's had got to, so that the two add up as the crossover would have
void copy_reclone()
{
    u32 left = g_copy.xf < XF_LINES ? XF_LINES - g_copy.xf : 0, n = 0;
    u16 from = g_game_music;
    u64 acc = g_acc;
    for (u32 i = 0; i < left; i++) {
        acc += (u64)g_line_cycles * 44100;
        n += (u32)(acc / MASTER_HZ);
        acc %= MASTER_HZ;
    }
    std::vector<s16> r(2 * (size_t)(n + FADE));
    g_copy.acc = g_acc;
    g_copy.line_left = 0;
    copy_render(r.data(), n + FADE);
    s32 q = g_copy.out_q12;
    std::vector<s32> t(r.size());
    for (u32 i = 0; i < n + FADE; i++) {
        s32 f = i < n ? 4096 * (s32)FADE : q * (s32)(FADE - (i - n));
        for (int c = 0; c < 2; c++) t[2 * i + c] = (s32)((s64)r[2 * i + c] * f / (4096 * (s32)FADE));
    }
    copy_drop();
    copy_make();
    g_copy.re_clones++;
    g_copy.fx_tail.swap(t);
    g_copy.fx_tail_pos = 0;
    if (left) {
        g_copy.music_q12 = g_copy.ramp_from = from;
        g_copy.ramp = 0;
        g_copy.ramp_n = left;
    }
}

// fast forward's music copy wanted: fast_forward = music, a device (or --ff-test's) not pacing the game, the sound CPU
// running the driver
bool ff_music() { return g_ff == Ff::music && (g_fft_k || (g_audio && !g_pace)) && g_cpu == Cpu::driver; }

// a frame while the music copy lives (the file's head): what the device gets, then what the next frame is
void copy_frame(bool fast)
{
    u32 frames = (u32)(g_buf.size() / 2), n;
    u32 tail_n = (u32)(g_copy.fx_tail.size() / 2);
    if (g_copy.mode == Copy::FF) {
        // the device's need from the copy (its queue to the latency and half a frame, as steer keeps it); nothing of
        // the game's driver but its first fast frame (its effects, its music muted), fading out over the copy's start
        if (g_copy.fade_wait) {
            fx_tail_start();
            tail_n = (u32)(g_copy.fx_tail.size() / 2);
            g_copy.fade_wait = false;
        }
        if (g_fft_k) sim_drain(frames, fast);         // (the release's frame went at 1x)
        u32 want = (g_latency_ms + 8) * 441 / 10, q = dev_queued_frames();
        n = q < want ? want - q : 0;
        if (n > 2 * want) n = 2 * want;
        g_out.resize(2 * (size_t)n);
        if (n) copy_render(g_out.data(), n);
        for (u32 i = 0; i < n && g_copy.fx_tail_pos < tail_n; i++, g_copy.fx_tail_pos++)
            for (int c = 0; c < 2; c++)
                g_out[2 * i + c] = sat16(g_out[2 * i + c] + g_copy.fx_tail[2 * g_copy.fx_tail_pos + c]);
        master_apply(g_out.data(), n);
        peak_take(g_out.data(), n);
        if (n && (g_fft_k || g_audio)) dev_put(g_out.data(), n);
        g_copy.ff_frames++;
    } else {
        // in step: the game's driver's frame (effects, voices, films; its music muted, or crossing over), fading in
        // after the release, what is left of the fade-out's tail (a release soon after the press), and the copy's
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
            if (g_copy.fx_tail_pos < tail_n) {
                l += g_copy.fx_tail[2 * g_copy.fx_tail_pos];
                r += g_copy.fx_tail[2 * g_copy.fx_tail_pos + 1];
                g_copy.fx_tail_pos++;
            }
            if (both) { l += g_copy.buf[2 * i]; r += g_copy.buf[2 * i + 1]; }
            g_out[2 * i] = sat16(l);
            g_out[2 * i + 1] = sat16(r);
        }
        g_copy.buf.clear();
        master_apply(g_out.data(), n);
        peak_take(g_out.data(), n);
        device_frame(g_out.data(), n, false);
        g_copy.lock_frames++;
    }
    // the WAV: the game's own sound at game time, a frame's samples a frame (its driver's: its music slots silent while
    // the copy has the music, the copy's music being the device's)
    master_apply(g_buf.data(), frames);
    wav_frame(g_buf.data(), frames);
    g_buf.clear();
    if (g_copy.fx_tail_pos >= tail_n && tail_n) {
        g_copy.fx_tail.clear();
        g_copy.fx_tail_pos = 0;
    }
    // the next frame
    if (fast && g_copy.mode == Copy::LOCK && g_copy.frozen) {
        if (ff_music()) copy_reclone();
        else copy_drop();
    } else if (fast && g_copy.mode == Copy::LOCK) {       // held again: the copy has the music alone
        g_copy.mode = Copy::FF;
        g_game_music = 0;
        if (g_copy.ramp >= g_copy.ramp_n) g_copy.music_q12 = 4096;
        g_copy.out_q12 = 4096;
        g_copy.xf_on = false;
        g_copy.fade_wait = true;
        g_copy.acc = g_acc;
        g_copy.line_left = 0;
        copy_ff_start(false);
    } else if (!fast && g_copy.mode == Copy::FF) {      // the release: the copy in step with the game's lines
        g_copy.mode = Copy::LOCK;
        g_copy.fx_in = 0;
        g_copy.buf.clear();
        if (g_copy.skipped) copy_release();
        if (!g_copy.frozen && g_resync == Resync::release) copy_handback();
    } else if (g_copy.mode == Copy::LOCK && g_copy.xf_on && g_copy.tail >= TAIL_LINES) copy_drop();
}

bool g_was_fast;

// TEST (--ff-test): a line at each frame's end where the hold or the copy's state changed: the frame, the game's
// sample and the device WAV's (--wav-device) at that point
void fft_note(u32 frame, bool fast)
{
    static int last = -1;
    int st = (fast ? 1 : 0) | (g_copy.on ? 2 : 0) | (g_copy.mode == Copy::LOCK ? 4 : 0) | (g_copy.frozen ? 8 : 0) |
             (g_copy.xf_on ? 16 : 0) | (int)(g_copy.re_clones & 0xFF) << 5;
    if (st == last) return;
    last = st;
    const char *mode = !g_copy.on ? "none" : g_copy.mode == Copy::FF ? "paced by the device" : "in step";
    printf("sf3pc: --ff-test: after frame %u: %s, copy %s%s%s, game sample %llu, device sample %llu\n", frame,
           fast ? "held" : "not held", mode, g_copy.on && g_copy.frozen ? " onto the game's sound" : "",
           g_copy.on && g_copy.xf_on ? " crossing over" : "", (unsigned long long)g_scsp->samples(),
           (unsigned long long)g_dev_wav.frames);
}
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
        if (g_fft_k) fft_note(frame, fast);
        return;
    }
    u32 frames = (u32)(g_buf.size() / 2);
    s16 *p = g_buf.data();
    bool music = g_ff == Ff::music && (g_fft_k || (g_audio && !g_pace));      // (ff_music, but the sound CPU)
    master_apply(p, frames);
    peak_take(p, frames);
    wav_frame(p, frames);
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
    if (g_fft_k) fft_note(frame, fast);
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
    if (g_copy.made)
        printf("sf3pc: fast forward's music copy while held: %llu commands not taken (%llu song starts, %llu jingle "
               "starts), %llu jingles faded out at a hold's start, %llu jingle ends dropped after; releases onto the "
               "game's song %llu, onto another (crossed over at once) %llu, held again meanwhile %llu; at the clone "
               "%llu effect players and %llu streams stopped; lines with an effect's or stream's slot sounding in the "
               "copy %llu (the last at its sample %llu)\n", (unsigned long long)g_copy.held_skipped,
               (unsigned long long)g_copy.songs_kept, (unsigned long long)g_copy.jingles,
               (unsigned long long)g_copy.j_faded, (unsigned long long)g_copy.j_dropped,
               (unsigned long long)g_copy.rel_same, (unsigned long long)g_copy.rel_xfade,
               (unsigned long long)g_copy.re_clones, (unsigned long long)g_copy.fx_players,
               (unsigned long long)g_copy.fx_streams, (unsigned long long)g_copy.fx_lines,
               (unsigned long long)g_copy.fx_last);
    if (g_fft_k)
        printf("sf3pc: --ff-test (synthetic) frames %u-%u (and %u-%u) at %ux, fast forward %s, latency %u ms, "
               "volumes %d %d %d %d %d (master music sfx voice films): the simulated device played %.0f samples, "
               "%llu gaps (%llu samples), %llu dropped, %u fills with silence\n", g_fft_from, g_fft_to, g_fft_from2,
               g_fft_to2, g_fft_k,
               g_ff == Ff::music ? "music" : "drop", g_latency_ms, g_vol[MASTER], g_vol[MUSIC], g_vol[EFFECTS],
               g_vol[VOICE], g_vol[FILMS], g_sim_drained, (unsigned long long)g_sim_under,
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

// (PC saves, p0/src/snapshot.cpp) the sound chip (its host hook cleared: none in play), what drives it, the sample clock,
// the main CPU's sound interrupt, the music level and the players' groups; the 68000 driver's data region and status
// (its sound RAM is the Saturn's memory, its stack empty between passes); the fast-forward copy is dropped on a load
void sound_snap(SnapIO &io)
{
    static_assert(std::is_trivially_copyable<scsp::Scsp>::value, "the sound chip is saved as bytes");
    bool have = g_scsp != nullptr;
    io.v(have);
    if (have != (g_scsp != nullptr)) { io.bad = true; return; }
    if (g_scsp) io.raw((void *)g_scsp, sizeof *g_scsp);
    io.v(g_timer_a); io.v(g_timer_b); io.v(g_cpu); io.v(g_acc); io.v(g_main_irq); io.v(g_game_music);
    io.arr(g_pl_id); io.arr(g_pl_grp); io.v(g_pl_ctx); io.v(g_emb_p0);
    drv::State s;
    drv::state_get(s);
    bool drv = s.data != nullptr;
    io.v(drv);
    if (drv) { io.raw(s.data, drv::DATA_SIZE); io.v(s.sr); io.v(s.ssp); }
    if (io.loading) {
        if (drv) drv::state_set(s);
        g_buf.clear();
        copy_drop();
    }
}
