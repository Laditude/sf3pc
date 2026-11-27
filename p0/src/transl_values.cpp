// The translation's engine values (docs/PC_NATIVE.md "The translation's engine values", docs/INSTALL.md "The translation's
// engine values"): the 19 menu constants the fan translation changes, which the game C reads as TRV(SITE_ID)
// (decomp/include/transl_values.h) = sf3_trv[TRVI_<ID>] under PLATFORM_PC. The build's trv.cpp (m3/build.py gen_trv) defines
// sf3_trv[] with the originals' values; an install with the translation's discs (original + --linked image, or a
// translated image alone) holds one data file per scenario, FOLDER/translation/trv_<S3|S1|S2|PD>.json, in the pipeline's
// own format ({"format": 1, "values": {"<site id>": n, ...}}; tools/installer/sf3install.py's `trv` step writes them from
// the player's translated modules with the pipeline's tools/builder/transl_values.py). This reads them:
//   - at the start, from the folder beside the install's disc folder (FOLDER/translation, found from the layout's folder),
//     or --trv-dir DIR (a folder of such files; --no-trv: none, the originals' values);
//   - sf3_trv[] is filled from the table of the scenario that is active: S3 (bank 0), S1, S2 or the PD (banks 1-3), looked
//     up each frame in the scenario layer's campaign block (byte 1, banks.h BANK_ACTIVE), so a bank switch changes the
//     values as the active scenario's translation has them. A scenario with no file (an original disc, nothing linked) has
//     the originals' values. No file at all: nothing changes, the program runs as before.
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <string>
#include <vector>
#include <filesystem>
#include "sat.h"

extern "C" {
extern int sf3_trv[];
extern const int sf3_trv_default[];
extern const char *const sf3_trv_names[];
extern const int sf3_trv_n;
extern const unsigned sf3_trv_campaign;
}

static const char *const TAGS[4] = {"S3", "S1", "S2", "PD"};          // bank 0..3 (docs/SCENARIO_BANKS.md section 0)
struct Table { bool have = false; std::string file; std::vector<int> v; };
static Table g_tab[4];
static int g_active = -1;
static bool g_off = false;

static int site_index(const std::string &id)
{
    for (int i = 0; i < sf3_trv_n; i++) if (id == sf3_trv_names[i]) return i;
    return -1;
}

// {"format": 1, "values": {"ID": n, ...}}: the values' pairs only
static bool load_file(const std::string &path, Table &t, char *why, size_t n)
{
    FILE *f = fopen(path.c_str(), "rb");
    if (!f) { snprintf(why, n, "%s cannot be read", path.c_str()); return false; }
    std::string s;
    char buf[4096];
    size_t k;
    while ((k = fread(buf, 1, sizeof buf, f)) > 0) s.append(buf, k);
    fclose(f);
    size_t p = s.find("\"values\"");
    if (s.find("\"format\"") == std::string::npos || p == std::string::npos) {
        snprintf(why, n, "%s: not a translation values file (format 1)", path.c_str()); return false;
    }
    t.v.assign(sf3_trv_default, sf3_trv_default + sf3_trv_n);
    p = s.find('{', p);
    size_t e = s.find('}', p);
    while (p != std::string::npos && e != std::string::npos) {
        size_t a = s.find('"', p + 1);
        if (a == std::string::npos || a > e) break;
        size_t b = s.find('"', a + 1);
        size_t c = s.find(':', b);
        char *end;
        long v = strtol(s.c_str() + c + 1, &end, 10);
        if (end == s.c_str() + c + 1) { snprintf(why, n, "%s: a value that is not a number", path.c_str()); return false; }
        int i = site_index(s.substr(a + 1, b - a - 1));
        if (i < 0) {
            snprintf(why, n, "%s: no site %s in this build (another site list than the program's)", path.c_str(),
                     s.substr(a + 1, b - a - 1).c_str());
            return false;
        }
        t.v[i] = (int)v;
        p = (size_t)(end - s.c_str()) - 1;
    }
    t.have = true;
    t.file = path;
    return true;
}

static void apply(int bank, bool say)
{
    const Table *t = bank >= 0 && bank < 4 && g_tab[bank].have ? &g_tab[bank] : nullptr;
    for (int i = 0; i < sf3_trv_n; i++) sf3_trv[i] = t ? t->v[i] : sf3_trv_default[i];
    g_active = bank;
    if (!say) return;
    std::string d;
    int nd = 0;
    for (int i = 0; i < sf3_trv_n; i++)
        if (sf3_trv[i] != sf3_trv_default[i]) { nd++; d += std::string(d.empty() ? "" : ", ") + sf3_trv_names[i] + "=" + std::to_string(sf3_trv[i]); }
    fprintf(stderr, "sf3pc: translation values for %s: %s (%d sites, %d differ from the originals%s%s)\n", bank >= 0 && bank < 4 ? TAGS[bank] : "?",
            t ? t->file.c_str() : "none: the originals'", sf3_trv_n, nd, nd ? ": " : "", d.c_str());
}

// at the start, after the disc is open: the tables, then the S3 one in place
bool trv_init(const char *dir_arg, bool none, char *why, size_t n)
{
    g_off = none;
    if (g_off || sf3_trv_n == 0) return true;
    namespace fs = std::filesystem;
    std::string dir = dir_arg ? dir_arg : "";
    if (dir.empty() && !g_folder_dir.empty()) {
        fs::path p = fs::path(g_folder_dir).lexically_normal();
        if (p.filename().empty()) p = p.parent_path();
        dir = (p.parent_path() / "translation").string();
    }
    if (dir.empty()) return true;
    std::error_code ec;
    int found = 0;
    for (int b = 0; b < 4; b++) {
        std::string f = dir + "/trv_" + TAGS[b] + ".json";
        if (!fs::exists(f, ec)) continue;
        if (!load_file(f, g_tab[b], why, n)) return false;
        found++;
    }
    if (!found) { if (dir_arg) { snprintf(why, n, "--trv-dir %s: no trv_<S3|S1|S2|PD>.json in it", dir_arg); return false; } return true; }
    apply(0, true);
    return true;
}

// each frame: the active scenario's table (a bank switch)
void trv_frame(void)
{
    if (g_active < 0 || !sf3_trv_campaign) return;
    int b = rd8(sf3_trv_campaign + 1) & 3;
    if (b != g_active) apply(b, true);
}
