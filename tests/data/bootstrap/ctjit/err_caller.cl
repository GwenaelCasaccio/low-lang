// An error after a call: the caller's line again, not the callee's.
@comptime
fn g(n: u64) -> u64 {
    var x: u64 = n
    return x
}
@comptime
fn f(n: u64) -> u64 {
    var a: u64 = g(n)
    var b: u64 = 0
    b = 7 / (a - 3)
    return b
}
const T: [u64; 4] = |i| f(i)
