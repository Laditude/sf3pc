// VDP1 rasteriser: one workgroup (256 threads) per TILE x TILE framebuffer tile that has commands (TILE 16 or 32; the
// others only hold the erase value: vdp1_fill.hlsl). The CPU bins the commands by bounding box; each
// tile starts from the erase value and applies its commands in list order, so every dot sees the writes in the
// order the hardware makes them.
//
// Inside one command, the dots of one scan line never repeat a framebuffer dot (the walk moves one step along the
// major axis per dot and a gap-filling dot is never on another dot of its line), so only different lines of a command
// can meet on a dot, and then the later line wins. Per command and tile:
//   1. the command's lines are tested in chunks (one chunk per thread) for reaching the tile, giving a line range;
//   2. one thread per line of the range sets the line up (end points, texel row, Gouraud ends, the dot span inside
//      the tile, the end-code limit) into shared memory;
//   3. one thread per dot of those lines (at most TILE + 2 per line) computes its position, texel and colour and
//      combines it with shared-memory atomics:
//        replace, half luminance, Gouraud:  atomic max of (line + 1) << 16 | colour: the last line's colour survives
//        MSB on:                            a hit flag (idempotent)
//        shadow:                            a hit count (each hit halves; order free)
//        half transparency:                 colour and hit count; if any dot of the tile is hit twice, the command
//                                           is redone line by line (one barrier per line), as order matters there;
//   4. each thread resolves its own framebuffer dots.
// Dots run in parallel rather than one line per thread because a line's dots each wait on a VRAM read.
#define VDP1_LINES_REG t6
#define VDP1_LINEBASE_REG t7
#include "vdp1_common.hlsli"

ByteAddressBuffer tile_ranges : register(t2, space0);   // per tile: first entry, count
ByteAddressBuffer tile_cmds : register(t3, space0);     // command indices, in list order per tile
ByteAddressBuffer ec_end : register(t4, space0);        // end-code table (vdp1_ec.hlsl)
// (t5: the HD textures, vdp1_fquad.hlsli. The tiles with commands, one workgroup each, follow the per-tile ranges in tile_ranges:
// one buffer fewer, as SDL's D3D12 allows 8 read-only storage buffers a shader)
RWByteAddressBuffer fb : register(u0, space1);          // the framebuffer, one 16-bit value per word
RWByteAddressBuffer fb24 : register(u1, space1);        // the 24-bit colour plane (SG4c, gpu_shared.h PL_*), same layout

#define TN 256                 // threads
#define TP (TILE * TILE)       // framebuffer dots of a tile (each thread owns TP / TN of them)
#define DOTS (TILE + 2)        // a line's dots that can touch a tile (one step either side for gap dots)
groupshared uint tpix[TP];
groupshared uint tkey[TP];
groupshared uint tcnt[TP];
groupshared uint tdbg[TP];
groupshared uint tdir[TP];     // the tile's plane values (PL_ON only)
groupshared uint thd[TP];      // the HD plane colour of the winning line's dot (SG4d; commands with an HD image, PL_ON only)
groupshared uint tflag[2];
groupshared uint srng[4];      // per command (double-buffered): first chunk of lines reaching the tile, last + 1
groupshared uint scmd[2 * CMD_WORDS];
// line slots (step 2)
groupshared int sl_x0[TN];
groupshared int sl_y0[TN];
groupshared int sl_x1[TN];
groupshared int sl_y1[TN];
groupshared int sl_jlo[TN];
groupshared int sl_jhi[TN];
groupshared int sl_v[TN];
groupshared uint sl_g0[TN];
groupshared uint sl_g1[TN];
groupshared float sl_tc[TN];
groupshared uint sl_ext[TN];
groupshared uint sl_c1[TN];
#include "vdp1_fquad.hlsli"

bool in_tile(int2 p, int tx0, int ty0) { return p.x >= tx0 && p.y >= ty0 && p.x < tx0 + TILE && p.y < ty0 + TILE; }

void emit(Cmd c, uint mode, int2 p, uint src, int i, int tx0, int ty0, uint fl)
{
    if (!plot_ok(c, p.x, p.y)) return;
    uint idx = (uint)((p.y - ty0) * TILE + (p.x - tx0));
    if (mode == M_MSB) { InterlockedOr(tcnt[idx], 1u); return; }
    if (mode == M_SHADOW) { InterlockedAdd(tcnt[idx], 1u); return; }
    uint key = (((uint)min(i, 65534) + 1) << 16) | src;
    InterlockedMax(tkey[idx], key);
    if (mode == M_HALF) {
        uint o;
        InterlockedAdd(tcnt[idx], 1u, o);
        if (o != 0) tflag[fl] = 1;
    }
}

// the source value a dot leaves (M_REPLACE: final; M_HALF: before blending)
uint dot_src(Cmd c, uint mode, uint col, uint g)
{
    uint s = shade_src(c.pmod, col, g);
    return mode == M_REPLACE ? apply_dot(c.pmod, 0, s) : s;
}

bool line_reaches(Line L, int tx0, int ty0)
{
    int m = (L.ext & 0xFF) != 0 ? 8 : 0;      // a line extended at its ends (F_SIDEFAT) reaches up to S - 1 dots further
    return !(L.skip || max(L.x0, L.x1) < tx0 - 1 - m || min(L.x0, L.x1) > tx0 + TILE + m ||
             max(L.y0, L.y1) < ty0 - 1 - m || min(L.y0, L.y1) > ty0 + TILE + m);
}

// the dots of line i that can touch the tile: [jlo, jhi] (empty when jlo > jhi)
void line_span(Cmd c, int i, Line L, Walk w, int tx0, int ty0, out int jlo, out int jhi)
{
    jlo = 1; jhi = 0;
    if (!line_reaches(L, tx0, ty0)) return;
    walk_range(w, tx0, tx0 + TILE - 1, ty0, ty0 + TILE - 1, jlo, jhi);
    if (c.ecoff != EC_NONE) jhi = min(jhi, (int)LDW(ec_end, c.ecoff + (uint)i) - 1);
}

// can any of lines i0..i1 reach the tile? Edge points move monotonically with the line index, so the lines' bounding
// box is the box of the four end points of the first and last line
bool chunk_reaches(Cmd c, int i0, int i1, int tx0, int ty0)
{
    if (c.kind == K_LINES) return true;
    int x0, x1, y0, y1;
    if (c.kind == K_NORMAL) {
        x0 = c.xa; x1 = c.xa + c.texw - 1; y0 = c.ya + i0; y1 = c.ya + i1;
    } else {
        // the first and the last line's ends are the edge points (the lines' records)
        Line a = load_line(c, i0), b = load_line(c, i1);
        x0 = min(min(a.x0, b.x0), min(a.x1, b.x1)); x1 = max(max(a.x0, b.x0), max(a.x1, b.x1));
        y0 = min(min(a.y0, b.y0), min(a.y1, b.y1)); y1 = max(max(a.y0, b.y0), max(a.y1, b.y1));
    }
    if ((c.flags & (F_EDGEFAT | F_SIDEFAT)) != 0) { x0 -= (int)p_scale; x1 += (int)p_scale; y0 -= (int)p_scale; y1 += (int)p_scale; }   // the shifted edge lines come last
    return !(x1 < tx0 - 1 || x0 > tx0 + TILE || y1 < ty0 - 1 || y0 > ty0 + TILE);
}

// dot_colour, but a glyph whose image has its own shape (F_OWNSHAPE: the Japanese English letters, 12 Dec 2026) is drawn where its image is
// not clear: before, only the original letter's dots were, so the upright letters lost what lies outside the slanted ones. Its word
// is the text's (look-up table value 1) at every dot: the word of the slanted letter's own dot set the dot's strength (its faint dots
// are mixed 7/32 with the window), which cut notches into the upright letters. How strong a dot is comes from the image alone
bool dot_drawn(Cmd c, Line L, Walk w, int j, out uint col, out uint g)
{
    bool ok = dot_colour(c, L, w, j, col, g);
    if ((c.flags & F_OWNSHAPE) == 0) return ok;
    uint h = exact_hd(c, L, w, j, col, g);
    if (h == 0) return ok;
    if (((h >> 24) & 127u) == 127u) return false;
    col = rd16(c.vbase, c.colr * 8 + 2);
    return true;
}

// dot j of line i (slot s) through the atomics
void dot_item(Cmd c, uint mode, int i, uint s, int j, int tx0, int ty0, uint fl)
{
    Line L;
    L.x0 = sl_x0[s]; L.y0 = sl_y0[s]; L.x1 = sl_x1[s]; L.y1 = sl_y1[s];
    L.v = sl_v[s]; L.tc = sl_tc[s]; L.g0 = sl_g0[s]; L.g1 = sl_g1[s]; L.skip = false; L.ext = sl_ext[s]; L.c1 = sl_c1[s];
    Walk w = make_walk(L, c.kind != K_LINES);
    bool diag;
    int2 p = walk_dot(w, j, diag);
    int2 q = gap_before(p.x, p.y, w.sx, w.sy);     // the gap dot before dot j takes dot j's values
    bool in_p = in_tile(p, tx0, ty0), in_q = (c.flags & F_AA) != 0 && diag && in_tile(q, tx0, ty0);
    if (!in_p && !in_q) return;
    uint col, g;
    if (!dot_drawn(c, L, w, j, col, g)) return;
    uint sv = dot_src(c, mode, col, g);
    if (p_debug == 3) sv = g;
    else if (p_debug == 4) sv = ((uint)dot_column(c, w, j) << 8) | (uint)L.v;
    if (in_p) emit(c, mode, p, sv, i, tx0, ty0, fl);
    if (in_q) emit(c, mode, q, sv, i, tx0, ty0, fl);
}

// SG4d, the HD pass: dot j of line i again, after all the command's lines went through the atomics: when this line's dot is the one
// that won its framebuffer dot (replace, half transparency without a second hit), its HD plane colour is kept for the resolve
void hd_item(Cmd c, int i, uint s, int j, int tx0, int ty0)
{
    Line L;
    L.x0 = sl_x0[s]; L.y0 = sl_y0[s]; L.x1 = sl_x1[s]; L.y1 = sl_y1[s];
    L.v = sl_v[s]; L.tc = sl_tc[s]; L.g0 = sl_g0[s]; L.g1 = sl_g1[s]; L.skip = false; L.ext = sl_ext[s]; L.c1 = sl_c1[s];
    Walk w = make_walk(L, c.kind != K_LINES);
    bool diag;
    int2 p = walk_dot(w, j, diag);
    int2 q = gap_before(p.x, p.y, w.sx, w.sy);
    bool in_p = in_tile(p, tx0, ty0) && plot_ok(c, p.x, p.y), in_q = (c.flags & F_AA) != 0 && diag && in_tile(q, tx0, ty0) && plot_ok(c, q.x, q.y);
    uint lk = ((uint)min(i, 65534) + 1);
    uint ip = in_p ? (uint)((p.y - ty0) * TILE + (p.x - tx0)) : 0, iq = in_q ? (uint)((q.y - ty0) * TILE + (q.x - tx0)) : 0;
    bool wp = in_p && (tkey[ip] >> 16) == lk, wq = in_q && (tkey[iq] >> 16) == lk;
    if (!wp && !wq) return;
    uint col, g;
    if (!dot_drawn(c, L, w, j, col, g)) return;
    uint h24 = exact_hd(c, L, w, j, col, g);
    if (wp) thd[ip] = h24;
    if (wq) thd[iq] = h24;
}

// line i applied directly to the tile, one dot per thread (the order-dependent path)
void seq_line(Cmd c, int i, int tx0, int ty0, uint gi)
{
    Line L = load_line(c, i);
    Walk w = make_walk(L, c.kind != K_LINES);
    int jlo, jhi;
    line_span(c, i, L, w, tx0, ty0, jlo, jhi);
    bool aa = (c.flags & F_AA) != 0;
    for (int j = jlo + (int)gi; j <= jhi; j += TN) {
        bool diag;
        int2 p = walk_dot(w, j, diag);
        int2 q = gap_before(p.x, p.y, w.sx, w.sy);
        bool in_p = in_tile(p, tx0, ty0) && plot_ok(c, p.x, p.y);
        bool in_q = aa && diag && in_tile(q, tx0, ty0) && plot_ok(c, q.x, q.y);
        if (in_p || in_q) {
            uint col, g;
            if (dot_drawn(c, L, w, j, col, g)) {
                uint s = shade_src(c.pmod, col, g);
                uint h24 = exact_hd(c, L, w, j, col, g);
                if (in_p) {
                    uint idx = (uint)((p.y - ty0) * TILE + (p.x - tx0));
                    if ((p_plane & PL_ON) != 0) tdir[idx] = plane_dot(c.pmod, tpix[idx], tdir[idx], s, h24);
                    tpix[idx] = apply_dot(c.pmod, tpix[idx], s);
                }
                if (in_q) {
                    uint idx = (uint)((q.y - ty0) * TILE + (q.x - tx0));
                    if ((p_plane & PL_ON) != 0) tdir[idx] = plane_dot(c.pmod, tpix[idx], tdir[idx], s, h24);
                    tpix[idx] = apply_dot(c.pmod, tpix[idx], s);
                }
            }
        }
    }
}

void resolve(uint gi, uint mode, uint pmod, uint rec)
{
    uint key = tkey[gi], cnt = tcnt[gi], d = tpix[gi];
    if (p_debug != 0 && (key != 0 || cnt != 0)) tdbg[gi] = (p_debug == 1 || p_debug >= 5) ? rec + 1 : key >> 16;
    if ((p_plane & PL_ON) != 0) {
        // the plane follows the word (plane_dot): lines of the exact path carry no plane colour of their own, except an HD image's
        uint a = tdir[gi], h24 = thd[gi];
        thd[gi] = 0;
        if (mode == M_SHADOW) { for (uint t = 0; t < min(cnt, 8u); t++) a = plane_dot(pmod & ~0x8006u, d, a, 0, 0); }
        else if (mode != M_MSB && key != 0) a = plane_dot(pmod, d, a, key & 0xFFFF, h24);
        tdir[gi] = a;
    }
    if (mode == M_MSB) { if (cnt != 0) d |= 0x8000; }
    else if (mode == M_SHADOW) {
        for (uint t = 0; t < min(cnt, 6u); t++) d = apply_dot(pmod & ~0x8006u, d, 0);   // shadow: after 5 halvings nothing changes
    }
    else if (key != 0) d = mode == M_HALF ? apply_dot(pmod, d, key & 0xFFFF) : (key & 0xFFFF);
    tpix[gi] = d;
    tkey[gi] = 0;
    tcnt[gi] = 0;
}

Cmd shared_cmd(uint b)
{
    uint w[CMD_WORDS];
    [unroll] for (uint k = 0; k < CMD_WORDS; k++) w[k] = scmd[b * CMD_WORDS + k];
    return make_cmd(w);
}

[numthreads(TN, 1, 1)]
void main(uint3 gid : SV_GroupID, uint gi : SV_GroupIndex)
{
    uint tile = LDW(tile_ranges, p_tiles_x * ((p_area_h + TILE - 1) / TILE) * 2 + gid.x);
    int tx0 = (int)(tile % p_tiles_x) * TILE, ty0 = (int)(tile / p_tiles_x) * TILE;
    for (uint d0 = gi; d0 < TP; d0 += TN) {
        int px = tx0 + (int)(d0 % TILE), py = ty0 + (int)(d0 / TILE);
        bool er = (uint)px >= p_er_x0 && (uint)px < p_er_x1 && (uint)py >= p_er_y0 && (uint)py < p_er_y1;
        tpix[d0] = er ? p_ewdr : 0;
        tdir[d0] = 0;
        thd[d0] = 0;
        tkey[d0] = 0;
        tcnt[d0] = 0;
        tdbg[d0] = 0;
    }
    uint start = LDW(tile_ranges, tile * 2), count = LDW(tile_ranges, tile * 2 + 1);
    if (gi < 2) tflag[gi] = 0;
    if (gi < 4) srng[gi] = (gi & 1) != 0 ? 0u : 0xFFFFFFFFu;
    if (count > 0 && gi < CMD_WORDS) scmd[gi] = LDW(cmds, LDW(tile_cmds, start) * CMD_WORDS + gi);
    GroupMemoryBarrierWithGroupSync();
    for (uint ci = 0; ci < count; ci++) {
        uint b = ci & 1;
        Cmd c = shared_cmd(b);
        uint mode = cmd_mode(c.pmod);
        bool fq = c.kind == K_FQUAD;       // a float polygon (SG4b): drawn per dot by coverage, no lines
        bool seq = false;
        int lo = 0, hi = -1;
        if (fq) fquad_cmd(c, tx0, ty0, gi);
        else {
        // 1. the lines that reach the tile
        int CH = max(1, (c.nlines + TN - 1) / TN);
        int c0 = (int)gi * CH;
        if (c0 < c.nlines && chunk_reaches(c, c0, min(c0 + CH - 1, c.nlines - 1), tx0, ty0)) {
            InterlockedMin(srng[b * 2], gi);
            InterlockedMax(srng[b * 2 + 1], gi + 1);
        }
        GroupMemoryBarrierWithGroupSync();
        lo = (int)min(srng[b * 2], (uint)TN) * CH; hi = min((int)srng[b * 2 + 1] * CH, c.nlines) - 1;
        // SG4d: a command with an HD image runs its lines a second time (pass 1) to put the winning dots' HD colours in thd
        bool hdc = (p_plane & PL_ON) != 0 && c.thick != 0 && (c.flags & F_TEXTURED) != 0 && (mode == M_REPLACE || mode == M_HALF);
        for (uint pass = 0; pass < (hdc ? 2u : 1u); pass++)
        for (int base = lo; base <= hi; base += TN) {
            // 2. line slots
            int i = base + (int)gi;
            int jlo = 1, jhi = 0;
            if (i <= hi) {
                Line L = load_line(c, i);
                Walk w = make_walk(L, c.kind != K_LINES);
                line_span(c, i, L, w, tx0, ty0, jlo, jhi);
                sl_x0[gi] = L.x0; sl_y0[gi] = L.y0; sl_x1[gi] = L.x1; sl_y1[gi] = L.y1;
                sl_v[gi] = L.v; sl_tc[gi] = L.tc; sl_g0[gi] = L.g0; sl_g1[gi] = L.g1; sl_ext[gi] = L.ext; sl_c1[gi] = L.c1;
            }
            sl_jlo[gi] = jlo;
            sl_jhi[gi] = jhi;
            GroupMemoryBarrierWithGroupSync();
            // 3. dots
            int nl = min(TN, hi - base + 1);
            for (int k = (int)gi; k < nl * DOTS; k += TN) {
                uint s = (uint)(k / DOTS);
                int j = sl_jlo[s] + k % DOTS;
                if (j <= sl_jhi[s]) { if (pass == 0) dot_item(c, mode, base + (int)s, s, j, tx0, ty0, b); else hd_item(c, base + (int)s, s, j, tx0, ty0); }
            }
            GroupMemoryBarrierWithGroupSync();
        }
        seq = mode == M_HALF && tflag[b] != 0;
        }
        // 4. resolve
        if (ci + 1 < count && gi < CMD_WORDS) scmd[(b ^ 1) * CMD_WORDS + gi] = LDW(cmds, LDW(tile_cmds, start + ci + 1) * CMD_WORDS + gi);
        if (gi == 0) tflag[b ^ 1] = 0;
        if (gi == 1) { srng[(b ^ 1) * 2] = 0xFFFFFFFFu; srng[(b ^ 1) * 2 + 1] = 0; }
        if (!fq)
            for (uint d1 = gi; d1 < TP; d1 += TN) {
                if (!seq) resolve(d1, mode, c.pmod, scmd[b * CMD_WORDS + C_INDEX]);
                else { tkey[d1] = 0; tcnt[d1] = 0; thd[d1] = 0; }
            }
        GroupMemoryBarrierWithGroupSync();
        if (seq) {
            for (int i2 = lo; i2 <= hi; i2++) {
                seq_line(c, i2, tx0, ty0, gi);
                GroupMemoryBarrierWithGroupSync();
            }
        }
    }
    for (uint d2 = gi; d2 < TP; d2 += TN) {
        uint px = (uint)tx0 + d2 % TILE, py = (uint)ty0 + d2 / TILE;
        if (px < p_area_w && py < p_area_h) {
            STW(fb, py * p_area_w + px, tpix[d2] | (p_debug != 0 ? tdbg[d2] << 16 : 0u));
            if ((p_plane & PL_ON) != 0) STW(fb24, py * p_area_w + px, tdir[d2]);
        }
    }
}
