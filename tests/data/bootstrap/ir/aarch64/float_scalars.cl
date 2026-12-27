// Scalar floats on aarch64 (aarch64.float_value): f32 / f64 variables in v31...v20, or v8...v15
// (d8-d15 saved) when they live across a call, in the frame beyond; parameters from v0...;
// fadd / fsub / fmul / fdiv, ldr / str d and s; a literal built in x16 (movz, movk) then fmov,
// its bits the nearest f64 (ties to even), an f32 rounded from it; the result in d0 / s0.

fn axpy(p: ptr<f64>, q: ptr<f64>, n: u64, a: f64) -> f64 {
    var s: f64 = 0.0
    for (var i: u64 = 0; i < n; i += 1) {
        var y: f64 = a * p[i] + q[i]
        q[i] = y
        s = s + y * 1.5
    }
    return s
}

fn sq(x: f32) -> f32 {
    return x * x - 2.0
}

fn gi(k: u64) -> u64 {
    return k + 1
}

fn many(p: ptr<f64>, n: u64) -> f64 {
    var a: f64 = p[0]
    var b: f64 = p[1]
    var c: f64 = p[2]
    var d: f64 = p[3]
    var e: f64 = p[4]
    var f: f64 = p[5]
    var g: f64 = p[6]
    var h: f64 = p[7]
    var k: f64 = p[8]
    var m: f64 = p[9]
    var j: u64 = gi(n)
    p[j] = a + b + c + d + e + f + g + h + k + m
    return a * m
}

fn jumps(p: ptr<f32>, op: u64, x: f32) -> f32 {
    var s: f32 = x
    goto (op) [a, b]
    return s
a:
    s = s + p[0] * 0.5
    return s
b:
    s = s * p[1]
    return s
}

fn params(a: f64, b: f64, c: f64, p: ptr<f64>, d: f64, n: u64) -> f64 {
    p[n] = a - b
    return c * d
}

fn literals(p: ptr<f64>, q: ptr<f32>) {
    p[0] = 0.1
    p[1] = 1e+23
    p[2] = 1e-300
    p[3] = 1.79769313486231e+308
    p[4] = 6.02214076e+23
    p[5] = 0.0
    p[6] = 3
    q[0] = 0.1
    q[1] = 1e+38
    q[2] = 65504.0
    q[3] = 16777217.0
}
