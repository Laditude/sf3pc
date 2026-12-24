# The SGL-level 3D path

The design for taking the game's 3D before it becomes VDP1 commands, so the PC's 3D is not bound by VDP1's memory,
SGL's caps or the Saturn's 320-dot, 30-frame picture. The capture spike that proves the hand-over is section 6
(27 Nov 2026, branch `sgl-path`; `p0/src/sglcap.cpp`, `tools/sgl_capture.py`, `Work/sf3pc/sgl/`); phases SG1 (the
stream tap and scene list) and SG2 (the exact back end, gate E0) are built, section 9. The owner's
priority (DECISIONS.md, round 3): "the quicker we can get to non-saturn restricted architecture, the better. Taking
incremental steps might be wasting time when that's the end goal, unless they're necessary for learning." So every
phase below builds the end architecture; the one step that is not an enhancement (the exact back end, section 4) is
the proof harness and stays as the Base renderer.

## 1. What binds today

The renderer draws from copies of VDP1 and VDP2 memory (ARCHITECTURE.md "Renderer"). Resolution, filters and the CRT
look go past the Saturn; the 3D's content does not (`Work/sf3pc/limits_review.md`):

| Limit | Where it sits (measured in 1ST's set-up, S3) |
|---|---|
| 1,500 polygons and sprites a frame | the polygon limit in GBR+136 (from 1ST's 0x06010152 = 1,500), counted by every builder (SGL_RESERVE, sgl_cmd_queue_obj); the slave's record buffer (0x060D0E98-0x060EB627, two frames of 1,506 records of 36 bytes) and the SCU DMA table (0x060CC000, 1,506 entries) |
| 512 points an object | the vertex limit in GBR+136 (0x06010150 = 512), tested per object by sgl_cmd_queue_obj; the slave's vertex buffer (0x060EB628-0x060ED627, 16 bytes a point) |
| VDP1's 512 KB | commands (32 bytes each from 0x25C00060) and textures (1ST's heap 0x25C0C300-0x25C7CFFF, about 460 KB) and the Gouraud tables (0x25C7F800, 0x25C7FF00) share it; CMDSRCA addresses it in 8-byte units |
| Depth order | a 16-bit key per record (z less the near distance, the focal >> n with n from type 52; its top 16 bits, at most 0x3FFF), sorted through 128 x 256 buckets: painter's order, no depth buffer |
| The picture | 320 (or 352) dots, the 3D projected to integer dots, affine texture mapping (VDP1's quads), Gouraud in 5 bits a channel, 30 pictures a second (SGL's frame period 2) |

A combat defender over 512 polygons crashes (measured 13 Nov); which of the buffers above (or X014's own tables) it
overruns is not re-measured here.

## 2. The 3D pipeline today

```
game C   X006 map (blocks, quads, scenery), X005 field objects and characters, X014 combat models, X022 actors,
         X003 windows and text, EFFECT.BIN blocks, scenes; X014/X044/EFFECT's Gouraud lighting (sgl_gour_*, 1ST)
   |     matrix stack (GBR+28, 48 bytes a matrix, depth GBR+32 <= 40; push/pop kept SH-2 0x06015620/0x06015650),
   |     camera (sgl_look_at), light through the camera (sgl_cmd_origin)
   v
1ST's builders (C)  -->  the command stream (GBR+72, buffer from *0x0602149C), MINIT per command   <== THE HAND-OVER
   v
slave dispatcher (kept SH-2, 0x060157E4): type & 124 picks a handler (table 0x06015854)
   v     36-byte records: a VDP1 command with its depth key in the unused last halfword, a link
   v     slave's records from GBR+52 upward, master's (type 40) from GBR+48 downward; pushed on 128 buckets (GBR+56)
type 4 at the frame's end: 128 x 256 radix sort, the SCU DMA table (+8 = each record), SGL's user clip and local
   v     coordinates (0x25C00020, 0x25C00040), 1ST's backdrop record (0x06015BAC) first when GBR+0xB0 bit 7
V-blank-out: SCU DMA level 1, indirect: 32 bytes per record to VDP1 0x25C00060 + 32 k
   v
VDP1 (CPU reference / GPU) --> frame buffer (16-bit dots: colour code or RGB, priority and colour-calculation bits)
   v
VDP2: NBG0-3, RBG0 and the sprite layer by priority, colour calculation, windows (incl. the sprite window), colour offset
```

### 2.1 The stream's commands

The lengths are the dispatcher's own (the spike's trace, section 6). "Complete" means the command and the data it
names are enough to draw it again.

| Type | Builder (1ST C) | Words | The slave | Complete? |
|---|---|---|---|---|
| 20 | sgl_cmd_queue_obj | 18: point count, points, polygon count, polygons, attributes, the 3x4 matrix | transforms the points (MAC.L 16.16), projects them (the divider: focal / z), tests the window, the plane rule (single / dual), the attribute's sort mode, lighting (the sort byte's light flag: the normal against the type 36 light into the Gouraud ramp), the texture (attribute's texno into SGL's texture table, GBR+60), one record per visible polygon | Yes: SGL's object data (16.16 points; polygons = normal + 4 point numbers; attributes = plane flag, sort byte, texture number, draw mode (CMDPMOD), colour (CMDCOLR), Gouraud table, direction) and the matrix copied into the command; the state below |
| 24, 28 | sgl_cmd_polygon, sgl_cmd_sprite | 9 / 7: texture halfwords, depth, screen x, y, scale (projected by the master), turn (24) | a scaled sprite record | Yes in screen space; the view position follows from x, y, depth and the focal |
| 40 | sgl_cmd_dma, sgl_cmd_quad | 4: record pointer, count, a word the handler skips | links the master's ready records (a VDP1 command at a depth), from the pointer downward by 36 | Yes: screen-space 2D (windows, text, field characters, shadows, distorted sprites) |
| 12 | sgl_queue_cmd12(_div) | 2 | the projection's focal (GBR+108) | state |
| 36 | sgl_cmd_origin | 4 | the light (GBR+88..96), made through the camera | state |
| 52 | sgl_slave_mode_set | 2 | the depth key's shift (GBR+173) | state |
| 8, 16 | sgl_screen_init; the PD's X1ILLUST writes 16 itself | 2 / 7 | the screen mode: window, centre, the Gouraud ramp at 0x25C7FF00, the DMA table's slots | state |
| 44, 56, 60, 64, 68 | sgl_frame_synch, sgl_cmd_word* | 1-2 | 44: the frame's start (the record cursor to the other half of the buffer, GBR+169 cleared, group 0); 56: the bucket group (0 the upper 128 buckets, 1 the lower; GBR+169 bit 0) with its focal, depth shift and polygon limit; 60-68: words | state |
| 48 | sgl_slave_call | 3 | runs a function on the slave (the cache purge 0x06016F42, X006's mark 0x06044E38, 1ST's 0x06011188) | no drawing seen (section 6) |
| 4 | sgl_frame_synch | 1 | the frame's end (above) | the order rule |
| 0, 32 | | 1 / ? | nothing / not seen | |

The stream is written only by 1ST's builders, plus one direct writer: the PD's X1ILLUST (type 16). The player's
1ST.BIN supplies the dispatcher; the PC runs it in the SH-2 interpreter at each MINIT (`p0/src/slave.cpp`), about 62,000
instructions per V-blank in a battle (2.48 G over 40,000 V-blanks).

### 2.2 Completeness per object

| Needed to draw again | Where it is |
|---|---|
| Mesh | the object data in work RAM (model files, X006's built blocks, effect objects with animated points): points, polygons with normals, attributes |
| Transform | the command's 3x4 model-view matrix (16.16), taken when the object was submitted |
| Projection | type 12's focal; the screen window and centre (type 8 / 16, the table at 0x060FFEFC); the depth key's offset and shift (GBR+104, type 52) |
| Lights | type 36 (one directional light per object, through the camera); real-time Gouraud models (X014, X044, EFFECT block 2's copy) write per-vertex colours into VDP1's Gouraud tables themselves (sgl_gour_*, 1ST C) |
| Material, texture source | the attribute: CMDPMOD, CMDCOLR, gstb, dir; texno -> SGL's texture table (GBR+60: size, CG address in VDP1 VRAM); the texels and colour tables in VDP1 VRAM, uploaded by 1ST's allocator and DMAs from model data |
| Colour calculation | CMDPMOD (half transparency, shadow, mesh, MSB, Gouraud), the dot's colour code (priority and ratio bits for VDP2's sprite types) |
| Sort | the depth key per record and the submission order (section 3.4) |

### 2.3 What does not go through the stream

- **VDP2's layers**: backgrounds, the cells X003 puts in VDP2 VRAM and its windows' shading spans (VDP2 windows), the
  sky, scroll and rotation planes. They stay as today (VDP2 snapshot, composed per dot). X003's window parts and text
  themselves are VDP1 sprites and come through the stream (type 40).
- **Two VDP1 commands per frame** (section 6): SGL's system clip (written once by sgl_screen_init) and 1ST's backdrop
  (a screen-sized scaled sprite in the dispatcher's own bytes at 0x06015BAC, its colour from 1ST's s1st_10724 in VDP1
  0x25C0BCF0), which type 4 puts first. Both are frame state for the scene list.
- **VDP1 VRAM data**: textures, colour tables, Gouraud tables (data the commands name, not commands).
- **The frame buffer's CPU use**: X007's park of work RAM in the buffers (the 1x shadow, ARCHITECTURE.md).

## 3. The hand-over

### 3.1 Where: the command stream

| Option | For | Against |
|---|---|---|
| **A. The stream at MINIT (chosen)** | Every builder and the one direct writer; typed, ordered, self-contained (the matrix is in the command); no game C changes; read by the platform where the slave is signalled today; the original slave keeps running beside it | Identity of the submitting object not in it; types 24/28 already projected |
| B. Hooks in 1ST's builders (PLATFORM_PC) | The same data plus the caller | Game C changes for no more than A gives; misses X1ILLUST's direct writer |
| C. The records / VDP1 list (today) | Exact by definition | Already screen space, integer, capped, sorted: Saturn-shaped |
| D. Each module's own object lists | Richest identity | Dozens of sites in X005, X006, X014, X022, the effects and scenes; no common form |

A, with two small B-style additions later from the game side where only the game knows (section 7): object ids for
interpolation and a PC view width for culling. The platform tells the submitting function from its own call ring
(the spike records it).

### 3.2 What the renderer receives per frame: the scene list

Built by the platform from the stream at each MINIT and closed at type 4; taken where the window's latch takes its
copy of VDP1 today (where VDP1 starts drawing) and shown when that copy would be (the next frame-buffer change), beside
that V-blank's VDP2 snapshot, so 3D and 2D keep their Saturn timing:

```c++
struct SceneFrame {
    u32 vblank, logic_frame;
    ScreenState screen;        // mode, window and centre (types 8/16, 0x060FFEFC), focal (12), depth offset/shift (52)
    LightState light;          // type 36; the Gouraud ramp (type 8's table)
    Backdrop backdrop;         // 1ST's backdrop sprite on/off and colour; SGL's clip and local-coordinate commands
    std::vector<Entry> entries;            // in submission order
    std::vector<StateChange> mid_list;     // clip / local changes type 4 inserts (GBR+169), at their keys
    VdpSnapshot vdp2;                      // VDP2 as today; VDP1 VRAM as today (texture source for exact mode)
};
struct Entry {
    u32 seq;                   // submission order: the sort's tie-break
    u8 kind;                   // OBJECT (20), SPRITE (24/28), PRIM2D (40)
    u32 submitter;             // the game function that submitted it (identity, interpolation)
    MeshRef mesh;              // OBJECT: the object data's address + content key -> the host mesh cache (points, normals, polygons, attributes)
    Mat34 modelview;           // OBJECT: as captured (16.16); float when used
    SpriteData sprite;         // SPRITE: screen x, y, depth, scale, turn, texture halfwords
    Vdp1Cmd prim[n];           // PRIM2D: the master's ready commands (screen space) and depth keys
    LightRef light;            // OBJECT: the light in force; real-time Gouraud: the Gouraud table range it uses
    Records exact;             // the original slave's records for this entry (exact mode, section 4)
};
struct Material {              // per polygon, from its attribute
    PlaneRule plane; SortMode sort; bool use_light;
    TexRef tex;                // section 3.3
    u16 pmod, colour, gouraud_table, dir;
};
struct TexRef { u32 vram; u16 w, h; u8 colour_mode; u16 clut_or_bank; u64 key; u32 host_id; };
```

Meshes are cached by address and content key; the key is re-checked when the platform sees a write over the model's
range (file loads and DMAs are already reported for residency) and, for models the game rewrites each frame (effect
objects, X006's blocks), hashed per frame (cost in section 6).

### 3.3 Textures past 512 KB

- **Exact mode** reads texels where VDP1 does: the record's CMDSRCA / CMDSIZE / CMDPMOD / CMDCOLR in the latched VRAM.
- **Enhanced mode** keys every texture by its content: the texel block (size and colour mode from the texture table
  and CMDPMOD) plus, for palette modes, the colour table's bytes, hashed when first seen and kept in a decoded GPU
  cache. The same key finds an HD replacement (a pack is keyed by content, so it survives the allocator moving
  textures between frames or scenes).
- **An upload registry**: every write into VDP1's texture heap (SCU and SH-2 DMA, 1ST's CPU copies) is recorded with
  its source (work RAM address, the resident file and offset where residency knows it), so a texture's identity can
  also be its source, and tools can name it.
- **Beyond the 512 KB**: new content refers to host textures by id. The texture table SGL indexes (GBR+60) gets PC
  entries that point at host ids (a marker in the CG address or a parallel PC table); the scene list resolves them; the
  original slave never sees them (such content is enhanced-only, as the extension region is for data). Large assets
  stay host-side, never inside the game's 32-bit space (limits_review.md's rule).

### 3.4 Draw order and priority, exactly

- **Inside VDP1.** Type 4's sort is: depth key (+30 of the record, 16 bits) descending, equal keys in submission
  order; SGL's clip and local-coordinate commands and 1ST's backdrop first; the clip changes type 4 inserts at their
  place. The spike checked this rule on every drawn command of 17 frames: no exception (section 6). The scene list
  keeps each primitive's key and its entry's seq, so any back end sorts the same way. In enhanced mode the key comes
  from the same rule on float depths (the attribute's sort mode: min, max, centre or "before"), so the layering the game
  relies on (2D at fixed depths over 3D, shadows, effect billboards) is kept; a depth buffer is an option for
  intersecting polygons, not the default.
- **Against VDP2.** VDP2 decides per dot from the sprite dot's own bits (priority and colour-calculation ratio by the
  sprite type, the MSB for shadow and the sprite window). So the 3D back ends write the same dot code VDP1 would (the
  palette code or RGB with its MSB, from CMDCOLR and the texel) into the sprite-layer target, plus extra channels the
  enhanced modes use (24-bit colour, coverage). VDP2's composition reads the target as it reads VDP1's frame buffer now.

### 3.5 VDP2 with the new 3D

The sprite layer is one input of VDP2's per-dot composition. The 3D path replaces what fills it (VDP1's frame buffer
at the internal resolution today) and nothing else: priorities, colour calculation, windows, the sprite window, colour
offset and line effects stay in the existing VDP2 code (CPU reference and GPU). Half transparency, shadow and MSB-on
are VDP1-side operations on the dots below; in the enhanced back end they are blends in the sort's order (a graphics
pipeline keeps primitive order for blending), within the sprite layer.

### 3.6 Widescreen: what the game side must do

- **3D**: the PC projects with the same focal over a wider window (Hor+). What the game culls never reaches the stream,
  so every cull against the 320/352 window must take a PC width: SGL's window (sgl_window_set, sgl_window_b: GBR+132,
  +140, +152; used by sgl_cmd_quad's test and the slave's clip), X006's view window and block radius tests, X005's
  on-screen tests for objects and characters, X014's and the effects' tests, the scenes' windows. The Saturn session's
  widescreen work already routes these through WIDE_W (OPT_WIDESCREEN_352) and the anamorphic camera (WIDE_X, off on
  PC: widescreen.h); the PC needs WIDE_W as a run-time value under PLATFORM_PC.
- **2D**: VDP1's 2D (type 40: windows, text, characters drawn in screen space by X003 and X005) and VDP2's layers stay
  centred at 4:3 unless placed otherwise; X003's elements can be anchored left / right by the game (its corners are
  made through one place, x003_wide_corners); VDP2 scroll planes show more of their maps where the map has content, a
  per-scene rule otherwise (extend, pillarbox).
- **Exact mode stays 4:3** (VDP1's frame buffer is 512 dots); widescreen is an enhanced-mode feature.

### 3.7 60 and 120 frames a second

The game's logic, stream and VDP1 picture stay at 30 a second. The renderer keeps the last two scene lists (A older, B newer) and draws the refreshes between B's arrival and the next
list's (t = 0, 0.5 at 60 Hz; 0.25 steps at 120 Hz) as the older list A moved t of the way to B, one game picture behind (33 ms); sections 9.18 to 9.21 say how it was built:

- entries are matched across the two frames by identity: submitter, mesh and, among look-alikes, the place after the camera's own move is taken out (the camera is one rigid view-space move that the map's
  blocks share, found by voting; 9.19); textured sprite commands by submitter, command, size, flips and their order and place on the screen;
- the camera moves as one piece (rotation as a quaternion, translation linearly); an object that moves by itself adds its own move (rotation as a quaternion, translation and scale linearly); a model whose points the game
  rewrites (the same object data and counts) interpolates its points too; sprites move corner by corner and in depth;
- the focal (a zoom) moves t of the way too, when it changes by less than a factor of 1.25 between the lists (9.21);
- a jump larger than a threshold keeps the entry with the camera alone; a camera cut (a window change, a focal change beyond the zoom limit, a camera move or turn beyond the limits, no camera in a scene of many objects) draws A as it is;
- the layers show the same game moment: A's VDP1 memory and scene list, and the VDP2 state of the V-blank as far behind as the pair is long, with the scroll planes' places (NBG scroll and line scroll, RBG0's rotation parameters and coefficients)
  t of the way from A's V-blank to B's (a plane that jumps keeps its own); entries with no partner and the 2D primitives that have none move with the camera or their group's common move;
  blocks of the map that enter the view in B are drawn before they are A, with B's records where A's VDP1 memory holds what they read (9.21).

Logic at 60 a second is not proposed (it changes the game's timing: the parity rule).

### 3.8 The original slave alongside

The slave's work is also state the master reads (GBR+68's read pointer that 1ST's loader waits on, the list-done flag
GBR+168 the V-blank-out tests before its DMA, GBR+164/166/169, the idle count 0x0601583C the load screen shows). So the
original slave keeps running at every signal in every mode (the interpreter now, item 6's C later), and the game's
logic sees exactly what it sees today; the scene list is built beside it, read-only. When PC-raised limits let the game
submit more than the Saturn's buffers hold (phase SG6), the platform passes the original slave only what fits (or item
6's C runs with PC-sized buffers), and the scene list gets everything.

## 4. Exact at 1x

Three gates, each kept in the nightly once it exists:

1. **E0, attribution (no item 6).** Every drawn VDP1 command belongs to one scene-list entry or to the frame state
   (system clip, backdrop, clip and local commands), and the entries' records in the sort's order are the drawn list,
   word for word. The spike shows it on 17 frames (section 6); production does it every frame cheaply: an observer at
   the dispatcher's loop (0x060157FC / 0x0601580C) notes the slave's record cursor (GBR+52) before and after each
   command, type 40's records are named by the command, and no store is traced. The exact back end then builds the VDP1
   list from the scene list (the attributed records in order, the state commands) and draws it with the existing
   rasterisers: the same pixels as today by construction, checked by comparing that list with the latched VRAM list
   and by the existing GPU = CPU gate. From here the renderer's input is the scene list, not VDP1 memory.
2. **E1, the exact consumer (item 6).** Item 6's C, compiled natively, makes the records from the scene list's inputs
   alone; they must equal the interpreter's records word for word every frame of the nightly's runs. Then the
   interpreter leaves the 3D path (the C also gives the slave's master-visible state).
3. **E2, enhanced at Saturn settings.** The enhanced front end with every enhancement off but float arithmetic: the
   same visible set and order as E1, vertices within one dot at 1x (the spike's re-projection: 8,937 of 8,968 polygons
   exact, 31 within one dot, from the capture alone), pixels differing only along edges and in texture sampling,
   reported, not gated. Each enhancement is then a switch over this.

## 5. Enhancements

In the order they unlock, each a switch, exact the default until the owner says otherwise:

1. **Precision**: float transforms and projection, sub-dot vertices at the internal resolution (no integer snapping),
   perspective-correct texture mapping (each vertex's w from the transform; a quad's texture map split along the
   diagonal for planar polygons, VDP1-style bilinear mapping kept for 2D distorted sprites), higher-precision Gouraud
   (float shading from the polygon normals and the light for lit polygons; sgl_gour's inputs for the real-time
   models), 24-bit colour into the sprite layer.
2. **Limits**: textures past 512 KB (section 3.3); PC-raised polygon and point limits in 1ST's builders (game C,
   PLATFORM_PC), the scene list taking all and the original slave what fits (section 3.8); float depth keys.
3. **Widescreen** (section 3.6).
4. **60 / 120 frames a second** (section 3.7).
5. **HD texture packs** (content keys), texture filtering and mesh as transparency (v1's, carried over).
6. Later options the path makes possible: level-of-detail at the nearest model always (X006's scenery picks by depth:
   game C), draw distance (the window tests), a depth buffer for intersecting polygons.

## 6. The capture spike (27 Nov 2026)

`sf3pc64 --sgl-capture PREFIX [--sgl-mode trace|stream] [--sgl-frames A-B,...]` (test hooks only; `p0/src/sglcap.cpp`,
the hooks in slave.cpp, io.cpp, onchip.cpp, sched.cpp; nothing changes the game). Runs: m2_runs.py's town walk
(`town_destonia`) and battle 13.4 AI vs AI (`battle_s13_4_ch3_02`, the player's Ch3 save), with `pc_args` added
(`Work/sf3pc/sgl/runs_trace.json`, `runs_stream.json`).

**Trace mode** traces the slave (runtime/sh2 `run_traced`) inside the chosen frames: each command from the
dispatcher's read to its return (so its length is the dispatcher's own), every slave store tagging its word with the
command's number, type 40's records tagged by the command, the tags carried through the SCU and SH-2 DMAs into a VRAM
shadow (with the written value, so a later CPU write shows); where VDP1 starts drawing (the window latch's moment) the
list is walked as VDP1 walks it and each drawn command traced. `tools/sgl_capture.py trace` then re-projects every
type 20 polygon from the capture alone (the model's points through the command's matrix and the slave's focal) and
finds the model's polygon with the record's four points, draw mode, colour and Gouraud table; and checks the drawn
order against type 4's rule.

| Frames | Scene | VDP1 commands drawn per frame | From the stream | Not from the stream |
|---|---|---|---|---|
| 9001, 9003, 9005 | Destonia, walking (field) | 576-585 | 558-567 polygons of objects (X006's map), 14 type 40 (X005's characters), clip and local commands (type 4) | system clip, backdrop |
| 16720-16724 | battle 13.4's map | 529-530 | 412 of objects (X006's terrain, the scene's props), 113-114 type 40 (X003's windows and text, X005's units) | system clip, backdrop |
| 20226-20232, 20330-20334 | a combat scene with EFFECT block 48 | 533-581 | 464-510 of objects (X014's models: about 295 Gouraud polygons, the rest textured; block 48's objects), 65-67 type 40 | system clip, backdrop |
| 38583-38589 | a combat scene with EFFECT block 32 | 718-722 | 658-662 of objects (block 32's and X014's), 56 type 40 | system clip, backdrop |

- **Every VDP1 polygon and sprite in those 17 frames (10,103 commands) traces to a stream entry**, the clip and local
  commands to the frame's end; only two commands a frame do not: SGL's system clip (the CPU, once at set-up) and 1ST's
  backdrop record. No 2D sprite, text or effect is drawn around the stream: X003's windows and text, X005's characters
  and X014's 2D pieces are type 40 records; the effects' 3D is type 20 objects from their blocks (fx_e48: 100 objects,
  fx_e32: 70 in these frames). Type 48's slave calls drew nothing. Types 24/28 appear only before play (3,132 type 28
  sprites at the title and the save menus, frames 6,455-8,541 of both runs); 0 and 32 never.
- **Complete enough to draw again**: all 8,968 type 20 polygons of the 17 frames (town 1,689, battle 7,279),
  re-projected from the capture alone (the model's points, the command's matrix, the slave's focal), land on the
  record's four points: 8,937 exactly, 31 within one dot (480 start at another corner or are mirrored: the slave's
  corner choice). Every one has a model polygon with the record's colour and draw mode: 8,220 with its Gouraud table
  as the attribute names it; the 748 lit ones (the sort byte's bit 3, the light flag) get Gouraud added and a ramp entry the
  light picks, 715 of them exactly 16 + (normal . light in the object's frame) >> 12 (0-31; 0 of 102 off on X014's
  models), 33 by a rule not fitted here (likely back faces of dual-plane polygons and X006's own ramps; item 6's C
  will state it).
  Coincident polygons (the same four points, other attributes) are common: 2,072.
- **Order**: every frame's drawn list follows the rule (depth key descending, equal keys in submission order): 0
  exceptions.
- **Cost of a production capture** (stream mode: at each signal the new stream words copied and parsed, each type 20
  model's tables hashed, steady clock, on a machine shared with other jobs). Battle 13.4's whole run (40,000 V-blanks,
  26,369 with commands: 70 commands, 3.1 KB and 37 models each on average, at most 227 commands): 22.4 us a frame on
  average (median 22, 99th percentile 62, at most 295), of which copying and parsing the stream 5.6 us (p99 16) and
  hashing the models 16.8 us (p99 48). The town run (2,988 frames with commands: 93 commands, 5.4 KB, 73 models): 22.0
  us (p99 87, at most 177). Against a 33 ms game frame that is under 0.1 % on average and 0.3 % at the 99th
  percentile; the hashing, the larger part, becomes per-change with the mesh cache (section 3.2). Trace mode is a
  test tool only (the slave traced instruction by instruction).

## 7. Item 6: what it must provide, and what goes ahead without it

Item 6 (request 30) is the C for SGL's slave dispatcher and its handlers (0x060157E4-0x06016DFB) and the polygon-command
handlers (0x0600E984, 0x0600EAC4, 0x0600EB22, 0x0600EB88), decided to be the SF3Sync project's (Q3).

**It must provide** (for the PC; the Saturn build unchanged):
1. The dispatcher and all its handlers as C proven equal to the original (funcdiff on captured slave runs): types 0-68
   above, with type 20's transform, window test, plane rule, sort modes, lighting through the Gouraud ramp, texture
   lookup and record emission, type 4's sort, DMA table and header, and the shared record start.
2. Its buffers and limits from variables under PLATFORM_PC (records, points per object, buckets, the DMA table), so the
   PC can size them past the Saturn's without changing the C's arithmetic.
3. One place where each record is emitted, with the command it came from (a PLATFORM_PC call or a documented record
   layout), so the scene list gets the exact primitives without observing the slave.
4. The slave's master-visible state (section 3.8) from the C.
5. Optionally the master's kept matrix routines in the same block (push / pop 0x06015620 / 0x06015650, 0x060153D8,
   0x060153F0, 0x060155F0): the path does not need them (the stream holds the matrices), the interpreter runs them now.

**Without it**: the stream tap and scene list (SG1), the exact back end on attributed records (SG2, gate E0), the
texture registry and HD keys (SG3), the enhanced front and back ends (SG4) with E2's comparison against the
interpreter's records, interpolation (SG8) and the platform side of widescreen (SG7). **With it**: gate E1 (the exact
consumer, the interpreter off the 3D path), and lifting the slave-side limits inside the original pipeline (SG6's
second half); the slave's work also becomes native (0.3-0.6 ms a game frame in the interpreter now, a minor gain).

**Other game C** (the Saturn session's, PLATFORM_PC): a PC view width for the window set-up and the game's own
on-screen tests (WIDE_W at run time; SG7); PC-raised limits in 1ST's builders (sgl_cmd_queue_obj's point and polygon
window, SGL_RESERVE's count; SG6, into the limits register); optional object ids at submission for interpolation
(X005's objects, X006's blocks, X014's parts, the effects' objects; SG8).

## 8. Phases

Sized in sessions as PLAN.md; every phase lands in the end architecture.

| Phase | Work | Ends with | Sessions | Needs |
|---|---|---|---|---|
| SG0 | This design, the capture spike | done | done | |
| SG1 Stream tap, scene list | The platform's consumer of every stream type, the scene list per frame, mesh cache, the dispatcher-loop observer for attribution (no tracing), the frame state; handed over with the VDP2 snapshot | Gate E0's check passing on every frame of the nightly's quick runs | done (section 9) | |
| SG2 Exact back end | The renderer takes the scene list; the VDP1 list built from it into the existing rasterisers (CPU and GPU); the VRAM latch kept as the check | Pixels and lists equal to today on the quick runs and the snapshot sets; GPU = CPU | done (section 9) | SG1 |
| SG3 Textures | Upload registry, content keys, the decoded texture cache, HD lookup; host texture ids for new content | Every texture of the quick runs keyed stably across scenes; a replacement test | 2-3 (first half built: section 9.2) | SG1 |
| SG4 Enhanced 3D | Float front end from the scene list; a graphics-pipeline back end (VDP1's colour modes, end codes, transparent dots, half transparency, shadow, mesh, MSB, Gouraud) into the sprite-layer target at Nx; perspective-correct, sub-dot, 24-bit Gouraud as switches | Gate E2's report on the quick runs; the owner's review | 5-8 | SG2, SG3 |
| SG5 Exact consumer | Item 6's C natively as the scene list's exact consumer | Gate E1 on the nightly's runs; the interpreter off the 3D path | 2 | item 6 |
| SG6 Limits | PC-raised builder limits; the original slave fed what fits; models past 512 points; textures past 512 KB in play | A scene with more than 1,500 polygons and a model past 512 points drawn; logic unchanged | 2-3 | SG4; game C; item 6 for the in-pipeline half |
| SG7 Widescreen | Wide frustum, VDP2 widening rules, 2D placement, the PC width in the game's culls | S3's field, battle and combat scenes at 16:9 reviewed | 4-6 | SG4; game C; owner's rules |
| SG8 60 / 120 fps | Two-frame scene lists, matching, interpolation, cut detection | Field walks and combat at 60 and 120 Hz reviewed; no logic change (lockstep equal) | 3-4 (four phases built: 9.18-9.21; left: a real 120 Hz display, the options-menu entry, the owner's review) | SG4; optional game ids |

About 21-31 sessions besides item 6 and the game C. SG1-SG4 need nothing from the Saturn side and nothing from v1's
remaining phases (P6 and P7 wait on the banks' layout), so they can start now (PLAN.md "After v1" and the question in
the report). SG7 and SG8 wait for the game-side work and the owner's rules on 2D placement.

## 9. SG1 and SG2 as built (27 Nov 2026)

Branch `sgl-sg12`; work files `Work/sf3pc/sg12/`, report `Work/sf3pc/sg12_report.md`.

**The tap** (`p0/src/sgltap.cpp`). Two watches on the slave's dispatcher loop (runtime/sh2 `Memory::set_watch`: an
observer that runs before the instruction, which then runs with its step counted, so the slave's timing and its
master-visible state are unchanged): where it reads a command's type word (0x060157FC, R4 at the command) and where
the handler has returned (0x0601580C, R4 at the next command), with the record cursor GBR+52 at both. Per command:
type 20 an OBJECT entry (the mesh, the 3x4 model-view matrix, the light and focal in force) with its records
[cursor before, cursor after); 24 / 28 a SPRITE entry (the command's words) and its records; 40 a PRIM2D entry with
the records it names, in the handler's push order; 4 closes the frame (the backdrop flag GBR+0xB0 bit 7 and its record
at 0x06015BAC, the second group's clip and local commands at GBR+0x300 / +0x32C when GBR+169 bit 5, SGL's DMA table
*0x06021488, the three commands type 4 leaves at VDP1 0x25C00000); the rest is state. An entry's bucket group is
GBR+169 bit 0 when it was read. Records are copied as the slave made them (32 bytes, the depth key in the last
halfword). The submitter is the latest function entered before the signal that is not 1ST's (a direct-mapped cache
of the residency's answer). Only types 20, 24 and 28 (and 0, 32, 48, never seen to) leave records: 44 and 4 move the
cursor to the other half of the record buffer, which the first build took for 1,506 records.

**Mesh cache**: slots keyed by the object data's three addresses and counts, each with a copy of the bytes; a
submission compares (memcmp) and only on a difference copies, hashes (64-bit content key) and decodes the mesh, or
takes the mesh of that content from another address. Frames name meshes by pointer; a mesh no slot names goes to a
grave and is freed once every frame made until then is let go (no reference counts on the way).

**Hand-over**: an indirect SCU DMA from the closed frame's table (io.cpp) makes that frame the one in VDP1 VRAM; the
window's latch takes it with its VRAM copy (`V1Copy::scene`, `FrameOut::scene`), so it is shown with the list it made
and that V-blank's VDP2. The tap runs only when the window's setting is on or `--sgl-check` is given; it checks the
loop's instructions at its first signal and stays off where they differ.

**The exact back end** (`runtime/video/scene/scene_exact.*`): the list as type 4 and SGL's DMA lay it out in 32-byte
slots from VDP1 0x25C00000: the three head commands, the backdrop when on, group 0's records by depth key descending
with equal keys in push order (a stable radix sort; type 4 gives the same: the handlers push at the front of a bucket
by the key's high byte, type 4 moves each bucket at the front of 256 lists by the low byte, so equal keys come back in
push order), group 1's clip and local commands and records, the end command. `exact_apply` checks the built list
against the latched one (the VDP1 path's input, kept as the check) and writes it over it, so the existing rasterisers
(CPU reference and GPU) draw the scene list's list; on a difference the frame is drawn from VDP1's memory and counted.
**Switch**: sf3pc.ini `[video] scene_list` (default 0), `--scene-list 0|1`.

**Gate E0** (`--sgl-check FILE`; tools/m2_runs.py `--sgl-check`, which the nightly passes): at every drawing start
(a frame-buffer change with PTMR 2, the latch's moment) the exact back end's list against VDP1 VRAM, word for word.

| Run | Drawing starts | Equal | Differ | Without a scene list |
|---|---|---|---|---|
| town_destonia (11,500 V-blanks) | 2,671 | 2,670 | 0 | 1 (the boot's first) |
| battle_s13_4_ch3_02 (40,000: the map, combat scenes with EFFECT blocks 48 and 32) | 15,277 | 15,276 | 0 | 1 |
| S2 image, battle save SFORCE32_05 (8.1 AI vs AI, 16,000) | 7,183 | 7,182 | 0 | 1 |
| S1 image, save SFORCE31_04, battle 2 (scene 7) AI vs AI (22,000) | 10,323 | 10,322 | 0 | 1 |
| the nightly's quick runs after the round 3 options (opening to battle 1 AI vs AI, town, the CD stall self-test, battle 13.4) | 21,303 + 2,653 + 16,285 + 15,353 | all but the boot's first | 0 | 1 each |

The nightly's quick runs carry it from now on (m2_runs.py `--sgl-check`). Live window frames (`--scene-check`; the window at 2x, no
pacing; every frame the window drew, checked at 1x): town 1,605 frames, battle 5,074 (the map at 16,709-16,729, the
combat with EFFECT block 48 at 20,203-20,253 and block 32 at 38,576-38,598 among them): lists equal in all; the GPU
from the scene list equal to the GPU from VDP1's memory and to the CPU reference from the scene list, frame buffer and
picture, in every frame (7 and 9 boot frames had no scene list and were drawn from VDP1's memory). The renderer's state
sets (Beetle snapshots: no stream in them, so the exact back end draws them from VDP1's memory) on this tree: GPU = CPU
at 1x on 65 + 23 + 4 + 69 + 36 states, D3D12 and Vulkan.

**Cost** (the tap's own work, TSC, on a machine shared with other jobs; `--sgl-check`'s totals): battle 13.4
33.7-41.1 us a scene frame on average (median 27-39, p99 113-115), 19.5-23.8 us a V-blank with commands; town 36.0 us
(median 20.6, p99 127); the S1 / S2 image battles 28.8 / 38.1 us. The mesh cache: 97 % (battle) and 99.8 % (town) of
the submissions unchanged (no hash), 0.2-0.4 KB of object data each, 110-300 ns a lookup (cold memory: the game's frame
runs in between). The exact back end's build and compare: 5.6-8.1 us a frame. A first version (hash maps and shared
pointers per entry, the submitter at every signal) cost 100-130 us.

**The builder's images.** The S1 and S2 Standalone images' relinked 1ST (`Work/sf3pc/p6next`) keep the dispatcher,
its handlers, type 4, the backdrop record and SGL's work area at S3's addresses (bytes compared: only the unused type
32's table entry and the idle count differ), so the tap needs nothing for them (the table above).

### 9.1 Drawing past VDP1's room (L6 `hostlist`, 30 Nov 2026)

**Why.** The exact back end writes the list it builds over the window's latched VDP1 memory, so a frame is capped at what
VDP1's 512 KB holds (commands, textures and Gouraud tables together: 16,384 commands at the very most). With PC-raised
limits (more polygons, PC-sized slave buffers) a frame's list will be longer. The renderers can now draw a list that stays
in host memory.

**What was built.**
- `ExactList` (runtime/video/scene/scene_exact.h) already was the built list: an array of 32-byte commands in draw order
  with the state commands (clips, local coordinates, the backdrop, the second group's two commands) and the end command.
  `exact_prepare()` is the step that says where a frame is drawn from: `FROM_VRAM` (the list fits and equals the latched
  one: written over it exactly as before), `FROM_HOST` (it is longer than 512 KB: nothing to compare or write), `DIFFERS`
  (the VDP1 path, as before). `ExactMatch::too_long` marks the second case. A list that fits is drawn from VRAM as today;
  the array path is used only past 512 KB, or with the test switch `--scene-host 1`, which draws every scene-list frame from
  the array (the gate shows the two give the same pixels).
- `VdpSnapshot::host_cmds` / `host_slots` (runtime/video/ref/vdp_snapshot.h): the frontend points them at the array for one
  draw and clears them after. Slot k stands for VDP1 address 32 k, so CMDLINK words keep their meaning. Both rasterisers'
  list walks (CPU reference `Vdp1Ref::draw_frame`, GPU path `vdp1_setup` `run()`) take their commands from the array when it
  is set and keep every other rule: skip, jump and call/return follow the links (a jump or return past the array ends the
  list), the end code stops, addresses are not wrapped at 512 KB, the walk's guard is raised from 20,000 to twice the slot
  count. Textures, colour tables and Gouraud tables are still read from the latched VRAM (`CMDSRCA`, `CMDCOLR`, `CMDGRDA`).
  The built list is laid out linearly (slot after slot; the exact back end's output equals the VDP1 list word for word, so it carries whatever link words the VRAM list does), and a link in the array is read as the address 32 x slot, as in VRAM.
- The GPU buffers already size themselves from the record count, so no renderer limit had to move.
- Scene list off: nothing changes (the VDP1 path from VRAM; the new fields stay empty).
- Test switches (none changes a default): `--scene-host 1` (every scene-list frame from the array), `--scene-time 1` (the
  step's cost per frame, old and new), `--scene-check` also compares the array path, `vdpgpu --long-list K`.

**Gate** (numbers in the handover `Work/runs/agents/2026-11-30_hostlist_handover.md`; logs in
`Work/sf3pc/limits/hostlist/`):
- Lists that fit: E0 on the nightly's quick runs (`m2_runs.py --sgl-check`): 21,302 of 21,303 / 2,652 of 2,653 / 16,284
  of 16,285 / 15,352 of 15,353 drawing starts equal (the one left in each is the boot's first, which has no scene list),
  0 differ, as before. The window's frames with `--scene-check` (2x window, scene list on): town 701 frames, battle 13.4
  2,536 frames, lists equal in all, GPU from the scene list = GPU from VDP1's memory = CPU reference, and now also the
  GPU and the CPU reference drawing each frame from the host array = the same renderer from the VRAM list, 0 dots
  different in every frame. The renderer's state sets, GPU = CPU at 1x on D3D12 and Vulkan: 65 + 23 + 4 + 69 + 36 states
  (and the 150 / 60 fuzz lists), all equal as before.
- **SYNTHETIC long list** (`vdpgpu SNAP.vdps --long-list K`, runtime/video/gpu/gpucmp.cpp `long_list_job`; not a state
  the game made): a real frame's executed commands (from the renderer's effects set) repeated K times, each copy with its
  own screen offset (local coordinates, system clip and user clips move with it), a marker polygon of a unique colour in
  its own cell after each copy, drawn whole from a host array with no VRAM list. E58 (880 commands, 872 polygons a copy)
  x 20 = 17,681 commands (565,792 bytes; VDP1 VRAM holds 16,384 commands in all) and 17,460 polygons; E06 x 24 =
  17,137 commands, 16,872 polygons; E40 x 26 = 17,187 commands; and E58 x 100 = 88,401 commands (2.8 MB), 87,300
  polygons. CPU = GPU in the whole frame buffer and picture on D3D12 and Vulkan, every marker found with its colour on
  both, the commands run counted equal to the list's on both, all copies own a dot of the final picture. The first
  copies that fit below the frame's first texture (VRAM 0BCF0) are also drawn from VRAM: equal to the array on CPU and GPU.
- **Cost.** A normal frame is unchanged: the step per frame (`--scene-time 1`, the old `exact_apply` and the new
  `exact_prepare` on the same frames, alternating order) 4.37 vs 4.17 us (town), 5.45 vs 5.17 us (battle 13.4); the GPU
  path's setup and the frame (`vdpgpu --time 40-100`, tools built from before and after) equal within the machine's
  noise (E58: 0.26-0.35 ms setup, 1.0-1.25 ms a frame either way). The same 885 commands from VRAM and from the array:
  setup 0.253 vs 0.255 ms, whole GPU frame 1.050 vs 1.058 ms (E58), 0.334 vs 0.336 ms and 1.314 vs 1.311 ms (E40). The long
  lists: GPU frame 21-36 ms for 17,000 commands, 106 ms for 88,000 (setup 41 ms); the CPU reference 130-330 ms and 1.5 s.


### 9.2 SG3 as built, first half: content keys (L8 `sg3`, 30 Nov 2026)

**What.** Every texture the 3D path draws gets a stable identity by its content, found without the VRAM address. Nothing
draws differently: the default path runs none of this (the report option off: no key, no hash, no cache; the only cost is
a false test of two flags at each DMA, file load and V-blank).

**Content key** (`runtime/video/scene/texkey.h/.cpp`, `TexKeyer`; consumer code, not the tap). Per textured command (types
0-3, read from the scene frame's records, not skipped): CMDPMOD's colour mode, CMDSIZE's width and height, the texel block
(CMDSRCA * 8; 4, 8 or 16 bits a dot; read with VRAM's 512 KB wrap as the rasteriser reads it) and the palette: modes 0 and
2-4 (colour banks) the 16 / 64 / 128 / 256 colour RAM entries the dots lead to (found as the sprite layer's VDP2 setting
resolves a dot: SPCTL's type mask, RAMCTL's mode, the sprite colour offset), mode 1 the 16-word look-up table in VRAM at
CMDCOLR * 8, mode 5 none. The key is a 64-bit hash (own mixing function). It does not hold the address, CMDCOLR's bank
number or CMDPMOD's draw bits, so the same texels at two places, or the same sprite with two banks that hold the same
colours, are one key.

Cost control: a per-draw table of (address, mode, size, palette) answers repeats at once (about 60 % of the commands); a
persistent entry per texel block (address, size) keeps a copy of the bytes and its hash. A block seen in the previous
drawing start is compared by 16 chunks of 16 bytes (the first, the last and 14 that move on each draw, so a change shows
within a few draws); a block not seen last draw, a block up to 256 bytes, and every 16th draw of a block get a whole-block
compare. A difference hashes again. Palettes (at most 1,024 bytes) are hashed per distinct palette per draw. The copies are
bounded (48 MB, the oldest leave first).

**Decoded cache** (`TexCache`, `tex_decode`): RGBA8 of an untransformed copy of the texture, keyed by (content key, CMDPMOD
bits 7-6: transparent dots drawn, end codes off), LRU, 64 MB bound. VDP1's rules as the CPU reference applies them: dot code
0 and the end code do not draw (unless the bits say), the second end code of a row ends the row; a dot value is then resolved
as VDP2's sprite layer does (types 0-7, mixed RGB, colour RAM mode, colour offset); a resolved 0 is transparent. The GPU
does not sample it. The key is not tied to the sprite layer's type, so a decode is right for the type in force when it was
made.

**Upload registry** (`p0/src/upreg.*`; hooks in io.cpp's SCU DMA, onchip.cpp's DMAC and dispatch.cpp's `residency_load`;
active only with `--tex-report`). Every DMA into VDP1 VRAM is recorded {VRAM range, source address, V-blank, which unit}.
Work RAM's provenance is kept as ranges of the file loads (`residency_load`: file id, offset), so an upload whose source
bytes came straight from a disc file names the file and offset; a CD transfer straight into VRAM is recorded with its file.
A 32-byte granule table gives the latest upload covering a VRAM byte. **Not seen: the game's own CPU writes into VRAM** (no
hook there), and for uploads whose source was decompressed first the source address is known but not the file. A texture's
entry at first sight says whether one upload covers its whole block.

**Report** (`p0/src/texrep.cpp`; `--tex-report FILE`; `m2_runs.py --tex-report` writes `tex_report.txt` in each run): at each
drawing start (the latch's moment, as gate E0) it keys the frame's textured commands, looks them up in the cache (a miss
decodes) and checks the first 48 decodes of each colour mode against the CPU reference drawing an untransformed copy of the
sprite (`Vdp1Ref` from a host command array: a system clip, a normal sprite at (0, 0), the end). It writes FILE (the report),
`FILE.keys` (sorted key, mode, size: the stable part, to diff between runs) and `FILE.detail` (per key: addresses, scenes,
draws, the upload that put the block in VRAM and its file). The sampled re-check is audited (a whole-block compare after
every "same" sample, kept out of the cost).

**Numbers** (the nightly's quick runs, `m2_runs.py --sgl-check --tex-report`; exe relinked on release_test's units; logs in
`Work/sf3pc/limits/sg3/quick/`):

| Run | Distinct keys | At more than one address | In more than one scene | Animated addresses (texels change within a scene) | Keys, mean / p99 a drawing start |
|---|---|---|---|---|---|
| opening to battle 1 (AI vs AI) | 7,304 | 3,299 | 380 | 687 | 25.9 / 96.1 us |
| town_destonia | 846 | 75 | 141 | 53 | 12.9 / 48.1 us |
| CD stall self-test | 6,447 | 2,079 | 323 | 571 | 34.1 / 153.8 us |
| battle 13.4 | 9,166 | 5,198 | 89 | 973 | 62.0 / 190.2 us |

Keys by mode (battle 13.4): 8 bank-4-bit, 503 table-4-bit, 4,560 8-bit, 4,095 RGB; no 6- or 7-bit textures in any run.
Palette changes at a fixed place within a scene (colour cycling, fades): 22 to 907 places a run. The decoded cache holds 4 to
47 MB. The decode check: 152 real textures a run (8 / 48 / 0 / 0 / 48 / 48 by mode), 392,648 dots each, 0 differ.
**Stability: the `.keys` and `.detail` files of town_destonia and battle 13.4 are byte-identical in two runs** (the second
without `--sgl-check`). Cost with the report on: keys 12.9-62 us mean a drawing start (median 8.7-45.9), plus 5-28 us for the
cache lookups (a decode 5-16 us, 846-9,166 of them a run), on a machine shared with other jobs. Audit: 5 of 794,609 sampled
"same" verdicts in battle 13.4 were stale (a block changed outside the sampled chunks; the whole-block compare followed
within 16 draws); 0 in the other runs. Upload registry: 24-390 MB of DMA into VDP1 VRAM a run; of battle 13.4's 9,166 keys
5,876 arrived whole by one DMA (4,830 SCU, 1,051 SH-2, 2 from the CD block directly), 3,283 were not seen (CPU writes), 4,008
name a disc file (BTLENKEI.DAT, DAIDAI.MPD, X009.BIN ...).

**Gates.** E0 on the quick runs with the option on: 21,302 of 21,303, 2,652 of 2,653, 16,284 of 16,285, 15,352 of 15,353
equal, 0 differ (as hostlist's). The play checks and the renderer sets: see the handover
`Work/runs/agents/2026-11-30_sg3_handover.md`.

**Design for the second half (not built).** *Host texture ids for new content*: the key is the id's source. A texture past
512 KB or an HD replacement gets a host id from a table (key -> id); the scene list's `TexRef` (section 3.2) carries {vram,
w, h, mode, palette, key, host_id}; a replacement pack is a folder of files named by key, loaded by the enhanced back end.
The exact back end and the original slave never see host ids. Content added past 512 KB reaches the game's texture table
(GBR+60) through PC entries that hold a host id in place of a CG address. *HD lookup*: key the draw, find the pack file, draw
the replacement over the same quad (the UV mapping stays the original's). *Open*: a texture whose texels the game writes by
CPU is still keyed (the keyer reads VRAM), only its upload source is unknown; bank palettes depend on the sprite layer's
type, which a pack tool must know.

### 9.3 SG5 as built: the native slave (L5 `sg5`, 30 Nov 2026)

Item 6's C (`decomp/s3/1st_sgl7.c`: the dispatcher 0x060157E4, the 18 handlers, type 20's pieces, type 4, sprites; PLATFORM_PC
only) runs as the slave. Work files `Work/sf3pc/limits/sg5/`, handover `Work/runs/agents/2026-11-30_sg5_handover.md`.

**What the build gives** (`m3/build.py`, `m3/tools/ir_m3.py`). The C is in the `s3_1st` unit and every ORIG() function of it is in
its dispatch table (the handler table 0x06015854, the mode table 0x06016270 and type 48's callees reach it by address while
1ST is resident). Two things were not reachable and are now: `sgl_slave_resume` has no ORIG() address and nothing takes its
address, so it would be dropped; the unit's layout gives it a fixed PC address (ir_m3 `pcfn_at`, 0x1000F000 in this build).
The variables `sgl_pc_record`, `sgl_pc_frame_end` and `sgl_slv_nlists` are C-defined data (PC data region); ir_m3 `--dsyms`
writes their addresses and the registry carries them (`pc_dsyms`, units.h). No game C changed.

**The switch** (`p0/src/sglnative.cpp`). `[video] sgl_native` (default 0), `--sgl-native 0|1` (the command line wins).
At the first signal after a slave start the platform checks that the mailbox 0x06010010 names the dispatcher, that 1ST's C is
resident (the disc's 1ST.BIN is the build's) and that all 18 table handlers have C; if so it calls `sgl_slave_main` there and
`sgl_slave_resume` at every later signal, and the interpreter does not run that start (otherwise the interpreter runs, as
before; the choice is per start). Two effects of the slave's own start code and idle loop, outside item 6's block, are
done by the platform because gate E1 found them: the start code clears the mailbox word; the idle loop adds 2 to the idle
count 0x0601583C at every signal after the first.
- *Timing.* The slave takes no master time (as the interpreter's). While the C runs `g_slv_nat` is set: `pc_enter` (24 cycles),
  loop ticks (4), memory accesses (4) and every other `sched_cycles` call add to the slave's own counter instead of the master's
  clock (the master's pending count is saved and restored around the call, so the master's clock and budget remainder are
  untouched); the trace ring, seed hooks and interrupt checks are skipped; the on-chip registers (division unit) are the
  slave's (`g_onchip[1]`). The counted cycles go to the slave's FRT as the interpreter's instruction count does. Nothing reads
  the slave's clock, so it has no effect on the game.
- *Scene list.* The tap's watches on the dispatcher's loop are not used. Each of the 18 handler addresses gets a wrapper
  (`disp_hle`, the original reached by `disp_unit_fn`) that tells the tap where a command starts and ends; the records come
  from `sgl_pc_record` (the record's address, the command's, the polygon's number; copied as it goes into its list), the
  frame end from `sgl_pc_frame_end`. With `--sgl-check` the tap also derives each command's records by the cursor's arithmetic
  and compares: 0 differences in every run below. The hooks are installed only when the scene list or a check wants them.
- `--sgl-capture` (the traced interpreter) is refused with the native slave.

**Gate E1** (`--sgl-native-check FILE`; tools/m2_runs.py `--sgl-native-check`, with a 3x wall-clock allowance). The interpreter stays
the slave. At each signal: a snapshot of everything the slave can write (work RAM-H 1 MB, VDP1 VRAM 512 KB, 1ST's C-defined data);
the C runs on the real memory with its hooks collecting records and the DMA table; its result is copied out and the snapshot put
back; then the interpreter runs; then the two results are compared word for word (4 copies of 1.6 MB a signal; no second copy
of the slave's inputs to keep in step). The interpreter's own stack (0x1000 below and 0x100 above its SP, 0x06001E00) is not
compared. The hooks' records and DMA tables are compared with what the interpreter left. A difference is logged with the frame,
the signal, the types of the signal's commands, the place (GBR+offset, record number, DMA entry, VDP1) and both values. The
master writes MINIT per command, so one V-blank has about 90 signals.

| Run (m2_runs, 30 Nov) | Signals | Equal | Differ |
|---|---|---|---|
| town_destonia (11,500 V-blanks) | 276,876 | 276,876 | 0 |
| selftest_cd_stall (44,000) | 1,645,113 | 1,645,113 | 0 |
| opening_battle1_ai (to 41,895) | 1,888,778 | 1,888,778 | 0 |
| battle_s13_4_ch3_02 (40,000) | 1,858,329 | 1,858,329 | 0 |
| the three play checks (p6b_s1_battle1, to 37,385) | 2,383,622 | 2,383,622 | 0 |
| p6b_s2_save (to 2,655) | 41,492 | 41,492 | 0 |
| p6b_s3_battle1 (to 37,626) | 1,883,425 | 1,883,425 | 0 |
| Total | 9,977,635 | 9,977,635 | 0 |

The first E1 run differed in exactly two things, both outside the C's block and now done by the platform (above): the mailbox word
at the first signal, and the idle count (+2 a signal). Everything else (the records, the DMA table, GBR+68, +168, +164, +166, +169,
+136, +52) was equal from the first run on.

**Native mode against the interpreter.** `--sgl-native 1` with E0 (`--sgl-check`): the three play checks end at frames 37,385
(p6b_s1_battle1), 2,655 (p6b_s2_save) and 37,626 (p6b_s3_battle1), as with the interpreter; E0 equal on every drawing start (18,020 /
886 / 17,976, and one without a scene list each); the quick runs end at the same frames as the interpreter's (41,895, 11,499,
39,279, 40,000) with the same E0 counts. The frame counts are the same because the slave takes no master time either way and its
master-visible results are word for word the interpreter's, so there is nothing for a timing difference to come from. The
slave's counted time differs in size only: the C's counted cycles (calls, accesses) are 2.7-2.9 times the interpreter's
instruction count for the same work (town: 227,914 against 82,951 a V-blank with commands); it is charged to the slave's FRT only.

**Cost** (host time of the slave's work per V-blank that had signals; rdtsc, on a machine shared with other jobs; both measured on
the same signals in E1's runs): interpreter mean 969-1,076 us (p99 2.2-3.2 ms), native C mean 190-228 us (p99 0.47-0.78 ms): about
4.7-5.1 times less. In native mode the play checks measure S1 184 us, S2 56 us, S3 191 us a V-blank. This is the slave's work
only; with the scene list on the tap adds its 20-40 us.

**Not covered / open.** The S1 and S2 *image* programs (`--image`, own relinked 1ST) were not rebuilt with this branch's
registry, so E1 was not run on them (the three play checks cover banks 1-3 on S3's 1ST; the images keep the slave's block at
the same addresses, and the dispatcher is taken through `img_fn`). A type-48 callee without C (a module that is not resident)
would run as kept SH-2 code on the master's interpreter, charged to the slave's count; E1 saw none.

### 9.4 SG6 platform caps (pcdraw, 30 Nov 2026)

The owner asked for the Saturn's drawing limits to be removed on PC. This is the platform's half (the scene tap, the scene
list, the exact back end's policy). The game's half (1ST's builders: 512 points, 1,500 polygons, SGL_RESERVE) is request 34/47
and not touched. Work files `Work/sf3pc/limits/pcdraw/`, handover `Work/runs/agents/2026-11-30_pcdraw_handover.md`.

**Raised in `p0/src/sgltap.cpp`.**
- `mesh_ref` read a mesh only when its point and polygon counts were under 4,096 (and the counts were stored in 16 bits, so a
  larger one would have wrapped). Now there is no count cap: each of the three arrays (points 12 bytes, polygons 20, attributes
  12) must be one mapped stretch (`range()` checks the real bytes; the size is taken in 64 bits and a product past 4 GB is
  refused, so a wild count fails the range test and counts in `unreadable`, it never reads past mapped memory). The mesh slot's key
  is now `npoints << 32 | npolys` (it was `npoints << 16 | npolys`, which two different meshes could share past 65,535).
  Because the range test is per 1 MB block of the Saturn map, a mesh array larger than one block is still refused: that is
  the memory map's rule, not a count cap (87,381 points, 52,428 polygons in one 1 MB block).
- Records per command: the cursor-span test (`rec1 - rec0 < 36 * 4096`) and type 40's `cnt > 4096` are now 1 << 20 records
  (`REC_MAX`; the multiple-of-36 test stays). The bound only guards a bad pointer; no command comes near it.

**Raised in `runtime/video/scene/scene_list.h`** (the renderers do not read the mesh data at all: the only consumer of
`MeshRef`/`Mesh`/`Poly`/`Material` is the tap; the exact back end reads `Rec`s, the GPU renderer reads VDP1's memory or the host
command array, so no vertex or uniform buffer is affected). Widened to u32: `MeshRef::npoints/npolys`, `Poly::v[4]` (point
numbers), `Material::texno`. Kept 16-bit: `pmod` (VDP1's CMDPMOD word), `colour` (CMDCOLR), `gouraud` (the Gouraud table's
word as SGL stores it, CMDGRDA's 16 bits), `dir` (CMDCTRL's direction bits): these are fields of VDP1's command words, 16
bits by the hardware. Cost: a `Poly` is 28 bytes (was 20), a `Material` 16 (was 12), paid once per decoded mesh.

**The switch.** `[video] sgl_limits = 0` in sf3pc.ini, `--sgl-limits 0|1` (the command line wins; default 0; a test option, no
player setting). With it on, `exact_prepare(..., limits_raised)` returns FROM_HOST for a frame that has a scene list whose built
list is not equal to the latched VRAM's (instead of DIFFERS, the VDP1 path): once the builders' caps are raised the VRAM list the
game made could be the shorter, capped one, and the scene list is the truth. With it off, exactly the old behaviour. The next
phase (PC-sized slave buffers) uses the same switch. `scene_report` prints the frames taken that way.

**Checks (30 Nov, exe = main 1a36897 + this branch, relinked on release_test's units).**
- Play checks with `--sgl-native --sgl-check`: p6b_s1_battle1 37,385 (E0 18,020/18,021 equal), p6b_s2_save 2,655
  (886/887), p6b_s3_battle1 37,626 (17,976/17,977): as expected.
- Quick runs with `--sgl-check`, limits off and again with `--scene-list 1 --sgl-limits 1`: E0 21,302/21,303, 2,652/2,653,
  16,284/16,285, 15,352/15,353 equal both ways, same frame counts (selftest_cd_stall's HANG line as always).
- Window runs (real renderer, 3D from the scene list, `--scene-time 1`; town 2,700 frames, battle 13.4 16,300 frames) with limits
  on: 0 frames FROM_HOST by the new rule, 0 frames whose list differed: with the Saturn's caps in force the built list always
  equals VRAM's, so DIFFERS never happened and the switch changes nothing yet. E0 in those runs: battle 4,482/4,482 equal, town 29/29.
- Cost of the scene step (exact_prepare per frame, `--scene-time 1`; the first of the pair is main 1a36897 as combined4 built it):
  battle 2.46 us base, 2.51 us branch (limits off), 2.42 us branch (limits on); town 0.47 / 0.52 / 0.48 us. No change (the
  widened structs are only touched when a new mesh is decoded). The unpaced window's frame counts differ run to run (timing).
- SYNTHETIC unit test, `sf3pc64 <disc> --sgl-tap-selftest` (writes a 70,000-point, 5,000-polygon mesh into work RAM and calls the
  tap's `mesh_ref`; checks the record-count rules): mesh read with its sizes and last point and attribute, a wild count refused,
  5,000 and 100,000 record spans taken, odd and 1 << 20 spans refused, type 40's count 5,000 taken: 6/6 ok.

**Waits on the game side (requests 34/47).** The builders' caps (512 points, 1,500 polygons, SGL_RESERVE) and the slave's buffers:
until they are PLATFORM_PC variables the game never makes a mesh or command list past the Saturn's, so the tap's new room is
unused. GPU = CPU state sets were not rerun: no renderer or packing changed.

### 9.5 L7 PC-sized slave buffers (pcbuffers, 30 Nov 2026)

The Saturn's drawing buffers (SGL's records, DMA table, queue ...) are fixed-size and packed between 0x060CC000 and the matrix
stack. With `--sgl-limits 1` (the switch of 9.4; default off) the platform moves them into its part of the PC extension region, so
the room is there when the game's caps are raised (requests 34/47: not done here). Code `p0/src/sglbuf.cpp`; work files
`Work/sf3pc/limits/pcbuffers/`, handover `Work/runs/agents/2026-11-30_pcbuffers_handover.md` (the investigation: which word is which,
the S1/S2/S3 layouts, the readers).

**What moved where** (addrplan.h `PC_SGLB_*`, 0x22800000-0x22F8FFFF, 7.6 MB; 448 KB stay free for the host-list staging). 1ST has a
static table at 0x06021480 whose words are the variables the library reads (each frame or start, not once):

| Word | Buffer | Saturn | PC |
|---|---|---|---|
| 0x06021488, size 0x06010154 | SCU indirect-DMA table (12 bytes an entry) | 18 KB, 1,506 entries | 1 MB, 87,381 entries |
| 0x0602148C | depth lists + sort lists | 2 KB | 16 KB |
| 0x06021490, size 0x06010158 | polygon records (36 bytes; the slave's go up from a half's base, the master's quads down from its top) | 2 x 1,506 | 2 x 65,536 |
| 0x06021494 | vertex records (16 bytes a point) | 512 points | 65,536 |
| 0x06021498 | shading tables | 3 KB | 4 KB |
| 0x0602149C | draw-job queue | about 48 KB, and it ran into the matrix stack | 1 MB |

Not moved (the game's, request 46): the work area, the stacks, X005's pool, the matrix stack, the caps 0x06010150/52 (512 points, 1,500
polygons).

**When and what is checked.** `sglbuf_apply()` runs at every SSHON (1ST's `fs_system_reinit`, before the screen set-up and the slave's
start); it is idempotent, so a reload of 1ST.BIN (original words back) is moved again at the next SSHON. The table must hold the S3
layout's words (the PD's 1ST shares them; the banked install's single 1ST is that layout, so the S1, S2 and S3 play checks all see it)
and the two size words 0x4698 / 0x1A790; any other contents (S1's or S2's own 1ST.BIN have other table addresses) leave everything
as it is with one log line. The records' size word must move with the buffer: the halves are `size / 2` apart.
`sgl_slv_nlists` (the native slave's lists a window has) is set to 256 when the native slave runs and the E1 check is not: the bucket
is the depth's high byte, the layout follows n, and with depths below 0x8000 the frame end finds the same records in the same order.
The interpreter's original slave has 128 built in, so it is left alone otherwise.

**The DMA past VDP1's room** (`io.cpp scu_dma`, for SGL's own frame table only, with the switch on and the buffers moved): the 4,096-entry
cap is lifted (the table's size word / 12 + 16), and every entry whose destination is at or past VDP1 VRAM's end (the slave gives entry i
the slot 0x25C00060 + 32 i, so from record 16,382 on that is VDP1's frame buffer, then its registers, then VDP2) is dropped and counted
(a straddling one cut at the end). Every other table is as before. The frame is drawn from the scene list's host path (9.1).
*Corrected 2 Dec 2026 (wideview, PC_NATIVE.md 24.4):* VDP1's room for SGL's commands is not the whole VRAM. The Saturn's table has 1,506
entries, so the slots end at 0x25C0BCA0 (1,509 slots with the three head commands); right after them 1ST keeps its own VDP1 data (colours
at 0x25C0BCC0, the backdrop sprite's 8 RGB texels at 0x25C0BCF0, a table at 0x25C0BD00) and from 0x25C0C300 the texture heap. A frame of
more than 1,506 records (first met with a view window above 8 blocks) wrote its commands over them: the backdrop's texels became the
coloured 40-dot strips in the letterbox bars, and from 1,547 records the slots run into the textures. The bound is now the command area's
end: entries past it are dropped and counted, the area's last slot gets the end command, `scene::SGL_CMD_AREA_SLOTS` (1,509) is the same
bound on the scene list's side (`exact_prepare` sends a longer list to the host array without copying it over the latched VRAM; gate E0
compares the slots VRAM holds), and `--sgl-limits 1` turns the window's scene list on.

**Timing.** No A-bus wait states are modelled anywhere (the interpreter counts instructions, the native path a flat 4 a memory
access, both charged to the slave's FRT, which nothing reads), so a moved buffer cannot change a counted cycle or a frame end.

**E1 with the switch on.** The compared snapshot (work RAM-H, VDP1 VRAM, 1ST's data) no longer holds the moved buffers, so E1 adds
windows of what the Saturn's caps can reach inside them (lists, shading, DMA table's first 18 KB, vertices, queue's first 64 KB, and
the low and top 53 KB of each records half) to the snapshot; the hooks' records are compared against memory as before.

**Small item (4).** The tap's `range()` refused a mesh array over one 1 MB block of the map; it now accepts a span over blocks whose map
words are all equal (one host buffer: the extension region), which is exact: two regions never share a map word unless their host
bytes are consecutive. `--sgl-tap-selftest` (SYNTHETIC) has the new cases.

**Checks** (30 Nov, exe = pcdraw ce866b7 + this branch, full build on units_940; numbers from the logs in the scratch folder).

- Switch off, the three play checks: p6b_s1_battle1 37,385, p6b_s2_save 2,655, p6b_s3_battle1 37,626 PASS (as before).
- Switch on, play checks with `--sgl-native --sgl-check --sgl-limits 1`: the same frames; E0 18,020/18,021, 886/887, 17,976/17,977 equal;
  the native slave started native; the scene-list cursor check 0 differences (2,383,621 / 41,491 / 1,883,424 commands); 256 lists a window.
- Switch on, the quick runs with `--sgl-check` (interpreter slave): E0 21,302/21,303, 2,652/2,653, 16,284/16,285, 15,352/15,353 equal;
  frames 41,895, 11,499, 39,279 (the HANG line as always), 40,000.
- Gate E1 with the switch on (`--sgl-native-check`, the interpreter against the C on every signal): opening_battle1_ai 1,888,778 of
  1,888,778 signals equal, town_destonia 276,876 of 276,876, 0 differences, same frames.
- The buffers are in use (printed at exit by every run): words now 0x22810000 (DMA table), 0x22800000 (lists), 0x22B10000 (records),
  0x22910000 (vertex records), 0x22804000 (shading), 0x22A10000 (queue). High water over a run: slave records 304-780 and master quads
  164-204 per half (the Saturn's half holds 1,506 in all), queue 4,204-22,572 bytes, vertex records 61-290 points, 400-844 DMA entries
  in the busiest frame, 0 entries dropped past VDP1 VRAM.
- `--sgl-tap-selftest` (SYNTHETIC): 11/11, including the 1.2 MB points array over two blocks, a run off a region refused, and the DMA
  clip (slots past VRAM dropped, a straddling entry cut).
- Not exercised: a real frame past 16,381 records (the game cannot make one until request 34/47), so the DMA drop is tested with
  synthetic entries only.

**Waits on the game side (requests 34/47).** With the Saturn's caps in force the records, the DMA table's use and the pixels are the
Saturn's, so the new room is unused (high water marks below show it). A scene past 1,500 polygons, a mesh past 512 points and SG6's
end check need the game's caps as PLATFORM_PC variables.

### 9.6 SG4 first half: the float front end and E2 (L9 `sg4a`, 30 Nov 2026)

No drawing yet: this is the front end SG4b's GPU back end draws from, and gate E2's comparison. Files: `runtime/video/enhanced/enhanced.{h,cpp}`
(the front end), `e2.{h,cpp}` (the comparison); hooks in `p0/src/sgltap.cpp` (the object state, the call at each frame's close),
`p0/src/main.cpp` (`--sgl-e2 FILE`), `tools/m2_runs.py` (`--sgl-e2`), and a small addition to `runtime/video/scene/scene_list.h`
(`ObjState`, `Entry::os`).

**What the tap keeps now.** For each OBJECT entry, the slave's work-area words its polygons are tested with, as they were when the
command ran (`scene::ObjState`): the centre's offsets (GBR+148, +150), the window's size (+816), the margin (+908), the fit switch (+892),
the facing limit (+900), the depth range (+160), the depths-x8 flag (0x0601621C) and SGL's texture table (+60). With the projection's
focal and depth shift, which entries already held, the front end needs nothing else from the Saturn's memory (it reads the game's mode table
once and the texture table's words through a `Reader`).

**The front end** (`enh::front_build(SceneFrame, Reader, Frame&)`). Per OBJECT entry, as the slave does it (`sgl_slv_object` in the game's
slave C):
- the points through the 3x4 matrix, z clamped to the near limit (`focal >> (shift + 2)`; a point behind it is projected at the limit, not
  clipped: the flag `V_NEAR`), screen x, y = view x, y times focal / z, in float and not rounded;
- the slave's off-screen flag per point (the window test with the centre's offset and the margin, `V_OFF`), and `V_FIT` when SGL's fit is
  on: SGL pulls such a point back inside +-512 and the float keeps it where it is (wanted for later widescreen and no-snapping work);
- the facing test on the first point's view vector against the rotated normal (back faces dropped; a dual-plane polygon is turned, its
  normal negated, `Poly::turned`);
- the polygon mode's depth piece, from the game's mode table (128 rows at 0x06016270: which of the slave's pieces each mode uses): depth
  range and bias, the near-clipped family's half-bias test and its "every point off screen" drop, the depth carried to the "before" modes;
  the 16-bit key (`Poly::key`) is the slave's integer rule on the same depth;
- the draw order: per bucket group, key descending, equal keys in submission order (the frame end's order, as `exact_build`); non-OBJECT
  entries, and objects whose mesh was unreadable, pass through as their records.

`Frame::saturn_decisions` (default on) makes the two decisions that are inherently integer, the facing test and the off-screen flag, with the
slave's own fixed-point sums and divider (64-bit MACs, 16.16 truncation, the quotient), so the visible set equals the slave's. The vertices are
float either way. With it off the decisions come from the float values: only borderline polygons change (a dot product at 0, a point on the
window's edge). The first E2 run with float decisions had 131 records with no polygon and 84 polygons with no record out of 4.3 million in the
battle run, and 73 items out of order; with the integer decisions all are 0.

**The interface for SG4b** is in enhanced.h's comment. `Frame::items` is the draw order, each item a `Poly` (`Frame::polys`) or an exact record
(`SceneFrame::recs`: 2D in screen space, sprites, anything the front end does not make). `Poly::v[4]`: screen x, y (float dots from the window
centre, VDP1's local origin; the exact back end's integers are floor of these), the true view z, and `invw = 1/zp` (the perspective term; zp is z
clamped to the near limit). `pmod, colour, gouraud, ctrl` are the model's attribute (CMDPMOD, CMDCOLR, CMDGRDA, CMDCTRL with its flip bits);
`srcsize` = CMDSRCA << 16 | CMDSIZE from SGL's texture table (the word the slave copies into the record; 0 for untextured); `textured`; `lit`
(the slave's lighting piece: ramp, shade, textured ramp) with `n` (the view-space normal, turned when it was) and `light_dot` (the light in
force dotted with it) so shading can be redone in float. Vertices are in the model's point order, not the slave's rotated corner order (the flip
bits in `ctrl` are the model's). `key` and `depth` are the slave's sort values, `group` its bucket group. Not made: the ramp level or shaded
colour the slave writes into a lit record (derive it from `lit` and `light_dot`), a true near-plane clip (the slave clamps; a split is a later
enhancement), culling for a wider window (SG7).

**Gate E2's comparison** (`--sgl-e2 FILE`, with the scene list on; `m2_runs.py --sgl-e2` writes `sgl_e2.txt` in each run's folder and puts the
numbers on the run's line; reported, never a fault). At each frame's close the front end runs (timed, plain), then again with the drop list,
and the enhanced list is set against that frame's records: per object entry the records in the slave's order against the polygons in theirs (a
record takes the next polygon within two dots; what lies between is paired by place and judged), each pair's four points over the slave's corner
orders (point k^lead) and four others; the order check takes the matched items in the enhanced list's order against the exact list's order (the
longest increasing run counts as in order). Per polygon: exact = floor of every float vertex equals the record's integer (the slave floors);
within one dot = at most one off; worse = more. Also the unlit polygons' CMDPMOD, CMDCOLR and CMDGRDA against the record, and the texture word
against the record's +8 word. FILE has the summary, `FILE.frames` the detail of frames with a worse or a missing polygon.

**E2's numbers** (30 Nov, the quick runs, interpreter slave; E0 equal as before: 21,302/21,303, 2,652/2,653, 16,284/16,285, 15,352/15,353):

| Run | Polygons compared | Exact | Within one dot | Worse | Missing in enhanced / in records | Order differences |
|---|---|---|---|---|---|---|
| opening_battle1_ai | 4,111,030 | 4,089,082 | 16,436 | 5,512 | 0 / 0 | 0 |
| town_destonia | 421,585 | 417,554 | 4,022 | 9 | 0 / 0 | 0 |
| selftest_cd_stall | 3,656,666 | 3,635,102 | 19,202 | 2,362 | 0 / 0 | 0 |
| battle_s13_4_ch3_02 | 4,327,911 | 4,307,139 | 20,611 | 161 | 0 / 0 | 0 |

Vertices 99.8-99.9 % exact; attributes of unlit polygons (CMDPMOD, CMDCOLR, CMDGRDA): 0 differ in 7.4 million; texture words: 0 differ in 11.0
million; no object entry without a readable mesh. (The `--sgl-native` slave gives the same records, so the same numbers are expected.)

**The classes.**
- *Within one dot* (0.4-1.0 %): the slave's quotient `focal / z` is truncated to 1/65536 before it is multiplied and floored, so a point can land
  a dot from the float's floor. Inherent float-versus-fixed difference.
- *Worse*, all explained as SGL's fit (5,512 + 9 + 2,362 + 161; 0 unexplained). When a point is off the window and the fit switch is on, the
  slave pulls it inside +-512 (halving both coordinates, then stepping out along the longer axis); the float keeps its true place. The test
  is that every vertex more than a dot off has `V_FIT` and a record point inside +-512; it held for all of them. They are large polygons at the
  screen's edge (floors, close models). This is a deliberate difference of the float path (SGL's fit distorts such polygons), the first thing
  SG4b's picture shows against the exact one at 1x; it is not a front-end mistake.
- *Missing or extra*: none left (see above for the first version's borderline ones).
- *Not compared*: sprites and 2D (passed through as their exact records), the lit polygons' Gouraud level and colour.

**Cost** (`enh::front_build`, plain, steady clock, on a machine shared with other agents' runs, so it varies run to run). Town: 23-26 us a
frame (median 18-21, p99 84-126), 161 polygons, 0.13-0.16 us a polygon. The battle runs: 38-121 us a frame (median 27-111, p99 130-465, one
frame at 2.9 ms), 197-286 polygons, 0.19-0.53 us a polygon. Under 0.4 % of a 33 ms game frame at the mean. It runs only with `--sgl-e2` (or a
later enhanced-mode switch); with it off nothing runs, and the tap's only addition is nine reads of the slave's work area per object entry.

**Checks.** Quick runs with `--sgl-check --sgl-e2`: the E0 numbers above and the table. Play checks with the option off: p6b_s1_battle1 37,385,
p6b_s2_save 2,655, p6b_s3_battle1 37,626 (see the handover for the logs).

### 9.7 SG3 second half: exact keys, host ids, the HD pack and the texture dump (sg3b, 30 Nov 2026)

**What.** The keys of 9.2 are now exact and mean one picture; each texture has a host id; a pack of replacement PNGs can be
loaded and looked up by key; `--tex-dump` writes a run's textures for pack makers. Nothing is drawn differently: the enhanced back
end (SG4b) calls the lookup. Code: `runtime/video/scene/texkey.*`, `runtime/video/hd/` (`png`, `hdpack`, `texsvc`),
`p0/src/texrep.cpp` and `upreg.*`; `scene_list.h` has the `TexHandle` (the design's TexRef).

**Exactness (item 1).** Options measured: (a) a whole-block compare of every texture block at each draw; (b) write tracking of
VDP1 VRAM by page protection and a fault handler; (c) a diff of all of VDP1 VRAM against a shadow copy at each drawing start.
(c) was chosen: it needs no fault handler, sees every writer (DMA, the game's CPU writes, CD transfers), is the same on any host,
and its cost is fixed. `TexKeyer::begin_frame(n, vram)` compares the 512 KB in 256-byte chunks (SSE2) and stamps each changed chunk
with the drawing start; a texel block is hashed again exactly when a chunk it covers has a stamp newer than its hash. Nothing
else decides "same": the sampled compare is gone. Check mode (`--tex-report` sets it): a copy of each block as last hashed is
kept and compared whole at every first use in a drawing start; a clean verdict with changed bytes counts as STALE.

**Keys, version 2.** The palette part is now the colours as the sprite layer shows each dot (RGBA, `tex_resolve`), so a key is one
picture whatever the VDP2 sprite type, colour RAM mode or colour offset (9.2 left this open). 4-bit look-up-table textures hash
their 16 table words resolved too (before: raw words, which left the colours out). CMDPMOD's SPD and ECD bits (transparent dots
drawn, end codes off) are in the key. A mode 5 (RGB) texture has no palette when the sprite layer shows an RGB dot as itself
(SPCTL bit 5), else the resolved colour table. The key does not hold the address, CMDCOLR's number or the frame.

**Host ids (item 2).** `hd::HostIds` (texsvc.h): key to id, from 1 in order of first sight, stable within a run (not between
runs: a pack is by key). `scene::TexHandle` (scene_list.h): {vram, w, h, mode, variant, palette, key, host_id}; `SceneFrame::tex`
(parallel to `recs`) and `backdrop_tex` hold them when a consumer fills them with `TexService::bind_frame`. The exact back end and
the original slave never see them.

**The pack format (item 3).** A folder:

```
manifest.txt
<KEY>.png          one per manifest line; KEY = 16 hex digits, upper case (lower case is also found)
```

`manifest.txt` is text, one item a line, `#` starts a comment:

```
sf3pc-texpack 1        the pack format version (this loader reads 1)
keys 2                 the key definition version (a pack for other keys is refused)
<KEY> <w> <h> <scale>  per file: the original texture's size in dots, and how many times larger the PNG is (1-16)
```

The PNG is (w x scale) by (h x scale) pixels, 8-bit RGBA (or RGB, palette, grey: any non-interlaced PNG; a dot the game does not
draw is alpha 0); a file of another size, or one that cannot be read, is skipped with a warning and the original is drawn. The back
end draws it over the same quad with the original's texture coordinates. A key means one picture: texels, the colours shown, size,
colour mode and the two draw bits, so a pack file never depends on where the game put the texture or on the sprite layer's type.
How to make a pack: run `--tex-dump DIR` (below), edit or replace the PNGs, keep the names, and set `scale` (and the size) in the
manifest for any file you made larger. Loading: `[video] hd_pack = <folder>` in sf3pc.ini, or `--hd-pack DIR` (the command line
wins); default none.

**The lookup API (what SG4b calls).** `hd::TexService` (runtime/video/hd/texsvc.h): `begin_frame(n, vram)` at the drawing start
(the diff), `bind(cmd, vram, cram, cfg, handle)` or `bind_frame(frame, ...)` for the key and host id of each textured command, then
`hd(handle)` (or `hd(key)`): the pack's `HdImage` {w, h, scale, rgba} or null (decoded on first use, LRU cache 256 MB). The
frontend owns one service; texrep.cpp's `g_svc` is the instance today (`texrep_pack`, `texrep_dump`).

**The dump (item 4).** `--tex-dump DIR` writes `DIR/<KEY>.png` for every texture keyed in the run (decoded, with its palette as
the sprite layer shows it, scale 1) and `DIR/manifest.txt` in the format above. Test and authoring option; `m2_runs.py --tex-dump`
puts it in `<run>/tex_dump`.

**The PNG code.** No zlib is linked into the program (zlib-ng is only inside the installer's Python), so `png.cpp` has its own
reader (inflate with dynamic, fixed and stored blocks; colour types 0, 2, 3, 4, 6; depths 1-16; the five row filters) and writer
(one fixed-Huffman block with a short LZ77). Tested against Python's zlib both ways.

**Numbers** (30 Nov, full build of sg3b on units_940; logs in `Work/sf3pc/v2/sg3b/`: `quick.log`, `play.log`, `packrun.log`).

| Run | VRAM diff a drawing start (mean / p99) | Changed chunks a start | Whole-block compare (a), mean a start | STALE verdicts | CPU-only pages (b), mean / max a start | Keys mean a start |
|---|---|---|---|---|---|---|
| opening to battle 1 | 24.0 / 58.9 us | 48.4 | 9.0 us (1.6 GB read in all) | 0 of 2,114,430 | 1.9 / 7 | 52.7 us |
| town_destonia | 21.3 / 54.5 us | 20.0 | 6.0 us | 0 of 111,760 | 1.4 / 3 | 36.2 us |
| CD stall self-test | 23.2 / 56.7 us | 57.1 | 10.3 us | 0 of 1,832,758 | 2.1 / 8 | 54.0 us |
| battle 13.4 | 22.4 / 60.2 us | 70.9 | 12.0 us (1.9 GB) | 0 of 1,405,543 | 2.1 / 9 | 58.2 us |

Why (c): all three methods are exact, and the whole-block compare (a) is in fact the cheaper in time here (6-12 us against about
22 us) because the blocks are hot in cache. (a) needs a copy of every texel block (the keyer's 48 MB bound, and a block evicted
loses its copy), which (c) does not; the difference is under 0.1 % of a core at 60 drawing starts a second. (b), page protection,
would take 1.4-2.1 faults a drawing start (max 9; 4 KB pages with a change no recorded upload explains), and DMA writes made by
the platform itself would fault inside host code too, so it was not built. The 5 stale verdicts of 9.2's sampled re-check are gone:
0 in all four runs. "Dirty verdicts whose bytes were the same" (14,540-22,998 a run) are blocks sharing a changed chunk with a
neighbour; they are hashed again with the same answer.
Keys stability: town_destonia's `.keys` and `.detail` are byte-identical in two runs (`quick` and `town2`). Distinct keys are the
same counts as 9.2 (7,304 / 846 / 6,447 / 9,166). Decode check: 152 textures a run, 0 differ. Host ids: one a key (846 in town).
Gates: E0 21,302/21,303, 2,652/2,653, 16,284/16,285, 15,352/15,353 equal (HANG line in the CD stall self-test as always); play
checks 37,385 / 2,655 / 37,626 PASS (everything off).
Dump: `--tex-dump` on town_destonia wrote 846 PNGs and the manifest (read by Python's zlib without trouble).

**The replacement test (SYNTHETIC).** `Work/sf3pc/v2/sg3b/make_pack.py` took the two most drawn textures of that dump and made a
pack: `4954E644DE041649` (32x16) 2x upscaled, `F336EEB95EF4C975` (48x24) with red and blue swapped. Run with `--hd-pack`: 846
keys looked up (470,604 textured commands), both pack keys hit: 4954E644DE041649 6,512 of 6,512 lookups, F336EEB95EF4C975 1,876
of 1,876; the pack files decoded once each, 0 failed. Nothing is drawn differently (no enhanced back end yet); the hits show the
key of a texture in a run finds its file. The play checks ran without the pack.

**What SG4b must call.** One `hd::TexService` (the frontend's), `begin_frame` at each drawing start, `bind_frame` (or `bind`)
for the handles, `hd(handle)` for the replacement and draw it over the same quad; the original is drawn when it returns null.


### 9.8 SG4 back end, first half: float polygons in the GPU renderer (sg4b, 30 Nov 2026)

The first enhanced picture. The float front end's polygons (9.6) are drawn by the GPU renderer's VDP1 path with sub-dot vertices at the internal
resolution, keeping every VDP1 drawing rule and the draw order. **Switch**: sf3pc.ini `[video] sgl_enhanced = 0`, `--sgl-enhanced 0|1`
(default 0; it needs the scene list and turns it on with a printed note). With 0 nothing changes: the exact path, the same pixels.

**Design.** VDP1's sprite layer holds frame-buffer words that VDP2 reads, and half transparency, shadow and MSB-on read the dot below in
list order, so the float polygons are not a separate blended pipeline: they are records of the same tile rasteriser.
- `enh::build_list` (enhanced.cpp) makes the exact list's shape from `Frame::items` (head commands, backdrop, group 0, the second group's
  clip and local commands, group 1, end command; `Frame::split` marks the groups). Exact records (2D, sprites) pass through. Each float
  polygon is a **marker**: a copy of its slave record (found by place inside its object entry: the entry's records in push order against its
  polygons; the counts are equal in every frame measured) with command type 12 (no VDP1 command), the original control word in bytes
  0x0C-0x0D and the number of its `enh::FPoly` (fpoly.h: four float vertices, 1/w each) in bytes 0x1E-0x1F. The vertices are put in the
  record's corner order (the slave's `k ^ lead`, picked against the record), so the record's flip bits, Gouraud table order and texture
  run as VDP1 would. The list is the host command array the renderer already takes (9.1); `RenderOptions::fpolys` carries the polygons.
- `vdp1_setup.cpp` turns a marker into a `K_FQUAD` record (gpu_shared.h; the same 32 words): vertices as float bits in the internal
  resolution's index space (a 1x vertex v at `v * S + (S - 1) / 2`, the exact path's quad convention, local coordinates added), Gouraud
  A|B and C|D packed into two words, 1/w in four (kept for the perspective-correct mapping), the clips and the Gouraud table read from VRAM
  as for any command. Binning is the convex hull of the float vertices over 16x16 tiles in list order; tiles, shared memory and the
  tile loop are unchanged. Attributes (CMDPMOD, CMDCOLR, texture, Gouraud table) come from the slave's record, so lit polygons are right
  without the front end's own shading (a later phase); a polygon with no record partner (an entry whose counts differ; 0 seen) gets a
  marker from the front end's attributes.
- The tap's close hook is `enh::frame_close` (the E2 comparison and, with the switch, the front end); the window's thread takes the
  frame by the scene frame's serial. The only line outside the renderer's files is that call in sgltap.cpp.

**Rasterisation** (`shaders/vdp1_fquad.hlsli`, one thread per dot of the tile; the record's dots are all different so no atomics):
- Coverage: the dot's centre in triangle A-B-C or A-C-D (a triangle sent as A-B-C-C is the first alone). Edge values are made in the edge's
  canonical direction (lower end first) and negated for the other direction, so a shared edge gives its two neighbours the same value with
  opposite sign: no gaps and no double hits; a dot exactly on an edge goes by the oriented direction (top-left).
- Mapping: VDP1's line walk is the bilinear map from the A-D edge to the B-C edge, so a dot's (s, t) is the inverse of the bilinear map
  (a quadratic in s; the root inside the unit square is taken). Texel = floor(s * w), floor(t * h), mirrored by the flip bits. Perspective-
  correct mapping is a later switch: only (s, t) changes. Gouraud: the four corner values blended with (s, t), rounded to 5 bits.
- Rules kept (the functions of vdp1_rules.hlsli / vdp1_common.hlsli): colour modes 0-5, SPD, ECD (end codes: the second end-code texel on
  the dot's row, in drawing order, stops it), high-speed shrink (from the line's length at t), Gouraud on RGB dots, shadow, half luminance,
  half transparency, MSB-on, mesh, system and user clipping, optional bilinear texture filter. Draw order = list order.

**Checks.** Switch off: the GPU = CPU gate (`vdpgpu --pick-vram --pick-fb --pick-vram-split --pick-vram-cmd`, D3D12) 65 of 65 as before;
play checks and quick runs, see the handover. The shader without markers is the old code path (the tile loop only branches on the record's kind).

**E2's pixel report** (`--sgl-enhanced-check FILE`, window runs at 1x with the scene list: each drawn frame is rendered from the exact list and
from the enhanced list, and the VDP1 frame buffers compared dot by dot; reported, not gated). A differing dot is classed, in this order:
*fit* (within a dot of, or inside, a polygon with a vertex SGL's fit moved), *edge* (within one dot of any polygon's edge), *texture*
(inside a textured polygon), *gouraud* (inside a shaded untextured one), *other*.

| Run | Frames | Polygons | Dots that differ (frame buffer) | Fit | Edge | Texture | Gouraud | Other |
|---|---|---|---|---|---|---|---|---|
| town_destonia | 3,164 (2,821 with no difference: no 3D) | 83,283 | 10,873,754 | 5,360,899 | 1,769,163 | 3,741,861 | 0 | 1,831 |
| battle_s13_4_ch3_02 | 9,731 (4,013 identical) | 1,696,338 | 121,809,627 | 13,521,822 | 36,132,557 | 71,355,025 | 521,192 | 279,031 |

Every polygon found its record partner (0 without). Of the frames' dots (76,800 a frame) this is 4.5 % (town) and 16 % (battle). The big
classes are the expected ones: a polygon's edge dots (the true quad is thinner than VDP1's edge lines, which draw every dot they touch), the
texel a dot picks (VDP1 steps texel rows by its own rule from the polygon's first dot; the float map puts the texture between the true
corners), and the fit polygons (SGL pulls off-screen vertices inside +-512, the float keeps them: big floors and walls at the screen's
border). *Other* is 0.003 % (town) and 0.2 % (battle) of the differing dots; the samples are dots VDP1 draws that no float polygon
covers (an opaque black dot against nothing: polygons thinner than a dot, which the line walk always draws and the coverage drops). Not
chased further. The picture (after VDP2) differs in about as many dots as the frame buffer.

**Timings** (D3D12, RTX 3060 Ti, a machine shared with other jobs; window runs at 4x, no pacing, `frames.csv` `frame_gpu_ms` = the frame's
render from the window's list build to the fence, the marker list's build included): battle 13.4 median 1.39 ms exact, 2.15 ms enhanced
(p95 1.91 / 3.37); town 0.94 / 0.94 (its frames hold few polygons). setup_ms (CPU) 0.235 -> 0.330 ms battle. The enhanced frame is the
exact frame plus the list build and per-dot coverage work: cost scales with the polygon area in dots.

**Next phase.** Perspective-correct mapping as a switch (1/w is in the record: only fq_uv changes), sg3b's HD textures through `TexService`
(the marker's texture is already identified by the scene frame's handles), float Gouraud/lit shading (the front end's `lit`, `light_dot`)
so the record dependence goes, and the near-plane/off-screen handling for very large polygons (float32 coverage is fine to about 1e5 dots).


### 9.9 SG4 back end, second half: perspective mapping, the 24-bit plane, HD textures drawn (sg4c, 30 Nov 2026)

Three additions to the enhanced path of 9.8, each a switch, all needing `sgl_enhanced = 1`. With every switch off nothing changes: the
24-bit plane is not written or read and the pixels are exactly 9.8's.

**Switches.** `[video] sgl_persp = 0|1` / `--sgl-persp`; `sgl_color24 = 0|1` / `--sgl-color24`; `hd_pack = DIR` / `--hd-pack DIR` (9.7;
the window loads it with its own `TexService`, `runtime/app/frontend.cpp` `HdPath`; runs with no window still hand it to texrep.cpp's
counting service); `hd_pool_mb = 128` / `--hd-pool-mb` (GPU memory of the HD pool).

**1. Perspective-correct mapping** (`F_PERSP` in the record, `fq_persp` in vdp1_fquad.hlsli). `vdp1_setup.cpp` sets the flag on a textured
float polygon whose four 1/w fit one plane (1/w is affine in screen position over a plane: fit it to the three corners spanning the
largest triangle, test the fourth, tolerance 0.5 % of the largest 1/w, all four 1/w positive). The dot's (s, t) then come from its
barycentric coordinates in the triangle it lies in (A-B-C or A-C-D, the coverage's diagonal), each weighted by its vertex's 1/w:
s = sum(l_i w_i s_i) / sum(l_i w_i). Gouraud follows the same (s, t). Other polygons, and all 2D distorted sprites (exact records, never float
polygons), keep VDP1's bilinear mapping. Measured (`--enh-compare persp`, 1x): battle 13.4 1,808,929 of 2,858,831 textured polygons took it
(63 %; the rest are near-clipped or not planar), town 319,781 of 319,781.

**2. The 24-bit colour plane** (`fb24`, gpu_shared.h `PL_*`). Beside the 16-bit sprite-layer words, one word a dot at the internal
resolution: 0 (the dot shows its word's own colour) or bit 31 | 0x00BBGGRR (the order VDP2's composition works in; bit 31 is the per-dot
"direct colour" flag). The word is written as always. `vdp2_compose.hlsl` takes priority, colour calculation and shadow from the word and
the colour from the plane where it is set; colour offset and the layer blending then run on it as on any colour. Written by:
- `sgl_color24`: an RGB polygon (its word has bit 15, and the sprite layer shows RGB words, SPCTL bit 5) with Gouraud: the corner values
  blended without the rounding to 5 bits, applied at 8 bits (value - 16 steps of 8, clamped);
- HD textures (below).

Blend rules (`plane_dot`, vdp1_rules.hlsli; the tile keeps `tdir` beside `tpix`): a replacing dot (replace, Gouraud, half luminance) takes
its source's plane value (half luminance halves it where the word is RGB); shadow halves the plane value below where its word is RGB;
MSB-on leaves it; **half transparency**: where both words are RGB and either side has a plane colour, the two are averaged at 8 bits (the
side without one as its word's colour expanded, 5 bits << 3) and the result is in the plane; where neither side has one, the 16-bit result
alone, as before; where a word is not RGB the source replaces, as apply_dot does. Lines of the exact path (sprites, 2D) never carry plane
colour of their own: they clear it where they replace and blend it where they are half-transparent. Mesh is plot_ok's dot pattern, unchanged.
SDL's D3D12 allows 8 read-only storage buffers a shader and the rasteriser was at 8, so the tile list now follows the per-tile ranges in one
buffer and the HD table sits at the start of the HD pool (a first build with 10 buffers drew nothing: the gate caught it).

**3. HD textures drawn.** The frontend binds each marker polygon's record partner (`enh::List::src_rec`) through its `TexService`
(`begin_frame` with the latched VRAM, `bind` per record) and passes `RenderOptions::fpoly_hd` (the host id where the pack has the image)
and `hd_fetch` to the renderer. `GpuRenderer::hd_acquire` keeps resident images in a **linear pixel pool**: one GPU buffer of
`hd_pool_mb` MB (default 128): HD_TAB_SLOTS (8,192) table slots of {first pixel, w, h, scale}, then the images' RGBA pixels. An image is
copied in on first use (the same transfer buffer and copy pass as VRAM's pages) and stays; when the pool or the table is full the polygon
is drawn from VRAM that frame and the pool is emptied before the next (`hd_stats.resets`, `pool_full`). In the shader (`fq_hd`) the colour
is the image at the polygon's (s, t) (flips applied), nearest, or with `texture_filter` the bilinear blend of the opaque pixels. The
ORIGINAL texel at the same place still decides whether the dot is drawn (transparent, end codes) and gives the 16-bit word (the palette
code for VDP2's priority and colour-calculation bits, or the RGB word); an HD pixel with alpha 0 leaves the dot's original colour;
Gouraud applies to an RGB word's HD colour at 8 bits; with high-speed shrink the HD texel follows the texel the shrink picked. Exact-path
sprites (K_QUAD / K_NORMAL) are not drawn from HD images (not done).

**Identity check** (`--enh-compare hd FILE`, window runs at 1x: each frame is rendered twice, enhanced without and with the pack, and the
16-bit frame buffers and the pictures compared). The pack is the `--tex-dump` of the same scenario, unchanged at scale 1 (battle 13.4: 8,728
textures; town: 846; a window run ends before the dump writes its manifest, so `tools/make_manifest.py` of the scratch folder wrote it).

| Run | Frames | 16-bit words that differ | Picture dots that differ | Largest channel difference | Plane dots | From HD (of textured polygons) |
|---|---|---|---|---|---|---|
| battle 13.4 | 8,887 | 0 | 3,572,093 | below 8 (all) | 182,403,451 | 1,450,218 of 1,452,382 |
| town | 3,218 | 0 | 6,188 | below 8 (all) | 35,722,174 | 222,130 of 222,338 |

Differences below 8 are the 5-bit to 8-bit rounding (half transparency and Gouraud at 8 bits). The first runs showed larger ones: HD
pixels with alpha 0 drawn black and high-speed-shrink polygons sampling another texel; both fixed (above). `--enh-compare color24`
(battle): 16-bit words identical in all 13,632 frames, 172,961,157 dots differ, all below 8; the plane held 319,445,475 dots.

**SYNTHETIC visible test.** The two textures enhanced polygons drew most (the run's `HD top` list): one recoloured (red and blue swapped),
one 2x upscaled with a bilinear filter (`make_syn.py`, not art). Pictures at 4x, without | with, in `Work/sf3pc/v2/sg4c/review/` (game
graphics: never committed). Pack hits: 1,176,651 of 5,432,573 battle polygons and 61,267 of 566,870 town polygons; the 16-bit words stayed
identical in every frame.

**Memory.** Battle identity pack: 3,173 images resident, 3.5 MB of the 128 MB pool, table 50,768 bytes (3.5 MB uploaded in all, pool never
full); town 114 images, 0.5 MB. `hd::HdPack`'s CPU cache (LRU, 256 MB cap) holds the same images decoded. The plane buffer is 4 bytes a dot
(0.5 MB at 1x, 8 MB at 4x, 32 MB at 8x), sized for the plane only while a switch that writes it is on (16 bytes otherwise).

**Timings** (D3D12, RTX 3060 Ti, window runs at 4x, no pacing; `frame_gpu_ms` median / p95 over all frames of battle 13.4). The machine was
lighter than for 9.8's 2.15 ms, so sg4b's build was run again now: sg4b enhanced 1.272 / 1.615 ms; this build enhanced, new switches off
1.339 / 2.180; persp + color24 1.298 / 1.649; persp + color24 + the identity pack (all textures HD) 1.372 / 1.745. Town enhanced 0.854 / 1.891.
Off costs about 5 % (a larger tile memory, more bound buffers).

**Checks** (everything new off, the final build): the GPU = CPU gate (D3D12) 65 of 65; quick runs with `--sgl-check`, gate E0 21,302/21,303,
2,652/2,653, 16,284/16,285, 15,352/15,353 equal; play checks PASS at 37,385 (p6b_s1_battle1), 2,655 (p6b_s2_save), 37,626 (p6b_s3_battle1).
The build is sg4b's units relinked (`--relink`) with this branch's platform: the game side is unchanged since sg4b.

**Not done / next.** Float Gouraud from the normals and the light (the record dependence goes), widescreen, 60 fps; HD for exact-path
sprites; Vulkan not run; the HD pool is emptied, not evicted by use, when full; no mipmaps for HD minification.

### 9.10 SGL's two caps under `--sgl-limits` (wideids1, 30 Nov 2026)

**What.** Since the game C of export 10b6a097 the caps (the points one mesh may have, the polygons one frame may hold) are two PC
variables, `sgl_cap_points` and `sgl_cap_polys` (`decomp/include/sf3.h`; read in `1st_sgl5.c` sgl_screen_init and the combat reset in
`1st.c`). The platform defines them (`p0/src/game_abi.cpp`; the lowering knows them as host variables, `HOST_VAR` in `m3/tools/ir_m3.py`)
and sets them in `sglbuf_apply`, at SSHON, before the first `sgl_screen_init`: always from 1ST's own words 0x06010150 (points) and
0x06010152 (polygons) as 1ST holds them (512 and 1,500 in S3; `--sgl-limits 0`, and any 1ST whose buffer table is not the verified one);
with `--sgl-limits 1`, once the buffers moved: 65,535 points and 32,767 polygons. The log line at the first SSHON names the values.

**Why 32,767 and not 65,535 (finding, measured).** The slave runs with GBR = 0x060FFC00, the master's own work area (probe around every
slave signal: GBR 0x060FFC00). Its "facing away" counter (`1st_sgl7.c:611`, `SGL_G16(136) += 1` per culled polygon) is therefore the HIGH
halfword of GBR+136 = 0x060FFC88, the polygon cap itself: during a frame the cap is the cap plus the polygons culled so far (cap 65,500
-> 65,501 -> back at the next signal; 65,535 -> 0 -> 65,535). On the Saturn that only makes the limit a little looser. With 65,535 the first
culled polygon wraps it to 0 and every later polygon of the frame is dropped: town_destonia drew 15 slave records in the whole run instead
of 570. Polygon caps 32,767 / 32,768 / 40,000 / 50,000 / 60,000 / 65,000 behave as the Saturn's caps (570 records, 2,652 tables);
65,500 loses polygons in frames with more than 35 culled; 65,534 and 65,535 lose nearly all. The points half (GBR+138) has no counter:
points 65,535 with polygons 1,500 is equal to the Saturn's run. 32,767 leaves room for 32,768 culled polygons a frame (VDP1 holds 16,381).
The game side can lift this by giving the slave's counter its own word (request in the handover).

**Checks (30 Nov, exe = this branch + export 10b6a097; quick runs with `--sgl-check`).**
- Limits off (no option), `--sgl-limits 0`: identical, and equal to the old numbers: E0 21,302/21,303, 2,652/2,653, 16,284/16,285,
  15,352/15,353, same end frames (41,895 / 11,499 / 39,279 / 40,000), the CD stall self-test's HANG line as always. The newer game C
  changes nothing in these runs.
- `--sgl-limits 1` (caps 65,535 / 32,767): the same four numbers and end frames. Gate E1 (`--sgl-native-check`, limits 1): opening_battle1_ai
  1,888,778 of 1,888,778 signals equal, town_destonia 276,876 of 276,876. DMA drops 0 (most entries in one table 867; 16,382 is the limit).
- With 65,535 polygons the runs differ (opening 43,516, town 11,500): the wrap above, not a timing change.
- SYNTHETIC: the Masked Pegasus (X8PC868.BIN) padded to 704 polygons (crash512's `pad_model.py`), battle 1: with a padded model as defender
  the game faults at frame 38,756 (unmapped read 0x07C528D9), identically with limits 0 and 1 (the Saturn's 512-polygon defender crash,
  phase 2); run to frame 38,699 it passes with E0 15,793/15,794 equal both ways. The same Pegasus with `--points 600` faults at the same frame
  38,756 as without points (the defender crash; a points-only mesh over 512 was not separable from it). The most polygons SGL queued in a frame: 1,276 (control, 512 polygons) and 1,193 (704, to frame 38,699),
  so 1,500 was not reached; a defender over 512 polygons and a points mesh over 512 wait for phase 2.
- `sglbuf`'s exit line now has "most polygons queued in a frame" (GBR+116's high half read when the frame's DMA table is done: a floor).

- Since export 78d7cdfc (phase 2) a combat model may have up to `pc_model_polys` polygons (0 = 512 with `--sgl-limits 0`, 640 with 1; since wideview, 2 Dec 2026, 512 with both: above 512 the far side's colour records cover the game's colour ramps, PC_NATIVE.md 24.4): the defender crash is gone (PC_NATIVE.md 24.2). SYNTHETIC scene with the monsters at 700 and the characters padded to their rooms: SGL queued 1,513 polygons in a frame at limits 1 (over the Saturn's 1,500), E0 equal, E1 1,742,718/1,742,718 equal, DMA drops 0.

### 9.11 HD textures complete: exact-path sprites, the pool's LRU eviction, the dump's manifest, Vulkan (sg4d, 30 Nov 2026)

9.9 drew pack images only on the enhanced path's float polygons. Now every textured command the GPU renderer draws can take one: normal,
scaled and distorted sprites (2D characters, menus, text windows, effects). It does not need `sgl_enhanced`: the window loads `hd_pack` itself
(`runtime/app/frontend.cpp`, `g_hd`) whatever the switches are, and the 24-bit plane is on whenever a pack is loaded or `sgl_color24` is 1.
With no pack and the switches at 0 nothing changes.

**Keys.** Checked first: `scene::tex_parse` (texkey.cpp) keys the command types 0 (normal sprite), 1 (scaled sprite), 2 and 3 (distorted
sprite) and no others; types 4-7 (polygon, polylines, line) carry no texture. So every kind that carries a texture already had a key and
host id (9.7); nothing new is keyed.

**How.** `RenderOptions::hd_cmd` is called by `vdp1_setup` (`Vdp1SetupOptions::cmd_hd`) for each textured exact-path command with its 32
bytes (the list in VDP1's memory or the host list, the same call); the frontend's `hd_cmd_cb` keys it with its `TexService`
(`begin_frame` once a frame on the latched VRAM, `bind`), looks the key up in the pack and returns the host id; `GpuRenderer::hd_acquire`
makes the image resident and the record gets its pool slot + 1 in `XQ_HD` (= `C_THICK`, free for K_QUAD / K_NORMAL). Float polygons go as in
9.9. In the shader (`vdp1_raster.hlsl`): the rasteriser combines a command's lines with shared-memory atomics (the line that wins a dot is
the later one), which cannot carry a 24-bit colour with the 16-bit word, so a command with a slot runs its lines a second time (`hd_item`):
the dot whose line won keeps its HD colour in a tile array (`thd`), which `resolve` gives to `plane_dot` with the word; the order-dependent
half-transparency path (`seq_line`) computes it with the dot. The HD colour (`exact_hd`, vdp1_fquad.hlsli) is `fq_hd`'s at the dot's
continuous texel position (the line walk's (ii + 1/2) x width / dots along the line, the line record's continuous row down the lines; the
texel the high-speed shrink picked for such lines). Without the texture filter the position is kept inside the texel the original picks (VDP1's
stepping rule and the continuous position can differ at 1x), so an identity pack shows the original; with the filter the blend is free of
texel borders. As for float polygons the original texel decides whether the dot is drawn and gives the 16-bit word (priority, colour
calculation); alpha 0 leaves the original colour; Gouraud applies at 8 bits to RGB dots; half transparency, shadow, half luminance and MSB
go through `plane_dot` as in 9.9. Cost: a second pass over the command's lines only for commands that have a pack image.

**LRU pool.** `GpuRenderer` keeps free spans of the pool (first fit, merged on free) and a use order. When an image does not fit (or the 8,192
table slots are used) the least recently used image that the frame being made has not used is dropped (`hd_evict_one`; its table slot returns),
and so on until it fits; if nothing droppable is left the draw uses the original that frame and the image is tried again the next
(`HdStats::pool_full`, `evicted`). Nothing is emptied but a new buffer. `hd_pool_mb` now takes 1-2048.

**`--tex-dump` in window runs.** The window ends with `_exit`, so texrep.cpp's atexit report never ran: `texrep_finish()` (new, texrep.cpp)
is called by the window's `scene_report` before the exit and writes the manifest (and the report). Battle 13.4 wrote 8,729 textures and
its manifest. sg4c's scratch `make_manifest.py` is no longer needed.

**Test hooks.** `--enh-compare hdx FILE` (new): the exact list from VDP1's memory, no float polygons, without | with the pack, 1x. `hd`
and `hdx` lines now carry a picture hash per frame; with `--hd-pool-mb N` a second renderer with the default 128 MB pool draws the same
frames and the pictures are compared (`against the default pool`). `SF3PC_HD_TRACE=FILE` lists each keyed exact command (frame, key, size,
type, position).

**Identity pack** (the run's `--tex-dump` loaded back at scale 1; window runs at 1x, each frame rendered without and with the pack, build of
the final code; the window skips frames when it is behind, so fewer frames were compared than in 9.9):

| Run | Frames | 16-bit words that differ | Picture dots that differ | Largest channel difference | Exact-path commands from HD (float polygons from HD) |
|---|---|---|---|---|---|
| battle 13.4, enhanced (`hd`) | 2,985 | 0 | 244,797 | below 8 | 35,555 (347,561) |
| town, enhanced (`hd`) | 2,369 | 0 | 9,733 | below 8 | 18,046 (122,074) |
| battle 13.4, exact list only (`hdx`, `sgl_enhanced` 0) | 1,920 | 0 | 35,885 | below 8 | 12,741 |
| town, exact list only (`hdx`) | 1,440 | 0 | 4,663 | below 8 | 17,600 |

The first build mapped by the continuous position alone and differed by more than 64 in 429 dots of a short town run (a scaled sprite where
VDP1's stepping picks the neighbouring texel); the in-texel clamp above removed that. A debug run that painted the HD dots blue showed
the fairy sprite and the window of the save screen and nothing else.

**Eviction.** `--hd-pool-mb 1` against the 128 MB default, same frames, pictures compared dot for dot: battle 13.4 1,656 frames, all
identical, 4,304 images dropped for room, 0 draws fell back; town 1,355 frames all identical (1 dropped: its working set is small).

**SYNTHETIC visible test.** Recoloured (red and blue swapped, not art): the four to eight 8x8 border textures of the windows and, in
battle 13.4, five unit-sprite textures (the pegasus rider). Pictures at 4x, without | with, in `Work/sf3pc/v2/sg4d/review/`
(README.md; game graphics, never committed): town save-select windows (frame 8101) and the battle 13.4 status windows and rider
(frame 16721). Shapes, priorities and VDP2 effects are unchanged.

**GPU = CPU gate** (everything off, `vdpgpu --pick-vram --pick-fb --pick-vram-split --pick-vram-cmd`, final shaders): D3D12 65 of 65;
**Vulkan** (`--driver vulkan`, NVIDIA GeForce RTX 3060 Ti): 65 of 65. SDL's GPU API started Vulkan without trouble on this machine.

**Checks** (everything new off, no pack; the final exe, `Work/sf3pc/v2/sg4d/`: `quick.log`, `runs_us.log`): quick runs with `--sgl-check`, gate E0
21,302/21,303, 2,652/2,653, 16,284/16,285, 15,352/15,353 equal; play checks PASS at 37,385 (p6b_s1_battle1), 2,655 (p6b_s2_save), 37,626
(p6b_s3_battle1). The build is sg4c's units relinked (`--relink`) with this branch's platform: the game side is unchanged.

**Timings** (D3D12, RTX 3060 Ti, window runs at 4x with `sgl_enhanced` 1, no pacing, battle 13.4; `frame_gpu_ms` median / p95; the machine was shared
with other jobs and the window draws a different set of frames in each run, so each run is also given over the frames all three runs
drew). First set (no pack, identity pack, identity pack with `--hd-pool-mb 1`): all frames 1.728 / 2.810 (38,452 frames), 1.130 / 2.060 (6,363),
2.822 / 13.669 (14,410); common 5,581 frames 1.834 / 5.001, 1.128 / 1.881, 1.147 / 3.034. Second set (run in the other order): 1.769 / 3.123
(35,937), 1.738 / 13.293 (9,765), 1.101 / 2.546 (5,023); common 3,685 frames 1.300 / 3.144, 1.536 / 3.416, 1.095 / 2.292. The two sets
disagree on which run is fastest, so the drawing cost of the pack (sprites included) is inside the noise: no cost visible. What does show: with a pack
the window draws far fewer frames (6,363-14,410 against 36-38 thousand) and the mean interval between drawn frames is 11-18 ms against 3.4 ms with
the median unchanged: a pack file is decoded (PNG inflate) on the render thread the first time its texture is drawn (3,091 images in the battle run),
and the VRAM diff and keying of each frame run there too. A hitch of this kind is next to fix (decode ahead or on another thread).

**Not done / next.** No mipmaps for HD minification; HD for the film player's frames and for VDP2 layers is not part of this (textures
of VDP1 only); the gap-filling dot of a diagonal line step takes the HD colour of the dot after it, as the word does; Vulkan was run on the
gate only (the window runs were D3D12).

### 9.12 HD packs without hitches: decoding on worker threads, preload, the frame's upload budget (hdstream, 30 Nov 2026)

9.11 found that a window run with a pack loaded drew 6-15 thousand of 40,000 frames, with a mean interval of 11-18 ms against 3.4 ms. The cause was
measured first (below), then the pack's loading was taken off the render thread.

**Where the time went** (`--hd-sync 1`, the old way: `hd_fetch` reads and decodes the PNG on the render thread when the image is first drawn; D3D12, scale 4,
`sgl_enhanced` 1, no pacing; the build's own timers, printed as the `HD load:` line at the end of a run). It is the file read, not the decoding:

| Run (old way, cold files) | Images loaded on the render thread | File read | PNG decode | Frames drawn (no pack: 37,504 / 11,475) |
|---|---|---|---|---|
| battle 13.4, identity pack | 453 | 88,711 ms | 13 ms | 6,158 |
| battle 13.4, 4x pack | 453 | 119,410 ms | 76 ms | 5,262 |
| town, identity pack | 152 | 18,327 ms | 7 ms | 6,132 |
| town, 4x pack | 152 | 24,695 ms | 50 ms | 6,102 |

The file read (`fopen` + `fread`, 60-260 ms a file) is 1,000 times the decode: on this machine the first read of a file is slow (the disk is shared with other jobs,
and files written minutes before are scanned on first open). The same runs repeated with the files in the system cache (`r2_t_p4_sync`): 62 ms of read, 152 ms of decode,
11,332 frames drawn, no hitch. So the hitch is the cold read, blocking the render thread; decoding is a smaller part (the first build, before the faster decoder, spent
7.9 s decoding 15,099 images of the 4x battle pack on the render thread, 598 MB decoded in all against the 256 MB CPU cache). The VRAM diff and keying
stay on the render thread: with a pack, 1.0-1.2 s (diff) + 0.4-0.5 s (exact commands) + 0.8-1.1 s (polygons) over the 40,000-frame battle run (about 0.07 ms a frame), 0.1-0.4 s in town.

**What was built.**
- `hd::HdPack` (hdpack.cpp) has decoder threads (`start_workers(n)`, below-normal priority). The render thread owns the cache; the workers read the file and decode
  it (`png_decode`) and hand the image back through a queue; `poll(key, pending)` returns the image if it is cached, else queues it (requests are served before the preload's
  queue) and answers `pending`. `TexService::hd_poll` is the service's call.
- `HdFetch` (gpu_renderer.h) now returns 1 / 0 / -1 (the image / the pack has none / not ready). On -1 `hd_acquire` returns 0: the draw uses the original texture
  and asks again next frame (`HdStats::pending`, no "none" is remembered). A pop-in of the HD image a few frames later is the whole visible effect.
- A frame copies at most `GpuRenderer::hd_upload_budget_mb` (16) MB of ready images into the pool; the rest wait one frame (`budget_frames`: frames that spent it; 0 in every run below).
- **Preload.** `[video] hd_preload` (`--hd-preload 0|1`): 1 queues the whole pack, in key order, on the workers when the window starts, the game running meanwhile, as much as fits
  `hd_pool_mb` (the decoded sizes come from the manifest: w x h x scale^2 x 4); 0 is streaming (decode when first drawn). Empty = auto: 1 when the pack's decoded size fits `hd_pool_mb`, else 0.
  With preload the decoded images stay in RAM (CPU cache `max(256 MB, hd_pool_mb + 16)`), streaming keeps at most 256 MB. Threads: `clamp(cores / 2, 2, 8)` (`--hd-threads N`);
  they mostly wait for the disk.
- **Faster PNG decoder** (png.cpp; the threads share it): inflate with a 10-bit table for the common codes and a 64-bit bit buffer, direct match copies, the row filter chosen once a
  row, RGBA PNGs copied as words. Same output as before: 212 PNGs in 4 colour types x sizes 1x1-1024x512 x stored / fast / default / best, and the palette depths 1-8, plus both 4x packs
  (9,575 files), equal to Python's PIL decode CRC for CRC (`...\v2\hdstream\pngtest\check.py`); a CPU-only decode of the whole 4x battle pack (156 Mpix) went from 5.6 s to 3.8 s
  on one core, the town 4x pack from 0.75 s to 0.40 s. (`crc32_of` and the fixed-Huffman tables are now initialised once, `std::call_once`.)

**Determinism (what the tests use).** `--hd-sync 1`, and automatically `--enh-compare`, `--sgl-enhanced-check` and `--enh-pics` (unless `--hd-sync 0` forces the threads), keep the old way: no
threads, each image is read and decoded on the render thread when it is first drawn, no upload budget. Every frame then has its images the moment it is drawn, the same each run. (Preloading
the whole pack before the first frame was the other option; it would make every test wait for the whole pack, and it is not needed.) Headless runs (no window) use texrep.cpp's counting service
and are unchanged. The play checks, quick runs and the GPU gate run with no pack.

**Numbers.** Window runs, D3D12 (RTX 3060 Ti), scale 4, `sgl_enhanced` 1, no pacing, battle 13.4 (40,000 frames) and town (11,500); `pk_b1`/`pk_t1` are the identity packs (a `--tex-dump` of the same
run as a scale-1 pack: 8,729 / 846 images), `pk_b4`/`pk_t4` the SYNTHETIC 4x packs (every image up-scaled 4x, nearest; not art, never committed; 598 MB / 63 MB decoded, so
the 128 MB pool holds only the images in use). "p4 auto" = no `hd_preload` set (the 598 MB battle pack does not fit 128 MB: streaming; the 63 MB town pack fits: preload). The machine was shared and loaded, so the
runs differ from each other by more than the pack costs; the set below is the first (files cold), the second is the repeat (files in the system cache).
Interval = time between drawn frames, not counting the first and the last frame. Logs and frames.csv: `...\v2\hdstream\r_*` and `r2_*`.

First set (battle 13.4):

| Run | Frames drawn | Interval mean / median / p95 / max (ms) | frame_gpu_ms median / p95 | Render thread: file read + decode (ms) | Workers: file read + decode (ms) | Draws that used the original (image not ready) |
|---|---|---|---|---|---|---|
| r_b_nop | 37504 | 3.15 / 2.75 / 5.77 / 444 | 1.704 / 2.680 | - | - | - |
| r_b_p1_sync | 6158 | 16.47 / 1.91 / 3.71 / 14254 | 1.199 / 1.675 | 88711 + 13 | 0 + 0 | 0 |
| r_b_p1_auto | 38777 | 4.00 / 3.82 / 5.81 / 3093 | 2.196 / 3.080 | 0 + 0 | 465036 + 122 | 45387 |
| r_b_p4_sync | 5262 | 23.75 / 1.64 / 3.32 / 24016 | 1.143 / 1.752 | 119410 + 76 | 0 + 0 | 0 |
| r_b_p4_auto | 38360 | 2.85 / 2.60 / 4.57 / 1994 | 1.968 / 2.641 | 0 + 0 | 766296 + 1379 | 2388281 |
| r_b_p4_pre | 39488 | 2.79 / 2.57 / 4.87 / 164 | 2.024 / 2.817 | 0 + 0 | 2791 + 2170 | 22578 |
| r_b_p4_str | 38015 | 2.66 / 2.42 / 4.35 / 1894 | 1.984 / 2.742 | 0 + 0 | 1400 + 1913 | 24198 |
| r_b_p4_pre768 | 38832 | 2.32 / 2.25 / 3.49 / 177 | 1.959 / 2.672 | 0 + 0 | 306857 + 1339 | 14380 |

First set (town):

| Run | Frames drawn | Interval mean / median / p95 / max (ms) | frame_gpu_ms median / p95 | Render thread: file read + decode (ms) | Workers: file read + decode (ms) | Draws that used the original (image not ready) |
|---|---|---|---|---|---|---|
| r_t_nop | 11475 | 2.12 / 1.82 / 3.54 / 291 | 1.019 / 2.229 | - | - | - |
| r_t_p1_sync | 6132 | 5.31 / 1.95 / 4.32 / 5305 | 1.248 / 2.682 | 18327 + 7 | 0 + 0 | 0 |
| r_t_p1_auto | 9133 | 3.19 / 2.34 / 4.72 / 4230 | 1.419 / 3.096 | 0 + 0 | 76977 + 17 | 34 |
| r_t_p4_sync | 6102 | 5.84 / 1.58 / 3.25 / 7717 | 1.149 / 1.803 | 24695 + 50 | 0 + 0 | 0 |
| r_t_p4_auto | 10883 | 3.34 / 2.99 / 5.72 / 459 | 1.528 / 3.439 | 0 + 0 | 112423 + 166 | 113 |
| r_t_p4_str | 9414 | 3.93 / 3.16 / 6.16 / 4641 | 1.585 / 3.501 | 0 + 0 | 104 + 227 | 1660 |

Repeat (files warm):

| Run | Frames drawn | Interval mean / median / p95 / max (ms) | frame_gpu_ms median / p95 | Render thread: file read + decode (ms) | Workers: file read + decode (ms) | Draws that used the original (image not ready) |
|---|---|---|---|---|---|---|
| r2_b_nop | 38971 | 2.79 / 2.33 / 4.81 / 989 | 1.574 / 2.387 | - | - | - |
| r2_b_p4_pre | 39158 | 3.03 / 2.86 / 4.73 / 369 | 2.070 / 2.787 | 0 + 0 | 310299 + 1819 | 143085 |
| r2_b_p4_str | 38885 | 2.43 / 2.32 / 3.94 / 358 | 1.976 / 2.714 | 0 + 0 | 1827 + 1780 | 24206 |

| Run | Frames drawn | Interval mean / median / p95 / max (ms) | frame_gpu_ms median / p95 | Render thread: file read + decode (ms) | Workers: file read + decode (ms) | Draws that used the original (image not ready) |
|---|---|---|---|---|---|---|
| r2_t_nop | 10717 | 3.45 / 3.05 / 5.59 / 2196 | 1.371 / 2.945 | - | - | - |
| r2_t_p4_sync | 11332 | 2.80 / 2.49 / 5.46 / 190 | 1.349 / 3.241 | 62 + 152 | 0 + 0 | 0 |
| r2_t_p1_auto | 11343 | 2.49 / 2.21 / 4.27 / 113 | 1.353 / 2.988 | 0 + 0 | 101 + 32 | 0 |
| r2_t_p4_auto | 11345 | 3.35 / 3.12 / 5.42 / 231 | 1.498 / 3.209 | 0 + 0 | 69 + 224 | 0 |
| r2_t_p4_str | 11362 | 3.19 / 3.04 / 5.26 / 180 | 1.451 / 3.041 | 0 + 0 | 85 + 218 | 1608 |

Reading them: with the old loading (`*_sync`) the cold files cost 18-119 s of render-thread time and the window drew 5-6 thousand frames (the 9.11 finding, reproduced); with the workers
(`auto`, `pre`, `str`) the window draws 38-39 thousand of 40,000, within the run-to-run spread of the no-pack run (37.5-39.0 thousand), and the render thread spends 0 ms in file reads and decodes.
What the pack still costs is the GPU's: `frame_gpu_ms` median about +0.3-0.5 ms (1.70 to 1.97-2.02 in the first set, 1.57 to 1.98-2.07 in the repeat: the second pass over the sprites that have an image,
9.11, and the keying). The mean interval with a pack is 2.3-3.0 ms against 2.8-3.2 ms without in the same sets, i.e. the same within the noise. Single stalls of 2-5 s appear in a few runs, with and without
a pack (the machine: the frame itself took 10-20 ms; 4,230 ms in `r_t_p1_auto`, 4,641 ms in `r_t_p4_str`, 2,196 ms in `r2_t_nop`).
The workers' cost is the pop-in: "draws that used the original" counts the commands drawn from the original texture because the image was not ready. Streaming, 24 thousand in the battle runs
(24,198 and 24,206), 1,608-1,660 in the town runs; preload reads files nobody has asked for yet and they compete with the asked-for ones, 14-143 thousand in the battle runs; 2.4 million when
every file read took 85-260 ms (`r_b_p4_auto`, cold disk, 9,046 images asked for). With the files in the cache the town runs draw 0 such commands. Preload with a pool as big as the pack
(`r_b_p4_pre768`, 768 MB pool, the whole 598 MB pack): 14,380 draws from the original, 38,832 frames, 1.3 s of worker decode, 307 s of thread time in file reads over 8 threads.

**Checks** (the final exe, `...\v2\hdstream\build\sf3pc64.exe`, built after the last code edit):
- Identity pack, `--enh-compare` (the pictures made with and without the pack, 16-bit words and picture): 16-bit words differ in **0** frames of all; every picture dot differs by less than 8.
  battle `hd` 1,805 frames, 448 dots; town `hd` 1,876 frames, 292 dots; battle `hdx` (exact list only) 2,046 frames, 1,754 dots; town `hdx` 2,391 frames, 7,515 dots (`i_b i_t x_b x_t`). Fewer frames than 9.11's (2,985 and so on):
  these are the old loading, cold reads again, so the window skipped more frames.
- The same check with the threads on and nothing preloaded (`--hd-sync 0 --hd-preload 0`, so many draws use the original and the image arrives later; the identity pack makes both the same picture): battle 11,001 frames, 16-bit words differ in 0,
  5,198,932 dots differ, all by less than 8 (`a_b`).
- Pool check, `--hd-pool-mb 1` against the default 128 MB (second renderer, same frames, pictures compared): battle 2,337 frames all identical, town 2,668 all identical (`e_b e_t`; the 1 MB pool dropped images for room as in 9.11).
- GPU = CPU gate (no pack, everything off): D3D12 **65 of 65**, Vulkan **65 of 65** (`gate_d3d12.log`, `gate_vulkan.log`).
- Quick runs with `--sgl-check` (E0): 21,302/21,303, 2,652/2,653, 16,284/16,285, 15,352/15,353 equal, as before (`quick.log`).
- Play checks PASS at 36,345 (p6b_s1_battle1), 2,850 (p6b_s2_save), 40,137 (p6b_s3_battle1), the expected frames for export d9c877af (`runs_us.log`).
- The build is combined9's (export d9c877af) relinked (`--relink`) with this branch's platform.

**Not done / next.** The pack is read file by file: one archive file, or ordering the preload by the scene's need (the preload is in key order; the draws that ask first are served first), would cut the cold-disk wait
further. No upload of preloaded images ahead of use (they are copied to the pool when first drawn, within the frame's budget). HD for the film player and VDP2 layers is still not part of this.
The runs here were on a shared machine; a quiet one would show the pack's GPU cost (+0.3-0.5 ms a frame) more cleanly. Vulkan was run on the gate only.

### 9.13 Cracks between quads above 1x in the exact path, and the Nx check (seamfix, 1 Dec 2026)

**What the exact path does above 1x** (`vdp1_setup.cpp` `Builder::quad`): a rectangle (sprites, windows, bars) covers the scaled blocks of the dots it
covered; any other quad (3D geometry as distorted sprites) keeps its vertices at the dots' block centres, `v * S + (S - 1) / 2`, and each of its
scan lines is one dot thick. **The bug**: two such quads whose shared edges are one dot apart at 1x (they touch) are S - 1 dots apart at Nx, so
whatever is below shows through between them: in the `44_S3jp_eki_no_Jashinguu_Japan_state` snapshot the lower edge of command 448 (quad
(167,198) (239,222) (250,205) (179,184)) and the upper edge of command 454 ((167,214) (238,238) (239,222) (167,199)), x 167-239, under the crates;
dotted blue at 2x, solid at 4x and 8x, black with texture filtering (the layer below, then the back screen).
Not CRT, mesh or the output filters, and not the texture edge (the quads' own pixels were right).

**Fix**: `F_EDGEFAT` (gpu_shared.h): an opaque (replace-like, not half transparency / shadow / MSB-on) non-rectangular quad above 1x has `S / 2` lines
after its own, copies of its first and last scan line moved outward along the minor axis by 1 .. (S - 1) / 2 dots one way or 1 .. S - 1 - (S - 1) / 2
the other (the edge line stands at the centre of its block of 1x dots), so every edge covers the whole block as at 1x. The first try drew
S - 1 copies both ways: the copies moving inward overwrote the interior with the edge's texel row (window shadows grew thick); outward only is
what shipped. Bounding box and tile binning grow by S. 1x is unchanged. Off with `VDPGPU_EDGEFAT=0`. (The enhanced path's float polygons share exact
vertices between neighbours and are drawn by coverage; see below.)

**The Nx check** (`vdpgpu --nx`, gpu README): the VDP1 framebuffer at Nx, box-reduced, against the 1x framebuffer: dots outside the range of
the 3 x 3 neighbourhood by more than 16 (8-bit units). `tools/nxsummary.py` totals and ranks. Over the 65 snapshots of the vdp_ref batch, D3D12:

| | snapshots with odd dots | total odd dots | worst snapshot |
|---|---|---|---|
| 2x before | 51 | 8,533 | 838 (`42_S3jp_ki_no_Jashinguu_Japan_state6`) |
| 2x after | 51 | 8,306 | 801 (same) |
| 4x before | 51 | 8,527 | 910 (same) |
| 4x after | 51 | 7,993 | 832 (same) |

Snapshot 44 (the crack): 267 -> 254 at 2x, 299 -> 244 at 4x (the crack was about 55 dots at 4x). The count is not zero on a correct picture: finer geometry
(rotated sprites, text, arrows), texture rows and columns the 1x shrink skips and Nx keeps (for example a bright row of a 64 x 7 bar texture drawn in 6 rows at
1x: row 2 is skipped at 1x and shows at 4x), the same for the HUD's bars. Not fixed (the Nx rule of 9.x: texel steps by dot centres), listed for the owner.
Some snapshots got slightly worse with the fix (4x: `64_S2jp_ta_Miko_Japan_Rev_A_state130` 227 -> 277, `45_S3v25_GS_9203_V1_001_state11` 120 -> ~190,
`40_W_runs_sc48_load_state` 118 -> ~185): the top edge of the counters in town, where an edge that is a slope of the staircase in 1x gets a solid
row at Nx where 1x had a dotted one.

**Enhanced path** (`sgl_enhanced` 1): window runs of battle 13.4 at 4x and 1x, shots at frames 16720, 20000, 24000, 28000, 32000, 36000 (both shots box-reduced to 320 x 240,
the same neighbourhood test, threshold 16): odd dots 90 / 116 / 159 / 0 / 114 / 0 enhanced against 148 / 172 / 201 / 0 / 186 / 0 with the exact path (the two
frames at 0 are almost black). No crack or line along a polygon edge in the enhanced pictures (float polygons share exact vertices and are drawn by coverage);
what is marked is the same finer detail as in the exact path. Six frames of one battle, not a sweep.

**Checks on the final code**: GPU = CPU at 1x D3D12 65 of 65, Vulkan 65 of 65; play checks PASS at 36,345 / 2,850 / 40,137 (export d9c877af); quick runs with `--sgl-check`
E0 equal 21,302/21,303, 2,652/2,653, 16,284/16,285, 15,352/15,353 (as before). Not fixed: the same crack on the two side edges of a quad (the lines' ends), dotted
edges along staircases, and texture rows the 1x shrink skips (a design choice); crops and counts in the seamfix handover.


### 9.14 Nx above 1x follows the 1x picture: side edges, the 1x quad's lines, the 1x dot's texel (nxfix2, 1 Dec 2026)

**The rule** (the exact path above 1x): the Nx picture has what the 1x picture has, only finer, and nothing the 1x picture does not have. 1x is unchanged
(GPU = CPU 65 of 65). Three artifacts that 9.13 listed as not fixed are fixed; the code and the switches are in the gpu README ("nxfix2").

1. **Side-edge cracks** (vertical dotted lines at building corners and walls; `20_W_runs_s03900_state`, `42_S3jp_ki_no_Jashinguu_Japan_state6`): the crack of 9.13 on the two
   edges that end the scan lines. `F_SIDEFAT`: an opaque non-rectangular quad's scan lines are extended along their own axis to the ends of the 1x blocks their end points
   lie in; the extra dots continue the same line, and the texture columns, the Gouraud ramp and the filter position use the extended line, so a 1:1 distorted sprite gets
   whole texels as a rectangle does. (Extending the line itself, not drawing copies sideways, kept the columns and the Gouraud right.)
2. **Dotted sloped edges** (roof edges in `20_W_runs_s03900_state`, the dais edge in `42_...`): the cause was not the staircase of the edge but the lines' end points. A 1x scan
   line runs between two end points rounded to whole dots, up to half a dot off the ideal edge, and the line between them up to a whole dot off in the middle of a long
   line; the Nx lines ran along the ideal edge, so texture bands and edges sat up to a dot away from the 1x ones (a 1x dot with no colour like it in its neighbourhood). `F_SNAP`:
   Nx line `S * i1 + r` runs between the points `r / S` of the way from the 1x lines' end points (at their dots' centres): the finer lines pass through the dots the 1x lines
   pass through. Rectangles are unchanged (their vertices are on dot edges).
3. **Texture rows and columns the 1x picture skips** (a 64 x 7 bar drawn 6 rows high; the HUD's name bar at 4x): `F_TEX1X`: when the 1x quad shrinks the texture (more texels
   than dots across the row or the column), an Nx dot takes the texel its 1x dot takes (row of the 1x line it lies in, column by the 1x dot along the 1x line). Enlarged
   textures are not changed (dot-centre rule, whole texels at Nx). **Open for the owner**: `VDPGPU_TEX1X=2` makes enlarged textures follow the 1x dot as well; the
   picture then has the 1x picture's texel steps at S times the dots, and the Nx check drops by half again (numbers below). HD images keep their sample inside the picked
   texel (the position runs across it as the sub-dot runs across its 1x dot). RGB textures with texture filtering (`tex=1`) keep their continuous position (smooth).

**Nx check** (D3D12, 65 snapshots of the vdp_ref batch, `vdpgpu --nx --scales 2,4`; "before" = 3eac951, seamfix's final code):

| | snapshots with odd dots | total odd dots | worst |
|---|---|---|---|
| 2x before | 51 | 8,298 | 799 (`42_S3jp_ki_no_Jashinguu_Japan_state6`) |
| 2x after | 48 | 2,408 | 258 (`20_W_runs_s03900_state`) |
| 4x before | 51 | 7,987 | 828 (`42_...state6`) |
| 4x after | 48 | 2,095 | 272 (`20_W_runs_s03900_state`) |
| 2x / 4x with `VDPGPU_TEX1X=2` | 48 / 46 | 1,146 / 774 | 63 / 59 |
| 2x / 4x with `--filter` (tex=1) before | 51 | 2,924 / 2,676 | 544 / 520 |
| 2x / 4x with `--filter` after | 48 | 1,815 / 1,581 | 268 / 245 |

Steps (4x, total odd dots): seamfix's code 7,987; side edges + 1x texels 2,464; with the 1x end points 2,095. With each alone (2x, before the end points):
1x texels only 3,684 (without the side edges), side edges only 7,460 (without the texels). Snapshot 44: 254 -> 19 (2x), 244 -> 12 (4x). seamfix's three that
got worse at 4x (`64_S2jp_ta_Miko_Japan_Rev_A_state130`, `45_S3v25_GS_9203_V1_001_state11`, `40_W_runs_sc48_load_state`): 280 -> 55, 191 -> 18, 185 -> 17 (2x: 247 -> 55, 149 -> 13,
158 -> 17; their values before seamfix's own fix: 227, 120, 118 at 4x). **No snapshot's count rose** without texture filtering (2x and 4x, 65 of 65). With tex=1
(`--filter`) some rose slightly: 2x `56_S1jp_o_Kyoshin_Japan_Rev_A_state4` 87 -> 96, `59_S2t24_Scenario_2_Rev_A_T24_state78` 73 -> 82, `22_W_runs_end_state` 26 -> 32, `31_S2t24_cenario_2_Rev_A_T24_state316` 40 -> 44;
4x `59_...state78` 63 -> 73, `29_W_runs_f025300_state` 72 -> 77, `22_W_runs_end_state` 24 -> 27 (the per-snapshot list is in the nxfix2 handover). The mean absolute difference between the
box-reduced Nx framebuffer and the 1x one over the batch fell from 3.21 to 2.03 (4x), 3.30 to 2.23 (2x), and no snapshot's rose. Black dots (nothing drawn) where 1x has a colour: 171,743 -> 101,221 (4x).
Cost: the 1x frame is unchanged; Nx frames of the exact path got longer by about 10 % (`vdpgpu --time 30`, minimum, four snapshots: 2x 0.82-0.96 ms before, 0.85-1.06 after; 4x 1.64-2.42 before,
1.83-2.46 after; 8x 5.1-7.6 before, 5.7-8.5 after): under 1 ms at 8x.

What stays in the count: finer geometry (rotated sprites, text, arrows), enlarged textures whose texel steps the 1x rule puts up to half a texel away, and the tex=1 pictures.
**Look at** the left walls of foreshortened buildings in `20_W_runs_s03900_state`: they now show the 1x picture's coarse texel stripes (the 1x skips most texel columns there)
at Nx too, as the rule says; with the old rule they were smooth and had texels the 1x does not show. If that is not wanted, `VDPGPU_TEX1X=0` turns the rule off.

**Tools**: `vdpgpu --nx --nx-fb --out DIR` also writes the VDP1 framebuffers (`NAME_fb1x.png`, `NAME_fbNx.png`); `VDPGPU_NXPROBE=x0,x1,y0,y1` (with `VDPGPU_DEBUG=1`) prints the Nx
dots of those 1x dots with the writing record.

**Checks on the final code** (4ecae17 + docs): GPU = CPU at 1x D3D12 65 of 65, Vulkan 65 of 65 (`--pick-vram --pick-fb --pick-vram-split --pick-vram-cmd`); full build = combined9's relinked with the
new shaders; play checks PASS at 36,345 / 2,850 / 40,137 (export d9c877af); quick runs with `--sgl-check` E0 equal 21,302/21,303, 2,652/2,653, 16,284/16,285, 15,352/15,353 (as before).
Crops (before | after at 2x, 4x and tex=1) and the per-snapshot list are in the nxfix2 handover; game graphics, not committed.


### 9.15 Mip levels for HD pack images (hdmip, 1 Dec 2026)

**Why.** A pack image drawn much smaller than its own size (a 4x pack's texture on a far-away polygon, a shrunk sprite, or a 4x pack shown at 2x or 1x) was sampled nearest (or
bilinear with the texture filter): one pixel of the block it covers, so the picture grains and shimmers as the camera moves. Now each image can carry its smaller versions (mip levels)
and the shader takes the level that matches the screen footprint.

**Switch.** `[video] hd_mipmaps = 1|0`, `--hd-mipmaps 0|1` (the command line wins); default **1**. 0: no chain is built or uploaded; the pictures and the pool are exactly those of 9.12.
Images of a scale below 2 get no chain by default (a scale-1 pack holds no more than the original does; see the identity check). `SF3PC_HD_MIP_MINSCALE=1` (test) gives them one.

**Chain** (`hd::mip_build`, hdpack.cpp). Built when an image is decoded, on the decoding thread (the worker threads when they run; the render thread never builds one). Level k is
ceil(level k-1 / 2) a side, down to 1 x 1. A dot is the mean of the opaque dots (alpha > 0) of its 2 x 2 block, in the stored 8-bit values (no gamma step); a block with no opaque dot
is alpha 0, otherwise the alpha is the block's largest. So a clear dot never bleeds its colour into a level, and a fully clear block stays clear: the shader then keeps the dot's
original colour, as at level 0. The chain follows level 0 in `HdImage::rgba` (`levels`), in the pool (`hd_acquire` counts all the words; the table's fourth word is
`scale | levels << 8`) and in the CPU cache (`HdImage::bytes()`; the preload's size test uses it too).

**Level choice** (`fq_hd` in vdp1_fquad.hlsli). A compute shader has no derivatives, so the footprint is computed: `fp` = how many original texels one internal dot spans.
- Float path (`fq_dot`, sg4b's K_FQUAD): the map's (s, t) one dot to the right and one dot down, by the same function the dot used (perspective or bilinear), as texel vectors;
  `fp` is the longer. The level is `log2(fp * scale)` (pack pixels a dot spans), clamped to the chain; the two nearest levels are blended (each sampled as level 0 is: nearest, or the opaque
  pixels' bilinear blend with the texture filter), so there is no jump where the level changes.
- Exact path (`exact_hd`, K_QUAD sprites; K_NORMAL is never minified): `fp = max(texw / dots on the line, texh / lines)`. The HD sample must stay inside the texel the original picks
  (9.14, F_TEX1X; also without it the sample is clamped into the picked texel unless the texture filter is on without the 1x mapping), so the level stops at `log2(scale)`, where one
  pixel is the whole texel. Blocks of a power-of-two scale never straddle a texel; other scales get level 0 here. A 4x image shrunk at 1x thus shows the texel's mean colour, not one of
  its 16 pixels, and a sprite is never sampled outside its texel.
- `lod <= 0` (the common case at 4x with a 4x pack: a polygon about as large as its image) is the 9.11 code, bit for bit.
- The original texel still decides drawn or not and gives the 16-bit word, in every case.

**Identity pack** (a `--tex-dump` of the run as a scale-1 pack; 1x window runs, `--enh-compare hd` for the float path and `hdx` for the exact path; the 16-bit words were equal in every frame of every run):

| Run | Frames | Picture dots that differ | Channel difference |
|---|---|---|---|
| float, town, scale-1 images WITH chains (`SF3PC_HD_MIP_MINSCALE=1`), `i_t` | 2,120 | 3,618,242 | 2,932,696 below 8; 523,228 8-15; 144,432 16-31; 16,795 32-63; 1,091 64+ |
| float, battle 13.4, same, `i_b` | 1,786 | 561,916 | 353,699 below 8; 131,125 8-15; 61,175 16-31; 14,257 32-63; 1,660 64+ |
| exact, town, same, `x_t` | 2,859 | 9,498 | all below 8 |
| exact, battle, same, `x_b` | 2,315 | 110,706 | 110,685 below 8; 21 at 16+ in one frame (15,923) |
| exact at 4x, town, same, shots at 3000 / 5000 / 7000 / 9000, with the pack against without | 4 pictures | 0 / 0 / 0 / 0 | |
| **default build** (no chain for scale 1), float, town, `f_i_t` | 3,001 | 12,496 | all below 8 |
| default build, exact, battle, `f_x_b` | 2,851 | 168,824 | 168,694 below 8; 130 above |

Where the texture is minified, a scale-1 image with a chain on a float polygon (a far wall, ground in the distance) is sampled from a level, so it is smoother than the original's single
texel: the feature at work, and only there (the 16-bit words are the same; polygons that are not minified are the old code). The exact path cannot change (`bound` stops the level at
log2(1) = 0). So with chains the float identity check is NOT exact, which is why the default builds none for scale 1: the identity pack is then exact again (below 8, as in 9.11 / 9.12).
The 130 dots of 8 or more in `f_x_b` are not the mips (those images have no chain): the same run with nxfix2's build (bb6eafb, no mips code), `base_x_b`, has 674 such dots in 3,239 frames, all in
battle intro frames 12,500-16,300 (an older difference of the exact path with an HD image against none; not looked at further).

**Pool.** Chains cost a third more (1/4 + 1/16 + ... of level 0). It is in `hd_pool_mb` (the report's `GPU pool ... in use`) and in the RAM cache. Synthetic 4x packs (scale 4, nearest up-scale of the dumps: NOT art), window at 4x, no pacing:

| Run | Pack decoded | Pool in use at the end | Images | Uploaded in all | Dropped for room |
|---|---|---|---|---|---|
| town, no mips | 62.9 MB | 62.1 MB | 836 | 62.1 MB | 0 |
| town, mips | 83.9 MB | 83.0 MB | 832 | 83.0 MB | 0 |
| battle 13.4, no mips (streaming) | 597.6 MB | 124.8 MB | 4,643 | 142.5 MB | 151 |
| battle 13.4, mips (streaming) | 797.1 MB | 72.3 MB | 576 | 338.6 MB | 6,420 |

The town pack fits the 128 MB pool with its chains. The battle's working set (about 125 MB without chains) no longer fits with them: the pool drops and reloads least recently used images
(6,420 drops, 2.4 times the bytes uploaded; no hitch in the frame times below). **A 4x pack of the battle wants `hd_pool_mb` of 256 or more with mips**, or `hd_mipmaps = 0`.
sg4d's pool check (a 1 MB pool against the default 128 MB, `--enh-compare hd`, identity pack with chains forced): town 3,083 of 3,083 frames identical, battle 1,938 of 1,938 (`e_t`, `e_b`).

**Shimmer.** Definition: consecutive game frames k, k+1 (`--pacing 1`, so none is skipped; the pack preloaded, so no image pops in). M = the dots where the run without mips and the run with mips differ
by more than 16 in any channel (the region mips change). In M: the dot changes between k and k+1 in each run (sum of the largest channel difference) and the high-frequency energy (sum of adjacent-dot
differences; lower = smoother). Battle 13.4, 4x pack, frames 16,100-16,106 (map view), 19,000-19,006 and 20,000-20,006 (`flick.py`, `hf.py`):

| Scale | M, dots a frame | Frame-to-frame change in M: no mips | mips | Dots of M that changed by more than 16 | Energy in M, mips / no mips |
|---|---|---|---|---|---|
| 4x | 1,500-7,300 (0.1-0.6 % of the picture) | 320 | 219 | 0 / 0 | 0.27 |
| 2x | 5,500-34,000 (1-7 %) | 1,288 | 604 | 0 / 0 | 0.33 |

**The camera does not move over the minified polygons in these frames**, so there is almost nothing to shimmer and the counts are tiny in both runs (with mips about half to two thirds of the change). What
the numbers do show is the smoothing: at 2x with a 4x pack the energy in M falls to a third. At 1x with a 4x pack the picture changes a lot (frame 16,100: 556,160 screenshot dots differ), the sample
being the mean of the 4 x 4 block, as a 1x display wants. **At 4x with a 4x pack mips change only 0.1-0.6 % of the picture** (far polygons whose texels are denser than one per 1x dot): the gain there is small by
design, and larger the further the display is below the pack's scale. A run with the camera moving over distant ground was not found in these frames; it would measure the flicker properly. Picture pairs (phone-sized,
no mips above, mips below): `Work/sf3pc/v2/hdmip/review/` (game graphics, not committed).

**Frame time** (window, no pacing, no vsync, 4x, enhanced, D3D12, RTX 3060 Ti on a shared machine; 20,100 battle frames, 11,500 town; the pack decoded by workers as in 9.12, the battle pack streaming, the town pack preloaded).
Frames drawn / interval median, p95 (ms) / `frame_gpu_ms` median, p95:

| | Battle 13.4 | Town |
|---|---|---|
| no pack | 19,965 / 1.88, 2.87 / 1.322, 1.974 | 11,499 / 1.68, 2.85 / 1.025, 2.289 |
| 4x pack, no mips | 18,261 / 2.02, 2.91 / 1.785, 2.759 | 11,275 / 1.64, 2.97 / 1.290, 2.873 |
| 4x pack, mips | 18,764 / 2.05, 3.04 / 1.832, 2.953 | 11,017 / 1.67, 3.17 / 1.279, 3.088 |

Chains cost about 0.05 ms median on the GPU in the battle (two more map evaluations a dot on float polygons that have an image with levels; two fetches instead of one), none in the town, and nothing visible in the
interval (the pack itself costs about 0.45 ms, 9.12). The run to run spread on this shared machine is of that size (the battle no-mips run has a 1.5 s stall, the town mips run 117 ms).

**Vulkan window runs** (SDL GPU, Vulkan; until now Vulkan had run only the 65-snapshot gate). The same runs with `--driver vulkan`, no pack and 4x pack with mips:

| | Battle 13.4 | Town |
|---|---|---|
| no pack | 19,770 / 1.90, 3.08 / 1.287, 1.851 | 11,119 / 1.60, 2.88 / 0.887, 2.061 |
| 4x pack, mips | 19,863 / 2.07, 3.05 / 1.625, 2.438 | 11,250 / 1.68, 2.78 / 1.109, 2.662 |

Vulkan draws as many frames as D3D12 (within the spread) and its GPU time is a little lower (no pack 1.29 against 1.32 ms battle, 0.89 against 1.03 town; 4x pack with mips 1.63 against 1.83 and 1.11 against 1.28).
Pictures at the same frames, 4x, enhanced (`cmpd.py`): D3D12 against Vulkan, no pack, battle frames 16,100 / 16,150 / 17,000 / 19,000 / 20,000: 0, 0, 2 (one channel step of 8), 0, 0 dots differ; town 3,000 / 5,000 / 7,000 / 9,000 /
11,000: 0, 0, 0, 2 (one differs by 31), 0; the town with the identity pack the same. Identity pack against no pack on Vulkan: battle 544 / 936 / 1,488 dots (frames 16,100 / 19,000 / 20,000, all below 8), town 0, 0, 0, 0, 24 (below 8), as on D3D12.
No error lines in the Vulkan runs' output (no validation layer was on).

**Gates on the final code** (full build = combined9's, copied, `m3\build.py --relink`, SF3SYNC_ROOT = d9c877af; a copied `gen\shaders_gen.h` has a newer time than the shaders and the build keeps it: delete it to get the new shaders):
- GPU = CPU at 1x (`--pick-vram --pick-fb --pick-vram-split --pick-vram-cmd`): D3D12 65 of 65, Vulkan 65 of 65.
- Nx check (`vdpgpu --nx --scales 2,4 --nx-fb`, nxsummary): the csv is byte-identical to nxfix2's final (`t2.csv`): 2x 48 snapshots with odd dots, 2,408 in all, worst 258; 4x 48, 2,095, worst 272 (nxfix2's numbers).
- Quick runs with `--sgl-check`: E0 equal 21,302/21,303, 2,652/2,653, 16,284/16,285, 15,352/15,353 (the CD stall self-test's HANG line as always).
- Play checks: p6b_s1_battle1 PASS at 36,345, p6b_s2_save 2,850, p6b_s3_battle1 40,137 (export d9c877af).

**Not done:** anisotropic filtering (the longer axis picks the level, so far slanted ground is blurrier than it needs to be); the dot just outside a polygon's edge is extrapolated and clamped, so the footprint of edge dots is a little
small; mips for film and VDP2 layers; 8x; a real art pack (synthetic packs only); a moving-camera shimmer run.

### 9.16 The exact path's HD sample on a texel's edge (hdxdots, 1 Dec 2026)

**What was seen.** The scale-1 identity pack (an HD image equal to each original texture) in the exact path (`--enh-compare hdx`) left the 16-bit frame buffer identical, but the 24-bit plane
differed by 8 or more in a few dots (battle 13.4, intro frames 12,500-16,300; hdmip's run: 130 dots of 168,824; nxfix2's build 674). With an identity pack every dot must stay below 8 (the
5-to-8-bit rounding).

**Cause.** `exact_hd` (vdp1_fquad.hlsli) keeps the sample inside the texel the original picked: `su = u + clamp(su - u, 0, 0.999)`, and the same for the row. When the continuous position falls
outside that texel the clamp sets it to exactly 0, the texel's edge. The sample is then passed as `su / texw` and `fq_hd_at` multiplies it by the image width again; in 32-bit float
`(v / texh) * h` can come out just below the integer (v = 5, texh = 25: 5/25 is not exact), the floor picks the texel before, and the dot shows the neighbouring row (or column) of the HD image. It
only happens for some (row, texture height) pairs and only on dots whose position was clamped, so it was rare, and it hit sprites with strong contrast between rows (the intro's 16 x 25 Gouraud
distorted sprites, flipped or not). The word path, the Gouraud value and the texel it picked were all right.

**How it was found.** Test hooks (no effect without their environment variables): `SF3PC_HD_TRACE` lines now carry the record index and the command's 32 bytes; `SF3PC_HDX_DOTS=FILE` (with
`--enh-compare`; `VDPGPU_DEBUG=1` for the record of each dot's last writer) lists the dots at 8 and more (frame, x, y, difference, colour without, colour with, record) and then the same frame
re-rendered in shader debug modes 5-8 (`vdpgpu::g_dbg_override`): the HD texel before Gouraud, the original texel's word, the Gouraud value, the column / row / dot. In all 116 dots of the
first debug run the HD texel was not the original texel (the row before it), the Gouraud values were equal.

**Fix.** The clamp keeps the sample 0.002 of a texel inside: `clamp(su - u, 0.002, 0.998)` (the same for the row). No float edge case reaches the neighbour; 0.002 of a texel is inside the
first pixel of an image up to scale 500. Only positions that were clamped change; the float path, the 16-bit words and everything without a pack are untouched.

**Numbers** (window runs, 1x, identity pack, the final code; the window skips frames, so the frame counts differ run to run):

| Run | Frames compared | Picture dots that differ | 8 and more before | 8 and more after |
|---|---|---|---|---|
| battle 13.4, `hdx` (pk_b1) | 2,506 | 415,451 | 959 dots in a 3,859-frame run (194 / 241 / 200 / 324 in the 8, 16, 32, 64 classes); hdmip 130; nxfix2 674 | **0** (largest below 8) |
| town, `hdx` (pk_t1) | 3,102 | 6,556 | 0 | 0 |
| town, enhanced `hd` (pk_t1) | 3,757 | 19,168 | 0 | 0 |

The 16-bit frame buffer is identical in every frame of all three runs.

**Gates on the final code** (exe from export d9c877af's units relinked, `Work/sf3pc/v2/hdxdots/`): GPU = CPU 65 of 65 on D3D12 and Vulkan; the Nx csv (2x and 4x) byte-identical to
combined15's (nxfix2's 2,408 / 2,095); quick runs with `--sgl-check` E0 equal 21,302/21,303, 2,652/2,653, 16,284/16,285, 15,352/15,353, 3,914/3,915; play checks p6b_s1_battle1 PASS at 36,345,
p6b_s2_save 2,850, p6b_s3_battle1 40,137.


### 9.17 2D and 3D told apart: texture filtering and the 1x texel rule (r23, 1 Dec 2026)

**What the owner decided.** R2 (a): texture filtering is for 3D textures and backgrounds only; characters, text, windows and the HUD stay sharp. R3 (a): above 1x
windows, the HUD and sprites keep the Saturn's texels (nxfix2, 9.14 item 3); 3D surfaces (walls, floors, models) are sampled finely again, as before nxfix2, so steep
walls look smooth. Both are the defaults of the existing settings (`texture_filter`, the scale): no new switch.

**The signal: where a command was made, from the SGL tap.** The command words cannot tell (sg4d: window borders are distorted sprites, command type 2, the same as 3D quads).
The tap knows the stream command that made each record (section 9, SG1, `scene::Entry::kind`): an OBJECT entry (stream type 20: SGL's own 3D output, the slave projecting a model's polygons)
is 3D; PRIM2D (type 40, the master's ready 2D commands: windows and their borders, text, the HUD, field characters, shadows), SPRITE (types 24 / 28), SGL's head commands, the
backdrop and the mid commands are 2D. Why this one: it is the game's own builder, not a guess from the picture or the command; type 20 is the only path through the slave's
projection; and gate E0 already proves the list rebuilt from the scene list equals VDP1's list slot for slot, so a class per slot is exact for the frame being drawn.
Built: `scene::ExactList::cls` and `enh::List::cls` (a class per list slot, `scene_list.h` `CLS_2D` / `CLS_3D`; the float polygons' markers are 3D); the window hands them to the
renderer as `VdpSnapshot::cmd_cls` (slot k = the command at address 32 k, in VRAM and in a host list alike; `CMD_FROM_2D`, `CMD_FROM_SGL3D`, 0 = unknown); `vdp1_setup` reads
the class per command. With the scene list on, `scene_apply` / `enhanced_apply` hand over the list they use. With it off (the default), `class_apply` (frontend.cpp) rebuilds the list
from the scene frame and compares it with the latched VRAM list (`exact_compare`); equal: its classes apply; different, or no scene frame: no classes. The window now always enables the
tap (`sgltap_enable`, as the scene list or `--sgl-check` did), because the classes need it; it is only read when the scale is above 1 or texture filtering is on. Cost: the tap's own
(section 9, "Cost": tens of microseconds a frame) plus the list rebuild and compare (5.6-8.1 us, same place). **Unknown class = the command is drawn exactly as before r23** (Beetle snapshots, a
frame without a scene list, the boot's first frame): nothing changes there, and the 65-snapshot gates cannot move.

**VDP1.** Texture filtering (`F_FILTER`) is not set on a command whose class is 2D (sprites, windows, text, HUD, characters stay sharp); it is set on 3D and unknown ones. The 1x texel
rule above 1x (`F_TEX1X`) is not set on a 3D command (its texture is sampled by the dot's centre, finely); it stays on 2D and unknown ones, so the HUD's name bar keeps the Saturn's rows
and columns (no white line). Side edges and the 1x end points (`F_SIDEFAT`, `F_SNAP`) stay for 3D (geometry, not sampling).

**VDP2.** `vdp2_filter_layers` (vdp2_setup.cpp) gives the filtered layers as a mask, bit n NBG n, bit 4 RBG0 (`Q.filter`; compose and the 1x pre-pass are per layer now: the pre-pass
runs unless every layer is filtered, unfiltered layers still take its results). The rotation screen counts as 3D (as asked). For the normal scroll screens I measured what the game puts
on each over the 65 renderer states (one layer on at a time, the dots it changes) and the window runs' frames (town church, battle 13.4; scratch `Work/sf3pc/v2/r23/lay*`):
NBG0 the **pictures** (battle sky, event scenes, portraits, the SEGA logo), NBG1 the **window panels and their text** (X003's cells; the "Select record to load" panel, the battle
HP boxes' shading, dialogue boxes), NBG2 the **system error text** (the CD error screen), NBG3 never seen on. RBG0 in event scenes is a background picture, in battles and the field the
ground. **Choice: NBG0 and RBG0 are filtered; NBG1-3 stay sharp.** Reason: the text and windows are on NBG1 and NBG2, in every game I have a state of (S1, S2, S3, PD states all agree);
NBG0 holds only pictures, which are the "backgrounds" the owner wants smooth. Fixed by layer number, not by a register test, because the layer use is the game's own (X003 and 1ST).
If a build ever puts text on NBG0, this is where to change it.

**A finding in main (fixed by this).** With texture filtering on, main filtered the 2D VDP1 commands too, and in the PC run's frames their transparent dots came out opaque black: VDP2 behind
them (the battle ground and sky, the church's floor reflections) was hidden (battle frame 14000: ground and sky black at 2x with the filter on; `VDPGPU_CLS=0 VDPGPU_FLT=11` gives the same
black, so it is not VDP2's filter). With the 2D commands unfiltered the VDP2 backgrounds show and are smooth. I did not isolate the one command.

**Checks** (exe = main 73a05d2 + this branch on the combined17 units, export 431d4a4f; scratch `Work/sf3pc/v2/r23/`):
- GPU = CPU at 1x (`vdpgpu --dir ... --pick-vram --pick-fb --pick-vram-split --pick-vram-cmd`): D3D12 65 of 65, `--driver vulkan` 65 of 65.
- Nx check on the 65 snapshots (`--nx --scales 2,4`, no classes): the csv is the same as nxfix2's: 2x 2,408 odd dots (48 snapshots, worst 258), 4x 2,095 (48, worst 272).
- Nx check on real classified frames (`--dump-frames`: 28 town and 39 battle frames of the quick runs, 2x and 4x; `NAME.cls` beside `NAME.vdps`; VDPGPU_CLS=0 = main): total odd dots
  2x 1,523 -> 4,876 (worst 147 -> 755, town frame 9200), 4x 1,216 -> 3,863 (worst 136 -> 649). They rise because the count measures distance from the 1x picture and the 3D surfaces now
  deliberately differ from it (finer); none of the rise is in 2D: the dots of the HUD name bar and the HUD boxes differ from main in 0 places (VDP1 frame buffer, 2x and 4x, battle frames
  14000 and 20000; frame 20000's lower-left box 135 dots at 4x where a 3D model overlaps it). Steep walls and floors: crops in the review pictures (below).
- Play checks: PASS p6b_s1_battle1 at 35,825, p6b_s2_save 2,850, p6b_s3_battle1 34,065 (as on 431d4a4f).
- Quick set with `--sgl-check`: E0 equal 21,163/21,164 (opening, end 44,656), 2,652/2,653 (town), 16,210/16,211 (selftest), 15,245/15,246 (battle 13.4), 3,914/3,915 (shop_destonia, plan at 8,782).
- A window run (town, 2x, `texture_filter = 1`, scene list off) with the classes: see the handover.

**Review pictures** (2x; game graphics, not committed): `Work/sf3pc/v2/r23/review/1_texture_filtering/` (before / after with the filter on: sprites and windows sharp, 3D smooth; the battle's ground and sky
back) and `.../2_wall_and_hud_bar/` (1x, main, after: steep walls smooth, the HUD name bar unchanged), each with a README.

**Tools.** `sf3pc --dump-frames DIR --shot-at N,N...` (test) writes `DIR/fNNNNN.vdps` and `.cls` for the frames drawn; `vdpgpu` reads the `.cls` beside a `.vdps`. Environment hooks: `VDPGPU_CLS=0` ignores
the classes, `VDPGPU_FLT=<hex>` sets the filtered VDP2 layers (1F = all, the behaviour before r23).

### 9.18 SG8 phase 1 as built: 60 and 120 frames a second by interpolation (sg8a, 2 Dec 2026)

Section 3.7's design in the enhanced 3D path, behind a switch that is off by default. Nothing changes with it off, and the game's thread and
logic are never touched (the interpolation runs on the window's thread).

**Switch.** `[video] frame_rate = 30 | 60 | 120` (default 60 since 12 Dec 2026, 30 before), `--frame-rate N`. Any other value is rounded down to one of
these. It needs the enhanced path, so 60 or 120 turns `sgl_enhanced` on (12 Dec 2026; before, the choice did nothing without that setting, which no Config row sets). 60 draws one refresh for each game V-blank (59.8 a second), 120 two.
A display that can't show the rate gets the rate it shows: the in-between count is min(rate / 60, the display lock's refreshes per game
frame), so a saved 120 runs as 60 on a 60 Hz display (the owner's F3 "A)", 3 Dec 2026). The launcher's Config tab offers only the rates a
connected display can show (15 Dec 2026): `sf3pc64.exe --display-rates` prints each display's current mode as JSON (`{"format":
"sf3pc-displays", "displays": [{"id", "primary", "w", "h", "hz"}]}`, the rate `lock_ratio` reads: SDL's exact fraction, 59.94 rather than
60) and ends, with no disc and no window. A rate is offered when some display refreshes at least that often, one Hz below counting (59.94
shows 60), 30 always (`tools/installer/pcapp/core.py` `display_rates`, `rates_shown`; `app.py` `missing_choices`). The fastest display
counts because the window can be moved to it. A saved rate stays listed. A program without the flag, or a rate of 0, offers every rate
(the console line `launcher.log.no_display_rates`).
The exact path and the 4:3 exact mode are not changed. Test flags: `--interp-log FILE` (per list pair and per refresh), `--interp-jump D`
(the jump limit), `--window-sync 1` (the game's thread waits at each V-blank until the window has taken the frame, so a run without pacing
shows every frame), `SF3PC_INTERP_TRACE=FILE` (each matched pair's move). `--shot-at` takes a picture of every refresh of a frame asked for; with
the switch on the name carries `_rS_tTTT` (refresh within the V-blank, t in hundredths).

**What was built.**
- `runtime/video/enhanced/interp.{h,cpp}`: `enh::Interpolator`. For a pair of scene lists (A older, B newer) it matches B's OBJECT entries to A's
  (same submitter and the same object data: the points', polygons' and attributes' addresses and the counts; several candidates: the nearest
  view-space centre after the camera's own shift, the median shift of the entries that are alone in their identity; a block of the map left
  more than 60 units from where the shift puts it stays unmatched). A matched pair moves with its matrix decomposed to scale, quaternion and
  translation (shortest way; a matrix that is not a rotation times a scale is interpolated element by element: `fallback`). An entry whose points the game
  rewrote (same counts, other content key) moves its points and polygon normals as well, unless a point moves more than the jump limit. A
  move larger than the jump limit (400 view-space units, chosen from the measured moves below) or a rotation of more than 150 degrees is
  a jump: that entry is drawn as in B. The whole pair is a cut, drawn as in B, when more than half of the matched entries jump, the screen window or
  the focal differ, or more than 30% of the entries (10 or more) have no partner (the camera swings and the map's blocks cannot be paired).
- `Interpolator::build(t)` copies B, moves the matched entries, and runs the float front end and the marker list on the copy, so everything after
  them (the renderer, HD textures, perspective, 24-bit) is unchanged. Records are paired with polygons as for any list, but only for entries whose polygons are the ones B's own frame drew; the others get the front end's own attributes.
- The window (`runtime/app/frontend.cpp`) keeps A and B (each new scene list on the frame), the V-blank numbers they came on, and draws at the
  refresh `r` of a V-blank `v` after B's arrival: `t = ((v - vb_B) + r / per) / (vb_B - vb_A)`, so B's arrival shows A (one list behind: 33 ms at
  30 pictures a second) and the next list's arrival shows B. The refresh count is taken from the last interval, so a list that stands longer
  than the last holds at t = 1; an interval of more than 8 V-blanks is not interpolated. Lists that come every V-blank are drawn as they are at 60 (no lag).
  Sprites, 2D records, VDP2 and the VDP1 texture memory are the newest frame's.
- **Pacing.** With vsync on and a display within 1% of a multiple of 59.8 Hz (`lock_ratio`: k refreshes per game V-blank) every present is a
  refresh: k = 1 (60 Hz) gives 60 a second, k = 2 (120 Hz) gives 120 at `frame_rate = 120`, and a 120 Hz display at `frame_rate = 60` shows each frame twice
  (as before). `frame_rate = 120` on a 60 Hz display is drawn at 60 (the start line says so). The game's thread is still ticked once per
  game V-blank (`latch_tick` after the k-th present). Without the lock (vsync off, or a display that is no multiple) the refreshes of a V-blank are drawn one after the other as fast as
  the display lets them: even in time only when locked. (Not measured on a real 120 Hz display: this machine's display was not one; see the handover.)

**Checks** (exe `Work\sf3pc\v2\sg8a\build\sf3pc64.exe`, export 431d4a4f; logs in `Work\sf3pc\v2\sg8a\`).
- *Logic with the switch on* (`--frame-rate 120 --sgl-enhanced 1` passed to every run): the quick five equal at the usual numbers, E0 21,163/21,164
  (opening, end 44,656), 2,652/2,653 (town, 11,499), 16,210/16,211 (selftest, 39,157), 15,245/15,246 (battle 13.4, 40,000), 3,914/3,915 (shop, 8,782); the three
  play runs PASS at 35,825 / 2,850 / 34,065 (`quick.log`, `play.log`). These headless runs have no window, so they show the switch does not
  reach the game; the window runs add the check that matters: with `--window-sync 1` the game's frame counter and pad per V-blank (the frame logs) are equal at 30, 60 and
  120 on both runs (10,104 and 20,404 V-blanks, 0 differ).
- *Switch off*: the window frames equal the wideview exe's (main e9f0c96): town frames 10,000-10,100 and battle frames 20,232-20,400, every common frame
  (99 and 163) equal pixel for pixel; GPU = CPU on the renderer's 65 state sets (vdpgpu built from this tree, D3D12 and Vulkan): 0 dots differ in the frame buffer, VDP2 alone and the full frame on all 65, both drivers (the GPU code is unchanged by this branch).
- *Window runs* (scale 2, enhanced, perspective on, `--cpu-budget 16`, `--window-sync 1`; the shots are game graphics and stay in the scratch folder):

| Run | Frames | List pairs | Entries (B's objects) | Matched | Moved (not in cuts) | Jumped | Cuts | Points interpolated |
|---|---|---|---|---|---|---|---|---|
| Destonia town walk (Sc3-Ch1 save), 60 and 120 | 10,000-10,100 | 51 (all 2 V-blanks) | 5,661 | 5,661 (100%) | 5,661 (100%; polygons 100%) | 0 | 0 | 0 |
| Battle 13.4 combat, 60 and 120 | 20,232-20,400 | 85 (all 2 V-blanks) | 6,102 | 5,510 (90.3%) | 5,165 (84.6%; polygons 85.8%) | 14 | 10 (frames 20,282, 20,284, 20,288, 20,290, 20,294, 20,296, 20,322, 20,326, 20,348, 20,360; all "unmatched") | 169 |

  The whole town run (all of Destonia, 1,984 pairs): 99.0% matched, 11 jumps, 3 cuts. Moves measured in the town: the camera pans 8 units a game
  frame; in combat 99% of the pairs move less than 125 units and 99.9% less than 420 (the matched fallback matrices, 64,596 in the whole run, are one submitter's:
  none in the range). The interpolation costs 40-110 microseconds a refresh.
- *Where matching failed or a model jumps* (pictures: `Work\sf3pc\v2\sg8a\pics\`):
  1. **Sprites do not move (the main problem).** In combat the characters and the tanks' riders are sprites (types 24/28), which this phase leaves as in B. While the ground moves
     half a step the sprites keep B's place, so they slide against the ground at every in-between refresh (frames 20,350 / 20,351). 3D models move correctly.
  2. **A swinging camera cannot be matched** (the 10 cuts): the map is made of blocks with the same object data, and when the camera moves more than a block the nearest-centre pairing is wrong; drawing the
     matched blocks at A and the others at B tore the ground (first try: frame 20,348, t = 0). Those frames are now drawn as the game's list (the 30-a-second look inside a cut-in's camera sweep: frame 20,348).
  3. 14 jumps in the range (a rotation of 180 degrees or a move above 400: a model that turns, an effect that appears elsewhere): each is drawn as in B.

**What is left (next phase; the first three are done in 9.19).** Sprite interpolation (the master's projected sprites: screen x, y, depth and scale, matched by submitter and texture, on the records), a better match for the map's blocks (the full camera transform instead
of the median shift, or the game's own object ids, section 7), the rotation limit and jump limit as values the owner judges by eye, VDP2 scroll and 2D interpolation, the options-menu entry,
and a check on a real 120 Hz display (pacing: the start line, `repeats` in the frame log).

### 9.19 SG8 phase 2 as built: sprites, agreeing layers, the camera model (sg8b, 2 Dec 2026)

Phase 1 (9.18) left three things: the characters did not move between lists, the VDP2 layers were drawn from the newer frame while the 3D trailed it by a picture, and a swinging camera
made the map's blocks unmatchable (10 cuts in the combat range). This phase answers all three. The switch is as before (`frame_rate = 30`, the default then, is off); at 30, or with `sgl_enhanced`
off, nothing in the picture changes (checked below).

**What the measurement showed first** (changes the picture phase 1 had of it):
- In combat the characters are not the type 24 / 28 sprites. Those are three 10 x 10 sprites per list. The characters, their shadows and the HUD are type 40 records (the master's ready
  VDP1 commands: submitter 0x0603CCCC the characters, 0x0603DD30 the shadows; distorted sprites with four screen corners and the depth key in the last word). So the sprite part works on every textured sprite command
  (normal, scaled, distorted) of every non-object entry.
- The camera in these scenes is a pure translation (rotation 0.00 degrees in all 85 combat pairs; the largest move 58.7 view-space units a list), and every object that stands still in the world
  satisfies M_B = D * M_A with one rigid move D to the last fixed-point digit (residual 0.0). The phase 1 failure was only the pairing (a median shift, then the nearest block), not the motion.
- VDP2 changes every V-blank in combat (the water plane behind the map): with it not delayed, 84 of 84 t = 0 pictures differ from the game's own picture (and 30 of 30 in the opening's first battle);
  in the opening scene at frames 7,000-7,060 an animated VDP2 element changes every fourth V-blank (15 of 30 differ); in the Destonia town walk VDP2 is still (0 of 50 differ either way).

**The picture is now A's.** Between B's arrival and the next list's, the window draws the older list A with its objects and sprites moved t of the way to B (t = 0: exactly A; t = 1: at B's places), with
A's VDP1 memory, A's scene list and the VDP2 memory, colour RAM and registers of the V-blank `span` before the present one (a ring of the last 16 V-blanks' VDP2 state, `interp_note_vblank`; `span` = the V-blanks between A's and B's
arrival; never backwards). So the layers show one game moment, the same as the 3D, and a texture is never read from the other list's memory. At the refresh a pair is new (t = 0) the picture is
the plain 30-a-second picture of V-blank - span, pixel for pixel (84 of 84 in the combat range, 50 of 50 in the town, 30 of 30 in the opening's first battle, 30 of 30 in the opening scene). A cut pair is drawn as A
(one list behind, like the rest; phase 1 drew B). A list that stands longer than `span` is drawn as B (t >= 1) with the VDP2 state still `span` behind. A list pair that comes every V-blank, or a gap longer than 8 V-blanks, is drawn
as it is (no delay), as in phase 1. The lag is the same one list (33 ms at 30 pictures a second) phase 1 had in the 3D. `--interp-delay 0` (test) takes VDP2 of the V-blank itself instead.
Why delay and not interpolate VDP2: the delay is exact (checked above) and the plane's own steps stay the game's; interpolating the scroll and rotation registers would only move it between its own steps, and
delay alone does not look wrong (the pictures in `Work\sf3pc\v2\sg8b\pics\layers` and `layers_off`: the backdrop's grain differs, nothing slides).

**The camera model** (`interp.cpp`, set_pair). The objects of one list pair that share object data (the map's blocks) vote for the rigid move D = M_B M_A^-1 (the rotation orthonormal, translation quantised to 6 units):
every pair of look-alikes is one hypothesis, up to 20,000 a pair, the ten best-voted cells plus "no move" and the last pair's move are counted exactly (an object is explained when D puts it within 0.75 units and 0.01 in its matrix), and the
one that explains the most objects wins; among those within 10% of the best, the one nearest the last pair's move (a steady camera) or the smallest. The measured lattice ambiguity (a move by a whole block explains fewer objects: 16 against 26 in frames 20,300-20,302) is why it counts. Fewer than 3 explained objects: no camera.
- Pairing: first the objects D explains (exact, nearest first), then, for objects that move by themselves, the nearest in A's camera frame (B's place seen with D taken out; look-alikes within 60 units, others within the jump limit 400).
- Motion: at t the camera is D_t (a quaternion slerp from the identity to D's rotation, the translation in proportion), the same for every object. An object D explains is M_t = D_t M_A. An object that moves by itself moves
  by its own move seen from the camera (A's matrix to D^-1 M_B, scale and translation linearly, rotation as a quaternion) and then D_t. An object of A with no partner follows the camera (a block leaving the view). An object of B with no partner is drawn when it is A (a block entering the view
  appears with the next pair, at the screen's edge). The map moves as one piece, so it cannot tear.
- Jumps: an own move above 400 units or an own rotation above 150 degrees moves with the camera alone. Cuts (drawn as A, nothing moved): the screen window or the focal differ, the camera moved more than 500 units or turned more than 45 degrees
  (the real camera cuts of the combat run: turns of 50 to 180 degrees, moves of up to 1,900 units), no camera could be found in a scene of 10 or more objects with fewer than 70% matched, or most matched objects jump.

**Sprites** (all textured sprite commands of the non-object entries). Records are grouped by submitter, entry kind and command; within a group the lists keep their order from one list to the next, so A's and B's records are aligned as a monotone
sequence alignment (Needleman-Wunsch, gap price half the limit) on their screen places after the common move (pass 1: the median shift of a loose alignment; pass 2: the real one), compatible when command, flips, zoom point and CMDSIZE equal; a different texture
address costs 8 dots, a different colour word 4. The limit is 64 dots (`--interp-sprite-jump`). A matched pair moves word by word (the 4 corners, or the origin and the size of a scaled sprite) and in depth key (the key is the last word of the
record, so the sort puts it where the interpolated depth is). A sprite of A with no partner moves with its group's common move (when the group matched two or more records), so a character without a partner still follows the ground.

**Checks** (exe `Work\sf3pc\v2\sg8b\build\sf3pc64.exe`, export 431d4a4f; logs in `Work\sf3pc\v2\sg8b\`).
- *Logic with the switch on* (`--frame-rate 120 --sgl-enhanced 1` passed to every headless run): the quick five equal at the usual numbers, E0 21,163/21,164 (opening, end 44,656), 2,652/2,653 (town, 11,499), 16,210/16,211
  (selftest, 39,157), 15,245/15,246 (battle 13.4, 40,000), 3,914/3,915 (shop, 8,782); the three play runs PASS at 35,825 / 2,850 / 34,065 (`quick.log`, `play.log`). The window runs (`--window-sync 1`: the game waits for the window at each V-blank) at 30, 60 and 120:
  the game's frame counter and the pad per V-blank are equal (town 10,104 V-blanks, combat 20,404: 0 differ; `runs/townc30`, `townc60`, `townc120`, `cmbc30`, `cmbc60`, `cmbc120`). Free-running window runs (no sync, no pacing: frames are skipped) at 60 and 120 end normally.
- *Switch off*: with `frame_rate = 30` the window's pictures equal phase 1's exe (`base\sf3pc64.exe`, built from main 3e8d65a) pixel for pixel: town frames 10,000-10,100 (101 pictures) and combat frames 20,232-20,400 (169), 0 differ.
  GPU = CPU on the renderer's 65 state sets (vdpgpu built from this tree, D3D12 and Vulkan): 0 dots differ in the frame buffer, VDP2 alone and the full frame, 65 of 65 on both (the GPU code is not changed by this branch).
- *The layers agree* (`cmp.py`: at each refresh where a list pair is new, t = 0, the picture against the plain 30-a-second picture of V-blank - span; all runs scale 2, enhanced, `--window-sync 1`):

| Run | t = 0 pictures | equal, VDP2 delayed | equal, VDP2 of the V-blank itself (`--interp-delay 0`) |
|---|---|---|---|
| Battle 13.4 combat, frames 20,232-20,400 | 84 | 84 | 0 |
| S3 battle 1 (opening run), frames 29,400-29,460 | 30 | 30 | 0 |
| Opening scene, frames 7,000-7,060 | 30 | 30 | 15 (an animated VDP2 element changes every fourth V-blank) |
| Destonia town walk, frames 10,000-10,100 | 50 | 50 | 50 (VDP2 is still) |

- *Matching numbers* on the two window runs of phase 1 (60 Hz; the same 51 and 85 list pairs; the phase 1 column is 9.18's):

| Run | Phase 1 | This phase |
|---|---|---|
| Destonia town, 10,000-10,100: pairs | 51 | 51 |
| objects matched (moved) | 5,661 of 5,661, 100% (100%) | 5,661 of 5,661, 100% (100%; 5,610 by the camera alone) |
| jumps / cuts | 0 / 0 | 0 / 0 |
| sprite records matched (moved) | not interpolated | 306 of 306, 100% (102 move) |
| Battle 13.4 combat, 20,232-20,400: pairs | 85 | 85 |
| objects matched (moved) | 5,510 of 6,102, 90.3% (84.6%) | 5,737 of 6,102, 94.0% (93.9%; 5,539 by the camera alone) |
| polygons moved | 85.8% | 95.5% |
| jumps / cuts | 14 / 10 (all "unmatched") | 4 / 0 |
| points interpolated | 169 | 169 |
| sprite records matched (moved) | not interpolated | 3,836 of 4,142, 92.6% (1,267 move; 75 have look-alikes but none in reach) |

  Over the whole combat run (7,058 pairs) the cuts fall from 603 (353 "unmatched", 6 "jumps", 22 window, 222 focal) to 267 (22 window, 222 focal, 13 camera, 10 no camera: the camera cuts are real ones, turns of 50 to 180 degrees, moves of up to 1,900 units).
  The camera in the combat range turns 0.00 degrees (the opening battle: at most 0.11) and moves at most 58.7 units a list pair; the largest own move of an object after the camera is taken out is 295 units (a model that appears elsewhere), the largest own rotation 180 degrees.
  The window's cost: a refresh's scene list takes 96 microseconds to build; the mean frame time of the window runs is 2.2 ms against 2.4 ms (battle) and 1.3 against 1.7 ms (town) at 30 and 60.
- *Pictures* (one picture per file, caption bar: run, V-blank, refresh, t; `Work\sf3pc\v2\sg8b\pics\`): `problem1_sprites` (frames 20,350 t = 0 and 20,351 t = 0.5: the characters now move with the ground), `problem2_cut` (frames 20,348 and 20,349: phase 1 cut here, the ground does not tear),
  `seq` (12 refreshes, frames 20,282-20,293, across the camera swing where phase 1 had to cut four times), `layers` and `layers_off` (frame 20,350 with VDP2 delayed and not: the backdrop's grain differs, 2.6% of the picture's dots by more than 24 levels).
- *Display*: this machine's display runs at 59 to 60 Hz (the start line said 60.00 Hz, locked, one game frame per refresh), so the locked 120 path was not run. A vsync-on run at 60 was started (`runs\lock60`) but each present took 250 ms (the window was not showing in this session), so it says nothing about the pacing.

**What is left.** Interpolating the focal (222 pairs of the combat run are "focal" cuts: zooms), blocks entering the view are drawn a picture late (a sliver at the edge), the VDP2 planes and the 2D elements move with their own steps only,
the camera and sprite limits (500 units, 45 degrees, 64 dots) are values to judge by eye, HD packs were not part of these checks (the texture service sees A's VDP1 memory at a repeated frame number), the options-menu entry, and a
real 120 Hz display (this machine's display runs at 59 Hz, so the locked 120 path was not run: see the handover).

### 9.20 SG8 phase 3: the grey block fixed, the A-position check, a game moment that never goes back (sg8c, 2 Dec 2026)

- *The fault*: at 60 Hz, battle 13.4, V-blank 20,351 (t = 0.5), a block of the map behind the dark armoured character was drawn grey; the game's own pictures always show it dark blue (`Work\sf3pc\v2\sg8b\grey_slab_strip.png`). The same grey or too bright blocks showed at ten refreshes of the combat run (20,235, 20,283, 20,291, 20,295, 20,321, 20,349, 20,351, 20,357, 20,359, 20,361) and two of the opening battle (29,409, 29,411: a window grate drawn pink and bright).
- *The cause*: a polygon's colour and shading words (its Gouraud number or address, its colour) are read from A's own VDP1 record of that polygon. The phase 2 rule paired an entry's records with its polygons only where the entry's polygon set was the same in the in-between frame as in A's frame; an entry whose set changed (a block turns toward or away from the camera between the lists, so a polygon appears or goes) lost ALL its records, and every polygon of it was drawn from the front end's own attribute words, which are not the game's. The block then came out grey (or bright) where A's picture had it dark blue.
- *The fix* (`interp.cpp` `build()`, `enhanced.cpp` `build_list()` with a `partner` array): the pairing is per polygon. A polygon's number in its mesh finds its place among the polygons A's own frame drew for that entry (`lower_bound` on A's polygon indexes), and that gives the record (`rec_first + position`): a polygon A drew keeps A's record. A polygon A did not draw has no record and is left out of the list (it appears when it is A; the log's `drop=` counts them: 7 at V-blank 20,351). An entry whose record count differs from A's polygon count was unpaired in A's own picture and stays so. Test switch `--interp-pair-old 1` brings the phase 2 rule back.
- *The A-position check* (`--interp-at-a 1`, a test switch): every decision of a refresh (matching, pairing, which polygons are in the list) is taken at the refresh's real t, but the geometry is placed at A's places (t = 0). The picture must then equal the game's own picture of A (the 30-a-second run's picture of V-blank minus span). With the old pairing the check needs two passes (decisions at the real geometry, drawing at A), because the fault only shows when the pairing is decided at the real geometry. `cmpall.py` compares every refresh. Counts (refreshes compared / differing):

| run | new pairing | `--interp-pair-old 1` |
|---|---|---|
| combat 13.4 (20,232-20,400) at 60 | 167 / 0 | 167 / 10 |
| combat at 120 | 334 / 0 | 334 / 28 |
| town (Destonia) at 60 and 120 | 99 / 0, 198 / 0 | 99 / 0, 198 / 0 |
| opening battle at 60 and 120 | 59 / 0, 118 / 0 | 59 / 2 |
| opening scene (cut) at 60 and 120 | 59 / 0, 118 / 0 | 59 / 0 |
| HD pack (4x, combat) at 60 | 167 / 0 | not run |

  Switched off (30 a second) the pictures are equal to sg8b's: 169 shots in combat, 101 in town.
- *The shown game moment never goes back*: each refresh has a game moment in V-blanks (an interpolated picture: A's V-blank plus t of the span; a list held past its pair: B's; a plain picture: its own V-blank). Where the delay by `span` starts (a plain run of lists, then a pair that stands for 2 or more V-blanks) the old code showed an earlier moment than the picture before. Now such a refresh repeats the last picture (the log line carries `m=` the moment and `fz=1`); `--interp-monotonic 0` brings the old behaviour back. Measured with `moments.py` on the long runs (V-blank 0 to 20,400): backward steps 21 in combat and 2 in town (sg8b) now 0 and 0; 22 refreshes in combat (44 at 120) and 4 in town (8) repeat the picture. Forward skips of more than one V-blank are as before (30 in combat, 4 in town; sg8b 30 and 5): they are the step from a held list to the next plain list (the held moment was behind) and a pair with a shorter span than the one before, i.e. where the game itself jumps; they are one V-blank at 60 Hz on screen, a single 1/30 s step at the game's own rate.
- *Matching numbers* (combat 20,232-20,400, as in 9.19): 5,737 of 6,102 objects matched, 4 jumps, 0 cuts; sprites 3,836 of 4,142; town 139,753 of 141,220, 5 cuts (the window starts): all equal to sg8b's (the pairing change touches records, not the matching).
- *HD pack*: battle 13.4 with `pk_b4` (`--hd-pack ... --hd-preload 1 --hd-pool-mb 1024`) at 60: the at-A check 167 of 167 equal; in-between pictures at 20,351, 20,291 and 20,361 look right (dark blue ground, the characters' HD textures in place).
- *Gate numbers*: the quick five at 120 with the enhanced path on: E0 equal 21,163/21,164 (opening battle), 2,652/2,653 (town), 16,210/16,211 (selftest), 15,245/15,246 (battle 13.4), 3,914/3,915 (shop); the play three PASS at 35,825 / 2,850 / 34,065; the window runs at 30, 60 and 120 (combat to 20,400, town to 10,100, combat with the HD pack): the game frame counter and the pad per V-blank equal in every pair (20,404 and 10,104 frames, 0 differ); GPU = CPU at 1x 65 of 65 on D3D12 and on Vulkan.
- *Pictures* (one per file, caption bar; `Work\sf3pc\v2\sg8c\pics\report\`): `fixed` (20,350, 20,351 t = 0.5, 20,352 at 60), `old_pairing_20351`, `old_pairing_20291` (grey blocks), `old_pairing_20357` (an edge), `old_pairing_opening_29411` (the bright grate), `hd` (three HD in-between pictures).
- *Not done*: the entry number of the first grey block was not logged (the logs give only the count of dropped polygons); the cause is shown by the at-A counts (10 and 28 differing with the old rule, 0 with the new) and by the pictures.

### 9.21 SG8 phase 4: zooms, blocks entering the view, VDP2's planes (sg8d, 2 Dec 2026)

Three things phase 3 left (9.19's "What is left"): a change of the focal (a zoom) was a cut, blocks of the map entering the view came a picture late, and VDP2's planes moved only in the game's own steps.
All three now move between the lists, on the window's thread; the game's logic, its stream and its pictures are not touched, and `frame_rate = 30` (the default then) draws what it drew before (checked below).

**What the measurement showed first** (sg8c's exe at 30 a second with `--dump-frames`: VDP2's registers and memory per V-blank; `Work\sf3pc\v2\sg8d\runs\dump*`, `v2meas.py`, `v2rot.py`):
- Battle 13.4 combat (frames 20,232-20,300): the only plane that moves is RBG0, the water: its parameter table at 0x3FE00 changes Mx / My every second V-blank (in step with the lists; up to 56 dots a pair in the camera swing 20,282-20,296), and its coefficient table (0x20000, one 32-bit entry per line) is rewritten every step with values that change smoothly (the plane's perspective). Colour RAM changes every V-blank (the water's colour steps: left as they are). NBG1-3 are still, NBG0 off.
- Destonia town walk: VDP2 still. Opening battle (29,400-29,440): RBG0 moves (up to 15 dots a pair). Opening scene (7,000): still, a VRAM element every fourth V-blank.
- The zooms (combat 18,320-18,380): NBG0 scrolls (x 128 to 45, y 40 to -74 over the zoom) with its line scroll table (a vertical offset per line, 240 lines) rewritten every step, RBG0 turns (matrix elements up to 0.36 a pair) and walks its coefficient table (KAst changes); the 3D focal falls from 386 to 228 (16.16: 25,315,703 to 14,980,375) by at most a factor 1.065 a pair, while the camera turns up to 5 degrees.
- Of the whole combat run's 222 "focal" cuts (phase 3), 220 are the pairs of three zooms (18,331-18,379, 18,521-18,609, 19,229-19,527), one is the run's start (V-blank 45, the focal changes by a factor 3.2) and one a real camera cut (V-blank 19,227: the camera turns 150 degrees while the focal moves by 0.4%).

**Zoom** (`interp.cpp` set_pair / build). A focal that changes by no more than a factor 1.25 between the lists (`--interp-zoom-limit F`) is interpolated: every entry drawn with A's focal takes the focal t of the way to B's (the front end makes the projection, the near limit and the depth bias from it, as the slave does), and so does the frame's state. A larger change is still a cut ("focal"). The camera's own limits (500 units, 45 degrees) apply as before, so a camera cut that also changes the focal stays a cut. Test switch `--interp-zoom 0` (phase 3).

**Blocks entering the view** (set_pair, build). An object of B with no partner whose submitter also draws objects the camera explains (the map's blocks) is drawn before it is A: B's place seen from A's camera (D^-1 M_B), then the camera's move to t, in the draw order after the A entry its B neighbour pairs with. Its polygons take B's records; so do polygons of a matched object that A did not draw but B did (a face turning or coming into view, phase 3 left them out). A record of B is used only when what it reads from VDP1's memory is the same in A's memory, which the picture is drawn with: the texture (and in colour mode 1 the colour table) byte for byte, and the Gouraud table. The slave writes lit polygons' Gouraud tables anew each frame, so B's table is mostly not where A's memory has it; such a record takes the address of one of A's own tables with the same four colours (the same 8 bytes) when A has one. An entering object is drawn whole or not at all (every record served).
The camera swing (20,282-20,296) showed that most of the sliver did not come from entering blocks at all: the far terrain is a pool of object data whose points the game rewrites every frame (at 20,290, 18 of 44 matched objects, with own moves of up to 256 units while the camera only moves 58). Phases 1-3 pair such objects by their object data, so a slot that holds one block in A and another in B was interpolated from the one to the other: the block slid and changed shape, and the water showed where it had been (phase 3's pictures at 20,285, right edge). Now a map object whose points were rewritten is compared with its partner in A's camera frame, point by point: within 1 unit it is the same block re-based (it stands still: the camera alone moves it, with A's points); more than 16 units apart it is another block, and the two are not a pair (A's stays in the world with the camera, B's comes as a block entering the view, or replaces A's version, below); in between (a mesh that deforms in place, the water's edge) it is interpolated as before.
Found by the first runs: an object of B with no partner near a lone object of A with the same submitter (their points' centres within 16 units, seen from A's camera) is the same block with its object data swapped (another level of detail, an animation: trees, shore edges); drawing both doubled it (the first A-position check: 17 of 167 refreshes differed, trees and shore edges drawn twice). In between, such a block is drawn as B's version and A's is hidden (when B's records are served; else A's stays for the pair), so its neighbours that enter, which are B's, meet the edges B's picture has. In the A-position check A's version is drawn. Test switch `--interp-enter 0` (phase 3: also the pool rule above).

**VDP2's planes** (`interp.cpp` vdp2_mix, frontend.cpp interp_plan / interp_swap_out). At an interpolated refresh the drawn VDP2 state is still the V-blank the pair's moment falls on (9.19), and its planes' places are now t of the way from their values at A's V-blank to B's (the ring's states of those two V-blanks), written into that state for the draw and put back after it:
- NBG0 / NBG1: the 11.8 scroll positions (wrapping in 19 bits) and the zoom steps, and the line scroll table line by line when both states use the same table (place and fields);
- NBG2 / NBG3: the integer scroll positions;
- RBG0: the parameter tables the mode uses (A, B or both: every 32-bit word, the 16-bit centre and view points), and the coefficient table's entries the screen reads, when its place in the table (KAst, its steps) stays (else the table is the V-blank's own and only KAst moves with the rest; a coefficient whose transparent bit differs stays as it is).
- A plane is cut (keeps the V-blank's own place) when its setup differs between A's and B's states (on / off, character and map registers, the line scroll setup, the rotation mode and coefficient setup), or it moves more than 128 dots (scroll, line scroll, Mx / My / start / centre points; the combat run's smooth pans move up to 101 dots a pair, its scene changes 171 and more), its zoom step more than 0.25, a rotation matrix element more than 0.75 (about the 3D camera's 45 degrees) or kx / ky more than 25%. A 3D cut pair leaves every plane at its own place, as before (all layers one moment). Vertical cell scroll and colour RAM are not interpolated (colour steps stay the game's). Test switches `--interp-vdp2 0`, `--interp-vdp2-limit D`.
- 2D elements that are not the combat sprites (windows, text, the HUD) are unchanged: drawn as 9.19 says.

**Checks** (exe `Work\sf3pc\v2\sg8d\build\sf3pc64.exe`, export 431d4a4f; window runs scale 2, enhanced, perspective on, `--cpu-budget 16`, `--window-sync 1`; logs and runs in `Work\sf3pc\v2\sg8d\`; the shots are game graphics and stay there).
- *Switch off*: with `frame_rate = 30` the combat pictures equal phase 3's (`runs\cmb30` against sg8c's: 169 common shots, 0 differ). With the three test switches off (`--interp-zoom 0 --interp-enter 0 --interp-vdp2 0`, `runs\cmbold60`) the whole combat run gives phase 3's numbers (267 cuts: 22 window, 222 focal, 13 camera, 10 no camera).
- *Logic*: the game frame counter and the pad per V-blank equal at 30, 60 and 120 (combat to 20,404 V-blanks: `cmb30`, `cmb60`, `cmb120`, 0 differ; with the HD pack at 60, 0 differ; the Destonia town walk at 60 against sg8c's 30-a-second log, 10,104 V-blanks, 0 differ).
- *The A-position check* (`--interp-at-a 1`, `cmpall.py` against the 30-a-second run, every refresh): combat at 60, both ranges (zoom 18,320-18,380 and 20,232-20,400): 226 of 226 equal; at 120 452 of 452 equal; the opening battle (29,400-29,460, RBG0 moving) at 60 59 of 59 and the Destonia town walk (10,000-10,100) at 60 99 of 99 (against sg8b's 30-a-second runs, equal to today's). In this mode the entering objects are decided but not drawn (they have no place in A): drawn at the place they would have had, one refresh of 167 differed (`runs\cmbA60_enterdrawn`, V-blank 20,283: a 17 x 5 dot corner at the bottom edge), a block the game's own cull left out of A's picture although a corner of it was on screen. That is the game's picture, not a fault of the placement; at t > 0 the corner is filled.
- *The shown moment never goes back*: `moments.py` on the whole runs: combat at 60 and 120 0 backward steps, 30 forward skips; town at 60 0 and 4 (as phase 3).
- *Town walk* (Destonia, 1,984 list pairs at 60): 5 cuts as before; 243 entering objects, 932 B versions replacing A's (10 kept), 4 pool slots holding another block; records of B 2,394 of 2,404 served; RBG0 moved at 342 refreshes, the rest of VDP2 still.
- *Gates*: the quick five at 120 with the enhanced path on (headless: the switch must not reach the game): E0 equal 21,163/21,164 (opening battle), 2,652/2,653 (town), 16,210/16,211 (selftest), 15,245/15,246 (battle 13.4), 3,914/3,915 (shop), all PASS; the play three PASS at 35,825 / 2,850 / 34,065 (`quick.log`, `play.log`); GPU = CPU at 1x on the renderer's 65 state sets, D3D12 and Vulkan (vdpgpu built from this tree): 65 of 65 on both (the GPU code is not changed by this branch); the HD pack (`pk_b4`, `--hd-preload 1 --hd-pool-mb 1024`, combat at 60, `runs\cmb60hd`): the frame log equal to the 30-a-second run's, the in-between pictures at 20,285 and 20,291 show the entering and pool blocks with the pack's textures (`pics\report\hd`; the HD binding now reads the interpolated list's own records, which include those taken from B).

**Numbers** (the whole combat run at 60, 7,058 list pairs; "phase 3" is the same exe with the three test switches off, `runs\cmbold60`):

| | Phase 4 | Phase 3 |
|---|---|---|
| cuts | 47: window 22, focal 1 (the run's start), camera 14, no camera 10 | 267: window 22, focal 222, camera 13, no camera 10 |
| zoom pairs | 220 (focal factor at most 1.065 a pair) | 0 |
| map objects with rewritten points: another block / the same block re-based | 3,342 / 1,170 pairs | paired by object data |
| entering objects drawn (left out: a record not served) | 3,864 (259) | 0 |
| B's versions replacing A's (A's kept) | 9,585 (741) | 0 |
| records of B served by A's memory | 74,229 of 80,936 (36,694 with A's Gouraud table of the same colours); not served: texture 374, Gouraud 6,333 | - |
| polygons drawn with B's records / left out, over 14,052 interpolated refreshes | 59,259 / 6,317 | 0 / 15,618 |
| VDP2 refreshes (interpolated ones): NBG0 moved / still / cut | 1,768 / 3,169 / 34 | not moved |
| RBG0 moved / still / cut | 11,275 / 2,318 / 82 | not moved |
| NBG1-3 | still (8-10 cuts each at scene changes) | |
| scene list build per refresh | 89 microseconds | 98 |

The water in the camera swing (V-blank 20,285, t = 0.5): its pattern moves by (-34, 52) picture dots (at 2x) from the game's own picture of A to B's; phase 4's in-between picture is at (-20, 24) from A's (half way, to the search's 2-dot step), phase 3's at (0, 0) (A's place while the 3D was half way).

**Pictures** (one per file, caption bar; `Work\sf3pc\v2\sg8d\pics\report\`): `zoom` (the game's A and B and phase 3 / phase 4 at V-blank 18,334, t = 0.5), `edge` (a1-a6: the right edge at 20,285; b1-b6: the top right corner at 20,291), `vdp2` (the water at 20,285), `hd` (the HD pack at 20,291). Flip a phase 3 and a phase 4 picture of the same refresh to compare.

**What is left.** A dotted seam (the water's dots along one edge between two land blocks) remains at combat V-blank 20,291, top right, at t = 0.5 only; the A-position check and the game's pictures do not have it; its cause was not found in time (a block that deforms in place between 1 and 16 units next to a still one is the likeliest). Records of B that A's memory cannot serve (a texture or Gouraud table A does not have) leave their objects out (259 entering objects, 741 replaced ones kept as A's). Vertical cell scroll and colour RAM are not interpolated. The limits (zoom factor 1.25, VDP2 moves 128 dots, the pool's 1 and 16 units) are values to judge by eye. As before: a real 120 Hz display (not available here), the options-menu entry, the owner's review.

### 9.22 PD's Dark Kraken floor drawn as a checkerboard: polylines are not polygons (enhfix, 3 Dec 2026)

The first full sweep (GFXTOUR.md) found the Dark Kraken room of PD (scene 4.4, special battle 1) with parts of the floor drawn as a dithered checkerboard in set C (`--sgl-enhanced 1 --sgl-persp 1 --scene-list 1`), the lower geometry showing through; the exact path (set A) and the reference were solid with a tile grid.

**Isolated** (pd_special1, frame 6,300, scale 2, each switch alone and in pairs, the same program): `--sgl-persp` alone and `--scene-list` alone draw the exact path's picture; `--sgl-enhanced 1` alone (with or without the others) shows the checkerboard. So it is the float polygons, not the perspective or the list.

**Cause.** The checkerboard polygons are 44 a frame, all one SGL sort mode (66), mesh on (CMDPMOD 15EC), flat colour BDEF, Gouraud. Their VDP1 records are command type 5, a POLYLINE: the Saturn draws the four edges of the quad only (the floor's tile grid) and does not fill it; the record's size and source words are not a texture. The front end turned every polygon of an object into a float polygon, and the VDP1 setup's `fquad` reads "command type other than 4" as a textured polygon, so each polyline was drawn as a filled mesh quad textured from the record's stale texture words, over the solid floor below. E2 (gate E2, `--sgl-e2`) saw nothing wrong because it compares vertices, order and attributes, which all agree (polygons compared 309,453, exact 308,448, worse 82 (SGL's fit), missing 0); the enhanced check (`--sgl-enhanced-check`) shows it, as 13,516 textured-class dots at frame 6,304.

**Fix** (`enhanced.cpp` build_list). A polygon whose record partner is a polyline or a line (command type 5 or 6) is not made a float polygon: its record goes into the list as it is, at the polygon's place in the draw order, as the exact path draws it (the lines have integer ends, drawn S dots thick at scale S). Polygons of other types and polygons without a partner (none in the PD run: all 319 paired in the frame checked) are untouched. In the in-between pictures of 60 and 120 frames a second the lines are A's record and do not move between the lists (a polyline's float version is a new feature, not built).

**Checks** (program: the PD image of the sweep, units of main 67556db, export 431d4a4f+x006, platform layer relinked from this tree; the unfixed program is the same units and platform from fdcb00e):
- pd_special1, set C, 41 moments, new program against the exact reference: the checkerboard and the SPECKLE flag are gone (REGION 9 remain, the same moments, each a few blocks: the shadow's and the far wall's float edges against the exact path's integer ones; the sweep had up to 25 blocks and the floor); set A 0 flags (123 pictures).
- S3, set C, battles s3_s4_1, s3_s13_4, s3_s22_1: fixed against unfixed, 38 moments each, REGION / SPECKLE / WHOLE 0, CONTENT 0; set A, the opening, 53 moments, 0 flags, 147 of 147 same-named pictures equal.
- Quick five, E0: 21,579/21,580, 2,652/2,653, 16,210/16,211, 15,245/15,246, 3,914/3,915 (the same numbers as before the change).
- GPU = CPU: 65 of 65, D3D12 and Vulkan (the GPU code is not changed; vdpgpu built from this tree).

### 9.23 60 fps: broken in-between pictures (flicker) and dotted seams (enhfix, 3 Dec 2026)

Two faults of the in-between pictures (t = 0.5) of 9.18-9.21; the pictures at t = 0 and the 30 a second path are not touched (checked below). Found with S3 battle 13.4 (wide4 quick0 run), window 2x, `--sgl-enhanced 1 --sgl-persp 1 --window-sync 1 --frame-rate 60`.

**Flicker while the cursor moves (owner's report).** Presented frames captured on consecutive V-blanks (9000-9059, 13000-13059, 18000-18059) at 60 and at 30: at 30 every frame is steady (the changes are the game's own steps); at 60 one in-between picture (V-blank 9004) is wrong while its two neighbours agree: terrain blocks stand in places they never stand, parts are missing. Frame log, skipped and command counts show nothing (the frames are all presented; their content is wrong), so it is not a pacing or tearing matter (a run at `--pacing 1 --vsync 1` has the same picture content; its frame interval is 17.3 ms).
*Cause* (interp.log of the pair 1438..1439 and a print of its pairing): 12 objects of the map's pool (one submitter) stand `moved by itself`, 128 units apart between the two lists, AND their points were rewritten by 16-24 units (the game gave the pool slot another block). 9.21 told such a block from the same one only for the submitters whose objects the camera explains (`map_sub`); this submitter had none in this pair, so each was paired, slid 128 units and morphed its points in between. That is 127 of 7,005 pairs of the run with rewritten points and a move of 16 units or more; at 49 of those 127 the in-between picture differs from both neighbours (mean grey change beyond 1.5; the worst 23).
*Fix* (`interp.cpp` set_pair): the test "points rewritten, same counts: the same block (< 1 unit) or another block (> 16 units: not a pair)" is made for every object the camera does not explain as well (`map_sub(sub) || !stat`). Another block stays in the world with the camera (A's) and B's enters as 9.21 says. Result on the same 127: 3 of 127 differ beyond 1.5 (all in pairs with pool blocks given other blocks and a camera pan of 76-128 units, the whole run 344 such pairs: 3 differ). The remaining flicker is in pairs where pool blocks are given other blocks during a camera pan (two of the three, both a pan of 128 units in one pair): the entering blocks cannot be served there. A cut for those pairs is in as of 9.24 (`reused > 0` and a pan of 70 units or more: drawn as A; 100 was the first guess and would have missed the 76-unit pair).

**Dotted seams (the open item of 9.21).** Isolated by switching `--interp-enter 0` (gone), by the in-between list's polygons (a block that moves by itself, role 1, next to blocks that stand still, and B's versions beside A's neighbours: shared edges part by up to 0.6 dots) and by a test that widened every polygon's coverage (gone): the float rasteriser covers exactly the true quad, so a crack of a fraction of a dot between two blocks shows the water behind it as a line of dots. The game's own pictures are whole because VDP1 draws the edges. At t = 0 the neighbours' edges agree to a few hundredths of a dot and nothing shows.
*Fix*: `Entry::seam` (set in between for map objects that move by themselves and for B's versions: `interp.cpp`) -> `Poly::seam` -> `FPoly::seam` -> record flag `F_SEAM` -> in `vdp1_fquad.hlsli` such a polygon also covers the dots within `SEAM_DOTS` (0.6 of a 1x dot; 0.35 as of 9.24) of its four edge segments (a band along each segment, not a half-plane: no spikes at sharp corners); its bounding box is wider by that. Nothing is flagged at t = 0, in the A-position check or at 30 a second.

**Checks** (exe: the S3 image of pregate, platform relinked from this tree): V-blank 20,291 t = 0.5: the dotted seams gone (the picture differs from main's at about 39,000 dots of 1.2 million: the widened edges of the flagged blocks); the t = 0 pictures 20,288, 20,290, 20,292 equal main's; 30 a second: 180 consecutive pictures equal main's (see the handover); frame log (game frame + pad per V-blank) at 30, 60, 120 equal over 20,294 V-blanks; GPU = CPU 65 of 65 on D3D12 and Vulkan (the exact path does not use float polygons).

### 9.24 60 fps: the pan cut and the seam band, measured; flicker counts over S1, S2, S3 and PD (enhfix2, 3 Dec 2026)

9.23 left three in-between pictures with wrong terrain (V-blanks 9406, 10283, 12860 of S3 battle 13.4) and a seam band of 0.6 dot set from one frame. Both are now set from the whole run (wide4 quick0 run to V-blank 20,294, 60 fps, window 2x; test programs with a picture hook, not in the tree).

**The pan cut** (`interp.cpp`, `POOL_PAN_CUT`): a pair is a cut (drawn as A, `why=pool pan`) when `reused > 0` (pool blocks given other blocks, 9.23) and the camera's move (`cam_move`, view-space units) is 70 or more. Chosen from measurement: each of the 343 pairs of the run with reused blocks was scored by the grey change of its in-between picture beyond its two neighbours (mean over a 320 x 240 grey picture, change = (|A-B| + |B-C|) / 2 - |A-C|, over 1.5 was called wrong in 9.23). The bad ones: pan 128.0 (12860: 7.9), pan 128.0 (10283: 6.5), pan 76.0 (9406: 1.7). Near-bad: pans 109.8 (1.46), 101.8 (1.35), 117.5 (1.07). Every other pair is below 0.3, including those with pans of 79.5, 85.8, 101.5, 118.0 and 119.5, and every pan up to 65.8. So 100 (the first guess) misses 9406; no pan between 65.8 and 76.0 occurs, so 70 is as small as the data allows and cuts the three bad pairs, the three near-bad ones and five fine ones: 11 of the run's 7,003 pairs (0.16 %). Nothing in the pair's log line (matched, reused, objects) told the five fine ones apart. After it the three bad in-between pictures equal A (score -4.2, -2.1, -11.7); the pairs around them are unchanged.

**The seam band** (`SEAM_DOTS`, `gpu_shared.h`): 0.6 before, 0.35 now. Measured on the same run: a test program painted every dot the VDP1 layer did not cover magenta and counted, per picture, the magenta dots that are one dot wide between other colours (run at 1x, 60 fps, once per band value; the game frames are the same in every run). Those counts hold the picture's own gaps and silhouette notches too (the band closes notches as well: about -4,700 dots per unit of band over the run), so the band is judged by a sign test against 0.6: a closed band has as many pictures with more thin gaps than 0.6 as with fewer. Over the 6,982 in-between pictures: band 0.0: 340 pictures with 10 or more thin dots more than at 0.6 against 108 with 10 or more fewer (20 or more: 85 against 38); 0.15: 198 / 102 (30 / 23); 0.25: 133 / 76 (9 / 14); 0.3: 91 / 58 (1 / 9); 0.35: 61 / 51 (3 / 9); 0.4: 37 / 39 (1 / 3); 0.5: 5 / 9 (0 / 0); 1.0: 52 / 95 (7 / 9). Below 0.35 the surplus is one-sided (cracks); from 0.35 up it is the symmetric scatter of notches. A crack of up to 0.6 dot wide (9.23) is closed by half that, 0.3; 0.35 is the smallest value tested where nothing is left over. Looked at: 9921, 15945, 20291 with 0.6 / 0.35 against 1.0: what 1.0 covers beyond is along the outer silhouette, not inside the terrain.

**Flicker counts** (same grey test, over every in-between picture, 60 fps, window 2x, main 01887a7 against this tree; S1 to V-blank 35,800): S3 13.4 (scene run to 23,800) 63 -> 10 of 8,294 (54 fixed, one at 1.5 -> 1.6); S2 battle 1 37 -> 31 of 10,655 (6 fixed); S3 4.1 48 -> 48 of 8,328; S3 22.1 78 -> 78 of 8,113; S1 battle 1 92 -> 92 of 17,059; PD special 1 3 -> 3 of 6,649; no picture newly flagged. What is still flagged is not the pool fault (the same frames before and after) and is of other kinds: (1) windows opening or changing (portrait panel: frame and portrait stand in different places in the in-between picture; S1 2502, 26236, S2 2490); (2) combat scenes where large ground areas differ from both neighbours (S3 22.1 18364, S2 17299, S3 4.1 13343, PD 11322, S1 32197); (3) combat models and wall textures that differ from both neighbours while A and C are alike (S3 4.1 16029-16089, S3 22.1 21427; the float rasteriser and the VDP1 rule sample the texture differently, so every in-between picture of a still model differs from the exact pictures); (4) effects: the game's own ground flash (S3 13.4 18785) and sparks (13.4 13799, 22222), which the grey test flags though the picture is a blend. Kinds 1-3 were not touched by this work.

**Limits.** The cut shows as a held frame (A twice) at 11 pairs of a 7,003-pair run. 70 comes from one run (13.4); the pool blocks occur in 13.4 and S2 only among the files measured (the other files' counts did not change). The seam band is chosen on that run too. The measurement of the band needs a rebuilt program: `m3/build.py --relink` regenerates the shaders only when a file under `runtime/video/gpu/shaders/` is newer than the generated header, so a change of `SEAM_DOTS` (in `gpu_shared.h`) needs one shader file touched.

**Checks** (final program, platform relinked from this tree onto the S3 and PD units of 9.23): quick five with E0 21,579/21,580, 2,652/2,653, 16,210/16,211, 15,245/15,246, 3,914/3,915; GPU = CPU 65 of 65 on D3D12 and Vulkan; frame log (game frame + pad per V-blank) at 30, 60 and 120 equal over 20,294 V-blanks; 30 a second: 180 consecutive pictures of 13.4 byte-equal to main's; exact path (tour set A): S3 opening 157 pictures / 53 moments and PD special 1 118 / 41, 0 flags; set C against the earlier program: S3 4.1, 13.4, 22.1 0 flags in 38 moments each, PD special 1 REGION 9 at the same nine moments as in 9.22; a window run of 13.4 at 60 fps with `--pacing 1 --vsync 1` (9000-9059): 60 pictures, none flagged, frame interval 16.67 ms.

### 9.25-9.29 60 fps: the in-between pictures' camera, poses, sprites (enhfix3-5, 3-4 Dec 2026)

*Cause* (S3 battle 4.1, V-blanks 16086-16088, and the long stretches 15989-16089, S3 22.1 18022-18044 and 19770-19850): a candidate camera move that explains the objects within the 0.75 unit tolerance was kept as chosen (the move nearest the last pair's, a "steady camera"), though the objects really stood still: the pair's `cammove` read 0.3 in every pair of the stretch while the walls did not move between the two lists (the exact pictures agree to 0.2 grey). Every in-between picture drew the still walls and models 1.3 dots (median over the polygons' vertices; largest 1.5) off both exact neighbours, a shimmer at 30 Hz. With `--interp-at-a 1` (geometry of A, decisions of t) the in-between picture equals A (score -0.1), so the geometry was the cause.
*Fix* (`interp.cpp` set_pair): each candidate move's translation is refined to the median over the objects it explains of B's place less the rotated A's (three passes). The same pair now reads `cammove` 0.0, vertex shift 0.013 dots (median), and a pose of an object that moves by itself keeps the part of its matrix that is not a rotation times a scale (9.26: `Pose::err`, run from A's to B's), so u = 0 and u = 1 are the matrices themselves.
*9.27 (windows opening; S1 battle 1 2502).* The sprite groups are the submitter's entries; a window that opens may have a frame's corners in one group in A and in another in B. The alignment paired A's corners with the new, larger window's pieces (moves of 9 and 40 dots) and the group's common move, which A's unmatched sprites follow, moved the portrait inside the frame by 20 dots. Fix (`interp.cpp`, before the alignment): a sprite whose identical twin (same words 6-13, texture address, colour, size) stands in another group of the other list, with no twin in its own group, is paired with it and stands still; it is left out of the alignment.
*9.28 (S3 13.4 15849, 15851).* The refine of 9.25 took the median over all explained objects; the far backdrop (depth ~220, 1.5 dots per unit) set a 0.5 unit move, which near objects (depth ~25, 14 dots per unit) take as 7 dots, while they really moved 0.76 dots from A to C (PDUMP of V-blanks 15846-15852: objects 47-78 stood 3.5 dots off both exact pictures; with the refine off they stood on A). Fix: the refine takes the weighted median, weight 1/z^2 (z = the object's depth in A), so the places count as the eye sees them.
*9.29 (S2 battle 1 17289-17309, a fast camera swing).* The objects' matrices stand up to 0.04 off square (columns' dot products to 0.044), so B's matrix times the inverse of A's is no rotation: the voting kept only pairs within 0.05 of one and the candidate carried the skew (about 5 units of place error at depth 130). The pair 8186 found 7 statics of 41 (the other crates became movers with no pose, element-wise lerp, in-between pictures with the crates 75 dots off). Fix: the tolerance is 0.12 and the candidate's rotation is the nearest rotation (quaternion from B's over A's, normalised).
*Numbers* (flagged in-between pictures: the grey change beyond the neighbours over 1.5; before = main ec698e1, after = this tree, same six runs): S3 13.4 10 -> 2 of 8,294; S3 4.1 48 -> 1 of 8,328; S3 22.1 78 -> 3 of 8,113; S1 battle 1 92 -> 3 of 17,060; S2 battle 1 31 -> 5 of 10,655; PD special 1 3 -> 1 of 6,649. The 15 left (13.4 13811, 18785; 4.1 13343; 22.1 9552, 9554, 18364; S1 31318, 31731, 32197; S2 15865, 15877, 17309, 17820, 18032; PD 11322) have the in-between picture further from both exact pictures (dab, dbc 5-50) than they are from each other (dac 2-37): the numbers fit fades and effects blending (kind 4), not displaced geometry; they were not looked at picture by picture except 22.1 18364, a game fade (9.25 first measurement). The "ground areas" fault seen in S2 17289-17309 was the camera estimate of 9.29.

### 9.30 60 fps: a camera one block off on rows of look-alikes; message lines held on a row step (R6, 14 Dec 2026)

Two of the owner's R5 reports (Work/runs/playtest_issues.md P25, P24), found by reading the code; the window runs that measure them
on the game wait for the owner (the plan: the SF3PC scratch notes r6issues/P25_P26.md).

**P25, S1 battle 2 (the Docking Pier), 60 fps: "camera glitches" moving down the bridge, "crates appear for a frame or two at places
they shouldn't be".** The camera's candidates (9.19, 9.25) are scored by the objects they explain, and among those within 10 % of the
best the one nearest the last pair's move is taken. On a row of look-alikes (one object data: a bridge's planks, crates in a line) a
move off by one block explains as many of the row as the true move, and one more for each row when the camera moves along it (a
block comes into view at the far end as one leaves at the near end). With few objects that puts the true move outside the 10 %: two
rows of four and one block of its own look give 8 for the move one block off and 7 for the true one (7 < 7.2). The row's blocks were
then paired with their neighbours and drawn half a block off in the in-between picture, while the other objects stood right.
*Fix* (`interp.cpp` set_pair): each candidate also counts the objects it explains whose look is the only one of its kind in A and in
B (`Cam::unique`; a move off by one block explains none of them). The candidates within 10 % of the most such objects go on to the
rule as before; a scene with none (only look-alikes) is chosen as before. `--interp-log` shows the count (`camuniq`).

**P24, the level-up message, 60 fps: "Levelup text lines appear to jump up/down".** X014's message window (decomp s3/x014.c
`x014_message`) moves its bottom line up a whole row, 16 dots, in one picture, and types the new line under it. The glyphs are
the same sprites before and after, so they were paired and the in-between picture showed the line halfway between the two rows, a
place the game never shows. *Fix* (`interp.cpp`, the sprites): a matched pair of X003 text glyphs (colour mode 1, 16 x 14 dots:
the test `runtime/app/fontpack.cpp` makes) whose move is a whole-row step (no x move, every y by the same multiple of 16, not 0)
stays at A's place (`sprites_text_held`, `spr_held` in the log). A window that slides moves its text as before.

*Checks* (SYNTHETIC unit test of `set_pair`, hand-made scene lists, not a game state: the SF3PC scratch r6/itest): with R5's code
the two rows of four and the unique block give the move 26 units (one block off, 8 explained) and the row step moves the 3
glyphs; with this code the move is the true 6 units (7 explained, 1 unique) and the 3 glyphs are held; a scene of look-alikes only
(ten blocks, nothing entering) and glyphs sliding 4 dots sideways come out as before.

### 9.31 60 fps: the in-between camera as a screw; 9.30's camera rule withdrawn (R6, 14 Dec 2026)

**P26, S1 battle 2, the Masked Priest's Tornado at 60 fps: "odd frames appearing and he also seems to stutter from side to
side".** Two window runs of the owner's S1 battle 2 (AI against AI, the owner's settings, `--interp-log`, the traces), R5's program
and r6's, played the same game (the list serials equal at all 14,245 pairs). The Tornado spins its target (Tiger) where he stands,
20 to 42.7 degrees a picture for about 120 pictures, while the real camera hardly moves: the magic circle on the floor turns well
under 10 degrees a picture (71 to 76 % of its line pixels stay in place between the game's pictures; the same picture turned by
10 degrees keeps 46 %), and the Priest stands at the same place on the screen. The camera reading took Tiger's 20 parts, the
largest group moving together, for the world (`statics=20 caminl=20`), so the camera read turns about Tiger's upright axis, and
the Priest, still on the screen, moves by himself against it: 55 to 74 units a picture on a circle of about 88 units about that
axis (the trace). Every pair's interval was 2 V-blanks (no holds, no freezes: not the pacing). Two things put the in-between
picture off: `place` turned the in-between camera by the slerp of D's rotation but moved it by u of D's translation, which for a
turn about an axis puts the view on the chord (up to |t| x angle / 8: 52 units and 42 degrees, about 5 units), and the Priest's
own move is interpolated on its chord too (about 6 units towards Tiger in the middle). In the window's screenshots (1280 x 960)
the Priest stood 32 to 62 px to the right of the middle of the game's two pictures in each in-between one (48 to 93 px at 1920,
8 to 15 Saturn dots), a jitter at 30 Hz.
*Fix* (`interp.cpp` `screw_t`): the translation u of the way is the screw of D: the turn about D's own axis through the point c
with (I - R) c = t's part across the axis (c = (t_across + cot(angle / 2) n x t_across) / 2), and the slide along the axis in
proportion: (I - Ru) c + u t_along. What turns about an axis keeps that axis in place; a pan (no turn) is as before; the difference
from u t is at most |t| x angle / 8, so a small turn read during a pan moves nothing visibly. Objects' own moves are as before (a
spinning object that also flies straight would curve as a screw).
*Checks*: SYNTHETIC unit test of `build` at t = 0.5 (hand-made scene lists: the SF3PC scratch r6issues/itest26): eight objects of
their own looks, the camera circling the point 150 units ahead by 40 degrees: R5's code drew that point 9.05 units off, this code
0.00; a pan of 20 units is half way in both. The third window run (R6's program, the same game): the camera choice equal to R5's at
all 14,245 pairs; the in-between pose alone differs (the polygons it culls: `drop` / `fromb` at 209 refreshes, 208 of them at
pairs whose camera turns 0.5 degrees or more; freezes 76 in both). Tiger now stands still in the in-between pictures; the Priest
14 to 29 px (1280 x 960) right of the middle, half of before. The floor (RBG0, still mixed word by word) does not pulse: the
circle's right and far edges in the in-between pictures are a median 0.5 to 6 px (1280 x 960) from the middle of the game's.
*Not yet* (R7): the rest of the Priest's offset, and his shadow, drawn 218 to 252 px right and 76 to 98 px up (1280 x 960; 58 to
68 Saturn dots) of its place in both game pictures in every in-between picture of 28357 to 28363 (R5's program the same): both are
moves interpolated against the camera read from Tiger's spin. The cause is the camera choice (P25: a rule that weighs how well
each camera explains all the objects would take the still camera here); interpolating a moving object in the frame where it turns
less (the world's or the camera's) would also keep both in place.

**9.30's P25 camera rule withdrawn.** In the same two runs the rule changed the camera at no pair of the battle map (the owner's
bridge case did not come up with the AI moving) and at 218 pairs of the combat scenes: at 180 a camera explaining fewer objects
than R5's, and at 110 the largest move left unexplained grew by 5 units or more (it never shrank by 5). A fighter's parts are
each of a look of their own, so the move of one fighter (9 parts) was taken for the camera's where R5 read a still camera from
18 objects. The choice is R5's again; `Cam::unique` is still counted (`camuniq`). P25 stays open for a rule that weighs how well
each candidate explains all the objects.

### 9.32 60 fps: units drawn off their path while the camera turns; a sliding window torn (R9 reports, 24 Dec 2026)

**R9, the owner at 16:9 and 60 fps: "sprites flickering when holding down the camera rotation, once every 360 degrees or so"; and
the lead's measures of the same day (mirrored units every half turn, units paired crosswise, a window torn in S2 combat).**
Headless runs with the owner's sf3pc.ini and switches and R9's program (BATTLE_PREP left out: the story harness does not pass the
preparation screen); the stretches below dumped refresh by refresh as VDP1 command lists, the in-between pictures included. The
rotation: S1 battle 2 from the owner's S1 file (a copy), the opening lines, then L held 1,200 frames and R 600 (two full turns), at
16:9 and at 4:3. Combat: battle 1 of S1, S2 and S3 with the AI playing both sides. The faults are in the in-between pictures only;
R8's program has them too (the interpolator is the same in R8 and R9), and the game's own pictures have none.

*Causes* (`interp.cpp` set_pair, the sprites). The sprites are paired group by group (a group: one submitter's entries of one kind
and command) by a monotone alignment that keeps the lists' order; an A sprite left without a partner follows its group's common move
(the median of the group's pairs, `sprite_follow_` in build). While the camera turns, that median is the far sprites' move, 25 to 31
dots a picture. Four ways a unit was drawn off its path for one refresh:
1. *Groups.* The battle map's unit bodies come from two functions (0603CCCC and 06039F7C): in each picture one body is sent by the
   other function, and which body that is changes from picture to picture. A body that changed groups had no partner: lists 3550 and
   3551, the mage's body (CMDSRCA A6C0) drawn 14 dots right of both game pictures.
2. *Mirrors.* Every half turn the units face the other way: the same texture and size with the other flip bits (CMDCTRL 0x30), which
   the alignment does not pair. List 3554 (refresh 8050): A1A0 at 128 / 142 / 128 (A, in-between, B), A340 96 / 111 / 96, A6C0
   64 / 79 / 64; list 3552 (8046) A520 159 / 172 / 159; every 32 list pairs (serials 3106, 3138, ... 3554).
3. *Depth.* Two units whose order in the list changed were paired crosswise: list 3554, one unit's upper half (depth key 03C8 in A)
   with the other's (0421 in B), and 0419 with 03CC; drawn 15 to 20 dots off. Of the rotation run's keyed pairs, those whose depth
   key changed more than 0x20 beyond the list's median change disagreed with their neighbours' move in 85 of 89; below that, in 4 %.
4. *Windows.* A window's pieces are many look-alikes (its edges, the letters); when it slides farther than their spacing the
   alignment pairs some pieces with their neighbours' look-alikes. S2 combat, list 7839 (refresh 16832): the "Blaze L1" window slides
   60 dots; its corners were drawn 30 dots on, edge pieces 5 back, letters 13 to 17 on: torn for one refresh.

*Fix*, after the alignment (each step has its TEST switch; all three off give R9's pairing):
- Depth (`InterpParams::sprite_depth`, TEST `--interp-sprite-depth 0`): a pair of keyed sprites whose key changed more than
  `SPRITE_KEY_JUMP` (0x20) beyond the list's median change is undone. A unit's sprite left without a partner moves like its nearest
  paired sprite of about its depth within `SPRITE_NEAR` (32 dots: its other half, its shadow), else it stays at A's place; sprites
  without a key (windows) keep the group's common move (9.27).
- Groups and mirrors (`sprite_regroup`, TEST `--interp-sprite-regroup 0`): the sprites left without a partner pair with a look-alike
  left without one in the other list, in any group: the same CMDCTRL but for the flip bits, size, texture and colour, both with a key
  or both without, and by the depth rule; the nearest first, within the limit after the common move. A pair whose flip bits differ is
  drawn as A's record moved as a whole by the centre's move (A's flip until B).
- Windows (`sprite_window`, TEST `--interp-sprite-window 0`): a window is a set of sprites without a key whose boxes touch in A.
  When one slide takes at least 90 % of its pieces onto look-alikes of their own in B (within 1 dot) and the alignment paired any of
  them otherwise, its pieces are paired by that slide (a piece with no look-alike there follows it); a slide farther than the limit
  leaves the whole window at A's place for the refresh. A window whose pieces move each their own way (one that opens, a marker that
  spreads) has no such slide and keeps the alignment's pairs.
P lines: `spr_regroup`, `spr_mirror`, `spr_depth` (pairs undone), `spr_near` / `spr_uheld` (units without a partner moved with a
neighbour / left at A), `win_slid`, `win_held`.

*Checks*: SYNTHETIC unit test `tests/interp_unit` (`interp_sprites_test.cpp`, hand-made scene lists: `python -I
tests/interp_unit/run.py`): ten cases (a unit's body changing groups, identical sprites changing places, a piece leaving, a HUD,
mirrored units, crossed halves, a half without a partner, the window sliding 60 and 10 dots, four arrows spreading from one place);
R9's code fails cases 1, 2 and 5 to 8 (case 5 draws the mirrored units at 142 / 111 / 79 as in list 3554), this code passes all. The
rotation run with this code (16:9 / 4:3): of the sprites whose flip bits differ between the two game pictures (75 / 46), none is
drawn more than 2 dots off the way from A's place to B's (R9: 17 / 20); in-between sprites more than 6 dots from the middle of their
two places (flip bits left out of the match) 3 / 1 (R9: 85 / 58): a unit held at A's place and two 6 dots off a 35-dot move; at 4:3
one 7 dots off a 28-dot move. Refresh 8050: A1A0 at 128 / 128 / 128 (A, in-between, B; R9 142 in between), A340 96 / 96 / 96 (R9
111), A6C0 64 / 65 / 64 (R9 79); 8046: A520 159 / 159 / 159 (R9 172). S2 combat 16832: the window's 15 pieces drawn 30 dots on, all
with A's look. In the three combat runs the window step re-paired 511 / 338 / 560 windows: 8 / 56 / 48 (S1 / S2 / S3) the 60-dot
slides of the spell and item windows, the rest still windows (slide 0) with about one piece changed (a digit, a cursor), which the
alignment had paired with a look-alike elsewhere in the window and now stays in place. The owner's Synchronology save (S2 battle 10,
a full turn of the camera): of 63 mirrored sprites none of the units' bodies is off its way, two other sprites are (an 80 x 49 sprite
at 6416 by 10 dots, one by 2 dots); on the camera's turn R9 drew 10 of 40 mirrored sprites 2 to 9 dots off their way. With the three
TEST switches off (and 9.33's), the program's interp.log P lines equal R9's at all 3,923 list pairs of the rotation run, and S1
combat's 191 dumped refreshes equal R9's.
*Not yet*: the window's dark ground is on VDP2 (no VDP1 command draws it); the in-between's VDP2 memory, mixed word by word (it equals
neither picture's), shows it at B's place, 30 dots right of the window's pieces (R9 the same).

### 9.33 60 fps: combat models shrunk, or drawn in a pose of neither picture (R9 report, 24 Dec 2026)

**R9, the owner: "some slight flicking of defender models during combat scenes".** The same runs as 9.32 (combat: battle 1 of S1, S2
and S3, the AI playing both sides; the owner's save in S2 battle 10). Two faults, in the in-between pictures only (the game's own
pictures have neither):
1. *Skew.* X014's part matrices stand up to 0.12 off square at times (the columns' largest dot product). Past 0.03 `decompose` (R9
   `interp.cpp` line 129) gave no pose, and the part's matrix was mixed element by element (lines 1126 to 1134), which shrinks a part
   that turns by cos(angle / 2): a part turning 80 degrees was drawn at 0.77 of its size, one turning 170 degrees at 0.09.
2. *Snaps.* At some pictures most parts of a fighter turn 60 to 177 degrees at once: S1 V-blank 26592 (lists 12791..12792: 22 of
   26 parts more than 60 degrees, 11 more than 90), S1 26035 (7 parts more than 90, the largest 166), S2 18301 (as at 26592). The
   in-between drew each part half way (those turning more than `max_degrees`, 150, at A's place): the model came apart, in a pose of
   neither picture, for one refresh.

X014's own animation state (the animation id +0x66 and clock +0x5C, read for each part while it is drawn: a trace program, not kept)
does not mark these snaps: at lists 12792, 12535 and S2 8540 the model keeps animation 48 and its clock moves one step; the turns
come from the animation's keys. The state does mark the animation changes (X014 `x014_anim_seek` / `x014_anim_start`: an id change
or a clock jump: 42, 189 and 99 model pairs in the S1, S2 and S3 runs), two thirds or more of them with no part turning more than 15
degrees. Every model pair with a part turning more than 90 degrees in the three runs is either such a change (S1 28461; S2 13292,
17029, 17645; S3 19030, 21869, 22369, 23856, 23898, 26336) or a snap inside one animation (the three above and their repeats; S2
13324, 14061, 15909, 17061; S3 23907); the ordinary animation's largest turns are 82 to 89 degrees (S1 26535, S2 13897, S3 19429,
23905: in the pictures smooth and whole).

*Fix* (`interp.cpp` set_pair, `p0/src/sgltap.cpp`):
- `decompose` takes a tolerance, `InterpParams::pose_skew` (0.25; TEST `--interp-pose-skew 0.03`: as R9). Up to 0.03 the columns are
  the rotation as before; beyond, the nearest rotation to them (the polar decomposition's rotation, `nearest_rotation`), so a skewed
  part turns at its size (P lines: `skewed`).
- The capture keeps, for each part of an X014 combat model (submitter 0x06098AA8, `x014_ramp_of`, which `x014_part_draw` calls for
  each part of the model *0x0609CFCC), that model (`Entry::x014_model`). `InterpParams::model_cut` (90 degrees; TEST
  `--interp-model-cut 0`: part by part, as before): when a part of an X014 model turns more than that, every part of that model
  keeps A's pose for the refresh (drawn as a still object, with the camera's move); the other model, the camera and the scenery stay
  smooth. Other objects (the battle map's) are interpolated part by part as before. P lines: `models_held` (models, parts).
- The 6-picture change of the defender's shading at a hit is X014's own (the game's pictures have it) and is left as it is.

*Checks*: SYNTHETIC unit test `tests/interp_unit/interp_poses_test.cpp` (hand-made scene lists): four cases (a part 0.08 off square
turning 80 and 170 degrees; two X014 models beside scenery, one with a part turning 120 degrees, one turning 20; the first model's
parts as battle-map objects); R9's code fails cases 1 to 3, this code passes all. The combat runs with this code: the hold fired at 6
/ 14 / 9 model pairs (S1 / S2 / S3), all X014 models (060B4800, 060B49C0), none on the battle map; in the rotation run once, at a
fight. In the pictures, at S1 26592 and 26035 and S2 18301 the defender in the in-between is the picture before it (its parts within
3 dots of A's places, which is the camera's move), and the next picture is the game's own (not repeated or skipped); the ordinary
animation at S1 26536 (a part turning 85 degrees) is smooth and whole. The cost: an animation change with a part turning more than 90
degrees is held too (S2 13292, wings flapping 113 degrees: one 30 fps step). The owner's save (S2 battle 10): one hold, the fight at
refresh 6527 (6526's pose; 6528 the game's next), where R9 drew the model's parts part way (57 of the list's objects mixed element by
element). With the TEST switches of 9.32 and these two off, the P lines equal R9's at all 3,923 list pairs of the rotation run (the
new counters 0) and S1 combat's 191 dumped refreshes equal R9's.
