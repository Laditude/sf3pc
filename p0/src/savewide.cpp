// A save's PC-only unit state: see savewide.h. Nothing here runs a listing's way: a BUP_Read only remembers what it put
// where; the planes are touched at pc_save_in (the game's x002_load, every real load) and nowhere else.
#include "savewide.h"
#include "gamecopy.h"
#include "snapshot.h"
#include "saves.h"
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <vector>

namespace {

// ---- the table: the planes of the wide ids that hold save state (docs/WIDE_IDS.md) ---------------------------------
// name: the key in the "wide" object; base: the first byte kept; bytes: how many. The unit planes are indexed by the record's
// address, (record - 0x0602BAA0) / 0xB0 (wide_spells.h PC_SPELL_REC0): the save's 60 characters (x002.c CHAR_REC(c) =
// 0x06033BE0 + 0xB0 c) are indices 188-247, the kept bytes; monsters (128-187) are refilled at each battle's set-up and the
// scratch record (0x06030EF0) lies off the grid (the main session, 30 Nov). Adding a kind (the items' in phase 8) is one line.
// (15 Dec 2026, P1b A) the depot's and the deals' count planes (SF3 Decomp pc_sizes.h PC_SZ_DEPOT_COUNTS, x002.c PC_COUNTS): a byte
// per item id 0-511, the count when it is 10 or more of an item without a rare byte, else 0; the live depot's, the live deals' and the
// bank layer's four stores' (banks.c). All 0 in a game that never keeps more than 9 of an item: no key, the record it wrote before
// (17 Dec 2026, BT1 B: the Bestiary Trackers PC-only, their state in the container, not the Saturn bytes; SF3 Decomp 4d898f06, sm1)
// bt_records: the Trackers' whole state on the RAM cartridge, cart_map.h CART_BT_ADDR 0x227F0800, bestiary_trackers.h BT_BYTES 4,754
// (an 8-byte head, 'BTRK' 0x4254524B and 0x00010153 (version 1 << 16 | 339), then 339 records of 14; big-endian u16 counters, kept
// as raw bytes). The head is kept too: on the PC no C sets it at a load (SU_BT_BLOCK 0), and a zero head fails bt_valid(), whose
// bt_clear() would wipe the restored counters. sw: kept only while that switch is on (a game without the Trackers keeps none and
// leaves the cartridge's bytes alone, as a Saturn build without them reads and writes no block); head: kept only while the state's
// first 8 bytes are these (a head that isn't is the Saturn's "cleared before the save"; all zeros also gives no key)
struct Kind { const char *name; u32 base; u32 bytes; const char *sw; u32 head0, head1; };
const u32 UNITS = 60;
const u32 CHAR0 = (0x06033BE0u - 0x0602BAA0u) / 0xB0u;        // 188: the first character's index
const u32 COUNTS = 0x2479A000u, COUNTS_BYTES = 0x10000u, COUNTS_USED = 512;   // PC_SZ_DEPOT_COUNTS, PC_SZ_COUNTS_BYTES, _USED
const Kind KINDS[] = {
    {"spells_unit", 0x23100000u /* PC_IDX_SPELLS sub-block 0, SPELL_PL_UNIT */ + CHAR0 * 4, UNITS * 4},   // index * 4 + slot: a spell id's hi byte
    {"classes_unit", 0x23200000u /* PC_IDX_CLASSES sub-block 0 (wide ids phase 9) */ + CHAR0, UNITS},    // index: the hi byte of +0x78's class
    {"depot_counts", COUNTS, COUNTS_USED},                                   // PC_SZ_DEPOT_COUNTS
    {"deals_counts", COUNTS + COUNTS_BYTES, COUNTS_USED},                    // PC_SZ_DEALS_COUNTS
    {"store0_counts", COUNTS + 2 * COUNTS_BYTES, COUNTS_USED},               // PC_SZ_STORE_COUNTS, store 0-3
    {"store1_counts", COUNTS + 3 * COUNTS_BYTES, COUNTS_USED},
    {"store2_counts", COUNTS + 4 * COUNTS_BYTES, COUNTS_USED},
    {"store3_counts", COUNTS + 5 * COUNTS_BYTES, COUNTS_USED},
    {"bt_records", 0x227F0800u /* CART_BT_ADDR */, 8 + 339 * 14 /* BT_BYTES */, "BESTIARY_TRACKERS", 0x4254524Bu, 0x00010153u},
};
// (a kind added later goes last: a PC state from before it holds the kinds before it, savewide_snap pads the rest with zeros)
static_assert(CHAR0 == 188, "the characters' records start at index 188");

size_t total(void)
{
    size_t n = 0;
    for (const Kind &k : KINDS) n += k.bytes;
    return n;
}

typedef std::vector<u8> Snap;                       // every kind's bytes one after another (empty: no key)

struct Sf3Opt { const char *name; int *v; int def; };                // (the build's opts.cpp, as wcdata.cpp reads it)
extern "C" const Sf3Opt sf3_opt_table[];
extern "C" const int sf3_opt_count;

// a kind's switch is on (a kind with none always is; a program without that switch: off)
bool kind_on(const Kind &k)
{
    if (!k.sw) return true;
    for (int i = 0; i < sf3_opt_count; i++)
        if (!strcmp(sf3_opt_table[i].name, k.sw)) return *sf3_opt_table[i].v != 0;
    return false;
}

u32 rd32be(u32 a) { return (u32)rd8(a) << 24 | (u32)rd8(a + 1) << 16 | (u32)rd8(a + 2) << 8 | rd8(a + 3); }

bool all_zero(const Snap &s)
{
    for (u8 c : s) if (c) return false;
    return true;
}

bool logging(void)
{
    static int v = -1;
    if (v < 0) v = getenv("SF3PC_SAVEWIDE_LOG") ? 1 : 0;       // test only: one line a call on stderr (docs/SAVES.md)
    return v == 1;
}

// ---- base64 --------------------------------------------------------------------------------------------------
const char B64[] = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
std::string b64enc(const u8 *p, size_t n)
{
    std::string s;
    for (size_t i = 0; i < n; i += 3) {
        u32 v = (u32)p[i] << 16 | (i + 1 < n ? (u32)p[i + 1] << 8 : 0) | (i + 2 < n ? p[i + 2] : 0);
        s += B64[v >> 18 & 63];
        s += B64[v >> 12 & 63];
        s += i + 1 < n ? B64[v >> 6 & 63] : '=';
        s += i + 2 < n ? B64[v & 63] : '=';
    }
    return s;
}
bool b64dec(const std::string &s, Snap &out)
{
    out.clear();
    u32 acc = 0;
    int bits = 0;
    for (char c : s) {
        if (c == '=') break;
        const char *q = c ? strchr(B64, c) : nullptr;
        if (!q) return false;
        acc = acc << 6 | (u32)(q - B64);
        bits += 6;
        if (bits >= 8) { bits -= 8; out.push_back((u8)(acc >> bits)); }
    }
    return true;
}

// ---- the mod record's "wide" object (a flat object of string values; a reader ignores keys it doesn't know) ---------
// empty: the record has no "wide" key; else every kind's bytes (zeros for a kind the key lacks)
Snap parse_record(const std::string &rec)
{
    Snap snap;
    size_t w = rec.find("\"wide\"");
    if (w == std::string::npos) return snap;
    size_t open = rec.find('{', w), close = open == std::string::npos ? open : rec.find('}', open);
    if (close == std::string::npos) return snap;
    std::string obj = rec.substr(open, close - open);
    snap.assign(total(), 0);
    size_t at = 0;
    for (const Kind &k : KINDS) {
        size_t n = k.bytes;
        std::string key = std::string("\"") + k.name + "\"";
        size_t p = obj.find(key);
        if (p != std::string::npos) {
            size_t q = obj.find('"', obj.find(':', p + key.size()));
            size_t e = q == std::string::npos ? q : obj.find('"', q + 1);
            Snap d;
            if (e != std::string::npos && b64dec(obj.substr(q + 1, e - q - 1), d) && d.size() == n) memcpy(&snap[at], d.data(), n);
            else fprintf(stderr, "sf3pc: saves: the wide key %s is not %zu bytes of base64; read as zeros\n", k.name, n);
        }
        at += n;
    }
    return snap;
}

// the default record with the wide object added (the kinds whose bytes are all zero left out)
std::string make_record(const Snap &s)
{
    std::string rec = saves::default_record();          // "{...}\n"
    while (!rec.empty() && rec.back() == '\n') rec.pop_back();
    if (!rec.empty() && rec.back() == '}') rec.pop_back();
    std::string w;
    size_t at = 0;
    for (const Kind &k : KINDS) {
        size_t n = k.bytes;
        bool z = true;
        for (size_t i = 0; i < n; i++) if (s[at + i]) { z = false; break; }
        if (!z) w += std::string(w.empty() ? "" : ", ") + "\"" + k.name + "\": \"" + b64enc(&s[at], n) + "\"";
        at += n;
    }
    return rec + ", \"wide\": {" + w + "}}\n";
}

// ---- the keyed snapshots ------------------------------------------------------------------------------------------
struct Ent { u32 addr, len; u32 seq; Snap snap; };
std::vector<Ent> g_reads;                           // files BUP_Read put in memory: [addr, addr + len), their snapshot
std::vector<Ent> g_outs;                            // pc_save_out's: the buffer (addr, len 1) and the live planes then
u32 g_seq;

bool overlap(const Ent &e, u32 a, u32 n) { return e.addr < a + n && a < e.addr + e.len; }
bool inside(const Ent &e, u32 a) { return e.addr <= a && a < e.addr + e.len; }

// the latest file read into the range containing buf (nullptr: none)
const Ent *latest_read(u32 buf)
{
    const Ent *best = nullptr;
    for (const Ent &e : g_reads) if (inside(e, buf) && (!best || e.seq > best->seq)) best = &e;
    return best;
}

Snap live(void)
{
    Snap s(total());
    size_t at = 0;
    for (const Kind &k : KINDS) {
        size_t n = k.bytes;
        bool keep = kind_on(k) && (!k.head0 || (rd32be(k.base) == k.head0 && rd32be(k.base + 4) == k.head1));
        if (keep) for (size_t i = 0; i < n; i++) s[at + i] = rd8(k.base + (u32)i);
        at += n;
    }
    return s;
}

} // namespace

void savewide_read(u32 data, u32 len, const std::string &record)
{
    for (size_t i = g_reads.size(); i-- > 0;) if (overlap(g_reads[i], data, len)) g_reads.erase(g_reads.begin() + (long)i);
    for (size_t i = g_outs.size(); i-- > 0;) if (g_outs[i].addr >= data && g_outs[i].addr < data + len) g_outs.erase(g_outs.begin() + (long)i);
    Snap s = parse_record(record);
    if (logging()) fprintf(stderr, "sf3pc: savewide: read 0x%08X+%u: %s\n", data, len, s.empty() ? "no wide key" : all_zero(s) ? "wide key, zeros" : "wide key");
    g_reads.push_back(Ent{data, len, ++g_seq, s});
}

std::string savewide_write(u32 data, u32 len)
{
    const Ent *best = nullptr;
    bool from_out = false;
    for (const Ent &e : g_outs) if (data <= e.addr && e.addr < data + len && (!best || e.seq > best->seq)) { best = &e; from_out = true; }
    for (const Ent &e : g_reads) if (e.addr <= data && data + len <= e.addr + e.len && (!best || e.seq > best->seq)) { best = &e; from_out = false; }
    if (!best || best->snap.empty() || all_zero(best->snap)) {
        if (logging()) fprintf(stderr, "sf3pc: savewide: write 0x%08X+%u: no wide key (%s)\n", data, len, best ? "zeros" : "no snapshot");
        return std::string();
    }
    if (logging()) fprintf(stderr, "sf3pc: savewide: write 0x%08X+%u: wide key from %s at 0x%08X\n", data, len, from_out ? "pc_save_out" : "the file read", best->addr);
    return make_record(best->snap);
}

extern "C" {
// the game's x002_save: the live units 0-59's elements, as they are when the file's data is in buf
void pc_save_out(u32 buf)
{
    for (size_t i = g_outs.size(); i-- > 0;) if (g_outs[i].addr == buf) g_outs.erase(g_outs.begin() + (long)i);
    g_outs.push_back(Ent{buf, 1, ++g_seq, live()});
    if (logging()) fprintf(stderr, "sf3pc: savewide: pc_save_out(0x%08X)%s\n", buf, all_zero(g_outs.back().snap) ? " (all zeros)" : "");
    gamecopy_save_out();                            // (SL6) the next BUP_Write is a save the game made: it gets a PC copy
}

// the game's x002_load: the file read into the buffer containing buf gives the elements; none (a Saturn save, an import, an
// older container, a buffer no BUP_Read filled): zeros, so a previous game's values don't survive
void pc_save_in(u32 buf)
{
    const Ent *best = latest_read(buf);
    bool have = best && best->snap.size() == total();
    size_t at = 0;
    for (const Kind &k : KINDS) {
        size_t n = k.bytes;
        if (kind_on(k)) for (size_t i = 0; i < n; i++) wr8(k.base + (u32)i, have ? best->snap[at + i] : 0);
        at += n;
    }
    if (logging()) {
        if (best) fprintf(stderr, "sf3pc: savewide: pc_save_in(0x%08X): file at 0x%08X+%u, %s%s\n", buf, best->addr, best->len,
                          have ? "restored" : "no wide key: zeros", buf == best->addr ? "" : " (buf inside the data area)");
        else fprintf(stderr, "sf3pc: savewide: pc_save_in(0x%08X): no file read there: zeros\n", buf);
    }
    gamecopy_loaded();                              // (SL6) the restart that loads a game save: its load came
}

// (17 Dec 2026, SF3 Decomp bt-carry) one kind only, named by the C string at KIND (a Saturn address: the game C's literal): wide_units.h
// pc_wide_chars_in calls it for "bt_records" when no WIDE_* option is on, so a carry-over (su_carry) or an import (su_import) brings
// the Bestiary Trackers' state back after x002_new_game's bt_clear (with a WIDE_* option on, its pc_save_in restores every kind).
// The kind's elements from the file read into the buffer containing buf, else zeros (the wide key's rule); its own rules as
// pc_save_in's (a kind whose switch is off is left alone). Idempotent: a carry-over calls it once per character, from one buffer.
// Not a load: gamecopy is not told (pc_save_in is, from x002_load)
void pc_save_in_kind(u32 buf, u32 kind)
{
    char name[32];
    u32 i = 0;
    for (; i + 1 < sizeof name; i++) if (!(name[i] = (char)rd8(kind + i))) break;
    name[i] = 0;
    const Ent *best = latest_read(buf);
    bool have = best && best->snap.size() == total();
    size_t at = 0;
    const Kind *hit = nullptr;
    for (const Kind &k : KINDS) {
        if (!strcmp(k.name, name)) { hit = &k; break; }
        at += k.bytes;
    }
    if (!hit) { fprintf(stderr, "sf3pc: savewide: pc_save_in_kind(0x%08X, \"%s\"): no such kind\n", buf, name); return; }
    bool on = kind_on(*hit);
    if (on) for (u32 j = 0; j < hit->bytes; j++) wr8(hit->base + j, have ? best->snap[at + j] : 0);
    if (logging()) fprintf(stderr, "sf3pc: savewide: pc_save_in_kind(0x%08X, %s): %s\n", buf, name,
                           !on ? "its switch is off: left alone" : have ? "restored" : best ? "no wide key: zeros" : "no file read there: zeros");
}
}

// (PC saves, snapshot.cpp) the game's save files read into memory and its save buffers, with their wide parts
void savewide_snap(SnapIO &io)
{
    for (std::vector<Ent> *v : {&g_reads, &g_outs}) {
        u64 n = v->size();
        io.v(n);
        if (io.loading) { if (n > 4096) { io.bad = true; return; } v->resize((size_t)n); }
        for (Ent &e : *v) {
            io.v(e.addr); io.v(e.len); io.v(e.seq); io.vec(e.snap);
            // (P1b A) a PC save made before the count planes holds the unit kinds only: the kinds added since follow them, as zeros
            if (io.loading && !e.snap.empty() && e.snap.size() < total()) e.snap.resize(total(), 0);
        }
    }
    io.v(g_seq);
}
