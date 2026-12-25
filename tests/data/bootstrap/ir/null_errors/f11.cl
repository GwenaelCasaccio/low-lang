struct S {
    data: ptr<u8>
}

fn f(p: ptr<S>, q: ?ptr<u8>) -> u64 {
    p[0].data = 0
    return 0
}
