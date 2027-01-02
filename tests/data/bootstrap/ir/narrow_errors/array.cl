import std.io
fn f(x: u8) -> u64 {
    var a: [u8; 4]
    a[0] = x
    a[1] = (a[0] + 1) >> 1
    return u64(a[1])
}
