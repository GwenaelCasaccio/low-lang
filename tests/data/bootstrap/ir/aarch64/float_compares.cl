// Float comparisons and conversions on aarch64: fcmp then b.mi / b.ls / b.gt / b.ge / b.eq / b.ne
// (false when unordered; x == 0 is no cbz for a float), fcvt between precisions, scvtf / ucvtf
// from an integer, fcvtzs / fcvtzu toward zero, then the narrow integer extended.

fn compares(p: ptr<f64>, n: u64, x: f64, y: f64) -> u64 {
    var c: u64 = 0
    for (var i: u64 = 0; i < n; i += 1) {
        if (p[i] < x) {
            c += 1
        }
        if (p[i] == 0) {
            c += 2
        }
        if (x >= y && p[i] != y) {
            c += 4
        }
        if (1.5 > p[i] || p[i] <= 0.25) {
            c += 8
        }
    }
    return c
}

fn conversions(p: ptr<i32>, q: ptr<f32>, n: u64, x: f64) -> i64 {
    var s: f64 = f64(n) + f64(p[0]) + f64(q[1])
    q[2] = f32(s * x)
    var k: i64 = i64(s)
    var u: u8 = u8(x)
    var w: u64 = u64(f64(q[0]) * 2.0)
    p[1] = i32(x)
    return k + i64(u) + i64(w)
}

fn mean(a: ptr<i32>, n: u64) -> f32 {
    var s: i64 = 0
    var i: u64 = 0
    do {
        s += a[i]
        i += 1
    } while (i < n)
    var m: f32 = f32(s) / f32(n)
    return m
}
