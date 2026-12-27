fn f(p: ptr<u64>, n: u64) -> u64 {
    var s: u64 = 0
    for (var i: u64 = 0; i < n; i += 1) {
        @cold
        if (p[i] == 0) {
            s = s + 100
            p[i] = 1
        } else {
            s = s + p[i]
        }
    }
    @cold
    if (s > 1000) {
        return 0
    }
    return s
}
