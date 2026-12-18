// Whole-game saves: the Esc menu's Save and Load (E1, 10 Dec 2026; the owner's answers SL1-SL4 and the approved
// picture of 13 Dec 2026). A PC save is the running game itself, at any moment the game thread reaches a safe point:
//
// - the Saturn's memory: every range with a host buffer (m3/src/memmap.cpp mem_range), zero pages left out, the rest
//   packed (lz_pack below);
// - the platform's own state outside that memory: each part's snap function (snapshot.h SnapIO; the list snap_parts);
// - the game thread's native stack. The game's C waits for frames in the middle of its own code (s1st_frame_wait in a
//   scene's script), so where it is lives on that stack: its frames, return addresses and the host addresses it keeps in
//   them. The stack, every Saturn buffer and the program's image are at the same addresses in every run (the fixed
//   layout: memmap.cpp FIXED_BASE, main.cpp game_thread_fixed, the program linked without ASLR), so the copy is right in
//   a later run of the same program. A save says which program made it (build_hash: its code); another program's saves
//   are listed but not loaded (SL3 "A)").
//
// The safe point (snap_point, from sched.cpp's pc_enter and pc_tick): a function entry or loop back edge of the game's
// C on the master's own flow: no interrupt handler running (their frames are the platform's delivery), no kept SH-2 code
// (the interpreter's frames), not the slave. There the frames above are the game's C and the scheduler's entry hook only,
// which keep no host heap addresses. The window asks for it (g_snap_req) and holds the game there while its menu is open
// (g_fe_snap_hold: frontend.cpp); a save or a load is done on the game thread at that point.
//
// A load: the file read whole and checked (its CRC, the program, the layout) before anything is changed; the Saturn's
// memory and the parts put back; then, on a stack of its own (the game stack area's lowest MB), the native stack copied
// back where it was and a jump into the saved snap_capture, which returns as if the save had just been made: the game
// goes on from the saved moment.
//
// Test switches (headless, the counted clock; docs/SAVES.md "PC saves"): SF3PC_SNAP_TEST=
//   mem:N:K         at frame N a save in memory; frames N+1..N+K hashed; the save loaded; those frames again, compared
//   save:N:K:FILE   at frame N a save to FILE, frames N+1..N+K hashed into FILE.hash; the run ends
//   load:M:FILE     at frame M FILE loaded, then its frames compared with FILE.hash; the run ends with PASS or FAIL
//   copy:N:K:DEV:NAME  (SL6) at frame N a PC copy of game save NAME on DEV (0 internal, 1 cartridge) asked for as the game's
//                   save asks for it (gamecopy.cpp), frames N+1..N+K hashed into the copy's FILE.hash; the run ends
//   reload:N:DEV:NAME  (SL6) at frame N the restart that loads game save NAME on DEV (gamecopy.cpp); PASS when it ends with
//                   that save loaded and the game state's scene and leader the save's
//
// (SL6) A game save's PC copy (gamecopy.h) is made here too, at the first safe point after the game wrote the save
// (SNAP_REQ_COPY): the same file with a first payload section "GSAV" (the tie: device, name, date, size, CRC-32, FNV-1a 64).
#include "snapshot.h"
#include "gamecopy.h"
#include "sat.h"
#include "saves.h"
#include <algorithm>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <ctime>
#include <filesystem>
#include <fstream>
#include <string>
#include <vector>
#ifdef _WIN32
#include <windows.h>
#endif

namespace fs = std::filesystem;

volatile int g_snap_req;
int (*g_fe_snap_hold)(int outcome);
std::string snap_save_path, snap_load_path, snap_error;
SnapInfo snap_save_info;
bool g_snap_keep_clock;                              // the window's loads: the SMPC's clock goes on from this run's time

// ---- the save lists' text (both builds) ----
namespace {
struct Place { int bank, scene; const char *name; };
const Place g_places[] = {
#include "places_tab.inc"
};
const u32 GS_PTR = 0x0602A054, CHAR_RECS = 0x06033BE0, CHAR_REC_SIZE = 0xB0, PLAY_FRAMES = 0x060214CC;

// a battle's number in its scenario (the original's battle ids: S3 0x51-0x77, S1 0x01-0x21, S2 0x29-0x4F, the PD 0x23-0x28;
// docs/ENGINE_NOTES.md "Game state"); 0: not one of those
int battle_number(int bank, int id)
{
    static const int first[4] = {0x51, 0x01, 0x29, 0x23}, last[4] = {0x77, 0x21, 0x4F, 0x28};
    return id >= first[bank & 3] && id <= last[bank & 3] ? id - first[bank & 3] + 1 : 0;
}
// a name's bytes as text: printable ASCII up to the first 0 (a byte outside it ends the name)
std::string name_of(const uint8_t *p, size_t n)
{
    std::string s;
    for (size_t k = 0; k < n && p[k] >= 32 && p[k] < 127; k++) s += (char)p[k];
    while (!s.empty() && s.back() == ' ') s.pop_back();
    return s;
}
int scenario_of_bank(int bank) { static const int sc[4] = {3, 1, 2, 4}; return sc[bank & 3]; }
}  // namespace

extern const unsigned sf3_trv_campaign;              // the build's campaign block (+1: the active bank), 0: none
bool disp_unit_state(const char *suffix, bool *resident, bool *displaced);   // dispatch.cpp
void disp_unit_id(uint32_t *count, uint64_t *hash);                           // dispatch.cpp (SL6)

// ---- (SL6) the hashes a game save's copy is tied with ----
uint32_t snap_crc32(const uint8_t *p, size_t n)
{
    static uint32_t t[256];
    if (!t[1])
        for (uint32_t i = 0; i < 256; i++) {
            uint32_t v = i;
            for (int k = 0; k < 8; k++) v = v & 1 ? 0xEDB88320u ^ (v >> 1) : v >> 1;
            t[i] = v;
        }
    uint32_t c = ~0u;
    for (size_t i = 0; i < n; i++) c = t[(c ^ p[i]) & 255] ^ (c >> 8);
    return ~c;
}
uint64_t snap_fnv64(const uint8_t *p, size_t n)
{
    uint64_t x = 0xCBF29CE484222325ull;
    for (size_t i = 0; i < n; i++) x = (x ^ p[i]) * 0x100000001B3ull;
    return x;
}

const char *snap_place(int bank, int scene)
{
    for (const Place &p : g_places)
        if (p.bank == bank && p.scene == scene) return p.name;
    return nullptr;
}

// a battle runs: the battle map (X007, any bank's) resident, or put aside by a combat scene, and the field's module
// (X008, at the same address) not
static bool in_battle(void)
{
    bool r7, d7, r8, d8;
    if (!disp_unit_state("_x007", &r7, &d7)) return false;
    disp_unit_state("_x008", &r8, &d8);
    return !r8 && (r7 || d7);
}

void snap_info_now(SnapInfo &i, std::string *header)
{
    i = SnapInfo();
    if (header) header->clear();
    u32 gs = rd32(GS_PTR);
    if ((gs & 0xFFF00000u) != 0x06000000u) return;
    int bank = sf3_trv_campaign ? rd8(sf3_trv_campaign + 1) & 3 : 0;
    i.scenario = scenario_of_bank(bank);
    int leader = rd8(gs + 0x100);
    if (leader <= 59) {
        u32 rec = CHAR_RECS + CHAR_REC_SIZE * (u32)leader;
        i.leader = name_of(sat_ptr(rec), 15);
        i.level = rd8(rec + 0x13);
    }
    int scene = rd16(gs + 0x10);
    const char *pl = snap_place(bank, scene);
    i.place = pl ? pl : "Scene " + std::to_string(scene);
    i.play_seconds = rd32(PLAY_FRAMES) / 60;
    if (in_battle()) {
        int n = battle_number(bank, rd16(gs + 0x18) & 0x7F), turn = rd8(gs + 0x11F);
        std::string b = n ? "Battle " + std::to_string(n) : std::string("Battle");
        i.detail = turn ? b + ", turn " + std::to_string(turn) : b;
        if (header) *header = turn ? b + "  Turn " + std::to_string(turn) : b;
    }
}

// a game save (docs/SAVE_FORMAT.md 11.1): the word at +8 names the scenario, the game state follows at +12; the unified
// layout's mark "SF3D" at +0x494C brings the leader's name (+0x496C, 14) and the place's (+0x49A4, 24), and the
// character records at +0x35D8 (83 bytes each by id, the level at +4: save_unified.h SU_C_LEVEL); S3's own layout
// (0x5F18 bytes) has the 60 whole records there (176 bytes each: the name at +0, the level at +0x13)
bool snap_game_save_info(const std::vector<uint8_t> &d, SnapInfo &i)
{
    i = SnapInfo();
    if (d.size() < 12 + 0x1A0) return false;
    auto be16 = [&](size_t o) { return (u32)d[o] << 8 | d[o + 1]; };
    auto be32 = [&](size_t o) { return (u32)d[o] << 24 | (u32)d[o + 1] << 16 | (u32)d[o + 2] << 8 | d[o + 3]; };
    u32 word = be32(8);
    int bank = word == 0xF310 ? 1 : word == 0xF321 ? 2 : word == 0xF332 ? 3 : 0;
    i.scenario = scenario_of_bank(bank);
    const size_t gs = 12;
    i.play_seconds = be32(gs + 4) / 60;
    int scene = (int)be16(gs + 0x10), leader = d[gs + 0x100];
    bool mark = d.size() >= 0x49BC && !memcmp(&d[0x494C], "SF3D", 4);
    if (mark) {
        i.leader = name_of(&d[0x496C], 14);
        i.place = name_of(&d[0x49A4], 24);
        if (leader <= 59 && 0x35D8 + 83 * (size_t)leader + 4 < d.size()) i.level = d[0x35D8 + 83 * (size_t)leader + 4];
    } else if (leader <= 59 && d.size() >= 0x35D8 + 60 * 0xB0) {
        size_t rec = 0x35D8 + 0xB0 * (size_t)leader;
        i.leader = name_of(&d[rec], 15);
        i.level = d[rec + 0x13];
    }
    if (i.place.empty()) {
        const char *pl = snap_place(bank, scene);
        i.place = pl ? pl : "Scene " + std::to_string(scene);
    }
    i.readable = true;
    return true;
}

#if UINTPTR_MAX > 0xFFFFFFFFu

// ---- the native stack: moving onto another one ----
// snap_stack_call(top, fn, arg, limit): fn(arg) on the stack [limit, top) (16-aligned top), back when fn returns. On
// Windows the thread's stack bounds in its TEB (StackBase gs:8, StackLimit gs:16, DeallocationStack gs:0x1478) follow,
// as Boost.Context's switch does: the system's stack probes and its exception dispatch check frames against them.
// snap_stack_jump(top, fn, arg): fn(arg) on the stack whose top is top, never back (the restore's own stack).
extern "C" void snap_stack_call_asm(void *top, void (*fn)(void *), void *arg, void *limit);
extern "C" void snap_stack_jump_asm(void *top, void (*fn)(void *), void *arg);
#ifdef _WIN32
__asm__(".text\n"
        ".globl snap_stack_call_asm\n"
        ".def snap_stack_call_asm; .scl 2; .type 32; .endef\n"
        "snap_stack_call_asm:\n"
        "    pushq %rbp\n"
        "    movq %rsp, %rbp\n"
        "    pushq %gs:0x08\n"
        "    pushq %gs:0x10\n"
        "    pushq %gs:0x1478\n"
        "    movq %rcx, %gs:0x08\n"
        "    movq %r9, %gs:0x10\n"
        "    movq %r9, %gs:0x1478\n"
        "    movq %rsp, %rax\n"
        "    movq %rcx, %rsp\n"
        "    pushq %rax\n"
        "    subq $40, %rsp\n"
        "    movq %r8, %rcx\n"
        "    callq *%rdx\n"
        "    addq $40, %rsp\n"
        "    popq %rsp\n"
        "    popq %gs:0x1478\n"
        "    popq %gs:0x10\n"
        "    popq %gs:0x08\n"
        "    popq %rbp\n"
        "    retq\n"
        ".globl snap_stack_jump_asm\n"
        ".def snap_stack_jump_asm; .scl 2; .type 32; .endef\n"
        "snap_stack_jump_asm:\n"
        "    movq %rcx, %rsp\n"
        "    subq $32, %rsp\n"
        "    movq %r8, %rcx\n"
        "    callq *%rdx\n"
        "    ud2\n");
#else
// (System V: rdi, rsi, rdx, rcx; no TEB. UNTESTED until the Linux phase)
__asm__(".text\n"
        ".globl snap_stack_call_asm\n"
        "snap_stack_call_asm:\n"
        "    pushq %rbp\n"
        "    movq %rsp, %rbp\n"
        "    movq %rsp, %rax\n"
        "    movq %rdi, %rsp\n"
        "    pushq %rax\n"
        "    subq $8, %rsp\n"
        "    movq %rdx, %rdi\n"
        "    callq *%rsi\n"
        "    addq $8, %rsp\n"
        "    popq %rsp\n"
        "    popq %rbp\n"
        "    retq\n"
        ".globl snap_stack_jump_asm\n"
        "snap_stack_jump_asm:\n"
        "    movq %rdi, %rsp\n"
        "    movq %rdx, %rdi\n"
        "    callq *%rsi\n"
        "    ud2\n");
#endif

void snap_stack_call(void *top, void (*fn)(void *), void *arg, void *limit) { snap_stack_call_asm(top, fn, arg, limit); }

// the top KEEP bytes of the game stack are the run's own: snap_stack_call's saved pointer to the system stack the thread
// began on (written before anything of the game's)
static const size_t KEEP = 16;
static const size_t RESTORE_STACK = 0x100000;     // the area's lowest MB: the restore's own stack (memmap.cpp GAME_STACK_AT)

// ---- the program that made a save ----
// its code: a hash of the image's code sections as loaded (no relocation: the program is linked at a fixed base), the
// image's size and link time; a save of another build would jump into other code
static uint64_t build_hash(void)
{
    static uint64_t h;
    if (h) return h;
    uint64_t x = 0xCBF29CE484222325ull;
#ifdef _WIN32
    const uint8_t *base = (const uint8_t *)GetModuleHandleW(NULL);
    const IMAGE_DOS_HEADER *dos = (const IMAGE_DOS_HEADER *)base;
    const IMAGE_NT_HEADERS64 *nt = (const IMAGE_NT_HEADERS64 *)(base + dos->e_lfanew);
    x = (x ^ nt->FileHeader.TimeDateStamp) * 0x100000001B3ull;
    x = (x ^ nt->OptionalHeader.SizeOfImage) * 0x100000001B3ull;
    const IMAGE_SECTION_HEADER *sec = IMAGE_FIRST_SECTION(nt);
    for (unsigned i = 0; i < nt->FileHeader.NumberOfSections; i++) {
        if (!(sec[i].Characteristics & IMAGE_SCN_CNT_CODE)) continue;
        const uint8_t *p = base + sec[i].VirtualAddress;
        size_t n = sec[i].Misc.VirtualSize & ~(size_t)7;
        for (size_t k = 0; k < n; k += 8) {
            uint64_t w;
            memcpy(&w, p + k, 8);
            x = (x ^ w) * 0x100000001B3ull;
        }
    }
#endif
    h = x ? x : 1;
    return h;
}

static uint64_t image_base(void)
{
#ifdef _WIN32
    return (uint64_t)(uintptr_t)GetModuleHandleW(NULL);
#else
    return 0;
#endif
}

static uint64_t stack_top(void)
{
    size_t n;
    uint8_t *lo = (uint8_t *)mem_game_stack(&n);
    return lo ? (uint64_t)(uintptr_t)(lo + n) : 0;
}

bool snap_available(std::string *why)
{
    size_t n;
#ifndef _WIN32
    if (why) *why = "PC saves are not made on this system yet";
    return false;
#endif
    if (!mem_fixed() || !mem_game_stack(&n)) {
        if (why) *why = "PC saves are off this run: the memory layout they need was not available";
        return false;
    }
    return true;
}

// ---- packing: zero pages left out, the rest as LZ77 sequences (an LZ4-like format of our own) ----
static void put_len(std::vector<uint8_t> &o, size_t l)
{
    while (l >= 255) { o.push_back(255); l -= 255; }
    o.push_back((uint8_t)l);
}

static void lz_pack(const uint8_t *s, size_t n, std::vector<uint8_t> &o)
{
    const int HB = 16;
    std::vector<uint32_t> ht((size_t)1 << HB, 0xFFFFFFFFu);
    size_t i = 0, anchor = 0;
    auto seq = [&](size_t lit_from, size_t lit, size_t off, size_t m) {
        size_t ml = m ? m - 4 : 0;
        o.push_back((uint8_t)((std::min<size_t>(lit, 15) << 4) | std::min<size_t>(ml, 15)));
        if (lit >= 15) put_len(o, lit - 15);
        o.insert(o.end(), s + lit_from, s + lit_from + lit);
        if (!m) return;
        o.push_back((uint8_t)off);
        o.push_back((uint8_t)(off >> 8));
        if (ml >= 15) put_len(o, ml - 15);
    };
    while (n >= 8 && i + 8 <= n) {
        uint32_t v;
        memcpy(&v, s + i, 4);
        uint32_t h = (v * 2654435761u) >> (32 - HB), r = ht[h];
        ht[h] = (uint32_t)i;
        uint32_t rv;
        if (r != 0xFFFFFFFFu && i - r <= 65535 && i > r && (memcpy(&rv, s + r, 4), rv == v)) {
            size_t m = 4;
            while (i + m < n && s[r + m] == s[i + m]) m++;
            seq(anchor, i - anchor, i - r, m);
            i += m;
            anchor = i;
        } else i++;
    }
    seq(anchor, n - anchor, 0, 0);
}

static bool lz_unpack(const uint8_t *s, size_t n, uint8_t *d, size_t dn)
{
    size_t i = 0, o = 0;
    auto get_len = [&](size_t &l) {
        for (;;) {
            if (i >= n) return false;
            uint8_t b = s[i++];
            l += b;
            if (b != 255) return true;
        }
    };
    while (i < n) {
        uint8_t t = s[i++];
        size_t lit = t >> 4, ml = t & 15;
        if (lit == 15 && !get_len(lit)) return false;
        if (lit > n - i || lit > dn - o) return false;
        memcpy(d + o, s + i, lit);
        i += lit;
        o += lit;
        if (i >= n) break;                       // the last sequence: literals only
        if (n - i < 2) return false;
        size_t off = s[i] | (size_t)s[i + 1] << 8;
        i += 2;
        if (ml == 15 && !get_len(ml)) return false;
        ml += 4;
        if (!off || off > o || ml > dn - o) return false;
        for (size_t k = 0; k < ml; k++, o++) d[o] = d[o - off];
    }
    return o == dn;
}

static uint32_t crc32(const uint8_t *p, size_t n, uint32_t c = 0)
{
    static uint32_t t[256];
    if (!t[1])
        for (uint32_t i = 0; i < 256; i++) {
            uint32_t v = i;
            for (int k = 0; k < 8; k++) v = v & 1 ? 0xEDB88320u ^ (v >> 1) : v >> 1;
            t[i] = v;
        }
    c = ~c;
    for (size_t i = 0; i < n; i++) c = t[(c ^ p[i]) & 255] ^ (c >> 8);
    return ~c;
}

// ---- the parts of the platform with state of their own (snapshot.h) ----
struct Part { const char *name; void (*fn)(SnapIO &); };
void sched_snap(SnapIO &), mem_snap(SnapIO &), io_snap(SnapIO &), disp_snap(SnapIO &), kept_snap(SnapIO &),
    slave_snap(SnapIO &), sglnative_snap(SnapIO &), onchip_snap(SnapIO &), bios_snap(SnapIO &), game_abi_snap(SnapIO &),
    switches_snap(SnapIO &), vdp1fb_snap(SnapIO &), pad_snap(SnapIO &), standin_snap(SnapIO &), sglbuf_snap(SnapIO &),
    savewide_snap(SnapIO &), cd_snap(SnapIO &), sound_snap(SnapIO &);   // (gamecopy_snap: gamecopy.h)
// (switches before the units: residency's gates read them)
static const Part snap_parts[] = {
    {"sched", sched_snap},       {"mem", mem_snap},           {"io", io_snap},           {"switches", switches_snap},
    {"disp", disp_snap},         {"kept", kept_snap},         {"slave", slave_snap},     {"sglnative", sglnative_snap},
    {"onchip", onchip_snap},     {"bios", bios_snap},         {"game_abi", game_abi_snap}, {"vdp1fb", vdp1fb_snap},
    {"pad", pad_snap},           {"standin", standin_snap},   {"sglbuf", sglbuf_snap},   {"savewide", savewide_snap},
    {"cd", cd_snap},             {"sound", sound_snap},       {"gamecopy", gamecopy_snap},
};
// after a load: what this run keeps of its own and rebuilds (the scene list's tap starts afresh, as after a soft reset;
// the translation values follow the campaign now in memory)
s64 io_rtc_seconds(void);
void io_rtc_keep(s64 t);
void sgltap_restart(void);
void trv_frame(void);
void snow_tab_fill(void);          // (snowtab.cpp) the install's snow table over the save's (PSN1 A)

// ---- the file ----
// head (FileHead), then the payload: sections of a 4-byte tag and a u64 length each
static const char MAGIC[8] = {'S', 'F', '3', 'P', 'C', 'S', 'V', '1'};
static const uint32_t VERSION = 1;
struct FileHead {
    char magic[8];
    uint32_t head_size, version;
    uint64_t build, fixed_base, image, stack_top;
    uint64_t payload_len;
    uint32_t payload_crc, scenario;
    int64_t saved;
    uint32_t play_seconds, level;
    char leader[32], place[64], detail[64];
};

static void put32(std::vector<uint8_t> &o, uint32_t v) { o.insert(o.end(), (uint8_t *)&v, (uint8_t *)&v + 4); }
static void put64(std::vector<uint8_t> &o, uint64_t v) { o.insert(o.end(), (uint8_t *)&v, (uint8_t *)&v + 8); }
static void section(std::vector<uint8_t> &o, const char tag[4], const std::vector<uint8_t> &body)
{
    o.insert(o.end(), tag, tag + 4);
    put64(o, body.size());
    o.insert(o.end(), body.begin(), body.end());
}

// the stack copy and the jump back into it (globals: after a load the frame that made them is the saved run's)
static void *g_resume_jb[5];
static std::vector<uint8_t> g_stack_img;          // a save: the copy made at the safe point; a load: the copy to put back
static uint64_t g_stack_lo;
static uint8_t *g_rs_dst;

// the save's own moment: the stack from here up copied; true when this returns into a loaded save (the frames are then
// the saved run's: nothing of the caller's but plain values may be used)
__attribute__((noinline)) static bool snap_capture(void)
{
    if (__builtin_setjmp(g_resume_jb)) return true;
    uint8_t *sp;
    __asm__ volatile("movq %%rsp, %0" : "=r"(sp));
    sp = (uint8_t *)((uintptr_t)sp & ~(uintptr_t)15);
    uint8_t *top = (uint8_t *)(uintptr_t)stack_top();
    g_stack_lo = (uint64_t)(uintptr_t)sp;
    g_stack_img.assign(sp, top);
    return false;
}

static void restore_tail(void *)
{
    memcpy(g_rs_dst, g_stack_img.data(), g_stack_img.size() - KEEP);
    __builtin_longjmp(g_resume_jb, 1);
}

static void fill_head(FileHead &h)
{
    memset(&h, 0, sizeof h);
    memcpy(h.magic, MAGIC, 8);
    h.head_size = sizeof h;
    h.version = VERSION;
    h.build = build_hash();
    h.fixed_base = mem_fixed_base();
    h.image = image_base();
    h.stack_top = stack_top();
    h.saved = (int64_t)time(nullptr);
    h.play_seconds = snap_save_info.play_seconds;
    h.level = (uint32_t)snap_save_info.level;
    h.scenario = (uint32_t)snap_save_info.scenario;
    snprintf(h.leader, sizeof h.leader, "%s", snap_save_info.leader.c_str());
    snprintf(h.place, sizeof h.place, "%s", snap_save_info.place.c_str());
    snprintf(h.detail, sizeof h.detail, "%s", snap_save_info.detail.c_str());
}

// (SL6) a game save's copy: its tie, the payload's first section (GSAV: "GSV1", device, name 12, date, size, CRC-32, FNV-1a)
static void tie_section(std::vector<uint8_t> &pay, const SnapTie &t)
{
    std::vector<uint8_t> body;
    body.insert(body.end(), {'G', 'S', 'V', '1'});
    put32(body, (uint32_t)t.dev);
    body.insert(body.end(), t.name, t.name + 12);
    put32(body, t.date);
    put32(body, t.size);
    put32(body, t.crc);
    put64(body, t.fnv);
    section(pay, "GSAV", body);
}

// (SL6) the run's setup: its code units (dispatch.cpp disp_unit_id), the section after a copy's tie (else the first).
// A save made with other units (another install, disc or set of mods: the save folder is shared by default) is refused
// before anything of the running game is replaced, and the lists say so (snap_read_info)
static const char *SETUP_WHY = "made with another setup of the game (another install, disc or mods): it can't be loaded here";
static void unit_section(std::vector<uint8_t> &pay)
{
    std::vector<uint8_t> body;
    uint32_t n;
    uint64_t h;
    disp_unit_id(&n, &h);
    body.insert(body.end(), {'U', 'N', 'T', '1'});
    put32(body, n);
    put64(body, h);
    section(pay, "UNIT", body);
}
static bool unit_same(const uint8_t *b)              // (the section's 16 bytes)
{
    uint32_t n, n2;
    uint64_t h, h2;
    memcpy(&n, b + 4, 4);
    memcpy(&h, b + 8, 8);
    disp_unit_id(&n2, &h2);
    return !memcmp(b, "UNT1", 4) && n == n2 && h == h2;
}

// the payload of a save just captured: the memory, the parts, the stack (a copy's tie first, then the setup)
static void build_payload(std::vector<uint8_t> &pay, const SnapTie *tie = nullptr)
{
    std::vector<uint8_t> body;
    if (tie) tie_section(pay, *tie);
    unit_section(pay);
    u32 at, size;
    u8 *host;
    bool io;
    const u32 PG = 0x1000;
    for (int i = 0; mem_range(i, &at, &host, &size, &io); i++) {
        body.clear();
        put32(body, at);
        put32(body, size);
        body.push_back(io);
        u32 np = (size + PG - 1) / PG;
        std::vector<uint8_t> bits((np + 7) / 8, 0), raw;
        for (u32 p = 0; p < np; p++) {
            const u8 *q = host + (size_t)p * PG;
            u32 len = std::min(PG, size - p * PG);
            bool z = true;
            for (u32 k = 0; k < len && z; k += 8) { uint64_t w = 0; memcpy(&w, q + k, std::min<u32>(8, len - k)); z = !w; }
            if (z) continue;
            bits[p >> 3] |= (uint8_t)(1 << (p & 7));
            raw.insert(raw.end(), q, q + len);
        }
        body.insert(body.end(), bits.begin(), bits.end());
        put64(body, raw.size());
        lz_pack(raw.data(), raw.size(), body);
        section(pay, "MEMR", body);
    }
    for (const Part &pt : snap_parts) {
        std::vector<uint8_t> st;
        SnapIO io2;
        io2.out = &st;
        pt.fn(io2);
        body.clear();
        body.push_back((uint8_t)strlen(pt.name));
        body.insert(body.end(), pt.name, pt.name + strlen(pt.name));
        put64(body, st.size());
        lz_pack(st.data(), st.size(), body);
        section(pay, "PART", body);
    }
    body.clear();
    put64(body, g_stack_lo);
    for (int k = 0; k < 5; k++) put64(body, (uint64_t)(uintptr_t)g_resume_jb[k]);
    put64(body, g_stack_img.size());
    lz_pack(g_stack_img.data(), g_stack_img.size(), body);
    section(pay, "STAK", body);
}

static bool write_file(const std::string &path, const std::vector<uint8_t> &pay, std::string &err)
{
    FileHead h;
    fill_head(h);
    h.payload_len = pay.size();
    h.payload_crc = crc32(pay.data(), pay.size());
    fs::path p = fs::u8path(path), tmp = fs::u8path(path + ".tmp");
    {
        std::ofstream f(tmp, std::ios::binary | std::ios::trunc);
        if (!f) { err = "the save could not be written (" + path + ")"; return false; }
        f.write((const char *)&h, sizeof h);
        f.write((const char *)pay.data(), (std::streamsize)pay.size());
        if (!f) { err = "the save could not be written (disk full?)"; return false; }
    }
    std::error_code ec;
    fs::remove(p, ec);
    fs::rename(tmp, p, ec);
    if (ec) { err = "the save could not be put in place (" + ec.message() + ")"; return false; }
    return true;
}

static bool read_head(std::ifstream &f, FileHead &h)
{
    memset(&h, 0, sizeof h);
    f.read((char *)&h, sizeof h);
    return f.gcount() == (std::streamsize)sizeof h && !memcmp(h.magic, MAGIC, 8) && h.head_size == sizeof h;
}

static std::string head_why(const FileHead &h)
{
    if (h.version != VERSION) return "made by another version of the game: it can't be loaded";
    if (h.build != build_hash()) return "made by another version of the game: it can't be loaded";
    if (h.fixed_base != mem_fixed_base() || h.image != image_base() || h.stack_top != stack_top())
        return "made with another memory layout: it can't be loaded in this run";
    return "";
}

bool snap_read_info(const std::string &path, SnapInfo &info)
{
    info = SnapInfo();
    info.path = path;
    std::ifstream f(fs::u8path(path), std::ios::binary);
    FileHead h;
    if (!f || !read_head(f, h)) { info.why = "not a PC save this game can read"; return false; }
    info.leader.assign(h.leader, strnlen(h.leader, sizeof h.leader));
    info.place.assign(h.place, strnlen(h.place, sizeof h.place));
    info.detail.assign(h.detail, strnlen(h.detail, sizeof h.detail));
    info.play_seconds = h.play_seconds;
    info.level = (int)h.level;
    info.saved = h.saved;
    info.scenario = (int)h.scenario;
    info.why = head_why(h);
    for (int k = 0; k < 2 && info.why.empty(); k++) {    // (SL6) the setup: the first section, or the one after a tie
        uint8_t s[12 + 16];
        f.read((char *)s, 12);
        uint64_t len;
        memcpy(&len, s + 4, 8);
        if (f.gcount() != 12) break;
        if (!memcmp(s, "GSAV", 4) && len < 4096) { f.seekg((std::streamoff)len, std::ios::cur); continue; }
        if (memcmp(s, "UNIT", 4) || len != 16) break;
        f.read((char *)s + 12, 16);
        if (f.gcount() == 16 && !unit_same(s + 12)) info.why = SETUP_WHY;
        break;
    }
    info.readable = info.why.empty() && snap_available(nullptr);
    if (info.why.empty() && !info.readable) snap_available(&info.why);
    return true;
}

bool snap_read_tie(const std::string &path, SnapTie &t)
{
    t = SnapTie();
    std::ifstream f(fs::u8path(path), std::ios::binary);
    FileHead h;
    if (!f || !read_head(f, h)) return false;
    uint8_t s[12 + 40];
    f.read((char *)s, sizeof s);
    uint64_t len;
    memcpy(&len, s + 4, 8);
    if (f.gcount() != (std::streamsize)sizeof s || memcmp(s, "GSAV", 4) || len != 40 || memcmp(s + 12, "GSV1", 4)) return false;
    const uint8_t *b = s + 16;
    uint32_t dev;
    memcpy(&dev, b, 4);
    t.dev = (int)dev;
    memcpy(t.name, b + 4, 12);
    t.name[11] = 0;
    memcpy(&t.date, b + 16, 4);
    memcpy(&t.size, b + 20, 4);
    memcpy(&t.crc, b + 24, 4);
    memcpy(&t.fnv, b + 28, 8);
    return true;
}

std::string snap_dir(void)
{
    std::string d = saves::folder();
    if (d.empty()) return "";
    d += "pc/";
    std::error_code ec;
    fs::create_directories(fs::u8path(d), ec);
    return d;
}

// a save: captured at this safe point, then written; SNAP_LOADED when the capture returns into a loaded save
static int do_save(const std::string &path)
{
    if (!snap_available(&snap_error)) return SNAP_SAVE_FAILED;
    snap_info_now(snap_save_info, nullptr);          // its line in the lists (leader, place, battle, play time)
    if (snap_capture()) return SNAP_LOADED;
    std::vector<uint8_t> pay;
    build_payload(pay);
    g_stack_img.clear();
    g_stack_img.shrink_to_fit();
    return write_file(path, pay, snap_error) ? SNAP_SAVED : SNAP_SAVE_FAILED;
}

// (SL6) a game save's PC copy, asked for when the game wrote that save (gamecopy.cpp): SNAP_SAVED, SNAP_SAVE_FAILED,
// SNAP_GO (none asked for), or SNAP_LOADED when the capture returns into a loaded copy
static std::string g_copy_path;                      // the last copy made (the test's file)
// (the copy's path and tie are kept here, not in do_copy's frame: when a load returns into the capture, that frame is
// the saved run's, and a string of its own there would free the saved run's memory on the way out)
static std::string g_copy_to;
static SnapTie g_copy_tie;
static int do_copy(void)
{
    std::string &path = g_copy_to;
    SnapTie &tie = g_copy_tie;
    if (!gamecopy_take(path, tie)) return SNAP_GO;
    if (!snap_available(&snap_error)) return SNAP_SAVE_FAILED;
    snap_info_now(snap_save_info, nullptr);
    if (snap_capture()) return SNAP_LOADED;
    std::vector<uint8_t> pay;
    build_payload(pay, &tie);
    g_stack_img.clear();
    g_stack_img.shrink_to_fit();
    std::string name(tie.name, strnlen(tie.name, 11));
    if (!write_file(path, pay, snap_error)) {
        printf("sf3pc: the PC copy of game save %s could not be written: %s\n", name.c_str(), snap_error.c_str());
        return SNAP_SAVE_FAILED;
    }
    g_copy_path = path;
    printf("sf3pc: PC copy of game save %s made: %s\n", name.c_str(), path.c_str());
    return SNAP_SAVED;
}

// a save in memory (the test): the payload kept
static int save_mem(std::vector<uint8_t> &pay)
{
    if (snap_capture()) return SNAP_LOADED;
    pay.clear();
    build_payload(pay);
    return SNAP_SAVED;
}

// a load from a payload already checked against its head: returns only when it fails before changing anything
static int load_payload(const std::vector<uint8_t> &pay)
{
    // first pass: every section read and checked (the ranges as this run has them, the parts known, the stack in place)
    struct Mem { u32 at, size; const uint8_t *bits, *packed; uint64_t raw, plen; u8 *host; };
    std::vector<Mem> mems;
    struct PartIn { const Part *pt; const uint8_t *packed; uint64_t raw, plen; };
    std::vector<PartIn> parts;
    const uint8_t *stk = nullptr;
    uint64_t stk_len = 0, stk_plen = 0, stk_lo = 0, jb[5] = {};
    size_t i = 0, n = pay.size();
    const uint8_t *d = pay.data();
    auto bad = [&](const char *w) { snap_error = std::string("this save is damaged (") + w + ")"; return SNAP_LOAD_FAILED; };
    while (i < n) {
        if (n - i < 12) return bad("a section's head");
        char tag[4];
        memcpy(tag, d + i, 4);
        uint64_t len;
        memcpy(&len, d + i + 4, 8);
        i += 12;
        if (len > n - i) return bad("a section's length");
        const uint8_t *b = d + i, *e = d + i + len;
        i += (size_t)len;
        if (!memcmp(tag, "UNIT", 4)) {                // (SL6) the setup: refused here, before anything is replaced
            if (e - b != 16) return bad("its setup");
            if (!unit_same(b)) { snap_error = std::string("this save was ") + SETUP_WHY; return SNAP_LOAD_FAILED; }
        } else if (!memcmp(tag, "MEMR", 4)) {
            if (e - b < 9) return bad("a memory range");
            Mem m;
            memcpy(&m.at, b, 4);
            memcpy(&m.size, b + 4, 4);
            b += 9;
            u32 np = (m.size + 0xFFF) / 0x1000;
            if ((size_t)(e - b) < (np + 7) / 8 + 8) return bad("a memory range's pages");
            m.bits = b;
            b += (np + 7) / 8;
            memcpy(&m.raw, b, 8);
            b += 8;
            m.packed = b;
            m.plen = (uint64_t)(e - b);
            m.host = nullptr;
            u32 at2, size2;
            u8 *host;
            bool io;
            for (int k = 0; mem_range(k, &at2, &host, &size2, &io); k++)
                if (at2 == m.at && size2 == m.size) m.host = host;
            if (!m.host) { snap_error = "this save's memory doesn't match this run's (another cartridge setting?)"; return SNAP_LOAD_FAILED; }
            mems.push_back(m);
        } else if (!memcmp(tag, "PART", 4)) {
            if (e - b < 1) return bad("a part");
            size_t nl = b[0];
            if ((size_t)(e - b) < 1 + nl + 8) return bad("a part's name");
            std::string name((const char *)b + 1, nl);
            b += 1 + nl;
            PartIn p;
            p.pt = nullptr;
            for (const Part &pt : snap_parts)
                if (name == pt.name) p.pt = &pt;
            if (!p.pt) { snap_error = "this save has a part this game doesn't know (" + name + ")"; return SNAP_LOAD_FAILED; }
            memcpy(&p.raw, b, 8);
            p.packed = b + 8;
            p.plen = (uint64_t)(e - b - 8);
            parts.push_back(p);
        } else if (!memcmp(tag, "STAK", 4)) {
            if (e - b < 7 * 8) return bad("the stack");
            memcpy(&stk_lo, b, 8);
            memcpy(jb, b + 8, 40);
            memcpy(&stk_len, b + 48, 8);
            stk = b + 56;
            stk_plen = (uint64_t)(e - stk);
        }
    }
    size_t gsz;
    uint8_t *glo = (uint8_t *)mem_game_stack(&gsz);
    uint64_t top = stack_top();
    if (!stk || !glo || stk_lo < (uint64_t)(uintptr_t)(glo + RESTORE_STACK) || stk_lo + stk_len != top || stk_len < KEEP + 64)
        return bad("the stack's place");
    if (parts.size() != sizeof snap_parts / sizeof snap_parts[0]) return bad("the parts");
    // the stack unpacked first (it can still fail without harm)
    std::vector<uint8_t> img(stk_len);
    if (!lz_unpack(stk, stk_plen, img.data(), img.size())) return bad("the stack's bytes");
    // from here the running game is replaced
    std::vector<uint8_t> raw;
    for (const Mem &m : mems) {
        raw.resize(m.raw);
        if (!lz_unpack(m.packed, m.plen, raw.data(), raw.size())) fatal("a PC save's memory could not be unpacked after its check");
        size_t q = 0;
        u32 np = (m.size + 0xFFF) / 0x1000;
        for (u32 p = 0; p < np; p++) {
            u32 len = std::min<u32>(0x1000, m.size - p * 0x1000);
            u8 *dst = m.host + (size_t)p * 0x1000;
            if (m.bits[p >> 3] >> (p & 7) & 1) {
                if (q + len > raw.size()) fatal("a PC save's memory is shorter than its pages");
                memcpy(dst, raw.data() + q, len);
                q += len;
            } else memset(dst, 0, len);
        }
    }
    s64 clock = io_rtc_seconds();
    for (const PartIn &p : parts) {
        std::vector<uint8_t> st(p.raw);
        if (!lz_unpack(p.packed, p.plen, st.data(), st.size())) fatal("a PC save's part %s could not be unpacked", p.pt->name);
        SnapIO io;
        io.loading = true;
        io.in = st.data();
        io.len = st.size();
        p.pt->fn(io);
        if (io.bad || io.pos != io.len) fatal("a PC save's part %s did not read back whole", p.pt->name);
    }
    if (g_snap_keep_clock) io_rtc_keep(clock);
    sgltap_restart();
    trv_frame();
    snow_tab_fill();
    g_stack_img.swap(img);
    g_stack_lo = stk_lo;
    g_rs_dst = (uint8_t *)(uintptr_t)stk_lo;
    for (int k = 0; k < 5; k++) g_resume_jb[k] = (void *)(uintptr_t)jb[k];
    snap_stack_jump_asm(glo + RESTORE_STACK, restore_tail, nullptr);
    return SNAP_LOAD_FAILED;                       // (not reached)
}

static bool read_payload(const std::string &path, std::vector<uint8_t> &pay)
{
    std::ifstream f(fs::u8path(path), std::ios::binary);
    FileHead h;
    if (!f || !read_head(f, h)) { snap_error = "not a PC save this game can read"; return false; }
    snap_error = head_why(h);
    if (!snap_error.empty()) return false;
    if (h.payload_len > (uint64_t)1 << 32) { snap_error = "this save is damaged (its length)"; return false; }
    pay.resize((size_t)h.payload_len);
    f.read((char *)pay.data(), (std::streamsize)pay.size());
    if (f.gcount() != (std::streamsize)pay.size() || crc32(pay.data(), pay.size()) != h.payload_crc) {
        snap_error = "this save is damaged (its check sum)";
        return false;
    }
    return true;
}

static int do_load(const std::string &path)
{
    if (!snap_available(&snap_error)) return SNAP_LOAD_FAILED;
    static std::vector<uint8_t> pay;                 // (static: a load that works never returns here to free it)
    if (!read_payload(path, pay)) return SNAP_LOAD_FAILED;
    return load_payload(pay);
}

// ---- the test (SF3PC_SNAP_TEST) ----
static int g_t_mode;                                 // 1 mem, 2 save, 3 load
static uint32_t g_t_n, g_t_k;
static std::string g_t_file;
static std::vector<uint8_t> g_t_pay;
static std::vector<uint64_t> g_t_hash;               // frames N+1..N+K (mem: the first pass; load: the file's)
static int g_t_pass;                                 // mem: 0 before the save, 1 first pass, 2 second pass
static uint32_t g_t_bad, g_t_first_bad;
static FILE *g_t_out;
static int g_t_act;                                  // the safe point's work: 1 save (mem / file), 2 load (mem / file)
static int g_t_dev;                                  // (SL6) copy / reload: the game save's device and name
static char g_t_name[12];
static uint32_t g_t_scene, g_t_leader;               // reload: the save's scene and leader

static uint64_t frame_hash(void)
{
    static const struct { u32 a, n; } R[] = {{0x00200000, 0x100000}, {0x06000000, 0x100000}, {0x05C00000, 0x80000},
                                             {0x05E00000, 0x80000}, {0x05F00000, 0x1000}, {0x05A00000, 0x80000}};
    uint64_t x = 0xCBF29CE484222325ull;
    for (auto &r : R) {
        const u8 *p = sat_ptr(r.a);
        for (u32 k = 0; k < r.n; k += 8) { uint64_t w; memcpy(&w, p + k, 8); x = (x ^ w) * 0x100000001B3ull; }
    }
    return x;
}

static void test_init(void)
{
    static bool done;
    if (done) return;
    done = true;
    const char *e = getenv("SF3PC_SNAP_TEST");
    if (!e || !*e) return;
    std::string s = e;
    unsigned a = 0, b = 0;
    char file[1024] = "";
    if (sscanf(s.c_str(), "mem:%u:%u", &a, &b) == 2) g_t_mode = 1;
    else if (sscanf(s.c_str(), "save:%u:%u:%1023[^\n]", &a, &b, file) == 3) g_t_mode = 2;
    else if (sscanf(s.c_str(), "load:%u:%1023[^\n]", &a, file) == 2) g_t_mode = 3;
    else if (sscanf(s.c_str(), "copy:%u:%u:%d:%11[^\n]", &a, &b, &g_t_dev, g_t_name) == 4) g_t_mode = 4;
    else if (sscanf(s.c_str(), "reload:%u:%d:%11[^\n]", &a, &g_t_dev, g_t_name) == 3) g_t_mode = 5;
    else { fprintf(stderr, "sf3pc: SF3PC_SNAP_TEST=%s: mem:N:K, save:N:K:FILE, load:M:FILE, copy:N:K:DEV:NAME or reload:N:DEV:NAME\n", e); exit(2); }
    g_t_n = a;
    g_t_k = b;
    g_t_file = file;
    if (g_t_mode == 3) {
        FILE *f = fopen((g_t_file + ".hash").c_str(), "r");
        if (!f) { fprintf(stderr, "sf3pc: snap test: no %s.hash\n", file); exit(2); }
        unsigned fr, n0 = 0;
        unsigned long long h;
        while (fscanf(f, "%u %llx", &fr, &h) == 2) { if (!n0) n0 = fr - 1; g_t_hash.push_back(h); }
        fclose(f);
        g_t_k = (uint32_t)g_t_hash.size();
        g_t_n = n0;                                   // the saved frame; a is the frame the load is made at
        g_t_first_bad = a;
    }
    printf("sf3pc: snap test %s\n", e);
}

void sched_finish(const char *why);                  // sched.cpp

// at each V-blank-in (sched.cpp), after the frame's work
void snap_frame(uint32_t frame)
{
    test_init();
    if (!g_t_mode) return;
    if (g_t_mode == 5) {                             // (SL6) the restart that loads a game save
        if (g_t_pass == 0 && frame == g_t_n) {
            const saves::File *f = saves::op_find(g_t_dev, g_t_name);
            std::string why;
            if (!f || f->data.size() < 12 + 0x1A0) why = "no such game save";
            else {
                g_t_scene = (uint32_t)f->data[12 + 0x10] << 8 | f->data[12 + 0x11];
                g_t_leader = f->data[12 + 0x100];
                if (gamecopy_reload_start(g_t_dev, g_t_name, &why)) why.clear();
            }
            if (!why.empty()) { printf("sf3pc: snap test reload: FAIL (%s)\n", why.c_str()); sched_finish("snap test FAIL"); return; }
            g_t_pass = 1;
            return;
        }
        int st = g_t_pass == 1 ? gamecopy_reload_state() : RELOAD_IDLE;
        if (st == RELOAD_DONE || st == RELOAD_FAILED) {
            u32 gs = rd32(GS_PTR);
            uint32_t scene = rd16(gs + 0x10), leader = rd8(gs + 0x100);
            bool ok = st == RELOAD_DONE && scene == g_t_scene && leader == g_t_leader;
            printf("sf3pc: snap test reload: %s (frame %u: %s; scene %u, the save's %u; leader %u, the save's %u)\n", ok ? "PASS" : "FAIL",
                   frame, st == RELOAD_DONE ? "loaded" : gamecopy_reload_message().c_str(), scene, g_t_scene, leader, g_t_leader);
            sched_finish(ok ? "snap test PASS" : "snap test FAIL");
        }
        return;
    }
    if (g_t_mode == 4 && g_t_pass == 0) {            // (SL6) a game save's copy, asked for as the game's save asks for it
        if (frame == g_t_n && !gamecopy_test_copy(g_t_dev, g_t_name)) {
            printf("sf3pc: snap test copy: FAIL (no such game save, or PC saves are off)\n");
            sched_finish("snap test FAIL");
        }
        return;
    }
    if (g_t_mode == 3) {
        if (g_t_pass == 0 && frame == g_t_first_bad) { g_t_act = 2; g_snap_req |= SNAP_REQ_HOLD; g_t_first_bad = 0; return; }
        if (g_t_pass == 1 && frame > g_t_n && frame <= g_t_n + g_t_k) {
            uint64_t h = frame_hash();
            if (h != g_t_hash[frame - g_t_n - 1] && !g_t_bad++) g_t_first_bad = frame;
            if (frame == g_t_n + g_t_k) {
                printf("sf3pc: snap test load: %s (%u of %u frames differ%s)\n", g_t_bad ? "FAIL" : "PASS", g_t_bad, g_t_k,
                       g_t_bad ? (", the first " + std::to_string(g_t_first_bad)).c_str() : "");
                sched_finish(g_t_bad ? "snap test FAIL" : "snap test PASS");
            }
        }
        return;
    }
    if (g_t_pass == 0 && frame == g_t_n) { g_t_act = 1; g_snap_req |= SNAP_REQ_HOLD; return; }
    if (g_t_pass >= 1 && frame > g_t_n && frame <= g_t_n + g_t_k) {
        uint64_t h = frame_hash();
        if (g_t_mode == 2 || g_t_mode == 4) {
            if (!g_t_out) g_t_out = fopen((g_t_file + ".hash").c_str(), "w");
            if (g_t_out) fprintf(g_t_out, "%u %016llx\n", frame, (unsigned long long)h);
            if (frame == g_t_n + g_t_k) {
                if (g_t_out) fclose(g_t_out);
                printf("sf3pc: snap test %s: %s and %u frames' hashes written\n", g_t_mode == 4 ? "copy" : "save", g_t_file.c_str(), g_t_k);
                sched_finish("snap test saved");
            }
            return;
        }
        if (g_t_pass == 1) {
            g_t_hash.push_back(h);
            if (frame == g_t_n + g_t_k) { g_t_act = 2; g_snap_req |= SNAP_REQ_HOLD; }
        } else {
            if (h != g_t_hash[frame - g_t_n - 1] && !g_t_bad++) g_t_first_bad = frame;
            if (frame == g_t_n + g_t_k) {
                printf("sf3pc: snap test mem: %s (%u of %u frames differ%s)\n", g_t_bad ? "FAIL" : "PASS", g_t_bad, g_t_k,
                       g_t_bad ? (", the first " + std::to_string(g_t_first_bad)).c_str() : "");
                sched_finish(g_t_bad ? "snap test FAIL" : "snap test PASS");
            }
        }
    }
}

// ---- the safe point ----
bool kept_active(void);                              // kept.cpp
bool sched_in_irq(void);                             // sched.cpp
extern bool g_in_slave, g_slv_nat;                   // slave.cpp, sglnative.cpp
bool snap_safe(void) { return !g_in_slave && !g_slv_nat && !sched_in_irq() && !kept_active(); }

// the window's pause held at this safe point: a save or a load it asks for done here, until it lets the game go on
static void hold_loop(int outcome)
{
    if (!g_fe_snap_hold) return;
    int act = g_fe_snap_hold(outcome);
    while (act != SNAP_GO) {
        int r = act == SNAP_SAVE ? do_save(snap_save_path) : act == SNAP_LOAD ? do_load(snap_load_path) : SNAP_HELD;
        act = g_fe_snap_hold(r);
    }
}

// (SL6) a capture made outside the window's and the test's own calls (a game save's copy) returned into a loaded save:
// the one who asked for the load is told here, as its own capture would have told it
static void loaded_here(void)
{
    if (g_t_mode) {
        g_t_pass = g_t_mode == 3 ? 1 : 2;
        printf("sf3pc: snap test: loaded\n");
        return;
    }
    hold_loop(SNAP_LOADED);
}

void snap_point(void)
{
    if (!snap_safe()) return;                        // (asked again at the next entry)
    int req = g_snap_req;
    g_snap_req = 0;
    if (req & SNAP_REQ_COPY) {                       // (SL6) the game has just written a save: its PC copy, now
        int r = do_copy();
        if (r == SNAP_LOADED) { loaded_here(); return; }
        if (r == SNAP_SAVED && g_t_mode == 4 && g_t_pass == 0) {
            g_t_file = g_copy_path;
            g_t_pass = 1;
            printf("sf3pc: snap test: copy made %s\n", g_t_file.c_str());
        } else if (r == SNAP_SAVE_FAILED && g_t_mode == 4) {
            printf("sf3pc: snap test: the copy failed: %s\n", snap_error.c_str());
            sched_finish("snap test FAIL");
        }
    }
    if (!(req & SNAP_REQ_HOLD)) return;
    if (g_t_act) {                                   // the test's work
        int act = g_t_act, r;
        g_t_act = 0;
        if (act == 1) r = g_t_mode == 1 ? save_mem(g_t_pay) : do_save(g_t_file);
        else r = g_t_mode == 1 ? load_payload(g_t_pay) : do_load(g_t_file);
        if (r == SNAP_LOADED) { g_t_pass = 2; if (g_t_mode == 3) g_t_pass = 1; printf("sf3pc: snap test: loaded\n"); return; }
        if (r == SNAP_SAVED) { g_t_pass = 1; if (g_t_mode == 2) printf("sf3pc: snap test: saved %s\n", g_t_file.c_str()); return; }
        printf("sf3pc: snap test: %s failed: %s\n", act == 1 ? "the save" : "the load", snap_error.c_str());
        sched_finish("snap test FAIL");
        return;
    }
    hold_loop(SNAP_HELD);
}

#else   // the 32-bit M2 build: no PC saves

void snap_stack_call(void *, void (*fn)(void *), void *arg, void *) { fn(arg); }
bool snap_available(std::string *why) { if (why) *why = "PC saves need the 64-bit program"; return false; }
bool snap_read_info(const std::string &path, SnapInfo &info) { info = SnapInfo(); info.path = path; info.why = "PC saves need the 64-bit program"; return false; }
bool snap_read_tie(const std::string &, SnapTie &t) { t = SnapTie(); return false; }
std::string snap_dir(void) { return ""; }
void snap_frame(uint32_t) {}
void snap_point(void) { g_snap_req = 0; std::string p; SnapTie t; gamecopy_take(p, t); }
bool snap_safe(void) { return false; }

#endif
