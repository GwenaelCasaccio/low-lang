fn f(x: u16, y: u16) -> u64 {
    var t: u16 = x
    t >>= y * 3
    t /= x + y
    return u64(t)
}
