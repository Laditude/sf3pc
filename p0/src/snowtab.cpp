// The snow ground's table on the PC (18 Dec 2026, the owner's PSN1 A; docs/PC_NATIVE.md "The snow ground", docs/INSTALL.md "The snow
// ground").
//
// With Changing Weather (or Select Weather) on, 1ST's s1st_snow_load (SF3 Decomp decomp/s3/1st.c, decomp/include/snow_ground.h) reads,
// on a snow day, a map's snow twin from its bank's container instead of the map's own file, by a table of 920 bytes at SNOW_TAB_AT:
// 'SNOW', each bank's container id, each bank's twin count, a run-time word, then 150 entries (map id, the twin's sector << 19 | its
// bytes). On the Saturn the image step writes the table into 1ST's relinked room; the PC runs 1ST in the original's layout, so the table
// has a page of the platform's own (addrplan.h PC_SNOWTAB_AT; m3/tools/pc_layer.py passes it as -DSNOW_TAB_AT). The installer's banks
// step makes the containers (banks/files: _SNOW3.BIN in the root, S1/_SMFFFF.BIN, S2/_2MFFFF.BIN, with the ids the table names) and
// writes the table beside them as banks/snow_table.bin (SF3Sync banks_build.py snow_pc, SNOW_PC=1; tools/installer/banks.py compose).
//
// snow_tab_init (at the start, after the disc is open): the install's banks/snow_table.bin when the folder in use is a banks folder
// (INSTALL/banks or a profile's INSTALL/banks-<profile>: a profile's layout names the install's files, so the same ids), or FILE_ARG
// (--snow-table: tests); checked (the size, 'SNOW', counts within the entries, a container for each bank that has twins, entries
// grouped by bank). snow_tab_fill writes it at PC_SNOWTAB_AT: at the start and after a PC save is loaded (snapshot.cpp: a save holds
// the whole extension region, so a save made with another install's table would bring that one back; the run-time word goes back to
// 0, after which 1ST forgets the container's load slot before its next twin read, which is always safe).
// No file (Scenario 3 installed alone, an install made before this), a damaged one, or the region not mapped (--ram-cart 0): the page
// stays zero, 1ST finds no 'SNOW' and every map is read from its own file, as before.
#include <cstdio>
#include <cstring>
#include <string>
#include <vector>
#include <filesystem>
#include "sat.h"
#include "addrplan.h"

namespace {
const size_t TAB_BYTES = 920, HEAD = 20, ENTRY = 6, N = 150;     // snow_ground.h SNOW_TAB_BYTES, _HEAD, _ENTRY, _N
std::vector<unsigned char> g_tab;                                 // the table as the file has it (big-endian, as the game reads it)
std::string g_path;

u32 be16(const unsigned char *p) { return (u32)p[0] << 8 | p[1]; }
}

// -> "" when the bytes are a table this program can use, else why not
static std::string snow_tab_check(const std::vector<unsigned char> &t)
{
    if (t.size() != TAB_BYTES) return "not " + std::to_string(TAB_BYTES) + " bytes";
    if (memcmp(t.data(), "SNOW", 4)) return "no 'SNOW' at its start";
    size_t n = 0;
    for (int b = 0; b < 4; b++) {
        if (t[12 + b] && !be16(&t[4 + 2 * b])) return "bank " + std::to_string(b) + " has twins but no container";
        n += t[12 + b];
    }
    if (n > N) return std::to_string(n) + " twins (the table holds " + std::to_string(N) + ")";
    if (t[16] | t[17] | t[18] | t[19]) return "its run-time word is not 0";
    for (size_t k = 0; k < n; k++)
        if (!be16(&t[HEAD + ENTRY * k])) return "entry " + std::to_string(k) + " names no map";
    return "";
}

void snow_tab_fill(void)
{
    if (g_tab.empty() || !mem_mapped(PC_SNOWTAB_AT) || !mem_mapped(PC_SNOWTAB_AT + PC_SNOWTAB_SIZE - 1)) return;
    for (u32 k = 0; k < PC_SNOWTAB_SIZE; k++) wr8(PC_SNOWTAB_AT + k, k < g_tab.size() ? g_tab[k] : 0);
}

void snow_tab_init(const char *file_arg)
{
    namespace fs = std::filesystem;
    g_tab.clear(); g_path.clear();
    std::string path = file_arg ? file_arg : "";
    if (path.empty() && !g_folder_dir.empty()) {
        fs::path p = fs::path(g_folder_dir).lexically_normal();
        if (p.filename().empty()) p = p.parent_path();
        if (p.filename().string().rfind("banks", 0) != 0) return;   // (INSTALL/S3: no banks, no containers)
        path = (p.parent_path() / "banks" / "snow_table.bin").string();
    }
    if (path.empty()) return;
    FILE *f = fopen(path.c_str(), "rb");
    if (!f) return;
    std::vector<unsigned char> t(TAB_BYTES + 1);
    t.resize(fread(t.data(), 1, t.size(), f));
    fclose(f);
    std::string why = snow_tab_check(t);
    if (!why.empty()) { fprintf(stderr, "sf3pc: %s: %s: no snow on the ground (every map is read from its own file)\n", path.c_str(), why.c_str()); return; }
    g_tab = t; g_path = path;
    if (!mem_mapped(PC_SNOWTAB_AT)) {
        printf("sf3pc: snow ground: the extension region is not mapped (--ram-cart 0): no snow on the ground\n");
        return;
    }
    snow_tab_fill();
    printf("sf3pc: snow ground: %s: %u twins (S3 %u, S1 %u, S2 %u) at 0x%08X\n", path.c_str(), (unsigned)(t[12] + t[13] + t[14] + t[15]),
           (unsigned)t[12], (unsigned)t[13], (unsigned)t[14], PC_SNOWTAB_AT);
}
