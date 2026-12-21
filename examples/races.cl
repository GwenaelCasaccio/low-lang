// Courses et ordre des verrous sous valgrind (#92) : cpu-lang test --helgrind (ou --drd) lance le
// binaire de test sous l'outil. Chaque section de lock lui est dite (prise, remise, ses propres
// mots hors de la vérification), et la fin de chaque thread aussi : le noyau la signale par un
// futex, qu'il ne suit pas. Il voit alors ce que le binaire fait vraiment :
//
//   cpu-lang test examples/races.cl              4/4 réussis : le compte perdu ne se voit pas ici
//   cpu-lang test --helgrind examples/races.cl   racy_by_4 : ligne 22, course (lecture, écriture) ;
//                                                deux_ordres : verrous pris dans les deux ordres,
//                                                56 puis 57, mais 48 puis 49 avant
//   cpu-lang test --drd examples/races.cl        racy_by_4 : ligne 22, course (DRD ne suit pas
//                                                l'ordre des verrous)
//
// shared_by_4 (une atomique) et locked_by_4 (un lock, lu après le join) passent sous les deux.
//
// racy_by_4 est celle d'examples/atomics.cl : quatre threads, c[0] += 1 sans atomique.

import std.thread

fn racy_by_4(c: ptr<u64>, n: u64) {
    var i: u64 = 0
    do {
        c[0] += 1                                 // lire, ajouter, écrire : deux threads le font ensemble
        i += 1
    } while (i < n)
}

fn shared_by_4(c: ptr<u64>, n: u64) {
    var i: u64 = 0
    do {
        atomic_add(c[0], 1)
        i += 1
    } while (i < n)
}

fn locked_by_4(m: ptr<u64>, c: ptr<u64>, n: u64) {
    var i: u64 = 0
    do {
        lock(m[0]) {
            c[0] = c[0] + 1
        }
        i += 1
    } while (i < n)
}

// m[0] puis m[8] ici, m[8] puis m[0] là : deux threads qui les prennent en même temps s'attendent
// l'un l'autre pour toujours. Un seul thread ici : aucun blocage, mais l'ordre se voit.
fn first_then_second(m: ptr<u64>, c: ptr<u64>) {
    lock(m[0]) {
        lock(m[8]) {
            c[0] = c[0] + 1
        }
    }
}

fn second_then_first(m: ptr<u64>, c: ptr<u64>) {
    lock(m[8]) {
        lock(m[0]) {
            c[0] = c[0] + 1
        }
    }
}

test "racy_by_4" {
    var c: [u64; 8]
    c[0] = 0
    scope {
        spawn(stack = 65536) racy_by_4(&c[0], 1000)
        spawn(stack = 65536) racy_by_4(&c[0], 1000)
        spawn(stack = 65536) racy_by_4(&c[0], 1000)
        spawn(stack = 65536) racy_by_4(&c[0], 1000)
    }
    assert(c[0] <= 4000)                          // des incréments perdus, parfois aucun
}

test "shared_by_4" {
    var c: [u64; 8]
    c[0] = 0
    scope {
        spawn(stack = 65536) shared_by_4(&c[0], 1000)
        spawn(stack = 65536) shared_by_4(&c[0], 1000)
        spawn(stack = 65536) shared_by_4(&c[0], 1000)
        spawn(stack = 65536) shared_by_4(&c[0], 1000)
    }
    assert(c[0] == 4000)
}

test "locked_by_4" {
    var m: [u64; 8]
    var c: [u64; 8]
    m[0] = 0
    c[0] = 0
    scope {
        spawn(stack = 65536) locked_by_4(&m[0], &c[0], 1000)
        spawn(stack = 65536) locked_by_4(&m[0], &c[0], 1000)
        spawn(stack = 65536) locked_by_4(&m[0], &c[0], 1000)
        spawn(stack = 65536) locked_by_4(&m[0], &c[0], 1000)
    }
    assert(c[0] == 4000)                          // lu après le join : la fin des threads est dite
}

test "deux_ordres" {
    var m: [u64; 16]
    var c: [u64; 8]
    m[0] = 0
    m[8] = 0
    c[0] = 0
    first_then_second(&m[0], &c[0])
    second_then_first(&m[0], &c[0])
    assert(c[0] == 2)
}
