fn f(p: ?ptr<u64>) -> u64 {
    var q: ptr<u64> = &p[1]
    return q[0]
}
