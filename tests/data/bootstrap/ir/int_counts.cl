// count of a comparison of integer elements (comptime._int_count): AVX2 compares lanes (vpcmpgtq,
// vpcmpeqd...; unsigned with the sign bit flipped, >= <= != as the inverted opposite mask) and
// subtracts the mask from vector counters, summed by hsum; NEON (_neon_count): cmhi / cmge / cmeq
// (then mvn for !=). The rest one by one: if (a[i] > lim) { k += 1 }.

fn above(a: ptr<u64>, n: u64, lim: u64) -> u64 {
    var k: u64
    k = count(i in 0..n, unroll = 2) a[i] > lim
    return k
}

fn same(a: ptr<i32>, b: ptr<i32>, n: u64) -> u64 {
    var k: u64
    k = count(i in 0..n) a[i] != b[i]
    return k
}

fn small(a: ptr<u32>, n: u64) -> i64 {
    var k: i64
    k = count(i in 0..n, tail = none) 7 >= a[i + 1]
    return k
}

fn pairs(a: ptr<u64>, b: ptr<u64>, n: u64) -> u64 {
    var k: u64
    @expect(cycles_per_iter <= 4)
    k = count(i in 0..n, unroll = 3, tail = scalar) b[i + 2] <= a[i]
    return k
}
