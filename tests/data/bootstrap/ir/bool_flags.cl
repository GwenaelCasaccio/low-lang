// b = x < y : cmp puis setcc (x86, mis à zéro avant quand il ne lit pas b) ou cset (aarch64) ;
// boolflags.reuse ensuite : un bool que lit un test juste après, sans rien qui écrive les drapeaux
// entre, laisse sa condition au saut (jae, b.hs), et disparaît quand plus rien ne le lit
fn f(x: u64, y: u64) -> u64 {
    var b: bool = x < y
    if (b) {
        return 1
    }
    return 2
}

fn g(x: i64, y: u64) -> bool {
    var b: bool = x >= 5
    return b
}

fn h(p: ptr<u64>, x: u64) -> u64 {
    var b: bool = p[0] == x
    var r: u64 = 3
    if (b) {
        r = 9
    }
    x = 7
    if (b) {
        r += 1
    }
    return r
}

fn g2(x: u64) -> u64 {
    return x + 1
}

fn loopy(p: ptr<u64>, n: u64) -> u64 {
    var s: u64 = 0
    for (var i: u64 = 0; i < n; i += 1) {
        var big: bool = p[i] > 100
        if (big) {
            s += p[i]
        }
    }
    return s
}

fn across(x: u64, y: u64) -> u64 {
    var b: bool = x < y
    var t: u64 = g2(x)
    if (b) {
        return t
    }
    return 0
}

fn twice(x: i64, y: i64) -> u64 {
    var b: bool = x <= y
    var r: u64 = 0
    if (b) {
        r = 1
    }
    if (b) {
        r += 2
    }
    return r
}

fn neg(x: i64) -> u64 {
    var b: bool = 0 > x
    if (!b) {
        return 5
    }
    return 6
}

fn wloop(p: ptr<u64>) -> u64 {
    var k: u64 = 0
    var go: bool = 1
    while (go) {
        k += 1
        go = p[k] != 0
    }
    return k
}

fn flag(x: u64) -> bool {
    var b: bool = x == 3
    return b
}

fn user(x: u64) -> u64 {
    var b: bool = flag(x)
    var c: bool = x != 9
    if (c) {
        return 1
    }
    if (b) {
        return 2
    }
    return 3
}

// les côtés que cmp ne prend pas (un élément u8 ou ptr, une constante de 64 bits, deux éléments,
// x + 1) : rangés d'abord dans une variable __c (conditions.compared)
fn a1(p: ptr<u8>, x: u64) -> u64 {
    var b: bool = p[1] == x
    if (b) {
        return 1
    }
    return 0
}

fn a2(x: u64) -> u64 {
    var b: bool = x < 0x123456789
    if (b) {
        return 1
    }
    return 0
}

fn a3(p: ptr<ptr<u64>>, q: ptr<u64>) -> u64 {
    var b: bool = p[0] == q
    if (b) {
        return 1
    }
    return 0
}

fn a4(p: ptr<u64>, i: u64) -> u64 {
    var b: bool = p[i] < p[1]
    if (b) {
        return 1
    }
    return 0
}

fn a5(x: u64, y: u64) -> u64 {
    var b: bool = x + 1 < y
    if (b) {
        return 1
    }
    return 0
}
