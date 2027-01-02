// ir.cl --validate (#931, P7b) : des passes sur des vecteurs, prouvées comme Python les prouve.

fn scale(v: f32x8, k: f32) -> f32x8 {
    return v * splat(k)
}

@opt(inline(scale))
fn once(a: ptr<f32>, i: u64, k: f32) -> f32 {
    var x: f32x8 = a[i]
    var y: f32x8 = scale(x, k)
    a[i] = y
    return hsum(y)
}

fn add1(v: f64x4) -> f64x4 {
    return v + 1.0
}

@opt(inline(add1))
fn tail(a: ptr<f64>, b: ptr<f64>, i: u64) -> f64 {
    var x: f64x4 = a[i]
    var y: f64x4 = add1(x)
    b[i + 1] = y
    return hsum(y)
}

fn main() -> i32 {
    return 0
}
