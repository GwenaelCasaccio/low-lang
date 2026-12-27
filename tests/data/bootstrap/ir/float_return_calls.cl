// return g(x) with a float argument in a function that returns an integer: the call puts it in
// xmm0 / d0. And mov ; sub folded into lea before a float comparison that writes the flags
// (vucomiss: folds._flags_dead reads isa.TABLE).

fn g(x: f64, n: u64) -> u64 {
    return u64(x) + n
}

fn h(x: f64, n: u64) -> u64 {
    var y: f64 = x * 2.0
    return g(y, n)
}

fn below(x: f32, i: u64) -> bool {
    return x < 1.0
}

fn step(p: ptr<f32>, s: f32, i: u64) -> u64 {
    p[0] = f32(i - 1) + 100.0 * s
    if (s > s * s + s) {
        return 1
    }
    return 0
}
