// barrier(b[i], n) (#198) : les n threads se retrouvent ici avant de continuer.
//
// Deux mots : b[i] compte les arrivées, b[i + 1] est la génération. Chacun lit la génération,
// puis atomic_add(b[i], 1) ; le dernier remet b[i] à 0 et avance la génération (release), les
// autres attendent avec pause() qu'elle change. La ligne passe une fois par arrivée, puis une
// fois vers ceux qui attendent : le contrat barrier_cycles est simulé à N × (opération +
// transfert) + transfert, plus un pause : chaque arrivée attend le transfert entier de la
// précédente (une chaîne de latences), et ceux qui attendent voient la génération changer à leur
// pause suivant.
//
// Mesuré (i7-1260P, cpu-lang bench examples/barrier.cl), cycles :
//
//                                 simulé      mesuré    écart
//   pass_4, un passage, E-cores      634         664      −5 %
//   pass_4, un passage, P-cores      737         866     −15 %
//   meet_2, 2000 passages, E     502 707     631 141     −20 %
//   meet_4, 2000 passages, E   1 264 890   1 946 238     −35 %
//   meet_8, 2000 passages, E   3 662 867   4 468 693     −18 %
//   meet_2, 2000 passages, P     651 441     446 215     +46 %
//   meet_4, 2000 passages, P   1 298 570   1 735 935     −25 %
//
// La co-simulation (meet_N) fait payer la chaîne depuis #594 : la ligne sert une demande à la
// fois, et ceux qui attendent relisent leur copie invalidée à chaque arrivée (−70 % à 4 E-cores
// avant). Un transfert y coûte 100 cycles partout ; un banc de ping-pong en mesure ≈ 80 entre
// deux P-cores, ≈ 105 entre deux E-cores d'un module, ≈ 67 entre deux modules. 16 cœurs d'un
// même type n'existent pas sur un i7-1260P (8 E-cores, 4 P-cores).

import std.thread

// rounds passages de la barrière
fn meet(b: ptr<u64>, n: u64, rounds: u64) {
    for (var r: u64 = 0; r < rounds; r += 1) {
        barrier(b[0], n)
    }
}

// la même boucle sur 4 cœurs au même rythme : le coût d'un passage
@data(n = 1000, threads = 4, b = uniform(0, 0))
fn pass_4(b: ptr<u64>, n: u64) {
    var r: u64 = 0
    @expect(gracemont: barrier_cycles <= 700)    // 664 mesurés
    @expect(golden_cove: barrier_cycles <= 800)  // 866 mesurés
    do {
        barrier(b[0], 4)
        r += 1
    } while (r < n)
}

@data(n = 2000)
fn meet_2(b: ptr<u64>, n: u64) {
    b[0] = 0
    b[1] = 0
    scope {
        spawn(stack = 16384) meet(b, 2, n)
        spawn(stack = 16384) meet(b, 2, n)
    }
}

@data(n = 2000)
fn meet_4(b: ptr<u64>, n: u64) {
    b[0] = 0
    b[1] = 0
    scope {
        spawn(stack = 16384) meet(b, 4, n)
        spawn(stack = 16384) meet(b, 4, n)
        spawn(stack = 16384) meet(b, 4, n)
        spawn(stack = 16384) meet(b, 4, n)
    }
}

@data(n = 2000)
fn meet_8(b: ptr<u64>, n: u64) {
    b[0] = 0
    b[1] = 0
    scope {
        spawn(stack = 16384) meet(b, 8, n)
        spawn(stack = 16384) meet(b, 8, n)
        spawn(stack = 16384) meet(b, 8, n)
        spawn(stack = 16384) meet(b, 8, n)
        spawn(stack = 16384) meet(b, 8, n)
        spawn(stack = 16384) meet(b, 8, n)
        spawn(stack = 16384) meet(b, 8, n)
        spawn(stack = 16384) meet(b, 8, n)
    }
}

@data(n = 2000)
fn meet_16(b: ptr<u64>, n: u64) {
    b[0] = 0
    b[1] = 0
    scope {
        spawn(stack = 16384) meet(b, 16, n)
        spawn(stack = 16384) meet(b, 16, n)
        spawn(stack = 16384) meet(b, 16, n)
        spawn(stack = 16384) meet(b, 16, n)
        spawn(stack = 16384) meet(b, 16, n)
        spawn(stack = 16384) meet(b, 16, n)
        spawn(stack = 16384) meet(b, 16, n)
        spawn(stack = 16384) meet(b, 16, n)
        spawn(stack = 16384) meet(b, 16, n)
        spawn(stack = 16384) meet(b, 16, n)
        spawn(stack = 16384) meet(b, 16, n)
        spawn(stack = 16384) meet(b, 16, n)
        spawn(stack = 16384) meet(b, 16, n)
        spawn(stack = 16384) meet(b, 16, n)
        spawn(stack = 16384) meet(b, 16, n)
        spawn(stack = 16384) meet(b, 16, n)
    }
}

test "huit threads, 1000 passages : la génération avance de 1000" {
    var b: [u64; 8]
    meet_8(&b[0], 1000)
    assert(b[0] == 0)
    assert(b[1] == 1000)
}
