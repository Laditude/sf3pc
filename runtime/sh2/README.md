# SH-2 interpreter

Runs kept SH-2 code beside the game's native C: SGL's slave command dispatcher and its polygon handlers from the
player's own 1ST.BIN (v1, architecture Q3), the small kept entries if needed, and SH-2 code mods (plan P1, P8).
`sh2.h` and `sh2.cpp` are the whole interpreter: C++17, no dependencies, 64-bit (v1, route M3) and 32-bit.

## Semantics

The reference is the SF3Sync project's `tools/sh2emu.py`, the model its capture, funcdiff and lockstep tests trust.
The interpreter decodes the same 53,752 opcodes into the same 142 kinds (every other opcode is illegal there too) and
copies its choices where the SH-2 manual leaves room or where sh2emu.py differs from hardware:

- delay slots: PC-relative operands in a slot use the slot's address + 2; the target is taken before the slot runs
  (`RTS` with `LDS.L @R15+,PR` in its slot returns to the old PR); a delayed branch in a slot runs its own slot next and
  the outer target wins; no HLE hook runs in a slot;
- SR: `LDC`, `LDC.L` and `RTE` keep bits 0x3F3; T, S, Q, M as sh2emu.py; `TRAPA` pushes SR and the next PC and jumps
  through VBR without changing SR;
- `MAC.L` with S: the 64-bit sum clamped to 48 signed bits; `MAC.W` with S: a 32-bit sum clamped, MACH bit 0 set on
  overflow; `MUL.L`, `MULS.W`, `MULU.W` leave MACH; `DIV0S`, `DIV0U`, `DIV1` step for step (`DIV1 Rn,Rn` too);
- memory: 0x20000000-0xBFFFFFFF fold onto 0x00000000-0x1FFFFFFF (the cache areas); no alignment check (a 32-bit
  load at an odd address reads the four bytes there);
- `SLEEP` stops with PC past it; an illegal opcode stops with PC at it. Neither raises an exception.

One deliberate difference (the project's decision, 25 Nov 2026): a write to the cache's purge area (0x40000000-
0x5FFFFFFF) or address array (0x60000000-0x7FFFFFFF) changes nothing, as on the SH-2, which changes only its cache
there (SGL's purge routine 0x0600F0B4 writes 0 to `0x40000000 | address`). sh2emu.py folds those writes onto memory;
`Memory::set_sh2emu_cache_writes(true)` reproduces that (sh2emu.py has `SH2.PURGE_WRITES_RAM`, default False since 26 Nov: no memory change, its hook still sees the write); the differential tests default to no-ops on both sides and take `--cache-writes` for the compat pair. The platform layer
drops the same writes from the game's C (`p0/src/io.cpp`, tested by `p0/tests/cache_areas.py`). The data array
(0xC0000000) is memory of its own and goes to the Bus unfolded (the platform's is in io.cpp; each CPU has one).

Counting is sh2emu.py's: one step per instruction executed, a delay slot included, an HLE hook none. `steps` is the
scheduler's clock.

## Use

```cpp
struct SatBus : sh2::Bus {                    // one per CPU: on-chip units (0xFFFFFE00-) are per CPU
    u32 ld8(u32 a) override { return bus_rd8(a); }      // the platform's game view (p0/src/sat.h)
    ...
};
sh2::Memory mem;                              // shared by both CPUs: the memory table and the decoded code
mem.set_memmap(pc_memmap);                    // host = pc_memmap[a >> 20] + a; bit 0: the Bus takes it
sh2::Cpu slave(mem, slave_bus, 1);
slave.r[15] = ...; slave.pc = 0x060157E4; slave.stop_pc = 0x06015824;
slave.run(budget);                            // RETURNED, BUDGET, SLEEP, ILLEGAL or HALTED
u32 r0 = slave.call(addr, args, 2);           // sh2emu.py's call(): R4-R7, PR = MAGIC_RET, registers restored
mem.set_hook(addr, fn, ctx, 1 << cpu_id);     // HLE: fn runs instead, then PC = PR (sh2emu.py's stubs)
mem.set_watch(addr, fn, ctx, 1 << cpu_id);    // an observer: fn runs, then the instruction (step counted)
slave.interrupt(level, vector);               // at a boundary: pushes SR and PC, SR.I = level, PC from VBR
```

Memory goes through the platform's own route: the per-MB table (`pc_memmap`, read live, as `sat_ptr` reads it) for
RAM and VRAM, the `Bus` with the folded Saturn address for registers, on-chip units and anything unmapped. A Saturn
address is never used as a host pointer. An access that would run past the end of a table MB goes to the Bus.

**Decoded-instruction cache.** Each 4 KB page holds one entry per halfword, decoded the first time it runs. Stores by
either CPU drop the entries they touch (self-modifying code, the master writing code the slave runs, cached and
cache-through addresses alike). Writes the CPUs don't make (the game's C, a DMA, a module load) must be reported with
`Memory::invalidate(addr, len)` or `invalidate_all()`; a Bus whose side effects write memory does the same.

**Budgets.** `run(n)` stops after n more instructions, at an instruction boundary: a delayed branch and its slot are
never split (the run may pass the budget by one). `halt()` (from a hook or a Bus callback) stops at the next boundary.

**Not modelled** (as in sh2emu.py): instruction timing beyond one count per instruction, address errors and
illegal-slot exceptions, the cache itself (reads of the purge area and address array fold onto memory, as in
sh2emu.py), the on-chip units (the Bus's), automatic interrupt acceptance (the platform calls `interrupt()`).

## Tests

```
python -I runtime/sh2/build.py [--arch x86_64|i686]     # Work/sf3pc/sh2_build/ARCH: sh2_runner, sh2_unit, sh2_bench
python -I runtime/sh2/tests/difftest.py [--quick]        # against sh2emu.py; report in Work/sf3pc/sh2_difftest
Work/sf3pc/sh2_build/x86_64/sh2_unit.exe                 # what sh2emu.py has no model of
Work/sf3pc/sh2_build/x86_64/sh2_bench.exe                # synthetic loops
python -I runtime/sh2/tests/difftest.py --bench 10       # the slave dispatcher on 10 states, warm
python -I p0/tests/cache_areas.py                        # the platform layer: cache-area writes from the game's C
```

`difftest.py` imports `tools/sh2emu.py` from `SF3SYNC_ROOT` unchanged and runs every case on both. Compared: the stop,
all registers, the step count, every data access in order (size, address, value), sh2emu.py's sparse memory, `call()`'s
result; the runner also checks a second run with RAM in a memory table against its all-Bus run. Families: `table` (all
65536 opcodes), `single` (each kind, random state and memory, a random slot after delayed branches), `stream`,
`arith`, `idioms` (division and MAC sequences), `real` (the FUNC lists of 1ST and the resident modules, called on S3
states' RAM) and `slave` (the dispatcher on each state's command stream, to its idle loop). The game data (the
extracted disc files in `Work/S3`, the states in `Work/states/s3jp`) is read locally and never written to this
repository. The runner's test bus reproduces sh2emu.py's memory, including its division unit and DMA controller;
DMA transfers over 64K units (random code can ask for 16M) skip the case on both sides.
