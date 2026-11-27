// SH-2 interpreter (see sh2.h, README.md). Each case below names the sh2emu.py handler it follows.
#include "sh2.h"
#include <cstring>
#include <cstdlib>

namespace sh2 {

// ---------------------------------------------------------------------------------------------------------------
// decoder: the opcode patterns in sh2emu.py's registration order (a later pattern overrides an earlier one)

enum Kind : u8 {
    K_DECODE = 0, K_HOOK, K_ILLEGAL,
    clrt, sett, nop, clrmac, rts, rte, sleep_, div0u, stc_sr, stc_gbr, stc_vbr, sts_mach, sts_macl, sts_pr, movt,
    bsrf, braf, movb_s0, movw_s0, movl_s0, mull, movb_l0, movw_l0, movl_l0, macl_, movl_sd, movb_s, movw_s, movl_s,
    movb_m, movw_m, movl_m, div0s, tst, and_, xor_, or_, cmpstr, xtrct, mulu, muls, cmpeq, cmphs, cmpge, div1, dmulu,
    cmphi, cmpgt, sub, subc, subv, add, dmuls, addc, addv, shll, shal, shlr, shar, dt, cmppz, cmppl, rotl, rotr, rotcl,
    rotcr, shll2, shlr2, shll8, shlr8, shll16, shlr16, stsl_mach, stsl_macl, stsl_pr, stcl_sr, stcl_gbr, stcl_vbr,
    ldsl_mach, ldsl_macl, ldsl_pr, ldcl_sr, ldcl_gbr, ldcl_vbr, lds_mach, lds_macl, lds_pr, ldc_sr, ldc_gbr, ldc_vbr,
    jsr, jmp, tasb, macw, movl_ld, movb_l, movw_l, movl_l, mov, movb_p, movw_p, movl_p, not_, swapb, swapw, negc, neg,
    extub, extuw, extsb, extsw, addi, movb_s4, movw_s4, movb_l4, movw_l4, cmpeqi, bt, bf, bts, bfs, movw_pc, bra, bsr,
    movb_sg, movw_sg, movl_sg, trapa, movb_lg, movw_lg, movl_lg, mova, tsti, andi, xori, ori, tstb, andb, xorb, orb,
    movl_pc, movi, K_COUNT
};

struct Pattern { u16 mask, val; u8 kind; const char *name; };
#define P(mask, val, k) {mask, val, k, #k}
static const Pattern patterns[] = {
    P(0xFFFF, 0x0008, clrt), P(0xFFFF, 0x0018, sett), P(0xFFFF, 0x0009, nop), P(0xFFFF, 0x0028, clrmac),
    P(0xFFFF, 0x000B, rts), P(0xFFFF, 0x002B, rte), P(0xFFFF, 0x001B, sleep_), P(0xFFFF, 0x0019, div0u),
    P(0xF0FF, 0x0002, stc_sr), P(0xF0FF, 0x0012, stc_gbr), P(0xF0FF, 0x0022, stc_vbr), P(0xF0FF, 0x000A, sts_mach),
    P(0xF0FF, 0x001A, sts_macl), P(0xF0FF, 0x002A, sts_pr), P(0xF0FF, 0x0029, movt), P(0xF0FF, 0x0003, bsrf),
    P(0xF0FF, 0x0023, braf), P(0xF00F, 0x0004, movb_s0), P(0xF00F, 0x0005, movw_s0), P(0xF00F, 0x0006, movl_s0),
    P(0xF00F, 0x0007, mull), P(0xF00F, 0x000C, movb_l0), P(0xF00F, 0x000D, movw_l0), P(0xF00F, 0x000E, movl_l0),
    P(0xF00F, 0x000F, macl_),
    P(0xF000, 0x1000, movl_sd),
    P(0xF00F, 0x2000, movb_s), P(0xF00F, 0x2001, movw_s), P(0xF00F, 0x2002, movl_s), P(0xF00F, 0x2004, movb_m),
    P(0xF00F, 0x2005, movw_m), P(0xF00F, 0x2006, movl_m), P(0xF00F, 0x2007, div0s), P(0xF00F, 0x2008, tst),
    P(0xF00F, 0x2009, and_), P(0xF00F, 0x200A, xor_), P(0xF00F, 0x200B, or_), P(0xF00F, 0x200C, cmpstr),
    P(0xF00F, 0x200D, xtrct), P(0xF00F, 0x200E, mulu), P(0xF00F, 0x200F, muls),
    P(0xF00F, 0x3000, cmpeq), P(0xF00F, 0x3002, cmphs), P(0xF00F, 0x3003, cmpge), P(0xF00F, 0x3004, div1),
    P(0xF00F, 0x3005, dmulu), P(0xF00F, 0x3006, cmphi), P(0xF00F, 0x3007, cmpgt), P(0xF00F, 0x3008, sub),
    P(0xF00F, 0x300A, subc), P(0xF00F, 0x300B, subv), P(0xF00F, 0x300C, add), P(0xF00F, 0x300D, dmuls),
    P(0xF00F, 0x300E, addc), P(0xF00F, 0x300F, addv),
    P(0xF0FF, 0x4000, shll), P(0xF0FF, 0x4020, shal), P(0xF0FF, 0x4001, shlr), P(0xF0FF, 0x4021, shar),
    P(0xF0FF, 0x4010, dt), P(0xF0FF, 0x4011, cmppz), P(0xF0FF, 0x4015, cmppl), P(0xF0FF, 0x4004, rotl),
    P(0xF0FF, 0x4005, rotr), P(0xF0FF, 0x4024, rotcl), P(0xF0FF, 0x4025, rotcr), P(0xF0FF, 0x4008, shll2),
    P(0xF0FF, 0x4009, shlr2), P(0xF0FF, 0x4018, shll8), P(0xF0FF, 0x4019, shlr8), P(0xF0FF, 0x4028, shll16),
    P(0xF0FF, 0x4029, shlr16), P(0xF0FF, 0x4002, stsl_mach), P(0xF0FF, 0x4012, stsl_macl), P(0xF0FF, 0x4022, stsl_pr),
    P(0xF0FF, 0x4003, stcl_sr), P(0xF0FF, 0x4013, stcl_gbr), P(0xF0FF, 0x4023, stcl_vbr), P(0xF0FF, 0x4006, ldsl_mach),
    P(0xF0FF, 0x4016, ldsl_macl), P(0xF0FF, 0x4026, ldsl_pr), P(0xF0FF, 0x4007, ldcl_sr), P(0xF0FF, 0x4017, ldcl_gbr),
    P(0xF0FF, 0x4027, ldcl_vbr), P(0xF0FF, 0x400A, lds_mach), P(0xF0FF, 0x401A, lds_macl), P(0xF0FF, 0x402A, lds_pr),
    P(0xF0FF, 0x400E, ldc_sr), P(0xF0FF, 0x401E, ldc_gbr), P(0xF0FF, 0x402E, ldc_vbr), P(0xF0FF, 0x400B, jsr),
    P(0xF0FF, 0x402B, jmp), P(0xF0FF, 0x401B, tasb), P(0xF00F, 0x400F, macw),
    P(0xF000, 0x5000, movl_ld),
    P(0xF00F, 0x6000, movb_l), P(0xF00F, 0x6001, movw_l), P(0xF00F, 0x6002, movl_l), P(0xF00F, 0x6003, mov),
    P(0xF00F, 0x6004, movb_p), P(0xF00F, 0x6005, movw_p), P(0xF00F, 0x6006, movl_p), P(0xF00F, 0x6007, not_),
    P(0xF00F, 0x6008, swapb), P(0xF00F, 0x6009, swapw), P(0xF00F, 0x600A, negc), P(0xF00F, 0x600B, neg),
    P(0xF00F, 0x600C, extub), P(0xF00F, 0x600D, extuw), P(0xF00F, 0x600E, extsb), P(0xF00F, 0x600F, extsw),
    P(0xF000, 0x7000, addi),
    P(0xFF00, 0x8000, movb_s4), P(0xFF00, 0x8100, movw_s4), P(0xFF00, 0x8400, movb_l4), P(0xFF00, 0x8500, movw_l4),
    P(0xFF00, 0x8800, cmpeqi), P(0xFF00, 0x8900, bt), P(0xFF00, 0x8B00, bf), P(0xFF00, 0x8D00, bts),
    P(0xFF00, 0x8F00, bfs),
    P(0xF000, 0x9000, movw_pc), P(0xF000, 0xA000, bra), P(0xF000, 0xB000, bsr),
    P(0xFF00, 0xC000, movb_sg), P(0xFF00, 0xC100, movw_sg), P(0xFF00, 0xC200, movl_sg), P(0xFF00, 0xC300, trapa),
    P(0xFF00, 0xC400, movb_lg), P(0xFF00, 0xC500, movw_lg), P(0xFF00, 0xC600, movl_lg), P(0xFF00, 0xC700, mova),
    P(0xFF00, 0xC800, tsti), P(0xFF00, 0xC900, andi), P(0xFF00, 0xCA00, xori), P(0xFF00, 0xCB00, ori),
    P(0xFF00, 0xCC00, tstb), P(0xFF00, 0xCD00, andb), P(0xFF00, 0xCE00, xorb), P(0xFF00, 0xCF00, orb),
    P(0xF000, 0xD000, movl_pc), P(0xF000, 0xE000, movi),
};
#undef P

static u8 g_kind[65536];
static const char *g_name[K_COUNT];

static bool build_table() {
    memset(g_kind, K_ILLEGAL, sizeof g_kind);
    for (const Pattern &p : patterns) {
        g_name[p.kind] = p.name;
        for (u32 op = 0; op < 65536; op++)
            if ((op & p.mask) == p.val) g_kind[op] = p.kind;
    }
    g_name[sleep_] = "sleep";
    return true;
}
static bool table_ready() { static const bool ready = build_table(); return ready; }   // on first use, whatever
                                                                                      // the static initialisation order

int Cpu::kind_of(u16 op) { table_ready(); return g_kind[op] == K_ILLEGAL ? 0 : g_kind[op]; }
const char *Cpu::kind_name(int k) { table_ready(); return k > K_ILLEGAL && k < K_COUNT && g_name[k] ? g_name[k] : ""; }

static inline s32 sx8(u32 v) { return (s8)(u8)v; }
static inline s32 sx16(u32 v) { return (s16)(u16)v; }
static inline s32 sx12(u32 v) { v &= 0xFFF; return v & 0x800 ? (s32)v - 0x1000 : (s32)v; }

static Op decode_op(u16 op) {
    Op o;
    o.kind = g_kind[op];
    o.n = (op >> 8) & 15;
    o.m = (op >> 4) & 15;
    o.pad = 0;
    o.imm = 0;
    switch (o.kind) {
    case movl_sd: case movl_ld: o.imm = (op & 15) * 4; break;
    case addi: case movi: case cmpeqi: o.imm = sx8(op); break;
    case movb_s4: case movb_l4: o.imm = op & 15; break;
    case movw_s4: case movw_l4: o.imm = (op & 15) * 2; break;
    case bt: case bf: case bts: case bfs: o.imm = sx8(op) * 2 + 4; break;     // target - instruction's address
    case bra: case bsr: o.imm = sx12(op) * 2 + 4; break;
    case movw_pc: o.imm = (op & 0xFF) * 2; break;
    case movl_pc: case mova: o.imm = (op & 0xFF) * 4; break;
    case movb_sg: case movb_lg: o.imm = op & 0xFF; break;
    case movw_sg: case movw_lg: o.imm = (op & 0xFF) * 2; break;
    case movl_sg: case movl_lg: case trapa: o.imm = (op & 0xFF) * 4; break;
    case tsti: case andi: case xori: case ori: case tstb: case andb: case xorb: case orb: o.imm = op & 0xFF; break;
    default: break;
    }
    return o;
}

// ---------------------------------------------------------------------------------------------------------------
// Memory

Memory::Memory() {
    table_ready();                                           // every Cpu has a Memory: the decoder is ready from here
    memset(dir_, 0, sizeof dir_);
}

Memory::~Memory() {
    for (Page **d : dir_) {
        if (!d) continue;
        for (int i = 0; i < 1024; i++) delete d[i];
        delete[] d;
    }
}

Memory::Page *Memory::page_make(u32 fa) {
    Page **&d = dir_[fa >> 22];
    if (!d) { d = new Page *[1024]; memset(d, 0, sizeof(Page *) * 1024); }
    Page *&p = d[(fa >> PAGE_BITS) & 1023];
    if (!p) { p = new Page; memset(p->ops, 0, sizeof p->ops); npages_++; }
    return p;
}

void Memory::invalidate(u32 a, u32 len) {
    if (!len) return;
    u32 x = a & ~1u;
    u32 count = ((((a + len - 1) & ~1u) - x) >> 1) + 1;     // halfwords touched
    while (count) {
        u32 fa = fold(x);
        u32 o = (fa & (PAGE - 1)) >> 1;
        u32 k = PAGE / 2 - o;                                  // to the page's end (pages never straddle a fold edge)
        if (k > count) k = count;
        if (Page *p = page(fa))
            for (u32 i = 0; i < k; i++) p->ops[o + i].kind = K_DECODE;
        x += k * 2;
        count -= k;
    }
}

void Memory::invalidate_all() {
    for (Page **d : dir_) {
        if (!d) continue;
        for (int i = 0; i < 1024; i++)
            if (d[i]) memset(d[i]->ops, 0, sizeof d[i]->ops);
    }
}

void Memory::hook_put(u32 addr, HookFn fn, void *ctx, unsigned cpu_mask, bool watch) {
    u32 fa = fold(addr);
    invalidate(fa, 2);
    for (Hook &h : hooks_)
        if (h.addr == fa) { h.fn = fn; h.ctx = ctx; h.mask = cpu_mask; h.watch = watch; return; }
    hooks_.push_back(Hook{fa, fn, ctx, cpu_mask, watch});
}

void Memory::set_hook(u32 addr, HookFn fn, void *ctx, unsigned cpu_mask) { hook_put(addr, fn, ctx, cpu_mask, false); }
void Memory::set_watch(u32 addr, HookFn fn, void *ctx, unsigned cpu_mask) { hook_put(addr, fn, ctx, cpu_mask, true); }

void Memory::clear_hook(u32 addr) {
    u32 fa = fold(addr);
    invalidate(fa, 2);
    for (Hook &h : hooks_)
        if (h.addr == fa) h.fn = nullptr;                    // kept, so decoded hook indices stay valid
}

int Memory::hook_at(u32 fa) const {
    for (size_t i = 0; i < hooks_.size(); i++)
        if (hooks_[i].addr == fa && hooks_[i].fn) return (int)i;
    return -1;
}

// ---------------------------------------------------------------------------------------------------------------
// Cpu: memory accesses. Table memory: host = table[fa >> 20] + fa (the platform's sat_ptr), when the access stays in
// its MB; the rest through the Bus.

static inline u32 be16(const u8 *p) { return (u32)p[0] << 8 | p[1]; }
static inline u32 be32(const u8 *p) { u32 v; memcpy(&v, p, 4); return __builtin_bswap32(v); }
static inline void put16(u8 *p, u32 v) { p[0] = (u8)(v >> 8); p[1] = (u8)v; }
static inline void put32(u8 *p, u32 v) { v = __builtin_bswap32(v); memcpy(p, &v, 4); }

inline u8 *Cpu::host(u32 fa, u32 n) const {
    const uintptr_t *m = mem_->map_;
    if (!m) return nullptr;
    uintptr_t e = m[fa >> 20];
    if ((e & 1) || (fa & 0xFFFFF) > 0x100000 - n) return nullptr;
    return (u8 *)(e + fa);
}

inline u32 Cpu::rd8(u32 a) {
    u32 fa = fold(a);
    if (u8 *p = host(fa, 1)) return *p;
    return bus_->ld8(fa) & 0xFF;
}
inline u32 Cpu::rd16(u32 a) {
    u32 fa = fold(a);
    if (u8 *p = host(fa, 2)) return be16(p);
    return bus_->ld16(fa) & 0xFFFF;
}
inline u32 Cpu::rd32(u32 a) {
    u32 fa = fold(a);
    if (u8 *p = host(fa, 4)) return be32(p);
    return bus_->ld32(fa);
}
inline void Cpu::wr8(u32 a, u32 v) {
    if (__builtin_expect(cache_control(a), 0) && !mem_->sh2emu_cache_writes_) return;   // no cache, no change
    u32 fa = fold(a);
    mem_->written(fa, 1);
    if (u8 *p = host(fa, 1)) { *p = (u8)v; return; }
    bus_->st8(fa, v & 0xFF);
}
inline void Cpu::wr16(u32 a, u32 v) {
    if (__builtin_expect(cache_control(a), 0) && !mem_->sh2emu_cache_writes_) return;   // no cache, no change
    u32 fa = fold(a);
    mem_->written(fa, 2);
    if (u8 *p = host(fa, 2)) { put16(p, v); return; }
    bus_->st16(fa, v & 0xFFFF);
}
inline void Cpu::wr32(u32 a, u32 v) {
    if (__builtin_expect(cache_control(a), 0) && !mem_->sh2emu_cache_writes_) return;   // no cache, no change
    u32 fa = fold(a);
    mem_->written(fa, 4);
    if (u8 *p = host(fa, 4)) { put32(p, v); return; }
    bus_->st32(fa, v);
}

u32 Cpu::ld8(u32 a) { return rd8(a); }
u32 Cpu::ld16(u32 a) { return rd16(a); }
u32 Cpu::ld32(u32 a) { return rd32(a); }
void Cpu::st8(u32 a, u32 v) { wr8(a, v); }
void Cpu::st16(u32 a, u32 v) { wr16(a, v); }
void Cpu::st32(u32 a, u32 v) { wr32(a, v); }

// ---------------------------------------------------------------------------------------------------------------
// Cpu: state, fetch and decode

Cpu::Cpu(Memory &mem, Bus &bus, int id) : mem_(&mem), bus_(&bus), id_(id) { reset(); }

void Cpu::reset() {
    memset(r, 0, sizeof r);
    pc = pr = gbr = mach = macl = 0;
    vbr = 0x06000000;
    sr_ = 0xF0; t_ = 0;
    steps = 0;
    stop_ = RUNNING; halt_ = false; chain_ = false; end_ = 0;
    cur_base_ = 1; cur_ops_ = nullptr;
}

u32 Cpu::fetch_raw(u32 fa) {
    if (u8 *p = host(fa, 2)) return be16(p);
    return bus_->fetch16(fa) & 0xFFFF;
}

void Cpu::decode_into(Op *o, u32 fa) {
    int h = mem_->hooks_.empty() ? -1 : mem_->hook_at(fa);
    if (h >= 0) { o->kind = K_HOOK; o->n = o->m = o->pad = 0; o->imm = h; return; }
    *o = decode_op((u16)fetch_raw(fa));
}

Op Cpu::decode_uncached(u32 pc_) { return decode_op((u16)fetch_raw(fold(pc_))); }

// the decoded instruction at an even pc, decoded on first use
inline Op *Cpu::lookup(u32 pc_) {
    u32 off = pc_ - cur_base_;
    Op *o;
    if (off < (u32)Memory::PAGE) {
        o = cur_ops_ + (off >> 1);
    } else {
        u32 fa = fold(pc_);
        Memory::Page *p = mem_->page(fa);
        if (!p) p = mem_->page_make(fa);
        cur_base_ = pc_ & ~(u32)(Memory::PAGE - 1);
        cur_ops_ = p->ops;
        o = cur_ops_ + ((fa & (Memory::PAGE - 1)) >> 1);
    }
    if (o->kind == K_DECODE) decode_into(o, fold(pc_));
    return o;
}

// ---------------------------------------------------------------------------------------------------------------
// Cpu: execution

#if defined(__GNUC__) || defined(__clang__)
#define SH2_INLINE __attribute__((always_inline)) inline
#else
#define SH2_INLINE inline
#endif
#define Rn r[o.n]
#define Rm r[o.m]
#define T_SET(c) (t_ = (c) ? 1u : 0u)

// A delayed branch: its slot runs (as sh2emu.py's _delay: PC-relative operands from the slot's address + 2, no HLE
// hook), then PC = target. A delayed branch in the slot runs its own slot next (sh2emu.py nests the calls; the outer
// target wins), so chains are followed here without recursion.
template <bool TRACE> void Cpu::delay(u32 target) {
    for (;;) {
        u32 slot = pc;
        Op o;
        if (slot & 1) o = decode_uncached(slot);
        else {
            o = *lookup(slot);
            if (o.kind == K_HOOK) o = decode_uncached(slot);
        }
        if (TRACE) trace_(*this, slot, trace_ctx_);
        steps++;
        pc = slot + 2;
        chain_ = false;
        exec<true, TRACE>(slot, o);
        if (stop_ != RUNNING) return;     // SLEEP or an illegal opcode in the slot: PC stays where it stopped
        if (!chain_) break;
    }
    chain_ = false;
    pc = target;
}

#define DELAY(target) do { u32 tgt_ = (target); if (DLY) chain_ = true; else delay<TRACE>(tgt_); } while (0)

template <bool DLY, bool TRACE> SH2_INLINE void Cpu::exec(u32 addr, Op o) {
    switch (o.kind) {
    // 0000
    case clrt: t_ = 0; break;
    case sett: t_ = 1; break;
    case nop: break;
    case clrmac: mach = 0; macl = 0; break;
    case rts: DELAY(pr); break;
    case rte: {
        u32 npc = rd32(r[15]); r[15] += 4;
        u32 nsr = rd32(r[15]); r[15] += 4;
        set_sr(nsr & 0x3F3);
        DELAY(npc);
        break;
    }
    case sleep_: stop_ = SLEEP; break;                     // PC already past it
    case div0u: sr_ &= ~0x300u; t_ = 0; break;
    case stc_sr: Rn = sr(); break;
    case stc_gbr: Rn = gbr; break;
    case stc_vbr: Rn = vbr; break;
    case sts_mach: Rn = mach; break;
    case sts_macl: Rn = macl; break;
    case sts_pr: Rn = pr; break;
    case movt: Rn = t_; break;
    case bsrf: pr = pc + 2; DELAY(pc + 2 + Rn); break;
    case braf: DELAY(pc + 2 + Rn); break;
    case movb_s0: wr8(r[0] + Rn, Rm); break;
    case movw_s0: wr16(r[0] + Rn, Rm); break;
    case movl_s0: wr32(r[0] + Rn, Rm); break;
    case mull: macl = Rn * Rm; break;
    case movb_l0: Rn = (u32)sx8(rd8(r[0] + Rm)); break;
    case movw_l0: Rn = (u32)sx16(rd16(r[0] + Rm)); break;
    case movl_l0: Rn = rd32(r[0] + Rm); break;
    case macl_: {
        s64 a = (s32)rd32(Rn); Rn += 4;
        s64 b = (s32)rd32(Rm); Rm += 4;
        u64 acc = (u64)mach << 32 | macl;
        s64 prod = a * b;
        u64 sum = acc + (u64)prod;
        if (sr_ & 2) {                                       // S: the sum kept within 48 signed bits
            const s64 hi = ((s64)1 << 47) - 1, lo = -((s64)1 << 47);
            bool ovf = ((s64)acc < 0) == (prod < 0) && ((s64)sum < 0) != (prod < 0);
            s64 v = ovf ? (prod < 0 ? lo : hi) : (s64)sum;
            if (v > hi) v = hi;
            if (v < lo) v = lo;
            sum = (u64)v;
        }
        mach = (u32)(sum >> 32); macl = (u32)sum;
        break;
    }
    // 0001
    case movl_sd: wr32(Rn + o.imm, Rm); break;
    // 0010
    case movb_s: wr8(Rn, Rm); break;
    case movw_s: wr16(Rn, Rm); break;
    case movl_s: wr32(Rn, Rm); break;
    case movb_m: { u32 v = Rm; Rn -= 1; wr8(Rn, v); break; }
    case movw_m: { u32 v = Rm; Rn -= 2; wr16(Rn, v); break; }
    case movl_m: { u32 v = Rm; Rn -= 4; wr32(Rn, v); break; }
    case div0s: {
        u32 q = Rn >> 31, m = Rm >> 31;
        sr_ = (sr_ & ~0x300u) | q << 8 | m << 9; t_ = q ^ m;
        break;
    }
    case tst: T_SET((Rn & Rm) == 0); break;
    case and_: Rn &= Rm; break;
    case xor_: Rn ^= Rm; break;
    case or_: Rn |= Rm; break;
    case cmpstr: {
        u32 x = Rn ^ Rm;
        T_SET(!(x & 0xFF) || !(x & 0xFF00) || !(x & 0xFF0000) || !(x & 0xFF000000));
        break;
    }
    case xtrct: Rn = Rm << 16 | Rn >> 16; break;
    case mulu: macl = (Rn & 0xFFFF) * (Rm & 0xFFFF); break;
    case muls: macl = (u32)(sx16(Rn) * sx16(Rm)); break;
    // 0011
    case cmpeq: T_SET(Rn == Rm); break;
    case cmphs: T_SET(Rn >= Rm); break;
    case cmpge: T_SET((s32)Rn >= (s32)Rm); break;
    case div1: {
        u32 &n = Rn;
        u32 q = sr_ >> 8 & 1, M = sr_ >> 9 & 1, old_q = q;
        q = n >> 31;
        n = n << 1 | t_;
        u32 tmp0 = n, tmp1, mv = Rm;                         // Rm read after the shift (DIV1 Rn,Rn sees it)
        if (old_q == M) { n -= mv; tmp1 = n > tmp0; }        // borrow
        else { n += mv; tmp1 = n < tmp0; }                  // carry
        if (M == 0) q = q == 0 ? tmp1 : !tmp1;
        else q = q == 0 ? !tmp1 : tmp1;
        sr_ = (sr_ & ~0x100u) | q << 8; t_ = q == M;
        break;
    }
    case dmulu: { u64 v = (u64)Rn * Rm; mach = (u32)(v >> 32); macl = (u32)v; break; }
    case cmphi: T_SET(Rn > Rm); break;
    case cmpgt: T_SET((s32)Rn > (s32)Rm); break;
    case sub: Rn -= Rm; break;
    case subc: { u64 v = (u64)Rn - Rm - t_; t_ = (u32)(v >> 63); Rn = (u32)v; break; }
    case subv: { s64 v = (s64)(s32)Rn - (s32)Rm; T_SET(v != (s32)v); Rn = (u32)v; break; }
    case add: Rn += Rm; break;
    case dmuls: { s64 v = (s64)(s32)Rn * (s32)Rm; mach = (u32)((u64)v >> 32); macl = (u32)v; break; }
    case addc: { u64 v = (u64)Rn + Rm + t_; t_ = (u32)(v >> 32); Rn = (u32)v; break; }
    case addv: { s64 v = (s64)(s32)Rn + (s32)Rm; T_SET(v != (s32)v); Rn = (u32)v; break; }
    // 0100
    case shll: case shal: t_ = Rn >> 31; Rn <<= 1; break;
    case shlr: t_ = Rn & 1; Rn >>= 1; break;
    case shar: t_ = Rn & 1; Rn = (u32)((s32)Rn >> 1); break;
    case dt: Rn -= 1; T_SET(Rn == 0); break;
    case cmppz: T_SET((s32)Rn >= 0); break;
    case cmppl: T_SET((s32)Rn > 0); break;
    case rotl: t_ = Rn >> 31; Rn = Rn << 1 | t_; break;
    case rotr: t_ = Rn & 1; Rn = Rn >> 1 | t_ << 31; break;
    case rotcl: { u32 t = t_; t_ = Rn >> 31; Rn = Rn << 1 | t; break; }
    case rotcr: { u32 t = t_; t_ = Rn & 1; Rn = Rn >> 1 | t << 31; break; }
    case shll2: Rn <<= 2; break;
    case shlr2: Rn >>= 2; break;
    case shll8: Rn <<= 8; break;
    case shlr8: Rn >>= 8; break;
    case shll16: Rn <<= 16; break;
    case shlr16: Rn >>= 16; break;
    case stsl_mach: Rn -= 4; wr32(Rn, mach); break;
    case stsl_macl: Rn -= 4; wr32(Rn, macl); break;
    case stsl_pr: Rn -= 4; wr32(Rn, pr); break;
    case stcl_sr: Rn -= 4; wr32(Rn, sr()); break;
    case stcl_gbr: Rn -= 4; wr32(Rn, gbr); break;
    case stcl_vbr: Rn -= 4; wr32(Rn, vbr); break;
    case ldsl_mach: mach = rd32(Rn); Rn += 4; break;
    case ldsl_macl: macl = rd32(Rn); Rn += 4; break;
    case ldsl_pr: pr = rd32(Rn); Rn += 4; break;
    case ldcl_sr: set_sr(rd32(Rn) & 0x3F3); Rn += 4; break;
    case ldcl_gbr: gbr = rd32(Rn); Rn += 4; break;
    case ldcl_vbr: vbr = rd32(Rn); Rn += 4; break;
    case lds_mach: mach = Rn; break;
    case lds_macl: macl = Rn; break;
    case lds_pr: pr = Rn; break;
    case ldc_sr: set_sr(Rn & 0x3F3); break;
    case ldc_gbr: gbr = Rn; break;
    case ldc_vbr: vbr = Rn; break;
    case jsr: { u32 t = Rn; pr = pc + 2; DELAY(t); break; }
    case jmp: DELAY(Rn); break;
    case tasb: { u32 a = Rn; u32 v = rd8(a); T_SET(v == 0); wr8(a, v | 0x80); break; }
    case macw: {
        s32 a = sx16(rd16(Rn)); Rn += 2;
        s32 b = sx16(rd16(Rm)); Rm += 2;
        if (sr_ & 2) {                                       // S: a 32-bit add kept in range, MACH bit 0 on overflow
            s64 v = (s64)(s32)macl + (s64)a * b;
            if (v > 0x7FFFFFFF) { v = 0x7FFFFFFF; mach |= 1; }
            else if (v < -(s64)0x80000000) { v = -(s64)0x80000000; mach |= 1; }
            macl = (u32)v;
            break;
        }
        u64 acc = ((u64)mach << 32 | macl) + (u64)((s64)a * b);
        mach = (u32)(acc >> 32); macl = (u32)acc;
        break;
    }
    // 0101
    case movl_ld: Rn = rd32(Rm + o.imm); break;
    // 0110
    case movb_l: Rn = (u32)sx8(rd8(Rm)); break;
    case movw_l: Rn = (u32)sx16(rd16(Rm)); break;
    case movl_l: Rn = rd32(Rm); break;
    case mov: Rn = Rm; break;
    case movb_p: { u32 v = (u32)sx8(rd8(Rm)); if (o.n != o.m) Rm += 1; Rn = v; break; }
    case movw_p: { u32 v = (u32)sx16(rd16(Rm)); if (o.n != o.m) Rm += 2; Rn = v; break; }
    case movl_p: { u32 v = rd32(Rm); if (o.n != o.m) Rm += 4; Rn = v; break; }
    case not_: Rn = ~Rm; break;
    case swapb: { u32 v = Rm; Rn = (v & 0xFFFF0000) | (v & 0xFF) << 8 | (v >> 8 & 0xFF); break; }
    case swapw: { u32 v = Rm; Rn = v << 16 | v >> 16; break; }
    case negc: { u64 v = (u64)0 - Rm - t_; t_ = (u32)(v >> 63); Rn = (u32)v; break; }
    case neg: Rn = 0 - Rm; break;
    case extub: Rn = Rm & 0xFF; break;
    case extuw: Rn = Rm & 0xFFFF; break;
    case extsb: Rn = (u32)sx8(Rm); break;
    case extsw: Rn = (u32)sx16(Rm); break;
    // 0111
    case addi: Rn += (u32)o.imm; break;
    // 1000 (the register field is in bits 4-7)
    case movb_s4: wr8(Rm + o.imm, r[0]); break;
    case movw_s4: wr16(Rm + o.imm, r[0]); break;
    case movb_l4: r[0] = (u32)sx8(rd8(Rm + o.imm)); break;
    case movw_l4: r[0] = (u32)sx16(rd16(Rm + o.imm)); break;
    case cmpeqi: T_SET(r[0] == (u32)o.imm); break;
    case bt: if (t_) pc = addr + o.imm; break;
    case bf: if (!t_) pc = addr + o.imm; break;
    case bts: if (t_) DELAY(addr + o.imm); break;
    case bfs: if (!t_) DELAY(addr + o.imm); break;
    // 1001
    case movw_pc: Rn = (u32)sx16(rd16(addr + (DLY ? 2 : 4) + o.imm)); break;
    // 1010, 1011
    case bra: DELAY(addr + o.imm); break;
    case bsr: pr = addr + 4; DELAY(addr + o.imm); break;
    // 1100
    case movb_sg: wr8(gbr + o.imm, r[0]); break;
    case movw_sg: wr16(gbr + o.imm, r[0]); break;
    case movl_sg: wr32(gbr + o.imm, r[0]); break;
    case trapa:
        r[15] -= 4; wr32(r[15], sr());
        r[15] -= 4; wr32(r[15], pc);                         // the address after TRAPA
        pc = rd32(vbr + o.imm);
        break;
    case movb_lg: r[0] = (u32)sx8(rd8(gbr + o.imm)); break;
    case movw_lg: r[0] = (u32)sx16(rd16(gbr + o.imm)); break;
    case movl_lg: r[0] = rd32(gbr + o.imm); break;
    case mova: r[0] = ((addr + (DLY ? 2 : 4)) & ~3u) + o.imm; break;
    case tsti: T_SET((r[0] & o.imm) == 0); break;
    case andi: r[0] &= o.imm; break;
    case xori: r[0] ^= o.imm; break;
    case ori: r[0] |= o.imm; break;
    case tstb: T_SET((rd8(gbr + r[0]) & o.imm) == 0); break;
    case andb: { u32 a = gbr + r[0]; wr8(a, rd8(a) & o.imm); break; }
    case xorb: { u32 a = gbr + r[0]; wr8(a, rd8(a) ^ o.imm); break; }
    case orb: { u32 a = gbr + r[0]; wr8(a, rd8(a) | o.imm); break; }
    // 1101, 1110
    case movl_pc: Rn = rd32(((addr + (DLY ? 2 : 4)) & ~3u) + o.imm); break;
    case movi: Rn = (u32)o.imm; break;
    default: pc = addr; stop_ = ILLEGAL; break;                         // K_ILLEGAL (K_HOOK and K_DECODE never get here)
    }
}

template <bool TRACE> Stop Cpu::loop(u64 max_steps) {
    stop_ = RUNNING;
    end_ = max_steps > ~0ull - steps ? ~0ull : steps + max_steps;
    if (halt_) end_ = 0;
    for (;;) {
        u32 addr = pc;
        if (addr == stop_pc) { stop_ = RETURNED; break; }
        u32 off = addr - cur_base_;
        Op *op, tmp;
        if (__builtin_expect((off & ~(u32)(Memory::PAGE - 2)) == 0, 1)) op = cur_ops_ + (off >> 1);
        else if (addr & 1) { tmp = decode_uncached(addr); op = &tmp; }   // never in real code (sh2emu.py fetches it)
        else op = lookup(addr);
        if (__builtin_expect(op->kind <= K_HOOK, 0)) {
            if (op->kind == K_DECODE) decode_into(op, fold(addr));
            if (op->kind == K_HOOK) {
                const Memory::Hook &h = mem_->hooks_[op->imm];
                HookFn fn = h.fn;
                void *ctx = h.ctx;
                bool on = fn && (h.mask >> id_ & 1), watch = h.watch;
                if (on && !watch) { fn(*this, ctx); pc = pr; continue; }
                tmp = decode_uncached(addr); op = &tmp;
                if (on) {                                         // an observer: once per execution, then the instruction
                    if (__builtin_expect(steps >= end_, 0)) { stop_ = halt_ ? HALTED : BUDGET; break; }
                    fn(*this, ctx);
                }
            }
        }
        if (__builtin_expect(steps >= end_, 0)) { stop_ = halt_ ? HALTED : BUDGET; break; }
        Op o = *op;
        if (TRACE) trace_(*this, addr, trace_ctx_);
        steps++;
        pc = addr + 2;
        exec<false, TRACE>(addr, o);
        if (__builtin_expect(stop_ != RUNNING, 0)) break;
    }
    halt_ = false;
    return stop_;
}

Stop Cpu::run(u64 max_steps) { return loop<false>(max_steps); }

Stop Cpu::run_traced(u64 max_steps, TraceFn fn, void *ctx) {
    if (!fn) return loop<false>(max_steps);
    trace_ = fn; trace_ctx_ = ctx;
    Stop s = loop<true>(max_steps);
    trace_ = nullptr; trace_ctx_ = nullptr;
    return s;
}

u32 Cpu::call(u32 addr, const u32 *args, int nargs, const u32 *sp, const u32 *stack_args, int nstack, u64 max_steps) {
    u32 saved[16];
    memcpy(saved, r, sizeof r);
    u32 spr = pr, ssr = sr();
    for (int i = 0; i < nargs && i < 4; i++) r[4 + i] = args[i];
    if (sp) r[15] = *sp;
    for (int i = nstack - 1; i >= 0; i--) { r[15] -= 4; wr32(r[15], stack_args[i]); }
    pr = MAGIC_RET;
    pc = addr;
    u32 old_stop = stop_pc;
    stop_pc = MAGIC_RET;
    Stop s = run(max_steps);
    stop_pc = old_stop;
    if (s != RETURNED) return r[0];                        // as sh2emu.py's StopEmu: nothing restored
    u32 ret = r[0], r15 = r[15];
    memcpy(r, saved, sizeof r);
    pr = spr; set_sr(ssr);
    r[15] = r15 + 4 * nstack;
    return ret;
}

bool Cpu::interrupt(int level, u32 vector) {
    u32 imask = sr_ >> 4 & 15;
    if (level < 16 && (u32)level <= imask) return false;
    r[15] -= 4; wr32(r[15], sr());
    r[15] -= 4; wr32(r[15], pc);
    sr_ = (sr_ & ~0xF0u) | (u32)(level > 15 ? 15 : level) << 4;
    pc = rd32(vbr + vector * 4);
    return true;
}

} // namespace sh2
