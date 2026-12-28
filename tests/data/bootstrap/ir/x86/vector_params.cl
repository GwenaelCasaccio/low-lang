// Vector parameters on x86-64 (System V: xmm0, ymm0... counted with the floats), integer vectors
// copied (vmovaps), split from a u64 (vmovq + vpbroadcastq) and stored through views.

fn same(v: u8x16, w: u8x16) -> u64 {
    var m: u64
    var r: u8x16
    vpcmpeqb r, v, w
    vpmovmskb m, r
    return m
}

fn square(a: f32x8, k: f32, b: ptr<f32>) {
    var x: f32x8 = a * a
    b[0] = x
}

fn copy(v: i32x8, out: ptr<i32>) {
    var w: i32x8 = v
    out[8] = w
}

fn fill(dst: ptr<u8>, p: u64, n: u64) {
    unsafe { var d: ptr<u64> = ptr<u64>(dst) }
    var v: i64x4 = splat(p)
    var i: u64 = 0
    while (i < n) {
        unsafe { d[i] = v }
        unsafe { d[i + 4] = v }
        i += 8
    }
}
