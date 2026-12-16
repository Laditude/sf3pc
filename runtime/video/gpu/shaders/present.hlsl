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
[[vk::combinedImageSampler]] [[vk::binding(2, 2)]] Texture2D<float4> tex_ui : register(t2, space2);    // the PC's own menu
[[vk::combinedImageSampler]] [[vk::binding(2, 2)]] SamplerState smp_ui : register(s2, space2);

[[vk::binding(0, 3)]] cbuffer PresentParams : register(b0, space3)
{
    float src_w, src_h;     // the composed frame (internal resolution)
    float base_w, base_h;   // the 1x frame
    float dst_w, dst_h;     // the viewport in output pixels
    float crt;              // CRT strength 0..1
    float blend;            // 1: average with tex_b (mesh as transparency)
    uint filter;            // 0 sharp pixels, 1 sharp bilinear, 2 smooth
    uint film;              // 1: the bicubic film scaler over the rectangle below (1x dots), 2: the edge-directed one, else the filter above everywhere
    uint ui;                // ui 1: tex_ui (premultiplied) over the picture
    float ui_side;          // (W0 A) the widescreen's side as a part of the frame's width: tex_ui covers the 4:3 picture between
                            // the sides (its edge columns, the menu's dimmed backdrop, stretch over them)
    float film_x0, film_y0, film_x1, film_y1;   // the film's picture, in dots of the 1x frame (x1, y1 exclusive)
};

float4 fetch(float2 uv)
{
    float4 c = tex_a.SampleLevel(smp_a, uv, 0);
    if (blend > 0.5) c = 0.5 * (c + tex_b.SampleLevel(smp_b, uv, 0));
    return c;
}

float3 crt_look(VSOut i, float3 c)
{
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
    return c;
}

// The film scaler (film_scaler = on while a film plays, over the film's picture only): the picture is a low-resolution
// bitmap (320 x 224 dots, Cinepak), so it is taken from the 1x frame's own dots (each 1x dot's centre, whatever the
// internal resolution) and rebuilt with a cubic convolution (Keys, a = -0.75; 4 x 4 dots, the kernel's negative lobes keep
// edges crisp), then the result is held within the range of the four dots around the sample (the ringing a bicubic puts
// beside a hard edge is cut; flat areas and soft gradients are not touched by it). The taps stay inside the rectangle,
// so the picture's edge does not blend with what lies outside it.
// Keys' cubic convolution kernel, a = -0.75 (Catmull-Rom is -0.5): a little more edge contrast than Catmull-Rom; the
// weights of the four taps sum to 1 for any a
float2 film_kernel(float2 d)
{
    const float a = -0.75;
    float2 near = (a + 2.0) * d * d * d - (a + 3.0) * d * d + 1.0;                  // |d| <= 1
    float2 far = a * d * d * d - 5.0 * a * d * d + 8.0 * a * d - 4.0 * a;           // 1 < |d| < 2
    return lerp(far, near, step(d, 1.0));
}

float3 film_sample(float2 p1)
{
    float2 q = p1 - 0.5;
    float2 i0 = floor(q);
    float2 f = q - i0;
    float2 w0 = film_kernel(1.0 + f), w1 = film_kernel(f), w2 = film_kernel(1.0 - f), w3 = film_kernel(2.0 - f);
    float wx[4] = {w0.x, w1.x, w2.x, w3.x};
    float wy[4] = {w0.y, w1.y, w2.y, w3.y};
    float2 lo = float2(film_x0, film_y0), hi = float2(film_x1, film_y1) - 1.0;
    float2 inv = 1.0 / float2(base_w, base_h);
    float3 acc = 0, mn = 1e3, mx = -1e3;
    [unroll] for (int y = 0; y < 4; y++) {
        float ty = clamp(i0.y + (float)(y - 1), lo.y, hi.y);
        float3 row = 0;
        [unroll] for (int x = 0; x < 4; x++) {
            float tx = clamp(i0.x + (float)(x - 1), lo.x, hi.x);
            float3 c = fetch((float2(tx, ty) + 0.5) * inv).rgb;
            row += c * wx[x];
            if (x >= 1 && x <= 2 && y >= 1 && y <= 2) { mn = min(mn, c); mx = max(mx, c); }
        }
        acc += row * wy[y];
    }
    return lerp(acc, clamp(acc, mn, mx), 0.8);
}

// (11 Dec 2026, the owner: upscaled intro films; film == 2) The edge-directed upscale, after AMD FSR 1's EASU idea: the 4 x 4
// dots around the sample, each weighted by a Lanczos-2-like kernel (the polynomial EASU uses: no sin, no division) whose shape
// follows the local edge: the luma gradient of the middle 2 x 2 (central differences, blended as the bilinear weights would)
// gives the edge's direction and strength; on an edge the kernel is narrowed across it (crisp) and stretched along it (no
// stair-steps), in flat areas it stays round and soft (Cinepak's blocks are not sharpened). The result is held within the
// middle 2 x 2's range (no ringing), as the bicubic's is. Taps stay inside the film's rectangle.
float film_luma(float3 c) { return dot(c, float3(0.299, 0.587, 0.114)); }

float3 film_sample_edge(float2 p1)
{
    float2 q = p1 - 0.5;
    float2 i0 = floor(q);
    float2 f = q - i0;
    float2 lo = float2(film_x0, film_y0), hi = float2(film_x1, film_y1) - 1.0;
    float2 inv = 1.0 / float2(base_w, base_h);
    float3 c[4][4];
    float l[4][4];
    [unroll] for (int y = 0; y < 4; y++) {
        float ty = clamp(i0.y + (float)(y - 1), lo.y, hi.y);
        [unroll] for (int x = 0; x < 4; x++) {
            float tx = clamp(i0.x + (float)(x - 1), lo.x, hi.x);
            c[y][x] = fetch((float2(tx, ty) + 0.5) * inv).rgb;
            l[y][x] = film_luma(c[y][x]);
        }
    }
    // the gradient at the middle four dots (central differences), blended with the bilinear weights
    float2 g = 0;
    float wb[4] = {(1.0 - f.x) * (1.0 - f.y), f.x * (1.0 - f.y), (1.0 - f.x) * f.y, f.x * f.y};
    [unroll] for (int k = 0; k < 4; k++) {
        int x = 1 + (k & 1), y = 1 + (k >> 1);
        g += wb[k] * float2(l[y][x + 1] - l[y][x - 1], l[y + 1][x] - l[y - 1][x]);
    }
    float mag = length(g);
    float2 dir = mag > 1e-5 ? g / mag : float2(1, 0);
    float len = smoothstep(0.02, 0.16, mag);                     // 0 flat .. 1 a clear edge (luma per two dots)
    // EASU's shaping: the stretch of a diagonal (1 .. sqrt 2), the kernel narrowed across the edge and stretched along it,
    // and the lobe: 0.5 (soft, no negative part) on flat areas, 0.21 (Lanczos-2's sharpness) on edges
    float stretch = dot(dir, dir) / max(abs(dir.x), abs(dir.y));
    float2 len2 = float2(1.0 + (stretch - 1.0) * len, 1.0 - 0.5 * len);
    float lob = 0.5 + ((1.0 / 4.0 - 0.04) - 0.5) * len;
    float clp = 1.0 / lob;
    float3 acc = 0, mn = 1e3, mx = -1e3;
    float wsum = 0;
    [unroll] for (int y2 = 0; y2 < 4; y2++) {
        [unroll] for (int x2 = 0; x2 < 4; x2++) {
            float2 off = float2((float)(x2 - 1), (float)(y2 - 1)) - f;           // the tap from the sample, in dots
            float2 v = float2(off.x * dir.x + off.y * dir.y, -off.x * dir.y + off.y * dir.x) * len2;
            float d2 = min(dot(v, v), clp);
            float wa = 0.4 * d2 - 1.0, wl = lob * d2 - 1.0;
            float w = (25.0 / 16.0 * wa * wa - (25.0 / 16.0 - 1.0)) * (wl * wl);
            acc += c[y2][x2] * w;
            wsum += w;
            if (x2 >= 1 && x2 <= 2 && y2 >= 1 && y2 <= 2) { mn = min(mn, c[y2][x2]); mx = max(mx, c[y2][x2]); }
        }
    }
    acc /= max(wsum, 1e-4);
    return clamp(acc, mn, mx);
}

float4 ui_at(float2 uv)
{
    float2 u = float2((uv.x - ui_side) / max(1e-4, 1.0 - 2.0 * ui_side), uv.y);
    return tex_ui.SampleLevel(smp_ui, u, 0);
}

float4 ps_main(VSOut i) : SV_Target0
{
    if (film != 0) {
        float2 p1 = i.uv * float2(base_w, base_h);
        if (p1.x >= film_x0 && p1.x < film_x1 && p1.y >= film_y0 && p1.y < film_y1) {
            float3 c = saturate(film == 2 ? film_sample_edge(p1) : film_sample(p1));
            if (crt > 0) c = crt_look(i, c);
            if (ui != 0) { float4 u = ui_at(i.uv); c = c * (1.0 - u.a) + u.rgb; }
            return float4(c, 1);
        }
    }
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
    if (crt > 0) c = crt_look(i, c);
    if (ui != 0) { float4 u = ui_at(i.uv); c = c * (1.0 - u.a) + u.rgb; }
    return float4(c, 1);
}
