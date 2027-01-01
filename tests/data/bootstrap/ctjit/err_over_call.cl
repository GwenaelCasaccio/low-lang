// overflow(check) in a callee: its frame, its line.
@comptime
fn g(a: u64) -> u64 {
    overflow(check) {
        return a + 0xFFFFFFFFFFFFFFFE
    }
}
@comptime
fn f(a: u64) -> u64 {
    var x: u64 = g(a)
    return x
}
const T: [u64; 4] = |i| f(i)
