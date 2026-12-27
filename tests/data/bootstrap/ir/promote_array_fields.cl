// temps.n promu même quand la struct a des champs tableau (temps.names[j] : un élément, aucun autre champ)
struct T {
    n: u64
    names: [u64; 8]
    kinds: [u64; 8]
}

fn lazy(c: u64, t: ptr<T>) -> u64 {
    t[0].names[t[0].n] = c
    t[0].kinds[t[0].n] = c + 1
    t[0].n += 1
    return c * 2
}

fn add(a: u64, b: u64, c: u64) -> u64 {
    return a + b + c
}

fn flagged(c: u64, body: ptr<u64>, decls: ptr<u64>) -> u64 {
    var temps: T
    temps.n = 0
    body[0] = lazy(c, &temps)
    decls[0] = 1
    for (var j: u64 = 0; j < temps.n; j += 1) {
        decls[0] = add(decls[0], temps.names[j], temps.kinds[j])
    }
    return decls[0]
}
