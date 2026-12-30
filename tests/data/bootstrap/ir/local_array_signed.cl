// A narrow element of a local array compared into a bool is hoisted into a temporary of the
// element's type (i8: compared signed, cset gt on aarch64), not u64 (#859).
fn f(p: u64, q: u16) -> u64 {
    var a1: [i8; 4]
    var w: [u16; 4]
    a1[2] = i8(p)
    w[1] = q
    var b22: bool = a1[2] > (0 - 5)
    var b23: bool = w[1] < 7
    return u64(b22) + u64(b23)
}
