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
//     simulé          644 072    423 548    400 291   1,61   le dernier thread part à 58 % de l'appel
//     mesuré        2 268 344  1 209 462    781 244   2,90   USL σ = 0,007, κ = 0,030
//   spread, P-cores
//     simulé          520 227    326 123    286 076   1,82
//     mesuré        1 275 823    708 671    753 638   1,69
//   tally, E-cores
//     simulé          191 874    197 548    287 341   0,67
//     mesuré          237 504    299 762    318 774   0,75
//
// Chaque spawn coûte ≈ 38 000 cycles, l'un après l'autre. La co-simulation compte les instructions au
// débit, sans la latence de la chaîne imul + add (#607) : à un thread, 644 072 cycles simulés pour
// 2 268 344 mesurés, et un speedup simulé trop petit.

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
