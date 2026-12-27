// A written AVX instruction on float variables in a plain function: their xmm registers.

fn root(a: f64, b: f64) -> f64 {
    var r: f64 = a * b
    vsqrtsd r, r, r
    return r + a
}

fn low(a: f32, b: f32) -> f32 {
    var r: f32 = a
    vminss r, r, b
    return r * 2.0
}
