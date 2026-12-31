// An element compared in a condition is read in place against a name or a constant, but loaded
// first against any other expression as written, even u64(p0) of a u64 (#870).
global t_u64: [u64; 8] = [0, 13, 4, 4, 1, 3, 0, 2]

fn f(p0: u64, p1: i64) -> u64 {
    var r: u64 = 0
    if (t_u64[(p0 & 7)] <= u64(p0)) {
        r += 1
    }
    if (u64(p1) > t_u64[p0 & 3]) {
        r += 2
    }
    if (t_u64[(p0 & 7)] <= p0) {
        r += 4
    }
    return r
}
