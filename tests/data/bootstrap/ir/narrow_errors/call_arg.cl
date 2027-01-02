struct S {
    a: u64
}
fn put(b: u8) -> u64 {
    return u64(b)
}
fn f(x: u8, y: u8) -> u64 {
    return put((x * y) % 7)
}
