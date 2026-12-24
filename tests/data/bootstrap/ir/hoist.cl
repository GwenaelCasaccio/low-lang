fn g(a: u64) -> u64 {
    return a + 1
}

fn h(a: u64, b: u64) -> u64 {
    return a * b
}

fn nested(x: u64) -> u64 {
    var y: u64 = g(g(x)) + 1
    y += g(y)
    y = h(g(x), y) - h(y, 2)
    g(h(x, y))
    return g(y) + x
}

fn conds(x: u64, n: u64) -> u64 {
    var s: u64 = 0
    if (g(x) == 3) {
        s = 1
    }
    while (s < g(n)) {
        s += 1
    }
    if (x < n && g(x) > 2) {
        s = 2
    }
    while (s < n && h(s, x) != 9) {
        s += 3
    }
    if (!(g(s) < 4 || x == 1)) {
        return h(s, s)
    }
    return s
}
