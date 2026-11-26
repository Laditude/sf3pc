// SF3PC: the SCSP model's self-test (no game data): the parts the reference comparisons don't reach, or that the
// runtime leans on: timers and the sound CPU's interrupt level, stopping a render at an interrupt, the registers'
// read-back, DMA, the slot monitor, the V-blank sample count, a level measured against the reference, determinism.
//
//     scsp_selftest            (exit status 0: all pass)
#include "scsp.h"
#include "sat.h"
#include <cstdio>
#include <cstring>

using namespace scsp;

static int fails = 0;
#define CHECK(c, ...) do { if (!(c)) { fails++; printf("FAIL %s:%d: ", __FILE__, __LINE__); printf(__VA_ARGS__); printf("\n"); } } while (0)

static const u32 RAM = 0x25A00000;

static void put_dc(u32 at, s16 v, int n) { for (int i = 0; i < n; i++) wr16(RAM + at + 2 * i, (u16)v); }

// a slot playing a 16-bit loop of n samples at sound RAM `at` (AR 31, TL tl, full direct level, centre)
static void slot_setup(Scsp &c, int s, u32 at, int n, int tl)
{
    u32 b = s * 0x20;
    c.write16(b + 0x00, (u16)(0x0020 | ((at >> 16) & 15)));    // normal loop, 16-bit
    c.write16(b + 0x02, (u16)at);
    c.write16(b + 0x04, 0);
    c.write16(b + 0x06, (u16)n);
    c.write16(b + 0x08, 0x001F);
    c.write16(b + 0x0A, 0x3C1F);                                 // KRS off, RR 31
    c.write16(b + 0x0C, (u16)tl);
    c.write16(b + 0x10, 0);
    c.write16(b + 0x16, 0xE000);
}

static u64 hash_run(void)
{
    Scsp c;
    c.write16(0x400, 0x020F);
    put_dc(0x10000, 0x4000, 64);
    for (int s = 0; s < 8; s++) {
        slot_setup(c, s, 0x10000, 64, s * 8);
        c.write16(s * 0x20 + 0x10, (u16)((s & 3) << 11 | (s * 97)));
        c.write16(s * 0x20 + 0x12, (u16)(0x4000 | (s & 3) << 8 | 3 << 5 | (s & 3) << 3 | 2));   // both LFOs
    }
    for (int s = 0; s < 8; s++) c.write16(s * 0x20, (u16)(c.read16(s * 0x20) | 0x0800));
    c.write16(0, (u16)(c.read16(0) | 0x1000));
    u64 h = 1469598103934665603ull;
    s16 buf[2 * 4410];
    c.render(buf, 4410);
    for (s16 x : buf) { h ^= (u16)x; h *= 1099511628211ull; }
    return h;
}

int main()
{
    char why[256];
    if (!mem_init(why, sizeof why)) { printf("memory: %s\n", why); return 1; }

    // level: a constant 0x4000 at TL 0, full level, centre, MVOL 15 comes out as 13716 (the reference's 13714 in the
    // unit cases has three stopped slots with SBCTL's sign bit adding -1 each)
    {
        Scsp c;
        c.write16(0x400, 0x020F);
        put_dc(0x10000, 0x4000, 64);
        slot_setup(c, 1, 0x10000, 64, 0);
        c.write16(0x20, 0x0821);
        c.write16(0x20, 0x1821);
        s16 buf[2 * 64];
        c.render(buf, 64);
        CHECK(buf[2 * 40] == 13716 && buf[2 * 40 + 1] == 13716, "level %d %d", buf[80], buf[81]);
        // (DL 0: decay 1 goes straight on as decay 2)
        CHECK(c.slot_view(1).active && c.slot_view(1).phase == 2, "slot 1 phase %d", c.slot_view(1).phase);
        // the monitor: MSLC 1, its envelope phase in bits 6-5
        c.write16(0x408, 1 << 11);
        CHECK(((c.read16(0x408) >> 5) & 3) == 2, "monitor %04X", c.read16(0x408));
        // key off: released, then stopped
        c.write16(0x20, 0x1021);
        c.render(buf, 64);
        c.render(buf, 64);
        c.render(buf, 64);
        c.render(buf, 64);
        CHECK(!c.slot_view(1).active, "slot 1 still active after the release");
        CHECK(buf[2 * 63] == 0, "silence %d", buf[126]);
    }

    // registers read back; KYONEX reads 0
    {
        Scsp c;
        c.write16(0x22, 0x1234);
        c.write8(0x2D, 0x56);
        CHECK(c.read16(0x22) == 0x1234 && c.read8(0x2D) == 0x56, "read-back %04X %02X", c.read16(0x22), c.read8(0x2D));
        c.write16(0x20, 0x1000);
        CHECK(!(c.read16(0x20) & 0x1000), "KYONEX read back");
        c.write32(0x40, 0x0021ABCD);
        CHECK(c.read32(0x40) == 0x0021ABCD, "long %08X", c.read32(0x40));
        CHECK(c.read16(0x404) & 0x0800, "MIDI out empty flag");
    }

    // timer B as the driver sets it (0x01D4: 88 samples) at level 2 (SCILV1 bit 7), render stopping at it
    {
        Scsp c;
        c.write16(0x426, 0x80);
        c.write16(0x41E, 0x0080);
        c.write16(0x41A, 0x01D4);
        s16 buf[2 * 200];
        u32 n = c.render(buf, 200, true);
        CHECK(n == 88, "timer B after %u samples", n);
        CHECK(c.sound_irq_level() == 2, "level %d", c.sound_irq_level());
        c.write16(0x422, 0x0080);                                  // reset by SCIRE
        CHECK(c.sound_irq_level() == 0, "level after SCIRE %d", c.sound_irq_level());
        c.write16(0x41A, 0x01D4);
        n = c.render(buf, 200, true);
        CHECK(n == 88, "timer B again after %u samples", n);
        // timer A polled (not enabled): pending bit 6 after (256 - 0x4E) << 0 = 178 samples
        Scsp d;
        d.write16(0x418, 0x004E);
        s16 b2[2 * 178];
        d.render(b2, 177);
        CHECK(!(d.read16(0x420) & 0x40), "timer A early");
        d.render(b2, 1);
        CHECK(d.read16(0x420) & 0x40, "timer A at 178");
        CHECK(d.sound_irq_level() == 0, "timer A not enabled but level %d", d.sound_irq_level());
        // the CPU's own request, to the main CPU
        d.write16(0x42A, 0x20);
        d.write16(0x42C, 0x20);
        CHECK(d.main_irq(), "main CPU request");
        d.write16(0x42E, 0x20);
        CHECK(!d.main_irq(), "main CPU request reset");
    }

    // DMA: sound RAM to the registers and back, and the gate's zeros
    {
        Scsp c;
        for (int i = 0; i < 16; i++) wr16(RAM + 0x20000 + 2 * i, (u16)(0x1100 + i));
        c.write16(0x412, 0x0000);                                  // DMEA 0x20000
        c.write16(0x414, 0x2000 | 0x3E0);                          // DMEA bits 19-16 = 2, DRGA 0x3E0 (slot 31)
        c.write16(0x416, 0x1000 | 0x16);                           // DEXE, from memory, 0x16 bytes
        CHECK(c.read16(0x3E2) == 0x1101 && c.read16(0x3F4) == 0x110A, "DMA in %04X %04X", c.read16(0x3E2), c.read16(0x3F4));
        CHECK(!(c.read16(0x416) & 0x1000) && (c.read16(0x420) & 0x10), "DMA end");
        c.write16(0x412, 0x1000);                                  // DMEA 0x21000
        c.write16(0x416, 0x3000 | 0x16);                           // to memory
        CHECK(rd16(RAM + 0x21002) == 0x1101, "DMA out %04X", rd16(RAM + 0x21002));
        c.write16(0x416, 0x7000 | 0x16);                           // the gate: zeros
        CHECK(rd16(RAM + 0x21002) == 0, "DMA gate %04X", rd16(RAM + 0x21002));
    }

    // V-blank intervals: 44,100 samples a second at the NTSC field rate
    {
        Scsp c;
        u32 total = 0;
        for (int f = 0; f < 600; f++) total += c.frame_samples();
        double expect = 600 * 44100.0 / 59.8261;
        CHECK(total + 1 >= (u32)expect && total <= (u32)expect + 1, "600 fields %u samples (%.1f)", total, expect);
    }

    // the effect DSP: a slot into MIXS 0 at IMXL 7 (direct send off) through a pass-through program (INPUTS times
    // -4096 into TEMP, B = -TEMP, EFREG 0 = its top 16 bits) and back through slot 0's EFSDL 7 comes out as the direct
    // path would (13716), one sample later than direct; and a delay line through the ring buffer (floating point)
    {
        Scsp c;
        c.write16(0x400, 0x020F);
        put_dc(0x10000, 0x4000, 64);
        slot_setup(c, 1, 0x10000, 64, 0);
        c.write16(0x20 + 0x16, 0x0000);                              // direct send off
        c.write16(0x20 + 0x14, 0x0007);                              // ISEL 0, IMXL 7
        c.write16(0x00 + 0x16, 0x00E0);                              // EFREG 0 back at EFSDL 7, centre
        c.write16(0x402, 0x0020);                                    // the ring: 0x40000, 8K words
        for (u32 i = 0; i < 0x4000; i += 2) wr16(RAM + 0x40000 + i, 0x6000);
        c.write16(0x700, 0x8000);                                    // COEF 0 = -4096
        c.write16(0x780, 0);                                         // MADRS 0: now
        c.write16(0x782, 100);                                       // MADRS 1: 100 samples ago
        const u16 prog[][4] = {
            {0x0000, 0xA800, 0x0002, 0x0000},                       // ACC = MIXS 0 * COEF 0 (ZERO)
            {0x0080, 0x0000, 0x0000, 0x0000},                       // TEMP[0] = -in
            {0x0000, 0x0000, 0x0004, 0x0000},                       // ACC = -TEMP[0] (NEGB)
            {0x0000, 0x0000, 0x1004, 0x0000},                       // EFREG 0 = in; ACC = -TEMP[0] again
            {0x0000, 0x0000, 0x4000, 0x0000},                       // ring[MADRS 0 + MDEC] = in (float)
            {0x0000, 0x0000, 0x2000, 0x0004},                       // read ring[MADRS 1 + MDEC]
            {0x0000, 0x0000, 0x0000, 0x0000},
            {0x0000, 0x0021, 0x0000, 0x0000},                       // MEMS 1 = it
        };
        for (int st = 0; st < 8; st++)
            for (int k = 0; k < 4; k++) c.write16(0x800 + 8 * st + 2 * k, prog[st][k]);
        c.write16(0x20, 0x0821);
        c.write16(0x20, 0x1821);
        s16 buf[2 * 256];
        c.render(buf, 256);
        CHECK(buf[2 * 40] == 13716 && buf[2 * 40 + 1] == 13716, "effect path %d %d", buf[80], buf[81]);
        Scsp d;                                                      // the same note on the direct path
        d.write16(0x400, 0x020F);
        slot_setup(d, 1, 0x10000, 64, 0);
        d.write16(0x20, 0x0821);
        d.write16(0x20, 0x1821);
        s16 dbuf[2 * 256];
        d.render(dbuf, 256);
        int late = 0;
        for (int i = 0; i < 200; i++) late += buf[2 * (i + 1)] != dbuf[2 * i];
        CHECK(late == 0, "the effect path is not the direct one a sample later (%d samples)", late);
        // MEMS 1 (0xE04/0xE06) holds the input of 100 samples ago through the ring's floating point: 16256 << 8
        s32 mems1 = (s32)(c.read16(0xE06) << 8 | (c.read16(0xE04) & 0xFF));
        CHECK(mems1 == (16256 << 8), "delay line %X", (unsigned)mems1);
    }

    // determinism
    CHECK(hash_run() == hash_run(), "two runs differ");

    printf(fails ? "%d checks failed\n" : "all checks passed\n", fails);
    return fails ? 1 : 0;
}
