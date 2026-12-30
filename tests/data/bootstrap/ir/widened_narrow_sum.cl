// sum(...) i64(a[i]) of 8 or 16 bit elements: widened one by one, general accumulators.
fn s8(a: ptr<i8>, n: u64) -> i64 {
    var w: i64 = 0
    unsafe { w = sum(i in 0..n, unroll = 4) i64(a[i]) }
    return w
}

fn s16(a: ptr<u16>, n: u64) -> u64 {
    var v: u64 = 0
    unsafe { v = sum(j in 0..n, unroll = 4) u64(a[j]) }
    return v
}
