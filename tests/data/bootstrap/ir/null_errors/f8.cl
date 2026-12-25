fn f(p: ?ptr<u64>) -> u64 {
    var x: u64 = 0
    defer {
        x = p[0]
    }
    return x
}
