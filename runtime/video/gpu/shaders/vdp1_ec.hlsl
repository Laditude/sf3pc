// VDP1 end codes: for each scan line of a command whose texture holds end codes (the CPU checks), the first dot not
// drawn. The second distinct end-code texel met along the line ends it; that needs the line walked in order, so it is
// done once per line here and the rasteriser's tiles only read the result.
#include "vdp1_common.hlsli"

StructuredBuffer<uint> ec_line_cmd : register(t2, space0);   // per table entry: its command
RWStructuredBuffer<uint> ec_end : register(u0, space1);

[numthreads(64, 1, 1)]
void main(uint3 id : SV_DispatchThreadID)
{
    uint e = id.x;
    if (e >= p_ec_lines) return;
    Cmd c = load_cmd(ec_line_cmd[e]);
    int i = (int)(e - c.ecoff);
    Line L = line_setup(c, i);
    Walk w = make_walk(L);
    int endj = w.n + 1, ecs = 0, last = -1;
    if (!L.skip) {
        for (int j = 0; j <= w.n; j++) {
            int cu = dot_column(c, w, j);
            uint col;
            bool end;
            texel(c, cu, L.v, col, end);
            if (end && cu != last) {
                ecs++;
                if (ecs >= 2) { endj = j; break; }
            }
            last = cu;
        }
    }
    ec_end[e] = (uint)endj;
}
