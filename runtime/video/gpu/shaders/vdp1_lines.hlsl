// VDP1: every scan line of every record set up once (edge points, texel row, Gouraud at the ends: line_setup in
// vdp1_common.hlsli), one thread per line; the end-code pass and the rasteriser's tiles read these records. Before, each
// tile a line crossed set it up again (at 8x a line crosses up to 160 tiles), and each tile's test for the lines
// reaching it computed four edge points per chunk of lines.
#include "vdp1_common.hlsli"

ByteAddressBuffer line_base_in : register(t2, space0);  // per record: its first line (one more entry: the total)
RWByteAddressBuffer lines_out : register(u0, space1);

[numthreads(64, 1, 1)]
void main(uint3 id : SV_DispatchThreadID)
{
    uint g = id.x, total = p_pad1, nrec = p_pad2;
    if (g >= total) return;
    uint lo = 0, hi = nrec - 1;                     // the record: line_base_in[r] <= g < line_base_in[r + 1]
    while (lo < hi) {
        uint mid = (lo + hi + 1) >> 1;
        if (LDW(line_base_in, mid) <= g) lo = mid; else hi = mid - 1;
    }
    Cmd c = load_cmd(lo);
    int i = (int)(g - LDW(line_base_in, lo));
    Line L = line_setup(c, i);
    uint b = g * LN_WORDS;
    STW(lines_out, b + LN_X0, (uint)L.x0); STW(lines_out, b + LN_Y0, (uint)L.y0);
    STW(lines_out, b + LN_X1, (uint)L.x1); STW(lines_out, b + LN_Y1, (uint)L.y1);
    STW(lines_out, b + LN_V, (uint)L.v | (L.skip ? 0x80000000u : 0u));
    STW(lines_out, b + LN_G, (L.g0 & 0xFFFF) | (L.g1 << 16));
    STW(lines_out, b + LN_TC, asuint(L.tc));
    STW(lines_out, b + LN_EXT, L.ext); STW(lines_out, b + LN_C1, L.c1);
}
