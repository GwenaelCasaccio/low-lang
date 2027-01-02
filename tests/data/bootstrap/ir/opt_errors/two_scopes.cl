// deux portées refusées, dans deux fonctions : les deux erreurs, dans l'ordre des fonctions (les
// appelées d'abord), la portée d'entre elles transformée quand même
struct S {
    a: u64
}

fn f(p: ptr<u64>, n: u64) -> u64 {
    var s: u64 = 0
    @opt(licm)
    for (var i: u64 = 0; i < n; i += 1) {
        s += p[i]
    }
    return s + g(n)
}

@opt(sroa(n))
fn g(n: u64) -> u64 {
    var v: S
    v.a = n
    return v.a
}

fn h(p: ptr<u64>, n: u64) -> u64 {
    var s: u64 = 0
    @opt(licm, require(zen5: cycles_per_iter <= 2.5, neoverse_n2: spills_per_iter))
    for (var i: u64 = 0; i < n; i += 1) {
        s += p[i] * (n + 1)
    }
    return s
}
