// count(i in lo..hi) over a float comparison: vcmpps into integer lanes (or vmovmskps + popcnt)
// on x86, the same counters with NEON on aarch64; the tail compares one element at a time.

fn above(a: ptr<f32>, b: ptr<f32>, n: u64) -> u64 {
    var k: u64
    k = count(i in 0..n, unroll = 4) a[i] > b[i]
    return k
}

fn at_least(a: ptr<f64>, n: u64, lim: f64) -> u64 {
    var k: u64
    k = count(i in 0..n, unroll = 2, via = popcnt) a[i] >= lim
    return k
}

fn two(a: ptr<f32>, n: u64) -> i64 {
    var k: i64
    k = count(i in 0..n, unroll = 3) 2.0 < a[i]
    return k
}

fn differ(a: ptr<f32>, b: ptr<f32>, n: u64) -> u64 {
    var k: u64
    k = count(i in 0..n, tail = none) a[i] != b[i]
    return k
}
