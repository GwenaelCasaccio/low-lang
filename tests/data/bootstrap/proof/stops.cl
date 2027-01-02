// ir.cl --validate (#931) : une passe sur le résultat d'une fonction externe. Python la dit
// « non vérifiée » avec le texte de l'appel, qu'ir.cl n'écrit pas encore : ir.cl s'arrête (code 3),
// jamais un autre verdict.

extern fn labs(x: i64) -> i64

fn away(a: i64) -> i64 {
    var t: i64 = labs(a)
    return t
}

@opt(inline(away))
fn mix(a: i64) -> i64 {
    var x: i64 = away(a)
    return x + 1
}
