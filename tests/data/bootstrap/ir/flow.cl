fn loops(n: u64, m: u64) -> u64 {
    var s: u64 = 0
    var i: u64 = 0
    while (i < n) {
        if (i == m) {
            break
        }
        var j: u64 = 0
        while (j < i && j != 7) {
            j += 1
            if (j == 3) {
                continue
            }
            s += j
        }
        i += 1
    }
    return s
}

fn conds(a: u64, b: u64) -> u64 {
    if (a < 3 || b > 9) {
        return 1
    }
    if (!(a == b) && (a < b || b == 0)) {
        return 2
    }
    if (5 < a) {
        return a
    }
    var r: u64 = 0
    if (a != b) {
        r = a
    } else {
        r = b
        return r
    }
    return r
}

fn pressure(a: u64, b: u64, c: u64, d: u64) -> u64 {
    var x1: u64 = a + b
    var x2: u64 = b + c
    var x3: u64 = c + d
    var x4: u64 = d + a
    var x5: u64 = x1 * x2
    return x5 + x1 + x2 + x3 + x4 + a + b + c + d
}

fn kept(a: u64, b: u64, c: u64, d: u64) -> u64 {
    var x1: u64 = a + b
    var x2: u64 = x1 * c
    var x3: u64 = x2 ^ d
    var x4: u64 = x3 + a
    var x5: u64 = x4 | b
    var x6: u64 = x5 - c
    return x6 + d
}
