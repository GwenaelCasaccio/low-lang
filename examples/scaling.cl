// Le speedup d'un appel selon son nombre de threads (#203) : @data(t = scaling(1, 2, 4, 8)) fait
// varier t, cpu-lang scale co-simule (et mesure, --measure) chaque valeur et ajuste Amdahl et USL.
//
// spread : chaque itération calcule seule, sur sa case : le speedup suit t, moins le prix des
// spawns (l'un après l'autre). tally : chaque itération ajoute au même compteur par une atomique,
// la ligne passe d'un cœur à l'autre : le speedup tombe sous 1.
//
// cpu-lang scale examples/scaling.cl --measure (i7-1260P), cycles par appel :
//
//   spread, E-cores   t = 1      2          4        speedup à 4
//     simulé        2 250 607  1 227 055    802 185   2,81
//     mesuré        2 268 344  1 209 462    781 244   2,90   USL σ = 0,007, κ = 0,030
//   spread, P-cores
//     simulé        1 292 437    712 481    479 410   2,70
//     mesuré        1 275 823    708 671    753 638   1,69
//   tally, E-cores
//     simulé          191 881    197 756    287 549   0,67
//     mesuré          237 504    299 762    318 774   0,75
//
// Chaque spawn coûte ≈ 38 000 cycles, l'un après l'autre. Depuis #607, la co-simulation fait
// attendre chaque instruction que ses opérandes soient prêts : la chaîne imul + add de spread
// compte sa latence (644 072 cycles simulés avant, à un thread). Mesurés, 4 P-cores ne vont pas
// plus vite que 2 : la co-simulation ne l'explique pas.

import std.thread

@data(n = 4096, t = scaling(1, 2, 4))
@expect(scaling(4) >= 1.5)
fn spread(a: ptr<u64>, n: u64, t: u64) {
    parallel(threads = t) for (var i: u64 = 0; i < n; i += 1) {
        var x: u64 = i
        for (var k: u64 = 0; k < 96; k += 1) {
            x = x * 6364136223846793005 + 1442695040888963407
        }
        a[i] = x
    }
}

@data(n = 8192, t = scaling(1, 2, 4))
fn tally(c: ptr<u64>, n: u64, t: u64) {
    parallel(threads = t) for (var i: u64 = 0; i < n; i += 1) {
        atomic_add(c[0], 1)
    }
}

test "le compteur voit chaque itération" {
    var c: [u64; 8]
    c[0] = 0
    tally(&c[0], 1000, 4)
    assert(c[0] == 1000)
}
