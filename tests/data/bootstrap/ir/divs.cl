fn d(a: u64, b: u64) -> u64 {
    var q: u64 = a / b
    var r: u64 = a % b
    return q + r
}

fn d2(a: u64, b: u64, c: u64) -> u64 {
    var q: u64 = a / 7
    q += b / c
    return q / 8 + c % 16
}

fn ops(a: u64, b: u64) -> u64 {
    a /= b
    a %= 10
    b /= 4
    return a + b
}

fn big(a: u64) -> u64 {
    var x: u64 = a / 3
    var y: u64 = a % 1000000007
    var z: u64 = a % 7
    var w: u64 = a / 18446744073709551615
    return x + y + z + w
}

fn conds(a: u64, b: u64) -> u64 {
    if (a / b > 3) {
        return 1
    }
    if (a < b && a / 8 == 2) {
        return 2
    }
    if (a < b && a / b == 2) {
        return 3
    }
    return 0
}

fn spilled_div(p0: u64, p1: u64) -> u64 {
    var a: u64 = p0 + 1
    var b: u64 = p1 + 2
    var c: u64 = p0 ^ p1
    var d: u64 = p0 | 3
    var e: u64 = p1 & 5
    var f: u64 = p0 - p1
    var g: u64 = p0 * 7
    var h: u64 = p1 * 9
    var i: u64 = a + b
    var j: u64 = c + d
    var q: u64 = a / b
    var r: u64 = c % d
    var s: u64 = e / 6
    var t: u64 = f % 1000000007
    var neg: u64 = g % (1 - 7)
    return q + r + s + t + a + b + c + d + e + f + g + h + i + j + neg
}

fn in_conds(a: u64, b: u64) -> u64 {
    var n: u64 = 0
    while (n < a / b && n % 3 != 2) {
        n += 1
    }
    if (a % 10 == 3 || b / 16 > 2) {
        n += a / (b | 1) + b % 7
    }
    return n
}
