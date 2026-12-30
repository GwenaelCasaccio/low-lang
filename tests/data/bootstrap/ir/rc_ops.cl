// rc_inc / rc_dec, local and shared: the first instruction of each one carries rc=1.
fn f(c: ptr<u64>) -> u64 {
    unsafe {
        rc_inc(c[0])
        rc_inc(c[0], shared)
        var n: u64 = rc_dec(c[0])
        var m: u64 = rc_dec(c[0], shared)
        return n + m
    }
}

fn g(c: ptr<u64>, k: u64) -> u64 {
    var t: u64 = 0
    for (var i: u64 = 0; i < k; i += 1) {
        unsafe { rc_inc(c[i]) }
        unsafe { var n: u64 = rc_dec(c[i + 1], shared) }
        t += n
    }
    return t
}
