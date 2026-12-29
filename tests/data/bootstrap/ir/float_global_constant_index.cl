// A global float array read and written only at constant indexes: on x86, views.globals_at
// folds its pointer away and reads [rip + G + bytes] directly (no lea).

global d: [f32; 4]
global w: [f64; 4]

fn mix() -> f64 {
    var a: f64 = w[0] * 2.0
    w[3] = a + w[1]
    return a
}

fn main() -> i32 {
    var f: f32 = d[0]
    f = 0.0
    var g: f32 = d[2] + 1.0
    d[1] = g
    return i32(f + g) + i32(mix())
}
