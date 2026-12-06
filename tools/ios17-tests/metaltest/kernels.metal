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
