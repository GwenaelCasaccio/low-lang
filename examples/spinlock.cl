// lock(m[i]) @spin(N) { ... } (#195) : un verrou qui tourne N fois (pause, puis un load qui
// attend 0) avant de s'endormir sur le futex. 0 libre, 1 pris, 2 pris avec quelqu'un qui dort ;
// la sortie rend 0 et ne réveille (wake) que s'il y avait 2. N est écrit : aucune heuristique ne
// le choisit à ta place.
//
// Trois threads × 5000 prises (i7-1260P, cycles par appel, médianes ; écart du modèle : #518 ;
// un pause coûte ses cycles mesurés depuis #196) :
//
//                              simulé      mesuré    écart
//   three, @spin(100), P      1 158 509   2 320 000   −50 %
//   three, @spin(100), E      2 651 634   2 550 000    +4 %
//   three_sleep, @spin(0), P  2 046 281   2 250 000    −9 %
//   three_sleep, @spin(0), E    616 882   2 120 000   −71 %
//
// Tourner gagne ici : la section est courte, le verrou revient vite. Dormir tout de suite coûte
// un appel système à chaque passage disputé, et le thread réveillé remet la cellule à 2, ce qui
// fait refaire un wake à la sortie suivante (un convoi). Sur le P-core, 100 pause durent 16 500
// cycles : la co-simulation fait dormir les threads plus tôt que la machine.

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
