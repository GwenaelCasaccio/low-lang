// A 64-bit element of a local array compared into a bool is read in place (cmp qword [rsp + k], 1),
// not loaded into a temporary first (#848).
fn f(p: u64, q: u64) -> u64 {
    var a: [u64; 8]
    var i: [i64; 4]
    a[4] = p
    i[1] = 0 - q
    var b: bool = a[4] <= 1
    var c: bool = i[1] > 5
    var d: bool = a[4] == p
    return u64(b) + u64(c) + u64(d)
}
