// Recursion past 150 nested calls (evaluate.MAX_DEPTH): the JIT guard counts them too.
@comptime
fn g(n: u64) -> u64 {
    if (n == 0) {
        return 0
    }
    return g(n - 1) + 1
}
const T: [u64; 4] = |i| g(i * 60)
