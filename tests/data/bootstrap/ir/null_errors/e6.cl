struct N {
    next: ?ptr<N>
    v: u64
}

fn f(p: ptr<N>) -> u64 {
    return p[0].next[0].v
}
