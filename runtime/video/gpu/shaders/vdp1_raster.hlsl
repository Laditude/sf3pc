// VDP1 rasteriser: one workgroup per TILE x TILE framebuffer tile. The CPU bins the commands by bounding box; each
// tile starts from the erase value and applies its commands in list order, so every dot sees the writes in the
// order the hardware makes them.
//
// Inside one command, the dots of one scan line never repeat a framebuffer dot (the walk moves one step along the
// major axis per dot and a gap-filling dot is never on another dot of its line), so only different lines of a command
// can meet on a dot, and then the later line wins. Per command, the tile's threads walk all the command's lines that
// reach the tile at once (thread t takes lines t, t + 256, ...) and combine the dots with shared-memory atomics:
//   replace, half luminance, Gouraud:  atomic max of (line + 1) << 16 | colour, so the last line's colour survives
//   MSB on:                            a hit flag (idempotent)
//   shadow:                            a hit count (each hit halves; order free)
//   half transparency:                 colour and hit count; if any dot of the tile is hit twice, the command is
//                                      redone line by line (one barrier per line), as order matters there
// then each thread resolves its own dot. Two barriers per command and tile.
#include "vdp1_common.hlsli"

StructuredBuffer<uint> tile_ranges : register(t2, space0);   // per tile: first entry, count
StructuredBuffer<uint> tile_cmds : register(t3, space0);     // command indices, in list order per tile
StructuredBuffer<uint> ec_end : register(t4, space0);        // end-code table (vdp1_ec.hlsl)
RWStructuredBuffer<uint> fb : register(u0, space1);          // the framebuffer, one 16-bit value per word

#define TN (TILE * TILE)
groupshared uint tpix[TN];
groupshared uint tkey[TN];
groupshared uint tcnt[TN];
groupshared uint tflag[2];
groupshared uint tdbg[TN];
groupshared uint scmd[2 * CMD_WORDS];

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
    return !(L.skip || max(L.x0, L.x1) < tx0 - 1 || min(L.x0, L.x1) > tx0 + TILE ||
             max(L.y0, L.y1) < ty0 - 1 || min(L.y0, L.y1) > ty0 + TILE);
}

void line_span(Cmd c, int i, Walk w, int tx0, int ty0, out int jlo, out int jhi)
{
    walk_range(w, tx0, tx0 + TILE - 1, ty0, ty0 + TILE - 1, jlo, jhi);
    if (c.ecoff != EC_NONE) jhi = min(jhi, (int)ec_end[c.ecoff + (uint)i] - 1);
}

// all of line i's dots in the tile, through the atomics
void walk_line(Cmd c, uint mode, int i, int tx0, int ty0, uint fl)
{
    Line L = line_setup(c, i);
    if (!line_reaches(L, tx0, ty0)) return;
    Walk w = make_walk(L);
    int jlo, jhi;
    line_span(c, i, w, tx0, ty0, jlo, jhi);
    if (jlo > jhi) return;
    int k, err;
    walk_at(w, jlo, k, err);
    bool aa = (c.flags & F_AA) != 0;
    for (int j = jlo; j <= jhi; j++) {
        int2 p = walk_pos(w, j, k);
        bool diag = j < w.n && err + 2 * w.amin >= 0;
        int2 q = gap_dot(p.x, p.y, w.sx, w.sy);
        bool in_p = in_tile(p, tx0, ty0), in_q = aa && diag && in_tile(q, tx0, ty0);
        if (in_p || in_q) {
            uint col, g;
            if (dot_colour(c, L, w, j, col, g)) {
                uint s = dot_src(c, mode, col, g);
                if (p_debug == 3) s = g;
                else if (p_debug == 4) s = ((uint)dot_column(c, w, j) << 8) | (uint)L.v;
                if (in_p) emit(c, mode, p, s, i, tx0, ty0, fl);
                if (in_q) emit(c, mode, q, s, i, tx0, ty0, fl);
            }
        }
        err += 2 * w.amin;
        if (err >= 0) { k++; err -= 2 * w.amaj; }
    }
}

// line i applied directly to the tile, one dot per thread (the order-dependent path)
void seq_line(Cmd c, int i, int tx0, int ty0, uint gi)
{
    Line L = line_setup(c, i);
    if (!line_reaches(L, tx0, ty0)) return;
    Walk w = make_walk(L);
    int jlo, jhi;
    line_span(c, i, w, tx0, ty0, jlo, jhi);
    bool aa = (c.flags & F_AA) != 0;
    for (int j = jlo + (int)gi; j <= jhi; j += TN) {
        int k, err;
        walk_at(w, j, k, err);
        int2 p = walk_pos(w, j, k);
        bool diag = j < w.n && err + 2 * w.amin >= 0;
        int2 q = gap_dot(p.x, p.y, w.sx, w.sy);
        bool in_p = in_tile(p, tx0, ty0) && plot_ok(c, p.x, p.y);
        bool in_q = aa && diag && in_tile(q, tx0, ty0) && plot_ok(c, q.x, q.y);
        if (in_p || in_q) {
            uint col, g;
            if (dot_colour(c, L, w, j, col, g)) {
                uint s = shade_src(c.pmod, col, g);
                if (in_p) { uint idx = (uint)((p.y - ty0) * TILE + (p.x - tx0)); tpix[idx] = apply_dot(c.pmod, tpix[idx], s); }
                if (in_q) { uint idx = (uint)((q.y - ty0) * TILE + (q.x - tx0)); tpix[idx] = apply_dot(c.pmod, tpix[idx], s); }
            }
        }
    }
}

void resolve(uint gi, uint mode, uint pmod, uint rec)
{
    uint key = tkey[gi], cnt = tcnt[gi], d = tpix[gi];
    if (p_debug != 0 && (key != 0 || cnt != 0)) tdbg[gi] = p_debug == 1 ? rec + 1 : key >> 16;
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
    uint tile = gid.y * p_tiles_x + gid.x;
    int tx0 = (int)gid.x * TILE, ty0 = (int)gid.y * TILE;
    int px = tx0 + (int)(gi % TILE), py = ty0 + (int)(gi / TILE);
    bool er = (uint)px >= p_er_x0 && (uint)px < p_er_x1 && (uint)py >= p_er_y0 && (uint)py < p_er_y1;
    tpix[gi] = er ? p_ewdr : 0;
    tkey[gi] = 0;
    tcnt[gi] = 0;
    tdbg[gi] = 0;
    uint start = tile_ranges[tile * 2], count = tile_ranges[tile * 2 + 1];
    if (gi < 2) tflag[gi] = 0;
    if (count > 0 && gi < CMD_WORDS) scmd[gi] = cmds[tile_cmds[start] * CMD_WORDS + gi];
    GroupMemoryBarrierWithGroupSync();
    for (uint ci = 0; ci < count; ci++) {
        uint b = ci & 1;
        Cmd c = shared_cmd(b);
        uint mode = cmd_mode(c.pmod);
        for (int i = (int)gi; i < c.nlines; i += TN) walk_line(c, mode, i, tx0, ty0, b);
        GroupMemoryBarrierWithGroupSync();
        bool seq = mode == M_HALF && tflag[b] != 0;
        if (ci + 1 < count && gi < CMD_WORDS) scmd[(b ^ 1) * CMD_WORDS + gi] = cmds[tile_cmds[start + ci + 1] * CMD_WORDS + gi];
        if (gi == 0) tflag[b ^ 1] = 0;
        if (!seq) resolve(gi, mode, c.pmod, scmd[b * CMD_WORDS + C_INDEX]);
        else { tkey[gi] = 0; tcnt[gi] = 0; }
        GroupMemoryBarrierWithGroupSync();
        if (seq) {
            for (int i2 = 0; i2 < c.nlines; i2++) {
                seq_line(c, i2, tx0, ty0, gi);
                GroupMemoryBarrierWithGroupSync();
            }
        }
    }
    if ((uint)px < p_area_w && (uint)py < p_area_h) fb[(uint)py * p_area_w + (uint)px] = tpix[gi] | (p_debug != 0 ? tdbg[gi] << 16 : 0u);
}
