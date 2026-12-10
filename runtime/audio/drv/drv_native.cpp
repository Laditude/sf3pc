// SF3PC: the native sound driver's platform side (drv_native.h): the 68000's address space for the rewritten C, its
// status register, calls by address, the chip, and the driver's entry points (reset, a main-loop pass, interrupts).
#include "drv_native.h"
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <cstdarg>
#include <vector>
#include <unordered_map>

using namespace drv;

// ---- what the rewritten C calls (build_drv.py renames ir_m3's platform names to these) ----
extern "C" {
uintptr_t drv_memmap[4096];              // per MB of driver address: host address - driver address; bit 0: the chip
u32 drv_cyc_pending;                     // the access count ir_m3's helpers keep (unused: the driver takes no time)
u32 drv_ssp = STACK_TOP;                 // the escaping stack slots' pointer
void *drv_fn(u32 a);
void drv_enter(u32 a);
void drv_tick(void);
u16 pc_drv_sr_get(void);
void pc_drv_sr_set(u16 v);
u8 drv_io_rd8(u32 a);
u16 drv_io_rd16(u32 a);
u32 drv_io_rd32(u32 a);
void drv_io_wr8(u32 a, u8 v);
void drv_io_wr16(u32 a, u16 v);
void drv_io_wr32(u32 a, u32 v);
void drv_memcpy(u32 d, u32 s, u32 n);
void drv_memmove(u32 d, u32 s, u32 n);
void drv_memset(u32 d, u8 v, u32 n);
}

namespace {
Chip *g_chip;
u16 g_sr = 0x2700;
Stats g_stats;
std::vector<void *> g_fns;                         // by (address - FN_BASE) / 4
std::unordered_map<u32, void *> g_pcfns;
u8 *g_data, *g_stack;
bool g_ready;

[[noreturn]] void die(const char *fmt, ...)
{
    va_list ap;
    va_start(ap, fmt);
    fprintf(stderr, "sf3pc: sound driver: ");
    vfprintf(stderr, fmt, ap);
    fprintf(stderr, "\n");
    va_end(ap);
    fflush(stderr);
    exit(3);
}

// start.S's drv_start: the reset again (the original's fault handlers and its failed 'SEGA' check come here). A fault
// can't happen natively (no bus or address errors); a run that gets here has gone wrong
[[noreturn]] void host_drv_start(void)
{
    die("the driver started again (a fault handler or the 'SEGA' check; host fault bits 0x420 = %02X)",
        ptr(0x420)[0]);
}

inline bool chip_addr(u32 a) { return (a & 0xFFFFFF) - CHIP < 0x1000; }

[[noreturn]] void bad_access(const char *what, u32 a)
{
    die("%s of 0x%08X (outside sound RAM, the chip and the driver's regions)", what, a);
}

typedef void (*vfn)(void);
vfn fn_at(const char *name)
{
    u32 a = addr(name);
    if (!a) die("no function %s in the build", name);
    return (vfn)drv_fn(a);
}
}  // namespace

extern "C" void *drv_fn(u32 a)
{
    if (a - FN_BASE < 4 * g_fns.size() && !(a & 3) && g_fns[(a - FN_BASE) / 4]) {
        g_stats.calls++;
        return g_fns[(a - FN_BASE) / 4];
    }
    auto it = g_pcfns.find(a);
    if (it != g_pcfns.end()) { g_stats.calls++; return it->second; }
    die("a call of 0x%08X, which is no driver function", a);
}

extern "C" void drv_enter(u32) {}
extern "C" void drv_tick(void) {}
extern "C" u16 pc_drv_sr_get(void) { return g_sr; }
extern "C" void pc_drv_sr_set(u16 v) { g_sr = v; }

extern "C" u8 drv_io_rd8(u32 a)
{
    if (!chip_addr(a)) bad_access("a read", a);
    g_stats.chip_reads++;
    return g_chip->rd8(a & 0xFFF);
}
extern "C" u16 drv_io_rd16(u32 a)
{
    if (!chip_addr(a)) bad_access("a read", a);
    g_stats.chip_reads++;
    return g_chip->rd16(a & 0xFFF);
}
extern "C" u32 drv_io_rd32(u32 a)
{
    if (!chip_addr(a)) bad_access("a read", a);
    g_stats.chip_reads++;
    return g_chip->rd32(a & 0xFFF);
}
extern "C" void drv_io_wr8(u32 a, u8 v)
{
    if (!chip_addr(a)) bad_access("a write", a);
    g_stats.chip_writes++;
    g_chip->wr8(a & 0xFFF, v);
}
extern "C" void drv_io_wr16(u32 a, u16 v)
{
    if (!chip_addr(a)) bad_access("a write", a);
    g_stats.chip_writes++;
    g_chip->wr16(a & 0xFFF, v);
}
extern "C" void drv_io_wr32(u32 a, u32 v)
{
    if (!chip_addr(a)) bad_access("a write", a);
    g_stats.chip_writes++;
    g_chip->wr32(a & 0xFFF, v);
}

// the memory intrinsics (structure copies) on driver addresses, a byte at a time through the map
static u8 ld8(u32 a) { return (drv_memmap[a >> 20] & 1) ? drv_io_rd8(a) : *(u8 *)(drv_memmap[a >> 20] + a); }
static void st8(u32 a, u8 v)
{
    if (drv_memmap[a >> 20] & 1) drv_io_wr8(a, v);
    else *(u8 *)(drv_memmap[a >> 20] + a) = v;
}
extern "C" void drv_memcpy(u32 d, u32 s, u32 n) { for (u32 i = 0; i < n; i++) st8(d + i, ld8(s + i)); }
extern "C" void drv_memmove(u32 d, u32 s, u32 n)
{
    if (d <= s) drv_memcpy(d, s, n);
    else for (u32 i = n; i-- > 0;) st8(d + i, ld8(s + i));
}
extern "C" void drv_memset(u32 d, u8 v, u32 n) { for (u32 i = 0; i < n; i++) st8(d + i, v); }

namespace drv {

u8 *ptr(u32 a)
{
    if (drv_memmap[a >> 20] & 1) die("0x%08X is no memory of the driver's", a);
    return (u8 *)(drv_memmap[a >> 20] + a);
}

u32 addr(const char *name)
{
    for (int i = 0; i < drv_names_n; i++)
        if (!strcmp(drv_names[i].name, name)) return drv_names[i].a;
    return 0;
}

const Stats &stats() { return g_stats; }
int sr_mask() { return (g_sr >> 8) & 7; }

void state_get(State &s)
{
    s.ram = (u8 *)drv_memmap[0];
    s.data = (u8 *)(drv_memmap[DATA_BASE >> 20] + DATA_BASE);
    s.stack = (u8 *)(drv_memmap[STACK_BASE >> 20] + STACK_BASE);
    s.chip = g_chip;
    s.sr = g_sr;
    s.ssp = drv_ssp;
    s.stats = g_stats;
}

void state_set(const State &s)
{
    drv_memmap[0] = (uintptr_t)s.ram;
    drv_memmap[DATA_BASE >> 20] = (uintptr_t)s.data - DATA_BASE;
    drv_memmap[STACK_BASE >> 20] = (uintptr_t)s.stack - STACK_BASE;
    g_chip = s.chip;
    g_sr = s.sr;
    drv_ssp = s.ssp;
    g_stats = s.stats;
}

void init(u8 *sound_ram, Chip *chip)
{
    g_chip = chip;
    if (!g_data) {
        g_data = (u8 *)calloc(1, 0x100000);
        g_stack = (u8 *)calloc(1, STACK_TOP - STACK_BASE);
        if (!g_data || !g_stack) die("no memory");
    }
    for (int i = 0; i < 4096; i++) drv_memmap[i] = 1;
    drv_memmap[0] = (uintptr_t)sound_ram;                                   // sound RAM (the chip mirrors it past 512 KB)
    drv_memmap[DATA_BASE >> 20] = (uintptr_t)g_data - DATA_BASE;
    drv_memmap[STACK_BASE >> 20] = (uintptr_t)g_stack - STACK_BASE;
    // calls by address: every file's functions, start.S's drv_start
    g_fns.assign(1, (void *)host_drv_start);
    g_pcfns.clear();
    for (int f = 0; f < drv_files_n; f++) {
        const DrvFile &df = drv_files[f];
        for (int i = 0; i < *df.disp_n; i++) {
            u32 k = (df.disp[i].a - FN_BASE) / 4;
            if (df.disp[i].a < FN_BASE || k > 0x10000) die("%s: function address 0x%08X", df.name, df.disp[i].a);
            if (k >= g_fns.size()) g_fns.resize(k + 1);
            g_fns[k] = df.disp[i].f;
        }
        for (int i = 0; i < *df.pcfn_n; i++) g_pcfns[df.pcfn[i].a] = df.pcfn[i].f;
    }
    g_ready = true;
}

bool image_ok(char *why, size_t n)
{
    u8 *r = ptr(0);
    u32 rv = (u32)r[4] << 24 | r[5] << 16 | r[6] << 8 | r[7];
    if (rv != 0x1000) { snprintf(why, n, "the reset vector is 0x%X, not the driver's 0x1000", rv); return false; }
    if (drv_profile.image) {                             // an image's build of the C: its own bytes, by CRC-32
        u32 crc = ~0u;
        for (u32 i = drv_profile.lo; i < drv_profile.hi; i++) {
            crc ^= r[i];
            for (int k = 0; k < 8; k++) crc = (crc >> 1) ^ (0xEDB88320u & (0u - (crc & 1)));
        }
        crc = ~crc;
        if (crc != drv_profile.crc) {
            snprintf(why, n, "sound RAM 0x%X-0x%X has CRC %08X, not the %08X of the image's driver this program was built for",
                     drv_profile.lo, drv_profile.hi - 1, crc, drv_profile.crc);
            return false;
        }
        if (memcmp(r + drv_profile.tag, "SEGA", 4)) { snprintf(why, n, "no 'SEGA' tag at 0x%X", drv_profile.tag); return false; }
        return true;
    }
    if (memcmp(r + 0x1020, "Ver-2.2.0", 9)) {
        char seen[10];                                   // (printable only: another program's bytes, P6's images)
        for (int i = 0; i < 9; i++) seen[i] = r[0x1020 + i] >= 32 && r[0x1020 + i] < 127 ? (char)r[0x1020 + i] : '.';
        seen[9] = 0;
        snprintf(why, n, "sound RAM 0x1020 holds '%s', not the driver 'Ver-2.2.0' the C is", seen);
        return false;
    }
    if (memcmp(r + 0x6252, "SEGA", 4)) { snprintf(why, n, "no 'SEGA' tag at 0x6252"); return false; }
    return true;
}

static void data_fresh()
{
    for (int f = 0; f < drv_files_n; f++) {
        const DrvFile &df = drv_files[f];
        if (*df.data_n) memcpy(ptr(*df.data_at), df.data, *df.data_n);
    }
    drv_ssp = STACK_TOP;
}

void reset()
{
    if (!g_ready) die("reset before init");
    data_fresh();
    g_sr = 0x2700;
    fn_at("chip_init")();
    fn_at("work_area_init")();
    u8 *tag = ptr(addr("drv_sega_tag"));
    if (memcmp(tag, "SEGA", 4)) host_drv_start();
    drv_io_wr8(CHIP + 0x400, 2);
    fn_at("driver_self_patch")();
    fn_at("host_marker_check")();
    g_sr = 0x2000;
}

void resume()
{
    if (!g_ready) die("resume before init");
    data_fresh();
    u32 log = addr("drv_midi_log");
    if (!log) die("no drv_midi_log in the build");
    *ptr(log) = memcmp(ptr(0x29DC), "\x4E\x71\x4E\x71", 4) ? 1 : 0;
    g_sr = 0x2000;
}

void pass()
{
    static vfn f = fn_at("main_loop_pass");
    g_stats.passes++;
    f();
}

void interrupt(int level)
{
    if (level <= sr_mask() && level != 7) return;
    u32 vec = addr("drv_vectors");
    u8 *v = ptr(vec + 4 * (24 + level));
    u32 h = (u32)v[0] << 24 | v[1] << 16 | v[2] << 8 | v[3];
    u16 sr = g_sr;
    g_sr = (u16)((g_sr & 0xF8FF) | (level << 8) | 0x2000);
    g_stats.interrupts++;
    ((vfn)drv_fn(h))();
    g_sr = sr;
}

}  // namespace drv
