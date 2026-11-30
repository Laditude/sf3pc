// VDP1: the tiles no command reaches hold the erase value (EWDR over the erase window, 0 elsewhere), written here by
// one thread per dot; the rasteriser (vdp1_raster.hlsl) runs only the tiles with commands. (Empty tiles as rasteriser
// workgroups cost 1.3 ms at 8x.)
#include "vdp1_common.hlsli"

StructuredBuffer<uint> tile_ranges : register(t2, space0);   // per tile: first entry, count
RWStructuredBuffer<uint> fb : register(u0, space1);
RWStructuredBuffer<uint> fb24 : register(u1, space1);        // the 24-bit colour plane (SG4c): empty here

[numthreads(64, 1, 1)]
void main(uint3 id : SV_DispatchThreadID)
{
    uint i = id.x;
    if (i >= p_area_w * p_area_h) return;
    uint px = i % p_area_w, py = i / p_area_w;
    if (tile_ranges[((py / TILE) * p_tiles_x + px / TILE) * 2 + 1] != 0) return;
    bool er = px >= p_er_x0 && px < p_er_x1 && py >= p_er_y0 && py < p_er_y1;
    fb[i] = er ? p_ewdr : 0u;
    if ((p_plane & PL_ON) != 0) fb24[i] = 0u;
}
