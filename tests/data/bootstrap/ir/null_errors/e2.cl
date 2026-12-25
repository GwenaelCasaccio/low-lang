fn g(q: ptr<u64>) -> u64 {
    return q[0]
}

fn f(p: ?ptr<u64>) -> u64 {
    return g(p)
}
