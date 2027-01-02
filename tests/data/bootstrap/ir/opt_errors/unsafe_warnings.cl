// avertissements de unsafes (sema.front) autour d'une erreur de @opt : triés par ligne sur x86-64,
// devant l'erreur sur aarch64

@safety(ptr)

struct S {
    a: u64
    b: u64
}

fn g(p: ptr<u64>, i: u64) -> u64 {
    return p[i]
}

@opt(sroa(n))
fn f(n: u64) -> u64 {
    var v: S
    v.a = n
    return v.a
}

fn h(p: ptr<u64>, i: u64) -> u64 {
    return p[i + 1]
}
