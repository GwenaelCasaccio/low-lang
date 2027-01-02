fn f(x: u8) -> u64 {
    return 0
}
test "t" {
    var a: u8 = 200
    assert(((a + a) >> 1) == 100)
}
