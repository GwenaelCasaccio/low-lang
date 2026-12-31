// A division by zero at element 5: the JIT guard fires, the interpreter gives the error.
@comptime
fn d(n: u64) -> u64 {
    return 100 / (5 - n)
}
const T: [u64; 8] = |i| d(i)
