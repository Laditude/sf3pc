// VDP1 end codes: for each scan line of a command whose texture holds end codes (the CPU checks), the first dot not
// drawn. The second distinct end-code texel met along the line ends it; that needs the line walked in order, so it is
// done once per line here and the rasteriser's tiles only read the result.
//
// A line with at least as many dots as texels visits every texel column between its first and last one, in order
// (each step moves the column by at most one), so it is scanned by columns and the ending dot found by bisection;
// a shrinking line is scanned dot by dot.
#define VDP1_LINES_REG t3
#define VDP1_LINEBASE_REG t4
#include "vdp1_common.hlsli"

StructuredBuffer<uint> ec_line_cmd : register(t2, space0);   // per table entry: its command
RWStructuredBuffer<uint> ec_end : register(u0, space1);

bool is_end(Cmd c, int cu, int v)
{
    uint col;
    bool end;
    texel_raw(c, cu, v, col, end);
    return end;
}

[numthreads(64, 1, 1)]
void main(uint3 id : SV_DispatchThreadID)
{
    uint e = id.x;
    if (e >= p_ec_lines) return;
    Cmd c = load_cmd(ec_line_cmd[e]);
    int i = (int)(e - c.ecoff);
    Line L = load_line(c, i);
    Walk w = make_walk(L, c.kind != K_LINES);
    int endj = w.n + 1;
    if (!L.skip) {
        if (w.n + 1 >= c.texw && (w.cf & LC_ON) == 0) {
            int u0 = dot_column(c, w, 0), u1 = dot_column(c, w, w.n);
            int du = u1 >= u0 ? 1 : -1, ecs = 0, u2 = -1;
            for (int u = u0; ; u += du) {
                if (is_end(c, u, L.v) && ++ecs >= 2) { u2 = u; break; }
                if (u == u1) break;
            }
            if (u2 >= 0) {
                // the first dot on column u2
                int lo = 0, hi = w.n;
                while (lo < hi) {
                    int mid = (lo + hi) >> 1;
                    int cu = dot_column(c, w, mid);
                    if (du > 0 ? cu >= u2 : cu <= u2) hi = mid; else lo = mid + 1;
                }
                endj = lo;
            }
        } else {
            int ecs = 0, last = -1;
            for (int j = 0; j <= w.n; j++) {
                int cu = dot_column(c, w, j);
                if (cu != last && is_end(c, cu, L.v) && ++ecs >= 2) { endj = j; break; }
                last = cu;
            }
        }
    }
    ec_end[e] = (uint)endj;
}
