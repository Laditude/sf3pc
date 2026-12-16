// SGL's slave CPU as the game's own C, run natively (SG5, docs/SGL_PATH.md section 9 "SG5 as built").
//
// The SF3Sync project's item 6 (SF3PC requests 30 / 32 / 35) wrote the slave's dispatcher and every handler of SGL's slave
// block (0x060157E4-0x06016DFB, 0x0600E984-0x0600EF3B) as C (decomp/s3/1st_sgl7.c, PLATFORM_PC only), proven equal to
// the original's bytes. It is compiled into 1ST's unit and every handler is registered by its Saturn address (the dispatch
// table). What this file adds:
//
//   --sgl-native 0|1   [video] sgl_native (default 0): at the slave's signals call the C instead of the SH-2 interpreter
//                      running the player's 1ST.BIN bytes (slave.cpp): sgl_slave_main at the first signal after a start
//                      (the slave's mailbox 0x06010010 names it), sgl_slave_resume at the later ones. The slave takes
//                      no master time, as the interpreter's (the master's clock is not moved: sched.cpp's probes count
//                      to the slave's own counter while g_slv_nat is set, and the on-chip units are the slave's).
//   --sgl-native-check FILE   gate E1: the interpreter stays the slave. At each signal the C first runs on the real
//                      memory (everything the slave can write: work RAM-H, VDP1 VRAM, 1ST's C-defined data), its result
//                      is kept and the memory put back; then the interpreter runs; the two results are compared word
//                      for word (and the records and the frame's DMA table the C's hooks reported against the memory).
//                      The memory is the shadow: a snapshot, the C's run on it, a copy of its result, a restore: 4 copies
//                      of 1.6 MB a signal (about 0.15 ms), no second copy of the slave's inputs to keep in step.
//
// Hooks (1ST's PLATFORM_PC variables sgl_pc_record and sgl_pc_frame_end, whose addresses the build's registry gives:
// m3/build.py DSYMS) are platform functions at PC addresses of their own (0x1CE00000, 0x1CE00004). Each of the 18
// handlers in the dispatcher's table gets a wrapper registered at the handler's address (dispatch.cpp disp_hle, the
// original reached through disp_unit_fn): it tells the scene list where a command starts and ends (what the interpreter
// path's watches on the dispatcher's loop tell) and the check which types a signal ran.
#include "sat.h"
#include "snapshot.h"
#include "units.h"
#include "onchip.h"
#include "sgltap.h"
#include "addrplan.h"
#include <x86intrin.h>
#include <algorithm>
#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <map>
#include <string>
#include <vector>

bool g_slv_nat;                                   // sched.cpp, io.cpp: native slave code runs
u64 g_slv_nat_cyc;                                // its counted cycles (sched.cpp adds them)
extern bool g_in_slave;                           // slave.cpp
extern "C" u32 pc_cyc_pending;                    // sched.cpp
bool sglbuf_active(void);                         // sglbuf.cpp: --sgl-limits 1 moved SGL's buffers
int sglbuf_windows(u32 *base, u32 *size, int max);
void *disp_unit_fn(u32 a);                        // dispatch.cpp
u32 slave_sp(void);                               // slave.cpp

namespace {

const u32 MAILBOX = 0x06010010, DISPATCH = 0x060157E4, HTABLE = 0x06015854, NHANDLERS = 18;
const u32 HOOK_REC = 0x1CE00000, HOOK_END = 0x1CE00004;
const u32 HWRAM = 0x06000000, VRAM = 0x25C00000;
const u32 IDLE = 0x0601583C, GBR0 = 0x060FFC00;

int g_mode;                                       // 1: native
FILE *g_chk;                                      // gate E1's file
bool g_init, g_first, g_ok;
void *g_main_fn, *g_resume_fn;
u32 g_ds_rec, g_ds_end, g_resume_at;
void *g_orig[NHANDLERS];
u32 g_haddr[NHANDLERS];
bool g_shadow;                                    // the check's native run is on (its hooks keep what they see)
u64 g_starts, g_starts_ok, g_starts_no;
std::string g_why;                                // why the last start could not go native

// ---- the hooks and the handlers' wrappers ----
struct HRec { u32 rec, cmd, k; u8 w[32]; };
struct HEnd { u32 dma, end; std::vector<u8> t; };
std::vector<HRec> g_hrecs;
std::vector<HEnd> g_hends;
std::vector<u8> g_cmd_types;                      // the check: the types of the signal's commands
u64 g_cmd_count;

void hook_record(u32 rec, u32 cmd, u32 k)
{
    if (g_shadow) {
        g_hrecs.emplace_back();
        HRec &h = g_hrecs.back();
        h.rec = rec; h.cmd = cmd; h.k = k;
        memcpy(h.w, sat_ptr(rec), 32);
        return;
    }
    sgltap_native_record(rec, cmd, k);
}

void hook_end(u32 dma, u32 end)
{
    if (!g_shadow) return;
    g_hends.emplace_back();
    HEnd &e = g_hends.back();
    e.dma = dma; e.end = end;
    e.t.resize(end - dma + 12);
    memcpy(e.t.data(), sat_ptr(dma), e.t.size());
}

typedef u32 (*HandlerFn)(u32, u32);

template <int I> u32 wrapper(u32 arg, u32 p)
{
    u32 a = p - 8;                                 // the command's type word (the dispatcher passes the stream past its two words)
    bool feed = !g_shadow;
    g_cmd_count++;
    if (g_shadow) { if (g_cmd_types.size() < 4096) g_cmd_types.push_back((u8)(rd32(a) & 0x7C)); }
    else sgltap_native_begin(a);
    u32 r = ((HandlerFn)g_orig[I])(arg, p);
    if (feed) sgltap_native_end(r);
    return r;
}

template <int N> struct Wraps {
    static void fill(hostfn *t) { Wraps<N - 1>::fill(t); t[N - 1] = (hostfn)wrapper<N - 1>; }
};
template <> struct Wraps<0> { static void fill(hostfn *) {} };

// ---- the check ----
struct Reg { const char *name; u32 base, size; std::vector<u8> s0, nat; };
std::vector<Reg> g_reg = {{"work RAM-H", HWRAM, 0x100000, {}, {}}, {"VDP1 VRAM", VRAM, 0x80000, {}, {}}, {"1ST's data", 0, 0, {}, {}}};
bool g_wins_added;                                // (--sgl-limits 1) the moved buffers' windows are in the list
u32 g_stack_lo, g_stack_hi;                       // the interpreter's own stack: not compared
u64 g_sig, g_equal, g_differ, g_diff_words, g_hook_bad, g_idle_diff, g_stack_words;
std::map<int, u64> g_idle_delta;
std::map<std::string, u64> g_diff_where;
u64 g_logged;
u64 g_cyc_nat, g_steps_int;
double g_pend_dt, g_pend_cyc;                     // the check's native run of this signal (counted with the interpreter's)
std::vector<double> g_v_nat, g_v_int;             // per V-blank with signals: ticks
std::vector<double> g_v_cyc, g_v_steps;
u32 g_vb_frame = 0xFFFFFFFF;
double g_vb_nat, g_vb_int, g_vb_cyc, g_vb_steps;
u64 g_first_diff_frame;

void vb_flush(void)
{
    if (g_vb_frame == 0xFFFFFFFF) return;
    g_v_nat.push_back(g_vb_nat); g_v_int.push_back(g_vb_int); g_v_cyc.push_back(g_vb_cyc); g_v_steps.push_back(g_vb_steps);
    g_vb_nat = g_vb_int = g_vb_cyc = g_vb_steps = 0;
}

void vb_note(double nat, double in, double cyc, double steps)
{
    if (g_frames != g_vb_frame) { vb_flush(); g_vb_frame = g_frames; }
    g_vb_nat += nat; g_vb_int += in; g_vb_cyc += cyc; g_vb_steps += steps;
}

void arm(void)
{
    // the hook variables (1ST's data in the PC data region: put back to its initial bytes by a reload of 1ST.BIN)
    // (the scene list and the check take the hooks; with neither the slave's C runs without the calls)
    wr32(g_ds_rec, g_chk || g_sgltap_on ? HOOK_REC : 0);
    wr32(g_ds_end, g_chk ? HOOK_END : 0);
}

bool decide(void)
{
    if (!g_init) {
        g_init = true;
        for (int i = 0; i < pc_dsyms_n; i++) {
            if (!strcmp(pc_dsyms[i].name, "sgl_pc_record")) g_ds_rec = pc_dsyms[i].at;
            if (!strcmp(pc_dsyms[i].name, "sgl_pc_frame_end")) g_ds_end = pc_dsyms[i].at;
            if (!strcmp(pc_dsyms[i].name, "sgl_slave_resume")) g_resume_at = pc_dsyms[i].at;
        }
        disp_hle(HOOK_REC, (hostfn)hook_record, "SGL slave (native): a record into its list");
        disp_hle(HOOK_END, (hostfn)hook_end, "SGL slave (native): the frame's DMA table");
        for (int k = 0; k < pc_units_n; k++)
            if (!strcmp(pc_units[k].name, "s3_1st") && *pc_units[k].data_n) {
                g_reg[2].base = *pc_units[k].data_at;
                g_reg[2].size = *pc_units[k].data_n;
            }
    }
    g_why.clear();
    u32 main_at = img_fn(DISPATCH);
    u32 mb = rd32(MAILBOX);
    if ((mb & 0x1FFFFFFF) != (main_at & 0x1FFFFFFF)) {
        char b[100]; snprintf(b, sizeof b, "the mailbox holds 0x%08X, not the dispatcher", mb); g_why = b; return false;
    }
    if (!g_ds_rec || !g_ds_end || !g_resume_at) { g_why = "the build's registry lacks the hook variables or sgl_slave_resume (rebuild)"; return false; }
    g_main_fn = disp_unit_fn(main_at);
    if (!g_main_fn) { g_why = "1ST's C is not resident (another 1ST.BIN than the build's)"; return false; }
    g_resume_fn = pc_fn(g_resume_at);
    for (u32 i = 0; i < NHANDLERS; i++) {
        g_haddr[i] = rd32(HTABLE + 4 * i);
        g_orig[i] = disp_unit_fn(g_haddr[i]);
        if (!g_orig[i]) {
            char b[100]; snprintf(b, sizeof b, "handler %u (0x%08X) has no C", i, g_haddr[i]); g_why = b; return false;
        }
    }
    static bool registered;
    if (!registered) {
        registered = true;
        hostfn w[NHANDLERS];
        Wraps<NHANDLERS>::fill(w);
        for (u32 i = 0; i < NHANDLERS; i++) {
            bool dup = false;
            for (u32 j = 0; j < i; j++) dup |= g_haddr[j] == g_haddr[i];
            if (!dup) disp_hle(g_haddr[i], w[i], "SGL slave handler (native wrapper)");
        }
    }
    return true;
}

// the C's run: returns the counted cycles
u64 run_native(bool first)
{
    u32 saved = pc_cyc_pending;
    pc_cyc_pending = 0;
    g_slv_nat_cyc = 0;
    bool was = g_in_slave;
    g_in_slave = true;
    g_slv_nat = true;
    ((void (*)(void))(first ? g_main_fn : g_resume_fn))();
    g_slv_nat = false;
    g_in_slave = was;
    u64 c = g_slv_nat_cyc + pc_cyc_pending;
    pc_cyc_pending = saved;
    // what the interpreter's slave does outside item 6's block (found by gate E1, 30 Nov): its start code clears the
    // mailbox word once it has read it; its idle loop (0x06015828) counts the polls of the signal flag in 0x0601583C, two
    // for each signal after the first (the C's "the idle count then doesn't move")
    if (first) wr32(MAILBOX, 0);
    else wr32(IDLE, rd32(IDLE) + 2);
    return c;
}

// where an address is, by the slave's own pointer words
std::string where(u32 a)
{
    char b[96];
    u32 m = a & 0x1FFFFFFF;
    if (a >= 0x25C00000 && a < 0x25C80000) { snprintf(b, sizeof b, "VDP1 VRAM+0x%X", a - 0x25C00000); return b; }
    if (m >= GBR0 && m < GBR0 + 0x400) { snprintf(b, sizeof b, "GBR+%u", m - GBR0); return b; }
    if (m == IDLE) return "idle count";
    if (m == 0x06016D08) return "ramp base";
    bool big = sglbuf_active();                       // (--sgl-limits 1: the PC-sized buffers)
    struct P { u32 w; const char *n; u32 size; } ps[] = {{0x06021488, "DMA table", big ? PC_SGLB_DMA_SIZE : 0x6000}, {0x0602148C, "lists", big ? PC_SGLB_LISTS_SIZE : 0x3000},
                                                         {0x06021490, "records", big ? PC_SGLB_REC_SIZE : 0x30000}, {0x06021494, "vertices", big ? PC_SGLB_VERT_SIZE : 0x4000},
                                                         {0x06021498, "shading", big ? PC_SGLB_SHADE_SIZE : 0x2000}, {0x0602149C, "queue", big ? PC_SGLB_QUEUE_SIZE : 0x8000}};
    for (auto &p : ps) {
        u32 s = rd32(p.w) & 0x1FFFFFFF;
        if (m >= s && m < s + p.size) {
            if (!strcmp(p.n, "records")) snprintf(b, sizeof b, "records #%u+%u", (m - s) / 36, (m - s) % 36);
            else if (!strcmp(p.n, "DMA table")) snprintf(b, sizeof b, "DMA table #%u+%u", (m - s) / 12, (m - s) % 12);
            else snprintf(b, sizeof b, "%s+0x%X", p.n, m - s);
            return b;
        }
    }
    snprintf(b, sizeof b, "0x%08X", a);
    return b;
}

void check_pre(bool first)
{
    for (Reg &r : g_reg)
        if (r.size) {
            r.s0.resize(r.size);
            memcpy(r.s0.data(), sat_ptr(r.base), r.size);
        }
    g_hrecs.clear();
    g_hends.clear();
    g_cmd_types.clear();
    g_shadow = true;
    u64 t0 = __rdtsc();
    u64 cyc = run_native(first);
    u64 dt = __rdtsc() - t0;
    g_shadow = false;
    g_cyc_nat += cyc;
    g_pend_dt = (double)dt; g_pend_cyc = (double)cyc;
    for (Reg &r : g_reg)
        if (r.size) {
            r.nat.resize(r.size);
            memcpy(r.nat.data(), sat_ptr(r.base), r.size);
            memcpy(sat_ptr(r.base), r.s0.data(), r.size);
        }
}

void check_post(u64 steps, u64 ticks)
{
    g_steps_int += steps;
    vb_note(g_pend_dt, (double)ticks, g_pend_cyc, (double)steps);
    g_sig++;
    u32 sp = slave_sp();
    if (g_sig == 1) fprintf(g_chk, "# the interpreter's slave stack pointer at its first signal: 0x%08X (0x1000 below and 0x100 above not compared)\n", sp);
    g_stack_lo = sp - 0x1000;
    g_stack_hi = sp + 0x100;
    u64 diffs = 0, shown = 0;
    std::string cmds;
    char b[400];
    auto cmdlist = [&]() {
        if (!cmds.empty()) return cmds;
        std::map<int, int> n;
        for (u8 t : g_cmd_types) n[t]++;
        for (auto &kv : n) { snprintf(b, sizeof b, "%s%d%s", cmds.empty() ? "" : " ", kv.first, kv.second > 1 ? ("x" + std::to_string(kv.second)).c_str() : ""); cmds += b; }
        if (cmds.empty()) cmds = "-";
        return cmds;
    };
    for (Reg &r : g_reg) {
        if (!r.size) continue;
        const u8 *now = sat_ptr(r.base), *nat = r.nat.data();
        for (u32 o = 0; o < r.size; o += 4096) {
            u32 n = std::min<u32>(4096, r.size - o);
            if (!memcmp(now + o, nat + o, n)) continue;
            for (u32 q = o; q < o + n; q += 4) {
                if (!memcmp(now + q, nat + q, 4)) continue;
                u32 a = r.base + q;
                u32 vi = (u32)now[q] << 24 | (u32)now[q + 1] << 16 | (u32)now[q + 2] << 8 | now[q + 3];
                u32 vn = (u32)nat[q] << 24 | (u32)nat[q + 1] << 16 | (u32)nat[q + 2] << 8 | nat[q + 3];
                if (r.base == HWRAM && a >= g_stack_lo && a < g_stack_hi) { g_stack_words++; continue; }
                if (r.base == HWRAM && a == IDLE) { g_idle_diff++; g_idle_delta[(int)(vi - vn)]++; continue; }
                diffs++;
                std::string w = where(a);
                std::string key = w.substr(0, w.find_first_of("+#0123456789"));
                g_diff_where[key]++;
                if (shown < 6 && g_logged < 3000) {
                    shown++;
                    g_logged++;
                    fprintf(g_chk, "frame %u signal %llu [types %s] DIFF %s (0x%08X): native %08X, interpreter %08X\n", g_frames,
                            (unsigned long long)g_sig, cmdlist().c_str(), w.c_str(), a, vn, vi);
                }
            }
        }
    }
    // what the hooks said against what the interpreter left
    u64 hb = 0;
    for (const HRec &h : g_hrecs)
        if (memcmp(h.w, sat_ptr(h.rec), 32)) {
            hb++;
            if (g_logged < 3000) { g_logged++; fprintf(g_chk, "frame %u signal %llu [types %s] HOOK record 0x%08X (command 0x%08X, k %u) differs from the interpreter's\n", g_frames, (unsigned long long)g_sig, cmdlist().c_str(), h.rec, h.cmd, h.k); }
        }
    for (const HEnd &e : g_hends)
        if (memcmp(e.t.data(), sat_ptr(e.dma), e.t.size())) {
            hb++;
            if (g_logged < 3000) { g_logged++; fprintf(g_chk, "frame %u signal %llu HOOK frame end: the DMA table differs from the interpreter's\n", g_frames, (unsigned long long)g_sig); }
        }
    g_hook_bad += hb;
    g_diff_words += diffs;
    if (!diffs && !hb) g_equal++;
    else { g_differ++; if (!g_first_diff_frame) g_first_diff_frame = g_frames; }
}

double pct(std::vector<double> v, double q)
{
    if (v.empty()) return 0;
    std::sort(v.begin(), v.end());
    return v[std::min(v.size() - 1, (size_t)(v.size() * q))];
}

void at_exit(void)
{
    static bool done;
    if (done) return;
    done = true;
    vb_flush();
    double k = 0.0;                                  // ns per tick, from a short calibration against the steady clock
    {
        u64 t0 = __rdtsc();
        auto c0 = std::chrono::steady_clock::now();
        while (std::chrono::steady_clock::now() - c0 < std::chrono::milliseconds(20)) {}
        u64 t1 = __rdtsc();
        double ns = (double)std::chrono::duration_cast<std::chrono::nanoseconds>(std::chrono::steady_clock::now() - c0).count();
        k = ns / (double)(t1 - t0);
    }
    auto us = [&](std::vector<double> v) {
        double s = 0;
        for (double x : v) s += x;
        char b[200];
        snprintf(b, sizeof b, "mean %.1f us, median %.1f, p99 %.1f, max %.1f", v.empty() ? 0.0 : s / v.size() * k / 1000.0,
                 pct(v, 0.5) * k / 1000.0, pct(v, 0.99) * k / 1000.0, pct(v, 1.0) * k / 1000.0);
        return std::string(b);
    };
    char b[600];
    std::string out;
    snprintf(b, sizeof b, "sf3pc: SGL native slave: %llu starts (%llu native, %llu not: %s)", (unsigned long long)g_starts,
             (unsigned long long)g_starts_ok, (unsigned long long)g_starts_no, g_starts_no ? g_why.c_str() : "-");
    out = b;
    if (g_chk) {
        snprintf(b, sizeof b, "; E1 %llu signals: %llu equal, %llu differ (%llu words, %llu hook records or tables); idle count "
                 "differs in %llu signals; %llu words of the interpreter's own stack not compared", (unsigned long long)g_sig,
                 (unsigned long long)g_equal, (unsigned long long)g_differ, (unsigned long long)g_diff_words,
                 (unsigned long long)g_hook_bad, (unsigned long long)g_idle_diff, (unsigned long long)g_stack_words);
        out += b;
        if (!g_idle_delta.empty()) {
            out += " (interpreter minus native:";
            for (auto &kv : g_idle_delta) { snprintf(b, sizeof b, " %+d x%llu", kv.first, (unsigned long long)kv.second); out += b; }
            out += ")";
        }
        if (!g_diff_where.empty()) {
            out += "; differing words by place:";
            for (auto &kv : g_diff_where) { snprintf(b, sizeof b, " %s %llu", kv.first.c_str(), (unsigned long long)kv.second); out += b; }
        }
        snprintf(b, sizeof b, "; commands run by the C %llu; per V-blank with signals (%zu): native C host time (%s), "
                 "interpreter (%s); counted cycles of the C mean %.0f against the interpreter's instructions %.0f (totals %llu / %llu)",
                 (unsigned long long)g_cmd_count, g_v_nat.size(), us(g_v_nat).c_str(), us(g_v_int).c_str(),
                 g_v_cyc.empty() ? 0.0 : [&] { double s = 0; for (double x : g_v_cyc) s += x; return s / g_v_cyc.size(); }(),
                 g_v_steps.empty() ? 0.0 : [&] { double s = 0; for (double x : g_v_steps) s += x; return s / g_v_steps.size(); }(),
                 (unsigned long long)g_cyc_nat, (unsigned long long)g_steps_int);
        out += b;
    } else if (g_mode) {
        snprintf(b, sizeof b, "; per V-blank with signals (%zu): native C host time (%s); counted cycles on the slave's clock %llu "
                 "(mean %.0f a V-blank)", g_v_nat.size(), us(g_v_nat).c_str(), (unsigned long long)g_cyc_nat,
                 g_v_cyc.empty() ? 0.0 : (double)g_cyc_nat / g_v_cyc.size());
        out += b;
        u64 checked, bad;
        u64 cmds = sgltap_native_stats(&checked, &bad);
        snprintf(b, sizeof b, "; scene list: %llu commands with hooked records, %llu compared against the cursor's, %llu differ",
                 (unsigned long long)cmds, (unsigned long long)checked, (unsigned long long)bad);
        out += b;
    }
    printf("%s\n", out.c_str());
    fflush(stdout);
    if (g_chk) { fprintf(g_chk, "# %s\n", out.c_str() + 7); fclose(g_chk); g_chk = nullptr; }
}

}  // namespace

// ---- the platform's side ----
void sglnat_set(int on)
{
    if (on && !g_mode) { g_mode = 1; sgltap_native(true); atexit(at_exit); }
    else if (!on) { g_mode = 0; sgltap_native(false); }
}

void sglnat_check_open(const char *path)
{
    g_chk = fopen(path, "w");
    if (!g_chk) fatal("--sgl-native-check: cannot write %s", path);
    atexit(at_exit);
}

static int g_cl = -1;                             // --sgl-native on the command line (it wins over the ini)
static bool g_wide;                               // (W0 A) a wide shape: the slave as the game's C (sglnat_wide)
void sglnat_cl(int v) { g_cl = v; }
void sglnat_set_ini(int v) { if (g_cl < 0) sglnat_set(v || g_wide); }

// (16 Dec 2026, W0 A) A wide shape (the game's sf3_pc_wide_pad above 0) runs SGL's slave as the game's C whatever sf3pc.ini's
// sgl_native says: the limit of sgl_slv_fit (decomp 1st_sgl7.c, WIDE_FIT_LIM: points beyond it are pulled back along their ray) is
// the slave's code, and the interpreter runs the disc's 1ST.BIN with the Saturn's 0x200, which bends the far points at the 4:3
// width's limit (S1 battle 2's deck combat at 21:9: the floor's near edge in a diagonal at the lower left; level with the C). A
// command line's --sgl-native wins; the E1 check (--sgl-native-check) keeps the interpreter (it then reports the limit's difference).
void sglnat_wide(bool on)
{
    g_wide = on;
    if (on && g_cl < 0 && !g_chk) sglnat_set(1);
}

void sglnat_started(void) { g_first = true; }

// the native slave is on and the E1 check is not (sglbuf.cpp: sgl_slv_nlists 256 is the C's only)
bool sglnat_wants_native(void) { return g_mode && !g_chk; }

int sglnat_begin(bool sgltap_on_signal)
{
    if (!g_mode && !g_chk) return 0;
    if (g_mode && g_chk) fatal("--sgl-native 1 and --sgl-native-check together: the check needs the interpreter to compare with");
    bool first = g_first;
    if (first) {
        g_first = false;
        g_starts++;
        g_ok = decide();
        if (g_chk && !g_wins_added && sglbuf_active()) {      // E1 with --sgl-limits 1: the moved buffers' windows (what the Saturn's caps reach) join the snapshot
            u32 b[16], z[16];
            int n = sglbuf_windows(b, z, 16);
            static const char *NM[9] = {"lists", "shading", "DMA table", "vertices", "queue", "records A low", "records A top", "records B low", "records B top"};
            for (int i = 0; i < n; i++) g_reg.push_back({NM[i], b[i], z[i], {}, {}});
            g_wins_added = true;
        }
        if (g_ok) g_starts_ok++; else { g_starts_no++; printf("sf3pc: SGL native slave: this start stays on the interpreter: %s\n", g_why.c_str()); }
    }
    if (!g_ok) return 0;
    arm();
    if (g_mode) {
        if (sgltap_on_signal) sgltap_signal();
        u64 t0 = __rdtsc();
        u64 cyc = run_native(first);
        u64 dt = __rdtsc() - t0;
        g_cyc_nat += cyc;
        vb_note((double)dt, 0, (double)cyc, 0);
        g_onchip[1].tick((u32)std::min<u64>(cyc, 0xFFFFFFFFull));
        return 1;
    }
    check_pre(first);
    return 2;
}

void sglnat_end(u64 steps, u64 ticks) { check_post(steps, ticks); }

// (PC saves, snapshot.cpp) whether the slave's last start went native; after a load the hooks and the handlers' host
// functions are found again in this run (decide)
void sglnative_snap(SnapIO &io)
{
    io.v(g_first); io.v(g_ok);
    if (io.loading && g_mode == 1 && g_ok) g_ok = decide();
}
