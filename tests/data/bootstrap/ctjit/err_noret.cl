// No return past n >= 3: the JIT guard fires at element 3, the interpreter gives the error.
@comptime
fn f(n: u64) -> u64 {
    if (n < 3) {
        return n
    }
}
const T: [u64; 5] = |i| f(i)
