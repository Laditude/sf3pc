// The switches at run time (P8, docs/PC_NATIVE.md section 19): the game C's OPT_<NAME> switches are runtime flags
// (sf3_opt_<NAME>, the build's opts.cpp, options.h's values to start with), and the runtime-switch transform of the
// build's copy of the C (m3/tools/rt_transform.py) makes every switch site it can follow them. This sets them from the
// command line, before the game starts:
//
//   --opt NAME[=N][,NAME[=N]...]   a switch on (1) or at a value; NAME=0 off
//   --opts FILE                    a preset (decomp/presets/<name>.txt: one switch a line, NAME or NAME=N, # comments)
//                                  or a builder record (an image's .sf3sync.json: its "switches" list)
//
// A name the build doesn't know stops the start (a typo would otherwise run without the switch). No mod manager or
// profile here: the launcher (tools/installer/gui/launcher.py) writes a profile's preset and names it in sf3pc.ini's [run]
// opts, which main takes as a --opts FILE when the command line has none; --list-switches lists the switches for it.
// Once every switch is set, switches_imply applies options.h's implications (a switch that brings another, or one forced off without the one it needs), as the Saturn's
// preprocessor does after the defaults.
#include <cstdio>
#include "snapshot.h"
#include <cstdlib>
#include <cstring>
#include <string>
#include <vector>

extern "C" int sf3_opt_set(const char *name, int v);         // the build's opts.cpp (m3/build.py): 0 for an unknown name
extern "C" void sf3_opt_imply(void);                        // the build's opts.cpp: options.h's implications, in its order
struct Sf3Opt { const char *name; int *v; int def; };
extern "C" const Sf3Opt sf3_opt_table[];
extern "C" const int sf3_opt_count;

// (optimp, 8 Dec 2026) options.h's implications (m3/tools/rt_model.py implications, written into opts.cpp as sf3_opt_imply):
// FIX_STATUS_CASTERS_ALL brings FIX_STATUS_CASTERS, CART_CODE_TEST / EXTENDED_SPELLS / SKILL_TREE bring CART_CODE,
// TURN_STRIP_ANIM is off without TURN_ORDER_STRIP. Called by main once the install's and the command line's switches are
// set, before the start-up checks; each switch it changes is named on stderr
static std::vector<int> g_asked, g_implied;         // each switch's value before and after the implications (switch_set_live)

void switches_imply(void)
{
    std::vector<int> before((size_t)sf3_opt_count);
    for (int i = 0; i < sf3_opt_count; i++) before[(size_t)i] = *sf3_opt_table[i].v;
    sf3_opt_imply();
    g_implied.assign(before.begin(), before.end());
    g_asked = before;
    for (int i = 0; i < sf3_opt_count; i++) {
        g_implied[(size_t)i] = *sf3_opt_table[i].v;
        if (*sf3_opt_table[i].v != before[(size_t)i])
            fprintf(stderr, "sf3pc: switch %s %d -> %d (options.h's implications)\n", sf3_opt_table[i].name, before[(size_t)i],
                    *sf3_opt_table[i].v);
    }
}

// (12 Dec 2026) the Escape menu set switch V to VALUE: the switches the implications had changed go back to what was asked of them first,
// then the implications again (Select Weather back to Off takes the Changing Weather it had brought with it)
void switch_set_live(int *v, int value)
{
    bool known = g_asked.size() == (size_t)sf3_opt_count;
    for (int i = 0; known && i < sf3_opt_count; i++) {
        int &now = *sf3_opt_table[i].v, &ask = g_asked[(size_t)i];
        if (now == g_implied[(size_t)i]) now = ask;
        else ask = now;                                 // (set somewhere else since)
        if (&now == v) ask = value;
    }
    *v = value;
    sf3_opt_imply();
    for (int i = 0; known && i < sf3_opt_count; i++) g_implied[(size_t)i] = *sf3_opt_table[i].v;
}

static int g_set_count;            // (launcher) the switches set so far: switches_set_count below

static bool set_one(std::string s, char *why, size_t n)
{
    while (!s.empty() && (s.back() == ' ' || s.back() == '\t' || s.back() == '\r')) s.pop_back();
    size_t b = s.find_first_not_of(" \t");
    if (b == std::string::npos) return true;
    s = s.substr(b);
    if (s.compare(0, 4, "OPT_") == 0) s = s.substr(4);
    int v = 1;
    size_t eq = s.find('=');
    if (eq != std::string::npos) {
        char *e;
        v = (int)strtol(s.c_str() + eq + 1, &e, 0);
        if (*e) { snprintf(why, n, "--opt: %s: the value is not a number", s.c_str()); return false; }
        s = s.substr(0, eq);
    }
    int r = sf3_opt_set(s.c_str(), v);
    if (!r) { snprintf(why, n, "no switch %s in this build (options.h)", s.c_str()); return false; }
    if (r < 0) {
        snprintf(why, n, "%s is compile-time in this build (m3/tools/rt_hand.json \"fixed\", or a build without the "
                 "runtime-switch transform): it needs a program built with it", s.c_str());
        return false;
    }
    g_set_count++;
    return true;
}

bool switches_arg(const char *spec, char *why, size_t n)
{
    std::string s(spec);
    size_t p = 0;
    for (;;) {
        size_t c = s.find(',', p);
        if (!set_one(s.substr(p, c == std::string::npos ? std::string::npos : c - p), why, n)) return false;
        if (c == std::string::npos) return true;
        p = c + 1;
    }
}

bool switches_file(const char *path, char *why, size_t n)
{
    FILE *f = fopen(path, "rb");
    if (!f) { snprintf(why, n, "--opts: %s cannot be read", path); return false; }
    std::string t;
    char buf[4096];
    size_t k;
    while ((k = fread(buf, 1, sizeof buf, f)) > 0) t.append(buf, k);
    fclose(f);
    size_t sw = t.find("\"switches\"");
    if (sw != std::string::npos) {                           // a builder record: "switches": ["NAME", "NAME=N", ...]
        size_t a = t.find('[', sw), e = t.find(']', sw);
        if (a == std::string::npos || e == std::string::npos) { snprintf(why, n, "--opts: %s: no switches list", path); return false; }
        for (size_t p = a; (p = t.find('"', p + 1)) != std::string::npos && p < e;) {
            size_t q = t.find('"', p + 1);
            if (!set_one(t.substr(p + 1, q - p - 1), why, n)) return false;
            p = q;
        }
        return true;
    }
    size_t p = 0;                                           // a preset: one switch a line
    while (p <= t.size()) {
        size_t e = t.find('\n', p);
        std::string ln = t.substr(p, e == std::string::npos ? std::string::npos : e - p);
        size_t h = ln.find('#');
        if (h != std::string::npos) ln = ln.substr(0, h);
        if (!set_one(ln, why, n)) return false;
        if (e == std::string::npos) break;
        p = e + 1;
    }
    return true;
}

// (launcher, 9 Dec 2026) the switches set so far by --opt, --opts, the install's file and sf3pc.ini's [run] opts: main
// says how many a file set
int switches_set_count(void) { return g_set_count; }

// (launcher, 9 Dec 2026) --list-switches: every switch of this build as JSON on stdout, for the launcher's check of a
// profile's names against the program it starts (tools/installer/gui/launcher.py): its name, its value when nothing sets
// it (options.h's, or the build's preset), whether it is fixed (compile-time in this build: only that value is taken) or
// runtime, and its class (m3/tools/rt_classes.json: Live, On load, New game; one not listed there is New game)
extern "C" const char *const sf3_opt_class[];
extern "C" int sf3_opt_is_fixed(const char *name);
int switches_list(const char *version)
{
    std::string v;
    for (const char *p = version; *p; p++) {
        if (*p == '"' || *p == '\\') v += '\\';
        v += *p;
    }
    printf("{\"format\": \"sf3pc-switches\", \"version\": 1, \"program\": \"%s\", \"count\": %d, \"switches\": [\n", v.c_str(), sf3_opt_count);
    for (int i = 0; i < sf3_opt_count; i++)
        printf(" {\"name\": \"%s\", \"default\": %d, \"fixed\": %s, \"class\": \"%s\"}%s\n", sf3_opt_table[i].name, sf3_opt_table[i].def,
               sf3_opt_is_fixed(sf3_opt_table[i].name) ? "true" : "false", sf3_opt_class[i], i + 1 < sf3_opt_count ? "," : "");
    printf("]}\n");
    return 0;
}

// (PC saves, snapshot.cpp) every switch's value as the save was made (the game's state follows them: a load brings the
// save's own back, as the program running then had them), and what the Esc menu's changes were asked as
void switches_snap(SnapIO &io)
{
    int n = sf3_opt_count;
    io.v(n);
    if (n != sf3_opt_count) { io.bad = true; return; }
    for (int i = 0; i < n; i++) io.v(*sf3_opt_table[i].v);
    io.vec(g_asked);
    io.vec(g_implied);
}
