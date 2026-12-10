// Deux pointeurs, une même mémoire.
//
// - shift : b est a décalé d'un élément (@data(b = a, b.offset = 8)). b[i] = a[i] + 1 écrit
//   donc a[i + 1], que le tour suivant relit : chaque load attend le store d'avant (transfert
//   store -> load, ~5 cycles), une chaîne par la mémoire que la borne de dépendances compte.
//   Golden Cove : 6 cycles simulés, 7.05 mesurés ; sans chevauchement : 1.
// - apart : les mêmes instructions, b dans son propre tampon. `b: ptr<u64> noalias` le
//   déclare ; un @data qui ferait se chevaucher a et b serait refusé.
// - Le processeur ne sait pas à l'avance qu'un load ne dépend pas d'un store plus ancien
//   dont l'adresse n'est pas encore calculée : il parie (prédicteur de dépendances mémoire).
//   Ici le pari « dépend » est juste à chaque tour.
//
//   cpu-lang sim examples/alias.cl -t 0
//   cpu-lang sim examples/alias.cl --target aarch64 -t 0

@data(n = 16384, a = uniform(0, 255), b = a, b.offset = 8)
fn shift(a: ptr<u64>, b: ptr<u64>, n: u64) {
    var i: u64 = 0
    @carries(i, memoire)                  // le tour passe aussi une valeur par la mémoire
    @expect(store_forwards_per_iter >= 0.9)
    @expect(bottleneck == dependances)
    while (i < n) {
        b[i] = a[i] + 1
        i += 1
    }
}

@data(n = 16384, a = uniform(0, 255), b = uniform(0, 255))
fn apart(a: ptr<u64>, b: ptr<u64> noalias, n: u64) {
    var i: u64 = 0
    @carries(i)
    @expect(store_forwards_per_iter == 0)
    @expect(cycles_per_iter <= 2)
    while (i < n) {
        b[i] = a[i] + 1
        i += 1
    }
}

// shift sans le chevauchement : b dans son propre tampon, mais à la même position dans sa page
// que a + 8. Chaque load a les mêmes 12 bits bas que le store du tour d'avant (aliasing 4K) :
// le processeur doit vérifier l'adresse complète. Mesuré : aucun coût visible (Golden Cove :
// 0.97 à 1.07 cycle, N2 : 1.26, comme apart), d'où aucune pénalité ajoutée dans la simulation.
@data(n = 16384, a = uniform(0, 255), b = uniform(0, 255), b.offset = 8)
fn page_apart(a: ptr<u64>, b: ptr<u64> noalias, n: u64) {
    var i: u64 = 0
    @expect(aliasing_4k_per_iter >= 0.9)
    @expect(store_forwards_per_iter == 0)
    @expect(cycles_per_iter <= 2)
    while (i < n) {
        b[i] = a[i] + 1
        i += 1
    }
}

fn fill(a: ptr<u64>, n: u64) {
    var i: u64 = 0
    while (i < n) {
        a[i] = i
        i += 1
    }
}

test "le décalage se propage" {
    var a: [u64; 8]
    fill(a, 8)
    shift(a, &a[1], 7)          // a[1] = a[0] + 1, a[2] = a[1] + 1... : 0, 1, 2, ..., 7
    assert(a[7] == 7)
    a[0] = 10
    shift(a, &a[1], 7)
    assert(a[7] == 17)
}
