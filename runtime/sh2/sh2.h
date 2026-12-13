// SH-2 interpreter for SF3PC (runtime/sh2): runs kept SH-2 code (SGL's slave dispatcher and its handlers from the
// player's own 1ST.BIN, small kept entries, SH-2 code mods) beside the game's native C.
//
// Semantics follow the SF3Sync project's tools/sh2emu.py, the model the decomp's capture, funcdiff and lockstep tests
// trust; tests/difftest.py checks this file against it. See README.md.
//
// Memory (route M3): a Saturn address is never a host pointer. Memory reads the platform's per-MB table (sat.h's
// pc_memmap: host = table[a >> 20] + a, bit 0 marking registers) exactly as the platform's own accessors do, and
// sends everything else (registers, on-chip units, unmapped space) to a Bus with the Saturn address.
#pragma once
#include <cstdint>
#include <cstddef>
#include <vector>

namespace sh2 {

typedef uint8_t u8;
typedef uint16_t u16;
typedef uint32_t u32;
typedef uint64_t u64;
typedef int8_t s8;
typedef int16_t s16;
typedef int32_t s32;
typedef int64_t s64;

// The SH-2's cache areas reach the same memory: 0x20000000-0xBFFFFFFF arrive as 0x00000000-0x1FFFFFFF (sh2emu.py's
// norm). Every address a Bus, the table or the code cache sees has been folded.
static inline u32 fold(u32 a) { return a - 0x20000000u < 0xA0000000u ? a & 0x1FFFFFFFu : a; }

// The cache's control areas: the associative purge (0x40000000-0x5FFFFFFF) and the address array (0x60000000-
// 0x7FFFFFFF). A write there changes only the SH-2's cache, so on the PC (no cache) it changes nothing; sh2emu.py
// folds it onto memory instead (Memory::set_sh2emu_cache_writes).
static inline bool cache_control(u32 a) { return a - 0x40000000u < 0x40000000u; }

// One CPU's view of everything that isn't table memory: the other chips' registers, unmapped space, and its own
// on-chip units (division unit, DMAC, FRT, ...) at 0xFFFFFE00-0xFFFFFFFF, which are per CPU. Values are in the CPU's
// order. Alignment is not enforced (sh2emu.py): a 32-bit load at a is the bytes at a..a+3. An access that would run
// past the end of a table MB comes here too. A Bus whose side effects write memory (a DMA) reports what it wrote
// through Memory::invalidate.
struct Bus {
    virtual ~Bus() {}
    virtual u32 ld8(u32 a) = 0;
    virtual u32 ld16(u32 a) = 0;
    virtual u32 ld32(u32 a) = 0;
    virtual void st8(u32 a, u32 v) = 0;     // v's low 8 bits
    virtual void st16(u32 a, u32 v) = 0;    // v's low 16 bits
    virtual void st32(u32 a, u32 v) = 0;
    // an instruction fetch outside table memory (once, when the instruction is decoded)
    virtual u32 fetch16(u32 a) { return ld16(a); }
};

class Cpu;
typedef void (*HookFn)(Cpu &cpu, void *ctx);              // HLE at an address: runs instead of the code there, then
                                                          // the CPU returns to PR (sh2emu.py's stubs)
typedef void (*TraceFn)(Cpu &cpu, u32 pc, void *ctx);     // before each instruction (run_traced only)

// A decoded instruction (internal; one per halfword of a cached page)
struct Op {
    u8 kind;        // what to do (0: not decoded yet)
    u8 n, m;        // register fields
    u8 pad;
    s32 imm;        // immediate, scaled displacement, branch offset or hook index
};

// What both CPUs share: the memory table and the decoded-instruction cache. A store by either CPU drops the decoded
// instructions it touches; a write by anything else (the game's C, a DMA, a file load) must be reported through
// invalidate() or invalidate_all().
class Memory {
public:
    enum { PAGE_BITS = 12, PAGE = 1 << PAGE_BITS };
    Memory();
    ~Memory();
    Memory(const Memory &) = delete;
    Memory &operator=(const Memory &) = delete;

    // The platform's table (sat.h's pc_memmap, 4096 host words, read live): per MB of Saturn address, the host
    // address of its bytes minus the MB's address, bit 0 set where the Bus must take the access. 0: everything goes
    // to the Bus.
    void set_memmap(const uintptr_t *table) { map_ = table; }

    // Writes to the purge area and the address array (cache_control): ignored (default: the PC has no cache, the
    // SH-2 writes no memory there), or, with true, folded onto memory as sh2emu.py does (the differential tests).
    void set_sh2emu_cache_writes(bool on) { sh2emu_cache_writes_ = on; }

    void invalidate(u32 a, u32 len);   // something other than the CPUs wrote [a, a+len) (any address form)
    void invalidate_all();              // e.g. after a module load the platform did not report byte by byte

    // HLE hooks at addr (any form), on the CPUs in cpu_mask (bit 0 master, bit 1 slave)
    void set_hook(u32 addr, HookFn fn, void *ctx, unsigned cpu_mask = 3);
    // An observer at addr: fn runs when the CPU is about to execute the instruction there (after the step budget's
    // check, so it runs once per execution), then the instruction runs as usual (its step counted). Not in delay slots
    // (as hooks). The platform's SGL tap watches the slave's command dispatcher this way (p0/src/sgltap.cpp).
    void set_watch(u32 addr, HookFn fn, void *ctx, unsigned cpu_mask = 3);
    void clear_hook(u32 addr);

    size_t pages_cached() const { return npages_; }

private:
    friend class Cpu;
    struct Page { Op ops[PAGE / 2]; };
    struct Hook { u32 addr; HookFn fn; void *ctx; unsigned mask; bool watch; };
    const uintptr_t *map_ = nullptr;
    bool sh2emu_cache_writes_ = false;
    Page **dir_[1u << 10];              // per 4 MB: 1024 pages, allocated on demand
    size_t npages_ = 0;
    std::vector<Hook> hooks_;

    Page *page(u32 fa) const {
        Page **d = dir_[fa >> 22];
        return d ? d[(fa >> PAGE_BITS) & 1023] : nullptr;
    }
    Page *page_make(u32 fa);
    void written(u32 fa, u32 n) {       // a CPU's store at folded fa (n bytes)
        Page **d = dir_[fa >> 22];
        if (!d) return;
        Page *p = d[(fa >> PAGE_BITS) & 1023];
        if (!p) return;
        u32 o = fa & (PAGE - 1);
        if (o + n > PAGE) { invalidate(fa, n); return; }
        p->ops[o >> 1].kind = 0;
        p->ops[(o + n - 1) >> 1].kind = 0;
        if (n == 4 && (o & 1)) p->ops[(o + 2) >> 1].kind = 0;
    }
    int hook_at(u32 fa) const;
    void hook_put(u32 addr, HookFn fn, void *ctx, unsigned cpu_mask, bool watch);
};

enum Stop {
    RUNNING = 0,
    RETURNED,       // PC reached stop_pc (call(): the return address)
    BUDGET,         // the step budget ran out (never between a delayed branch and its slot)
    SLEEP,          // SLEEP ran (PC past it, as sh2emu.py leaves it)
    ILLEGAL,        // an opcode sh2emu.py does not decode (PC at it)
    HALTED,         // halt() from a hook or a Bus callback
};

class Cpu {
public:
    static const u32 MAGIC_RET = 0x0FFFFFF0;    // sh2emu.py's return address for call()

    Cpu(Memory &mem, Bus &bus, int id = 0);     // id 0 master, 1 slave (hooks' cpu_mask)

    // registers (sh2emu.py's defaults: SR 0xF0, VBR 0x06000000, the rest 0)
    u32 r[16];
    u32 pc, pr, gbr, vbr, mach, macl;
    u32 sr() const { return sr_ | t_; }
    void set_sr(u32 v) { sr_ = v & ~1u; t_ = v & 1; }
    u32 T() const { return t_; }
    void reset();

    // The scheduler's clock, counted as sh2emu.py counts steps: one per instruction executed, a delay slot included;
    // an HLE hook counts none.
    u64 steps = 0;
    u32 stop_pc = MAGIC_RET;                // run() stops when PC reaches this (outside a delay slot)

    // Runs until PC == stop_pc, max_steps more instructions, SLEEP, an illegal opcode or halt(). A delayed branch and
    // its slot are never split (the budget may be passed by one).
    Stop run(u64 max_steps = ~0ull);
    Stop run_traced(u64 max_steps, TraceFn fn, void *ctx);
    // sh2emu.py's call(): arguments in R4-R7, optional SP and stack arguments, PR = MAGIC_RET. On return R0-R14, PR
    // and SR are restored and R15 keeps the callee's value plus the stack arguments; on any other stop nothing is
    // restored. Returns R0.
    u32 call(u32 addr, const u32 *args, int nargs, const u32 *sp = nullptr, const u32 *stack_args = nullptr,
             int nstack = 0, u64 max_steps = ~0ull);
    Stop last_stop() const { return stop_; }
    void halt() { halt_ = true; end_ = 0; }     // stops at the next instruction boundary

    // An interrupt at an instruction boundary (between run() calls or from a hook): accepted when level > SR.I or
    // level 16 (NMI): SR and PC pushed, SR.I = level (15 for NMI), PC = the vector's entry at VBR. Not in sh2emu.py
    // (it has none); from the SH-2 manual's exception sequence.
    bool interrupt(int level, u32 vector);

    // the CPU's own accesses, for hooks: folding, table memory, Bus, cache invalidation as for instructions
    u32 ld8(u32 a);
    u32 ld16(u32 a);
    u32 ld32(u32 a);
    void st8(u32 a, u32 v);
    void st16(u32 a, u32 v);
    void st32(u32 a, u32 v);

    Memory &mem() { return *mem_; }
    Bus &bus() { return *bus_; }
    int id() const { return id_; }

    // (PC saves, p0/src/snapshot.cpp SnapIO) the registers and the run's state written or read back; a load forgets the
    // page the PC was found in (found again at the next step)
    template <class IO> void snap(IO &io)
    {
        io.arr(r);
        io.v(pc); io.v(pr); io.v(gbr); io.v(vbr); io.v(mach); io.v(macl);
        io.v(steps); io.v(stop_pc);
        io.v(sr_); io.v(t_); io.v(stop_); io.v(halt_); io.v(chain_); io.v(end_);
        if (io.loading) { cur_base_ = 1; cur_ops_ = nullptr; }
    }

    // the decoder's table (tests): the kind of an opcode (0: illegal) and its name (sh2emu.py's handler name)
    static int kind_of(u16 op);
    static const char *kind_name(int kind);

private:
    Memory *mem_;
    Bus *bus_;
    int id_;
    u32 sr_ = 0xF0, t_ = 0;
    Stop stop_ = RUNNING;
    bool halt_ = false;
    bool chain_ = false;                     // a delayed branch ran inside a delay slot
    u64 end_ = 0;                            // the step count the budget (or halt) ends at
    u32 cur_base_ = 1;                       // the raw page PC was last found in (odd: none)
    Op *cur_ops_ = nullptr;
    TraceFn trace_ = nullptr;
    void *trace_ctx_ = nullptr;

    inline u8 *host(u32 fa, u32 n) const;
    inline u32 rd8(u32 a);
    inline u32 rd16(u32 a);
    inline u32 rd32(u32 a);
    inline void wr8(u32 a, u32 v);
    inline void wr16(u32 a, u32 v);
    inline void wr32(u32 a, u32 v);

    template <bool TRACE> Stop loop(u64 max_steps);
    template <bool DLY, bool TRACE> void exec(u32 addr, Op op);
    template <bool TRACE> void delay(u32 target);
    inline Op *lookup(u32 pc);
    u32 fetch_raw(u32 fa);
    Op decode_uncached(u32 pc);
    void decode_into(Op *o, u32 fa);
};

} // namespace sh2
