// Contrôle de flux : while, for, break, continue, else if, &&, ||, !.
//
// - while (c) { ... } est testé d'abord : if (c) { do { ... } while (c) }. Le test d'entrée
//   coûte un cmp + jcc de plus, une fois ; la boucle garde son seul saut arrière.
// - for (init; c; pas) : init, puis comme un while dont le corps finit par le pas.
//   continue saute au pas (étiquette .L<f>_next), break après la boucle (.L<f>_end).
// - && et || s'arrêtent dès que le résultat est connu : un cmp + jcc par comparaison
//   évaluée. ! ne coûte rien : la comparaison est inversée à la compilation (De Morgan).
// - if (c) { break } est un seul saut conditionnel vers la sortie, pas un saut par-dessus
//   un jmp.
//
//   cpu-lang asm examples/flow.cl
//   cpu-lang sim examples/flow.cl

// premier indice où data[i] dépasse limit (n si aucun)
@data(n = 4096, limit = 1000000, data = uniform(0, 1000))
fn find(data: ptr, n: u64, limit: u64) -> u64 {
    var i: u64 = 0
    var x: u64
    while (i < n) {
        x = [data + i*8]
        if (x > limit) { break }
        i += 1
    }
    return i
}

// somme des valeurs dans [lo, hi], en sautant les multiples de 7 par continue
@data(n = 4096, lo = 100, hi = 900, data = uniform(0, 1000))
fn clipped(data: ptr, n: u64, lo: u64, hi: u64) -> u64 {
    var s: u64 = 0
    var i: u64
    var x: u64
    for (i = 0; i < n; i += 1) {
        x = [data + i*8]
        if (x < lo || x > hi) { continue }
        s += x
    }
    return s
}

// classe : 0 sous lo, 2 au-dessus de hi, 1 entre les deux
fn classify(x: u64, lo: u64, hi: u64) -> u64 {
    var r: u64 = 1
    if (x < lo) {
        r = 0
    } else if (!(x <= hi)) {
        r = 2
    }
    return r
}
