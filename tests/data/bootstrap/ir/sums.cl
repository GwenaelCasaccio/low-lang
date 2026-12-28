// s = sum(i in lo..hi) e into an integer, one accumulator (comptime.reduction): overflow(wrap), the
// index from lo, the guarded do-while of role "sum, principale" (elements 1). Under an if, unroll = 1,
// a narrow i16 target from 2.

fn weigh(a: ptr<u64>, w: ptr<u32>, n: u64, m: u64) -> u64 {
    var s: u64 = 0
    var t: u32 = 0
    s = sum(i in 0..n) a[i] * a[i]
    if (m > 2) {
        t = sum(j in 1..m) w[j] * u32(j) + 1
    }
    var k: i64 = 0
    k = sum(q in 0..n, unroll = 1) i64(a[q] >> 3) * 5
    return s + u64(t) + u64(k)
}

fn squares(n: u64) -> u64 {
    var s: u64 = 0
    s = sum(i in 0..n) i * i
    return s
}

fn from_two(a: ptr<i16>, n: u64) -> i16 {
    var s: i16 = 0
    s = sum(i in 2..n) a[i] * a[i]
    return s
}
