// select(c, 100, 0) in a generic with a comptime number: the pick of two constants is not folded.
fn g(comptime I: type, comptime full: u64, x: I) -> I {
    var a: I = x
    var low: I = select(a < 1, 100, 0)
    comptime if (full == 1) {
        low = low + 1
    }
    return low
}

fn f(x: i32) -> i32 {
    return g(i32, 0, x) + g(i32, 1, x)
}
