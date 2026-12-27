// Calls with floats on aarch64: arguments in v0...v7, counted apart from x0...x7 (AAPCS64), each
// computed straight into its register; the result read from d0 / s0 (fmov); return tail too.

fn sq(x: f64) -> f64 {
    return x * x
}

fn mix(a: f32, n: u64, b: f32, p: ptr<f32>) -> f32 {
    p[n] = a
    return a + b
}

fn calls(p: ptr<f64>, q: ptr<f32>, n: u64, x: f64) -> f64 {
    var s: f64 = sq(x) + sq(p[0])
    var t: f32 = mix(q[0], n, 1.5, q)
    var k: u64 = 0
    while (k < n) {
        s = s + sq(p[k]) * x
        k += 1
    }
    q[1] = t
    return sq(s - x)
}

fn tail(x: f64) -> f64 {
    return tail sq(x + 1.0)
}
