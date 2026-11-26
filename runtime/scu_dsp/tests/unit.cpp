// SF3PC SCU DSP: unit cases per instruction class, with the expected results written out by hand (from the manual's
// definitions and the rules measured against the reference, README.md). They run without the reference emulator;
// the same behaviours are also checked against Beetle by dsp_cases.py (unit_cases.py, random programs, game states).
#include "../scu_dsp.h"
#include <cstdio>
#include <cstring>
#include <vector>

using namespace scudsp;

// ---- instruction builders (fields as in the manual's chapter 4) ----
enum { M0, M1, M2, M3, MC0, MC1, MC2, MC3 };
enum { D_MC0, D_MC1, D_MC2, D_MC3, D_RX, D_PL, D_RA0, D_WA0, D_LOP = 10, D_TOP, D_CT0, D_CT1, D_CT2, D_CT3 };
enum { S_ALL = 9, S_ALH = 10 };
enum { A_AND = 1, A_OR, A_XOR, A_ADD, A_SUB, A_AD2, A_SR = 8, A_RR, A_SL, A_RL, A_RL8 = 15 };
enum { C_NZ = 0x41, C_NS = 0x42, C_NZS = 0x43, C_NC = 0x44, C_NT0 = 0x48, C_Z = 0x61, C_S = 0x62, C_ZS = 0x63,
       C_C = 0x64, C_T0 = 0x68 };
static u32 ALU(u32 op) { return op << 26; }
static u32 XRX(u32 s) { return 1u << 25 | s << 20; }
static u32 XMUL() { return 2u << 23; }
static u32 XP(u32 s) { return 3u << 23 | s << 20; }
static u32 YRY(u32 s) { return 1u << 19 | s << 14; }
static u32 YCLR() { return 1u << 17; }
static u32 YALU() { return 2u << 17; }
static u32 YA(u32 s) { return 3u << 17 | s << 14; }
static u32 D1I(u32 d, int imm) { return 1u << 12 | d << 8 | ((u32)imm & 0xFF) | (d == D_PL ? 1u << 23 : 0); }
static u32 D1M(u32 d, u32 s) { return 3u << 12 | d << 8 | s | (d == D_PL ? 1u << 23 : 0); }
static u32 MVI(u32 d, int imm) { return 0x80000000u | d << 26 | ((u32)imm & 0x1FFFFFF); }
static u32 MVIC(u32 d, u32 c, int imm) { return 0x80000000u | d << 26 | c << 19 | ((u32)imm & 0x7FFFF); }
static const u32 MVI_PC = 12;
static u32 JMP(u32 t, u32 c = 0) { return 0xD0000000u | c << 19 | (t & 0xFF); }
static const u32 BTM = 0xE0000000u, LPS = 0xE8000000u, END = 0xF0000000u, ENDI = 0xF8000000u, NOP = 0;
static u32 ADDF(int add) { static const int t[] = {0, 1, 2, 4, 8, 16, 32, 64}; for (u32 i = 0; i < 8; i++) if (t[i] == add) return i << 15; return 0; }
static u32 DMA_RD(u32 ram, int n, int add = 2, bool hold = false) { return 0xC0000000u | ADDF(add) | (hold ? 1u << 14 : 0) | ram << 8 | ((u32)n & 0xFF); }
static u32 DMA_RDC(u32 ram, u32 s, int add = 2) { return 0xC0000000u | ADDF(add) | 1u << 13 | ram << 8 | s; }
static u32 DMA_WR(u32 ram, int n, int add = 2, bool hold = false) { return 0xC0001000u | ADDF(add) | (hold ? 1u << 14 : 0) | ram << 8 | ((u32)n & 0xFF); }
static const u32 PRG = 4;

// ---- a bus over three regions ----
struct MemBus : Bus {
    std::vector<u8> wramh = std::vector<u8>(0x100000), cart = std::vector<u8>(0x400000), vdp1 = std::vector<u8>(0x80000);
    u8 *at(u32 a)
    {
        if (a >= 0x06000000) return &wramh[a & 0xFFFFF];
        if (a >= 0x02400000 && a < 0x02800000) return &cart[a - 0x02400000];
        if (a >= 0x05C00000 && a < 0x05C80000) return &vdp1[a - 0x05C00000];
        return nullptr;
    }
    u32 rd32(u32 a) override { u8 *p = at(a); return p ? (u32)p[0] << 24 | p[1] << 16 | p[2] << 8 | p[3] : 0; }
    void wr32(u32 a, u32 v) override { if (u8 *p = at(a)) { p[0] = (u8)(v >> 24); p[1] = (u8)(v >> 16); p[2] = (u8)(v >> 8); p[3] = (u8)v; } }
    void wr16(u32 a, u16 v) override { if (u8 *p = at(a)) { p[0] = (u8)(v >> 8); p[1] = (u8)v; } }
    u32 r32(u32 a) { return rd32(a); }
};

static int g_fails, g_checks, g_irq;
#define CHECK(c) do { g_checks++; if (!(c)) { printf("FAIL %s:%d: %s\n", __FILE__, __LINE__, #c); g_fails++; } } while (0)
#define EQ(x, y) do { g_checks++; unsigned long long _x = (x), _y = (y); if (_x != _y) { printf("FAIL %s:%d: %s = %llX, want %llX\n", __FILE__, __LINE__, #x, _x, _y); g_fails++; } } while (0)

static MemBus *g_bus;
static void irq(void *) { g_irq++; }

// a DSP with the program at 0 (END after it), started at 0
static Dsp mk(std::vector<u32> prog, u64 a = 0, u64 p = 0)
{
    Dsp d(g_bus);
    for (int i = 0; i < 256; i++) d.prog[i] = END;
    for (size_t i = 0; i < prog.size(); i++) d.prog[i] = prog[i];
    d.a = a & M48; d.p = p & M48;
    d.on_end_irq = irq;
    return d;
}
static void go(Dsp &d, u8 at = 0) { d.write_ppaf(0x8000 | at); d.write_ppaf(0x10000); d.run_to_end(100000); }

static void alu_cases()
{
    const u64 A0 = 0x123489ABCDEFull, P0 = 0x567811111111ull;
    struct { u32 op; u32 acl; bool s, z, c; } t[] = {
        {A_AND, 0x01010101, 0, 0, 0}, {A_OR, 0x99BBDDFF, 1, 0, 0}, {A_XOR, 0x98BADCFE, 1, 0, 0},
        {A_ADD, 0x9ABCDF00, 1, 0, 0}, {A_SUB, 0x789ABCDE, 0, 0, 0}, {A_SR, 0xC4D5E6F7, 1, 0, 1},
        {A_RR, 0xC4D5E6F7, 1, 0, 1}, {A_SL, 0x13579BDE, 0, 0, 1}, {A_RL, 0x13579BDF, 0, 0, 1},
        {A_RL8, 0xABCDEF89, 1, 0, 1},
    };
    for (auto &c : t) {
        Dsp d = mk({ALU(c.op) | YALU() | D1M(D_MC0, S_ALL), D1M(D_MC0, S_ALH)}, A0, P0);
        go(d);
        EQ(d.a, 0x123400000000ull | c.acl);                    // 32-bit operations keep ACH
        EQ(d.data[0][0], c.acl);                               // ALL: this instruction's result
        EQ(d.data[0][1], 0x12340000u | c.acl >> 16);           // ALH: ACH : ALL's top half (A passes through a NOP)
        EQ(d.fs, c.s); EQ(d.fz, c.z); EQ(d.fc, c.c);
    }
    {   // SUB sets V (negative - positive = positive), and V stays (sticky) until the port is read
        Dsp d = mk({ALU(A_SUB), ALU(A_AND)}, A0, P0);
        go(d);
        CHECK(d.fv);
        CHECK(d.read_ppaf() & 1u << 19);
        CHECK(!d.fv);
    }
    {   // C is the borrow of SUB, the carry of ADD; Z, S
        Dsp d = mk({ALU(A_SUB)}, 5, 6); go(d); CHECK(d.fc && d.fs && !d.fz);
        Dsp e = mk({ALU(A_SUB)}, 6, 6); go(e); CHECK(!e.fc && e.fz);
        Dsp f = mk({ALU(A_ADD)}, 0xFFFFFFFF, 1); go(f); CHECK(f.fc && f.fz && !f.fv);
        Dsp g = mk({ALU(A_ADD)}, 0x7FFFFFFF, 1); go(g); CHECK(!g.fc && g.fv && g.fs);
    }
    {   // AD2: 48 bits, its carry and overflow at bit 47
        Dsp d = mk({ALU(A_AD2) | YALU()}, A0, P0); go(d); EQ(d.a, 0x68AC9ABCDF00ull); CHECK(!d.fs);
        Dsp e = mk({ALU(A_AD2)}, 0xFFFFFFFFFFFFull, 1); go(e); CHECK(e.fc && e.fz);
        Dsp f = mk({ALU(A_AD2)}, 0x7FFFFFFFFFFFull, 1); go(f); CHECK(f.fv && f.fs && !f.fc);
        Dsp g = mk({ALU(A_AD2)}, 0x0000FFFFFFFFull, 1); go(g); CHECK(!g.fc);
    }
    {   // logic operations clear C; NOP leaves the flags
        Dsp d = mk({ALU(A_AND)}, A0, P0); d.fc = true; go(d); CHECK(!d.fc);
        Dsp e = mk({NOP}); e.fc = e.fz = e.fs = true; go(e); CHECK(e.fc && e.fz && e.fs);
    }
}

static void bus_cases()
{
    auto fill = [](Dsp &d) { for (int b = 0; b < 4; b++) for (int i = 0; i < 64; i++) d.data[b][i] = (u32)(b + 1) << 28 | i; };
    {   // sign extension: A and P from data RAM, PL from D1 and MVI
        Dsp d = mk({YA(M0) | XP(M1)}); fill(d); d.data[0][0] = 0x80000000; go(d);
        EQ(d.a, 0xFFFF80000000ull); EQ(d.p, 0x000020000000ull);
        Dsp e = mk({D1I(D_PL, -5)}); go(e); EQ(e.p, 0xFFFFFFFFFFFBull);
        Dsp f = mk({MVI(D_PL, -5), D1I(D_RX, -3)}); go(f); EQ(f.p, 0xFFFFFFFFFFFBull); EQ(f.rx, 0xFFFFFFFDu);
        Dsp c = mk({YCLR()}, 0x123456789ABCull); go(c); EQ(c.a, 0);
        Dsp g = mk({MVI(D_MC0, -1), D1I(D_LOP, -1), D1I(D_TOP, -1), D1I(D_CT3, -1)}); go(g);
        EQ(g.data[0][0], 0xFFFFFFFFu); EQ(g.lop, 0xFFF); EQ(g.top, 0xFF); EQ(g.ct[3], 63);
    }
    {   // the multiplier: RX x RY as at the instruction's start, signed, the low 48 bits
        Dsp d = mk({XRX(M0) | YRY(M1), XMUL() | XRX(M2), XMUL()});
        for (int i = 0; i < 64; i++) { d.data[0][i] = 3; d.data[1][i] = 5; d.data[2][i] = 7; }
        go(d); EQ(d.p, 35);
        Dsp e = mk({XMUL()}); e.rx = 0xFFFFFFFE; e.ry = 0x7FFFFFFF; go(e); EQ(e.p, 0xFFFF00000002ull);
    }
    {   // the ALU takes A and P from before the moves of its own instruction
        Dsp d = mk({ALU(A_ADD) | XP(M0) | YA(M1)}, 0x123489ABCDEFull, 0x567811111111ull); fill(d); go(d);
        EQ(d.a, 0x20000000); EQ(d.p, 0x10000000); CHECK(d.fs);
    }
    {   // two reads of one RAM: one address, one count; a D1 write into a RAM read by X/Y is dropped
        Dsp d = mk({XRX(MC0) | YRY(MC0)}); fill(d); go(d); EQ(d.rx, 0x10000000); EQ(d.ry, 0x10000000); EQ(d.ct[0], 1);
        Dsp e = mk({YRY(MC2) | D1M(D_MC1, MC2)}); fill(e); go(e); EQ(e.ct[2], 1); EQ(e.data[1][0], 0x30000000u); EQ(e.ct[1], 1);
        Dsp f = mk({XRX(M0) | D1I(D_MC0, 7)}); fill(f); go(f); EQ(f.data[0][0], 0x10000000u); EQ(f.ct[0], 0);
        Dsp g = mk({XRX(MC1) | D1I(D_MC0, 7)}); fill(g); go(g); EQ(g.data[0][0], 7); EQ(g.ct[0], 1); EQ(g.ct[1], 1);
        Dsp h = mk({D1M(D_MC1, MC1)}); fill(h); h.ct[1] = 1; h.data[1][1] = 0xAA; go(h); EQ(h.ct[1], 1); EQ(h.data[1][1], 0xAA);
        Dsp i = mk({XRX(MC0) | YRY(M0) | D1I(D_CT0, 9)}); fill(i); go(i); EQ(i.ct[0], 9);
        Dsp j = mk({XRX(M1) | D1I(D_RX, 9), XP(M1) | D1I(D_PL, 9)}); fill(j); go(j); EQ(j.rx, 9); EQ(j.p, 9);
        Dsp k = mk({XRX(MC0), D1I(D_MC0, 9)}); fill(k); k.ct[0] = 63; go(k); EQ(k.rx, 0x1000003Fu); EQ(k.data[0][0], 9); EQ(k.ct[0], 1);
        Dsp l = mk({ALU(A_AD2) | D1M(D_CT1, S_ALH)}, 0x12345678, 0x10000); go(l); EQ(l.ct[1], 0x35);
    }
}

static void flow_cases()
{
    auto mark = [](int k) { return D1I(D_MC0, k); };
    {   // the delay slot; a jump in a delay slot runs the first target's word, then goes to the second
        Dsp d = mk({mark(1), JMP(4), mark(2), mark(3), mark(4)}); go(d);
        EQ(d.ct[0], 3); EQ(d.data[0][0], 1); EQ(d.data[0][1], 2); EQ(d.data[0][2], 4); EQ(d.pc, 7);
        Dsp e = mk({mark(1), JMP(5), JMP(7), mark(3), mark(4), mark(5), mark(6), mark(7)}); go(e);
        EQ(e.data[0][1], 5); EQ(e.data[0][2], 7); EQ(e.ct[0], 3);
    }
    {   // conditions
        struct { u32 c; bool z, s, cf; bool taken; } t[] = {
            {C_Z, 1, 0, 0, 1}, {C_Z, 0, 0, 0, 0}, {C_NZ, 0, 0, 0, 1}, {C_NZS, 0, 0, 0, 1}, {C_NZS, 0, 1, 0, 0},
            {C_ZS, 0, 1, 0, 1}, {C_ZS, 0, 0, 0, 0}, {C_C, 0, 0, 1, 1}, {C_NC, 0, 0, 1, 0}, {C_S, 0, 1, 0, 1},
            {C_NS, 0, 1, 0, 0}, {C_T0, 0, 0, 0, 0}, {C_NT0, 0, 0, 0, 1},
        };
        for (auto &c : t) {
            Dsp d = mk({JMP(3, c.c), mark(1), mark(2), mark(3)}); d.fz = c.z; d.fs = c.s; d.fc = c.cf; go(d);
            EQ(d.ct[0], c.taken ? 2 : 3);
        }
        Dsp d = mk({ALU(A_SUB), JMP(4, C_S), mark(2), mark(3), mark(4)}, 0, 1); go(d); EQ(d.ct[0], 2);   // flags at once
    }
    {   // BTM: back to TOP while LOP != 0, LOP counting down every time (0 -> 0xFFF)
        Dsp d = mk({D1I(D_LOP, 2), D1I(D_TOP, 2), mark(1), BTM, mark(9)}); go(d); EQ(d.ct[0], 6); EQ(d.lop, 0xFFF);
        Dsp e = mk({D1I(D_LOP, 0), D1I(D_TOP, 2), mark(1), BTM, mark(9)}); go(e); EQ(e.ct[0], 2); EQ(e.lop, 0xFFF);
        // LPS: the next word LOP + 1 times
        for (int n = 0; n < 4; n++) { Dsp f = mk({D1I(D_LOP, n), LPS, mark(1), mark(9)}); go(f); EQ(f.ct[0], n + 2); EQ(f.lop, 0xFFF); }
        Dsp g = mk({D1I(D_LOP, 1), LPS, JMP(5), mark(3), END, mark(5)}); go(g); EQ(g.ct[0], 2);   // a repeated jump
    }
    {   // MVI to PC: a call, TOP = the delay slot's address; conditional; END: the fetched word is not run
        Dsp d = mk({mark(1), MVI(MVI_PC, 5), mark(2), mark(3), END, mark(6)}); go(d); EQ(d.top, 2); EQ(d.ct[0], 3); EQ(d.data[0][2], 6);
        Dsp e = mk({mark(1), MVIC(MVI_PC, C_Z, 5), mark(2), mark(3)}); go(e); EQ(e.top, 0); EQ(e.ct[0], 3);
        g_irq = 0;
        Dsp f = mk({mark(1), ENDI, mark(2)}); go(f); EQ(f.ct[0], 1); EQ(f.pc, 3); CHECK(f.fe); EQ(g_irq, 1); EQ(f.next, mark(2));
        Dsp g = mk({mark(1), END}); go(g); CHECK(!g.fe); EQ(g_irq, 1);
        Dsp h = mk({mark(1), JMP(4), END, mark(3), mark(4)}); go(h); EQ(h.pc, 5); EQ(h.ct[0], 1);
        Dsp i = mk({JMP(0xFE), NOP}); i.prog[0xFE] = mark(1); i.prog[0xFF] = mark(2); i.prog[2] = END; i.prog[0] = JMP(0xFE);
        i.write_ppaf(0x8000); i.write_ppaf(0x10000); i.run(50); CHECK(i.ct[0] > 4 && i.executing());   // PC wraps
    }
}

static void dma_cases()
{
    MemBus &m = *g_bus;
    const u32 A = 0x060C0000, C = 0x02500000, V = 0x05C70000;
    auto words = [](Dsp &d) { d.data[0][0] = 0x11111111; d.data[0][1] = 0x22222222; d.data[0][2] = 0x33333333; d.data[0][3] = 0x44444444; };
    auto clear = [&](u32 at) { for (u32 i = 0; i < 0x100; i += 4) m.wr32(at + i, 0xEEEEEEEE); };
    auto counter = [](u32 dma) { return std::vector<u32>{dma, JMP(1, C_T0), ALU(A_ADD) | YALU()}; };   // A: T0 loops
    {   // writes on the CPU bus: 32-bit words stepping 2 x add bytes (aligned down); WA0 by count x add / 2 rounded up
        int adds[] = {0, 1, 2, 4, 8};
        u32 want[][4] = {{0x44444444, 0xEEEEEEEE, 0xEEEEEEEE, 0xEEEEEEEE}, {0x22222222, 0x44444444, 0xEEEEEEEE, 0xEEEEEEEE},
                         {0x11111111, 0x22222222, 0x33333333, 0x44444444}, {0x11111111, 0xEEEEEEEE, 0x22222222, 0xEEEEEEEE},
                         {0x11111111, 0xEEEEEEEE, 0xEEEEEEEE, 0xEEEEEEEE}};
        for (int k = 0; k < 5; k++) {
            clear(A);
            Dsp d = mk(counter(DMA_WR(0, 4, adds[k])), 0, 1); words(d); d.wa0 = A >> 2; go(d);
            for (int i = 0; i < 4; i++) EQ(m.r32(A + 4 * i), want[k][i]);
            EQ(d.wa0, (A >> 2) + (4 * adds[k] + 1) / 2); EQ(d.ct[0], 4); EQ(d.a, 3);   // T0: 4 cycles
        }
        clear(A);
        Dsp h = mk({DMA_WR(0, 4, 2, true)}); words(h); h.wa0 = A >> 2; go(h); EQ(h.wa0, A >> 2); EQ(m.r32(A + 12), 0x44444444u);
    }
    {   // B-bus writes: two 16-bit halves, each stepping 2 x add; WA0 by count x add
        clear(V);
        Dsp d = mk({DMA_WR(0, 4, 1)}); words(d); d.wa0 = V >> 2; go(d);
        EQ(m.r32(V), 0x11111111u); EQ(m.r32(V + 12), 0x44444444u); EQ(d.wa0, (V >> 2) + 4);
        clear(V);
        Dsp e = mk({DMA_WR(0, 2, 2)}); words(e); e.wa0 = V >> 2; go(e);
        EQ(m.r32(V), 0x1111EEEEu); EQ(m.r32(V + 4), 0x1111EEEEu); EQ(m.r32(V + 8), 0x2222EEEEu); EQ(e.wa0, (V >> 2) + 4);
        clear(V);
        Dsp f = mk({DMA_WR(0, 4, 0)}); words(f); f.wa0 = V >> 2; go(f); EQ(m.r32(V), 0x4444EEEEu);
    }
    {   // the A-bus: 20 cycles a word; a word at 2 mod 4 writes only its low half
        clear(C);
        Dsp d = mk(counter(DMA_WR(0, 2, 1)), 0, 1); d.data[0][0] = 0x11112222; d.data[0][1] = 0x33334444; d.wa0 = C >> 2; go(d);
        EQ(m.r32(C), 0x11114444u); EQ(d.wa0, (C >> 2) + 1); EQ(d.a, 21);
    }
    {   // reads: step 4 when the add field's bit 1 is set (always on the B-bus); RA0 by the count; count 0 = 256
        for (u32 i = 0; i < 0x400; i += 4) { m.wr32(A + i, 0xA0000000 | i >> 2); m.wr32(V + i, 0xB0000000 | i >> 2); }
        Dsp d = mk({DMA_RD(1, 4, 1)}); d.ra0 = A >> 2; go(d); EQ(d.data[1][3], 0xA0000000u); EQ(d.ra0, A >> 2);
        Dsp e = mk({DMA_RD(1, 4, 4)}); e.ra0 = A >> 2; go(e); EQ(e.data[1][3], 0xA0000003u); EQ(e.ra0, (A >> 2) + 4);
        Dsp f = mk({DMA_RD(1, 4, 8)}); f.ra0 = A >> 2; go(f); EQ(f.data[1][3], 0xA0000000u);
        Dsp g = mk({DMA_RD(1, 4, 0)}); g.ra0 = V >> 2; go(g); EQ(g.data[1][3], 0xB0000003u); EQ(g.ra0, (V >> 2) + 4);
        Dsp h = mk(counter(DMA_RD(0, 0)), 0, 1); h.ra0 = A >> 2; go(h); EQ(h.ra0, (A >> 2) + 256); EQ(h.data[0][0], 0xA00000C0u); EQ(h.a, 129);
        Dsp i = mk({DMA_RDC(0, MC1)}); i.data[1][0] = 300; i.ra0 = A >> 2; go(i); EQ(i.ct[0], 44); EQ(i.ct[1], 1);
        Dsp j = mk({DMA_RD(2, 65)}); j.ct[2] = 60; j.ra0 = A >> 2; go(j); EQ(j.ct[2], 61); EQ(j.data[2][0], 0xA0000004u);
        Dsp k = mk({DMA_RD(0, 4, 2, true)}); k.ra0 = (A >> 2) | 0x08000000; go(k); EQ(k.data[0][3], 0xA0000003u); EQ(k.ra0, (A >> 2) | 0x08000000);
        Dsp l = mk(counter(DMA_RD(0, 4)), 0, 1); l.ra0 = 0x00280000 >> 2; go(l); EQ(l.ct[0], 0); EQ(l.ra0, 0x00280000 >> 2); EQ(l.a, 1);   // work RAM-L: nothing
    }
    {   // a DMA into program RAM waits for the next MVI to PC (written at the target, run from TOP) or END
        m.wr32(A, D1I(D_MC3, 7)); m.wr32(A + 4, D1I(D_MC3, 8)); m.wr32(A + 8, END);
        Dsp d = mk({}); d.prog[0xFC] = D1I(D_CT0, 62); d.prog[0xFD] = D1M(D_RA0, MC0); d.prog[0xFE] = DMA_RDC(PRG, M0);
        d.prog[0xFF] = MVI(MVI_PC, 0); d.data[0][62] = A >> 2; d.data[0][63] = 3; go(d, 0xFC);
        EQ(d.data[3][0], 7); EQ(d.data[3][1], 8); EQ(d.ct[3], 2); EQ(d.pc, 4); EQ(d.top, 0); EQ(d.prog[0], D1I(D_MC3, 7)); EQ(d.ra0, (A >> 2) + 3);
        Dsp e = mk({}); e.prog[0x10] = DMA_RD(PRG, 3); e.prog[0x11] = D1I(D_MC0, 1); e.prog[0x12] = END; e.ra0 = A >> 2; go(e, 0x10);
        EQ(e.prog[0x14], D1I(D_MC3, 7)); EQ(e.pc, 2); EQ(e.ct[0], 1); EQ(e.ct[3], 0); CHECK(!e.prg_pending);
    }
}

static void port_cases()
{
    Dsp d(g_bus);
    d.write_ppaf(0x8000 | 0x10);
    d.write_ppd(D1I(D_MC1, 5)); d.write_ppd(ENDI);
    EQ(d.peek_ppaf() & 0xFF, 0x12);
    d.write_pda(0x40 | 3); d.write_pdd(0x1234); d.write_pdd(0x5678);
    EQ(d.data[1][3], 0x1234); EQ(d.data[1][4], 0x5678);
    d.write_ppaf(0x8000 | 0x10);
    d.write_ppaf(0x10000);
    CHECK(d.executing());
    d.ct[1] = 7;
    d.run(10);
    CHECK(!d.executing());
    EQ(d.data[1][7], 5);
    u32 v = d.read_ppaf();
    EQ(v & 0xFF, 0x13); CHECK(v & 1u << 18); CHECK(!(v & 1u << 16));
    CHECK(!(d.read_ppaf() & 1u << 18));
    d.write_pda(0x40 | 7); EQ(d.read_pdd(), 5); EQ(d.ra, 0x48);
    // ES: one step while stopped
    Dsp e(g_bus); e.prog[0] = D1I(D_MC0, 3); e.prog[1] = D1I(D_MC0, 4);
    e.write_ppaf(0x8000); e.write_ppaf(0x20000); EQ(e.ct[0], 1); CHECK(!e.executing());
}

int main()
{
    MemBus bus;
    g_bus = &bus;
    alu_cases();
    bus_cases();
    flow_cases();
    dma_cases();
    port_cases();
    printf("scu_dsp_unit: %d checks, %d failures\n", g_checks, g_fails);
    return g_fails != 0;
}
