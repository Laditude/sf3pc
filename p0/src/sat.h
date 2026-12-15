// SF3 native PC build (docs/PC_NATIVE.md, phase P0): what the platform layer's parts share.
//
// The Saturn's memory holds the Saturn's byte order (big-endian), so the game's C (compiled through p0/tools/ir_be.py
// or m3/tools/ir_m3.py) and the disc's data use it unchanged. The platform reads and writes it through the accessors
// below and never uses a Saturn address as a host pointer, so the same files serve both memory models:
// - M2 (p0/src/memmap.cpp, 32-bit): the Saturn's ranges mapped at their own addresses, pc_memmap's offsets 0 (or
//   RAM-L's redirect);
// - M3 (m3/src/memmap.cpp, 64-bit): the ranges are host buffers anywhere, pc_memmap's 64-bit words take a Saturn
//   address to its byte.
// Saturn addresses are always u32 here (game pointers passed to the platform's functions too).
#pragma once
#include <cstdint>
#include <cstddef>
#include <string>
#include <vector>

typedef uint8_t u8;
typedef uint16_t u16;
typedef uint32_t u32;
typedef uint64_t u64;
typedef int8_t s8;
typedef int16_t s16;
typedef int32_t s32;
typedef int64_t s64;

// ---- memory (memmap.cpp) ----
// per MB of address: the offset from a Saturn address to where its byte is in this process (M2: 0 for every range
// mapped at its own address; M3: the host buffer's address minus the MB's), with bit 0 set for the Saturn's registers
// (those accesses go to io.cpp). A host word: 32 bits in M2, 64 in M3.
extern "C" uintptr_t pc_memmap[4096];
bool mem_init(char *why, size_t n);            // reserves and maps the Saturn's ranges; false (why) if one is taken
void mem_report(void);                         // the process's layout around the Saturn's ranges (stdout)
extern bool g_ramcart;                        // the 4 MB RAM cartridge is present (M3: default; --ram-cart 0 removes it; M2: never)
bool mem_mapped(u32 a);                        // a is in one of the Saturn's mapped ranges
bool mem_add(u32 at, u32 size, const char *name);   // a PC range more (the units' data region): memory, zeroed
// (PC saves, snapshot.cpp; 64-bit only, M2 answers none) the ranges at fixed addresses, the game thread's stack there
bool mem_fixed(void);
uintptr_t mem_fixed_base(void);
void *mem_game_stack(size_t *size);
bool mem_range(int i, u32 *at, u8 **host, u32 *size, bool *io);
static const u32 PC_DATA_REGION = 0x18000000;  // the units' C-defined data (m3/build.py places it; outside the SH-2's space)

// --pc-vacated-watch (test only; vacated.cpp): work RAM-H's two MBs (0x060, the mirror 0x260) carry the register mark while it
// is on, so the game's C and the SH-2 interpreters reach the watch; for the platform they stay memory (is_io false there)
extern bool g_vw_on;
static inline bool vw_mb(u32 a) { u32 m = a >> 20; return m == 0x060 || m == 0x260; }
static inline bool is_io(u32 a) { return (pc_memmap[a >> 20] & 1) && !(g_vw_on && vw_mb(a)); }
// (CR1 items 6a and 6b, the outside review 14 Dec 2026) in test programs only (m3/build.py --mem-checks: SF3PC_MEM_CHECKS; never in
// the game program): a platform access to an unmapped MB (it holds 1, the register path: sat_ptr would give the Saturn address
// itself as a host address and read the process's own memory) or a 2- or 4-byte access across a 1 MB edge into an MB that maps
// elsewhere (another range, or none) is named and stops the program (m3/src/memmap.cpp mem_check_fail). Register MBs that are
// memory (their mark bit set over a host buffer, io.cpp's backing store) pass
#ifdef SF3PC_MEM_CHECKS
[[noreturn]] void mem_check_fail(u32 a, unsigned n, const char *why);
static inline void mem_check(u32 a, unsigned n)
{
    if (pc_memmap[a >> 20] == 1) mem_check_fail(a, n, "an unmapped MB");
    if ((a & 0xFFFFFu) + n > 0x100000u && pc_memmap[((a >> 20) + 1) & 0xFFF] != pc_memmap[a >> 20]) mem_check_fail(a, n, "across a 1 MB edge into another range");
}
#else
static inline void mem_check(u32, unsigned) {}
#endif
static inline u8 *sat_ptr_n(u32 a, unsigned n) { mem_check(a, n); return (u8 *)((pc_memmap[a >> 20] & ~(uintptr_t)1) + a); }
static inline u8 *sat_ptr(u32 a) { return sat_ptr_n(a, 1); }
static inline u8 rd8(u32 a) { return *sat_ptr(a); }
static inline u16 rd16(u32 a) { u8 *p = sat_ptr_n(a, 2); return (u16)(p[0] << 8 | p[1]); }
static inline u32 rd32(u32 a) { u8 *p = sat_ptr_n(a, 4); return (u32)p[0] << 24 | (u32)p[1] << 16 | (u32)p[2] << 8 | p[3]; }
static inline void wr8(u32 a, u8 v) { *sat_ptr(a) = v; }
static inline void wr16(u32 a, u16 v) { u8 *p = sat_ptr_n(a, 2); p[0] = (u8)(v >> 8); p[1] = (u8)v; }
static inline void wr32(u32 a, u32 v) { u8 *p = sat_ptr_n(a, 4); p[0] = (u8)(v >> 24); p[1] = (u8)(v >> 16); p[2] = (u8)(v >> 8); p[3] = (u8)v; }

// the game's view of any address (memory or register), as the rewritten C sees it
u8 bus_rd8(u32 a);
u16 bus_rd16(u32 a);
u32 bus_rd32(u32 a);
void bus_wr8(u32 a, u8 v);
void bus_wr16(u32 a, u16 v);
void bus_wr32(u32 a, u32 v);

// ---- the game's side (what the rewritten C calls) ----
extern "C" {
void *pc_fn(u32 addr);                         // dispatch.cpp: the host function for a Saturn address
void pc_enter(u32 addr);                       // sched.cpp: every ORIG() function's first act
u32 pc_sr_get(void);                           // sched.cpp: the status register (interrupt mask bits 4-7)
void pc_sr_set(u32 sr);
u32 pc_gbr_get(void);                          // GBR: a Saturn address (the game's C sees a pointer)
void pc_gbr_set(u32 gbr);
u8 pc_io_rd8(u32 a);                           // io.cpp: the registers (values in the CPU's order)
u16 pc_io_rd16(u32 a);
u32 pc_io_rd32(u32 a);
void pc_io_wr8(u32 a, u8 v);
void pc_io_wr16(u32 a, u16 v);
void pc_io_wr32(u32 a, u32 v);
void pc_memcpy(u32 dst, u32 src, u32 n);      // game_abi.cpp: llvm.memcpy / memmove / memset of the game's C (structure
void pc_memmove(u32 dst, u32 src, u32 n);     // copies), on Saturn addresses
void pc_memset(u32 dst, u8 v, u32 n);
}

// ---- dispatch (dispatch.cpp) ----
typedef void (*hostfn)(void);
void disp_init(void);
void disp_hle(u32 addr, hostfn f, const char *name);     // a platform function for a Saturn address (BIOS, GFS ...)
u32 img_fn(u32 orig);                                     // a 1ST function by its ORIG() address, where this program's image has it (P6)
void unit_data_reset(int k);                              // unit k's C-defined data back to its initial bytes
void unit_patches_apply(int k);                           // unit k's DATA_AT() bytes over its loaded file's
const char *disp_name(u32 addr);                          // the C function's name at addr, or 0
[[noreturn]] void fatal(const char *fmt, ...);

// ---- the clock and interrupts (sched.cpp) ----
void sched_init(void);
void sched_cycles(u32 n);                                 // time passes (an I/O access, a call)
void sched_budget_set(u32 n);                             // the play-time CPU budget: the master's work counted at 1/n
u32 sched_budget(void);
u32 sched_line(void);                                     // the display line now (0-262)
bool sched_vblank(void);
u64 sched_now(void);
void irq_scu(int bit);                                    // an SCU interrupt's status bit set (io.cpp masks it)
void irq_check(void);                                     // delivers pending interrupts the masks allow
void trace_open(const char *path);
void stop_at(u32 addr, u32 nth, const char *dump_prefix);
void dump_ram(const char *prefix);
extern u32 g_frames;                                      // V-blank-ins so far
extern u32 g_sr;

// ---- registers (io.cpp) ----
void io_init(void);
u32 scu_ims(void);
u32 scu_ist(void);
void scu_ist_clear(u32 bits);
void scu_ims_set(u32 v);
void onchip_frc_tick(u32 cycles);
void vdp2_dump(const char *dir, u32 frame);              // vdp2view.cpp

// ---- the disc and the file layer (cdfile.cpp) ----
bool disc_open(const char *cue_or_bin, char *why, size_t n);
int disc_read(u32 lba, u32 count, u8 *out);               // 2048-byte sectors; sectors read
bool disc_file(const char *name, u32 *lba, u32 *size, int *id);
bool disc_file_by_id(int id, u32 *lba, u32 *size, char *name);
int disc_file_at(u32 lba, u32 *sector_in_file);           // the file holding a data sector (-1: none)
// (P6) an install's banks (layout 2): the unit each built file holds, by the install record's word (dispatch.cpp's rows),
// and its switches' preset (applied before the command line's)
struct InstallUnit { std::string unit; u32 lba, offset, size, crc; };
extern std::vector<InstallUnit> g_install_units;
struct InstallBlock { std::string name; u32 lba, offset, size; };   // an overlay's data block in an install's file
extern std::vector<InstallBlock> g_install_blocks;
extern std::vector<std::pair<u32, u32>> g_install_aliases;          // SF3X's addresses -> where the install has the code
extern std::string g_install_opts;
extern std::string g_folder_dir;                                    // the installed disc folder in use (cdfile.cpp)
void cd_init(void);                                       // cdblock.cpp: the CD block over the disc image

// ---- the BIOS and the hand-written parts (bios.cpp) ----
void bios_init(void);
