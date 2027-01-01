// A division by zero in the step of a for: the line is the last statement the body ran.
@comptime
fn f(n: u64) -> u64 {
    var s: u64 = 0
    for (var i: u64 = 0; i < 3; i += 100 / (n - i - 1)) {
        if (i == 0) {
            s += 1
        }
    }
    return s
}
const T: [u64; 4] = |i| f(i + 1)
