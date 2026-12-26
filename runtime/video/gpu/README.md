# GPU renderer

The Saturn's video hardware on the GPU through SDL3's GPU API (D3D12 or Vulkan; Metal later): a `VdpSnapshot`
(`../ref/vdp_snapshot.h`) in, a composed frame out, at 1x equal dot for dot to the CPU reference (`../ref/`), and at
2x-8x internal resolution with the output scaling, filters and CRT look of the v1 enhancements.

| File | |
|---|---|
| `gpu_renderer.*` | device, pipelines, buffers, one frame's uploads and compute passes, readbacks, the output pass |
| `vdp1_setup.*` | CPU: the command list walked (jumps, clipping, local coordinates) into one record per drawing command at the internal resolution; tile binning; the lines that need the end-code pass |
| `vdp2_setup.*` | CPU: registers decoded into frame constants; per-line parameters (scroll and line scroll, line windows, back screen, line colour, rotation per line) |
| `gpu_shared.h` | the record and parameter layouts, shared by C++ and HLSL |
| `shaders/vdp1_rules.hlsli` | **every VDP1 drawing rule taken from the reference**, in one place |
| `shaders/vdp1_common.hlsli`, `vdp1_lines.hlsl`, `vdp1_ec.hlsl`, `vdp1_fill.hlsl`, `vdp1_raster.hlsl` | VDP1 compute passes |
| `shaders/vdp2_common.hlsli`, `vdp2_prep.hlsl`, `vdp2_compose.hlsl` | VDP2: the shared per-dot functions, the 1x pre-pass above 1x, the composition per output dot |
| `shaders/present.hlsl` | output pass: scaling viewport, filters, CRT, mesh blend, the film scaler (a bicubic over one rectangle of the 1x frame: `PresentOptions::film`, `film_rect`; `vdpview --shot film=1,fx0=..,fy0=..,fx1=..,fy1=..,bench=N`) |
| `gpu_selftest.*` | the check of the renderer the game runs before its window shows (a test frame, GPU against CPU; the R9 hotfix, R10) |
| `gpucmp.cpp` | `vdpgpu`: GPU against CPU on snapshots (the gate), synthetic lists, timings, pictures |
| `viewer.cpp` | `vdpview`: an SDL3 window over snapshots with the options switched live; screenshots |
| `build.py` | DXC (HLSL to DXIL and SPIR-V, embedded) and clang++ |

## Build and run

    python -I runtime/video/gpu/build.py                 # Work/sf3pc/gpu/bin: vdpgpu.exe, vdpview.exe, SDL3.dll
    vdpgpu --dir Work/sf3pc/vdp_ref/batch/snaps --pick-vram --pick-fb --pick-vram-split --pick-vram-cmd [--driver vulkan]
    vdpgpu SNAP.vdps --fuzz 200                          # synthetic VDP1 lists (labelled fuzz_N)
    vdpgpu --selftest [--scales 1,2,4,8]                 # the game's check before its window (gpu_selftest.cpp)
    vdpgpu SNAP.vdps --time 20 --scales 2,4,8 --out DIR  # timings at 1x/4x/8x, pictures
    vdpview SNAP.vdps...                                 # keys: 1-8, S, F, C, [ ], M, T, Left/Right, P

Toolchain: llvm-mingw clang, SDL3 3.4.20, DXC 1.9.2609 (`Toolchain/dxc-1.9.2609`); the shaders are compiled at build
time and embedded, so the programs need only `SDL3.dll`. Snapshots, pictures and screenshots hold the game's
graphics and stay under `Work/sf3pc`.

## One frame

1. CPU (about 0.1-0.6 ms): `vdp2_setup` and `vdp1_setup`; one upload: of VDP1 VRAM, VDP2 VRAM and colour RAM (Saturn
   byte order, read in the shaders through byte-swapping loads) only the 4 KB pages that changed since the last frame
   (`GpuRenderer::partial_uploads`; the buffers keep the rest, as the callers wait for each frame's fence), and the
   frame's own data whole: the command records, tile lists, line bases, frame constants and line parameters.
2. VDP1 scan lines (compute, `vdp1_lines.hlsl`): every line of every record set up once (edge points, texel row,
   Gouraud at the ends), one thread per line; the next passes read these records.
3. VDP1 end codes (compute, only when a texture holds end codes): one thread per scan line finds the first dot not
   drawn (the second distinct end-code texel), by texel columns on lines that enlarge, dot by dot on lines that shrink.
4. VDP1: tiles no command reaches get the erase value (`vdp1_fill.hlsl`, one thread per dot); the rasteriser runs one
   workgroup of 256 threads per 16 x 16 tile that has commands (the CPU lists them).
5. VDP2 above 1x without filtering: a pre-pass at 1x (`vdp2_prep.hlsl`) stores per 1x dot what all its output dots
   share: the dot of each scroll screen whose sample points all fall on one plane dot, and the rotation screen's
   position with its changes to the next dot and line.
6. VDP2 composition (compute): one thread per output dot into an RGBA8 texture.
7. Output pass (graphics): the texture into the target's viewport with the filter and CRT settings.

### VDP1: why tiles

VDP1 draws commands in list order, and half transparency, shadow and MSB-on read the dot below, so every dot must see
its writes in order. The rasteriser keeps the order per tile: each tile starts from the erase value and runs its
command list (binned by the CPU on the convex hull of each quad, in list order) through shared memory, so no command's
dots cross workgroups. Inside a command, one scan line never writes a dot twice (one step along the major axis per
dot; a gap-filling dot never lands on another dot of its line), so only different lines meet; the later line wins.
Per command and tile:

1. the command's lines are tested in chunks (one chunk per thread; the edge points move monotonically, so a chunk's box
   is the box of its first and last lines' ends), giving the range of lines that reach the tile;
2. one thread per line sets it up (edge points, texel row, Gouraud ends, the span of its dots inside the tile, the
   end-code limit) into shared memory;
3. one thread per dot (at most 18 per line) computes the position from the closed form of the Bresenham walk, the texel
   and the Gouraud value, and combines it with shared-memory atomics: replace-like modes take an atomic maximum of
   `(line + 1) << 16 | colour`, MSB-on a flag, shadow a count; half transparency takes colour and count, and a tile
   where two lines of the command meet on a dot redoes the command line by line;
4. each thread resolves its dots.

Dots run in parallel rather than one line per thread because each dot waits on a VRAM read (the per-line version was
1.6x slower at 8x). Binning plus a global ordered resolve was the alternative; it needs a sort or per-dot lists of
writes, where the tiles need nothing beyond shared memory. 32 x 32 tiles were measured slower (8.6 against 7.9 ms at
8x).

### VDP2

Ported from the reference's `compose()`: the per-line work runs on the CPU, the shader works per dot (cells and
bitmaps, rotation with coefficient tables and parameter switching, sprite types, priorities, colour calculation,
extended and line colour, shadow, colour offset, windows incl. the sprite window, the VRAM banks the rotation screen
takes from the normal ones). The rotation screen's 16.16 products need more than 32 bits; the shader carries them as
two words (no 64-bit shader types are required by SDL's D3D12 or Vulkan devices). The three highest layers of a dot are
chosen with fixed indices only: indexing the six-layer array with a loop variable made both drivers keep it in local
memory, which was most of the composition's cost above 1x (2.6 of 3.8 ms at 8x on an almost empty frame).

## Above 1x

- VDP1 draws into an S-times larger framebuffer with the same walking rules. Axis-aligned rectangles (sprites,
  windows, bars, one-dot lines) cover the scaled blocks of all the dots they covered, so tiles meet and texels stay
  whole; other quads (3D geometry) keep their vertices at their dots' block centres, so meshes keep their shared edges
  and slivers stay as thin as their geometry. Texel columns and rows step by dot centres; Gouraud and high-speed shrink
  follow the same rules at the larger size; line commands are drawn S dots thick; mesh keeps the 1x dot pattern.
- VDP2 samples each output dot at its centre inside the 1x dot (the hardware samples at the 1x dot's left edge), so
  the scroll screens and the rotation plane gain detail and stay aligned with the VDP1 layer; windows, line parameters
  and the back screen stay per 1x dot and line.
- Options: bilinear texture filtering (VDP1's RGB textures; the scroll screens' colours at equal priority); mesh drawn
  as transparency (the frame composed twice, mesh on the even and on the odd 1x dots, averaged in the output pass);
  output scaling integer/fit (4:3)/stretch; filters sharp pixels, sharp bilinear (whole texels, one output dot of blend
  at their edges), smooth; a CRT look (scanlines by the 1x line, an aperture mask, gamma) with a strength.

## Timings (26 Nov 2026, RTX 3060 Ti)

Median over the 65 test states of each state's best of 15 frames (CPU setup, upload, passes, submit to fence), ms:

| | 1x | 2x | 4x | 8x | 8x worst state |
|---|---|---|---|---|---|
| Vulkan | 0.42 | 0.68 | 1.20 | 3.28 | 4.83 |
| D3D12 | 0.51 | 0.76 | 1.34 | 3.85 | 5.92 |

The first round measured 0.54 / 1.93 / 6.29 ms (Vulkan) and 0.62 / 1.78 / 5.29 ms (D3D12) at 1x / 4x / 8x. The shared
scan lines, the separate fill of empty tiles, the VDP2 pre-pass and the composition's fixed indices made the
difference (`Work/sf3pc/rpolish_report.md`).

## Exactness

`vdpgpu` runs both renderers on the same inputs (the replay's test oracles choose them, as `vdpreplay` does) and
compares the VDP1 framebuffer (all 512 x 256 dots), VDP2 alone (the GPU composing the CPU's framebuffer) and the full
frame. `vdp1_rules.hlsli` follows `../ref/README.md`, "VDP1 rules as measured"; when the reference changes, the gate
shows it. Debugging hooks (environment variables): `VDPGPU_DEBUG` 1/2 put the last writer's record or line + 1 in a
dot's upper 16 bits, 3/4 replace colours by Gouraud or texel coordinates; `VDPGPU_PROBE=x,y;...` prints dots;
`VDPGPU_SKIP` 1/2/4 skip VDP1, VDP2 or the end-code pass (timing); `VDPGPU_DUMP_EC=prefix` writes the end-code table.

## SG4c: the 24-bit plane, perspective mapping, HD textures

Float polygons (`shaders/vdp1_fquad.hlsli`) can map perspective-correct (`F_PERSP`), write full-precision colour to a second buffer beside the
framebuffer (`fb24`, read by `vdp2_compose.hlsl`; `PL_*` in gpu_shared.h) and sample HD images from a pixel pool (`GpuRenderer::hd_acquire`).
All off unless `RenderOptions::persp / color24 / hd_fetch` are set. SDL's D3D12 allows 8 read-only storage buffers a shader: the rasteriser
is at 8 (tile list after the ranges, HD table at the start of the pool). docs/SGL_PATH.md 9.9.

## SG4d: HD images for the exact path, LRU pool

`RenderOptions::hd_cmd` (with `hd_fetch`; no float polygons needed) gives the host texture id of each textured exact-path command while
`vdp1_setup` makes the records (`Vdp1SetupOptions::cmd_hd`); the record's `XQ_HD` word (`C_THICK`) holds the pool slot. In
`vdp1_raster.hlsl` a command with a slot runs its lines a second time (`hd_item`): the dot that won its framebuffer dot (replace, half
transparency with no second hit) keeps its HD colour in `thd`, which `resolve` hands to `plane_dot`; the order-dependent half-transparency
path (`seq_line`) takes it directly. `exact_hd` (vdp1_fquad.hlsli) samples at the dot's continuous texel position, kept inside the texel the
original picks unless the texture filter is on. The original texel still decides drawing and the 16-bit word; alpha 0 leaves the original
colour. The pool drops least recently used images when full (`hd_evict_one`, `hd_alloc`: first-fit free spans, merged); images used by the frame
being made are never dropped (`HdStats::evicted`, `pool_full` when nothing else can go). docs/SGL_PATH.md 9.11.

## hdstream: images that are not ready, and the frame's upload budget

`HdFetch` (RenderOptions::hd_fetch) now returns an int: 1 = the image is in `out`, 0 = the pack has none (remembered in `hd_none`), -1 = not
decoded yet. On -1 `hd_acquire` returns 0 for that draw (the original texture) and asks again in a later frame; it does not remember it as
"none" (`HdStats::pending`). `GpuRenderer::hd_upload_budget_mb` (0 = no limit, the default) caps the MB of new images copied into the pool
in one frame; images past it wait for the next frame. `HdStats::acquire_us` / `fetch_us` are the time in `hd_acquire` and in the callback.
The decoding itself is the pack's (runtime/video/hd/hdpack.*: worker threads). docs/SGL_PATH.md 9.12.

## hdmip: mip levels for HD images

`HdTexture::levels` (hd::HdImage::levels) says how many levels `rgba` holds: level 0 (w x h), then each level ceil(half) a side down to 1 x 1 (`hd::mip_dim`,
`mip_build`, built by the pack's decoding thread when `[video] hd_mipmaps = 1`; images of a scale below 2 get none). `hd_acquire` counts the whole chain in the pool
(`words`) and writes `scale | levels << 8` into the table's fourth word. In the shader `fq_hd(slot, filt, sf, tf, fp, bound)` takes `fp`, how many ORIGINAL texels one
internal dot spans (0: no mips): the float path (`fq_dot`) gets it from the map's (s, t) one dot to the right and one down (the same function, persp or bilinear),
the exact path (`exact_hd`, K_QUAD only) from `texw / (dots on the line)` and `texh / (lines)`. The level is `log2(fp * scale)` (HD pixels a dot spans), clamped to the chain,
and the two levels around it are blended (each sampled as level 0: nearest, or the opaque pixels' bilinear blend). `bound` (the exact path without the texture filter, or with
the 1x column mapping: the sample must stay in the texel the original picks, F_TEX1X) stops the level at `log2(scale)`, where one pixel is the whole texel (power-of-two scales;
other scales get level 0 there). A level's block with no opaque pixel is clear and the dot keeps its original colour, as at level 0. Level 0 alone (no chain, `fp` 0 or
`lod <= 0`) is the old code path. docs/SGL_PATH.md 9.15.

## seamfix: cracks between quads above 1x, and the Nx check

**The artifact.** In the exact path above 1x a quad that is not a rectangle (3D geometry as distorted sprites) has its vertices at the block
centres, `v * S + (S - 1) / 2`, and every scan line is one dot thick. Two quads whose shared edges lie a dot apart at 1x (the edge of one at row
y, the edge of the other at y + 1: they touch) lie S - 1 dots apart at Nx: a crack through which whatever is drawn below shows (in
`44_S3jp_eki_no_Jashinguu_Japan_state`: the lower edge of command 448 and the upper edge of command 454 under the crates; dotted at 2x, solid
at 4x and 8x, black with texture filtering). Nothing caught it: the gate compares at 1x only.

**The fix** (`F_EDGEFAT`, `vdp1_setup.cpp` `Builder::quad`, `vdp1_common.hlsli` `line_setup`): an opaque (replace-like) non-rectangular quad above 1x
gets `S / 2` more lines after its own, copies of its first and its last scan line moved outward (away from the other edge) along the minor
axis, so each edge covers its whole block of 1x dots as at 1x (outward only: copies moved inward overwrote the interior with the edge's texel
row). The bounding box and the tile binning grow by S. Half transparency, shadow and MSB-on quads, rectangles and the 1x path are unchanged
(1x: GPU = CPU 65 of 65). Environment `VDPGPU_EDGEFAT=0` turns it off (for comparisons).

**The Nx check** (`vdpgpu --nx [--nx-thresh T] [--scales 2,4] [--out DIR]`): per snapshot and scale it renders the VDP1 framebuffer at 1x and
at Nx, box-reduces the Nx one to 1x and counts the 1x dots whose value (3 channels of 5 bits, x 8) lies outside the range over the 3 x 3 dots
around it in the 1x framebuffer by more than T (default 16). An edge that moved by a dot or was drawn finer blends colours that are all in the
neighbourhood; a crack that shows the layer below, or a stray dot of a colour the 1x frame has nowhere near, is not. VDP2 is left out (its
Nx detail is the point). One line per snapshot and scale: `NX,name,scale,odd dots,dots`; with `--out` a picture `NAME_nxS.png` marks them in red.
`python -I tools/nxsummary.py before.csv after.csv` totals them per scale and lists the worst. The count is not zero on a correct picture
(finer geometry: arrows, rotated sprites, text at its own angle; texture rows and columns the 1x shrink skips and Nx keeps): read it as a
number to compare before and after a change, and look at the marked dots.

## nxfix2: side edges, the 1x quad's lines, and the 1x dot's texel (Nx above 1x)

The rule the exact path follows above 1x: **the Nx picture has what the 1x picture has, only finer, and nothing the 1x picture does not have.**
`vdpgpu --nx` (above) measures it. Three artifacts seamfix left are fixed (all above 1x only; 1x is untouched, GPU = CPU 65 of 65):

| What | Flag, switch | Where |
|---|---|---|
| Side edges: the cracks at building corners and walls, on the ends of the scan lines (the same crack as seamfix's, across the lines) | `F_SIDEFAT`, `VDPGPU_SIDEFAT=0` | `vdp1_common.hlsli` `line_setup` (`Line::ext`), `walk_dot` / `walk_range` (dots J = j + e0), `vdp1_setup.cpp` `quad` |
| Dotted sloped edges and texture rows along them: the Nx lines ran along the ideal edge while the 1x lines run between end points rounded to whole dots (up to half a dot off, a whole dot in the middle of a long line) | `F_SNAP`, `VDPGPU_SNAP1X=0` | `line_setup` |
| Texture rows and columns the 1x picture skips (a 64 x 7 bar drawn 6 rows high skips a row at 1x; at 4x its bright row showed) | `F_TEX1X`, `VDPGPU_TEX1X=0` (`=2`: also enlarged textures) | `line_setup`, `dot_column`, `exact_hd` |

**Side edges.** An opaque non-rectangular quad's scan lines are extended along their own axis to the ends of the 1x blocks their end points lie in (a quad's
vertex sits `(S - 1) / 2` dots into its block: the start gets that many extra dots, the end the rest of the block; the other way round on a line that runs toward
smaller coordinates). The extra dots continue the same line (`k(j + amaj) = k(j) + amin`, so `walk_dot` works for dots before the first), the dot count `w.n` includes
them, and texture columns, the Gouraud ramp and the filter position use the extended line (a 1:1 distorted sprite now has whole texels, as a rectangle does). A line's record
(`LN_EXT`, `LN_C1`) carries the two extensions; the tile binning and `line_reaches` / `chunk_reaches` reach S dots further.

**1x end points (`F_SNAP`).** A non-rectangular quad's Nx line `S * i1 + r` runs between the points `r / S` of the way from the 1x lines `i1` and `i1 + 1`
end points (each at its 1x dot's centre), computed with the 1x edge rule (`quad_edge` on the quad's 1x vertices, recovered by `fdiv(v, S)`). The finer lines pass
through the dots the 1x lines pass through.

**Texel of the 1x dot (`F_TEX1X`).** When the 1x quad shrinks a texture (more texels than dots across a row or column), an Nx dot takes the texel its 1x dot takes:
the row from the 1x line `i1` it lies in (`(ib + (S - 1) / 2) / S`, rectangles `ib / S`), `texh > n1 + 1`: `vdp1_step(i1, n1, texh)`; the column from the 1x dot index
along the 1x line (`dot_column`: the 1x line's major-axis coordinate and steps in `LN_C1`, flags in `LN_EXT` bits 8-10), clamped to the line. Enlarged textures keep the
dot-centre rule (whole texels at Nx); `VDPGPU_TEX1X=2` makes them follow the 1x dot too (the picture then has the 1x picture's texel steps at S times the dots). The
end-code pass scans by dots when the column mapping is on (its columns can skip). HD images (`exact_hd`): the sample runs across the picked texel as the sub-dot runs
across its 1x dot (rows through `Line::tc`), so it stays inside the texel the original picks. Texture filtering (RGB textures with `tex=1`) is not changed: its position is
continuous, so the picture stays smooth.

The check also got `--nx-fb` (with `--nx --out`: `NAME_fb1x.png`, `NAME_fbNx.png`, the VDP1 framebuffers) and `VDPGPU_NXPROBE=x0,x1,y0,y1` (with `VDPGPU_DEBUG=1`: the Nx dots' values and
writer records). Numbers and crops: docs/SGL_PATH.md 9.14.

## r23: 2D and 3D told apart (texture filtering, the 1x texel rule)

`VdpSnapshot::cmd_cls` (one byte per list slot: `CMD_FROM_SGL3D` for the records SGL's slave made for an object, `CMD_FROM_2D` for every other
command, 0 unknown) is filled by the window from the SGL tap's scene list (`scene::ExactList::cls`, `enh::List::cls`). `vdp1_setup` uses it per
command: texture filtering (`F_FILTER`) is not set on a 2D command, and the 1x texel rule above 1x (`F_TEX1X`, nxfix2) is not set on a 3D one, so walls,
floors and models sample finely while windows, the HUD and sprites keep the Saturn's texels. VDP2: `vdp2_filter_layers` gives the layers texture
filtering applies to (NBG0 and RBG0; bit n of `Q.filter`), the cell layers' windows and text stay sharp. No classes (a Beetle snapshot, a frame without a
scene list): the command is drawn as before r23. Test hooks: `VDPGPU_CLS=0` ignores the classes, `VDPGPU_FLT=<hex>` sets the filtered VDP2 layers
(`1F` = all, as before r23); `vdpgpu` reads `NAME.cls` beside `NAME.vdps` (sf3pc's `--dump-frames`). docs/SGL_PATH.md 9.17.

## rawbuf: every storage buffer raw (26 Dec 2026)

A player's AMD card (Radeon RX 7800 XT, D3D12, R9's defaults) showed a black picture while the sound and the Esc menu worked.
The same card drew the right picture with `[video] driver = vulkan`. SDL 3.4's D3D12 back end makes each storage buffer view a
raw one (`R32_TYPELESS`, the RAW flag, no structure stride), and 17 of the shaders' 20 storage buffers were declared
`StructuredBuffer<uint>` / `RWStructuredBuffer<uint>` (only `vram1`, `vram2` and `cram` were raw): a structured declaration
over a raw view is left undefined by D3D12. That is the likely cause of the black picture, not a shown one: the developer's
NVIDIA card took the shader's stride, and the fixed D3D12 path has not yet been run on an AMD card.

- Every storage buffer is a `ByteAddressBuffer` / `RWByteAddressBuffer`, read and written word by word through `LDW(b, i)` /
  `STW(b, i, v)` (`gpu_shared.h`: the word index times 4). In SPIR-V both declarations are the same storage buffer. The C++
  side is unchanged. The atomic operations are on group-shared arrays only, so none changed.
- `build.py` reads the resource table of every DXIL it compiles (`dxc -dumpbin`, `dxil_buffers` / `raw_check`): a buffer
  (r/o or r/w) that is not a byte-address one stops the build (vdpgpu's and the game's), so a structured buffer can't come
  back. On R9's shaders it stops all six compute shaders; on these it passes.
- The erase fill (`vdp1_fill.hlsl`) dispatched one row of ceil(dots / 64) groups: 71,680 at 8x, 85,248 at 6x with the
  widescreen's sides, past the 65,535 a dimension D3D12 allows (more is undefined). Now a grid: ceil(area_w / 64) groups
  across, one row of groups per frame-buffer row (at most 74 x 2,048). The rasteriser's one group per tile stays below
  38,000 (16-dot tiles, 8x with the sides).
- The HD pixel pool is one raw view of 32-bit words; D3D12 allows 2^27 elements a view, so `[video] hd_pool_mb` is capped at
  512 (it was 2,048).
- Also read for what one card forgives and another does not, and found right: group-shared memory written before it is
  read and between barriers in uniform control flow (`vdp1_raster.hlsl`), every local and out parameter set on every path,
  every buffer index inside what the C++ side allocates, no wave intrinsics (AMD may run 64 lanes), no shift of 32 or more,
  no integer division by zero.
- Checked: the GPU = CPU gate at 1x on 199 snapshots (the 65 test states and three battle sets of R9) on D3D12 and on Vulkan,
  all equal; the pictures at 1x, 4x and 8x byte for byte the same as R9's renderer on both drivers (597 a driver).

### The check before the window (the R9 hotfix, R10)

`gpu_selftest.*`: a test frame made in code (not a state the game made; VDP1 a polygon, a Gouraud polygon, a line, a
polyline, an RGB sprite at its own size and scaled 2x, a palette sprite, the erase window over the left half; VDP2 the back
screen and an RGB bitmap on NBG0 under the sprites) drawn by the GPU and by the CPU reference. At 1x the frame buffer and the
picture must be equal dot for dot; at the internal resolution set, the middle of every 1x dot whose 3 x 3 neighbours have
its colour (the edges fall between 1x dots; this covers the passes only used above 1x).

- The driver tried first: the one set (`[video] driver`, `--driver`: the command line over the ini), always. With none
  set, by the card's maker, read from DXGI before any device is made (`runtime/app/gpu_vendor.cpp`: the adapter SDL's
  Direct3D 12 back end takes, its PCI vendor id): an NVIDIA card (0x10DE) Direct3D 12 first, any other card, or a maker
  that can't be read, Vulkan first. The player's AMD card drew a black picture on Direct3D 12 and the right one on Vulkan,
  and the fixed Direct3D 12 path has not been seen on another maker's card yet; when it has, one default can come back.
- The game (`runtime/app/frontend.cpp` `gpu_open`) runs the check before the window shows. A driver that does not start,
  or draws the frame wrong, is left for that run and the other one taken when it draws the frame right; when neither does,
  the first that started is kept and a message box says so in plain words, naming the card (the game then starts, so the
  Esc menu can set the other driver); when none starts, an error box names the card and the start ends. The log names
  the card's maker and the order, the card (`sf3pc: graphics card ...`, with SDL's driver name and version), each check's
  result and time, and the driver taken and why; the setting is not changed.
- The Esc menu's Display page: Graphics Driver (Automatic, Direct3D 12, Vulkan; from the next start; the driver in use in
  brackets when it is not the one set).
- `sf3pc64 --gpu-check [--driver D] [--scale N] [--config FILE]`: the same choice and check, then exit (no disc, no window):
  0 the first driver drew the frame right, 4 the other was taken, 5 neither drew it right (the first kept), 1 none started;
  the box a start would show is printed. Test switches: `--gpu-check-fail D[,D]` (the check reports those drivers' frames
  wrong), `--gpu-vendor-test HEX|none` (the maker as if DXGI gave that vendor id), `--gpu-no-start D[,D]` (those drivers
  fail to start, as a missing one does).
- `vdpgpu --selftest [--scales 1,2,4,8] [--driver D] [--out DIR]`: the check alone, with its pictures.
