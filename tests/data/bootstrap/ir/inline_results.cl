// @inline d'une fonction -> (u64, u64) : q, r = f(x) copié, chaque return (a, b) une affectation par
// valeur dans l'ordre (inline._received), un échange r, q = sw(q, r)

@inline
fn dm(a: u64, b: u64) -> (u64, u64) {
    if (b == 0) {
        return (0, a)
    }
    return (a / b, a % b)
}

@inline
fn sw(a: u64, b: u64) -> (u64, u64) {
    return (b, a + 1)
}

fn use(x: u64, y: u64) -> u64 {
    var q: u64 = 0
    var r: u64 = 0
    q, r = dm(x, y)
    q, r = sw(q, r)
    r, q = sw(q, r)
    return q + r
}
