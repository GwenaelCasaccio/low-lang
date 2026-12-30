// A 16-digit literal near 1e-302: its repr is checked like any other (normal, not subnormal).
fn f(x: f64) -> f64 {
    return x * 9.332636185032189e-302
}

fn g(x: f64) -> f64 {
    return x * 1.0000000000000002e-306
}
