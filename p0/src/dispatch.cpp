// Calls by address (PC_NATIVE.md §2.2): the host function for a Saturn address, given what is loaded there now.
//
// Every unit of the game C linked in (units.h; the build's registry, units_reg.cpp) carries its table: every ORIG()
// function by address (@pc_disp_<unit>, the IR rewrite's). Platform functions (the BIOS, GFS, SGL's assembly) are
// registered by address and come first; then the resident units in the registry's order (1ST first); then the PC
// functions (functions with no ORIG() address whose address the C takes: a PC address of their own, 0x10000000 up,
// always callable); then a module's export table entry (`mov.l @(4,pc),r0; jmp @r0; nop; nop; .long target`) is
// followed to its target. An even work-RAM address with none of these runs its original bytes in the SH-2 interpreter
// (kept.cpp), as the Saturn would run them; anything else stops the run with the calls that led there.
//
// Residency by file id (P1). At the start each unit is checked against the opened disc: its file must be there (by
// name) and the bytes its C stands for (the build's size and CRC-32 of the original file at the unit's place) must be
// the disc's. A unit that passes is eligible; one that doesn't (another scenario's scene files, the overlays' new
// files, a module a translation changed) is linked but never resident, so the disc's own bytes run instead. Then the
// file layer reports every load (file id, place in the file, address, length): a load that puts an eligible unit's
// file bytes at its base, at the unit's place in the file, makes it resident; any other load over its range ends its
// residency. Overlays sharing an address so swap as the game loads them. When a load covers a unit's base its
// C-defined data (in the PC data region, 0x18000000 up) is put back to its initial bytes, as a reload of the file
// resets the Saturn's; its DATA_AT() bytes (a switch's changes to the file's own data) are written over every load of
// its range. (P8, PC_NATIVE.md §19) A DATA_AT() under a runtime switch is written only while its gate holds
// (pc_gate_holds), and an ORIG() function under one is a gated entry, tried before the unit's own at that address.
//
// (P6) An install's banks (docs/INSTALL.md "The banks"; cdfile.cpp's layout 2): its record names the unit each built
// file holds (`UNIT` lines: the S1/S2 scene files by their port names in a bank's directory, a scenario's own build of a
// module, a module whose data the scenario changed, the translation's modules), with the CRC-32 of the file's bytes the
// unit stands for there. Each becomes a row of its own: the unit's tables again, eligible when the file's bytes are the
// record's (a damaged file runs from its bytes, as a changed one does), resident by that file's id, so a bank switch
// (another directory, the swapped entries) loads the right unit as any load does.
//
// A unit's bytes put back by a copy (not a load) make it resident again. X007 parks 0x06070000-0x06087FFF (X012 and
// X013) in VDP1's frame buffers around every combat scene (s1st_fb_copy_start, the 1x frame-buffer shadow: vdp1fb.cpp)
// and copies it back afterwards; the combat's own files load over that range meanwhile, which ends the two units'
// residency. The copy back is the game's C (no load the file layer sees), so without this rule X012 and X013 ran as
// their original code in the interpreter for the rest of the battle while their C-defined data stayed in the PC data
// region. The rule: a unit that was resident and lost it is resident again when a call by address reaches one of its
// functions and its whole range in Saturn memory equals its file's bytes with its DATA_AT bytes (the image a load
// leaves: the C never writes its own range, its data is in the PC data region; checked over the battles). Its
// C-defined data is kept, as the Saturn's restored range keeps the module's data from the moment it was parked
// (a reload of the file still resets it: residency_load). Cost: 16 bytes compared at the call's address, the whole
// range (up to ~100 KB) only when those match; the file is read once per unit, at its first loss.
#include "sat.h"
#include "snapshot.h"
#include "units.h"
#include <algorithm>
#include <cctype>
#include <string>
#include <cstdio>
#include <cstdarg>
#include <cstdlib>
#include <cstring>
#include <ctime>
#include <map>
#include <unordered_map>
#include <vector>
#include "plat.h"

struct Unit {
    const PcUnit *u;
    bool always;                                 // 1ST: loaded by the platform before anything runs
    bool eligible;                               // its file is on this disc with the original bytes
    bool resident;
    int file_id;                                 // its file's id on this disc (-1: none)
    u32 offset, crc;                             // its place in that file, the CRC-32 of its bytes (the registry's, or
                                                 // an install record's row: P6)
    u32 size;                                    // its range from the base
    u64 loads;                                   // times it was loaded
    u64 patched;                                 // DATA_AT bytes written over its loads
    bool displaced;                              // was resident, lost it to another load (see "put back by a copy")
    u64 restored;                                // times its bytes were found put back by a copy
    std::vector<u8> image;                       // its range as a load leaves it (file bytes + DATA_AT), once displaced
};
static std::vector<Unit> g_units;
// (P6) an install's overlay data blocks by the file they come from: copied to the C's block address at each load
struct Blk { u32 at, lba, offset, size; };
static std::map<int, std::vector<Blk>> g_blocks;
static void blocks_copy(int id)
{
    auto i = g_blocks.find(id);
    if (i == g_blocks.end()) return;
    for (const Blk &bl : i->second) {
        std::vector<u8> b(((bl.offset + bl.size + 2047) & ~2047u) - (bl.offset & ~2047u));
        disc_read(bl.lba + bl.offset / 2048, (u32)b.size() / 2048, b.data());
        for (u32 k = 0; k < bl.size; k++) bus_wr8(bl.at + k, b[(bl.offset & 2047u) + k]);
    }
}
// address -> (unit, function, gate), registry order; a unit's gated functions (P8) before its own at the same address
struct AtEnt { int first; void *second; int gate; };
static std::unordered_map<u32, std::vector<AtEnt>> g_at;
static bool gate_ok(int g) { return !g || pc_gate_holds(g); }
static std::unordered_map<u32, void *> g_pcfn;

struct Hle { hostfn f; const char *name; };
static std::unordered_map<u32, Hle> g_hle;
static std::unordered_map<u32, const char *> g_names;
void trace_last(int n);                                    // sched.cpp

// TEST HOOK (tests/pc_funcdiff): a fatal stop's message to the test first (it may end the test case instead of the run)
void (*g_test_fatal)(const char *msg);
// the window's (frontend.h): set while a window runs; null headless, in M2 and in the tests
void (*g_fe_fatal)(const char *msg, const char *log_path);
char g_fe_crash_dir[600];

// With a window, a fatal stop's report (the message, the last calls, what the run's parts did: what a headless run
// prints) goes into a crash log in g_fe_crash_dir, crash_YYYYMMDD-HHMMSS.log, and from there to the console as well;
// the window then shows the player the message and the log's path and ends the process. Returns false when the log
// cannot be written (the report then goes to the console as without a window).
static bool fatal_log(const char *msg, char *path, size_t n)
{
    time_t t = time(nullptr);
    struct tm lt;
    plat_localtime(&t, &lt);
    snprintf(path, n, "%scrash_%04d%02d%02d-%02d%02d%02d.log", g_fe_crash_dir, lt.tm_year + 1900, lt.tm_mon + 1,
             lt.tm_mday, lt.tm_hour, lt.tm_min, lt.tm_sec);
    FILE *f = fopen(path, "w+");
    if (!f) return false;
    fprintf(f, "SF3PC stopped with an error (%04d-%02d-%02d %02d:%02d:%02d)\n", lt.tm_year + 1900, lt.tm_mon + 1,
            lt.tm_mday, lt.tm_hour, lt.tm_min, lt.tm_sec);
    fflush(f);
    fflush(stdout);
    fflush(stderr);
    int o1 = plat_dup(1), o2 = plat_dup(2);
    plat_dup2(plat_fileno(f), 1);
    plat_dup2(plat_fileno(f), 2);
    fprintf(stderr, "sf3pc: %s\n", msg);
    trace_last(24);
    void run_report(void);                                 // sched.cpp
    run_report();
    fflush(stdout);
    fflush(stderr);
    plat_dup2(o1, 1);
    plat_dup2(o2, 2);
    plat_close(o1);
    plat_close(o2);
    rewind(f);                                             // the same report on the console
    char buf[4096];
    size_t k;
    while ((k = fread(buf, 1, sizeof buf, f)) > 0) fwrite(buf, 1, k, stderr);
    fclose(f);
    fflush(stderr);
    return true;
}

void fatal(const char *fmt, ...)
{
    va_list ap;
    if (g_test_fatal) {
        char msg[512];
        va_start(ap, fmt);
        vsnprintf(msg, sizeof msg, fmt, ap);
        va_end(ap);
        g_test_fatal(msg);
    }
    if (g_fe_fatal) {
        char msg[1024], path[700];
        va_start(ap, fmt);
        vsnprintf(msg, sizeof msg, fmt, ap);
        va_end(ap);
        if (fatal_log(msg, path, sizeof path)) g_fe_fatal(msg, path);        // does not return
        fprintf(stderr, "sf3pc: %s\n", msg);
        trace_last(24);
        void run_report(void);
        run_report();
        fflush(stdout);
        g_fe_fatal(msg, "");
    }
    va_start(ap, fmt);
    fprintf(stderr, "sf3pc: ");
    vfprintf(stderr, fmt, ap);
    fprintf(stderr, "\n");
    va_end(ap);
    trace_last(24);
    void run_report(void);                                 // sched.cpp
    run_report();
    fflush(stdout);
    exit(2);
}

void kept_hle(u32 addr, hostfn f);                         // kept.cpp: kept code reaches it too
void disp_hle(u32 addr, hostfn f, const char *name)
{
    g_hle[addr & 0x1FFFFFFF] = {f, name};
    kept_hle(addr & 0x1FFFFFFF, f);
}

// (P6) a 1ST function the platform names by its ORIG() address, where the program's image has it: a built image's 1ST
// is laid out afresh (m3/build.py --image); the original disc's is the address itself
static u32 pair_find(const unsigned (*t)[2], int n, u32 a)
{
    int lo = 0, hi = n;
    while (lo < hi) {
        int mid = (lo + hi) / 2;
        if (t[mid][0] < a) lo = mid + 1; else hi = mid;
    }
    return lo < n && t[lo][0] == a ? t[lo][1] : a;
}

u32 img_fn(u32 orig) { return pair_find(pc_image_remap, pc_image_remap_n, orig); }

const char *disp_name(u32 addr)
{
    auto i = g_names.find(addr & 0x1FFFFFFF);
    if (i != g_names.end()) return i->second;
    auto h = g_hle.find(addr & 0x1FFFFFFF);
    return h != g_hle.end() ? h->second.name : 0;
}

void wc_data_fill(u32 data_at, u32 data_n);               // wcdata.cpp (wcpc): the install's weapon colours tables over X014's zeros

void unit_data_reset(int k)
{
    const PcUnit *u = g_units[k].u;
    if (*u->data_n) {
        memcpy(sat_ptr(*u->data_at), u->data, *u->data_n);
        wc_data_fill(*u->data_at, *u->data_n);              // (only the unit that holds the tables: they are put back after every reset)
    }
}

// a unit's DATA_AT() bytes over its file's, all of them (residency_load writes those inside each load)
void unit_patches_apply(int k)
{
    const PcUnit *u = g_units[k].u;
    for (int i = 0; i < *u->patch_n; i++)
        if (gate_ok(u->patch[i].gate))
            for (u32 j = 0; j < u->patch[i].n; j++) bus_wr8(u->patch[i].at + j, u->patch[i].bytes[j]);
}

static u32 crc32(const u8 *p, size_t n)
{
    static u32 t[256];
    if (!t[1])
        for (u32 i = 0; i < 256; i++) {
            u32 c = i;
            for (int k = 0; k < 8; k++) c = c & 1 ? 0xEDB88320u ^ (c >> 1) : c >> 1;
            t[i] = c;
        }
    u32 c = 0xFFFFFFFFu;
    for (size_t i = 0; i < n; i++) c = t[(c ^ p[i]) & 0xFF] ^ (c >> 8);
    return c ^ 0xFFFFFFFFu;
}

void disp_init(void)
{
    u32 data_end = 0;
    for (int k = 0; k < pc_units_n; k++) {
        const PcUnit *u = &pc_units[k];
        if (*u->data_n && *u->data_at + *u->data_n > data_end) data_end = *u->data_at + *u->data_n;
    }
    if (data_end && !mem_add(PC_DATA_REGION, data_end - PC_DATA_REGION, "PC data (the units' C-defined data)"))
        fatal("the PC data region (0x%08X-0x%08X) can't be mapped", PC_DATA_REGION, data_end);
    g_units.resize(pc_units_n);
    std::map<int, std::vector<u8>> files;        // the disc's files the units name, read once each
    int eligible = 0, differ = 0;
    int first_other = -1;                        // 1ST's row when the disc's 1ST.BIN has other bytes (an install row may cover it)
    for (int k = 0; k < pc_units_n; k++) {
        Unit &m = g_units[k];
        m.u = &pc_units[k];
        m.always = m.u->file && !strcmp(m.u->file, "1ST.BIN");
        m.eligible = m.resident = false;
        m.file_id = -1;
        m.offset = m.u->offset;
        m.crc = m.u->crc;
        m.size = m.u->size;
        m.loads = 0;
        m.patched = 0;
        m.displaced = false;
        m.restored = 0;
        u32 lba, fsize;
        int id;
        if (m.u->file && disc_file(m.u->file, &lba, &fsize, &id) && m.u->offset < fsize) {
            m.file_id = id;
            if (!m.size) m.size = fsize - m.u->offset;           // (M2's registry: no size or CRC, the file's rest)
            if (!m.u->crc) m.eligible = true;
            else if (m.u->offset + m.u->size <= fsize) {
                auto f = files.find(id);
                if (f == files.end()) {
                    std::vector<u8> b((fsize + 2047) & ~2047u);
                    disc_read(lba, (u32)b.size() / 2048, b.data());
                    b.resize(fsize);
                    f = files.emplace(id, std::move(b)).first;
                }
                m.eligible = crc32(f->second.data() + m.u->offset, m.u->size) == m.u->crc;
                if (!m.eligible) differ++;
            }
        }
        if (m.always && !m.eligible) first_other = k;        // (decided after the install's rows, below)
        eligible += m.eligible;
        if (m.u->gate_n)
            for (int i = 0; i < *m.u->gate_n; i++) {
                g_at[m.u->gate[i].a].push_back({k, m.u->gate[i].f, m.u->gate[i].gate});
                g_names[m.u->gate[i].a] = "";
            }
        for (int i = 0; i < *m.u->disp_n; i++) {
            g_at[m.u->disp[i].a].push_back({k, m.u->disp[i].f, 0});
            g_names[m.u->disp[i].a] = "";                   // names come from the trace tools (the C's names)
        }
        for (int i = 0; i < *m.u->pcfn_n; i++) g_pcfn[m.u->pcfn[i].a] = m.u->pcfn[i].f;
        unit_data_reset(k);
    }
    // (P8/P6) the split battles' continuation record and its second place (split.h version 2; m3/tools/pc_layer.py
    // SPLIT_REC_ADDR, SPLIT_TMP_ADDR): a PC range of their own, whatever units the program holds (the code is X039's)
    if (pc_units_n && !mem_mapped(0x1CF00000) && !mem_add(0x1CF00000, 0x100000, "the split battles' record"))
        fatal("the split battles' record (0x1CF00000) can't be mapped");
    // (P6) an install's rows: the unit each built file holds, by the record's word (see the head)
    int rows = 0, rows_ok = 0;
    for (const InstallUnit &r : g_install_units) {
        int k = -1;
        for (int i = 0; i < pc_units_n && k < 0; i++)
            if (!strcmp(pc_units[i].name, r.unit.c_str())) k = i;
        if (k < 0) { fprintf(stderr, "sf3pc: the install names a unit this program lacks: %s\n", r.unit.c_str()); continue; }
        u32 in_file;
        int id = disc_file_at(r.lba, &in_file);
        u32 lba, fsize;
        if (id < 0 || in_file || !disc_file_by_id(id, &lba, &fsize, 0) || r.offset + r.size > fsize) {
            fprintf(stderr, "sf3pc: the install's row for %s names no file at %u\n", r.unit.c_str(), r.lba);
            continue;
        }
        g_units.push_back(Unit());
        int j = (int)g_units.size() - 1;
        Unit &m = g_units[j];
        m.u = &pc_units[k];
        m.always = false;
        m.resident = m.displaced = false;
        m.file_id = id;
        m.offset = r.offset;
        m.crc = r.crc;
        m.size = r.size;
        m.loads = m.patched = m.restored = 0;
        std::vector<u8> b(((r.offset + r.size + 2047) & ~2047u) - (r.offset & ~2047u));
        disc_read(lba + r.offset / 2048, (u32)b.size() / 2048, b.data());
        m.eligible = crc32(b.data() + (r.offset & 2047u), r.size) == r.crc;
        if (!m.eligible) fprintf(stderr, "sf3pc: %s: its file at %u is not the install record's (the install is damaged: "
                                 "tools/installer verify); it runs from its own bytes\n", r.unit.c_str(), r.lba);
        rows++; rows_ok += m.eligible;
        if (m.u->gate_n)
            for (int i = 0; i < *m.u->gate_n; i++) g_at[m.u->gate[i].a].push_back({j, m.u->gate[i].f, m.u->gate[i].gate});
        for (int i = 0; i < *m.u->disp_n; i++) g_at[m.u->disp[i].a].push_back({j, m.u->disp[i].f, 0});
    }
    if (rows && getenv("SF3PC_DEBUG"))
        printf("sf3pc: the install's rows: %d (%d eligible)\n", rows, rows_ok);
    // 1ST.BIN with other bytes than the C's original: an install whose record names it (a translated release's 1ST, its
    // patcher's bytes inside functions the C replaces: tools/installer units_table.json) runs 1ST's C from that row,
    // loaded before anything runs as 1ST always is; anything else is a disc this program wasn't built for
    if (first_other >= 0) {
        int row = -1;
        for (size_t j = pc_units_n; j < g_units.size() && row < 0; j++)
            if (g_units[j].u == g_units[first_other].u && g_units[j].eligible) row = (int)j;
        if (row >= 0) {
            g_units[first_other].always = false;
            g_units[row].always = true;
            fprintf(stderr, "sf3pc: 1ST.BIN is the install record's (other bytes than the original's): its C runs\n");
        } else {
            if (pc_image_name[0])
                fatal("1ST.BIN on this disc is not the one this program was built for (%s: m3/build.py --image)",
                      pc_image_name);
            fatal("1ST.BIN on this disc is not the one the build's C stands for (the original S3 V1.001; an image made by "
                  "SF3Sync's builder needs a program built for it: m3/tools/image_units.py, m3/build.py --image)");
        }
    }
    // (P6) the install's aliases reached from code the interpreter runs as well (kept.cpp)
    void kept_alias(u32 from, u32 to);
    for (auto &x : g_install_aliases) kept_alias(x.first, x.second);
    for (int i = 0; i < pc_image_alias_n; i++)              // (and the program's own: SF3X's thunks -> the layer)
        if (pc_image_alias[i][0]) kept_alias(pc_image_alias[i][0], pc_image_alias[i][1]);
    // (P6) an overlay's data block the C names at its place in the block area (units.py): the block of the file the
    // overlay was loaded from, put there at each load (a bank's Bestiary is another file with another block)
    for (const InstallBlock &bl : g_install_blocks) {
        u32 at = 0, in_file;
        for (int i = 0; i < pc_blocks_n; i++)
            if (pc_blocks[i].name && bl.name == pc_blocks[i].name) at = pc_blocks[i].at;
        int id = disc_file_at(bl.lba, &in_file);
        if (!at || id < 0) { fprintf(stderr, "sf3pc: the install names a data block this program lacks: %s\n", bl.name.c_str()); continue; }
        // the block's real size, up to 64 KB (mem_add rounds to its 1 MB table steps); it must end before the next block's
        // place or the split battles' record (units.py BLOCK_END)
        u32 sz = (bl.size + 0xFFFFu) & ~0xFFFFu, room = 0x1CF00000u - at;
        for (int i = 0; i < pc_blocks_n; i++)
            if (pc_blocks[i].name && pc_blocks[i].at > at && pc_blocks[i].at - at < room) room = pc_blocks[i].at - at;
        if (sz > room)
            fatal("the data block %s is %u bytes but has room for %u before the next block or the split record "
                  "(m3/tools/units.py BLOCK_ROOM_MB)", bl.name.c_str(), bl.size, room);
        if (!mem_mapped(at) && !mem_add(at & ~0xFFFFFu, sz ? sz : 0x10000u, "an overlay's data block (an install's)"))
            fatal("the data block %s (0x%08X) can't be mapped", bl.name.c_str(), at);
        g_blocks[id].push_back({at, bl.lba, bl.offset, bl.size});
    }
    if (getenv("SF3PC_DEBUG"))
        printf("sf3pc: %d of %d units eligible on this disc (%d with the file there but other bytes)\n", eligible,
               pc_units_n, differ);
}

static bool resident(const Unit &m)
{
    return m.always || m.resident;
}

// TEST HOOK (tests/pc_funcdiff): unit k alone resident (no other unit's C runs: calls out of it run the original code
// in the interpreter, as funcdiff's runs do), or -1: none
void disp_test_resident_only(int k)
{
    for (size_t i = 0; i < g_units.size(); i++) {
        g_units[i].always = false;
        g_units[i].resident = (int)i == k;
    }
}
// TEST HOOK (tests/pc_funcdiff): every call by address of the game's C, with the host function found (0: none); the
// test may answer another (a recording thunk, a stub)
void *(*g_test_pcfn)(u32 addr, void *f);

// the file layer: bytes [pos, pos + n) of file `id` are now at [to, to + n)
void residency_load(int id, u32 pos, u32 to, u32 n)
{
    if (!n) return;
    { extern bool g_upreg_on; void upreg_load(int, u32, u32, u32); if (g_upreg_on) upreg_load(id, pos, to, n); }   // the upload registry
    { void vw_load(int, u32, u32); if (g_vw_on) vw_load(id, to, n); }   // --pc-vacated-watch (vacated.cpp, test only)
    to &= 0x1FFFFFFF;
    for (size_t k = 0; k < g_units.size(); k++) {
        Unit &m = g_units[k];
        u32 ub = m.u->base & 0x1FFFFFFF;
        if (!m.size || to >= ub + m.size || to + n <= ub) continue;
        bool same = m.eligible && id == m.file_id && (s64)pos + ((s64)ub - (s64)to) == (s64)m.offset;
        if (!same) {
            if (m.resident && getenv("SF3PC_DEBUG"))
                printf("sf3pc: %s no longer resident (file %d at 0x%08X, frame %u)\n", m.u->name, id, to, g_frames);
            if (m.resident) m.displaced = true;
            m.resident = false;
            continue;
        }
        m.displaced = false;
        if (to <= ub && ub < to + n) {                         // the load starts the unit: a (re)load of its file
            unit_data_reset((int)k);
            blocks_copy(id);
            m.loads++;
            if (getenv("SF3PC_DEBUG"))
                printf("sf3pc: %s resident (load %llu, frame %u)\n", m.u->name, (unsigned long long)m.loads, g_frames);
        }
        m.resident = true;
        const PcUnit *u = m.u;                                  // its DATA_AT() bytes inside this load
        for (int i = 0; i < *u->patch_n; i++)
            for (u32 j = 0; gate_ok(u->patch[i].gate) && j < u->patch[i].n; j++) {
                u32 a = (u->patch[i].at + j) & 0x1FFFFFFF;
                if (a >= to && a < to + n) { bus_wr8(u->patch[i].at + j, u->patch[i].bytes[j]); m.patched++; }
            }
    }
}

// unit k's range as a load leaves it: its file's bytes at its place, its DATA_AT bytes over them
static const std::vector<u8> &unit_image(int k)
{
    Unit &m = g_units[k];
    if (!m.image.empty()) return m.image;
    u32 lba, fsize;
    char name[64];
    if (m.file_id < 0 || !disc_file_by_id(m.file_id, &lba, &fsize, name) || m.offset + m.size > fsize) {
        m.image.assign(1, 0);                                   // (can't be read: never matches)
        return m.image;
    }
    u32 first = m.offset / 2048, last = (m.offset + m.size + 2047) / 2048;
    std::vector<u8> b((last - first) * 2048);
    disc_read(lba + first, last - first, b.data());
    m.image.assign(b.begin() + (m.offset - first * 2048), b.begin() + (m.offset - first * 2048) + m.size);
    u32 ub = m.u->base & 0x1FFFFFFF;
    for (int i = 0; i < *m.u->patch_n; i++)
        for (u32 j = 0; gate_ok(m.u->patch[i].gate) && j < m.u->patch[i].n; j++) {
            u32 a = (m.u->patch[i].at + j) & 0x1FFFFFFF;
            if (a >= ub && a < ub + m.size) m.image[a - ub] = m.u->patch[i].bytes[j];
        }
    return m.image;
}

// a call by address reached unit k's function at a while the unit isn't resident: if it lost its residency to another
// load and its whole range now holds its image again (a copy put it back), it is resident again
static bool unit_put_back(int k, u32 a)
{
    Unit &m = g_units[k];
    if (!m.displaced || !m.eligible || !m.size) return false;
    u32 ub = m.u->base & 0x1FFFFFFF;
    if (a < ub || a + 16 > ub + m.size || !mem_mapped(ub) || !mem_mapped(ub + m.size - 1)) return false;
    const std::vector<u8> &img = unit_image(k);
    if (img.size() != m.size) return false;
    if (memcmp(sat_ptr(a), &img[a - ub], 16) || memcmp(sat_ptr(ub), img.data(), m.size)) return false;
    m.resident = true;
    m.displaced = false;
    m.restored++;
    if (getenv("SF3PC_DEBUG"))
        printf("sf3pc: %s resident again: its bytes were put back by a copy (frame %u)\n", m.u->name, g_frames);
    return true;
}

// the resident unit's C function at addr (no platform function in between): for a platform wrapper that observes a
// C function's calls and then makes them (cdblock.cpp's watch on GFS's CPU copy)
void *disp_unit_fn(u32 a)
{
    auto c = g_at.find(a & 0x1FFFFFFF);
    if (c != g_at.end())
        for (auto &e : c->second)
            if (resident(g_units[e.first]) && gate_ok(e.gate)) return e.second;
    return 0;
}

// where the host function that starts at f ends, as far as the units' functions tell: the next higher start of any unit
// function (0: none). For a wrapper that asks which function a return address lies in (quickturns.cpp): the program is
// built with no unwind tables, so there is no function table to ask
void *disp_fn_next(void *f)
{
    static std::vector<void *> v;
    static size_t n;
    size_t total = 0;
    for (auto &c : g_at) total += c.second.size();
    if (v.empty() || total != n) {
        v.clear();
        for (auto &c : g_at)
            for (auto &e : c.second) v.push_back(e.second);
        std::sort(v.begin(), v.end());
        v.erase(std::unique(v.begin(), v.end()), v.end());
        n = total;
    }
    auto i = std::upper_bound(v.begin(), v.end(), f);
    return i == v.end() ? 0 : *i;
}

// (--pc-vacated-watch, vacated.cpp; test only) the unit function a host code address lies in, as far as the units' tables tell: the
// nearest start at or below it among every unit's ORIG(), gated and PC functions (a static function with none counts as the one
// before it), with its Saturn address and the unit's row (pc_units). The units' objects come first in the link (m3/build.py: link.rsp,
// then the platform's), so an address past the platform's first code (bios.cpp, the first platform object) or more than 256 KB past
// the last start is no unit's.
namespace {
struct FnStart { const void *f; u32 a; int row; bool operator<(const FnStart &o) const { return f < o.f; } };
std::vector<FnStart> g_fn_starts;
const void *g_plat_lo;
}
const void *bios_first_code(void);                         // bios.cpp
bool disp_where(const void *code, u32 *addr, int *row)
{
    if (g_fn_starts.empty()) {
        for (int k = 0; k < pc_units_n; k++) {
            const PcUnit *u = &pc_units[k];
            for (int i = 0; i < *u->disp_n; i++) g_fn_starts.push_back({u->disp[i].f, u->disp[i].a, k});
            if (u->gate_n) for (int i = 0; i < *u->gate_n; i++) g_fn_starts.push_back({u->gate[i].f, u->gate[i].a, k});
            for (int i = 0; i < *u->pcfn_n; i++) g_fn_starts.push_back({u->pcfn[i].f, u->pcfn[i].a, k});
        }
        std::stable_sort(g_fn_starts.begin(), g_fn_starts.end());
        g_fn_starts.erase(std::unique(g_fn_starts.begin(), g_fn_starts.end(),
                                      [](const FnStart &x, const FnStart &y) { return x.f == y.f; }), g_fn_starts.end());
        g_plat_lo = bios_first_code();
        if (g_fn_starts.empty() || g_plat_lo < g_fn_starts.back().f) g_plat_lo = nullptr;   // (another link order: not used)
    }
    if (g_fn_starts.empty() || code < g_fn_starts.front().f || (g_plat_lo && code >= g_plat_lo)) return false;
    auto i = std::upper_bound(g_fn_starts.begin(), g_fn_starts.end(), FnStart{code, 0, 0}) - 1;
    if ((const char *)code - (const char *)i->f > 0x40000) return false;
    *addr = i->a;
    *row = i->row;
    return true;
}
const char *disp_row_name(int row) { return pc_units[row].name; }
const char *disp_row_kind(int row) { return pc_units[row].kind ? pc_units[row].kind : ""; }
const char *disp_row_file_name(int row) { return pc_units[row].file ? pc_units[row].file : ""; }
// the unit's file on this disc (its own row's, else an install row's for it), -1 none
int disp_row_file(int row)
{
    static std::vector<int> cache;
    if (cache.empty()) {
        cache.assign(pc_units_n, -1);
        for (int k = 0; k < pc_units_n; k++) cache[k] = g_units[k].file_id;
        for (size_t j = pc_units_n; j < g_units.size(); j++) {
            int k = (int)(g_units[j].u - pc_units);
            if (cache[k] < 0 && g_units[j].file_id >= 0) cache[k] = g_units[j].file_id;
        }
    }
    return cache[row];
}

// (--pc-vacated-watch's report, test only) the disc's code files (1ST, the modules X0nn, the scene files X1*, EFFECT.BIN) whose bytes
// no eligible unit stands for: what the PC runs as the original's SH-2 code when the game calls into them (a file a unit stands for in
// part, as EFFECT.BIN's blocks, is listed with the parts that have none)
int disc_file_count(void);                                 // cdfile.cpp
void disp_bytes_report(void)
{
    int n = disc_file_count(), listed = 0, files = 0;
    std::string out;
    for (int id = 0; id < n; id++) {
        char nm[300] = "";
        u32 lba, size;
        if (!disc_file_by_id(id, &lba, &size, nm)) continue;
        std::string s = nm;
        for (auto &c : s) c = (char)toupper((unsigned char)c);
        size_t sl = s.rfind('/');
        std::string base = sl == std::string::npos ? s : s.substr(sl + 1);
        bool code = base == "1ST.BIN" || base == "EFFECT.BIN" || (base.size() == 8 && base.compare(0, 2, "X0") == 0 && base.compare(4, 4, ".BIN") == 0)
                    || (base.compare(0, 2, "X1") == 0 && base.size() > 6 && base.compare(base.size() - 4, 4, ".BIN") == 0);
        if (!code || !size) continue;
        files++;
        std::vector<std::pair<u32, u32>> cov;               // [offset, end) the eligible units cover
        for (const Unit &m : g_units)
            if (m.eligible && m.file_id == id && m.size) cov.push_back({m.offset, m.offset + m.size});
        std::sort(cov.begin(), cov.end());
        u32 at = 0, gap = 0;
        std::string parts;
        for (auto &c : cov) {
            if (c.first > at) { gap += c.first - at; char b[48]; snprintf(b, sizeof b, " 0x%X-0x%X", at, c.first - 1); parts += b; }
            if (c.second > at) at = c.second;
        }
        if (at < size) { gap += size - at; char b[48]; snprintf(b, sizeof b, " 0x%X-0x%X", at, size - 1); parts += b; }
        if (!gap) continue;
        listed++;
        char b[400];
        snprintf(b, sizeof b, "vacated-watch:   from the disc's bytes: %s (%u bytes; %s%s)\n", nm, size,
                 cov.empty() ? "no eligible unit" : "parts with no eligible unit:", cov.empty() ? "" : parts.c_str());
        out += b;
    }
    printf("vacated-watch: code files on this disc: %d; run from the disc's bytes (no eligible unit for all or part): %d\n%s", files, listed,
           out.c_str());
}

const char *unit_resident_at(u32 a)
{
    a &= 0x1FFFFFFF;
    const char *r = 0;
    for (const Unit &m : g_units)
        if (resident(m) && a >= (m.u->base & 0x1FFFFFFF) && a < (m.u->base & 0x1FFFFFFF) + m.size) r = m.u->name;
    return r;
}

void residency_report(FILE *f)
{
    fprintf(f, "sf3pc: units loaded (name: loads):");
    for (const Unit &m : g_units)
        if (m.loads) {
            fprintf(f, " %s: %llu%s", m.u->name, (unsigned long long)m.loads, m.resident ? " (resident)" : "");
            if (m.patched) fprintf(f, " [%llu DATA_AT bytes written]", (unsigned long long)m.patched);
            if (m.restored) fprintf(f, " [put back by a copy %llu times]", (unsigned long long)m.restored);
            fprintf(f, ";");
        }
    fprintf(f, "\n");
}

static void *lookup(u32 a, int depth)
{
    a &= 0x1FFFFFFF;
    auto h = g_hle.find(a);
    if (h != g_hle.end()) return (void *)h->second.f;
    auto c = g_at.find(a);
    if (c != g_at.end()) {
        for (auto &e : c->second)
            if (resident(g_units[e.first]) && gate_ok(e.gate)) return e.second;
        for (auto &e : c->second)                              // a unit's bytes put back by a copy (see the top)
            if (gate_ok(e.gate) && unit_put_back(e.first, a)) return e.second;
    }
    auto p = g_pcfn.find(a);
    if (p != g_pcfn.end()) return p->second;
    // a module's export entry: mov.l @(4,pc),r0 (D001); jmp @r0 (402B); nop; nop; .long target
    if (depth < 2 && mem_mapped(a) && rd16(a) == 0xD001 && rd16(a + 2) == 0x402B && rd16(a + 4) == 0x0009)
        return lookup(rd32(a + 8), depth + 1);
    return 0;
}

void *kept_thunk(u32 addr);                                // kept.cpp

extern "C" void *pc_fn(u32 a)
{
    // (the game's C never holds a host function's address: every function it calls by address is a Saturn address)
    if (!g_install_aliases.empty()) {                       // (P6: an install's, before the program's own)
        static std::unordered_map<u32, u32> al;
        if (al.empty()) for (auto &x : g_install_aliases) al[x.first] = x.second;
        auto i = al.find(a & 0x1FFFFFFF);
        if (i != al.end()) a = i->second;
    }
    if (pc_image_alias_n) {                                 // (P6: an image's aliases)
        u32 b = pair_find(pc_image_alias, pc_image_alias_n, a & 0x1FFFFFFF);
        if (b != (a & 0x1FFFFFFF)) a = b;
    }
    void *f = lookup(a, 0);
    // no C there: the original code at the address runs in the SH-2 interpreter (kept.cpp), as the Saturn would run it
    u32 m = a & 0x1FFFFFFF;
    if (!f && !(m & 1) && ((m >= 0x06004000 && m < 0x06100000) || (m >= 0x00200000 && m < 0x00300000)))
        f = kept_thunk(m);
    if (g_test_pcfn) f = g_test_pcfn(a, f);                // TEST HOOK
    if (!f) {
        const char *where = unit_resident_at(a);
        fatal("a call to 0x%08X, which has no host function (%s)", a, where ? where : "nothing resident there");
    }
    return f;
}

// (PC saves, snapshot.cpp) which units are resident and which lost it to another load (put back by a copy later); the
// rest of the registry is the program's own (the same build: snapshot.cpp checks it)
void disp_snap(SnapIO &io)
{
    u32 n = (u32)g_units.size(), m = n;
    io.v(m);
    if (io.loading && m != n) { io.bad = true; return; }
    for (Unit &u : g_units) { io.v(u.resident); io.v(u.displaced); }
}

// (PC saves, SL6) this run's code units: how many, and an FNV-1a 64 of their names in order. A PC save loads only where
// they are the same (disp_snap keeps each unit's state by its place in the list; another install, disc or set of mods
// has other units): snapshot.cpp's UNIT section
void disp_unit_id(uint32_t *count, uint64_t *hash)
{
    uint64_t x = 0xCBF29CE484222325ull;
    for (const Unit &u : g_units) {
        for (const char *c = u.u->name; *c; c++) x = (x ^ (uint8_t)*c) * 0x100000001B3ull;
        x = x * 0x100000001B3ull;                // (the names' ends)
    }
    *count = (uint32_t)g_units.size();
    *hash = x;
}

// (PC saves' list, snapshot.cpp snap_info_now) whether a unit whose name ends in SUFFIX (e.g. "_x007", any bank's) is
// resident, or was and lost it to another load
bool disp_unit_state(const char *suffix, bool *resident, bool *displaced)
{
    size_t n = strlen(suffix);
    bool found = false;
    *resident = *displaced = false;
    for (const Unit &u : g_units) {
        size_t m = strlen(u.u->name);
        if (m < n || strcmp(u.u->name + m - n, suffix)) continue;
        found = true;
        *resident |= u.resident;
        *displaced |= u.displaced;
    }
    return found;
}
