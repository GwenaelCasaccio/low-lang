struct Pair { a: u64, b: ptr<u8> }

const BIG = 0xFFFFFFFFFFFFFFFF
const NEG = -5
global table: [u8; 16]

fn f(x: u64, s: slice<u8>, q: ptr<Pair>) -> (u64, u64) {
    var y: u64 = (x + 1) * 2
    var z: u64 = x >> 3 << 1 | x & 7 ^ 2
    var b: bool = x < y
    y >>= 2
    y <<= 1
    y %= 3
    if ((x + 1) < y) {
        y = 1
    } else if (x == 2 || !(y > 3 && s[0] != 'a')) {
        y = 2
    } else {
        y = 3
    }
    if (signed x < 0) { y = 4 }
    q[0].a = s[x..]
    var t: slice<u8> = s[..x]
    var u: slice<u8> = s[..]
    var c: u8 = q[1].b[2]
    var m: u64 = max(x, y) + min(1, 2) + u64(c) + i64(x)
    var p: ptr<u8> = ptr<u8>(x)
    var r: ptr<ptr<u8>> = ptr<ptr<u8>>(p)
    var (e: u64, g: u64) = f(x, s, q)
    e, g = f(1, s, q)
    return (x, y)
}

fn h(c: u8) -> bool {
    return !(c == 1)
}

fn k(n: u64) -> u64 {
    if (n > 1) {
        var v: u64 = 1
        return v
    }
    var v: u64 = 2
    for (var i: u64 = 0; i < n; i += 1) {
        v += i
    }
    for (var i: u64 = 0; i < n; i += 1) {
        v += i
    }
    while (v > 0) {
        v -= 1
        if (v == 3) { break }
        if (v == 4) { continue }
    }
    return
}
