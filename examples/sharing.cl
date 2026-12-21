// Qui touche une globale pendant que des threads tournent (#89) : local, shared, frozen.
//
//   cpu-lang test examples/sharing.cl
//
// global x        locale (le défaut) : le code concurrent ne la lit ni ne l'écrit, sauf par une
//                 atomique. Le code concurrent : une fonction lancée par spawn, le corps d'un
//                 scope, celui d'un parallel for, et ce qu'ils appellent.
// shared global x atomiques seulement, partout : atomic_add, atomic_load, atomic_store, cas,
//                 atomic_swap. Un store simple serait vu à moitié ou perdu.
// frozen global x écrite avant que les threads ne tournent, lue seulement pendant.
// guarded_by(m[i]) lue et écrite sous lock(m[i]) (#87).
//
// Un own<T> donné à un thread (un paramètre own<T> de la fonction lancée) n'est plus à celui qui
// l'a lancé. Tout se vérifie à la compilation : l'assembleur est celui du programme sans
// qualificatif. Le même compte avec `global hits` et hits[0] += 1 (racy_by_4) est refusé.

import std.thread

shared global hits: [u64; 1]
frozen global step: [u64; 1]

// shared_by_4 : quatre threads comptent ensemble, chaque ajout est une atomique
fn count(n: u64) {
    var k: u64 = step[0]
    for (var i: u64 = 0; i < n; i += 1) {
        atomic_add(hits[0], k)
    }
}

test "shared_by_4 : quatre threads, aucun ajout perdu" {
    step[0] = 1
    atomic_store(hits[0], 0, relaxed)
    scope {
        spawn(stack = 16384) count(10000)
        spawn(stack = 16384) count(10000)
        spawn(stack = 16384) count(10000)
        spawn(stack = 16384) count(10000)
    }
    var total: u64 = 0
    total = atomic_load(hits[0], relaxed)
    assert(total == 40000)
}
