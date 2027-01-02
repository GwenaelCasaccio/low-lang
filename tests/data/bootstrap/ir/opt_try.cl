// un try mal écrit : refusé comme une passe essayée, « une seule passe à essayer, try(sroa(v)) »
// (opt._Runner.one), la portée telle quelle ; deux passes, une limite, ou rien entre parenthèses

struct S {
    a: u64
    b: u64
}

@opt(try(sroa(v), licm))
fn two(n: u64) -> u64 {
    var v: S
    v.a = n
    return v.a
}

@opt(try(sroa(v), depth <= 3), sroa(v))
fn limited(n: u64) -> u64 {
    var v: S
    v.a = n
    return v.a
}

@opt(try)
fn bare(n: u64) -> u64 {
    var v: S
    v.a = n
    return v.a
}
