fn f(x: u8, n: u64) -> u64 {
    var s: u8 = 0
    var i: u64 = 0
    while (i < n) {
        if (x > 3) {
            break
        }
        s = x & 7
        i += 1
    }
    return u64((s + s) >> 1)
}
