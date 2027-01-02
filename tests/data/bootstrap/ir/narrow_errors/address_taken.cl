fn f(x: u8) -> u64 {
    var t: u8 = x
    var q: ptr<u8> = &t
    if (t < 10) {
        return u64((t + t) >> 1)
    }
    return u64(q[0])
}
