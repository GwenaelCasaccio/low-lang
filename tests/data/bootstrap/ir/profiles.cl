// @branch on a comparison (taken, pattern), signed comparisons, a signed and an unsigned variable
// compared (a warning: the comparison is signed)
fn f(a: u64, n: u64) -> u64 {
    var s: u64 = 0
    for (var i: u64 = 0; signed i < n; i += 1) {
        @branch(taken = 30%)
        if (i > a) {
            s += i
        }
        @branch(pattern = "TTN")
        if (!(signed s >= 100)) {
            s += 1
        }
    }
    return s
}

fn g(a: i64, b: u64) -> u64 {
    if (a < b) {
        return 1
    }
    return 0
}
