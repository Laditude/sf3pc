# SCU DSP interpreter

Runs the programs the game puts on the Saturn's SCU DSP (1ST's job system: WaveMania, TexMan, TransMix and the loader
that fetches them; `Work/sf3pc/scu_dsp_report.md` says what each computes) exactly as the reference emulator does.
`scu_dsp.h` and `scu_dsp.cpp` are the whole interpreter: C++17, no dependencies, 64-bit and 32-bit. The platform's
side is `scu_dsp_platform.cpp` (below).

Sources: Sega's SCU user's manual, chapter 4 and section 3.3, read as a lead only. Every rule below that the manual
leaves open, and every place where the reference differs from the manual, was measured against Beetle Saturn used
as a black box: its save states were edited so that only the DSP runs (both SH-2s held in a polling loop with their
interrupts masked, the DSP's variables and the scheduler's DSP event written), a frame was run and the state read
back (`tests/README.md`). No emulator code was read or used.

## Use

```cpp
struct MyBus : scudsp::Bus {                  // the SCU's view of the D0 bus: 27-bit Saturn addresses
    u32 rd32(u32 a) override;                 // work RAM-H (0x06000000-), the A-bus (0x02000000-0x058FFFFF),
    void wr32(u32 a, u32 v) override;         // the B-bus (0x05A00000-0x05FBFFFF)
    void wr16(u32 a, u16 v) override;
};
scudsp::Dsp dsp(&bus);
dsp.on_end_irq = fn;                          // ENDI: the SCU's DSP-end interrupt (status bit 5, vector 0x45)
dsp.write_ppaf(v); dsp.read_ppaf();           // the SH-2's port, 0x25FE0080 / 84 / 88 / 8C
dsp.write_ppd(v); dsp.write_pda(v); dsp.write_pdd(v); dsp.read_pdd();
dsp.run(n);                                   // n DSP cycles of time (half the SH-2's clock)
dsp.run_to_end();                             // or: the program to its END/ENDI at once
```

## Hooking it into the platform

`scu_dsp_platform.cpp` is the only file that knows the platform (`p0/src/sat.h`): its bus is `bus_rd32/bus_wr32/
bus_wr16` on Saturn addresses (work RAM-H's mirrors folded to its first MB; writes there reported to the SH-2
interpreter with `code_written`), its end interrupt `irq_scu(5)`. The platform calls these functions
(`scu_dsp_platform.h`, marked `PLATFORM HOOK`); the first three are in place since 26 Nov 2026 (immediate mode), and
`p0/src/scu_dsp_unit.cpp` compiles the interpreter and the hook into every build that takes `p0/src/*.cpp`:

| Where | Call |
|---|---|
| `p0/src/io.cpp` `scu_rd()` | offsets 0x80-0x8C: `return scu_dsp_read(o);` |
| `p0/src/io.cpp` `scu_wr()` | `case 0x80: case 0x84: case 0x88: case 0x8C: scu_dsp_write(o, v); break;` (io.cpp's stub arrays and its faked end flag are gone) |
| `io_init()` | `scu_dsp_reset();` |
| clocked mode only (not used yet) | `scu_dsp_set_clocked(1)` once; `scu_dsp_clock(n)` wherever `sched.cpp` lets n SH-2 cycles pass |

`SF3PC_DSP_LOG=FILE` (or `-`) logs each program run (frame, start address, the word at program address 0 that names
the program, cycles, instructions, DMAs) and a summary at exit; `scu_dsp_runs()` counts them.

Two modes. **Immediate** (the default, no scheduler change needed): a start write to PPAF runs the program to its end
at once, raises the end interrupt (delivered at the platform's next delivery point) and lets the last DMA's T0 run
out. 1ST starts jobs with interrupts masked (`s1st_dsp_tick`) or from the end interrupt itself, and sets its busy flag
before the start write, so an end at once is safe for its job system. **Clocked**: the DSP runs in step with the
scheduler (one DSP cycle per two SH-2 cycles) and the end interrupt comes when the ENDI is reached; for parity runs
where the frame a job ends in matters. The game's jobs take 1-46 K cycles (WaveMania), 9-38 K (TransMix) and
19-139 K (TexMan), measured in the state cases.

## Rules (measured; "manual" marks what the manual already says)

**Pipeline.** The word to run next is fetched one step ahead (`next`, with PC the following address, as Beetle's
running states hold them). So every jump, BTM and MVI-to-PC has one delay slot (the word after it runs before the
target), a jump in a delay slot runs the first target's word and then goes to the second target, and END/ENDI stop
with the following word fetched but not run, PC two past the END. PC wraps at 8 bits.

**ALU** (on ACL/PL, or A/P for AD2, as they are at the instruction's start; flags at once for the next word):
AND/OR/XOR clear C (manual); ADD sets C on the carry out of bit 31; SUB sets C on the borrow (ACL < PL); V is set on
signed overflow and stays set until PPAF is read (manual: cleared by the read); AD2 works on 48 bits with C and V at
bit 47; SR/RR/SL/RL take C from bit 0 / 31, RL8 from bit 24 (manual). The ALU's 48-bit result is ACH : the 32-bit
result for the 32-bit operations (ACH is kept), the sum for AD2, and **A itself for NOP and the unused codes 7 and
12-14** (so `MOV ALU,A` and the D1 sources ALL/ALH read A through a NOP; no ALU result is kept from an earlier word).
ALH is bits 47-16.

**Multiplier.** `MOV MUL,P` takes RX x RY as they were at the instruction's start, signed 32 x 32, the low 48 bits.

**Moves.** `MOV [s],A` and `MOV [s],P` sign-extend into ACH/PH (manual for A); so do D1 and MVI writes of PL (with or
without X-bus bit 23, which Sega's assembler sets beside every D1 write of PL). D1 immediates are 8-bit signed, MVI
immediates 25-bit (19-bit when conditional) signed; LOP keeps 12 bits, TOP 8, CT 6. D1 writes of RX and PL win over
the X bus's in the same word. Unused D1 sources (8, 11-15) read 0xFFFFFFFF; unused D1 destinations (8, 9), D1 code 2,
X code 01 and the unused MVI destinations do nothing; instruction words 0x4xxxxxxx-0x7xxxxxxx do nothing.

**Data RAM counters.** All reads of one word use the counters as they were at its start. A RAM read by several buses
in one word is read at one address and its counter steps once (the game does this: TexMan 0x8E, WaveMania 0x38).
A D1 write to MCn is **dropped** (no write, no step) when the same word reads RAM n on the X or Y bus; when the D1
source is RAM n itself (`MOV M1,MC1`, `MOV MC1,MC1`) the D1 move does nothing at all, its own step included. A D1
write to CTn wins over that RAM's steps. The game never writes a RAM it reads in the same word.

**Loops.** BTM: to TOP while LOP != 0, and LOP counts down on every BTM, from 0 to 0xFFF too (the manual says LOP
counts only while non-zero). LPS: the next word runs LOP + 1 times (manual) with no fetches between; LOP ends at 0xFFF;
a write to LOP by the repeated word itself counts only in its last pass (the repeat count is LOP as LPS found it).

**MVI to PC** is a call (manual): TOP = the delay slot's address, PC = the immediate; conditional when asked.

**END / ENDI.** ENDI sets E and raises the interrupt (manual); both stop as above. E clears on a PPAF read (manual).

**DMA** (the transfer happens at once; T0 stays set for its duration):
- duration: count x 1 DSP cycle on the CPU bus and the B-bus, count x 20 on the A-bus (a `JMP T0` at the next word
  sees T0 set when the count is 2 or more); count 0 means 256; a count from data RAM takes its low 8 bits (MCn steps
  that counter); a DMA while T0 is still set starts at once and T0 then ends with the new one (sooner or later);
- addresses: the bus address is (RA0 or WA0) << 2 masked to 27 bits; after a DMA without H the register is that
  masked address >> 2 plus its movement (so a register written with high bits comes back as 25 bits); with H (hold) it
  is untouched (manual);
- reads (D0 to RAM): 32-bit words, stepping 4 bytes when the add field's bit 1 is set (codes 2, 3, 6, 7) and not at
  all otherwise, except on the B-bus where they always step 4; RA0 moves by the count when they step;
- writes (RAM to D0): the address steps 2 x add bytes (add = 0, 1, 2, 4, 8, 16, 32, 64 for codes 0-7: the manual's
  table in 16-bit units); one 32-bit write per word on the CPU bus (aligned down to 4), on the A-bus one 32-bit write
  per word except that a word at an address 2 mod 4 writes only its low half there; on the B-bus two 16-bit writes
  per word, each stepping 2 x add (manual); WA0 moves by count x add on the B-bus, by count x add / 2 rounded up
  elsewhere;
- RAM codes: D0 to RAM 0-3 data RAM (its counter steps per word, wrapping at 64), 4 program RAM, 5-7 nowhere; RAM to
  D0 0-3 data RAM, 4-7 write 0xFFFFFFFF and step nothing;
- an address on no bus (work RAM-L 0x00200000, the BIOS, SMPC, backup RAM, the SCU's own registers) makes the DMA
  do nothing: no transfer, no counter or register change, no T0.

**Program RAM DMA.** Its words are held until the next taken MVI to PC or the next END/ENDI, which writes them at the PC
that instruction leaves (the MVI's target; two past the END) and then goes on at TOP with the fetched word dropped
(END/ENDI do not stop in that case; ENDI still sets E). JMP and BTM do not commit it; a second program-RAM DMA
replaces the held words. This is what makes 1ST's loader work: `MOV 62,CT0; MOV MC0,RA0; DMA D0,PRG,M0; MVI #0,PC` at
0xFC-0xFF writes the program at 0 and runs it from 0 (TexMan's 256 words overwrite the loader itself on the way). The
manual describes only that sequence.

**The port.** PPAF: LE (bit 15) loads the PC while stopped; EX (16) starts (fetching at the PC) or stops; ES (17) steps
one word while stopped; EP (25) pauses, PR (26) resumes; a read gives PC (the next fetch address, as 1ST's saved PPAF
values show: 0x000400AD after WaveMania's ENDI at 0xAB), EX, E, V, C, Z, S, T0 (bits 16, 18-23) and clears E and V.
PPD writes program RAM at the PC and steps it; PDA sets the data RAM address (bits 7-6 the RAM); PDD reads or writes
there and steps it (manual). The port's rules come from the manual and 1ST's use of it; they were not measured
separately (the SH-2s are held in every reference run).

## Not modelled

The DSP's exact bus timing beyond T0's duration (the transfer is at once; the game always waits for T0 before using a
DMA's data), DMA bus contention with the SH-2s, the EP/ES debug functions' undefined data RAM effects, and reads of
data RAM through PDD while the DSP runs (the manual forbids them).

## Tests

```
python -I runtime/scu_dsp/build.py                   # Work/sf3pc/scu_dsp/build/x86_64: runner, unit, bench, glue_check
Work/sf3pc/scu_dsp/build/x86_64/scu_dsp_unit.exe     # 251 hand-written checks per instruction class
Work/sf3pc/scu_dsp/build/x86_64/scu_dsp_glue_check.exe   # the platform glue driven like 1ST, both modes
Work/sf3pc/scu_dsp/build/x86_64/scu_dsp_bench.exe    # speed
python -I runtime/scu_dsp/tests/dsp_cases.py unit    # directed cases against Beetle (unit_cases.py)
python -I runtime/scu_dsp/tests/dsp_cases.py random 1000 --seed 1
python -I runtime/scu_dsp/tests/dsp_survey.py LIST Work/sf3pc/scu_dsp/survey.jsonl
python -I runtime/scu_dsp/tests/dsp_cases.py states Work/sf3pc/scu_dsp/survey.jsonl
python -I runtime/scu_dsp/tools/dspdis.py FILE --base 0x06004000 --at 0x0602197C --count 0xF3   # a listing
```

`tests/README.md` describes the reference runs. The game's data (states, discs, the extracted 1ST.BIN) is read
locally and never written to this repository.
