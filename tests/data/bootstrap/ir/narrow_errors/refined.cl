fn f(x: u8, y: u8) -> u64 {
    if (x < 100 && y < 100) {
        return u64((x + y) >> 1)
    }
    if (x < 100 || y < 3) {
        return 1
    }
    return u64(min(x * y, 7))
}
