// exprs.usage : les lectures d'un alias (views.aliases) ne comptent pas pour sa racine
fn g(a: u64) -> u64 {
    return a + 1
}

fn put(q: ptr<u64>, v: u64) {
    q[0] = v
}

fn many(q: ptr<u64>, n: u64) -> u64 {
    var v0: u64 = g(n + 0)
    var v1: u64 = g(n + 1)
    var v2: u64 = g(n + 2)
    var v3: u64 = g(n + 3)
    var v4: u64 = g(n + 4)
    var v5: u64 = g(n + 5)
    var v6: u64 = g(n + 6)
    var v7: u64 = g(n + 7)
    var v8: u64 = g(n + 8)
    var v9: u64 = g(n + 9)
    var v10: u64 = g(n + 10)
    var v11: u64 = g(n + 11)
    var keep: ptr<u64> = q
    var s: u64 = g(1)
    s += v0 + g(v0)
    s += v1 + g(v1)
    s += v2 + g(v2)
    s += v3 + g(v3)
    s += v4 + g(v4)
    s += v5 + g(v5)
    s += v6 + g(v6)
    s += v7 + g(v7)
    s += v8 + g(v8)
    s += v9 + g(v9)
    s += v10 + g(v10)
    s += v11 + g(v11)
    var w: ptr<u64> = keep
    put(w, s)
    put(w, s + 1)
    put(w, s + 2)
    s += g(s)
    return s + keep[0]
}
