// Les entiers étroits et signés sur aarch64 : extensions (sxtb, uxth, mov w),
// décalages en registres w, divisions signées, comparaisons signées, conversions.
fn narrow(a: u8, b: i16, c: u32) -> i32 {
    var x: u8 = a + 200
    var y: i16 = b * 3 - 7
    var z: u32 = c << 5
    var w: i32 = i32(x) + i32(y) - i32(z >> 3)
    if (y < -5) {
        w = w >> 2
    }
    return w
}

fn divides(a: i64, b: i32, c: u16, d: u32) -> i64 {
    var q: i64 = a / 7 + a % -3 + a / 8 - a % 16
    var r: i32 = b / 10 + b % 7 + b / -1 + b / 1
    var s: u16 = c / 10 + c % 6
    var t: u32 = d / 1000 + d % 7
    var u: i64 = a / i64(b) + a % 5
    return q + i64(r) + i64(s) + i64(t) + u
}

fn turns(x: u32, k: u32) -> u32 {
    var a: u32 = (x << 7) | (x >> 25)
    var b: u32 = (x << (k & 31)) | (x >> ((32 - k) & 31))
    return a ^ b
}

fn shifts(a: i8, b: u16, n: u64) -> i64 {
    var x: i8 = a >> 3
    var y: u16 = b << u16(n)
    var z: i64 = i64(a) >> n
    while (x > -2 && y != 0) {
        x -= 1
        y = y >> 1
    }
    return i64(x) + i64(y) + z
}

fn calls(a: u8, b: i32) -> u16 {
    var r: i32 = narrow(a, i16(b), u32(b)) + 1
    var s: u16 = u16(r) + u16(turns(u32(a), 3))
    return s
}
