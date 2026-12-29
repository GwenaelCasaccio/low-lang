// for i in lo..hi { c[i] = e } on floats goes in vector lanes (comptime.elementwise): f32x8, f64x4,
// half of that on NEON. What no iteration changes is copied into every lane before the loop
// (i.k0 = splat(k)); a literal stays in .rodata on x86-64. The main loop takes lanes * unroll
// elements per turn, the rest goes one by one through i.e.

fn mul(a: ptr<f32>, b: ptr<f32>, c: ptr<f32>, n: u64) {
    for i in 0..n, unroll = 2 {
        c[i] = a[i] * b[i]
    }
}

fn axpy(y: ptr<f64>, x: ptr<f64>, k: f64, n: u64) {
    for i in 0..n {
        y[i] += k * x[i] + 0.5
    }
}

fn scaled(c: ptr<f32>, a: ptr<f32>, k: f32, n: u64) {
    comptime U = 2
    for i in 0..n, unroll = U {
        c[i] = a[i] * (k * 2.0) - k
        a[i] -= 1.0
    }
}

fn fixed(c: ptr<f64>, a: ptr<f64>) {
    for i in 0..16, tail = none {
        c[i] = a[i] / 4.0
    }
}

test "elementwise lanes" {
    var a: [f32; 20]
    var b: [f32; 20]
    var c: [f32; 20]
    for (var i: u64 = 0; i < 20; i += 1) {
        a[i] = 2.0
        b[i] = 3.0
    }
    mul(&a[0], &b[0], &c[0], 20)
    assert(c[19] == 6.0)
    scaled(&c[0], &a[0], 1.0, 19)
    assert(c[18] == 3.0)
    assert(a[18] == 1.0)
    assert(a[19] == 2.0)
    var x: [f64; 16]
    var y: [f64; 16]
    for (var i: u64 = 0; i < 16; i += 1) {
        x[i] = 1.0
        y[i] = 0.0
    }
    axpy(&y[0], &x[0], 2.0, 13)
    assert(y[12] == 2.5)
    assert(y[13] == 0.0)
    fixed(&y[0], &x[0])
    assert(y[15] == 0.25)
}
