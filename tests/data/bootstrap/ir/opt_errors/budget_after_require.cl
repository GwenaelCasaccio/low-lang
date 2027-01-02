@opt_budget(statements <= 8)
fn f(p: ptr<u64>, n: u64) -> u64 {
    var s: u64 = 0
    @opt(licm, require)
    for (var i: u64 = 0; i < n; i += 1) {
        s += p[i] * (n + 1)
    }
    return s
}
