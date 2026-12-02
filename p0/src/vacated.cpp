// --pc-vacated-watch (test only, off by default; docs/PC_NATIVE.md 24.6): who still uses the Saturn places of the tables the wide ids
// work moved out on the PC (SF3Sync docs/PC_SIZES.md rows P1, P3 and P30; decomp/include/pc_sizes.h, sf3.h). Every scenario runs S3's
// engine C on the PC, so the places are S3's:
//
//   P1  X005's object pool        0x060FA000-0x060FC43F   moved while X005's export word 0x0603CA44 holds PC_SZ_OBJECTS (0x24000000)
//   P3  X006's view window        0x06048D00-0x060530BF   (cell colours, block places, models, points, the shared polygons, attributes)
//                                 0x060AB000-0x060AFFFF   (the per-block polygons), each moved while X006's pointer to it holds its PC_SZ_X006_*
//   P30 X014's model work area    0x060B5C00-0x060B7FFF   (shade table, colour records) moved while X014's words 0x0609A51C / 0x0609A520 (or
//                                                         X044's 0x0607DE48 / 0x0607DE4C) hold PC_SZ_GOU_SHADE / PC_SZ_GOU_RECS
//
// How it sees the accesses. While it is on, work RAM-H's two MBs (0x060 and the mirror 0x260) carry pc_memmap's register mark (bit 0),
// as runtime/audio/sound.cpp does for sound RAM: the game's C (m3/tools/ir_m3.py's helpers) then reaches pc_io_rd*/wr* for every work
// RAM-H access, and the SH-2 interpreters (kept code on the master, SGL's slave) reach their buses. Those hand it here; for the platform
// the MBs stay memory (sat.h's is_io), so nothing else changes. The access itself is made as before and costs the game no extra time (the
// helpers count their cycles before the mark is tested; the register path's own time is skipped), so a watched run keeps every frame.
// Also noted: the game's structure copies (pc_memcpy / pc_memmove / pc_memset) and 1ST's memset / memcpy run as host code (bios.cpp), for
// the game function that called them, and the platform's bus accesses (a DMA, a load's patch bytes). An SH-2 instruction fetch is not.
//
// Who. A game C access: the unit function the host return address lies in (dispatch.cpp's disp_where: the nearest ORIG() start at or
// below it), so the reader is named by unit and Saturn address. Kept SH-2 code: the master interpreter's PC (the instruction after the
// one running), with the disc file loaded there. The slave: its PC. When the reader is 1ST (SGL's drawing on behalf of its caller) or the
// platform (an SCU DMA the game's C started), the effective reader is also given: the last function entered (sched.cpp's ring) that is
// no 1ST function.
//
// Telling a stale reader from the memory's reuse. Every write (and every file load the file layer reports) to the watched ranges is
// remembered per word, with the writer; the file last loaded over each 256 bytes is remembered too. A read is OWN (counted, not logged)
// when the reader (or its effective reader) is the file loaded there, or the file whose code wrote the word (the reuse: an overlay's
// own data, SGL's matrix stack, a module's own buffer). Every other read while its range's table is moved is logged, tagged
//   VACANT  nothing has written or loaded that word since the start (whatever it reads is no one's data), or
//   CROSS   another file's data (named: the last writer, the file loaded there),
// and "table user" when the reader belongs to the moved table's Saturn users (P1: X005, X006, X007, X008, X022, the scenes, 1ST; P3:
// X006, the scenes, 1ST; P30: X014, X044, the effects, 1ST): those are the stale-reader candidates. The slave reads only what the master
// hands it, so only its VACANT reads are logged. Writes are logged the same way when the writer is neither the file loaded there nor
// the word's last writer's file. Each distinct (range, read or write, tag, reader) is logged at its first access, and all of them are
// counted for the summary at the run's end (lines "vacated-watch: ...", no "sf3pc:" prefix: tools/m2_runs.py reads those as stops). The
// summary starts with the disc's code files the PC runs from their own bytes (dispatch.cpp's disp_bytes_report: no eligible unit).
#include "sat.h"
#include "units.h"
#include <algorithm>
#include <array>
#include <cctype>
#include <cstdio>
#include <cstring>
#include <map>
#include <string>
#include <vector>

bool g_vw_on;
int g_vw_quiet;                                  // game_abi.cpp: a byte-wise copy its caller's note already covers
static int g_vw_src;                             // whose bus access: 0 the platform's (a DMA, patch bytes), 1 the master interpreter's, 2 the slave's

bool disp_where(const void *code, u32 *addr, int *row);       // dispatch.cpp
const char *disp_row_name(int row);
const char *disp_row_kind(int row);
const char *disp_row_file_name(int row);
int disp_row_file(int row);
void *disp_unit_fn(u32 a);
u32 sched_ring(int back);                                       // sched.cpp
u32 kept_cur_pc(void);                                          // kept.cpp
u32 slave_cur_pc(void);                                         // slave.cpp
extern bool g_in_slave;                                         // slave.cpp, sglnative.cpp: the slave runs

namespace {

// the table users: bits for the kinds, and module files by name
enum { U_1ST = 1, U_SCENE = 2, U_EFFECT = 4 };
struct Range {
    const char *row, *name;
    u32 lo, hi;                                  // [lo, hi)
    u32 word, moved, word2, moved2;              // moved while rd32(word) == moved (or word2's)
    unsigned users;
    const char *modules;                         // the table's module users (file names, space-separated)
};
const Range RANGES[] = {
    {"P1", "X005 object pool", 0x060FA000, 0x060FC440, 0x0603CA44, 0x24000000, 0, 0, U_1ST | U_SCENE, "X005.BIN X006.BIN X007.BIN X008.BIN X022.BIN"},
    {"P3", "X006 cell colours", 0x06048D00, 0x0604AD00, 0x06048964, 0x2403E000, 0, 0, U_1ST | U_SCENE, "X006.BIN"},
    {"P3", "X006 block places", 0x0604AD00, 0x0604AF80, 0x06048960, 0x24008000, 0, 0, U_1ST | U_SCENE, "X006.BIN"},
    {"P3", "X006 block models", 0x0604AF80, 0x0604B480, 0x060489B8, 0x24009000, 0, 0, U_1ST | U_SCENE, "X006.BIN"},
    {"P3", "X006 block points", 0x0604B480, 0x0604FF80, 0x060489A4, 0x2400B000, 0, 0, U_1ST | U_SCENE, "X006.BIN"},
    {"P3", "X006 shared polygons", 0x0604FF80, 0x060500C0, 0x060489E0, 0x2401E000, 0, 0, U_1ST | U_SCENE, "X006.BIN"},
    {"P3", "X006 attributes", 0x060500C0, 0x060530C0, 0x060489B4, 0x24032000, 0, 0, U_1ST | U_SCENE, "X006.BIN"},
    {"P3", "X006 block polygons", 0x060AB000, 0x060B0000, 0x060489E0, 0x2401E000, 0, 0, U_1ST | U_SCENE, "X006.BIN"},
    {"P30", "X014 shade table", 0x060B5C00, 0x060B6000, 0x0609A51C, 0x24791000, 0x0607DE48, 0x24791000, U_1ST | U_EFFECT, "X014.BIN X044.BIN"},
    {"P30", "X014 colour records", 0x060B6000, 0x060B8000, 0x0609A520, 0x2478E000, 0x0607DE4C, 0x2478E000, U_1ST | U_EFFECT, "X014.BIN X044.BIN"},
};
const int NR = (int)(sizeof RANGES / sizeof RANGES[0]);

u8 g_block[1 << 14];                             // work RAM-H in 64-byte blocks: range index + 1 (0: not watched)
u16 g_file_h[1 << 12], g_file_l[1 << 12];        // work RAM-H / RAM-L in 256-byte blocks: the file last loaded there, id + 1
std::vector<u32> g_shadow;                       // work RAM-H by word: the last writer (index into g_writers; 0: none)
int g_1st = -2;                                  // 1ST.BIN's file id

struct Who {
    int kind = 0;                                // 0 nothing, 1 game C, 2 kept SH-2 code (the master), 3 the slave, 4 a file load, 5 the platform
    u32 at = 0;                                  // C: the function's address; SH-2: the PC; a load: 0
    int row = -1;                                // C: the unit's row
    int file = -1;                               // the disc file the code is from, or the load's
    std::array<int, 4> key() const { return {kind, (int)at, row, file}; }
};
std::vector<std::pair<Who, Who>> g_writers(1);   // [0]: none
std::map<std::array<int, 8>, u32> g_writer_of;

struct Stat {
    u64 n = 0;
    u32 first_frame = 0, last_frame = 0, lo = 0xFFFFFFFFu, hi = 0;
    bool printed = false;
};
struct Key {
    int range, wr, tag, user;                    // tag 0 own, 1 vacant, 2 cross
    std::array<int, 4> raw, eff;
    bool operator<(const Key &o) const {
        if (range != o.range) return range < o.range;
        if (wr != o.wr) return wr < o.wr;
        if (tag != o.tag) return tag < o.tag;
        if (user != o.user) return user < o.user;
        if (raw != o.raw) return raw < o.raw;
        return eff < o.eff;
    }
};
std::map<Key, std::pair<Stat, std::pair<Who, Who>>> g_stats;
u32 g_printed;
const u32 PRINT_MAX = 600;                       // first-access lines in a run (the summary has every one)
u64 g_noted[NR][2], g_own[NR][2];

std::string file_name(int id)
{
    if (id < 0) return "?";
    static std::map<int, std::string> cache;
    auto i = cache.find(id);
    if (i != cache.end()) return i->second;
    char nm[300] = "";
    u32 lba, size;
    if (!disc_file_by_id(id, &lba, &size, nm)) snprintf(nm, sizeof nm, "file %d", id);
    return cache[id] = nm;
}

int first_file(void)
{
    if (g_1st == -2) {
        u32 lba, size;
        int id;
        g_1st = disc_file("1ST.BIN", &lba, &size, &id) ? id : -1;
    }
    return g_1st;
}

int file_at(u32 a)
{
    u32 m = (a & 0x1FFFFFFF) >> 20;
    if (m == 0x060) return (int)g_file_h[(a & 0xFFFFF) >> 8] - 1;
    if (m == 0x002) return (int)g_file_l[(a & 0xFFFFF) >> 8] - 1;
    return -1;
}

// the file kept code at pc runs from: 1ST's range, else the file last loaded there
int file_of_pc(u32 pc) { return file_at(pc); }

Who who_code(const void *ra)
{
    Who w;
    u32 a;
    int row;
    if (disp_where(ra, &a, &row)) { w.kind = 1; w.at = a; w.row = row; w.file = disp_row_file(row); return w; }
    u32 pc = kept_cur_pc();
    if (pc) { w.kind = 2; w.at = pc; w.file = file_of_pc(pc); return w; }
    w.kind = 5;
    return w;
}

// the effective reader of 1ST's code: the last function entered that is no 1ST function (SGL's drawing for its caller); of the platform's
// (an SCU DMA the game's C started, a copy it asked for) the same. Kept for as long as the ring's last two entries stay the same (no
// function entered since)
Who effective(const Who &raw)
{
    if (raw.kind != 5 && (raw.file < 0 || raw.file != first_file())) return raw;
    static u32 c0 = 1, c1 = 1;
    static Who cw;
    static bool cfound;
    u32 r0 = sched_ring(0), r1 = sched_ring(1);
    if (r0 != c0 || r1 != c1) {
        c0 = r0; c1 = r1; cfound = false;
        for (int k = 0; k < 64; k++) {
            u32 a = sched_ring(k);
            if (!a) break;
            void *f = disp_unit_fn(a);
            u32 at;
            int row;
            if (!f || !disp_where(f, &at, &row)) continue;
            int file = disp_row_file(row);
            if (file == first_file()) continue;
            cw = Who();
            cw.kind = 1; cw.at = at; cw.row = row; cw.file = file;
            cfound = true;
            break;
        }
    }
    return cfound ? cw : raw;
}

std::string name_of(const Who &w)
{
    char b[400];
    switch (w.kind) {
    case 0: return "nothing";
    case 1: snprintf(b, sizeof b, "%s 0x%08X (%s, %s)", disp_row_name(w.row), w.at, disp_row_kind(w.row), disp_row_file_name(w.row)); return b;
    case 2: snprintf(b, sizeof b, "kept SH-2 code near 0x%08X (%s)", w.at - 2, file_name(w.file).c_str()); return b;
    case 3: snprintf(b, sizeof b, "the slave near 0x%08X (%s)", w.at - 2, file_name(w.file).c_str()); return b;
    case 4: snprintf(b, sizeof b, "the load of %s", file_name(w.file).c_str()); return b;
    default: return "the platform (a DMA, a load's patch bytes)";
    }
}

// a table user of range r: by the unit's kind, or by its file's name
bool user_of(int r, const Who &w)
{
    if (w.kind == 0 || w.kind == 4 || w.kind == 5) return false;
    const Range &g = RANGES[r];
    std::string f;
    const char *kind = "";
    if (w.kind == 1) { kind = disp_row_kind(w.row); f = disp_row_file_name(w.row) ? disp_row_file_name(w.row) : ""; }
    else f = file_name(w.file);
    for (auto &c : f) c = (char)toupper((unsigned char)c);
    if ((g.users & U_1ST) && (f == "1ST.BIN" || (w.file >= 0 && w.file == first_file()))) return true;
    if ((g.users & U_SCENE) && (!strcmp(kind, "scene") || f.compare(0, 2, "X1") == 0)) return true;
    if ((g.users & U_EFFECT) && (!strcmp(kind, "effect") || f == "EFFECT.BIN")) return true;
    if (!f.empty() && strstr(g.modules, f.c_str())) return true;
    return false;
}

bool moved(int r)
{
    const Range &g = RANGES[r];
    if (rd32(g.word) == g.moved) return true;
    return g.word2 && rd32(g.word2) == g.moved2;
}

bool same(int a, int b) { return a >= 0 && a == b; }

u32 writer_index(const Who &raw, const Who &eff)
{
    static std::array<int, 8> last_k;
    static u32 last_i;
    std::array<int, 4> a = raw.key(), b = eff.key();
    std::array<int, 8> k = {a[0], a[1], a[2], a[3], b[0], b[1], b[2], b[3]};
    if (last_i && k == last_k) return last_i;
    auto it = g_writer_of.find(k);
    u32 i;
    if (it != g_writer_of.end()) i = it->second;
    else { i = (u32)g_writers.size(); g_writers.push_back({raw, eff}); g_writer_of[k] = i; }
    last_k = k; last_i = i;
    return i;
}

void note(int r, u32 a, int size, bool wr, u32 v, const Who &raw, bool slave)
{
    u32 o = (a & 0xFFFFF) >> 2;
    bool mv = moved(r);
    if (!mv && !wr) return;                      // the table is in its Saturn place (or its owner isn't loaded): only who writes it is kept
    Who eff = slave ? raw : effective(raw);
    if (!mv) {
        u32 wi = writer_index(raw, eff);
        for (u32 k = 0; k < (u32)(size + 3) / 4 && o + k < g_shadow.size(); k++) g_shadow[o + k] = wi;
        return;
    }
    int fa = file_at(a);
    u32 wi = g_shadow[o];
    const Who *w0 = wi ? &g_writers[wi].first : nullptr, *w1 = wi ? &g_writers[wi].second : nullptr;
    bool own = same(raw.file, fa) || same(eff.file, fa) ||
               (w0 && (same(raw.file, w0->file) || same(raw.file, w1->file) || same(eff.file, w0->file) || same(eff.file, w1->file)));
    if (slave && !wr) own = own || fa >= 0 || wi;
    int tag = own ? 0 : (!wi && fa < 0 ? 1 : 2);
    int user = tag ? (user_of(r, raw) || user_of(r, eff)) : 0;
    g_noted[r][wr]++;
    if (!tag) g_own[r][wr]++;
    Key key{r, wr ? 1 : 0, tag, user, raw.key(), eff.key()};
    static Key last_key{-1, 0, 0, 0, {}, {}};
    static std::pair<Stat, std::pair<Who, Who>> *last_e;
    if (!last_e || key < last_key || last_key < key) { last_e = &g_stats[key]; last_key = key; }
    auto &e = *last_e;
    Stat &s = e.first;
    if (!s.n) { s.first_frame = g_frames; e.second = {raw, eff}; }
    s.n++;
    s.last_frame = g_frames;
    if (a < s.lo) s.lo = a;
    if (a > s.hi) s.hi = a;
    if (tag && !s.printed && g_printed < PRINT_MAX) {
        s.printed = true;
        g_printed++;
        std::string who = name_of(raw), for_ = eff.key() == raw.key() ? "" : "; for " + name_of(eff);
        std::string last = wi ? name_of(*w0) + (w1->key() == w0->key() ? "" : " for " + name_of(*w1)) : "nothing";
        printf("vacated-watch: frame %u: %s 0x%08X (%d bytes, 0x%0*X) of %s %s [%s%s] by %s%s; last written by %s; loaded there: %s; calls %08X %08X %08X %08X\n",
               g_frames, wr ? "write" : "read", a, size, size * 2, v, RANGES[r].row, RANGES[r].name, tag == 1 ? "VACANT" : "CROSS",
               user ? ", table user" : "", who.c_str(), for_.c_str(), last.c_str(), fa >= 0 ? file_name(fa).c_str() : "nothing",
               sched_ring(0), sched_ring(1), sched_ring(2), sched_ring(3));
    }
    if (wr) for (u32 k = 0; k < (u32)(size + 3) / 4 && o + k < g_shadow.size(); k++) g_shadow[o + k] = writer_index(raw, eff);
}

inline int range_of(u32 a)
{
    if (((a & 0x1FFFFFFF) >> 20) != 0x060) return -1;
    return (int)g_block[(a & 0xFFFFF) >> 6] - 1;
}

// every watched 64-byte block that [a, a + n) touches: one note each (a copy's span)
void note_span(u32 a, u32 n, bool wr, const Who &raw, bool slave)
{
    if (!n || ((a & 0x1FFFFFFF) >> 20) != 0x060) return;
    u32 end = a + n;
    if (((end - 1) & 0x1FFFFFFF) >> 20 != 0x060) end = (a & 0xFFF00000) + 0x100000;
    for (u32 p = a; p < end;) {
        u32 nb = ((p >> 6) + 1) << 6;
        if (nb > end) nb = end;
        int r = range_of(p);
        if (r >= 0) {
            u32 len = nb - p;
            note(r, p, (int)(len > 4 ? 4 : len), wr, mem_mapped(p) ? rd8(p) : 0, raw, slave);
            if (wr && len > 4) {                 // the rest of the block's words: their writer
                u32 o = ((p & 0xFFFFF) >> 2) + 1, last = ((nb - 1) & 0xFFFFF) >> 2;
                u32 wi = g_shadow[(p & 0xFFFFF) >> 2];
                for (; o <= last && o < g_shadow.size(); o++) g_shadow[o] = wi;
            }
        }
        p = nb;
    }
}

} // namespace

// main.cpp: the switch, before the game runs (after mem_init)
void vw_enable(void)
{
    g_vw_on = true;
    pc_memmap[0x060] |= 1;
    pc_memmap[0x260] |= 1;
    g_shadow.assign(0x100000 / 4, 0);
    for (int r = 0; r < NR; r++)
        for (u32 a = RANGES[r].lo; a < RANGES[r].hi; a += 64) g_block[(a & 0xFFFFF) >> 6] = (u8)(r + 1);
    printf("vacated-watch: on: %d ranges of the tables moved on the PC (P1 X005's pool, P3 X006's window, P30 X014's model work area)\n", NR);
}

// dispatch.cpp's residency_load: bytes [.., + n) of file id are now at to
void vw_load(int id, u32 to, u32 n)
{
    u32 m = (to & 0x1FFFFFFF) >> 20;
    if (m != 0x060 && m != 0x002) return;
    u16 *t = m == 0x060 ? g_file_h : g_file_l;
    u32 lo = to & 0xFFFFF, hi = lo + n > 0x100000 ? 0x100000 : lo + n;
    for (u32 b = lo >> 8; b < (hi + 255) >> 8; b++) t[b] = (u16)(id + 1);
    if (m != 0x060) return;
    Who w;
    w.kind = 4; w.file = id;
    u32 wi = writer_index(w, w);
    for (u32 o = lo >> 2; o < (hi + 3) >> 2 && o < g_shadow.size(); o++) g_shadow[o] = wi;
}

// io.cpp: the game's C reaching work RAM-H (pc_io_rd*/wr*), RA its host return address
u32 vw_c_access(u32 a, int size, bool wr, u32 v, const void *ra)
{
    if (!wr) v = size == 1 ? rd8(a) : size == 2 ? rd16(a) : rd32(a);
    int r = range_of(a);
    if (r >= 0) note(r, a, size, wr, v, who_code(ra), g_in_slave);
    if (wr) { if (size == 1) wr8(a, (u8)v); else if (size == 2) wr16(a, (u16)v); else wr32(a, v); }
    return v;
}

// io.cpp: the bus's accesses (the interpreters' through vw_sh2_*, else the platform's)
void vw_bus(u32 a, int size, bool wr, u32 v)
{
    int r = range_of(a);
    if (r < 0 || g_vw_quiet) return;
    Who w;
    if (g_vw_src == 1) { w.kind = 2; w.at = kept_cur_pc(); w.file = file_of_pc(w.at); }
    else if (g_vw_src == 2) { w.kind = 3; w.at = slave_cur_pc(); w.file = file_of_pc(w.at); }
    else w.kind = 5;
    note(r, a, size, wr, v, w, g_vw_src == 2);
}

// kept.cpp, slave.cpp: an interpreter's load or store (cpu 1 the master's kept code, 2 the slave)
u32 vw_sh2_ld(int cpu, u32 a, int size)
{
    int s = g_vw_src;
    g_vw_src = cpu;
    u32 v = size == 1 ? bus_rd8(a) : size == 2 ? bus_rd16(a) : bus_rd32(a);
    g_vw_src = s;
    return v;
}
void vw_sh2_st(int cpu, u32 a, u32 v, int size)
{
    int s = g_vw_src;
    g_vw_src = cpu;
    if (size == 1) bus_wr8(a, (u8)v); else if (size == 2) bus_wr16(a, (u16)v); else bus_wr32(a, v);
    g_vw_src = s;
}

// game_abi.cpp, bios.cpp: a copy's or fill's range, for the game function that called it (RA)
void vw_c_range(u32 a, u32 n, bool wr, const void *ra)
{
    if (!g_vw_on || ((a & 0x1FFFFFFF) >> 20) != 0x060) return;
    note_span(a, n, wr, who_code(ra), g_in_slave);
}

// sched.cpp's run_report: every distinct (range, access, tag, reader) with its count
void vw_report(void)
{
    if (!g_vw_on) return;
    void disp_bytes_report(void);                // dispatch.cpp: what this disc runs from its own bytes
    disp_bytes_report();
    printf("vacated-watch: summary (frame %u): %zu distinct accesses\n", g_frames, g_stats.size());
    for (int r = 0; r < NR; r++)
        printf("vacated-watch: %s %s 0x%08X-0x%08X: reads %llu (own %llu), writes %llu (own %llu) while moved\n", RANGES[r].row, RANGES[r].name,
               RANGES[r].lo, RANGES[r].hi - 1, (unsigned long long)g_noted[r][0], (unsigned long long)g_own[r][0],
               (unsigned long long)g_noted[r][1], (unsigned long long)g_own[r][1]);
    for (auto &e : g_stats) {
        const Key &k = e.first;
        const Stat &s = e.second.first;
        const Who &raw = e.second.second.first, &eff = e.second.second.second;
        std::string for_ = eff.key() == raw.key() ? "" : " for " + name_of(eff);
        printf("vacated-watch:   %s %s: %s %s%s by %s%s: %llu, frames %u-%u, 0x%08X-0x%08X\n", RANGES[k.range].row, RANGES[k.range].name,
               k.wr ? "write" : "read", k.tag == 0 ? "OWN" : k.tag == 1 ? "VACANT" : "CROSS", k.user ? " (table user)" : "",
               name_of(raw).c_str(), for_.c_str(), (unsigned long long)s.n, s.first_frame, s.last_frame, s.lo, s.hi);
    }
}
