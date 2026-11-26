# SCU DSP tests

Two kinds: `unit.cpp` (hand-written expectations, no reference needed) and the reference tests, where every case runs
in Beetle Saturn and in the interpreter and the results are compared.

## The reference runs (`beetle_ref.py`, `beetle_dsp.py`)

Beetle is used as a black box through SF3Sync's headless libretro host (`emu/libretro_host.py`, read-only). Its save
states are Mednafen's format (named variables per section), which `beetle_dsp.py` reads and edits as data:

- **holding the CPUs:** both SH-2s get SR.I = 15 in the state. A master saved in its frame wait (SGL's
  `sgl_frame_synch` polling loop) then never leaves it and the slave stays in its idle loop; a control run of the
  base state changes no byte of work RAM-H/L, the cartridge RAM or VDP1 VRAM in several frames. ExtHalt in the
  state does not hold a CPU (tried).
- **starting the DSP:** the DSP's variables in the SCU section are written (program RAM, data RAM, AC, P, RX, RY, CT,
  RA0, WA0, LOP, TOP, the flags), the DSP marked running (`DSP.State` 1) from a start address (Beetle holds the
  fetched word in `DSP_NextInstr` and the next fetch address in `DSP.PC`, as states saved mid-program show), and the
  scheduler's DSP event (`MAIN` `event_times[3]`: INT_MAX while idle, 64 in running states; `event_order` and
  `next_event_ts` kept consistent) set so it runs at once. One frame is run (more until the DSP stops) and the
  state taken back.
- **another disc's state:** the core refuses a state whose disc digest (`BIOS_HASH` `sr_dig.*`) is not the loaded
  disc's; with the CPUs held nothing reads the disc, so the digest is set to the loaded disc's.

The interpreter's side is `scu_dsp_runner`: the same DSP state (`dsp_in.txt`) and the same memory (region files),
run to the end; `dsp_cases.py` compares program RAM, the data RAMs, PC, the fetched word and its LPS mark, CT0-3,
RX, RY, A, P, RA0, WA0, LOP, TOP, Z S C V E, running/stopped, a held program-RAM DMA, and every changed 32-bit word of
work RAM-H/L, the cartridge RAM and VDP1 VRAM.

## The case sets

| Set | What | How many |
|---|---|---|
| `unit_cases.py` | every ALU code on edge values, sign extension, every D1/MVI destination, the bus conflict matrix, flow (delay slots, jumps in slots, conditions, LPS/BTM incl. LOP written inside, MVI to PC, END/ENDI in slots, PC wrap), every DMA add code on the CPU bus, A-bus, B-bus and work RAM-L in both directions with and without hold, T0 timing per bus and count, counts from data RAM, program RAM DMA (the loader at 0xFC with 1-256 words, END/BTM/JMP after it), the unused encodings | 891 |
| `random_cases.py` | random programs (operation words with random fields, MVI, forward jumps, LPS, counted BTM loops, DMA blocks to work RAM-H, VDP1 VRAM and the cartridge RAM) from random registers and data RAM | 1000 a seed |
| `state_cases.py` | the game's programs from the project's states (`dsp_survey.py` finds them): the rest of a run saved mid-program (resume), the next job as 1ST would start it (job: parameters written as `s1st_wavemania`/`s1st_texman`/`s1st_transmix` write them, the loader at 0xFC; pc0: the program already loaded, started at 0), and a restart on the state's own data RAM | per survey |

A state case first lets a master saved in the middle of its work reach its frame wait (two frames with the DSP
stopped), then requires a control run to show the master held (its PC still in its loop, no work RAM written);
cases where it is not are skipped and listed (`skipped_states.json`). Words that something else writes in the
control run (a transfer in flight) are left out of the comparison and counted.

## In the game (the platform hooked up)

`lockstep_input.py` runs lockstep from power-on with pad input: the PC plays an `--input` script; Beetle gets each
press at the same game moment, not at the same frame number (Beetle's boot, CD loads and voiced text take other frame
counts): the state at the frame before the press (lockstep's logic ranges, the first words of the load areas that
only ever hold module code, and the current message id), which entry of it, and the frames into it. Beetle presses
again when an A changed nothing (its text still printing) and skips ahead when it is already in a later press's
state. A new game rolls the characters' stats from SGL's random number like the boot does, so its seed follows the
frame timing too: Beetle records its random state at every entry of X002's new-game data, and the PC takes them all
(`sf3pc --rng-seed SEED,SEED2@0602BBB4`, test only). The logs are `p0/tools/lockstep_pc.py`'s. With `--dump-at` both
sides dump memory (Beetle when the DSP jobs have the same call counts as in the PC's dump, and the three frames
after), and `dsp_e2e_compare.py` compares what the running jobs write (WaveMania's fields, TexMan's textures,
TransMix's destinations; from 1ST's job table). Use a copy of the disc under a new name, so Beetle starts with an
empty backup memory; the PC gets an empty save folder of its own and no backup cartridge.

```
python -I lockstep_input.py seed DISC.cue emu.seed                       # the boot's seed
python -I lockstep_input.py pc sf3pc64.exe DISC.cue SCRIPT OUT --frames 33000 --seed SEED --dump-at 29420,30000
python -I lockstep_input.py beetle DISC.cue OUT --frames 40000           # OUT/emu_presses.json: Beetle's seeds
python -I lockstep_input.py pc ... --seed SEED,SEED2@0602BBB4            # again with the new game's seed, then beetle
python -I p0/tools/lockstep_pc.py compare OUT/emu.logic OUT/pc.logic
python -I dsp_e2e_compare.py OUT
```

## Running

```
python -I runtime/scu_dsp/build.py
python -I runtime/scu_dsp/tests/dsp_cases.py unit [--only NAME] [--jobs 8]
python -I runtime/scu_dsp/tests/dsp_cases.py random 1000 --seed 1
python -I runtime/scu_dsp/tests/dsp_survey.py LIST OUT.jsonl [--jobs 3]   # LIST: one state path a line
python -I runtime/scu_dsp/tests/dsp_cases.py states OUT.jsonl
```

Results go to `Work/sf3pc/scu_dsp/results_<set>.json` and `summary_<set>.txt`; a failing case's directory (its
`dsp_in.txt`, `case.json`) stays in `Work/sf3pc/scu_dsp/cases/<set>/`. The survey reads the first part of each state
only; mind the shared disk (a few jobs).
