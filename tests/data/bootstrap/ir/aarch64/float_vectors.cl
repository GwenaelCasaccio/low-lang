// Float vectors on aarch64 (aarch64.vec_value): f32x4 (v.4s) and f64x2 (v.2d); fadd / fmul / fdiv,
// & | ^ on .16b, max / min (fmaxnm), c + a * b as fmla (in place, or through a temporary), splat of a
// variable or a literal (dup v.4s, v.s[0]), movi for zero, ldr / str q, hsum (faddp twice), hmax / hmin
// (fmaxnmv, fmaxnmp); a scalar max / min (fmaxnm d).

fn f(a: ptr<f32>, n: u64) -> f32 {
    var acc: f32x4 = 0
    for (var i: u64 = 0; i < n; i += 4) {
        acc += a[i] * 2.0
    }
    return hsum(acc)
}

fn axpy(y: ptr<f32>, x: ptr<f32>, k: f32, n: u64) {
    var kk: f32x4 = splat(k)
    for (var i: u64 = 0; i < n; i += 4) {
        var xv: f32x4 = x[i]
        var yv: f32x4 = y[i]
        yv = yv + kk * xv
        y[i] = yv
    }
}

fn peak(a: ptr<f64>, n: u64) -> f64 {
    var m: f64x2 = a[0]
    var s: f64x2 = 0
    for (var i: u64 = 2; i < n; i += 2) {
        m = max(m, a[i])
        s += a[i] * 0.5
        s = s & m | s
    }
    var r: f64 = hmax(m) + hsum(s)
    return r
}

fn low(a: ptr<f32>, b: ptr<f32>, n: u64) -> f32 {
    var lo: f32x4 = a[0]
    for (var i: u64 = 4; i < n; i += 4) {
        lo = min(lo, a[i] - b[i])
        b[i] = lo * 2.0 + a[i]
        lo ^= b[i]
    }
    return hmin(lo)
}

fn smax(a: ptr<f64>, b: ptr<f64>) -> f64 {
    var x: f64 = max(a[0], b[1] * 2.0)
    return min(x, a[2])
}
