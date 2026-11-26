// SF3PC SCU DSP: speed. A synthetic program of the game programs' kind (multiply-accumulate loops over data RAM,
// DMA in and out of work RAM-H) run many times; optionally a program file (raw big-endian words, e.g. extracted
// locally from the player's own 1ST.BIN) at program address 0.
//
//   scu_dsp_bench [PROGRAM.bin [START]]
#include "../scu_dsp.h"
#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <vector>

using namespace scudsp;

struct RamBus : Bus {
    std::vector<u8> m = std::vector<u8>(0x100000);
    u32 rd32(u32 a) override { a &= 0xFFFFC; return (u32)m[a] << 24 | m[a + 1] << 16 | m[a + 2] << 8 | m[a + 3]; }
    void wr32(u32 a, u32 v) override { a &= 0xFFFFC; m[a] = (u8)(v >> 24); m[a + 1] = (u8)(v >> 16); m[a + 2] = (u8)(v >> 8); m[a + 3] = (u8)v; }
    void wr16(u32 a, u16 v) override { a &= 0xFFFFE; m[a] = (u8)(v >> 8); m[a + 1] = (u8)v; }
};

int main(int argc, char **argv)
{
    RamBus bus;
    Dsp d(&bus);
    for (int i = 0; i < 256; i++) d.prog[i] = 0xF0000000;
    u8 start = 0;
    if (argc > 1) {
        FILE *f = fopen(argv[1], "rb");
        if (!f) { perror(argv[1]); return 2; }
        for (int i = 0; i < 256; i++) {
            u8 b[4];
            if (fread(b, 1, 4, f) != 4) break;
            d.prog[i] = (u32)b[0] << 24 | b[1] << 16 | b[2] << 8 | b[3];
        }
        fclose(f);
        if (argc > 2) start = (u8)strtoul(argv[2], nullptr, 0);
    } else {
        const u32 p[] = {
            0x00001C00, 0x00001D00, 0x00001E00, 0x9B000000 | 0x18000,   // CT0-2 = 0; MVI #0x18000,RA0 (0x00060000)
            0xC0010040,                                                 // DMA2 D0,MC0,64
            0xD3400005, 0x00000000,                                     // JMP T0,5; NOP
            0x00001A3E, 0x00001B09,                                     // MOV 62,LOP; MOV 9,TOP
            0x02494000,                                                 // MOV MC0,X; MOV MC1,Y   (loop at 9)
            0x1B641000,                                                 // AD2; MOV MC2,X; MOV MUL,P; MOV ALU,A
            0x0C043209,                                                 // XOR; MOV ALU,A; MOV ALL,MC2
            0xE0000000, 0x21841401,                                     // BTM; SR; MOV M0,P; MOV ALU,A; MOV 1,RX
            0x00001E00, 0x9F000000 | 0x18100,                           // MOV 0,CT2; MVI #0x18100,WA0
            0xC0011240,                                                 // DMA2 MC2,D0,64
            0xD3400011, 0x00000000, 0xF8000000,                         // JMP T0,17; NOP; ENDI
        };
        for (size_t i = 0; i < sizeof p / 4; i++) d.prog[i] = p[i];
    }
    for (u32 i = 0; i < 0x40000; i += 4) bus.wr32(i, i * 2654435761u);
    const int runs = 20000;
    auto t0 = std::chrono::steady_clock::now();
    u64 cycles = 0;
    for (int r = 0; r < runs; r++) {
        d.write_ppaf(0x8000 | start);
        d.write_ppaf(0x10000);
        cycles += d.run_to_end(1000000);
    }
    double s = std::chrono::duration<double>(std::chrono::steady_clock::now() - t0).count();
    printf("%d runs, %llu instructions (%.0f per run), %.3f s: %.1f M instructions/s (the DSP's own rate: 14.3 M/s)\n",
           runs, (unsigned long long)d.instructions, (double)cycles / runs, s, d.instructions / s / 1e6);
    return 0;
}
