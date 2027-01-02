// ir.cl --validate (#931) : une passe sur mulhi, pas encore suivi (P7c) : ir.cl s'arrête (code 3),
// jamais un autre verdict.

fn hi(a: u64, b: u64) -> u64 {
    var h: u64 = mulhi(a, b)
    return h
}

@opt(inline(hi))
fn mix(a: u64, b: u64) -> u64 {
    var x: u64 = hi(a, b)
    return x + 1
}
