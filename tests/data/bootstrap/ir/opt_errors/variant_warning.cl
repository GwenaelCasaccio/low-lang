// l'avertissement de variants.select d'abord (cli._load), puis deux erreurs à la même ligne, dans
// l'ordre des passes, puis celui de l'abaissement

uarch golden_cove

struct S {
    a: u64
}

fn mix(x: u64) -> u64 for golden_cove {
    return x * 3
}

fn mix(x: u64) -> u64 {
    return x * 7
}

@opt(licm, sroa(q))
fn f(n: u64, a: i64) -> u64 {
    var v: S
    v.a = n
    if (a < n) {
        return mix(v.a)
    }
    return v.a
}
