// A break outside a loop at element 2: the JIT guard fires, the interpreter gives the error.
@comptime
fn f(n: u64) -> u64 {
    if (n == 2) {
        break
    }
    return n
}
const T: [u64; 4] = |i| f(i)
