struct P {
    tag: u8
    n: u64
}
fn f(p: ptr<P>) -> u64 {
    return u64((p[0].tag + p[0].tag) >> 1)
}
