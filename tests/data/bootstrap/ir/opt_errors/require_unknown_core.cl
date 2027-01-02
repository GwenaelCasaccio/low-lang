fn f(p: ptr<u64>, n: u64) -> u64 {
    var s: u64 = 0
    @opt(require(foo: cycles_per_iter <= 2))
    for (var i: u64 = 0; i < n; i += 1) {
        s += p[i]
    }
    return s
}
