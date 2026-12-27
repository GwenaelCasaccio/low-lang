// select(c, x, y) (conditions.select) : le reste calculé avant, les deux valeurs ; x86 cmp, mov,
// cmov (la condition contraire quand x est déjà t ou une constante), aarch64 cmp, csel ; un
// select étroit déjà canonique (exprs.canonical) ; un bool c comparé à 0
fn f(a: u64, b: u64, c: u64) -> u64 {
    var r: u64 = select(a < b, c, a + 1)
    return r
}

fn g(a: u64, b: u64) -> u64 {
    return select(a == 3, b, 7)
}

fn h(x: bool, a: u64, b: u64) -> u64 {
    return select(x, a, b)
}

fn a1(p: ptr<u64>, n: u64, lim: u64) -> u64 {
    var s: u64 = 0
    for (var i: u64 = 0; i < n; i += 1) {
        s += select(p[i] > lim, lim, p[i])
    }
    return s
}

fn a2(x: i64, y: i64) -> i64 {
    var r: i64 = select(x < y, y - x, x - y)
    return r
}

fn a3(a: u64, b: u64) -> u64 {
    return select(a >= b, 1, 0)
}

fn a4(a: u64, b: u64, c: u64) -> u64 {
    var t: u64 = a
    t = select(b < c, t, c)
    return t + select(a == 0, b, c) * 2
}

fn a5(a: u32, b: u32) -> u32 {
    var m: u32 = select(a < b, a, b)
    return m
}

fn a6(a: u64, b: u64) -> u64 {
    if (select(a < b, a, b) > 10) {
        return 1
    }
    return 0
}

fn a7(a: u64) -> u64 {
    return select(a < 5000000000, a, 7)
}

fn a8(p: ptr<u8>, i: u64) -> u64 {
    return select(p[i] == 0, i, i + 1)
}
