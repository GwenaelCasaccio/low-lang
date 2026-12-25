fn f(p: ?ptr<u64>) -> u64 {
    var a: ptr<?ptr<u64>> = &p
    if (p != 0) {
        return p[0]
    }
    return 0
}
