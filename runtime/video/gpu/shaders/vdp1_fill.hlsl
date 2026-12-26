// VDP1: the tiles no command reaches hold the erase value (EWDR over the erase window, 0 elsewhere), written here by
// one thread per dot; the rasteriser (vdp1_raster.hlsl) runs only the tiles with commands. (Empty tiles as rasteriser
// workgroups cost 1.3 ms at 8x.)
#include "vdp1_common.hlsli"

ByteAddressBuffer tile_ranges : register(t2, space0);   // per tile: first entry, count
RWByteAddressBuffer fb : register(u0, space1);
RWByteAddressBuffer fb24 : register(u1, space1);        // the 24-bit colour plane (SG4c): empty here

// (26 Dec 2026) a grid: ceil(area_w / 64) groups across, one row of groups per frame-buffer row. One row of ceil(dots / 64)
// groups was 71,680 groups at 8x, past the 65,535 a dimension D3D12 allows (more is undefined; one card ran them all)
[numthreads(64, 1, 1)]
void main(uint3 id : SV_DispatchThreadID)
{
    uint px = id.x, py = id.y;
    if (px >= p_area_w || py >= p_area_h) return;
    uint i = py * p_area_w + px;
    if (LDW(tile_ranges, ((py / TILE) * p_tiles_x + px / TILE) * 2 + 1) != 0) return;
    bool er = px >= p_er_x0 && px < p_er_x1 && py >= p_er_y0 && py < p_er_y1;
    STW(fb, i, er ? p_ewdr : 0u);
    if ((p_plane & PL_ON) != 0) STW(fb24, i, 0u);
}
