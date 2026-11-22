// Calls by address (PC_NATIVE.md §2.2): the host function for a Saturn address, given what is loaded there now.
//
// Each module's rewritten IR carries its table (@pc_disp_<module>: every ORIG() function by address, pc/tools/ir_be.py).
// A module other than 1ST counts only while its file is resident: the first bytes at its base equal the file's
// (the way the emulator tools find resident modules). A module's export table entry (`mov.l @(4,pc),r0; jmp @r0;
// nop; nop; .long target`) is followed to its target. Platform functions (the BIOS, GFS, SGL's assembly, the
// compiler's helpers) are registered by address and come first. An address nothing knows stops the run with the
// calls that led there.
#include "sat.h"
#include <cstdio>
#include <cstdarg>
#include <cstdlib>
#include <cstring>
#include <unordered_map>
#include <vector>
#include <algorithm>

struct Ent { u32 a; void *f; };
extern "C" const Ent pc_disp_1st[], pc_disp_x001[], pc_disp_x002[];
extern "C" const int pc_disp_1st_n, pc_disp_x001_n, pc_disp_x002_n;

struct Module {
    const char *name, *file;
    u32 base;
    const Ent *t;
    const int *n;
    u8 head[32];
    bool always, have_head;
};
static Module MODS[] = {
    {"1ST", "1ST.BIN", 0x06004000, pc_disp_1st, &pc_disp_1st_n, {}, true, false},
    {"X001", "X001.BIN", 0x060F6000, pc_disp_x001, &pc_disp_x001_n, {}, false, false},
    {"X002", "X002.BIN", 0x0602A000, pc_disp_x002, &pc_disp_x002_n, {}, false, false},
};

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

void disp_init(void)
{
    for (Module &m : MODS) {
        u32 lba, size;
        int id;
        if (disc_file(m.file, &lba, &size, &id)) {
            std::vector<u8> buf((size + 2047) & ~2047u);
            disc_read(lba, (u32)buf.size() / 2048, buf.data());
            memcpy(m.head, buf.data(), 32);
            m.have_head = true;
        }
        for (int i = 0; i < *m.n; i++) g_names[m.t[i].a] = "";   // names come from the trace tools (the C's names)
    }
}

static bool resident(const Module &m)
{
    if (m.always) return true;
    return m.have_head && memcmp(sat_ptr(m.base), m.head, 32) == 0;
}

static void *lookup(u32 a, int depth)
{
    a &= 0x1FFFFFFF;
    auto h = g_hle.find(a);
    if (h != g_hle.end()) return (void *)h->second.f;
    for (const Module &m : MODS) {
        if (!resident(m)) continue;
        const Ent *t = m.t;
        int n = *m.n;
        const Ent *e = std::lower_bound(t, t + n, a, [](const Ent &x, u32 v) { return x.a < v; });
        if (e != t + n && e->a == a) return e->f;
    }
    // a module's export entry: mov.l @(4,pc),r0 (D001); jmp @r0 (402B); nop; nop; .long target
    if (depth < 2 && mem_mapped(a) && rd16(a) == 0xD001 && rd16(a + 2) == 0x402B && rd16(a + 4) == 0x0009)
        return lookup(rd32(a + 8), depth + 1);
    return 0;
}

extern "C" void *pc_fn(void *addr)
{
    u32 a = (u32)(uintptr_t)addr;
    if (a >= 0x10000000 && a < 0x11000000) return addr;   // a host function already (the program's own image)
    void *f = lookup(a, 0);
    if (!f) {
        const char *where = "nothing resident";
        for (const Module &m : MODS)
            if (resident(m) && a >= m.base && a < m.base + 0x40000) where = m.name;
        fatal("a call to 0x%08X, which has no host function (%s)", a, where);
    }
    return f;
}
