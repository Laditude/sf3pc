# VDP CPU reference renderer

The video hardware drawn on the CPU, dot for dot: VDP1's command list into its framebuffer (`vdp1_ref.*`) and VDP2's
composition of the screens and that framebuffer into the frame (`vdp2_ref.*`), from a `VdpSnapshot`
(`vdp_snapshot.*`: VDP1 and VDP2 VRAM, colour RAM, registers, in the Saturn's byte order). Plain C++17 with no platform
code; the runtime compiles the same files. It is the specification and test oracle of the GPU path
(`runtime/video/gpu/`): GPU = CPU at 1x on the test snapshots.

Every behaviour was measured against Beetle's output, frame by frame, on snapshots taken from the project's save
states (no emulator code was read or copied; Sega's manuals served as leads only). Reports:
`Work/sf3pc/vdp_ref_report.md` (round 1: coverage, VDP2) and `Work/sf3pc/vdp_ref2_report.md` (round 2: VDP1 stepping).

## Tools

    python -I runtime/video/ref/build.py [--out DIR]          # vdpreplay.exe (default Work/sf3pc/vdp_ref/bin)
    python tools/vdpsnap.py dump STATE OUT.vdps --ref CUE     # snapshot + Beetle's reference frame (~3 s)
    python tools/vdp_replay_batch.py Work/sf3pc/vdp_ref/test_list.tsv Work/sf3pc/vdp_ref/batch --skip-snap \
        -- --pick-vram --pick-fb --pick-vram-split --pick-vram-cmd    # the 65 test states, results.md
    python tools/vdp1_sweep.py SNAPDIR "opts" ...             # summed VDP1 differences per option set
    python tools/vdp1_errstats.py SNAPDIR -- OPTS             # differences per kind of command

`VDPREPLAY` names another vdpreplay.exe for the Python tools. `vdpreplay --cmdstats` lists every command with the
dots it owns and how many differ; `--debug-cmd ADDR` prints every dot one command writes (position, texel, Gouraud
value, line and dot index, ours and the emulator's final value). Snapshots and outputs hold the game's graphics: they
stay under `Work/sf3pc`, never in the repository.

### Test-oracle options (they measure the emulator's timing, never the renderer)

The game rewrites command lists and textures while VDP1 draws, and Beetle times VDP1 by cycles, so the VRAM in one
state is not always the VRAM a buffer was drawn from. `vdpsnap.py` stores VDP1 VRAM a frame before and after as well.

- `--pick-fb`: which of the two framebuffers the emulator's frame shows (one-cycle mode).
- `--pick-vram`: the VRAM copy that reproduces the emulator's buffer best.
- `--pick-vram-split`: the list's commands up to one point from that copy and the rest from another (or the reverse):
  VDP1 draws the list in order while the game rewrites it. In 8 of 88 checked states one split point explains every
  dot.
- `--pick-vram-cmd`: per command, another copy's command words, or only the data they point at (texture, colour
  table, Gouraud table), where that makes the whole buffer differ less. A command whose words and data are the same in
  every copy draws the same, so this cannot hide a rule; it only resolves commands the game changed mid-frame.
- `--vram K`, `--max-cmds N`: draw from one copy; draw only the first N commands (a list the emulator had not
  finished).

## VDP1 rules as measured

Notation: a line has dots 0..n (n + 1 dots), a quad lines 0..N. `vdp1_step(i, n, size)` and `vdp1_ramp(a, b, i, n)`
are the two functions in `vdp1_ref.cpp` that every stepped quantity uses.

### The stepping rule (texel columns, texel rows, Gouraud channels)

Point i of n + 1 takes one of `size` values 0..size-1:

- shrinking, size > n + 1: **floor((i + 1/2) * size / (n + 1))**, the value under the point's centre (so with more
  than twice as many values as points the first and last values are not reached);
- otherwise (the same count or enlarging): **nearest of i * (size - 1) / n, halves down** (both ends are reached);
- one point, n = 0: **size / 2**.

A value going from a to b (a Gouraud channel) is `a + step(i, n, b - a + 1)` when a <= b and
`b + step(n - i, n, a - b + 1)` when it falls: the rule always runs upward from the smaller value, which decides where
the halves go. Texel coordinates follow the same principle: a flipped texture is stepped from the far end (below).

### Quads (distorted sprites, polygons, scaled sprites)

- Left edge A -> D, right edge B -> C. Each edge's length L = max(|dx|, |dy|); N = the longer edge's length; N + 1
  lines.
- Each edge is a Bresenham line over its own L points. Line i uses its point **k = nearest of i * L / N**, and the
  point's minor-axis offset is **nearest of k * minor / L**. Both halves go **toward the edge's end with the smaller
  major-axis coordinate** (x when |dx| >= |dy|, else y).
- Line i runs from the left edge's point to the right edge's.
- Scaled sprites are quads with corners from the two points (zoom point 0) or from the point, the size and the zoom
  point (x0 = x - w / 2, x1 = x + (w + 1) / 2 for a centred one; round 1). Zoom points 5 (upper left) and 10 (centre)
  are exact in four test states; zoom point 0 and the others do not occur in the test frames.
- Texel row of line i: `step(i, N, h)`; vertically flipped (control bit 5): stored row `step(N - i, N, h)`.
  High-speed shrink does not change rows.
- Gouraud at a line's ends: each edge's four-corner values stepped over **the edge's own length at its point k**:
  left `ramp(A, D, k, L)`, right `ramp(B, C, k, L)` per channel (not line i of N). A zero-length edge takes the middle
  (the n = 0 rule).

### Lines within a quad

- Dots: Bresenham from the line's first point over n = max(|dx|, |dy|); where the minor-axis offset is exactly half
  way, the step comes late (**halves toward the line's start**).
- Gap-filling dot: on every step that moves both axes, one more dot, at (x + sx, y) when the x and y steps have the same
  sign, else at (x, y + sy) (round 1), **with the texel and Gouraud value of the dot after the step** (it is skipped
  when that dot is transparent or ends the line).
- Texel column of dot i: `step(i, n, w)`; horizontally flipped (control bit 4): stored column `step(n - i, n, w)`.
- High-speed shrink (draw mode bit 12) on a shrinking line (n + 1 < w): the even texels (odd with FBCR bit 4, EOS) as
  a half-width texture: `2 * step(j, n, w / 2) + EOS`, j as above. Lines with n + 1 >= w read every texel.
- Gouraud along the line: `ramp(left, right, i, n)` per channel, then each channel of an RGB dot moves by
  (value - 16), clamped to 0..31 (round 1).
- End codes (when enabled): the second distinct end-code texel read ends the line (round 1, normal sprites).

### Line and polyline commands

- Bresenham over n = max(|dx|, |dy|), **halves toward the end with the smaller major-axis coordinate**; no gap dots;
  Gouraud `ramp(g0, g1, i, n)` per channel.

### Colour calculation

- Half-transparency over an RGB dot: **each channel (below + new) / 2, truncated** (the sum before the halving).
- Half-luminance: each channel halved. Gouraud with half-luminance or half-transparency: Gouraud first.
- Shadow (the dot below halved, RGB dots only) and MSB-on (bit 15 of the dot below set) as documented; no test frame
  depends on them.
- Mesh: dots with (x ^ y) odd are not drawn.

### Not measurable from the game's frames

- End codes under high-speed shrink (the manual: ignored). In 356 states no high-speed-shrink command with end codes
  enabled has an opaque texel after two end codes in a texture row (only RGB textures carry end codes there, and an
  ignored RGB end code reads as a transparent dot), so the choice changes no frame; `Vdp1Options::hss_ec` keeps the
  alternatives, default as without high-speed shrink.
- 8-bit and rotation framebuffers, double interlace: not used by the game.

## VDP2 rules as measured (round 3, the spell effects)

The two rules below came from S3's spell effects (`Work/runs/effect/cap`, one frame of each of the 69 effects), which
the 65 test states did not cover: with them VDP2 alone is exact on all 69 (36 before).

- **The rotation screen's VRAM banks.** While RBG0 is on, the banks RAMCTL's rotation data bank select (RDBS) gives
  it (A0, A1, B0, B1; without the partition bit VRAMD / VRBMD a pair is one bank and its first field decides) are not
  readable by NBG0-3: every pattern name, cell and bitmap dot they read there is 0. A dot 0 is drawn as its palette's
  colour 0 when the screen's transparency is off. 31 of the 69 effects give NBG0's bank B1 to RBG0 while they play,
  which hides the battle background (E61 shows it as a flat colour through its colour offset). `Vdp2Options::
  rbg_bank_lock`; `vdpreplay --no-bank-lock` for comparisons. Making the dots transparent instead leaves E61 wrong.
- **Sprite dots of colour code 0.** A palette sprite dot is transparent only when its whole 16-bit word is 0: colour
  code 0 with priority or colour-calculation bits set is drawn with the palette's colour 0 (E21, E22).

The 65 test states, the 23 held-out ones and 36 further real-play states drawn at random (`Work/sf3pc/rpolish/extra`)
are unchanged by both rules.

- **The coefficient table with no bank given to coefficients** (P5 close, `Work/sf3pc/p5close/rot`). When RAMCTL's
  RDBS gives no VRAM bank to coefficient data (field value 1; pairs as above), RBG0 reads its coefficient once per
  line, at KAst + dKAst x line: dKAx is not applied along the line. The S2 field keeps its per-line perspective
  coefficients in bank A1, given to pattern names (RDBS 0x0B); turning the camera gives dKAx = -1/1024 for a few
  frames, and Beetle's frames show no step along the line. The S2 JP field state x13 (1,681 dots: RBG0 one texel off
  on 68 lines with the step) and three frames from it with R held (1,718, 2,005 and 2,113 dots) are exact with the
  rule. The battles and spell effects give A1 to coefficients and need the step at the same masked dKAx (x19: 135
  dots off without it, E62: 270). The earlier candidate, dKAx truncated toward zero, broke E19, E22, E62 and x19.
  Every measured state keeps its table in A1, so "no bank for coefficients" and "not the table's bank" cannot be told
  apart; the rule takes the first. Of the gate sets' 177 states with a coefficient table, x13 is the only one with
  dKAx != 0 and no coefficient bank; VDP2 alone is unchanged on all the others. `Vdp2Options::coef_needs_bank`;
  `vdpreplay --coef-every-dot` for comparisons.

## Features no frame uses (not built)

The survey (`tools/vdp_survey.py`) over 5,335 states (1,889 real-play states of S1 US/JP/debug and its mods, S2 T24/JP,
S3, the unified builds with the PD bank, and up to six states of each of the 664 `Work/runs` folders; 114 more were not
Beetle states) finds none of these, which are not built: mosaic on a displayed screen, RBG1, vertical cell scroll,
hi-res (640/704) or 352-dot modes, interlace or double interlace, 8-bit or rotation VDP1 frame buffers, sprite types
8-15, the rotation parameter window (RPMD 3), screen-over modes 1 and 3, coefficient tables in colour RAM or with line
colour data, gradation. Built from the manuals but met by no frame either: VDP2 shadow, the sprite window, special
priority. Two states set the mosaic, shadow and sprite-window registers with no screen on (not game frames; garbage
command lists). Counts per group: `Work/sf3pc/rpolish/survey`.

## Results (Beetle as reference)

`Work/sf3pc/vdp_ref/batch/results.md` (the 65 test states) and `Work/sf3pc/vdp_ref2/holdout/results.md` (23 states
not used in fitting). VDP1 framebuffer equal on 59 of 65 and 20 of 23, full frame on 60 and 20; without the
`--pick-vram-split` / `--pick-vram-cmd` oracles, 42 and 14. Every remaining difference is the snapshot's timing (VRAM
rewritten while the emulator's VDP1 drew, a buffer drawn before the state, a list the emulator had not finished),
listed per state in `Work/sf3pc/vdp_ref2_report.md`. Round 3 (`Work/sf3pc/rpolish_report.md`): the 69 spell effects,
VDP2 alone equal on 69, VDP1 on 61 (the other 8: commands whose words differ between the VRAM copies, rewritten while
drawn); 36 further states, VDP2 alone equal on 35 (one S2 field frame: 1,681 rotation-screen dots one texel off, see
the report), VDP1 on 31 (timing). P5 close (`Work/sf3pc/p5close_report.md`): that field frame is exact with the
coefficient rule above (VDP2 alone 36 of 36). Two more effect captures with VDP1 apart from the P5 media run are the
snapshot's timing too, with what the game rewrote while VDP1 drew found per command: E06 (Blaze level 2), two
commands drawing a texture the game was rewriting (one with rows 39-43 already new, a later one with all of its new
texture): 1,646 dots to 47 without any other oracle, the 47 all in the one texture row being written as VDP1 read it;
E25, three commands drawn with their Gouraud tables of the frame before: 41 dots (with the oracles) to 0.
