// Integer literals in float computations (x86-64, exprs.Lowerer.indexed): x * 2 reads the
// constant 2.0 from .rodata, shared with a 2.0 written as such; a store, a comparison, x += 5.

fn f(p: ptr<f64>, x: f64, n: u64) -> f64 {
    var y: f64 = x * 2 + 1
    p[n] = y - 3
    if (y > 4) {
        y = 0
    }
    y += 5
    return y
}

fn g(p: ptr<f32>, x: f32) -> f32 {
    var y: f32 = x * 2
    p[1] = 7
    return y + 1
}

fn shared(x: f64) -> f64 {
    return x * 2.0 + x * 2 + 3
}
