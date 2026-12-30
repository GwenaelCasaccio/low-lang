// A constant in every lane of an integer vector: one .LCk per (element, lanes, value), shared
// with the float constants of the module, folded into vpand / vpaddd / vpaddq.
fn f(a: ptr<i32>, b: ptr<i64>) {
    unsafe {
        var v: i32x8 = a[0]
        var w: i32x8 = v & 2147483647
        var x: i32x8 = w + 7
        var y: i32x8 = x & 2147483647
        a[0] = y
        var q: i64x4 = b[0]
        var r: i64x4 = q + 7
        b[0] = r
    }
}

fn g(a: ptr<f32>) {
    unsafe {
        var v: f32x8 = a[0]
        var u: f32x8 = v * 7.0
        a[0] = u
    }
}
