// count of a comparison of floats on aarch64 (comptime._count through _neon_count): fcmgt / fcmge /
// fcmeq (then mvn for !=), operands swapped for < and <=; a side that reads no array splat before the
// loop (its 0.0 kept as written); via = popcnt counts the same way, NEON has no movmskps.

fn above(a: ptr<f32>, n: u64, lim: f32) -> u64 {
    var k: u64
    k = count(i in 0..n) a[i] > lim
    return k
}

fn pairs(a: ptr<f64>, b: ptr<f64>, n: u64) -> u64 {
    var k: u64
    k = count(i in 0..n, unroll = 2, via = popcnt) a[i] < b[i]
    return k
}

fn left(a: ptr<f32>, n: u64) -> i64 {
    var k: i64
    @expect(cycles_per_iter <= 4)
    k = count(i in 0..n, unroll = 3) 2.0 <= a[i + 1]
    return k
}

fn diff(a: ptr<f64>, b: ptr<f64>, n: u64) -> u64 {
    var k: u64
    k = count(i in 0..n, tail = none) a[i] != b[i + 2]
    return k
}

fn zero(a: ptr<f64>, n: u64) -> u64 {
    var k: u64
    k = count(i in 0..n) a[i] > 0.0
    return k
}
