// Vectors passed to a function and returned from it (System V): a vector parameter takes the next
// xmm / ymm, as a float does; a -> f32x8 result comes back in ymm0, without a vzeroupper before the
// ret (it would clear the result: a warning instead).

fn scale(v: f32x8, k: f32) -> f32x8 {
    var s: f32x8
    s = splat(k)
    return v * s
}

fn mix(k: f64, v: f64x2, w: f64x2) -> f64x2 {
    return v + w
}

fn twice(v: f32x8, k: f32) -> f32x8 {
    return scale(v, k + k)
}

fn total(a: ptr<f32>, n: u64, k: f32) -> f32 {
    var acc: f32x8 = 0
    var x: f32x8
    var i: u64 = 0
    var r: f32
    do {
        x = a[i]
        x = scale(x, k)
        acc += x
        acc = twice(acc, 1.0)
        i += 8
    } while (i < n)
    r = hsum(acc)
    return r
}

fn pairs(a: ptr<f64>, n: u64) -> f64 {
    var acc: f64x2 = 0
    var i: u64 = 0
    while (i < n) {
        acc = mix(2.0, acc, a[i])
        i += 2
    }
    var r: f64 = hsum(acc)
    return r
}

test "vector calls" {
    var a: [f32; 8]
    for (var i: u64 = 0; i < 8; i += 1) {
        a[i] = 1.0
    }
    var t: f32 = total(&a[0], 8, 3.0)
    assert(t == 48.0)
    var b: [f64; 4]
    for (var i: u64 = 0; i < 4; i += 1) {
        b[i] = 1.5
    }
    var u: f64 = pairs(&b[0], 4)
    assert(u == 6.0)
}
