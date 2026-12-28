// Integer vector arithmetic on aarch64 (aarch64.vec_value in integer lanes): add / sub / mul .4s .2d
// .16b, and / orr / eor in .16b, mla, shl / ushr of a constant; hsum into a general register
// (addv s / addp d, then fmov).

fn f(a: ptr<u32>, b: ptr<i32>, i: u64) -> u32 {
    var v: i32x4 = a[i]
    var w: i32x4 = b[i + 4]
    v = (v + w * a[i]) << 3
    w ^= v & b[i]
    a[i] = w
    var s: u32 = hsum(v)
    return s
}

fn g(a: ptr<i64>, i: u64) -> u64 {
    var v: i64x2 = a[i]
    v -= (v | a[i + 2]) >> 7
    var s: u64 = hsum(v)
    return s
}

fn h(a: ptr<u8>, b: ptr<u8>, i: u64) {
    var v: u8x16 = a[i]
    v += b[i] - v
    a[i] = v
}
