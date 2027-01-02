fn f(x: i16, m: i16) -> u64 {
    var r: u64 = select(x + m >= 3, 1, 2)
    return r
}
