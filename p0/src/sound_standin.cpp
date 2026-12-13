// The silent stand-in for the 68000 sound driver's side of the host interface: since P3 the fallback only, for a
// sound CPU program that isn't the driver the native C is (runtime/audio/sound.cpp decides at SNDON; the driver's own
// C, SF3Sync decomp/drv68k, runs natively over the SCSP model otherwise). No sound is made.
//
// The SH-2 side (1ST's sound library, 1st_sound.c; X009/X039/X049's pollers) sends a command by writing a 16-byte slot
// of the driver's queue in sound RAM (the driver's header at +0x404 gives its place, 0x700): the parameters from +2,
// then the command word at +0, high byte the command. The driver clears the command word when it takes the command;
// the library waits for that in two places (sl_wait_taken: command 0x08 at the start-up, twice) and command 0x89 (the
// hardware check) waits for the driver's result word at +0x418 (0x8000: passed). Every other command is sent and not
// waited for, but the queue's seven slots fill up if nothing takes them.
//
// While the sound CPU runs (SMPC SNDON, after the library copied the driver to sound RAM), the stand-in takes every
// command in the queue at each display line (the driver polls its queue all the time; on the Saturn a command is taken
// well within a line or two): the command word cleared, 0x8000 for 0x89.
//
// The PCM streams (commands 0x85 start, 0x86 stop: drv68k lv0_a.c cmd_stream_start) are kept in time, because the
// movie library paces its pictures by them: a stream plays its ring buffer in sound RAM (+2,+3 the address / 16, +4,+5
// the size in samples, looping) at its pitch (+6,+7: the SCSP's octave and fraction, 44.1 kHz at 0), and every 8 of the
// driver's timer-B ticks (88 samples each) the driver reads the stream slot's play position through the SCSP's monitor
// (CA: the position in 4096-sample units, 4 bits) into the stream's byte at queue + 0xA0 + 2n (stream_levels_report /
// stream_level_poll), where X009's mv_snd_poll sees it move. The stand-in counts the samples on the master's clock and
// writes the same bytes at the same rate.
#include "sat.h"
#include "snapshot.h"
#include <cstdio>
#include <cstdlib>

static bool g_sound_on;
static u64 g_taken;
static u32 g_taken_by_cmd[256];
static const u64 MASTER_HZ = 26846588;                   // the master's clock as the scheduler counts it (1707 x 263 x 59.8)
static const u32 POLL_SAMPLES = 8 * 88;                  // the driver's level poll: every 8 timer-B ticks

struct Stream { bool on; u32 size; u32 step16; u64 pos16; };   // pos16: samples played, 16.16 fixed point
static Stream g_st[8];
static u64 g_sample_acc;                                 // master cycles x 44100 not yet a sample
static u32 g_poll_samples;

void standin_power(bool on) { g_sound_on = on; }

// the SCSP's pitch word (OCT bits 14-11, signed; FNS bits 9-0): the sample step, 16.16 per 44.1 kHz output sample
static u32 pitch_step(u32 w)
{
    s32 oct = (s32)((w >> 11) & 0xF);
    if (oct & 8) oct -= 16;
    u64 base = (u64)(1024 + (w & 0x3FF)) << 16 >> 10;    // 1.0 + FNS/1024 in 16.16
    return (u32)(oct >= 0 ? base << oct : base >> -oct);
}

static void command(u32 q, u32 a, u8 cmd)
{
    if (cmd == 0x89) wr16(0x25A00418, 0x8000);
    if (cmd == 0x08) {                                    // area select (drv68k area_activate): the current map at
        const u32 RAM = 0x25A00000, MAP = 0x500, LISTS = 0xA000, LISTS_END = 0xB000;   // 0x500 from area n's list
        for (u32 i = 0; i < 256; i++) wr8(RAM + MAP + i, 0);
        u32 a0 = LISTS, n = rd8(a + 2);
        if (n) {
            n--;
            for (;;) {
                if (rd8(RAM + a0) & 0x80) { a0 += 1; if (n-- == 0) break; }
                else { a0 += 8; if (a0 > LISTS_END) { wr8(RAM + 0x423, rd8(RAM + 0x423) | 2); return; } }
            }
        }
        for (u32 i = 0; i < 256; i++) wr8(RAM + MAP + i, rd8(RAM + a0 + i));
    }
    if (cmd == 0x85) {                                    // a PCM stream starts
        u8 b0 = rd8(a + 2);
        Stream &s = g_st[b0 & 7];
        s.on = true;
        s.size = rd16(a + 6);
        s.step16 = pitch_step(rd16(a + 8));
        s.pos16 = 0;
        wr8(q + 0xA0 + 2 * (b0 & 7), 0);
    }
    if (cmd == 0x86) {                                    // and stops
        u8 n = rd8(a + 2) & 7;
        g_st[n].on = false;
        wr8(q + 0xA0 + 2 * n, 0);
    }
}

// a display line went by (sound.cpp, from sched.cpp): the queue taken, the streams moved on
void standin_line(u32 cycles)
{
    if (!g_sound_on) return;
    u32 q = rd32(0x25A00404);
    if (q == 0 || q + 0xC0 > 0x80000) return;            // no driver header yet
    q += 0x25A00000;
    for (u32 s = 0; s < 7; s++) {
        u32 a = q + 16 * s;
        u8 cmd = rd8(a);
        if (!cmd) continue;
        command(q, a, cmd);
        wr16(a, 0);
        g_taken++;
        g_taken_by_cmd[cmd]++;
    }
    g_sample_acc += (u64)cycles * 44100;
    u32 n = (u32)(g_sample_acc / MASTER_HZ);
    g_sample_acc %= MASTER_HZ;
    for (Stream &s : g_st)
        if (s.on && s.size) s.pos16 = (s.pos16 + (u64)s.step16 * n) % ((u64)s.size << 16);
    g_poll_samples += n;
    if (g_poll_samples >= POLL_SAMPLES) {
        g_poll_samples %= POLL_SAMPLES;
        for (u32 i = 0; i < 8; i++)
            if (g_st[i].on) wr8(q + 0xA0 + 2 * i, (u8)((g_st[i].pos16 >> 16 >> 12) & 0xF));
    }
}

void standin_report(void)
{
    if (!g_taken) return;
    printf("sf3pc: sound driver stand-in: %llu commands taken (", (unsigned long long)g_taken);
    for (int c = 0; c < 256; c++)
        if (g_taken_by_cmd[c]) printf(" %02X:%u", c, g_taken_by_cmd[c]);
    printf(" )\n");
}

// (PC saves, snapshot.cpp) the stand-in's streams and its sample clock
void standin_snap(SnapIO &io)
{
    io.v(g_sound_on); io.v(g_taken); io.arr(g_st); io.v(g_sample_acc); io.v(g_poll_samples);
}
