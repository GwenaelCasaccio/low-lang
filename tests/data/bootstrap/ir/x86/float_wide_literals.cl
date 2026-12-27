// f64 literals of any size on x86-64 (.LCk keeps Python's repr): 16 integer digits, exponents,
// extremes. f32 literals keep the narrower rule (too big for an f32: an error for check).

fn wide(p: ptr<f64>, n: u64, r: u64) {
    for (var i: u64 = 0; i < n; i += 1) {
        p[i] = f64(i64(r % 1000000)) / 100.0
        p[i + n] = f64(i64(r >> 11)) / 9007199254740992.0
    }
    p[0] = p[1] * 1e-300 + 6.02214076e+23
    p[1] = p[2] / 1e+22 - 2.2250738585072e-308
}
