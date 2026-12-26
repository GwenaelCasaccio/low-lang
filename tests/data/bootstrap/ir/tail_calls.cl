// return tail g(x) : les arguments comme pour un appel, puis jmp g (aarch64 : b g) au lieu de call g, tail=1 et
// les registres de ses arguments ; l'épilogue devant (add rsp, les pop des callee-saved) ; sans
// résultat ; sous un if, dans une boucle, après un bool ; aucun cadre pour une fonction dont les seuls
// appels sont des return tail, un cadre si des variables y sont en mémoire.

fn work(p: ptr<u8>, x: u64, n: u64) {
    p[0] = u8(x + n)
}

fn other(a: u64, b: u64) -> u64 {
    return a * b
}

fn g(x: u64) -> u64 {
    return x + 1
}

fn front(p: ptr<u8>, x: u64, n: u64) {
    var y: u64 = x * 3
    return tail work(p, y, n * 2)
}

fn pick(a: u64, b: u64) -> u64 {
    var c: bool = a > b
    if (c) {
        return tail other(b, a)
    }
    for (var i: u64 = 0; i < b; i += 1) {
        if (i == a) {
            return tail other(i, b)
        }
    }
    return tail other(a + 1, b)
}

fn framed(a: u64, b: u64) -> u64 {
    var k: u64 = g(a)
    var m: u64 = g(k + b)
    return tail other(k, m + b)
}

fn six(a0: u64, a1: u64, a2: u64, a3: u64, a4: u64, a5: u64) -> u64 {
    var v0: u64 = a2 & a4
    if (a5 == a0) {
        return tail framed(a2 * a5 ^ 100, v0 | a3)
    }
    return tail pick(a1 - a3, a0 ^ a4)
}

fn main(p: ptr<u8>, n: u64) -> u64 {
    front(p, n, 4)
    var r: u64 = six(n, 1, 2, 3, 4, 5)
    return tail pick(n, r)
}
