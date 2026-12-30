// max / min of 8 or 16 bit elements into their own type: accumulators in general registers.
fn big16(a: ptr<i16>, n: u64) -> i16 {
    var m: i16
    unsafe { m = max(i in 0..n, unroll = 8) a[i] }
    return m
}

fn small8(a: ptr<u8>, n: u64) -> u8 {
    var m: u8
    unsafe { m = min(i in 0..n, unroll = 4) a[i] }
    return m
}

fn big8(a: ptr<i8>, n: u64) -> i8 {
    var m: i8
    unsafe { m = max(i in 0..n, unroll = 2) a[i] }
    return m
}

test "narrow extremes" {
    var a: [i16; 5]
    a[0] = 3
    a[1] = -7
    a[2] = 12
    a[3] = 0
    a[4] = 5
    assert(big16(&a[0], 5) == 12)
}
