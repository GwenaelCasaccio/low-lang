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
