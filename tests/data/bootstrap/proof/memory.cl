// ir.cl --validate (#931, P5) : la mémoire, sans boucle : sroa d'une struct locale, cse de lectures
// par un pointeur, une struct en paramètre pointeur.

struct S {
    a: u64
    b: u64
    c: u32
}

@opt(sroa(p))
fn one(k: u64) -> u64 {
    var p: S
    p.c = u32(k)
    p.a = k + 1
    return u64(p.c) + p.a
}

@opt(cse)
fn two(q: ptr<u32>, i: u64) -> u32 {
    var x: u32 = q[i] * 3
    var y: u32 = q[i] * 3 + 1
    return x ^ y
}

@opt(sroa(t))
fn three(s: ptr<S>, a: u64) -> u64 {
    var t: S
    t.a = a
    t.b = s[0].b
    s[0].a = t.a + t.b
    return t.b
}
