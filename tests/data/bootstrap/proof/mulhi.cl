// ir.cl --validate (#931, P7c) : une passe sur mulhi, le produit sur 128 bits : prouvée comme Python.

fn hi(a: u64, b: u64) -> u64 {
    var h: u64 = mulhi(a, b)
    return h
}

@opt(inline(hi))
fn mix(a: u64, b: u64) -> u64 {
    var x: u64 = hi(a, b)
    return x + 1
}
