// Several results with floats: an f64 and a count in xmm0 / rax (d0 / x0), two floats in xmm0 /
// xmm1, received crosswise, and a dead integer result whose copy folds away (folds.fold_copies).

fn parse(p: ptr<u8>, n: u64) -> (f64, u64) {
    var v: f64 = 0.0
    var k: u64 = 0
    while (k < n && p[k] >= 48) {
        v = v * 10.0 + f64(u64(p[k]) - 48)
        k += 1
    }
    return (v, k)
}

fn bounds(a: f64, b: f64) -> (f64, f64) {
    if (a > b) {
        return (b, a)
    }
    return (a, b)
}

fn split(a0: u64, a1: u64, a2: u64, a3: u64) -> (f32, i64) {
    if (a1 > 1) {
        return (f32(a1 - a3 + a3), i64(a1))
    }
    return (f32(a0 + 7), i64(a2 ^ a3 | a2 | a2))
}

fn use(p: ptr<u8>, n: u64) -> f64 {
    var v: f64 = 0.0
    var k: u64 = 0
    v, k = parse(p, n)
    var lo: f64 = 0.0
    var hi: f64 = 0.0
    hi, lo = bounds(v, f64(k))
    return hi - lo
}

fn mix(x: u64, y: u64, z: u64) -> u64 {
    var v0: u32 = 0
    var v1: f32 = 0.0
    var v2: f32 = 0.0
    var v3: i64 = 0
    var v4: f32 = 0.0
    v2, v3 = split(u64(v1), u64(v1), 7 - z, 3)
    v4, v3 = split(z ^ 7, u64(v1) | x, u64(v1) + u64(v0), u64(v0))
    return u64(v0) + u64(v1) + u64(v2) + u64(v3) + u64(v4)
}
