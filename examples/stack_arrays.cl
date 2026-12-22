// Tableaux locaux de taille dynamique (#373) : `var buf: [T; n] on stack @max(N)` prend n éléments
// sur la pile à l'exécution, et les rend au retour. C'est l'arène la plus rapide : un sub rsp,
// la mémoire chaude en L1, rien à libérer.
//
// - n > N va au piège (ud2 / brk) : la pile ne dépasse jamais ce que N promet, et l'analyse de
//   pile des threads (spawn(stack = ...)) compte N éléments.
// - la fonction garde un pointeur de cadre : rbp sur x86-64 (pris pour toute la fonction, plus de
//   zone rouge), x29 sur aarch64 (déjà là). `cpu-lang check` le dit.
// - pas dans une boucle (chaque tour en prendrait plus), ni dans une fonction @inline, un gen fn,
//   un async fn, ni avec un return tail : refusé à la compilation.

// les chiffres de x en base b, du dernier au premier, dans un tampon pris sur la pile
fn digit_sum(x: u64, b: u64) -> u64 {
    var digits: [u8; 64] on stack @max(64)
    var n: u64 = 0
    var v: u64 = x
    do {
        digits[n] = u8(v % b)
        v = v / b
        n += 1
    } while (v != 0)
    var s: u64 = 0
    for (var i: u64 = 0; i < n; i += 1) {
        s += u64(digits[i])
    }
    return s
}

fn sum(p: ptr<u64>, n: u64) -> u64 {
    var s: u64 = 0
    for (var i: u64 = 0; i < n; i += 1) {
        s += p[i]
    }
    return s
}

// n carrés, sur la pile, passés à une autre fonction
@data(n = 200)
fn squares(n: u64) -> u64 {
    var sq: [u64; n] on stack @max(256)
    for (var i: u64 = 0; i < n; i += 1) {
        sq[i] = i * i
    }
    return sum(sq, n)
}

test "les chiffres" {
    assert(digit_sum(1234, 10) == 10)
    assert(digit_sum(255, 2) == 8)
    assert(digit_sum(0, 10) == 0)
}

test "des carrés sur la pile" {
    assert(squares(10) == 285)
    assert(squares(256) == 5559680)
    assert(squares(0) == 0)
}
