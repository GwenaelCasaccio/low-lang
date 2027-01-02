// ir.cl --validate (#931) : une passe sur des flottants, pas encore suivis (P7) : ir.cl s'arrête
// (code 3), jamais un autre verdict.

fn mul(a: f64, b: f64) -> f64 {
    return a * b
}

@opt(inline(mul))
fn mix(a: f64, b: f64) -> f64 {
    var x: f64 = mul(a, b)
    return x + 1.0
}
