// The Saturn's digital pads as the SMPC reports them (io.cpp's INTBACK answer). Two sources, OR-ed together at each
// V-blank-in (pad_latch), so every read in a frame sees the same buttons and a run with the same script repeats:
// - live input from the window (runtime/app: keyboard and SDL gamepads through the mapping file): the buttons held
//   now, plus taps (pressed and released between two V-blanks), which are held for two latches so the game, which
//   reads the pad once per game frame (two V-blanks at 30 fps), never misses one;
// - a script (--input FILE), for headless tests and lockstep with input:
//       # comment
//       FRAME[-LAST] BUTTONS [port 2]
//   BUTTONS: names joined by + or spaces (UP DOWN LEFT RIGHT START A B C X Y Z L R), or a number in the data order
//   (0x0800 = START); "-" or "none" for nothing. The buttons are latched at the V-blank-ins that end frames FRAME to
//   LAST (the harness's count: frames from 1ST's entry), so the reads of the frames after them see them.
// Opposite directions held together (possible on a keyboard, not on the pad) cancel.
#include "frontend.h"
#include "gamecopy.h"
#include "snapshot.h"
#include <atomic>
#include <cctype>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <string>
#include <vector>

namespace {
std::atomic<u16> g_live[2];
std::atomic<u16> g_taps[2];
u16 g_tap_hold[2];                  // taps latched once, held for the next latch too
u16 g_latched[2];
struct Step { u32 first, last; int port; u16 bits; };
std::vector<Step> g_script;

const struct { const char *name; u16 bit; } NAMES[] = {
    {"RIGHT", PAD_RIGHT}, {"LEFT", PAD_LEFT}, {"DOWN", PAD_DOWN}, {"UP", PAD_UP}, {"START", PAD_START}, {"A", PAD_A},
    {"C", PAD_C}, {"B", PAD_B}, {"R", PAD_R}, {"X", PAD_X}, {"Y", PAD_Y}, {"Z", PAD_Z}, {"L", PAD_L},
};

u16 clean(u16 b)
{
    if ((b & (PAD_LEFT | PAD_RIGHT)) == (PAD_LEFT | PAD_RIGHT)) b &= (u16)~(PAD_LEFT | PAD_RIGHT);
    if ((b & (PAD_UP | PAD_DOWN)) == (PAD_UP | PAD_DOWN)) b &= (u16)~(PAD_UP | PAD_DOWN);
    return b;
}
}  // namespace

void pad_set_live(int port, u16 held) { g_live[port & 1].store(held & PAD_ALL); }
void pad_tap(int port, u16 pressed) { g_taps[port & 1].fetch_or(pressed & PAD_ALL); }
u16 pad_get(int port) { return g_latched[port & 1]; }

void pad_latch(u32 frame)
{
    for (int p = 0; p < 2; p++) {
        u16 t = g_taps[p].exchange(0);
        u16 b = (u16)(g_live[p].load() | t | g_tap_hold[p]);
        g_tap_hold[p] = t;
        for (const Step &s : g_script)
            if (s.port == p && frame >= s.first && frame <= s.last) b |= s.bits;
        u16 macro_pad(int port);                    // --macro (macro.cpp, test only)
        b |= macro_pad(p);
        u16 own;
        if (gamecopy_pad(p, &own)) b = own;         // (SL6) the restart that loads a game save presses its own buttons
        g_latched[p] = clean(b);
    }
}

// (SL6, gamecopy.cpp) the buttons the pad answers with from now, before the next latch
void pad_override_now(int port, u16 bits) { g_latched[port & 1] = clean((u16)(bits & PAD_ALL)); }

u16 pad_parse_buttons(const char *s)
{
    while (*s == ' ' || *s == '\t') s++;
    if (isdigit((unsigned char)*s)) return (u16)(strtoul(s, 0, 0) & PAD_ALL);
    u16 bits = 0;
    std::string tok;
    for (const char *p = s;; p++) {
        if (*p && *p != '+' && *p != ' ' && *p != '\t' && *p != ',' && *p != '\r' && *p != '\n') {
            tok += (char)toupper((unsigned char)*p);
            continue;
        }
        if (!tok.empty() && tok != "-" && tok != "NONE") {
            for (auto &n : NAMES)
                if (tok == n.name) bits |= n.bit;
        }
        tok.clear();
        if (!*p) break;
    }
    return bits;
}

void pad_format(u16 bits, char *out, size_t n)
{
    std::string s;
    for (auto &nm : NAMES)
        if (bits & nm.bit) { if (!s.empty()) s += '+'; s += nm.name; }
    snprintf(out, n, "%s", s.empty() ? "-" : s.c_str());
}

bool pad_script(const char *path, char *why, size_t n)
{
    FILE *f = fopen(path, "r");
    if (!f) { snprintf(why, n, "cannot read %s", path); return false; }
    char line[512];
    int ln = 0;
    while (fgets(line, sizeof line, f)) {
        ln++;
        char *h = strchr(line, '#');
        if (h) *h = 0;
        char *p = line;
        while (*p == ' ' || *p == '\t') p++;
        if (!*p || *p == '\r' || *p == '\n') continue;
        Step s;
        char *e;
        s.first = strtoul(p, &e, 10);
        if (e == p) { snprintf(why, n, "%s:%d: no frame", path, ln); fclose(f); return false; }
        s.last = s.first;
        if (*e == '-') s.last = strtoul(e + 1, &e, 10);
        s.port = 0;
        char *port = strstr(e, "port 2");
        if (port) { s.port = 1; *port = 0; }
        s.bits = pad_parse_buttons(e);
        g_script.push_back(s);
    }
    fclose(f);
    return true;
}

// (PC saves, snapshot.cpp) the pad INTBACK answers with and the taps held for it
void pad_snap(SnapIO &io) { io.arr(g_latched); io.arr(g_tap_hold); }
