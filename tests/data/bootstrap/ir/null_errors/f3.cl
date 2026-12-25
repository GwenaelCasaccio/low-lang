fn f(p: ?ptr<u64>, n: u64) -> u64 {
    var q: ?ptr<u64> = p
    do {
        n += 1
    } while (q != 0)
    return q[0]
}
