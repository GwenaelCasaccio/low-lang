// Sums of u32 / i32 elements into a u64 / i64 (comptime._int32_sum): each element added as 64 bits.
// AVX2: vpand / vpsrlq halves into i64x4 accumulators (i32: vpxor of the sign, then the bias taken
// back); NEON: uaddw / uaddw2 (saddw). u64(a[i]) of a u32 is the same sum (_unwidened). An @expect
// of an integer sum goes to its main loop.

fn total(a: ptr<u32>, n: u64) -> u64 {
    var s: u64
    s = sum(i in 0..n, unroll = 2) a[i]
    return s
}

fn stotal(a: ptr<i32>, n: u64) -> i64 {
    var s: i64
    s = sum(i in 0..n) a[i]
    return s
}

fn conv(a: ptr<u32>, n: u64) -> u64 {
    var s: u64
    s = sum(i in 0..n, unroll = 3) u64(a[i])
    return s
}

fn mixed(a: ptr<i32>, n: u64) -> u64 {
    var s: u64
    s = sum(i in 0..n, unroll = 4) a[i]
    return s
}

fn exact(a: ptr<i32>, n: u64) -> i64 {
    var s: i64
    @expect(cycles_per_iter <= 3)
    s = sum(i in 0..n, tail = none) i64(a[i])
    return s
}

fn scalar(a: ptr<u32>, n: u64) -> i64 {
    var r: i64
    @expect(cycles_per_iter <= 4)
    r = sum(i in 0..n, tail = scalar) a[i + 3] + a[i + 3]
    return r
}
