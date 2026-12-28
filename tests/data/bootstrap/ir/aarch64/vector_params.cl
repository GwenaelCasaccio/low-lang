// Vector parameters on aarch64 (AAPCS64: v0... counted with the floats), copied to their register
// at entry (mov v31.16b, v0.16b); cmhs on bytes (std.map _map_unused).

fn same(v: u8x16, w: u8x16) -> u64 {
    var m: u64
    var r: u8x16
    cmeq r, v, w
    shrn r, r, 4
    fmov m, r
    return m
}

fn unused(v: u8x16) -> u64 {
    var m: u64
    var c: u8 = 128
    var w: u8x16 = splat(c)
    var r: u8x16
    cmhs r, v, w
    shrn r, r, 4
    fmov m, r
    return m
}

fn scale(a: f32x4, k: f32, b: ptr<f32>) {
    var x: f32x4 = a * a
    b[0] = x
}
