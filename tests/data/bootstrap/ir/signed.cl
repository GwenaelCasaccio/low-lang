// Les entiers signés et étroits, sur les deux cibles : divisions signées (idiv, cqo, par une
// constante), rotations par une variable (rol r, cl), conditions signées, une variable étroite en mémoire.
fn quotients(a: i64, b: i32, c: i16, d: i64) -> i64 {
    var q: i64 = a / -8 + a % 4 + a / 1000000007
    var r: i32 = b / 3 + b % -100 + b / 65536
    var s: i16 = c / 7 - c % 2
    var t: i64 = a / d + a % d
    var w: i32 = i32(c)
    var u: i32 = b / w
    return q + i64(r) + i64(s) + t + i64(u)
}

fn rotations(x: u64, k: u64, y: u32, n: u8) -> u64 {
    var a: u64 = (x << (k & 63)) | (x >> ((64 - k) & 63))
    var b: u64 = (a >> (k & 63)) | (a << ((64 - k) & 63))
    k = (x << (k & 63)) | (x >> ((64 - k) & 63))
    y = (y << (u32(n) & 31)) | (y >> ((32 - u32(n)) & 31))
    return a ^ b ^ k ^ u64(y)
}

fn compares(a: i8, b: i32, c: u16) -> i32 {
    var n: i32 = 0
    while (b > -1000 && n < 20) {
        if (a < -3 || i32(c) >= b) {
            n += 2
        }
        b -= 37
        n += 1
    }
    return n
}

fn crowded(a: u8, b: i16, c: u32, d: i64, e: u64, f: i8) -> i64 {
    var g: i32 = i32(a) * 3 - i32(b)
    var h: u16 = u16(c) + 7
    var i: i8 = f >> 2
    var j: u32 = c * 5 + u32(a)
    var k: i64 = d - 100
    var l: u64 = e ^ u64(c)
    var m: i16 = b + i16(i)
    var o: i32 = g + i32(m) - i32(h)
    var p: u8 = a | 1
    var q: i64 = k + i64(o) + i64(j) + i64(p) + i64(g) + i64(h) + i64(i)
    return q + i64(l) + i64(m) + i64(o)
}
