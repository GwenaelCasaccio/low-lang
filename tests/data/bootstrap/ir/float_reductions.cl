// Reductions into an f32 / f64 (comptime._float_lanes): vector accumulators r.0 .. r.(U-1) (f32x8 /
// f64x4; NEON: f32x4 / f64x2), combined as a tree, then hsum / hmax / hmin into r and the remaining
// elements one by one. max and min start from the first element, copied into every lane.

fn dot(a: ptr<f32>, x: ptr<f32>, n: u64) -> f32 {
    var r: f32
    r = sum(i in 0..n, unroll = 4) a[i] * x[i]
    return r
}

fn top(a: ptr<f64>, n: u64) -> f64 {
    var m: f64
    m = max(i in 0..n, unroll = 2) a[i]
    return m
}

fn low(a: ptr<f32>, n: u64) -> f32 {
    var m: f32
    m = min(i in 0..n, unroll = 3, tail = none) a[i] * 2.0
    return m
}

fn rows(a: ptr<f64>, x: ptr<f64>, y: ptr<f64>, m: u64, n: u64) {
    var r: u64 = 0
    var s: f64
    do {
        s = sum(i in 0..n, tail = none) a[i] * x[i] + a[i]
        y[r] = s
        a += n
        r += 1
    } while (r < m)
}
