fn f(p: ?ptr<u64>, n: u64) -> u64 {
    var q: ?ptr<u64> = p
    if (q != 0) {
        q = ptr<u64>(0)
        return q[0]
    }
    return 0
}
