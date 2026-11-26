// SF3PC SCU DSP: the platform glue (scu_dsp_platform.cpp) built against a stub platform, and driven the way 1ST's
// DSP job system drives the port (s1st_dsp_reset, s1st_dsp_run with the loader at 0xFC, the end interrupt, the PPAF
// read in s1st_dsp_irq). Checks that the glue compiles against p0/src/sat.h and that its two modes work.
#include "../scu_dsp_platform.h"
#include "../scu_dsp.h"
#include "sat.h"
#include <cstdio>
#include <cstring>

static u8 g_wramh[0x100000];
u32 g_frames;                                    // the platform's frame count (sat.h), for the run log
static int g_irq, g_code;

u32 bus_rd32(u32 a)
{
    if (a - 0x06000000 < 0x100000) { u8 *p = g_wramh + (a - 0x06000000); return (u32)p[0] << 24 | p[1] << 16 | p[2] << 8 | p[3]; }
    return 0;
}
void bus_wr32(u32 a, u32 v)
{
    if (a - 0x06000000 < 0x100000) { u8 *p = g_wramh + (a - 0x06000000); p[0] = (u8)(v >> 24); p[1] = (u8)(v >> 16); p[2] = (u8)(v >> 8); p[3] = (u8)v; }
}
void bus_wr16(u32 a, u16 v)
{
    if (a - 0x06000000 < 0x100000) { u8 *p = g_wramh + (a - 0x06000000); p[0] = (u8)(v >> 8); p[1] = (u8)v; }
}
void irq_scu(int bit) { if (bit == 5) g_irq++; }
void code_written(u32, u32) { g_code++; }

static void put32(u32 a, u32 v) { bus_wr32(a, v); }

static int fails;
#define CHECK(c) do { if (!(c)) { printf("FAIL %s:%d %s\n", __FILE__, __LINE__, #c); fails++; } } while (0)

static void job(int clocked)
{
    scu_dsp_reset();
    scu_dsp_set_clocked(clocked);
    g_irq = 0;
    // s1st_dsp_reset: stop, program RAM filled with END, data RAM cleared
    scu_dsp_write(0x80, 0);
    for (int i = 0; i < 256; i++) scu_dsp_write(0x84, 0xF0000000);
    for (int i = 0; i < 256; i++) { scu_dsp_write(0x88, i); scu_dsp_write(0x8C, 0); }
    // a program in work RAM: M0[0] = M0[1] + M0[2] written to 0x060C0100; ENDI
    const u32 prog = 0x060C0000;
    const u32 words[] = {
        0x00001C01,             // MOV 1,CT0
        0x00061C02,             // MOV M0,A; MOV 2,CT0
        0x01800000,             // MOV M0,P
        0x10041C00,             // ADD; MOV ALU,A; MOV 0,CT0
        0x00003009,             // MOV ALL,MC0
        0x00001C00,             // MOV 0,CT0
        0x9D830040,             // MVI #(0x060C0100 >> 2),WA0 (25 bits signed: 0xFF830040; the bus takes 27 bits)
        0xC0011001,             // DMA2 MC0,D0,1
        0xD3400008,             // JMP T0,8
        0x00000000,
        0xF8000000,             // ENDI
    };
    for (u32 i = 0; i < sizeof words / 4; i++) put32(prog + 4 * i, words[i]);
    // the job's parameters, then s1st_dsp_run: data RAM 62 = the program / 4, 63 = its length; the loader at 0xFC
    scu_dsp_write(0x88, 1); scu_dsp_write(0x8C, 1234); scu_dsp_write(0x8C, 4321);
    scu_dsp_write(0x88, 62); scu_dsp_write(0x8C, prog >> 2); scu_dsp_write(0x8C, sizeof words / 4);
    // a loader of the manual's kind (section 4.4 "loading programs with DMA"), assembled here field by field:
    // MOV 62,CT0 (D1 immediate to CT0); MOV MC0,RA0 (D1 move); DMA2 D0,PRG,M0 (count from M0); MVI #0,PC
    const u32 loader[] = {1u << 12 | 12u << 8 | 62, 3u << 12 | 6u << 8 | 4, 0xC0000000u | 2u << 15 | 1u << 13 | 4u << 8 | 0,
                          0x80000000u | 12u << 26 | 0};
    scu_dsp_write(0x80, 0xFC | 0x8000);
    for (u32 w : loader) scu_dsp_write(0x84, w);
    scu_dsp_write(0x80, 0xFC | 0x8000);          // s1st_dsp_start
    scu_dsp_write(0x80, 0x10000);
    if (clocked) {
        CHECK(g_irq == 0);
        for (int i = 0; i < 100 && !g_irq; i++) scu_dsp_clock(10);
    }
    CHECK(g_irq == 1);
    u32 ppaf = scu_dsp_read(0x80);               // s1st_dsp_irq's read: E set, stopped, PC past the ENDI's next word
    CHECK((ppaf & 0x10000) == 0);
    CHECK((ppaf & 0x40000) != 0);
    CHECK((ppaf & 0xFF) == 12);
    CHECK((scu_dsp_read(0x80) & 0x40000) == 0);  // E cleared by the read
    CHECK(bus_rd32(0x060C0100) == 5555);
    scu_dsp_write(0x88, 0);
    CHECK(scu_dsp_read(0x8C) == 5555);
    printf("glue %s mode: PPAF %08X, result %u, irq %d, code invalidations %d\n", clocked ? "clocked" : "immediate",
           ppaf, bus_rd32(0x060C0100), g_irq, g_code);
}

int main()
{
    job(0);
    job(1);
    CHECK(scu_dsp_runs() == 2);                  // counted over the process (both modes ran one program)
    printf(fails ? "glue_check: %d failures\n" : "glue_check: ok\n", fails);
    return fails != 0;
}
