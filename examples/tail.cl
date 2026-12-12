// return tail f(x) : l'appel est le dernier acte de la fonction, écrit et vérifié comme tel.
// Vers elle-même, la fonction devient une boucle : les paramètres reçoivent leurs nouvelles
// valeurs (toutes calculées sur les anciennes), puis l'itération suivante. Ni call, ni ret, ni
// pile qui grandit ; une boucle que le simulateur mesure, ses @expect placés avant fn.
//
//   cpu-lang sim examples/tail.cl
//   cpu-lang asm examples/tail.cl

target x86_64
uarch golden_cove

// le cas de base en @cold : hors de la boucle, un seul saut pris par itération (le retour)
@expect(cycles_per_iter <= 1.1)
@data(n = 100000)
fn sum_to(n: u64, acc: u64) -> u64 {
    @cold
    if (n == 0) {
        return acc
    }
    return tail sum_to(n - 1, acc + n)
}

// (a, b) = (b, a % b) : chacun lu par l'autre, l'un passe par une variable
@data(a = 1836311903, b = 1134903170)
fn gcd(a: u64, b: u64) -> u64 {
    if (b == 0) {
        return a
    }
    return tail gcd(b, a % b)
}

// trois paramètres : b et a + b avant a
@data(n = 90)
fn fib(n: u64, a: u64, b: u64) -> u64 {
    if (n == 0) {
        return a
    }
    return tail fib(n - 1, b, a + b)
}

// sans résultat : la fin du corps quitte la fonction
@data(n = 1000)
fn fill(p: ptr<u64>, n: u64, v: u64) {
    if (n == 0) {
        return
    }
    p[0] = v
    return tail fill(p + 8, n - 1, v + 1)
}

test "les appels terminaux" {
    assert(sum_to(3000000, 0) == 4500001500000)  // 3 millions d'appels : la pile n'aurait pas tenu
    assert(gcd(1071, 462) == 21)
    assert(fib(10, 0, 1) == 55)
    assert(fib(90, 0, 1) == 2880067194370816120)
    var a: [u64; 4]
    fill(a, 4, 7)
    assert(a[0] == 7)
    assert(a[3] == 10)
}
