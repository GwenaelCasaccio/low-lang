// Mutable f32 / f64 globals, read and written in place: qword [G] as an operand on x86-64
// (vmulsd y, x, qword [SCALE], vmovsd qword [SCALE], y), adrp x17 then ldr / str d16 at :lo12:G on
// aarch64. A function whose only floats are a ptr<f32> goes through xmm too; G = a / b toward a
// global counts as an integer division (rax and rdx taken) unless a side is a float literal, a
// float variable or element (exprs.int_divisions).

global SCALE: f64 = 2.5
global BIAS: f32 = 0.5
global COUNT: u64 = 0

fn scale(x: f64) -> f64 {
    var y: f64 = x * SCALE
    SCALE = y
    return y + SCALE
}

fn bias(p: ptr<f32>, n: u64) {
    for (var i: u64 = 0; i < n; i += 1) {
        p[i] = p[i] + BIAS
    }
    BIAS = p[0]
    COUNT += 1
}

fn ratio(p: ptr<f64>, n: u64, i: u64, x: f64) -> f64 {
    var s: f64 = x + (f64(n) - p[i])
    SCALE = (f64(i) / x + SCALE) / (SCALE - f64(n) * p[i])
    return s
}
