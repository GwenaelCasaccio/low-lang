// A break out of overflow(check) leaves the check on (Evaluator.block), up to the next mode.
@comptime
fn f(a: u64) -> u64 {
    var x: u64 = 0
    while (1 == 1) {
        overflow(check) {
            break
        }
    }
    x = x - a
    return x
}
const T: [u64; 4] = |i| f(i)
