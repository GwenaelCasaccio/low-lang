// Integer sums in vector lanes (comptime._int_lanes): elements of the result's width joined by
// + - & | ^ (* on 32 bits) add up in i64x4 / i32x8 accumulators (NEON: i64x2 / i32x4), then hsum
// into a general register (an i32: its 32-bit sum, sign-extended), the rest one by one.

fn s64(a: ptr<u64>, b: ptr<i64>, n: u64) -> u64 {
    var r: u64
    r = sum(i in 0..n, unroll = 2) a[i] + b[i]
    return r
}

fn s32(a: ptr<i32>, n: u64) -> i32 {
    var r: i32
    r = sum(i in 0..n) a[i]
    return r
}

fn mix(a: ptr<u32>, b: ptr<u32>, n: u64) -> u32 {
    var r: u32
    r = sum(i in 0..n, unroll = 3, tail = none) a[i] * b[i] ^ a[i + 1]
    return r
}
