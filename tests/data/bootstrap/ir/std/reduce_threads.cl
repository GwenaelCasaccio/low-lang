// Reductions with threads = T (#202): T static blocks, one function __redL_f per reduction whose
// thread reduces its block 0..b - a (the pointers rebased on the block's first element) into a
// slot of its own line; the caller zeroes each slot before the spawn, then combines the slots in
// a pairwise tree, (p0 + p1) + (p2 + p3), the same result from one run to the next. The words
// args[]: lo, hi, T, the slots' base, then the captures sorted by name. A parallel for in the
// same function makes its __parL_f first, as parallel.rewrite does.

import std.thread

fn squares(a: ptr<f32>, n: u64) -> f32 {
    var s: f32 = 0.0
    s = sum(i in 0..n, threads = 4) a[i] * a[i]
    return s
}

fn dot(a: ptr<f64>, b: ptr<f64>, n: u64) -> f64 {
    var s: f64 = 0.0
    s = sum(i in 1..n, unroll = 2, threads = 3) a[i] * b[i]
    return s
}

fn largest(a: ptr<u64>, n: u64) -> u64 {
    var m: u64 = 0
    m = max(i in 0..n, threads = 2) a[i]
    return m
}

fn nonzero(a: ptr<u64>, n: u64) -> u64 {
    var c: u64 = 0
    c = count(i in 0..n, threads = 5) a[i] != 0
    return c
}

fn both(out: ptr<u64>, a: ptr<u64>, n: u64, k: u64) -> u64 {
    var s: u64 = 0
    if (n > 2) {
        s = sum(i in 0..n, threads = 2) a[i] + k
    }
    parallel(threads = 2) for (var i: u64 = 0; i < n; i += 1) {
        out[i] = a[i] + 1
    }
    return s
}

test "reductions in threads" {
    var a: [u64; 100]
    var f: [f32; 100]
    var d: [f64; 100]
    var out: [u64; 100]
    for (var i: u64 = 0; i < 100; i += 1) {
        a[i] = i % 7
        f[i] = 1.0
        d[i] = 2.0
    }
    assert(squares(&f[0], 100) == 100.0)
    assert(dot(&d[0], &d[0], 100) == 396.0)
    assert(largest(&a[0], 100) == 6)
    assert(nonzero(&a[0], 100) == 85)
    assert(both(&out[0], &a[0], 100, 1) == 395)
    assert(out[8] == 2)
}
