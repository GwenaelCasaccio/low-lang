// Written NEON instructions on vectors in registers (aarch64.raw): ushr (zeros shifted in), cnt
// (bits per byte), tbl (written `tbl d.16b, {a.16b}, m.16b`), ext (16 bytes of a then b, from
// byte n), udot (four byte products into each 32-bit lane), addp; std.utf8 uses ushr and tbl.

fn mix(p: ptr<u8>, q: ptr<u32>, n: u64) -> u64 for aarch64 {
    var s: u64 = 0
    var c7: u8 = 7
    var k: u8x16 = splat(c7)
    for (var i: u64 = 0; i + 16 <= n; i += 16) {
        unsafe {
            var a: u8x16 = p[i]
            var b: u8x16 = p[i + 16]
            var w: i32x4 = q[i]
        }
        var d: u8x16
        var e: i32x4
        ushr d, a, 4
        tbl d, k, d
        ext d, d, b, 3
        cnt d, d
        udot e, a, b
        addp e, e, w
        var m: u64
        shrn d, d, 4
        fmov m, d
        s = s + m
    }
    return s
}
