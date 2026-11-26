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
// its range.
#include "sat.h"
#include "units.h"
#include <cstdio>
#include <cstdarg>
#include <cstdlib>
#include <cstring>
#include <map>
#include <unordered_map>
#include <vector>

struct Unit {
    const PcUnit *u;
    bool always;                                 // 1ST: loaded by the platform before anything runs
    bool eligible;                               // its file is on this disc with the original bytes
    bool resident;
    int file_id;                                 // its file's id on this disc (-1: none)
    u32 size;                                    // its range from the base
    u64 loads;                                   // times it was loaded
    u64 patched;                                 // DATA_AT bytes written over its loads
};
static std::vector<Unit> g_units;
static std::unordered_map<u32, std::vector<std::pair<int, void *>>> g_at;   // address -> (unit, function), registry order
static std::unordered_map<u32, void *> g_pcfn;

struct Hle { hostfn f; const char *name; };
static std::unordered_map<u32, Hle> g_hle;
static std::unordered_map<u32, const char *> g_names;
void trace_last(int n);                                    // sched.cpp

// TEST HOOK (tests/pc_funcdiff): a fatal stop's message to the test first (it may end the test case instead of the run)
void (*g_test_fatal)(const char *msg);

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

const char *disp_name(u32 addr)
{
    auto i = g_names.find(addr & 0x1FFFFFFF);
    if (i != g_names.end()) return i->second;
    auto h = g_hle.find(addr & 0x1FFFFFFF);
    return h != g_hle.end() ? h->second.name : 0;
}

void unit_data_reset(int k)
{
    const PcUnit *u = g_units[k].u;
    if (*u->data_n) memcpy(sat_ptr(*u->data_at), u->data, *u->data_n);
}

// a unit's DATA_AT() bytes over its file's, all of them (residency_load writes those inside each load)
void unit_patches_apply(int k)
{
    const PcUnit *u = g_units[k].u;
    for (int i = 0; i < *u->patch_n; i++)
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
    for (int k = 0; k < pc_units_n; k++) {
        Unit &m = g_units[k];
        m.u = &pc_units[k];
        m.always = m.u->file && !strcmp(m.u->file, "1ST.BIN");
        m.eligible = m.resident = false;
        m.file_id = -1;
        m.size = m.u->size;
        m.loads = 0;
        m.patched = 0;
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
        if (m.always && !m.eligible)
            fatal("1ST.BIN on this disc is not the one the build's C stands for (the original S3 V1.001)");
        eligible += m.eligible;
        for (int i = 0; i < *m.u->disp_n; i++) {
            g_at[m.u->disp[i].a].push_back({k, m.u->disp[i].f});
            g_names[m.u->disp[i].a] = "";                   // names come from the trace tools (the C's names)
        }
        for (int i = 0; i < *m.u->pcfn_n; i++) g_pcfn[m.u->pcfn[i].a] = m.u->pcfn[i].f;
        unit_data_reset(k);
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
    to &= 0x1FFFFFFF;
    for (size_t k = 0; k < g_units.size(); k++) {
        Unit &m = g_units[k];
        u32 ub = m.u->base & 0x1FFFFFFF;
        if (!m.size || to >= ub + m.size || to + n <= ub) continue;
        bool same = m.eligible && id == m.file_id && (s64)pos + ((s64)ub - (s64)to) == (s64)m.u->offset;
        if (!same) {
            if (m.resident && getenv("SF3PC_DEBUG"))
                printf("sf3pc: %s no longer resident (file %d at 0x%08X, frame %u)\n", m.u->name, id, to, g_frames);
            m.resident = false;
            continue;
        }
        if (to <= ub && ub < to + n) {                         // the load starts the unit: a (re)load of its file
            unit_data_reset((int)k);
            m.loads++;
            if (getenv("SF3PC_DEBUG"))
                printf("sf3pc: %s resident (load %llu, frame %u)\n", m.u->name, (unsigned long long)m.loads, g_frames);
        }
        m.resident = true;
        const PcUnit *u = m.u;                                  // its DATA_AT() bytes inside this load
        for (int i = 0; i < *u->patch_n; i++)
            for (u32 j = 0; j < u->patch[i].n; j++) {
                u32 a = (u->patch[i].at + j) & 0x1FFFFFFF;
                if (a >= to && a < to + n) { bus_wr8(u->patch[i].at + j, u->patch[i].bytes[j]); m.patched++; }
            }
    }
}

// the resident unit's C function at addr (no platform function in between): for a platform wrapper that observes a
// C function's calls and then makes them (cdblock.cpp's watch on GFS's CPU copy)
void *disp_unit_fn(u32 a)
{
    auto c = g_at.find(a & 0x1FFFFFFF);
    if (c != g_at.end())
        for (auto &e : c->second)
            if (resident(g_units[e.first])) return e.second;
    return 0;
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
    if (c != g_at.end())
        for (auto &e : c->second)
            if (resident(g_units[e.first])) return e.second;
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
