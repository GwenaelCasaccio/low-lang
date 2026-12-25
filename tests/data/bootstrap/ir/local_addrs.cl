// &x d'une variable : x vit dans sa case du cadre (lea [rsp + k], add x29, #k), chaque lecture
// est un chargement ; un paramètre dont l'adresse est prise est copié dans sa case à l'entrée
fn put(p: ptr<u64>, v: u64) {
    p[0] = v
}

fn get32(p: ptr<u32>) -> u32 {
    return p[0]
}

fn local(x: u64) -> u64 {
    var a: u64 = x
    put(&a, 5)
    return a + x
}

fn param(x: u64) -> u64 {
    put(&x, 2)
    var b: u64 = 3
    var c: u64 = x + b
    put(&c, x)
    put(&b, c)
    return b + c
}

fn narrow(x: u32) -> u32 {
    var a: u32 = x
    var r: u32 = get32(&a)
    a += r
    return a
}

fn looped(n: u64) -> u64 {
    var s: u64 = 0
    for (var i: u64 = 0; i < n; i += 1) {
        put(&s, s + i)
    }
    return s
}
