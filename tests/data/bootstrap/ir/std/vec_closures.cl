// std.vec map / zip / scan with closures: the instance (zip__f32_closure1) gets its for in lanes,
// with its unroll = U, before the @inline copy, which carries the overflow(wrap) of the loop and
// closes what it opens. The copied pointer parameters become folded views, f32@a[i * 4], read by
// scalar float code too (scan).

import std.vec

fn zip_add(a: ptr<f32>, b: ptr<f32>, c: ptr<f32>, n: u64) {
    zip(f32, c, a, b, n, |x, y| x + y)
}

fn zip_xor(a: ptr<u32>, b: ptr<u32>, c: ptr<u32>, n: u64) {
    zip(u32, c, a, b, n, |x, y| x ^ y)
}

fn scale(a: ptr<f64>, c: ptr<f64>, n: u64, k: f64) {
    map(f64, c, a, n, |x| [k] x * k + 1.0)
}

fn prefix(a: ptr<f32>, c: ptr<f32>, n: u64) {
    var zero: f32 = 0.0
    scan(f32, c, a, n, zero, |acc, x| acc + x)
}

test "vec closures" {
    var a: [f32; 20]
    var b: [f32; 20]
    var c: [f32; 20]
    for (var i: u64 = 0; i < 20; i += 1) {
        a[i] = 1.0
        b[i] = 2.0
    }
    zip_add(&a[0], &b[0], &c[0], 20)
    assert(c[19] == 3.0)
    prefix(&a[0], &c[0], 20)
    assert(c[19] == 20.0)
    var u: [u32; 9]
    var v: [u32; 9]
    var w: [u32; 9]
    for (var i: u64 = 0; i < 9; i += 1) {
        u[i] = 6
        v[i] = 3
    }
    zip_xor(&u[0], &v[0], &w[0], 9)
    assert(w[8] == 5)
    var x: [f64; 5]
    var y: [f64; 5]
    for (var i: u64 = 0; i < 5; i += 1) {
        x[i] = 2.0
    }
    scale(&x[0], &y[0], 5, 3.0)
    assert(y[4] == 7.0)
}
