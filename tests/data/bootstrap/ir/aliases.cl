// aarch64, views.aliases : var d: ptr<T> = p lue comme une valeur, sans décalage, n'a pas de
// déclaration : d est p, le même registre
fn g(x: u64) -> u64 {
    return x + 1
}

fn f(p: ptr<u64>, n: u64) -> u64 {
    var d: ptr<u64> = p
    var s: u64 = g(u64(d))
    d[1] = s
    return u64(d) + n
}

fn f2(p: ptr<u32>, n: u64) -> u64 {
    var d: ptr<u32> = ptr<u32>(p)
    var e: ptr<u32> = d
    for (var i: u64 = 0; i < n; i += 1) {
        e[i] = u32(i)
    }
    return u64(e) - u64(d)
}

fn h3(q: ptr<u64>, v: u64) {
    q[0] = v
}

fn f3(p: ptr<u64>, n: u64) {
    if (n > 3) {
        var d: ptr<u64> = p
        h3(d, n)
        h3(p, u64(d))
    }
}
