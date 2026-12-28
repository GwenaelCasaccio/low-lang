// Integer sums with unroll = U (comptime.reduction): accumulators s, s.1 .. s.(U-1), the body shifted
// by k (_shift: a[i + k]), merged two by two (_tree), the rest one by one ("sum, reste"); tail = none:
// the loop alone, do { } while (i < hi), with a constant end too.

fn four(a: ptr<u64>, n: u64) -> u64 {
    var s: u64 = 0
    s = sum(i in 0..n, unroll = 4) a[i] * a[i + 1]
    return s
}

fn three(a: ptr<i16>, b: ptr<u8>, n: u64) -> i32 {
    var s: i32 = 0
    s = sum(j in 1..n, unroll = 3) i32(a[j]) * i32(b[j]) + i32(j)
    return s
}

fn exact(a: ptr<u64>, n: u64) -> u64 {
    var s: u64 = 0
    s = sum(q in 0..n, unroll = 2, tail = none) a[q] * 3
    return s
}

fn once(a: ptr<u64>) -> u64 {
    var s: u64 = 0
    s = sum(q in 0..64, tail = none) a[q] * 7
    return s
}
