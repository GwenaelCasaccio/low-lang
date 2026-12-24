fn f(a: u64, b: u64) -> u64 {
    while (a < 3 || b > 9) {
        a += 1
    }
    if (a + 1 < b) {
        return 1
    }
    return a
}

fn nested(a: u64, b: u64) -> u64 {
    while (a < 3 || b > 9 && !(a == b)) {
        a += 1
        if (a == 7) {
            continue
        }
        b -= 1
    }
    var i: u64 = 0
    while (i < a && (b == 0 || i != 5)) {
        i += 2
        while (i > 100 || a < i) {
            i -= 1
        }
    }
    return a + b + i
}
