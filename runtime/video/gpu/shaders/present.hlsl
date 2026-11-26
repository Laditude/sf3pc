// Output pass: the composed frame (internal resolution) scaled into the viewport the CPU picked (integer, fit or
// stretch), with a filter (sharp pixels, sharp bilinear, smooth) and an optional CRT look with a strength. With mesh
// drawn as transparency the frame was composed twice (mesh dots on the even and on the odd 1x dots) and the two are
// averaged here.

struct VSOut {
    float4 pos : SV_Position;
    float2 uv : TEXCOORD0;
};

VSOut vs_main(uint vid : SV_VertexID)
{
    // one triangle over the viewport
    float2 p = float2((vid << 1) & 2, vid & 2);
    VSOut o;
    o.pos = float4(p * float2(2, -2) + float2(-1, 1), 0, 1);
    o.uv = p;
    return o;
}

[[vk::combinedImageSampler]] [[vk::binding(0, 2)]] Texture2D<float4> tex_a : register(t0, space2);
[[vk::combinedImageSampler]] [[vk::binding(0, 2)]] SamplerState smp_a : register(s0, space2);
[[vk::combinedImageSampler]] [[vk::binding(1, 2)]] Texture2D<float4> tex_b : register(t1, space2);
[[vk::combinedImageSampler]] [[vk::binding(1, 2)]] SamplerState smp_b : register(s1, space2);

[[vk::binding(0, 3)]] cbuffer PresentParams : register(b0, space3)
{
    float src_w, src_h;     // the composed frame (internal resolution)
    float base_w, base_h;   // the 1x frame
    float dst_w, dst_h;     // the viewport in output pixels
    float crt;              // CRT strength 0..1
    float blend;            // 1: average with tex_b (mesh as transparency)
    uint filter;            // 0 sharp pixels, 1 sharp bilinear, 2 smooth
    uint pad0, pad1, pad2;
};

float4 fetch(float2 uv)
{
    float4 c = tex_a.SampleLevel(smp_a, uv, 0);
    if (blend > 0.5) c = 0.5 * (c + tex_b.SampleLevel(smp_b, uv, 0));
    return c;
}

float4 ps_main(VSOut i) : SV_Target0
{
    float2 size = float2(src_w, src_h);
    float2 p = i.uv * size;
    float2 uv;
    if (filter == 0) {
        uv = (floor(p) + 0.5) / size;
    } else if (filter == 1) {
        // sharp bilinear: whole texels, blended only across the one output pixel at each texel boundary
        float2 r = float2(dst_w, dst_h) / size;     // output pixels per texel
        float2 b = round(p);
        float2 t = clamp((p - b) * r, -0.5, 0.5);
        uv = (b + t) / size;
    } else {
        uv = i.uv;
    }
    float3 c = fetch(uv).rgb;
    if (crt > 0) {
        float lines_px = dst_h / base_h;            // output pixels per 1x line
        float s = crt * saturate(lines_px - 1.5);   // no scanlines when a line is under two pixels
        float3 lin = pow(c, 2.2);
        float lum = dot(lin, float3(0.3, 0.6, 0.1));
        float ly = i.uv.y * base_h;
        float d = abs(frac(ly) - 0.5) * 2.0;        // 0 at a line's centre, 1 between lines
        float beam = exp2(-pow(d / lerp(0.62, 1.05, sqrt(lum)), 2.0) * 2.6);
        float3 scan = lin * beam * 1.45;
        // aperture grille: a soft RGB triad per output pixel column
        float col = fmod(floor(i.pos.x), 3.0);
        float3 mask = col < 1.0 ? float3(1.0, 0.78, 0.78) : col < 2.0 ? float3(0.78, 1.0, 0.78) : float3(0.78, 0.78, 1.0);
        scan *= lerp(float3(1, 1, 1), mask * 1.12, saturate(crt * saturate(dst_w / base_w - 2.0)));
        lin = lerp(lin, scan, s);
        c = pow(saturate(lin), 1.0 / 2.2);
    }
    return float4(c, 1);
}
