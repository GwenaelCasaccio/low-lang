// Exactly 150 nested calls at the last element: allowed, by the JIT and the interpreter alike.
@comptime
fn g(n: u64) -> u64 {
    if (n == 0) {
        return 0
    }
    return g(n - 1) + 2
}
const T: [u64; 4] = |i| g(i * 49 + 2)
