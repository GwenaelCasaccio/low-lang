// Integer vector arithmetic on x86-64 (exprs.vec_binop in integer lanes): vpaddq / vpaddd / vpaddb,
// vpsub, vpand / vpor / vpxor, vpmulld, vpslld / vpsrlq of a constant, v op= e; hsum of an i32x8 /
// i64x4 into a general register (vextracti128, vpshufd, vmovd / vmovq).

fn f(a: ptr<u32>, b: ptr<i32>, i: u64) -> u32 {
    var v: i32x8 = a[i]
    var w: i32x8 = b[i + 8]
    v = (v + w * a[i]) << 3
    w ^= v & b[i]
    a[i] = w
    var s: u32 = hsum(v)
    return s
}

fn g(a: ptr<i64>, i: u64) -> u64 {
    var v: i64x4 = a[i]
    v -= (v | a[i + 4]) >> 7
    var s: u64 = hsum(v)
    return s
}

fn h(a: ptr<u8>, b: ptr<u8>, i: u64) {
    var v: u8x32 = a[i]
    v += b[i] - v
    a[i] = v
}
