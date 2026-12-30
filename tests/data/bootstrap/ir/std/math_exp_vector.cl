// _exp32 of std.math on vectors: fma, bitcast between lanes, a vector result (ymm0, v0); the
// warning of the imported instance names its own file.
import std.math

fn e(a: ptr<f32>, d: ptr<f32>) for x86_64 {
    unsafe {
        var v: f32x8 = a[0]
        var w: f32x8 = _exp32(f32x8, i32x8, 0, v)
        d[0] = w
    }
}

fn e(a: ptr<f32>, d: ptr<f32>) for aarch64 {
    unsafe {
        var v: f32x4 = a[0]
        var w: f32x4 = _exp32(f32x4, i32x4, 0, v)
        d[0] = w
    }
}
