// More steps than the budget: the JIT guard fires at element 0, the interpreter gives the error.
@comptime
fn spin(n: u64) -> u64 {
    var x: u64 = 0
    while (x < 100000000) {
        x += 1
    }
    return x
}
const T: [u64; 2] = |i| spin(i)
