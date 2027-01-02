fn f(x: u8, n: u64) -> u64 {
    var y: u8 = 3
    var i: u64 = 0
    while (i < n) {
        if (x + y > 4) {
            return 1
        }
        i += 1
    }
    return 0
}
