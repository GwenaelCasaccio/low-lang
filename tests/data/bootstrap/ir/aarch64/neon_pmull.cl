// pmull (the low 64-bit lanes multiplied without carries, written `pmull d.1q, a.1d, b.1d`): with
// an all-ones multiplier, the prefix xor of a mask (std.json, the inside of the strings).
fn inside(quote: u64) -> u64 for aarch64 {
    var t0: u8x16
    var t1: u8x16
    var q: u64 = quote
    fmov t0, q
    cmeq t1, t1, t1
    pmull t0, t0, t1
    var r: u64
    fmov r, t0
    return r
}
