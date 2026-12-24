// The SGL stream tap (docs/SGL_PATH.md phase SG1): the scene list of each frame, read from the command stream 1ST's
// builders write for SGL's slave, beside the original slave, which keeps running unchanged (the game's logic sees
// exactly what it sees without the tap).
//
// Where: the master writes typed commands at GBR+72 (0x060FFC48) and signals the slave (MINIT); the slave's dispatcher
// (kept SH-2 from the player's 1ST.BIN, 0x060157E4; slave.cpp runs it at each signal) reads each from GBR+68 and calls
// its handler, whose 36-byte records (a VDP1 command, its depth key in the last halfword, a link) it pushes on SGL's
// depth buckets. The tap observes the dispatcher's loop (runtime/sh2 watches, nothing traced): where it reads a
// command's type word (0x060157FC, R4 at the command) and where the handler has returned (0x0601580C, R4 at the next),
// with the slave's record cursor (GBR+52) at both, so each command's records are attributed to it without observing a
// store. Per command:
//   type 20 (an object): the object data's mesh (the cache below), the model-view matrix, the light and projection in
//     force; its records [cursor before, cursor after), in the order the handler pushed them;
//   types 24, 28 (sprites): the command's words; their records likewise;
//   type 40 (the master's ready VDP1 commands): the records it names (word 1, downward by 36, word 2 of them), pushed
//     in that order (the handler at 0x06016DD0);
//   type 4 (the frame's end): the frame state type 4 adds to the list (1ST's backdrop sprite when GBR+0xB0 bit 7, the
//     second bucket group's clip and local commands when GBR+169 bit 5, the clip and local commands it writes into
//     VDP1 VRAM 0x25C00020), the SCU DMA table it fills (*0x06021488); the frame closes;
//   anything else is state (projection 12, light 36, depth shift 52, screen 8/16, group 56, words 44-68), unless it
//   advanced the cursor (types 0, 32 and 48's slave calls: none seen; an entry of its own then).
// The bucket group of an entry is GBR+169 bit 0 when it was read (type 56 switches it).
// Hand-over: SGL's V-blank-out DMA (indirect, from type 4's table) puts the closed frame's list into VDP1 VRAM; when
// io.cpp runs an indirect DMA from that table, that frame becomes the one in VRAM (sgltap_vram_frame). The window's
// latch takes it where it takes its copy of VDP1 VRAM (where VDP1 starts drawing), so the scene list goes to the
// renderer beside that V-blank's VDP2 snapshot, as the VDP1 picture does.
//
// Mesh cache: per object data (its three addresses and counts) a copy of its bytes; each submission compares the bytes
// (memcmp) and only on a change hashes them (the content key) and decodes them, or takes the mesh of the same content
// from another address. Unused entries go after 1,024 V-blanks.
//
// --sgl-check FILE (test): gate E0 at every drawing start (a frame-buffer change with PTMR 2, as the window's latch):
// the list the exact back end (runtime/video/scene/scene_exact.h) builds from the frame in VRAM against VDP1 VRAM,
// word for word; one line per drawing start in FILE; the tap's cost per scene frame and per V-blank (TSC), the mesh
// cache's counts and the check's own build-and-compare time at exit (stdout and FILE). With --sgl-limits 1 (sglbuf.cpp) a list
// longer than VDP1's command area (scene::SGL_CMD_AREA_SLOTS) is compared over the slots VRAM holds (all but the area's last, where
// the cut put the end command) and counted equal or differ by that, and as "past the command area" in the totals (wideview).
//
// The addresses are S3's 1ST from the original disc; the builder's S1 and S2 images (their relinked 1ST) have the
// dispatcher, its handlers, the backdrop record and SGL's work area at the same addresses (checked 27 Nov 2026). The tap
// checks the dispatcher's loop instructions at its first signal and stays off (the VDP1 path) where they differ.
#include "sgltap.h"
#include "sh2.h"
#include "addrplan.h"
#include "frontend.h"
#include "../../runtime/video/scene/scene_list.h"
#include "../../runtime/video/scene/scene_exact.h"
#include "../../runtime/video/enhanced/e2.h"
#include <x86intrin.h>
#include <algorithm>
#include <chrono>
#include <cstdio>
#include <cstring>
#include <string>
#include <unordered_map>
#include <vector>

bool g_sgltap_on;
sh2::Memory &sh2_memory(void);                  // slave.cpp
u32 sched_ring(int back);                       // sched.cpp
const char *unit_resident_at(u32 a);            // dispatch.cpp
bool sglbuf_active(void);                       // sglbuf.cpp: --sgl-limits 1 moved the buffers (SGL's slots are cut at the command area)

namespace {

using scene::Rec;
using scene::SceneFrame;
using scene::Entry;

const u32 DISP_READ = 0x060157FC;               // mov.l @r4+,r0: R4 at the command's type word
const u32 DISP_BACK = 0x0601580C;               // after jsr @r1 / nop: R4 at the next command
const u32 BACKDROP = 0x06015BAC;                // 1ST's backdrop record (the dispatcher's own bytes)
const u32 DMA_TABLE = 0x06021488;               // SGL's SCU DMA table pointer (type 4 fills it from here)
const u32 GAME_FRAME = 0x06029A18;              // the game's frame counter
const u32 VDP1_VRAM = 0x25C00000;

inline u32 fold(u32 a) { return sh2::fold(a); }

// ---- cost (TSC; converted at the end against the steady clock) ----
bool g_timing;
u64 g_tsc0, g_t_frame, g_t_vblank;
std::chrono::steady_clock::time_point g_clock0;
std::vector<u64> g_cost_frames, g_cost_vblanks, g_cost_check;
u32 g_vblank_cmds;
enum { P_SIGNAL, P_READ, P_OBJECT, P_PRIM, P_OTHER, P_STATE, P_CLOSE, P_DMA, P_N };
const char *PART_NAMES[P_N] = {"signal", "read", "object", "2D", "sprite/other", "state", "close", "DMA"};
u64 g_part_ticks[P_N], g_part_calls[P_N];
struct Timed {
    u64 t;
    int part;
    explicit Timed(int p) : t(g_timing ? __rdtsc() : 0), part(p) {}
    ~Timed() {
        if (!g_timing) return;
        u64 d = __rdtsc() - t;
        g_t_frame += d; g_t_vblank += d;
        g_part_ticks[part] += d; g_part_calls[part]++;
    }
};

// ---- the frames ----
std::shared_ptr<SceneFrame> g_cur;
std::shared_ptr<const SceneFrame> g_closed, g_vram;
std::vector<std::shared_ptr<SceneFrame>> g_pool;
u32 g_serial;                                   // frames closed
bool g_hooks, g_off;
u32 g_submitter;
bool g_submitter_due;                           // a signal came since it was last found

struct Pending { u32 addr, type, rec0, gbr; u8 group; bool on; } g_cmd;

std::shared_ptr<SceneFrame> fresh(void)
{
    std::shared_ptr<SceneFrame> f;
    for (auto &p : g_pool)
        if (p.use_count() == 1) { f = p; break; }                     // nobody else holds it (latch, window)
    if (!f) { g_pool.push_back(std::make_shared<SceneFrame>()); f = g_pool.back(); }
    f->clear();
    f->serial = g_serial + 1;
    return f;
}

// the oldest frame anyone may still read (the one being built, the latch's, the window's)
u32 oldest_serial(void)
{
    u32 m = g_cur ? g_cur->serial : g_serial + 1;
    for (auto &p : g_pool)
        if (p.use_count() > 1 && p->serial < m) m = p->serial;
    return m;
}

// ---- the submitter: the latest function entered before the signal that is not 1ST's (its builders, helpers);
// per function address a direct-mapped cache of the residency's answer ----
u32 g_sub_addr[4096];
u8 g_sub_1st[4096];
u32 submitter(void)
{
    for (int b = 0; b < 64; b++) {
        u32 f = sched_ring(b);
        if (!f) break;
        u32 i = (f >> 1 ^ f >> 13) & 4095;
        if (g_sub_addr[i] != f) {
            const char *u = unit_resident_at(f);
            size_t n = u ? strlen(u) : 0;
            g_sub_addr[i] = f;
            g_sub_1st[i] = n >= 4 && !strcmp(u + n - 4, "_1st");
        }
        if (!g_sub_1st[i]) return f;
    }
    return 0;
}

// ---- (R9) X014's combat models: the model a part belongs to, for the interpolator's model hold (a model one of whose parts turns
// past model_cut keeps A's pose in the in-between: docs/SGL_PATH.md 9.33). x014_part_draw (0x06095950) draws the parts of the model
// *0x0609CFCC (set by x014_model_render); each part's polygons follow its call of x014_ramp_of (0x06098AA8), the entry's submitter ----
const u32 X014_RAMP_OF = 0x06098AA8, X014_MODEL = 0x0609CFCC;
u32 g_x014_serial = ~0u;
bool g_x014;
u32 x014_model_of(void)
{
    if (g_x014_serial != g_serial) {                    // X014 resident there (looked up once a list)
        g_x014_serial = g_serial;
        const char *u = unit_resident_at(X014_RAMP_OF);
        size_t n = u ? strlen(u) : 0;
        g_x014 = n >= 5 && !strcmp(u + n - 5, "_x014");
    }
    if (!g_x014) return 0;
    const u32 m = rd32(X014_MODEL);
    return mem_mapped(m) && !is_io(m) ? m : 0;
}

// ---- the mesh cache ----
// Slots in an open-addressed table keyed by the object data's three addresses and counts; each holds a copy of the
// data's bytes (in one arena) and the mesh of that content. A submission compares its bytes with the copy; only when
// they differ are they copied, hashed (the content key) and the mesh looked up by the key or decoded. Meshes belong to
// g_meshes (by content key); one no slot names any more goes to g_grave and is freed once every frame made up to then
// has been let go (frames name meshes by pointer: no reference counts on the way).
struct MSlot {
    u32 pts = 0, pol = 0, att = 0;              // empty: pts == 0
    u64 n = 0;                                  // npoints << 32 | npolys
    u32 seen = 0, off = 0, len = 0;
    u64 key = 0;
    const scene::Mesh *mesh = nullptr;
};
std::vector<MSlot> g_slots(4096);
u32 g_slots_used;
std::vector<u8> g_arena;
std::unordered_map<u64, std::unique_ptr<scene::Mesh>> g_meshes;
std::vector<std::pair<u32, std::unique_ptr<scene::Mesh>>> g_grave;   // (the frame serial it left at, the mesh)
u64 g_m_lookups, g_m_same, g_m_hashed, g_m_decoded, g_m_shared, g_m_bad, g_m_bytes, g_m_ticks;
u32 g_m_swept;

// a host pointer to [a, a + n) when it is one mapped stretch of memory: inside one MB of the map, or over several MBs whose
// map words are all the same (one host buffer: the PC extension region is one, so a mesh array there may span 1 MB blocks;
// two regions never share a map word unless their host bytes really are consecutive)
const u8 *range(u32 a, u32 n)
{
    if (!n) return nullptr;
    u32 e = a + n - 1;
    if (e < a || !mem_mapped(a) || is_io(a)) return nullptr;
    for (u32 m = (a >> 20) + 1; m <= (e >> 20); m++)
        if (pc_memmap[m] != pc_memmap[a >> 20]) return nullptr;
    return sat_ptr(a);
}

u64 hash64(const u8 *p, size_t n)
{
    u64 h = 0xCBF29CE484222325ull;
    size_t i = 0;
    for (; i + 8 <= n; i += 8) { u64 w; memcpy(&w, p + i, 8); h = (h ^ w) * 0x100000001B3ull; h ^= h >> 29; }
    for (; i < n; i++) h = (h ^ p[i]) * 0x100000001B3ull;
    h ^= h >> 32; h *= 0xD6E8FEB86659FD93ull; h ^= h >> 32;
    return h ? h : 1;
}

inline s32 be32s(const u8 *p) { return (s32)((u32)p[0] << 24 | (u32)p[1] << 16 | (u32)p[2] << 8 | p[3]); }
inline u16 be16(const u8 *p) { return (u16)(p[0] << 8 | p[1]); }

const scene::Mesh *mesh_of(u64 key, const u8 *pt, u32 npts, const u8 *pl, const u8 *at, u32 npol)
{
    std::unique_ptr<scene::Mesh> &slot = g_meshes[key];
    if (slot) { g_m_shared++; return slot.get(); }
    g_m_decoded++;
    slot.reset(new scene::Mesh());
    scene::Mesh *m = slot.get();
    m->key = key;
    m->points.resize(npts);
    for (u32 k = 0; k < npts; k++) m->points[k] = {be32s(pt + 12 * k), be32s(pt + 12 * k + 4), be32s(pt + 12 * k + 8)};
    m->polys.resize(npol);
    m->mats.resize(npol);
    for (u32 k = 0; k < npol; k++) {
        const u8 *q = pl + 20 * k, *a = at + 12 * k;
        scene::Poly &p = m->polys[k];
        for (int i = 0; i < 3; i++) p.n[i] = be32s(q + 4 * i);
        for (int i = 0; i < 4; i++) p.v[i] = be16(q + 12 + 2 * i);
        m->mats[k] = {a[0], a[1], (u32)be16(a + 2), be16(a + 4), be16(a + 6), be16(a + 8), be16(a + 10)};
    }
    return m;
}

inline u32 slot_hash(u32 pts, u32 pol, u32 att, u64 n)
{
    u32 h = pts * 0x9E3779B1u ^ (pol * 0x85EBCA77u) ^ (att * 0xC2B2AE3Du) ^ (u32)n ^ (u32)(n >> 32) * 0x27D4EB2Fu;
    return h ^ h >> 15;
}

MSlot *slot_find(u32 pts, u32 pol, u32 att, u64 n)
{
    u32 mask = (u32)g_slots.size() - 1;
    for (u32 i = slot_hash(pts, pol, att, n) & mask;; i = (i + 1) & mask) {
        MSlot &s = g_slots[i];
        if (!s.pts || (s.pts == pts && s.pol == pol && s.att == att && s.n == n)) return &s;
    }
}

void slots_rebuild(size_t cap, u32 drop_before);

void mesh_ref(scene::MeshRef &r, u32 npts, u32 pts, u32 npol, u32 pol, u32 att)
{
    r.points = pts; r.polys = pol; r.attrs = att;
    r.npoints = npts; r.npolys = npol;
    g_m_lookups++;
    // no count cap: each array must be one mapped stretch (range() checks the real bytes; the 64-bit products keep a
    // wild count from wrapping, so it fails the range test instead of reading past mapped memory)
    const u8 *pt = (u64)npts * 12 <= 0xFFFFFFFFull ? range(pts, (u32)(npts * 12)) : nullptr;
    const u8 *pl = (u64)npol * 20 <= 0xFFFFFFFFull ? range(pol, (u32)(npol * 20)) : nullptr;
    const u8 *at = (u64)npol * 12 <= 0xFFFFFFFFull ? range(att, (u32)(npol * 12)) : nullptr;
    if (!pt || !pl || !at || !pts) { g_m_bad++; return; }
    u32 n0 = npts * 12, n1 = npol * 20, n2 = npol * 12, len = n0 + n1 + n2;
    u64 no = (u64)npts << 32 | npol;
    g_m_bytes += len;
    MSlot *s = slot_find(pts, pol, att, no);
    if (s->pts) {
        s->seen = g_frames;
        const u8 *c = g_arena.data() + s->off;
        if (s->len == len && !memcmp(c, pt, n0) && !memcmp(c + n0, pl, n1) && !memcmp(c + n0 + n1, at, n2)) {
            g_m_same++;
            r.key = s->key; r.mesh = s->mesh;
            return;
        }
    } else {
        if ((g_slots_used + 1) * 10 > g_slots.size() * 7) {         // 70 % full: twice the size
            slots_rebuild(g_slots.size() * 2, 0);
            s = slot_find(pts, pol, att, no);
        }
        g_slots_used++;
        *s = MSlot();
        s->pts = pts; s->pol = pol; s->att = att; s->n = no;
        s->seen = g_frames;
    }
    if (s->len != len) { s->off = (u32)g_arena.size(); s->len = len; g_arena.resize(g_arena.size() + len); }
    u8 *c = g_arena.data() + s->off;
    memcpy(c, pt, n0);
    memcpy(c + n0, pl, n1);
    memcpy(c + n0 + n1, at, n2);
    s->key = hash64(c, len);
    g_m_hashed++;
    s->mesh = mesh_of(s->key, pt, npts, pl, at, npol);
    r.key = s->key; r.mesh = s->mesh;
}

// the table again at cap slots, without those unused since drop_before, with the arena packed
void slots_rebuild(size_t cap, u32 drop_before)
{
    std::vector<MSlot> old;
    old.swap(g_slots);
    g_slots.assign(cap, MSlot());
    std::vector<u8> arena;
    arena.reserve(g_arena.size());
    g_slots_used = 0;
    for (const MSlot &o : old) {
        if (!o.pts || o.seen < drop_before) continue;
        MSlot *s = slot_find(o.pts, o.pol, o.att, o.n);
        *s = o;
        s->off = (u32)arena.size();
        arena.insert(arena.end(), g_arena.begin() + o.off, g_arena.begin() + o.off + o.len);
        g_slots_used++;
    }
    g_arena.swap(arena);
}

// every 1,024 V-blanks: slots unused that long go; meshes no slot names go to the grave
void mesh_sweep(void)
{
    slots_rebuild(g_slots.size(), g_frames > 1024 ? g_frames - 1024 : 0);
    std::unordered_map<u64, bool> named;
    for (const MSlot &s : g_slots) if (s.pts && s.mesh) named[s.key] = true;
    u32 now = g_cur ? g_cur->serial : g_serial + 1;
    for (auto it = g_meshes.begin(); it != g_meshes.end();)
        if (!named.count(it->first)) { g_grave.emplace_back(now, std::move(it->second)); it = g_meshes.erase(it); }
        else ++it;
}

// meshes in the grave whose last possible reader is gone (at each frame's close)
void grave_free(void)
{
    if (g_grave.empty()) return;
    u32 oldest = oldest_serial();
    size_t k = 0;
    for (auto &g : g_grave)
        if (g.first >= oldest) g_grave[k++] = std::move(g);
    g_grave.resize(k);
}

// ---- the dispatcher's loop ----
// SG6: a command's record count is bounded by 1 << 20 (an arbitrary sanity bound well past any list; was 4,096), the
// span in 36-byte steps (the slave's record size)
constexpr u32 REC_MAX = 1u << 20;
inline u32 rec_span_count(u32 span) { return span % 36 == 0 && span < 36 * REC_MAX ? span / 36 : 0; }
inline bool prim_cnt_ok(u32 cnt) { return cnt <= REC_MAX; }
void copy_rec(Rec &r, u32 a)
{
    const u8 *p = range(a, 32);
    if (p) memcpy(r.w, p, 32); else memset(r.w, 0, 32);
}

// a command is about to run (a: its type word; g: GBR). Native slave (SG5): the handler's wrapper calls it, and the
// records come from sgl_pc_record's hook (g_hr) instead of the cursor
FILE *g_chk;
bool g_native;
struct HookRec { u32 rec, cmd, k; u8 w[32]; };
std::vector<HookRec> g_hr;                      // the records the current command has put in their lists, in order
u64 g_hr_cmds, g_hr_checked, g_hr_bad;          // commands with hooked records; --sgl-check: hooked vs the cursor's

void cmd_begin(u32 a, u32 g)
{
    Timed t(P_READ);
    g_hr.clear();
    g_cmd = Pending{a, rd32(a), fold(rd32(fold(g + 52))), g, (u8)(rd8(fold(g + 169)) & 1), true};
    if ((g_cmd.type & 124) == 20) {                         // an object: its cache slot fetched while the handler runs
        u32 npts = rd32(a + 4), npol = rd32(a + 12);
        u32 i = slot_hash(fold(rd32(a + 8)), fold(rd32(a + 16)), fold(rd32(a + 20)), npts << 16 | npol) &
                ((u32)g_slots.size() - 1);
        const MSlot &s = g_slots[i];                        // (one wait here instead of two after the handler)
        if (s.pts && (size_t)s.off + s.len <= g_arena.size()) {      // the copy too, where the slot is this object's
            const u8 *q = g_arena.data() + s.off;
            for (u32 k = 0; k < s.len && k < 1024; k += 64) __builtin_prefetch(q + k);
        }
    }
    if ((g_cmd.type & 124) == 4) {                          // the frame's end: what type 4 reads before it walks
        scene::FrameState &st = g_cur->st;
        st.backdrop = (rd8(fold(g + 0xB0)) & 0x80) != 0;
        copy_rec(st.backdrop_cmd, BACKDROP);
        st.mid = (rd8(fold(g + 169)) & 0x20) != 0;
        copy_rec(st.mid_cmd[0], fold(g + 0x300));
        copy_rec(st.mid_cmd[1], fold(g + 0x32C));
        st.dma_table = rd32(DMA_TABLE);
    }
}

// the float front end's reads of Saturn memory (the polygon-mode table, SGL's texture table)
u32 enh_rd32(u32 a, void *) { return mem_mapped(a) && !is_io(a) ? rd32(a) : 0; }
const enh::Reader g_enh_reader = {enh_rd32, nullptr};

void cmd_end(u32 next)
{
    Timed t(P_STATE);
    if (!g_cmd.on) return;
    g_cmd.on = false;
    SceneFrame &f = *g_cur;
    u32 a = g_cmd.addr, g = g_cmd.gbr, type = g_cmd.type & 124, k = type / 4;
    f.commands++;
    if (k < 18) f.by_type[k]++;
    g_vblank_cmds++;
    if (type == 4) {                                        // close the frame
        t.part = P_CLOSE;
        scene::FrameState &st = f.st;
        memcpy(st.head, sat_ptr(VDP1_VRAM), sizeof st.head);     // the clip and local commands as type 4 left them
        st.focal = (s32)rd32(fold(g + 108));
        st.depth_offset = (s32)rd32(fold(g + 104));
        st.depth_shift = rd8(fold(g + 173));
        for (int i = 0; i < 3; i++) st.light[i] = (s32)rd32(fold(g + 88 + 4 * i));
        st.window[0] = (s32)rd32(fold(g + 140));
        st.window[1] = (s32)rd32(fold(g + 156));
        f.serial = ++g_serial;
        f.vblank = g_frames;
        f.logic_frame = rd32(GAME_FRAME);
        enh::frame_close(f, g_enh_reader);                       // --sgl-e2: the float front end against these records; --sgl-enhanced: kept for the renderer
        g_closed = g_cur;
        g_cur = fresh();
        grave_free();
        if (g_timing) { g_cost_frames.push_back(g_t_frame); g_t_frame = 0; }
        return;
    }
    // the slave's records: the cursor's advance (types 44 and 4 move it to the other half of the record buffer, the
    // screen set-up 8 / 16 may set it: those are not records)
    u32 rec1 = fold(rd32(fold(g + 52)));
    bool emits = type == 20 || type == 24 || type == 28 || type == 0 || type == 32 || type == 48;
    u32 nrec = emits && rec1 > g_cmd.rec0 ? rec_span_count(rec1 - g_cmd.rec0) : 0;
    if (g_native) {                                         // the records the native slave handed over, as it pushed them
        if (!g_hr.empty()) g_hr_cmds++;
        if (g_chk) {                                        // --sgl-check: the same records by the cursor's arithmetic
            u32 want = type == 40 ? rd32(a + 8) : nrec;
            bool bad = want != g_hr.size();
            if (!bad && type != 40 && nrec) {
                const u8 *q = range(g_cmd.rec0, 36 * nrec);
                for (u32 i = 0; i < nrec && q && !bad; i++) bad = memcmp(q + 36 * i, g_hr[i].w, 32) != 0;
            }
            if (!bad && type == 40 && want) {
                u32 top = fold(rd32(a + 4));
                for (u32 i = 0; i < want && !bad; i++) {
                    const u8 *q = range(top - 36 * i, 32);
                    bad = !q || memcmp(q, g_hr[i].w, 32) != 0;
                }
            }
            g_hr_checked++;
            g_hr_bad += bad;
        }
        if (type != 40) nrec = emits ? (u32)g_hr.size() : 0;
    }
    u8 kind = type == 20 ? scene::OBJECT : type == 24 || type == 28 ? scene::SPRITE : type == 40 ? scene::PRIM2D
            : nrec ? scene::OTHER : 0;
    if (!kind) return;                                      // state
    t.part = kind == scene::OBJECT ? P_OBJECT : kind == scene::PRIM2D ? P_PRIM : P_OTHER;
    f.entries.emplace_back();
    Entry &e = f.entries.back();
    e.seq = (u32)f.entries.size() - 1;
    e.kind = kind;
    e.type = (u8)type;
    e.group = g_cmd.group;
    e.cmd = a;
    if (g_submitter_due) { g_submitter = submitter(); g_submitter_due = false; }
    e.submitter = g_submitter;
    if (kind == scene::OBJECT && e.submitter == X014_RAMP_OF) e.x014_model = x014_model_of();
    e.depth_shift = rd8(fold(g + 173));
    e.focal = (s32)rd32(fold(g + 108));
    e.rec_first = (u32)f.recs.size();
    if (type == 40) {                                       // the master's records, pushed from word 1 downward
        u32 rec = fold(rd32(a + 4)), cnt = rd32(a + 8);
        e.words[1] = rec; e.words[2] = cnt;
        if (g_native) {
            cnt = (u32)g_hr.size();
            f.recs.resize(f.recs.size() + cnt);
            for (u32 i = 0; i < cnt; i++) memcpy(f.recs[e.rec_first + i].w, g_hr[i].w, 32);
            e.rec_count = cnt;
            return;
        }
        if (!prim_cnt_ok(cnt) || rec < 36 * cnt) cnt = 0;
        f.recs.resize(f.recs.size() + cnt);
        const u8 *p = cnt ? range(rec - 36 * (cnt - 1), 36 * (cnt - 1) + 32) : nullptr;
        for (u32 i = 0; i < cnt; i++)
            if (p) memcpy(f.recs[e.rec_first + i].w, p + 36 * (cnt - 1 - i), 32);
            else copy_rec(f.recs[e.rec_first + i], rec - 36 * i);
        e.rec_count = cnt;
        return;
    }
    f.recs.resize(f.recs.size() + nrec);                    // the slave's own, in the order it pushed them
    const u8 *p = nrec && !g_native ? range(g_cmd.rec0, 36 * nrec) : nullptr;
    for (u32 i = 0; i < nrec; i++)
        if (g_native) memcpy(f.recs[e.rec_first + i].w, g_hr[i].w, 32);
        else if (p) memcpy(f.recs[e.rec_first + i].w, p + 36 * i, 32);
        else copy_rec(f.recs[e.rec_first + i], g_cmd.rec0 + 36 * i);
    e.rec_count = nrec;
    if (type == 20) {
        u64 tm = g_timing ? __rdtsc() : 0;
        mesh_ref(e.mesh, rd32(a + 4), fold(rd32(a + 8)), rd32(a + 12), fold(rd32(a + 16)), fold(rd32(a + 20)));
        if (g_timing) g_m_ticks += __rdtsc() - tm;
        for (int i = 0; i < 12; i++) e.modelview[i] = (s32)rd32(a + 24 + 4 * i);
        for (int i = 0; i < 3; i++) e.light[i] = (s32)rd32(fold(g + 88 + 4 * i));
        scene::ObjState &o = e.os;                          // the words the slave tests the object's polygons with
        o.cx = (s16)rd16(fold(g + 148));
        o.cy = (s16)rd16(fold(g + 150));
        o.win = rd32(fold(g + 816));
        o.margin = rd32(fold(g + 908));
        o.fit = rd32(fold(g + 892));
        o.face = (s32)rd32(fold(g + 900));
        o.far_depth = (s16)rd16(fold(g + 160));
        o.x8 = rd32(0x0601621C);
        o.tex_table = rd32(fold(g + 60));
    } else if (kind == scene::SPRITE) {
        u32 len = (next - a) / 4;
        for (u32 i = 0; i < len && i < 9; i++) e.words[i] = rd32(a + 4 * i);
    }
}

void on_read(sh2::Cpu &c, void *) { cmd_begin(fold(c.r[4]), c.gbr); }
void on_back(sh2::Cpu &c, void *) { cmd_end(fold(c.r[4])); }

bool install(void)
{
    // the dispatcher's loop as S3's 1ST has it: mov.l @r4+,r0 at the read, jsr @r1 two instructions on, mov.l
    // @(disp,pc),r2 at the return (instruction encodings, not data)
    if (rd16(DISP_READ) != 0x6046 || rd16(DISP_READ + 12) != 0x410B || rd16(DISP_BACK) != 0xD210) {
        printf("sf3pc: SGL tap: the slave's dispatcher is not where S3's 1ST has it: the tap stays off\n");
        g_off = true;
        return false;
    }
    sh2::Memory &m = sh2_memory();
    m.set_watch(DISP_READ, on_read, nullptr, 2);
    m.set_watch(DISP_BACK, on_back, nullptr, 2);
    return true;
}

// ---- the check (gate E0) ----
scene::ExactList g_list;
u64 g_e_starts, g_e_equal, g_e_differ, g_e_none, g_e_again, g_e_long;
u32 g_e_last_serial;

void check_draw(u32 frame)
{
    g_e_starts++;
    std::shared_ptr<const SceneFrame> f = g_vram;
    if (!f) {
        g_e_none++;
        fprintf(g_chk, "%u none\n", frame);
        return;
    }
    u64 t0 = __rdtsc();
    scene::exact_build(*f, g_list);
    const bool cut = sglbuf_active();                   // VDP1 holds the command area only (sglbuf_dma_clip)
    scene::ExactMatch m = scene::exact_compare(g_list, sat_ptr(VDP1_VRAM), cut ? scene::SGL_CMD_AREA_SLOTS : scene::VDP1_VRAM_SLOTS);
    g_cost_check.push_back(__rdtsc() - t0);
    bool again = f->serial == g_e_last_serial;
    g_e_last_serial = f->serial;
    if (again) g_e_again++;
    // a list past the room: equal when every slot VRAM holds is (the cut's end command in the area's last slot, checked too)
    bool long_ok = m.too_long && m.first_diff < 0 && (!cut || (be16(sat_ptr(VDP1_VRAM) + 32 * (scene::SGL_CMD_AREA_SLOTS - 1)) & 0x8000));
    bool eq = m.equal || long_ok;
    if (m.too_long) g_e_long++;
    if (eq) g_e_equal++; else g_e_differ++;
    fprintf(g_chk, "%u %s serial %u entries %zu records %zu slots %u%s%s", frame, eq ? "equal" : "DIFFER", f->serial,
            f->entries.size(), f->recs.size(), m.slots, m.too_long ? " past the command area (its slots compared)" : "", again ? " again" : "");
    if (!m.equal && m.first_diff >= 0) {
        const u8 *v = sat_ptr(VDP1_VRAM) + 32 * m.first_diff, *b = g_list.bytes.data() + 32 * m.first_diff;
        fprintf(g_chk, " first slot %d vram", m.first_diff);
        for (int i = 0; i < 32; i += 2) fprintf(g_chk, " %04X", be16(v + i));
        fprintf(g_chk, " list");
        for (int i = 0; i < 32; i += 2) fprintf(g_chk, " %04X", be16(b + i));
    }
    fputc('\n', g_chk);
}

bool g_reported;

void at_exit(void)
{
    if (g_reported) return;
    g_reported = true;
    double ns_per_tick = 0;
    if (g_timing) {
        double ns = (double)std::chrono::duration_cast<std::chrono::nanoseconds>(std::chrono::steady_clock::now() - g_clock0).count();
        u64 ticks = __rdtsc() - g_tsc0;
        ns_per_tick = ticks ? ns / (double)ticks : 0;
    }
    auto stats = [&](std::vector<u64> v, const char *what) {
        char b[300];
        if (v.empty()) { snprintf(b, sizeof b, "%s: none", what); return std::string(b); }
        std::sort(v.begin(), v.end());
        double sum = 0;
        for (u64 x : v) sum += (double)x;
        double k = ns_per_tick / 1000.0;
        snprintf(b, sizeof b, "%s: %zu, mean %.1f us, median %.1f, p99 %.1f, max %.1f", what, v.size(), sum / v.size() * k,
                 v[v.size() / 2] * k, v[std::min(v.size() - 1, v.size() * 99 / 100)] * k, v.back() * k);
        return std::string(b);
    };
    std::string line = "sf3pc: SGL tap: " + std::to_string(g_serial) + " scene frames";
    if (g_chk) {
        char b[400];
        snprintf(b, sizeof b, "; E0 %llu drawing starts: %llu equal, %llu differ, %llu without a scene list (%llu the same "
                              "frame again)", (unsigned long long)g_e_starts, (unsigned long long)g_e_equal,
                 (unsigned long long)g_e_differ, (unsigned long long)g_e_none, (unsigned long long)g_e_again);
        line += b;
        if (g_e_long) {
            snprintf(b, sizeof b, " (%llu of them past VDP1's command area: compared over the slots VRAM holds)", (unsigned long long)g_e_long);
            line += b;
        }
    }
    char mb[300];
    snprintf(mb, sizeof mb, "; mesh cache: %llu lookups, %llu unchanged, %llu hashed, %llu decoded, %llu shared, %llu "
                            "unreadable, %.1f KB a lookup, %.0f ns a lookup", (unsigned long long)g_m_lookups, (unsigned long long)g_m_same,
             (unsigned long long)g_m_hashed, (unsigned long long)g_m_decoded, (unsigned long long)g_m_shared,
             (unsigned long long)g_m_bad, g_m_lookups ? g_m_bytes / 1024.0 / g_m_lookups : 0.0,
             g_m_lookups ? g_m_ticks * ns_per_tick / g_m_lookups : 0.0);
    line += mb;
    if (g_timing) {
        line += "; cost per scene frame (" + stats(g_cost_frames, "frames") + "); per V-blank with commands (" +
                stats(g_cost_vblanks, "V-blanks") + "); the check's list build and compare (" + stats(g_cost_check, "lists") + ")";
        line += "; per scene frame by part:";
        for (int p = 0; p < P_N; p++) {
            char b[120];
            double n = g_serial ? (double)g_serial : 1;
            snprintf(b, sizeof b, " %s %.1f us (%.0f calls, %.0f ns each)", PART_NAMES[p],
                     g_part_ticks[p] * ns_per_tick / 1000.0 / n, g_part_calls[p] / n,
                     g_part_calls[p] ? g_part_ticks[p] * ns_per_tick / g_part_calls[p] : 0.0);
            line += b;
        }
    }
    printf("%s\n", line.c_str());
    fflush(stdout);
    if (g_chk) { fprintf(g_chk, "# %s\n", line.c_str() + 7); fclose(g_chk); g_chk = nullptr; }
    enh::e2_report();                                       // --sgl-e2: the float front end's gate (no-op when off)
}

}  // namespace

const enh::Reader &sgltap_enh_reader(void) { return g_enh_reader; }

void sgltap_enable(void)
{
    if (g_sgltap_on) return;
    g_sgltap_on = true;
    g_cur = fresh();
    atexit(at_exit);
}

void sgltap_check_open(const char *path)
{
    g_chk = fopen(path, "w");
    if (!g_chk) fatal("--sgl-check: cannot write %s", path);
    g_timing = true;
    g_tsc0 = __rdtsc();
    g_clock0 = std::chrono::steady_clock::now();
    sgltap_enable();
}

void sgltap_e2_open(const char *path)
{
    enh::e2_open(path);
    sgltap_enable();
}

void sgltap_signal(void)
{
    if (g_off) return;
    if (!g_hooks) {
        if (!g_native && !install()) return;         // (a native slave has no loop to watch: its handlers' wrappers call in)
        g_hooks = true;
    }
    Timed t(P_SIGNAL);
    g_submitter_due = true;
}

void sgltap_list_dma(u32 table)
{
    Timed t(P_DMA);
    if (g_closed && g_closed->st.dma_table && ((table ^ g_closed->st.dma_table) & 0x07FFFFFF) == 0) g_vram = g_closed;
}

void sgltap_vblank_in(u32 frame)
{
    if (g_chk && vdp1fb_changed() && (rd16(0x25D00004) & 3) == 2) check_draw(frame);
    if (g_timing) {
        if (g_vblank_cmds) g_cost_vblanks.push_back(g_t_vblank);
        g_t_vblank = 0;
    }
    g_vblank_cmds = 0;
    if (frame - g_m_swept >= 1024) { mesh_sweep(); g_m_swept = frame; }
}

std::shared_ptr<const scene::SceneFrame> sgltap_vram_frame(void) { return g_vram; }

void sgltap_restart(void)
{
    if (!g_sgltap_on) return;
    g_cmd.on = false;                       // a command the reset cut off
    g_closed.reset();                       // its lists: none may be matched to a DMA, or drawn, after the reset
    g_vram.reset();                         // (the next drawing start counts as without a scene list, as at boot)
    g_cur = fresh();
    g_e_last_serial = 0;
}

void sgltap_report(void) { if (g_sgltap_on) at_exit(); }

// ---- the native slave (SG5, p0/src/sglnative.cpp): commands and records arrive by calls, not by watches ----
void sgltap_native(bool on)
{
    g_native = on;
}

void sgltap_native_begin(u32 cmd)
{
    if (!g_sgltap_on || g_off) return;
    cmd_begin(fold(cmd), 0x060FFC00);
}

void sgltap_native_end(u32 next)
{
    if (!g_sgltap_on || g_off) return;
    cmd_end(fold(next));
}

void sgltap_native_record(u32 rec, u32 cmd, u32 k)
{
    if (!g_sgltap_on || g_off) return;
    g_hr.emplace_back();
    HookRec &h = g_hr.back();
    h.rec = rec; h.cmd = cmd; h.k = k;
    const u8 *p = range(fold(rec), 32);
    if (p) memcpy(h.w, p, 32); else memset(h.w, 0, 32);
}

u64 sgltap_native_stats(u64 *checked, u64 *bad)
{
    *checked = g_hr_checked;
    *bad = g_hr_bad;
    return g_hr_cmds;
}

// SYNTHETIC (--sgl-tap-selftest): meshes and commands the game never made, past the old 4,096 caps: the tap must take
// them. Written into HWRAM / LWRAM (the machine is up, the game not started). 0: all as expected.
int sgltap_selftest(void)
{
    int bad = 0;
    auto expect = [&](bool ok, const char *what) { printf("sgltap selftest: %-62s %s\n", what, ok ? "ok" : "FAIL"); bad += !ok; };
    const u32 NP = 70000, NQ = 5000;                        // points past 65,535; polygons past 4,096
    const u32 pts = 0x06000000, pol = 0x00200000, att = 0x00280000;
    for (u32 k = 0; k < NP; k++) {
        u8 *q = sat_ptr(pts + 12 * k);
        u32 v[3] = {k << 16, (k + 1) << 16, (k + 2) << 16};
        for (int i = 0; i < 3; i++) for (int b = 0; b < 4; b++) q[4 * i + b] = (u8)(v[i] >> (24 - 8 * b));
    }
    for (u32 k = 0; k < NQ; k++) {
        u8 *q = sat_ptr(pol + 20 * k), *a = sat_ptr(att + 12 * k);
        memset(q, 0, 20); memset(a, 0, 12);
        q[12] = (u8)((NP - 1 - k) >> 8); q[13] = (u8)(NP - 1 - k); q[14] = 0; q[15] = 3;
        a[2] = (u8)(k >> 8); a[3] = (u8)k;
    }
    scene::MeshRef r;
    u64 bad0 = g_m_bad;
    mesh_ref(r, NP, pts, NQ, pol, att);
    expect(g_m_bad == bad0 && r.mesh && r.npoints == NP && r.npolys == NQ, "mesh of 70,000 points, 5,000 polygons read");
    expect(r.mesh && r.mesh->points.size() == NP && r.mesh->polys.size() == NQ && r.mesh->mats.size() == NQ, "its decoded sizes");
    expect(r.mesh && r.mesh->points[NP - 1].x == (s32)((NP - 1) << 16) && r.mesh->mats[NQ - 1].texno == NQ - 1,
           "its last point and attribute");
    if (g_ramcart && mem_mapped(PC_EXT_PLATFORM_AT)) {           // a points array of 1.2 MB over two 1 MB blocks of the map (L7: one host buffer)
        const u32 NB = 100000, big = PC_EXT_PLATFORM_AT + 0x500000 + 0x80000;
        u8 *q = sat_ptr(big + 12 * (NB - 1));
        u32 v[3] = {0x01230000u, 0x00450000u, 0x00670000u};
        for (int i = 0; i < 3; i++) for (int b = 0; b < 4; b++) q[4 * i + b] = (u8)(v[i] >> (24 - 8 * b));
        bad0 = g_m_bad;
        scene::MeshRef x;
        mesh_ref(x, NB, big, NQ, pol, att);
        expect(g_m_bad == bad0 && x.mesh && x.mesh->points.size() == NB && x.mesh->points[NB - 1].x == 0x01230000,
               "points array of 1.2 MB over two 1 MB blocks (extension region)");
        bad0 = g_m_bad;
        scene::MeshRef y;
        mesh_ref(y, 0x8000u, 0x06000000u + 0x100000u - 12 * 0x4000u, 3, pol, att);   // over the end of work RAM-H: still refused
        expect(g_m_bad == bad0 + 1 && !y.mesh, "a points array running off the end of a region is refused");
    }
    bad0 = g_m_bad;
    scene::MeshRef w;
    mesh_ref(w, 0x10000000u, pts, 3, pol, att);              // a wild count: refused by the range test, no read
    expect(g_m_bad == bad0 + 1 && !w.mesh, "a wild count (268 M points) is refused");
    expect(rec_span_count(36 * 5000) == 5000 && rec_span_count(36 * 100000) == 100000 && rec_span_count(36 * 5000 + 4) == 0
           && rec_span_count(36 * REC_MAX) == 0, "record spans: 5,000 and 100,000 taken, odd or huge refused");
    expect(prim_cnt_ok(5000) && prim_cnt_ok(REC_MAX) && !prim_cnt_ok(REC_MAX + 1), "type 40's count: 5,000 taken, 1 << 20 + 1 refused");
    {   // L7 / wideview: the SCU DMA's clip of SGL's frame table at the end of VDP1's command area (sglbuf.cpp; --sgl-limits 1), SYNTHETIC entries
        u32 sglbuf_dma_clip(u32 dst, u32 n);
        const u32 last = 0x25C00000u + 32 * (scene::SGL_CMD_AREA_SLOTS - 1);     // 0x25C0BC80: the slot of the Saturn's last table entry (1,505)
        expect(last == 0x25C0BC80 && sglbuf_dma_clip(last, 30) == 30 && sglbuf_dma_clip(0x25C00060, 30) == 30,
               "DMA clip: the slots of the command area kept (the platform's bound and the scene list's agree)");
        expect(sglbuf_dma_clip(last + 32, 30) == 0 && sglbuf_dma_clip(0x25C0BCE0, 30) == 0 && sglbuf_dma_clip(0x25C0C300, 30) == 0
               && sglbuf_dma_clip(0x25C7FFC0, 30) == 0, "DMA clip: slots past the area (1ST's backdrop texels, the texture heap) dropped");
        expect(sglbuf_dma_clip(0x25C80000, 30) == 0 && sglbuf_dma_clip(0x25D00000, 30) == 0 && sglbuf_dma_clip(0x25E00000, 30) == 0,
               "DMA clip: the slots past VRAM (frame buffer, VDP1 registers, VDP2) dropped");
        expect(sglbuf_dma_clip(last + 16, 30) == 16 && sglbuf_dma_clip(0x060D0000, 30) == 30, "DMA clip: a straddling entry cut at the end, others as before");
    }
    return bad;
}

// (R7, the owner's 60 fps reports) 1ST's look-at (ORIG 0x06009BF8, sgl_look_at: the current matrix turned to look from the eye
// toward the target, rolled) is wrapped while the in-between pictures are on: a call whose eye is the camera's place (1ST's
// 0x06023AE0; X006's sky call passes its own copy, 0x060488A0) is the camera the game set, kept in the scene list being filled
// (FrameState::look; its last such call), so interp.cpp takes the camera's move between two lists from the game rather than from a
// vote among the objects. TEST (P25/P26, the front end's --interp-test FILE): each call's eye, target (16.16, the game's world) and
// roll also go to FILE with the serial of the scene list being filled and the V-blank (the L lines).
void *disp_unit_fn(u32 a);                                    // dispatch.cpp
namespace {
FILE *g_look_log;
bool g_look_on;
const u32 CAMERA_EYE = 0x06023AE0;
typedef void (*LookFn)(u32, u32, s32);
LookFn g_look_orig;
__attribute__((noinline)) void look_hle(u32 eye, u32 target, s32 roll)
{
    if (!g_look_orig) g_look_orig = (LookFn)disp_unit_fn(img_fn(0x06009BF8));
    if (!g_look_orig) fatal("1ST's look-at (0x06009BF8) is not resident");
    if (g_look_log)
        fprintf(g_look_log, "L list=%u vblank=%u ea=%08X ta=%08X eye=%d,%d,%d at=%d,%d,%d roll=%d\n", g_serial + 1, g_frames, eye, target,
                (s32)rd32(eye), (s32)rd32(eye + 4), (s32)rd32(eye + 8), (s32)rd32(target), (s32)rd32(target + 4), (s32)rd32(target + 8),
                (int)(s16)roll);
    g_look_orig(eye, target, roll);
    if (eye == CAMERA_EYE && g_cur) {                         // SGL's current matrix (GBR+28) as the look-at left it
        const u32 m = fold(rd32(fold(pc_gbr_get() + 28)));
        if (mem_mapped(m) && mem_mapped(m + 44)) {
            scene::FrameState &st = g_cur->st;
            st.look = true;
            for (int k = 0; k < 12; k++) st.look_m[k] = (s32)rd32(m + 4 * k);
        }
    }
}
}  // namespace
void sgltap_look_on(void)
{
    if (g_look_on) return;
    g_look_on = true;
    disp_hle(img_fn(0x06009BF8), (hostfn)look_hle, "1ST's look-at: the game's camera kept with the scene list (in-between pictures)");
}
void sgltap_look_log(FILE *f)
{
    g_look_log = f;
    sgltap_look_on();
}
