// TEST HOOK (P5 media, tools/p5_media): --macro FILE [--macro-log FILE]. A test's pad input that waits on the game's
// own state, so its presses come at the same game moments whatever the frame counts (tools/p5_media/macro.py runs the
// same file on Beetle). One step a line, run in order at the end of each frame (the V-blank-in, after --poke and the
// AI flags, before the pad latch: the presses are read by the next frame, as a script's are):
//
//   wait N                         N frames
//   until ADDR SIZE OP VALUE [MAX] until the condition holds at a frame's end (SIZE 1, 2 or 4; OP == != < > <= >=
//                                  unsigned, & any bit of VALUE set, !& none); after MAX frames the run fails
//   press BUTTONS [N [GAP]]        held for N latches (default 4), then GAP latches released (default 4)
//   tapuntil BUTTONS PERIOD ADDR SIZE OP VALUE [MAX]   BUTTONS held 3 latches in every PERIOD until the condition
//   untilcrc ADDR LEN CRC [MAX]    until the CRC-32 (zlib's) of LEN bytes at ADDR is CRC (a film's decoded picture)
//   whilecrc ADDR LEN CRC [MAX]    while it is (the player went on to the next picture: this one is in VDP2 RAM)
//   hold BUTTONS / release BUTTONS|all   held until released
//   press2 / hold2 / release2      the same on pad 2
//   adjust SRC TARGET UP DOWN [TEN [N [GAP]]]  UP or DOWN pressed |TARGET - start| times; SRC "ADDR SIZE" (the value
//                                  there, signed, when the step starts) or "=V"; with TEN, steps of ten pressed with
//                                  TEN held (X048's editor: X)
//   poke ADDR SIZE VALUE           a test's own write (reports say so); or / and ADDR SIZE MASK: bits set / kept
//   ai on|off                      the force AI-controlled (--ai-vs-ai's rule) from now on / no longer
//   aimon on|off                   the same flag (+0x96 = 1) on the force's monster allies (monster records 0x80-0xBB,
//                                  0x060312A0 + 0xB0 each, on the field, side 0, HP), at the end of every frame
//   mark NAME                      the frame logged
//   dump NAME                      a VDP snapshot and work RAM (the --dump prefix + "_" + NAME, as --dump-at's)
//   dumpv NAME                     the VDP snapshot alone
//   label NAME / jump NAME / jumpif ADDR SIZE OP VALUE NAME   go on at the step after "label NAME" (always, or when
//                                  the condition holds), in the same frame's end
//   end                            the run ends here
//
// The log (--macro-log, else stdout): "FRAME step K: TEXT" for each step done, "FRAME mark NAME", "FRAME timeout ...".
#include "sat.h"
#include "frontend.h"
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <string>
#include <vector>

void vdps_write(const char *path, u32 frame);       // harness.cpp
void sched_finish(const char *why);                 // sched.cpp
void harness_ai_set(bool on);                       // harness.cpp
u32 crc32_of(const u8 *p, u32 n);                   // harness.cpp

namespace {
struct MStep {
    std::string op, text;
    std::vector<std::string> a;
};
std::vector<MStep> g_steps;
size_t g_k;                     // the step running
bool g_started;                 // the running step's own state is set up
u32 g_count;                    // wait: frames left; until: frames waited; press: latches done
std::vector<std::pair<u16, u16>> g_queue;   // adjust: the presses still to make (buttons, the button held with them)
u16 g_hold[2], g_press[2];
FILE *g_log;
std::string g_prefix = "pc";
bool g_on, g_aimon;

u32 num(const std::string &s) { return (u32)strtoul(s.c_str(), 0, 16); }
u32 dec(const std::string &s) { return (u32)strtoul(s.c_str(), 0, 10); }

u32 read_sized(u32 addr, u32 size)
{
    return size == 1 ? rd8(addr) : size == 2 ? rd16(addr) : rd32(addr);
}
s32 read_signed(u32 addr, u32 size)
{
    u32 v = read_sized(addr, size);
    return size == 1 ? (s32)(s8)v : size == 2 ? (s32)(s16)v : (s32)v;
}
void write_sized(u32 addr, u32 size, u32 v)
{
    if (size == 1) wr8(addr, (u8)v);
    else if (size == 2) { wr8(addr, (u8)(v >> 8)); wr8(addr + 1, (u8)v); }
    else wr32(addr, v);
}
bool cond(const std::vector<std::string> &a)
{
    u32 v = read_sized(num(a[0]), dec(a[1])), w = num(a[3]);
    const std::string &op = a[2];
    if (op == "==") return v == w;
    if (op == "!=") return v != w;
    if (op == "<") return v < w;
    if (op == ">") return v > w;
    if (op == "<=") return v <= w;
    if (op == ">=") return v >= w;
    if (op == "&") return (v & w) != 0;
    if (op == "!&") return (v & w) == 0;
    fatal("--macro: unknown condition %s", op.c_str());
}
void logf(u32 frame, const char *fmt, const std::string &s)
{
    FILE *f = g_log ? g_log : stdout;
    fprintf(f, "%u ", frame);
    fprintf(f, fmt, s.c_str());
    fputc('\n', f);
    fflush(f);
}
}  // namespace

void macro_load(const char *path)
{
    FILE *f = fopen(path, "r");
    if (!f) fatal("--macro: cannot read %s", path);
    char line[1024];
    while (fgets(line, sizeof line, f)) {
        char *h = strchr(line, '#');
        if (h) *h = 0;
        MStep s;
        for (char *t = strtok(line, " \t\r\n"); t; t = strtok(0, " \t\r\n")) {
            if (s.op.empty()) s.op = t;
            else s.a.push_back(t);
        }
        if (s.op.empty()) continue;
        s.text = s.op;
        for (auto &x : s.a) s.text += " " + x;
        g_steps.push_back(s);
    }
    fclose(f);
    for (auto &s : g_steps)                                   // every jump's label must be there
        if (s.op == "jump" || s.op == "jumpif") {
            const std::string &l = s.a.back();
            bool ok = false;
            for (auto &t : g_steps) ok |= t.op == "label" && t.a.size() && t.a[0] == l;
            if (!ok) fatal("--macro: no label %s", l.c_str());
        }
    g_on = true;
}

void macro_log(const char *path)
{
    g_log = fopen(path, "w");
    if (!g_log) fatal("--macro-log: cannot write %s", path);
}

void macro_prefix(const char *prefix) { g_prefix = prefix; }

u16 macro_pad(int port) { return (u16)(g_hold[port & 1] | g_press[port & 1]); }

// the end of frame `frame` (harness.cpp)
void macro_frame(u32 frame)
{
    if (!g_on) return;
    if (g_aimon)
        for (u32 m = 0; m < 0x3C; m++) {
            u32 r = 0x060312A0 + 0xB0 * m;
            if (rd8(r + 0x99) && rd8(r + 0x97) == 0 && rd16(r + 0x82)) wr8(r + 0x96, 1);
        }
    g_press[0] = g_press[1] = 0;
    for (int guard = 0; g_k < g_steps.size() && guard < 1000; guard++) {
        const MStep &s = g_steps[g_k];
        const auto &a = s.a;
        bool done = true;                                     // the step is over: on to the next in this frame
        bool blocks = false;                                  // ... but the next waits for the next frame
        if (s.op == "wait") {
            if (!g_started) { g_started = true; g_count = dec(a[0]); }
            if (g_count) { g_count--; done = false; }
        } else if (s.op == "until") {
            if (!g_started) { g_started = true; g_count = 0; }
            if (!cond(a)) {
                done = false;
                if (a.size() > 4 && ++g_count > dec(a[4])) {
                    logf(frame, "timeout: %s", s.text);
                    sched_finish("macro timeout");
                }
            }
        } else if (s.op == "untilcrc" || s.op == "whilecrc") {
            if (!g_started) { g_started = true; g_count = 0; }
            if ((crc32_of(sat_ptr(num(a[0])), num(a[1])) == num(a[2])) == (s.op == "whilecrc")) {
                done = false;
                if (a.size() > 3 && ++g_count > dec(a[3])) {
                    logf(frame, "timeout: %s", s.text);
                    sched_finish("macro timeout");
                }
            }
        } else if (s.op == "tapuntil") {
            // tapuntil BUTTONS PERIOD ADDR SIZE OP VALUE [MAX]: BUTTONS held 3 latches in every PERIOD until the condition
            if (!g_started) { g_started = true; g_count = 0; }
            std::vector<std::string> c(a.begin() + 2, a.end());
            if (!cond(c)) {
                done = false;
                if (g_count % dec(a[1]) < 3) g_press[0] = pad_parse_buttons(a[0].c_str());
                if (c.size() > 4 && ++g_count > dec(c[4])) {
                    logf(frame, "timeout: %s", s.text);
                    sched_finish("macro timeout");
                }
                if (c.size() <= 4) g_count++;
            }
        } else if (s.op == "press" || s.op == "press2") {
            int port = s.op == "press2";
            u16 b = pad_parse_buttons(a.size() ? a[0].c_str() : "");
            u32 n = a.size() > 1 ? dec(a[1]) : 4, gap = a.size() > 2 ? dec(a[2]) : 4;
            if (!g_started) { g_started = true; g_count = 0; }
            if (g_count < n) g_press[port] = b;
            if (++g_count < n + gap) done = false;
            else blocks = true;
        } else if (s.op == "adjust") {
            size_t i = 0;
            if (!g_started) {
                g_started = true;
                s32 cur;
                if (a[0][0] == '=') { cur = (s32)strtol(a[0].c_str() + 1, 0, 10); i = 1; }
                else { cur = read_signed(num(a[0]), dec(a[1])); i = 2; }
                s32 target = (s32)strtol(a[i].c_str(), 0, 10);
                u16 up = pad_parse_buttons(a[i + 1].c_str()), down = pad_parse_buttons(a[i + 2].c_str());
                u16 ten = a.size() > i + 3 ? pad_parse_buttons(a[i + 3].c_str()) : 0;
                s32 d = target - cur;
                u16 dir = d < 0 ? down : up;
                u32 m = (u32)(d < 0 ? -d : d);
                g_queue.clear();
                if (ten) for (; m >= 10; m -= 10) g_queue.push_back({dir, ten});
                for (; m; m--) g_queue.push_back({dir, 0});
                g_count = 0;
                logf(frame, "adjust from %s", std::to_string(cur));
            }
            i = a[0][0] == '=' ? 1 : 2;
            u32 n = a.size() > i + 4 ? dec(a[i + 4]) : 4, gap = a.size() > i + 5 ? dec(a[i + 5]) : 4;
            if (!g_queue.empty()) {
                if (g_count < n) g_press[0] = (u16)(g_queue[0].first | g_queue[0].second);
                else if (g_count < n + gap) g_press[0] = g_queue[0].second;   // the ten button held through the gap
                if (++g_count >= n + gap) { g_queue.erase(g_queue.begin()); g_count = 0; }
                done = false;
                if (g_queue.empty()) { done = true; blocks = true; }
            }
        } else if (s.op == "hold" || s.op == "hold2") g_hold[s.op == "hold2"] |= pad_parse_buttons(a[0].c_str());
        else if (s.op == "release" || s.op == "release2") {
            int port = s.op == "release2";
            if (a.empty() || a[0] == "all") g_hold[port] = 0;
            else g_hold[port] &= (u16)~pad_parse_buttons(a[0].c_str());
        } else if (s.op == "poke") write_sized(num(a[0]), dec(a[1]), num(a[2]));
        else if (s.op == "or") write_sized(num(a[0]), dec(a[1]), read_sized(num(a[0]), dec(a[1])) | num(a[2]));
        else if (s.op == "and") write_sized(num(a[0]), dec(a[1]), read_sized(num(a[0]), dec(a[1])) & num(a[2]));
        else if (s.op == "ai") harness_ai_set(a.size() && a[0] == "on");
        else if (s.op == "aimon") g_aimon = a.size() && a[0] == "on";
        else if (s.op == "mark") logf(frame, "mark %s", a.size() ? a[0] : std::string("-"));
        else if (s.op == "dump") {
            std::string p = g_prefix + "_" + (a.size() ? a[0] : std::string("dump"));
            dump_ram(p.c_str());
            vdps_write((p + ".vdps").c_str(), frame);
            logf(frame, "dump %s", p);
        } else if (s.op == "dumpv") {
            std::string p = g_prefix + "_" + (a.size() ? a[0] : std::string("dump")) + ".vdps";
            vdps_write(p.c_str(), frame);
            logf(frame, "dump %s", p);
        } else if (s.op == "label") {
        } else if (s.op == "jump" || s.op == "jumpif") {
            if (s.op == "jump" || cond(a)) {
                for (size_t j = 0; j < g_steps.size(); j++)
                    if (g_steps[j].op == "label" && g_steps[j].a.size() && g_steps[j].a[0] == a.back()) {
                        logf(frame, "%s", s.text);
                        g_k = j + 1;
                        g_started = false;
                        break;
                    }
                continue;
            }
        } else if (s.op == "end") {
            logf(frame, "end%s", std::string());
            sched_finish("macro end");
        } else fatal("--macro: unknown step %s", s.op.c_str());
        if (!done) break;
        if (s.op != "mark" && s.op != "dump" && s.op != "dumpv" && s.op != "adjust" && s.op != "label")
            logf(frame, "%s", s.text);
        g_k++;
        g_started = false;
        if (blocks) break;
    }
}
