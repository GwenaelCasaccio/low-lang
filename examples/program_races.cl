// Courses et ordre des verrous sur le programme entier (#93) : la co-simulation lance la fonction
// et ses threads ensemble, et suit ce qui les ordonne (spawn, join, atomiques, wake). Deux accès
// au même octet que rien n'ordonne, dont une écriture simple, sont une course ; deux verrous pris
// dans les deux ordres, un interblocage qui attend son ordonnancement.
//
//   cpu-lang sim examples/program_races.cl    ✔ @expect(races == 0), ✔ @expect(lock_cycles == 0)
//
// Les contrats sont vérifiés par `cpu-lang sim` et `cpu-lang test`. Sans `lock`, `counted_by_2`
// échoue : « course : ligne 16 et ligne 16 (écriture / lecture) ».

import std.thread

fn add_locked(m: ptr<u64>, c: ptr<u64>, n: u64) {
    for (var i: u64 = 0; i < n; i += 1) {
        lock(m[0]) {
            c[0] = c[0] + 1
        }
    }
}

// le drapeau publie la donnée : écrite avant le store release, lue après le load acquire
fn publish(d: ptr<u64>, flag: ptr<u64>) {
    d[0] = 42
    atomic_store(flag[0], 1, release)
}

fn receive(d: ptr<u64>, flag: ptr<u64>, out: ptr<u64>) {
    var seen: u64 = atomic_load(flag[0], acquire)
    while (seen == 0) {
        pause()
        seen = atomic_load(flag[0], acquire)
    }
    out[0] = d[0]
}

// m[0] puis m[8], partout dans le même ordre : aucun cycle
fn both_locks(m: ptr<u64>, c: ptr<u64>) {
    lock(m[0]) {
        lock(m[8]) {
            c[0] = c[0] + 1
        }
    }
}

@data(n = 40)
fn counted_by_2(m: ptr<u64>, c: ptr<u64>, n: u64) -> u64 {
    m[0] = 0
    c[0] = 0
    @expect(races == 0)
    scope {
        spawn(stack = 16384) add_locked(m, c, n)
        spawn(stack = 16384) add_locked(m, c, n)
    }
    return c[0]                                   // après le join : ordonné
}

@data(n = 1)
fn handed_over(d: ptr<u64>, flag: ptr<u64>, out: ptr<u64>, n: u64) -> u64 {
    flag[0] = 0
    @expect(races == 0)
    scope {
        spawn(stack = 16384) receive(d, flag, out)
        spawn(stack = 16384) publish(d, flag)
    }
    return out[0]
}

@data(n = 1)
fn in_one_order(m: ptr<u64>, c: ptr<u64>, n: u64) {
    m[0] = 0
    m[8] = 0
    c[0] = 0
    @expect(lock_cycles == 0)
    scope {
        spawn(stack = 16384) both_locks(m, c)
        spawn(stack = 16384) both_locks(m, c)
    }
}

test "le compte est juste" {
    var m: [u64; 16]
    var c: [u64; 2]
    assert(counted_by_2(&m[0], &c[0], 40) == 80)
}

test "la donnée passe" {
    var d: [u64; 1]
    var flag: [u64; 1]
    var out: [u64; 1]
    assert(handed_over(&d[0], &flag[0], &out[0], 1) == 42)
}

test "un seul ordre" {
    var m: [u64; 16]
    var c: [u64; 2]
    in_one_order(&m[0], &c[0], 1)
    assert(c[0] == 2)
}
