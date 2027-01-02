fn half(comptime T: type, x: T) -> T {
    return (x + x) >> 1
}
fn main() -> u64 {
    var a: u8 = 3
    return u64(half(u8, a))
}
