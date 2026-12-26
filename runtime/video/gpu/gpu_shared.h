// Layouts shared by the C++ side and the HLSL shaders (both include this file): the VDP1 command records, the VDP2
// frame constants and the VDP2 per-line parameters. Everything is an array of 32-bit words at fixed indices, so the
// two languages agree without struct packing rules.
#ifndef VDPGPU_SHARED_H
#define VDPGPU_SHARED_H

#ifdef __HLSL_VERSION
// (26 Dec 2026) Every storage buffer of the shaders is a ByteAddressBuffer / RWByteAddressBuffer of 32-bit words, read and
// written word by word through these. SDL 3.4's D3D12 back end makes each storage buffer view a raw one (R32_TYPELESS, the
// RAW flag, no structure stride); a StructuredBuffer declared over a raw view is a mismatch D3D12 leaves undefined (an NVIDIA
// card took the shader's stride; a player's AMD card showed a black picture). In SPIR-V both are the same storage buffer.
#define LDW(b, i) ((b).Load((uint)(i) * 4u))
#define STW(b, i, v) ((b).Store((uint)(i) * 4u, (uint)(v)))
#endif

// ---- VDP1 ------------------------------------------------------------------------------------------------------------
// One record per drawing command, in list order, with the state the list had at that command (local coordinates added,
// clipping rectangles, Gouraud table read) and the coordinates already at the internal resolution.
#define C_KIND      0   // K_QUAD, K_NORMAL, K_LINES
#define C_CTRL      1   // control word (flip bits 4-5)
#define C_PMOD      2   // draw mode word
#define C_COLR      3   // colour word
#define C_TEXBASE   4   // texture byte address in VDP1 VRAM
#define C_TEXW      5
#define C_TEXH      6
#define C_XA        7   // vertices A-D (x, y); K_NORMAL: A = top left; K_LINES: the line ends
#define C_YA        8
#define C_XB        9
#define C_YB        10
#define C_XC        11
#define C_YC        12
#define C_XD        13
#define C_YD        14
#define C_N         15  // K_QUAD: steps along the edges (lines - 1); K_NORMAL: rows - 1
#define C_G0        16  // Gouraud values A-D (5:5:5)
#define C_G1        17
#define C_G2        18
#define C_G3        19
#define C_SYSX1     20  // system clip (inclusive), at the internal resolution
#define C_SYSY1     21
#define C_UX0       22  // user clip (inclusive), at the internal resolution
#define C_UY0       23
#define C_UX1       24
#define C_UY1       25
#define C_ECOFF     26  // first entry of this command's lines in the end-code table, or EC_NONE
#define C_FLAGS     27  // F_* bits
#define C_NLINES    28  // line records of the command
#define C_INDEX     29  // index in list order (debugging)
#define C_THICK     30  // K_LINES: parallel copies per segment (the scale; 1 at 1x)
#define C_VBASE     31  // byte offset of the VDP1 VRAM copy the command's texture and colour table are read from
                        // (0; the replay's test oracle can give a command another copy)
#define CMD_WORDS   32

#define K_QUAD      0
#define K_NORMAL    1
#define K_LINES     2
#define K_FQUAD     3   // a float polygon (SG4b, docs/SGL_PATH.md section 9.8): vertices in C_XA.. as float bits, in internal
                        // dots from the first dot's centre (index space); Gouraud packed two to a word; 1 / w in four words

#define F_TEXTURED  1u
#define F_AA        2u   // scan lines get the gap-filling dot
#define F_HIRES     4u   // drawn above 1x: texel stepping by dot centres
#define F_POLYLINE  8u   // K_LINES: four segments A-B-C-D-A (else one, A-B)
#define F_FILTER    16u  // bilinear texture filtering (RGB textures, above 1x or when asked)
#define F_ENDCODE   32u  // K_FQUAD: the texture holds end codes and they are on (the dot's row is scanned for them)
#define F_EDGEFAT   128u // K_QUAD above 1x: the first and the last scan line also drawn as S / 2 copies shifted outward (a whole 1x dot thick), see vdp1_common.hlsli line_setup
#define F_SIDEFAT   512u // K_QUAD above 1x: every scan line also drawn out to the ends of the 1x blocks its end points lie in (the quad's side edges cover whole 1x dots), see vdp1_common.hlsli line_setup
#define F_SNAP      2048u // K_QUAD above 1x, not a rectangle: the scan lines' end points lie between the 1x quad's end points (the 1x line's dot centres), not on the ideal edge
#define F_TEX1XALL  4096u // with F_TEX1X: also textures the 1x quad enlarges take their 1x dot's texel (experiment, VDPGPU_TEX1X=2)
#define F_RECT      256u // K_QUAD above 1x: an axis-aligned rectangle (its vertices are at block edges, not centres)
#define F_TEX1X     1024u // K_QUAD above 1x: a texture the 1x picture shrinks takes the texel its 1x dot takes (rows: line_setup, columns: dot_column), not every texel
#define F_SEAM      8192u // K_FQUAD: the polygon also covers the dots within SEAM_DOTS of its edges (docs/SGL_PATH.md 9.23)
#define SEAM_DOTS   0.35f // F_SEAM: how far outside its edges (in 1x dots) a polygon still covers a dot (9.24: half the widest crack measured; 0.6 before)
#define F_PERSP     64u  // K_FQUAD: (s, t) perspective-correct by the four 1 / w (a textured polygon whose corners are coplanar; SG4c)
#define F_OUTLINE   16384u // K_QUAD above 1x: a character sprite (app/spriteedge.h): its silhouette cut along a smooth line (vdp1_common.hlsli texel_outline), the texels inside as drawn
#define F_OUTLINE_L 32768u // with F_OUTLINE: the lighter cut (2 x 2 texels; else 3 x 3)
#define F_OWNSHAPE  65536u // a glyph whose HD image has its own shape (HDC_OWNSHAPE): drawn where the image is not clear, wherever the original's texels are

// K_FQUAD record: the words the other kinds use for lines are free, so the float polygon fits the same 32
#define FQ_GAB      C_G0   // Gouraud A | B << 16 (5:5:5 each)
#define FQ_GCD      C_G1   // Gouraud C | D << 16
#define FQ_INVW0    C_G2   // 1 / w of A..D as float bits (kept for the perspective-correct mapping, a later switch)
#define FQ_INVW1    C_G3
#define FQ_INVW2    C_N
#define FQ_INVW3    C_THICK
#define FQ_HD       C_ECOFF   // HD texture table slot + 1 (SG4c, HD_TAB_WORDS below); 0: the texture is read from VRAM
#define XQ_HD       C_THICK   // K_QUAD / K_NORMAL (SG4d, the exact path's sprites): the same slot + 1 (C_THICK is only used by K_LINES)

// SG4c: the 24-bit colour plane. One word a dot of the sprite layer at the internal resolution beside the 16-bit words (the
// buffer fb24): 0 = the dot shows its 16-bit word's own colour; else bit 31 set and bits 23-0 the colour the dot shows
// (0x00BBGGRR, the order VDP2's composition works in). The 16-bit word is written as always: VDP2 takes priority, colour
// calculation and shadow from it, the colour from the plane where the plane has one.
#define PL_ON       1u   // Vdp1Params p_plane / Vdp2Params q_plane: the plane is written / read
#define PL_G24      2u   // Gouraud without the 5-bit rounding (polygons whose colour is RGB)
#define PL_RGB      4u   // the sprite layer shows RGB words (SPCTL bit 5): only then a polygon's RGB plane colour means what its word means
#define PLANE_FLAG  0x80000000u

// HD textures: one buffer (the pool; SDL's D3D12 allows 8 read-only storage buffers a shader). Its first HD_POOL_BASE words are
// the table, HD_TAB_WORDS a slot: the image's first pixel (a word index in the buffer), its width and height in pixels, its scale
// (pixels per original dot, bits 0-7; bits 8-15: the mip levels held, hdmip, 1 or 0 for none). The images follow, R | G << 8 | B << 16 | A << 24 per pixel, row by row; a mip chain follows the image's level 0 (level k: ceil(level k-1 / 2) a side, down to 1 x 1).
#define HD_TAB_WORDS 4
#define HD_TAB_SLOTS 8192
#define HD_POOL_BASE (HD_TAB_SLOTS * HD_TAB_WORDS)

// Scan-line records (vdp1_lines.hlsl): every line of every record set up once per frame, read by the end-code pass and
// the rasteriser's tiles (which set each line up again per tile before)
#define LN_X0       0   // the line's first and last points
#define LN_Y0       1
#define LN_X1       2
#define LN_Y1       3
#define LN_V        4   // the stored texel row; bit 31: the line lies wholly outside the system clip
#define LN_G        5   // Gouraud at the ends (5:5:5 each, the last in the upper half)
#define LN_TC       6   // the texel row, continuous (texture filtering; float bits)
#define LN_EXT      7   // bits 0-3: dots added before the line's first dot (F_SIDEFAT), 4-7: after its last; bits 8-10: the 1x column mapping (LC_* below)
#define LN_C1       8   // the 1x line the dots lie in, for the column mapping: its first dot's major-axis coordinate (low 16 bits, signed) and its steps (upper 16 bits)
#define LN_WORDS    9
#define LC_ON       1u  // texel columns by the 1x dot (a texture the 1x line shrinks)
#define LC_XMAJ     2u  // the 1x line's major axis is x
#define LC_NEG      4u  // ... and runs toward smaller coordinates

// end-code table: per line of a command that can meet end codes, the first dot not drawn
#define EC_NONE     0xFFFFFFFFu

// VDP1 tiles are TILE x TILE dots, one workgroup of 256 threads each (the shader also builds with TILE 32: 4x-8x frames
// measured slower with it, 8.6 against 7.9 ms at 8x)
#ifndef TILE
#define TILE        16
#endif

// ---- VDP2 ------------------------------------------------------------------------------------------------------------
// Frame constants: five layer blocks (NBG0-3, RBG0) then the globals.
#define LY_ON       0
#define LY_CHCN     1
#define LY_BITMAP   2
#define LY_BMSZ     3
#define LY_CH2      4
#define LY_PND1     5
#define LY_CNSM     6
#define LY_SPLT     7
#define LY_SCN      8
#define LY_SPRSUP   9
#define LY_SCCSUP   10
#define LY_PLSZ     11
#define LY_MPOF     12
#define LY_CAOS     13
#define LY_TPON     14
#define LY_PRIO     15
#define LY_SFPRM    16
#define LY_SFCCM    17
#define LY_CCEN     18
#define LY_RATIO    19
#define LY_BMPAL    20
#define LY_BMPR     21
#define LY_BMCC     22
#define LY_PLANESW  23
#define LY_PLANESH  24
#define LY_WCTL     25
#define LY_ZY       26  // vertical step per line (8 fraction bits), for sampling between lines above 1x
#define LY_MP       32  // 16 map entries
#define LY_WORDS    48

#define FC_LAYER(l) ((l) * LY_WORDS)
#define FC_G        (5 * LY_WORDS)
#define FC_DISPON   (FC_G + 0)
#define FC_WIDTH    (FC_G + 1)
#define FC_HEIGHT   (FC_G + 2)
#define FC_CRAMMODE (FC_G + 3)
#define FC_SFSEL    (FC_G + 4)
#define FC_SFCODE   (FC_G + 5)
#define FC_SPTYPE   (FC_G + 6)
#define FC_SPMIXED  (FC_G + 7)
#define FC_SPCCN    (FC_G + 8)
#define FC_SPCCCS   (FC_G + 9)
#define FC_SPCCEN   (FC_G + 10)
#define FC_SPCAOS   (FC_G + 11)
#define FC_SPWINEN  (FC_G + 12)
#define FC_WCTLSPR  (FC_G + 13)
#define FC_WCTLCC   (FC_G + 14)
#define FC_CCCTL    (FC_G + 15)
#define FC_LNCL     (FC_G + 16)
#define FC_LCRATIO  (FC_G + 17)
#define FC_BKRATIO  (FC_G + 18)
#define FC_CLOFEN   (FC_G + 19)
#define FC_CLOFSL   (FC_G + 20)
#define FC_SDCTL    (FC_G + 21)
#define FC_KTCTL    (FC_G + 22)
#define FC_KTAOF    (FC_G + 23)
#define FC_RPMD     (FC_G + 24)
#define FC_ROVR     (FC_G + 25)
#define FC_KX0      (FC_G + 26)   // rotation parameter sets A and B: kx, ky, dkax (3 words apart)
#define FC_KY0      (FC_G + 27)
#define FC_DKAX0    (FC_G + 28)
#define FC_SPRIO    (FC_G + 32)   // 8 sprite priorities
#define FC_SRATIO   (FC_G + 40)   // 8 sprite ratios
#define FC_OFF      (FC_G + 48)   // colour offsets A and B: 6 signed values (k * 3 + channel)
#define FC_NBGLOCK  (FC_G + 54)   // VRAM banks (bit 0 A0 .. bit 3 B1) the rotation screen takes: NBG0-3 read 0 there
#define FC_WORDS    (FC_G + 64)

// Per-line parameters (one record per line of the 1x frame)
#define LP_SX(n)    ((n) * 3 + 0)  // NBG n: horizontal scroll at x = 0 (8 fraction bits), line scroll included
#define LP_PY(n)    ((n) * 3 + 1)  // NBG n: vertical position of the line (8 fraction bits)
#define LP_STEP(n)  ((n) * 3 + 2)  // NBG n: horizontal step per dot (8 fraction bits)
#define LP_W0X0     12             // windows W0, W1 on this line: [x0, x1] (empty when x0 > x1)
#define LP_W0X1     13
#define LP_W1X0     14
#define LP_W1X1     15
#define LP_BACK     16             // back screen colour (0x00BBGGRR)
#define LP_LC       17             // line colour screen colour (0x00BBGGRR)
#define LP_ROT(k)   (18 + (k) * 14)  // rotation set k: xsp, ysp, xp, yp, dX, dY, ka as 64-bit (lo, hi) pairs
#define LP_WORDS    48

// Above 1x: the VDP2 pre-pass's record per 1x dot (vdp2_prep.hlsl)
#define PR_NBG(n)   (n)            // NBG n: PR_FLAT when every output dot of the 1x dot samples the same plane dot; then
                                   // PR_ON when that dot is drawn, with its colour (0x00BBGGRR), priority (bits 24-26),
                                   // colour calculation and RGB-data flags
#define PR_RFLAGS   4              // RBG0: bit 0 computed, bit 1 transparent (coefficient)
#define PR_RX       5              // RBG0 position at the 1x dot: integer parts, then the fractions (16 bits each)
#define PR_RY       6
#define PR_RFRAC    7
#define PR_RDXX     8              // its change to the next dot (x, y) and to the next line (x, y), floats
#define PR_RDYX     9
#define PR_RDXY     10
#define PR_RDYY     11
#define PR_WORDS    12
#define PR_FLAT     0x80000000u
#define PR_ON       0x40000000u
#define PR_DIRECT   0x10000000u
#define PR_CC       0x08000000u

#endif
