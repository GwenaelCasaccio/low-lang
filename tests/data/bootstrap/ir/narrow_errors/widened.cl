fn f(x: i8, y: i8) -> i64 {
    var a: i8 = x & 15
    var b: i64 = i64(a * y)
    return b
}
