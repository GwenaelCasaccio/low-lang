// Float vectors on x86-64 (exprs.Lowerer.gen_vec): f32x8, f32x4, f64x4, f64x2 in ymm / xmm; + - * /, & | ^
// (vandps...), max / min, a * b + c fused (vfmadd231ps), splat of a variable or of an element
// (vbroadcastss), literals as one .LCk per lane count, hsum / hmax / hmin across the lanes, stores
// through a temporary, a declaration without a value; a function ending with a raw ret (sema._ends).

fn axpy(y: ptr<f32>, x: ptr<f32>, a: f32, n: u64) {
    var k: f32x8 = splat(a)
    var i: u64 = 0
    while (i < n) {
        var v: f32x8 = x[i]
        var w: f32x8 = y[i]
        y[i] = w + v * k
        i += 8
    }
}

fn dot(a: ptr<f32>, b: ptr<f32>, n: u64) -> f32 {
    var acc: f32x8 = 0
    var i: u64 = 0
    while (i < n) {
        acc += a[i] * b[i]
        i += 8
    }
    var s: f32 = hsum(acc)
    return s
}

fn peak(a: ptr<f64>, n: u64) -> f64 {
    var m: f64x4 = a[0]
    var i: u64 = 4
    while (i < n) {
        var v: f64x4 = a[i]
        m = m + v
        i += 4
    }
    var r: f64 = hmax(m)
    return r
}

fn low(a: ptr<f32>) -> f32 {
    var v: f32x4 = a[0]
    var w: f32x4 = a[4]
    var z: f32x4 = v - w / v
    z = z & w
    z |= v
    var r: f32 = hmin(z)
    return r
}

fn scale(y: ptr<f64>, x: ptr<f64>, k: f64, n: u64) {
    var kk: f64x4 = splat(k)
    var i: u64 = 0
    while (i < n) {
        y[i] = x[i] * kk + y[i]
        y[i + 4] -= kk
        i += 4
    }
}

fn scale8(a: ptr<f32>, n: u64) {
    for (var i: u64 = 0; i < n; i += 8) {
        var v: f32x8 = a[i]
        a[i] = v * 0.5 + 1.0
    }
}

fn tiny(a: ptr<f64>) -> f64 {
    var v: f64x2 = a[0]
    v = v * 2.0
    var w: f64 = a[3] * 2.0
    return hsum(v) + w
}

fn pack(from: ptr<f32>, to: ptr<f32>, nb: u64) {
    var bv0: f32x8
    var bv1: f32x8
    bv0 = from[0]
    bv1 = bv0
    if (nb > 8) {
        bv1 = from[8]
    }
    to[0] = bv0
    to[8] = bv1
}

fn kern(pa: ptr<f32>, pb: ptr<f32>, pc: ptr<f32>) {
    var acc0: f32x8
    var x: f32x8
    var bv: f32x8
    acc0 = 0
    bv = pb[0]
    x = splat(pa[1])
    acc0 += x * bv
    pc[0] = acc0
}

fn raw_end(a: ptr<f32>) {
    var v: f32x8 = a[0]
    a[8] = v * v
    vzeroupper
    ret
}
