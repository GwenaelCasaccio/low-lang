// A continue outside a loop.
@comptime
fn f(n: u64) -> u64 {
    if (n == 1) {
        continue
    }
    return n
}
const T: [u64; 4] = |i| f(i)
