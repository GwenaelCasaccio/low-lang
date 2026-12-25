// des éléments pointeurs (n[0].next, q[2] d'un ptr<ptr<u8>>) lus et écrits ; p[i].next[j].x : le pointeur
// de chaque maillon chargé d'abord dans sa variable (_Hoister.chain), dans un test, en cible

struct N {
    v: u64
    next: ptr<N>
    data: ptr<u32>
}

fn f(n: ptr<N>, q: ptr<ptr<u8>>, i: u64) -> u64 {
    var a: u64 = n[0].next[1].v + n[i].data[i + 2]
    if (q[2][i] > 3 && n[0].next[0].next[2].v != 0) {
        a += 1
    }
    n[1].next[0].v = a
    return a + q[1][0]
}

fn g(n: ptr<N>, q: ptr<ptr<u8>>) -> u64 {
    var nx: ptr<N> = n[0].next
    var d: ptr<u32> = nx[0].data
    n[1].next = nx
    var s: ptr<u8> = q[2]
    q[3] = s
    return nx[0].v + d[1] + s[0]
}
