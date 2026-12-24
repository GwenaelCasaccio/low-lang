fn f(a: u64, b: u64) -> u64 {
    return a + b
}

fn g(n: u64) -> u64 {
    var s: u64 = 0
    var i: u64 = 0
    while (i < n) {
        s += i
        i += 1
    }
    return s
}
