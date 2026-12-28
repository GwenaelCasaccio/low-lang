// count over 8 or 16 bit elements (comptime._narrow_count): one by one without a branch, the
// elements loaded into k.x / k.y, k.e = k.x > 7 (setcc, cset), then k += u64(k.e).

fn small(a: ptr<u8>, n: u64) -> u64 {
    var k: u64
    k = count(i in 0..n) a[i] > 7
    return k
}

fn pair(a: ptr<i16>, b: ptr<i16>, n: u64) -> i64 {
    var k: i64
    @expect(cycles_per_iter <= 4)
    k = count(i in 2..n, unroll = 4, via = lanes) a[i + 1] <= b[i]
    return k
}

fn lim(a: ptr<u16>, n: u64, x: u64) -> u64 {
    var k: u64
    k = count(i in 0..64) x != a[i]
    return k
}
