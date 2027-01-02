fn f(x: u8, n: u64) -> u64 {
    var s: u16 = 0
    for (var i: u64 = 0; i < n; i += 1) {
        for (var j: u64 = 0; j < 4; j += 1) {
            s += 1
        }
    }
    var t: u8 = 0
    for (var k: u64 = 0; k < 10; k += 2) {
        t += x & 1
    }
    return u64((s + s) >> 1) + u64((t * 2) >> 1)
}
