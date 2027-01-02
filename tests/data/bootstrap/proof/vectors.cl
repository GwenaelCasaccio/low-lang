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

fn part(a: ptr<f64>, i: u64, m: i64x4) -> f64 {
    var x: f64x4 = masked(a[i], m)
    return hsum(x)
}

@opt(inline(part))
fn tail(a: ptr<f64>, i: u64, m: i64x4) -> f64 {
    var s: f64 = part(a, i, m)
    return s + 1.0
}

fn main() -> i32 {
    return 0
}
