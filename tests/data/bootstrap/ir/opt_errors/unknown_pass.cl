// une passe inconnue est une erreur, essayée ou non (opt._Runner.one) : frob, try(frob(v)), try(v)
// (try ne renomme pas ses arguments : v est une passe) et try(try(...))

struct S {
    a: u64
    b: u64
}

@opt(frob(v))
fn f1(n: u64) -> u64 {
    var v: S
    v.a = n
    return v.a
}

@opt(try(frob(v)), sroa(v))
fn f2(n: u64) -> u64 {
    var v: S
    v.a = n
    return v.a
}

@opt(try(v))
fn f3(n: u64) -> u64 {
    var v: S
    v.a = n
    return v.a
}

@opt(try(try(sroa(v))))
fn f4(n: u64) -> u64 {
    var v: S
    v.a = n
    return v.a
}
