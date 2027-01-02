// avertissements de l'abaissement (signé contre non signé) et deux erreurs de @opt : triés par ligne
// sur x86-64, les erreurs d'abord sur aarch64

struct S {
    a: u64
    b: u64
}

fn late(a: i64, b: u64) -> u64 {
    if (a < b) {
        return 1
    }
    return 0
}

@opt(sroa(n))
fn f(n: u64) -> u64 {
    var v: S
    v.a = n
    return v.a + late(1, n)
}

fn early(a: i64, b: u64) -> u64 {
    if (a > b) {
        return 1
    }
    return 2
}

@opt(frob)
fn k(n: u64) -> u64 {
    return n + early(2, n)
}
