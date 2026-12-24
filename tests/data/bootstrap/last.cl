global F: [f64; 3] = [1.0, 10.0, -2.5]

struct P { a: u64 }

fn cp(d: ptr<P>, x: P, n: u64) {
    @copy
    unsafe { d[n] = x }
}

fn f(a: ptr<u64>, n: u64, b: ptr<u64>, it: ptr<u64>) -> f64 {
    for i in 0..n, unroll = 4 {
        a[i] = 0
    }
    stack {
        var x: u64 = 1
        a[0] = x
    }
    var c: f64 = 1.0
    c = select(c < -746.0, -746.0, c)
    barrier(b[0], n) @tree(4, n)
    return c
}

fn find(n: { n > 0 }, a: slice<u64, n>, x: u64) -> r: { r < n } {
    return 0
}

fn g(it: ptr<u64>) -> u64 {
    var s: u64 = 0
    while (var x = next(it)) {
        s += x
    }
    return s
}
fn f2(a: ptr<u64>, b: ptr<u64>, n: u64, it: ptr<u64>, c: slice<u64>, d: slice<u64>) -> u64 {
    var i: u64 = 0
    @vectorize
    @expect(golden_cove: cycles_per_iter <= 2)
    @expect(neoverse_n2: cycles_per_iter <= 2.5)
    while (i < n && a[i] <= 3) {
        i += 1
    }
    var k: { k <= n } = 0
    barrier(b[0], n)
    if (var x = next(it)) {
        i = x
    }
    parallel(threads = 4) for (&o, x) in zip(c, d) {
        o = x
    }
    return i
}
