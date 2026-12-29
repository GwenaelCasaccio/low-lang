// splat(k) of a constant into an integer vector (aarch64): the constant is a u64 (type_of or
// U64), loaded like any value (movz, movk; 0 is wzr), then dup into every lane (std.bitset:
// splat(1), splat(0)).

fn sums(p: ptr<u8>, n: u64) -> u64 for aarch64 {
    var ones: u8x16 = splat(1)
    var s: i32x4 = splat(0)
    var big: i64x2 = splat(81985529216486895)
    for (var i: u64 = 0; i + 16 <= n; i += 16) {
        unsafe {
            var a: u8x16 = p[i]
        }
        cnt a, a
        udot s, a, ones
    }
    var m: u64
    fmov m, s
    var b: u64
    fmov b, big
    return m + b
}
