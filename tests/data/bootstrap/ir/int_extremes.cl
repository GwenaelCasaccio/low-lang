// max / min of integer elements into their own type (comptime._int_extreme): AVX2 compares and
// blends (vpcmpgtq + vblendvpd, vpcmpgtd + vblendvps; unsigned with the sign bit flipped), then the
// lanes through a small stack array; NEON (_neon_extreme): smax / umin... and smaxv on 32 bits, cmgt /
// cmhi and bit on 64 bits, then fmov and umov.

fn top(a: ptr<u64>, n: u64) -> u64 {
    var m: u64
    m = max(i in 0..n, unroll = 2) a[i]
    return m
}

fn low(a: ptr<i32>, n: u64) -> i32 {
    var m: i32
    m = min(i in 0..n) a[i]
    return m
}

fn wide_min(a: ptr<i64>, n: u64) -> i64 {
    var m: i64
    @expect(cycles_per_iter <= 4)
    m = min(i in 0..n, unroll = 3, tail = scalar) a[i + 1]
    return m
}

fn narrow_max(a: ptr<u32>, n: u64) -> u32 {
    var m: u32
    m = max(i in 0..n, unroll = 4, tail = none) a[i]
    return m
}
