// les @expect d'une boucle gardés quand slices.rewrite (une slice dans le fichier) ou l'inliner
// copient la fonction : la copie de la boucle reçoit la même liste

fn total(s: slice<u64>) -> u64 {
    var t: u64 = 0
    for (var i: u64 = 0; i < s.len; i += 1) {
        t += s[i]
    }
    return t
}

fn sum(p: ptr<u64>, n: u64) -> u64 {
    var s: u64 = 0
    var i: u64 = 0
    @expect(golden_cove: cycles_per_iter <= 1.2)
    @expect(gracemont: cycles_per_iter <= 2.9)
    while (i < n) {
        s += p[i]
        i += 1
    }
    return s
}

@inline
fn scale(p: ptr<u64>, n: u64, k: u64) {
    var i: u64 = 0
    @expect(cycles_per_iter <= 2)
    while (i < n) {
        p[i] = p[i] * k
        i += 1
    }
}

fn both(p: ptr<u64>, n: u64) -> u64 {
    scale(p, n, 3)
    return sum(p, n) + total(slice(p, n))
}
