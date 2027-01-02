// ir.cl --validate (#931) : une passe sur des vecteurs, pas encore suivis (P7b) : ir.cl s'arrête
// (code 3), jamais un autre verdict.

fn mul(a: f32x8, b: f32x8) -> f32x8 {
    return a * b
}

@opt(inline(mul))
fn mix(a: f32x8, b: f32x8) -> f32x8 {
    var x: f32x8 = mul(a, b)
    return x
}
