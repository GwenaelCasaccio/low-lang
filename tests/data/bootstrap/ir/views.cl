// views.fold : un pointeur qui ne nomme qu'une place d'un autre (u64(p) + 16, &p[i], p), jamais
// écrit ensuite et lu seulement comme base d'accès, disparaît : e[k] devient T@p[octets] ; une vue
// d'une vue, un niveau à la fois ; aarch64 : seulement ce qui y coûte moins (_cheap), le reste
// garde son registre (views.aliases pour p sans décalage)
fn f1(p: ptr<u64>, n: u64) -> u64 {
    var e: ptr<u32> = ptr<u32>(u64(p) + 16)
    e[0] = 1
    e[2] = u32(n)
    return u64(e[1])
}

fn f2(p: ptr<u8>, n: u64) -> u64 {
    var e: ptr<u8> = ptr<u8>(u64(p) + n - 16)
    return u64(e[3])
}

fn f3(p: ptr<u64>, i: u64) -> u64 {
    var q: ptr<u64> = &p[i]
    var r: ptr<u64> = &q[2]
    return r[1] + q[0]
}

fn f4(p: ptr<u32>, n: u64) -> u64 {
    var q: ptr<u32> = &p[4]
    var s: u64 = 0
    for (var i: u64 = 0; i < n; i += 1) {
        s += u64(q[i])
    }
    return s
}

fn g5(x: ptr<u64>) -> u64 {
    return x[0]
}

fn f5(p: ptr<u64>, n: u64) -> u64 {
    var q: ptr<u64> = &p[n]
    var s: u64 = q[1]
    return s + g5(p)
}

fn f6(p: ptr<u64>, n: u64) -> u64 {
    var q: ptr<u64> = p
    q[n] = 3
    return q[0] + q[1]
}
