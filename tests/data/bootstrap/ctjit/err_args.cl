// No return, the call shown with its arguments as received: a negative one too.
@comptime
fn f(n: u64, m: u64) -> u64 {
    if (n < m) {
        return n
    }
}
const T: [u64; 4] = |i| f(-1, i)
