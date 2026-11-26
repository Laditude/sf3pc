// Calls by address (PC_NATIVE.md §2.2): the host function for a Saturn address, given what is loaded there now.
//
// Every unit of the game C linked in (units.h; the build's registry, units_reg.cpp) carries its table: every ORIG()
// function by address (@pc_disp_<unit>, the IR rewrite's). A unit other than 1ST counts only while its file is
// resident: the first bytes at its base equal the file's at the unit's place in it (the way the emulator tools find
// resident modules). Units whose file isn't on the opened disc (another scenario's scene files, the PD's modules, the
// new overlays) are linked but never resident yet: residency by file id comes with the CD-block model (P1). A module's
// export table entry (`mov.l @(4,pc),r0; jmp @r0; nop; nop; .long target`) is followed to its target. Platform
// functions (the BIOS, GFS, SGL's assembly, the compiler's helpers) are registered by address and come first; then the
// units in the registry's order (1ST first); then the PC functions (functions with no ORIG() address whose address the
// C takes: a PC address of their own, 0x10000000 up, always callable). An address nothing knows stops the run with the
// calls that led there.
//
// The units' C-defined data (tables, strings, the overlays' state) is put into the PC data region (0x18000000 up) at
// start: unit_data_reset(k) puts unit k's initial bytes back (for a reload, once residency follows file loads).
#include "sat.h"
#include "units.h"
#include <cstdio>
#include <cstdarg>
#include <cstdlib>
#include <cstring>
#include <unordered_map>
#include <vector>

struct Unit {
    const PcUnit *u;
    u8 head[32];
    bool always, have_head;
};
static std::vector<Unit> g_units;
static std::unordered_map<u32, std::vector<std::pair<int, void *>>> g_at;   // address -> (unit, function), registry order
static std::unordered_map<u32, void *> g_pcfn;

struct Hle { hostfn f; const char *name; };
static std::unordered_map<u32, Hle> g_hle;
static std::unordered_map<u32, const char *> g_names;
void trace_last(int n);                                    // sched.cpp

void fatal(const char *fmt, ...)
{
    va_list ap;
    va_start(ap, fmt);
    fprintf(stderr, "sf3pc: ");
    vfprintf(stderr, fmt, ap);
    fprintf(stderr, "\n");
    va_end(ap);
    trace_last(24);
    fflush(stdout);
    exit(2);
}

void disp_hle(u32 addr, hostfn f, const char *name) { g_hle[addr & 0x1FFFFFFF] = {f, name}; }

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

// a unit's DATA_AT() bytes over its file's, once the file is in memory (the Saturn build writes them into the file;
// the PC's loader calls this after the load, with residency by file id: P1)
void unit_patches_apply(int k)
{
    const PcUnit *u = g_units[k].u;
    for (int i = 0; i < *u->patch_n; i++)
        for (u32 j = 0; j < u->patch[i].n; j++) bus_wr8(u->patch[i].at + j, u->patch[i].bytes[j]);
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
    for (int k = 0; k < pc_units_n; k++) {
        Unit &m = g_units[k];
        m.u = &pc_units[k];
        m.always = m.u->file && !strcmp(m.u->file, "1ST.BIN");
        m.have_head = false;
        u32 lba, size;
        int id;
        if (m.u->file && !strcmp(m.u->disc, "S3") && disc_file(m.u->file, &lba, &size, &id) && m.u->offset + 32 <= size) {
            u8 sec[2048];
            disc_read(lba + m.u->offset / 2048, 1, sec);
            memcpy(m.head, sec + m.u->offset % 2048, 32);
            m.have_head = true;
        }
        for (int i = 0; i < *m.u->disp_n; i++) {
            g_at[m.u->disp[i].a].push_back({k, m.u->disp[i].f});
            g_names[m.u->disp[i].a] = "";                   // names come from the trace tools (the C's names)
        }
        for (int i = 0; i < *m.u->pcfn_n; i++) g_pcfn[m.u->pcfn[i].a] = m.u->pcfn[i].f;
        unit_data_reset(k);
    }
}

static bool resident(const Unit &m)
{
    if (m.always) return true;
    return m.have_head && memcmp(sat_ptr(m.u->base), m.head, 32) == 0;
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

extern "C" void *pc_fn(u32 a)
{
    // (the game's C never holds a host function's address: every function it calls by address is a Saturn address)
    void *f = lookup(a, 0);
    if (!f) {
        const char *where = "nothing resident";
        for (const Unit &m : g_units)
            if (resident(m) && a >= m.u->base && a < m.u->base + 0x40000) where = m.u->name;
        fatal("a call to 0x%08X, which has no host function (%s)", a, where);
    }
    return f;
}
