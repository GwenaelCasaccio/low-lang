fn f(x: u8, y: u8) -> u64 {
    var r: u64 = 0
    do {
        r += u64((x + y) % 3)
    } while (r < 10)
    return r
}
