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
// profile here: the PC's mod manager (later) sets the same flags.
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <string>
#include <vector>

extern "C" int sf3_opt_set(const char *name, int v);         // the build's opts.cpp (m3/build.py): 0 for an unknown name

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
