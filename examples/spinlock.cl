// lock(m[i]) @spin(N) { ... } (#195) : un verrou qui tourne N fois (pause, puis un load qui
// attend 0) avant de s'endormir sur le futex. 0 libre, 1 pris, 2 pris avec quelqu'un qui dort ;
// la sortie rend 0 et ne réveille (wake) que s'il y avait 2. N est écrit : aucune heuristique ne
// le choisit à ta place.
//
// Trois threads × 5000 prises (i7-1260P, cycles par appel, médianes ; un pause coûte ses cycles
// mesurés depuis #196 ; une demande de ligne atteint son détenteur un demi-transfert plus tard
// depuis #594) :
//
//                              simulé      mesuré    écart   (avant #594)
//   three, @spin(100), P      2 322 167   2 320 025    +0 %    −50 %
//   three, @spin(100), E      3 140 560   2 806 454   +12 %     +4 %
//   three_sleep, @spin(0), P  2 529 183   2 109 710   +20 %     −9 %
//   three_sleep, @spin(0), E  2 664 922   2 148 056   +24 %    −71 %
//
// Le thread qui rend le verrou le reprend presque toujours, la ligne encore dans son cache : sur
// la machine, 3 à 10 % des prises seulement changent de thread (bench/coherence/pingpong.c),
// et dormir tout de suite ne coûte guère plus que tourner. La co-simulation le reprend plus
// souvent encore (moins de 1 % de changements) ; ce qui coûte, c'est la ligne du verrou que
// ceux qui attendent relisent à chaque sortie.

import std.thread

// n prises du verrou par thread, une addition dans chaque section
fn bump(m: ptr<u64>, c: ptr<u64>, n: u64) {
    for (var i: u64 = 0; i < n; i += 1) {
        lock(m[0]) @spin(100) {
            c[0] += 1
        }
    }
}

// sans tourner : on dort dès que le verrou est pris
fn bump_sleep(m: ptr<u64>, c: ptr<u64>, n: u64) {
    for (var i: u64 = 0; i < n; i += 1) {
        lock(m[0]) @spin(0) {
            c[0] += 1
        }
    }
}

@data(n = 5000)
fn three(m: ptr<u64>, c: ptr<u64>, n: u64) {
    m[0] = 0
    c[0] = 0
    scope {
        spawn(stack = 16384) bump(m, c, n)
        spawn(stack = 16384) bump(m, &c[0], n)
        spawn(stack = 16384) bump(m, &c[0], n)
    }
}

@data(n = 5000)
fn three_sleep(m: ptr<u64>, c: ptr<u64>, n: u64) {
    m[0] = 0
    c[0] = 0
    scope {
        spawn(stack = 16384) bump_sleep(m, c, n)
        spawn(stack = 16384) bump_sleep(m, &c[0], n)
        spawn(stack = 16384) bump_sleep(m, &c[0], n)
    }
}

test "trois threads, aucune addition perdue" {
    var m: [u64; 8]
    var c: [u64; 8]
    three(&m[0], &c[0], 20000)
    assert(c[0] == 60000)
    assert(m[0] == 0)
    three_sleep(&m[0], &c[0], 20000)
    assert(c[0] == 60000)
    assert(m[0] == 0)
}
