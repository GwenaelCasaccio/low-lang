fn add(a: u64, b: u64) -> u64 {
    return a + b
}

fn twice(x: u64) -> u64 {
    var y: u64 = add(x, x)
    var z: u64 = add(y, 1)
    return z + y
}

fn loop(n: u64) -> u64 {
    var s: u64 = 0
    var i: u64 = 0
    while (i < n) {
        s = add(s, i)
        i += 1
    }
    return s
}

fn sub2(a: u64, b: u64) -> u64 {
    return a - b
}

fn swap(a: u64, b: u64) -> u64 {
    return sub2(b, a)
}

fn rot(a: u64, b: u64, c: u64) -> u64 {
    var r: u64 = mix(c, a, b)
    return r
}

fn mix(a: u64, b: u64, c: u64) -> u64 {
    return a * 3 + b * 5 + c
}

fn noop(x: u64) {
    return
}

fn side(x: u64) -> u64 {
    noop(x)
    noop(x + 1)
    return x
}

fn exprs(x: u64, y: u64) -> u64 {
    var a: u64 = mix(x + 1, y * 2, 0x123456789)
    var b: u64 = mix(a, a, a)
    return a + b + x
}

fn fact(n: u64) -> u64 {
    if (n < 2) {
        return 1
    }
    var m: u64 = fact(n - 1)
    return m * n
}

fn many(a: u64, b: u64, c: u64, d: u64) -> u64 {
    var s: u64 = 0
    var i: u64 = 0
    var t: u64 = a + b
    var u: u64 = c + d
    while (i < a) {
        s = mix(s, i, t)
        t = sub2(t, u)
        i += 1
    }
    return s + t + u + b + c + d
}

fn f0(p0: u64, p1: u64) -> u64 {
    var v0_0: u64 = p0
    var v0_1: u64 = p0
    while (v0_1 == v0_1) {
        var v0_2: u64 = f0(p1 * v0_0 & p0 - p1, (v0_0 + v0_1) - v0_1)
        if (v0_2 < 8 || v0_2 <= p1) {
            continue
        }
    }
    return p0
}

fn f1(p0: u64, p1: u64, p2: u64, p3: u64, p4: u64) -> u64 {
    p1 = f0((p3 - p3) * p2, p4 | (p3 + p0))
    p4 = f0(1, p2 - p0 * 1000 + p2)
    p0 = f0((p3 >> 11 | p1 | p0), ((p0 >> 36) ^ 16 >> 1))
    if (p2 > 4294967295) {
        return 1000
    }
    return p3 + p2 << p0 << 25
}

fn f2(p0: u64, p1: u64, p2: u64, p3: u64, p4: u64, p5: u64) -> u64 {
    var v2_0: u64 = f2(1000 * p1 << 37, (255 & p4) * p4, p2 << 9 ^ p2, p4, (2 * p4 >> 31), 0)
    var v2_1: u64 = p1 ^ (v2_0 | v2_0)
    return p0 * (8 | p0 * p5)
}

fn f3(p0: u64, p1: u64, p2: u64, p3: u64, p4: u64, p5: u64) -> u64 {
    var v3_0: u64 = (p5 + 1099511627776) >> 32 << 17
    return (p4 ^ 4294967295) | p3 - p2 & (1099511627776 * p4) - p5 * p2
}

