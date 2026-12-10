// metaltest kernels. Compiled twice: at runtime (newLibraryWithSource, embedded as a string) and, when the Xcode
// Metal toolchain is installed, offline into kernels.metallib (embedded bytes, newLibraryWithData). Same names.
#include <metal_stdlib>
using namespace metal;

// out[i] = in[i] * 3 + 7
kernel void mt_affine(device const uint *in  [[buffer(0)]],
                      device uint       *out [[buffer(1)]],
                      constant uint     &n   [[buffer(2)]],
                      uint i [[thread_position_in_grid]])
{
    if (i < n) out[i] = in[i] * 3u + 7u;
}

// RGBA8Unorm texel (x, y) = (x/255, y/255, 0.5, 1) -> bytes (x, y, 127|128, 255)
kernel void mt_fill_tex(texture2d<float, access::write> t [[texture(0)]],
                        uint2 p [[thread_position_in_grid]])
{
    if (p.x < t.get_width() && p.y < t.get_height())
        t.write(float4(float(p.x) / 255.0, float(p.y) / 255.0, 0.5, 1.0), p);
}

// ---- render matrix (metaltest -R)
// Full-screen triangle from vertex_id: (-1,-1) (3,-1) (-1,3); z = 0.5 so a depth test "less" against clear 1.0 passes.
struct mt_vout { float4 pos [[position]]; };
vertex mt_vout mt_fs_vert(uint vid [[vertex_id]])
{
    float2 p = float2(float((vid << 1) & 2u), float(vid & 2u));
    mt_vout o;
    o.pos = float4(p * 2.0 - 1.0, 0.5, 1.0);
    return o;
}

// constant colour from setFragmentBytes
fragment float4 mt_solid(constant float4 &c [[buffer(0)]])
{
    return c;
}

// texel (x, y) of t for pixel (x, y): normalized coords at the pixel centre, nearest filter (MTLSamplerState)
fragment float4 mt_sample(mt_vout in [[stage_in]],
                          texture2d<float> t [[texture(0)]],
                          sampler s [[sampler(0)]])
{
    return t.sample(s, in.pos.xy / float2(t.get_width(), t.get_height()));
}
