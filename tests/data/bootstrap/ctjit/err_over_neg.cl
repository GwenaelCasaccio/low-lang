// overflow(check): a compound assignment below 0.
@comptime
fn f(a: u64) -> u64 {
    var x: u64 = 10
    overflow(check) {
        x -= a * 4
    }
    return x
}
const T: [u64; 4] = |i| f(i)
