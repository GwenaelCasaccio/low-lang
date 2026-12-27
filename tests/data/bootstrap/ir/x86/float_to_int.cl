// Float to integer conversions (x86-64): truncated toward zero, vcvttsd2si / vcvttss2si into
// the 64-bit register, then movzx / movsx / movsxd for a narrower type; a computed value, an
// element p[i] or a literal (an f64 in .rodata) goes through an xmm temporary first.

fn a1(x: f64) -> u64 {
    return u64(x)
}

fn a2(x: f64, n: u64) -> u64 {
    var k: u64 = u64(x) + n
    return k
}

fn a3(x: f32, y: f32) -> i32 {
    var k: i32 = i32(x * y)
    return k
}

fn a4(p: ptr<f64>, i: u64) -> u8 {
    var k: u8 = u8(p[i])
    return k
}

fn l1(x: f64) -> i64 {
    var k: i16 = i16(1.5)
    var j: u64 = u64(0.125)
    return i64(k) + i64(j)
}
