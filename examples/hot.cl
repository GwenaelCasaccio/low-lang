// @hot(...) : des variables que l'allocateur n'évince jamais.
//
// L'allocateur classe les variables par leurs occurrences, chacune pesant 8^profondeur de
// boucle. Il ne sait pas quel chemin s'exécute : ici, le chemin rare (un if jamais vrai) nomme
// huit variables, trois fois chacune, et le chemin de chaque tour n'en nomme que quatre (hits,
// i, a, n). Comme le chemin rare appelle une fonction externe, tout ce qui vit à travers cet
// appel a besoin d'un des 6 registres préservés (rbx, rbp, r12 à r15). Le classement les donne
// au chemin rare : hits, i et a finissent en pile, et chaque tour relit et réécrit la pile.
//
// @hot(hits, i, a, n) les fait passer d'abord. C'est vérifié : si l'un d'eux ne peut pas
// rester en registre, la compilation échoue en disant pourquoi (comme
// @expect(in_register(...))). Sans @hot, l'allocation ne change pas.
//
// Mesuré sur un i7-1260P (cpu-lang bench examples/hot.cl --uarch all), en cycles par tour :
//   quiet       3,33 sur le P-core, 4,98 sur l'E-core (simulé 3,33 et 4,99)
//   quiet_hot   1,01 sur le P-core, 3,00 sur l'E-core (simulé 1 et 3)
//   quiet_cold  1,01 sur le P-core, 2,01 sur l'E-core (simulé 1 et 2)
// Sur l'E-core, quiet_hot fait deux sauts pris par tour (par-dessus le chemin rare, puis le
// retour de la boucle) : chaque grappe de décodeurs s'arrête à un saut pris. @cold met le chemin
// rare après la fonction : un seul saut pris par tour.
// Sur aarch64, les variables @hot prennent x19 à x28 avant les autres. Ces dix registres
// suffisent ici même sans @hot : v0, lue comme argument de labs puis remplacée par son résultat,
// ne vit pas à travers l'appel. Il faut une variable de plus au chemin rare pour évincer hits.
//
// @cold, devant le if, dit l'inverse : ce bloc est rare. Il est placé après le code de la
// fonction (le chemin de chaque tour continue tout droit), ses occurrences pèsent 64 fois
// moins, et son appel ne réserve plus de registre préservé : les variables qui vivent à
// travers lui restent où elles sont, et le bloc les sauve dans le cadre autour de l'appel,
// lui seul. Même gain que @hot, sans nommer de variable. Le simulateur prête au chemin qui ne
// saute plus par-dessus le bloc un avantage que la machine ne montre pas (1 et 1,2 simulés).

extern fn labs(x: i64) -> i64

@data(n = 4096, a = uniform(0, 1000))
fn quiet(a: ptr<u64>, n: u64) -> u64 {
    var v0: u64 = a[0]
    var v1: u64 = a[1]
    var v2: u64 = a[2]
    var v3: u64 = a[3]
    var v4: u64 = a[4]
    var v5: u64 = a[5]
    var v6: u64 = a[6]
    var v7: u64 = a[7]
    var hits: u64 = 0
    var i: u64 = 0
    @expect(golden_cove: cycles_per_iter >= 3)   // hits, i et a en pile
    do {
        hits += a[i]                    // le chemin de chaque tour
        if (a[i] == 7777) {             // le chemin rare : jamais avec ces données
            v0 = v0 + v1 + v2
            v1 = v1 + v2 + v3
            v2 = v2 + v3 + v4
            v3 = v3 + v4 + v5
            v4 = v4 + v5 + v6
            v5 = v5 + v6 + v7
            v6 = v6 + v7 + v0
            v7 = v7 + v0 + v1
            v0 = u64(labs(i64(v0)))     // un appel externe : il peut écrire tous les caller-saved
        }
        i += 1
    } while (i < n)
    return hits + v0 + v1 + v2 + v3 + v4 + v5 + v6 + v7
}

@data(n = 4096, a = uniform(0, 1000))
@hot(hits, i, a, n)
fn quiet_hot(a: ptr<u64>, n: u64) -> u64 {
    var v0: u64 = a[0]
    var v1: u64 = a[1]
    var v2: u64 = a[2]
    var v3: u64 = a[3]
    var v4: u64 = a[4]
    var v5: u64 = a[5]
    var v6: u64 = a[6]
    var v7: u64 = a[7]
    var hits: u64 = 0
    var i: u64 = 0
    @expect(in_register(hits, i))
    @expect(cycles_per_iter <= 3)
    do {
        hits += a[i]                    // le chemin de chaque tour
        if (a[i] == 7777) {             // le chemin rare : jamais avec ces données
            v0 = v0 + v1 + v2
            v1 = v1 + v2 + v3
            v2 = v2 + v3 + v4
            v3 = v3 + v4 + v5
            v4 = v4 + v5 + v6
            v5 = v5 + v6 + v7
            v6 = v6 + v7 + v0
            v7 = v7 + v0 + v1
            v0 = u64(labs(i64(v0)))     // un appel externe : il peut écrire tous les caller-saved
        }
        i += 1
    } while (i < n)
    return hits + v0 + v1 + v2 + v3 + v4 + v5 + v6 + v7
}

@data(n = 4096, a = uniform(0, 1000))
fn quiet_cold(a: ptr<u64>, n: u64) -> u64 {
    var v0: u64 = a[0]
    var v1: u64 = a[1]
    var v2: u64 = a[2]
    var v3: u64 = a[3]
    var v4: u64 = a[4]
    var v5: u64 = a[5]
    var v6: u64 = a[6]
    var v7: u64 = a[7]
    var hits: u64 = 0
    var i: u64 = 0
    @expect(in_register(hits, i, a))
    @expect(cycles_per_iter <= 2.5)
    do {
        hits += a[i]                    // le chemin de chaque tour
        @cold                           // le chemin rare, dit tel : placé après la fonction
        if (a[i] == 7777) {
            v0 = v0 + v1 + v2
            v1 = v1 + v2 + v3
            v2 = v2 + v3 + v4
            v3 = v3 + v4 + v5
            v4 = v4 + v5 + v6
            v5 = v5 + v6 + v7
            v6 = v6 + v7 + v0
            v7 = v7 + v0 + v1
            v0 = u64(labs(i64(v0)))     // un appel externe : il peut écrire tous les caller-saved
        }
        i += 1
    } while (i < n)
    return hits + v0 + v1 + v2 + v3 + v4 + v5 + v6 + v7
}

test "le chemin rare et le chemin chaud donnent le même résultat" {
    var a: [u64; 16]
    var k: u64 = 0
    while (k < 16) {
        a[k] = k
        k += 1
    }
    assert(quiet(a, 16) == quiet_hot(a, 16))
    assert(quiet(a, 16) == quiet_cold(a, 16))
    assert(quiet(a, 16) == 120 + 28)
    a[3] = 7777
    assert(quiet(a, 16) == quiet_hot(a, 16))
    assert(quiet(a, 16) == quiet_cold(a, 16))
}
