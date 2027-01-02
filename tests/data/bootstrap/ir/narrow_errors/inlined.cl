fn apply(comptime f: fn(u8) -> u8, x: u8) -> u8 {
    return (f(x) + x) >> 1
}
fn main() -> u64 {
    var k: u8 = 3
    return u64(apply(|x| [k] x & k, 4))
}
