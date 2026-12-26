// var s: S, une struct tenue par valeur (structvars.by_value) : un tableau [S; 1] du cadre, s.a lu et
// écrit en place (s[0].a), &s son adresse, @copy s = p[i] et p[i] = s par morceaux, s.d[i] d'un champ
// pointeur une chaîne (s[0].d chargé, puis [i]) ; des fonctions sans boucle (fields.promote : pas encore)

struct S {
    a: u64
    b: u32
    d: ptr<u64>
}

fn fill(p: ptr<S>, x: u64) {
    p[0].a = x
    p[0].b = 3
}

fn f(x: u64, q: ptr<u64>) -> u64 {
    var s: S
    s.d = q
    fill(&s, x)
    s.a = s.a + 1
    s.d[x & 3] = s.a
    return s.a + u64(s.b) + s.d[0]
}

fn g(ps: ptr<S>, x: u64) -> u64 {
    var t: S
    @copy
    t = ps[x & 1]
    t.b = u32(x)
    @copy
    ps[2] = t
    return t.a
}
