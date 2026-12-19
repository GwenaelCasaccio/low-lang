// parallel for (#201) : la boucle coupée entre 4 threads, trois répartitions.
//
// tri_* : l'itération i coûte i tours (un triangle) : en blocs égaux (static), le dernier thread a
// 7 fois plus de travail que le premier ; dynamic(C) prend des blocs de C par atomic_add sur un
// compteur (1 / C atomique par itération) ; guided(C) des blocs de (ce qui reste) / 2T, au moins C,
// par un cas. flat_* : chaque itération coûte pareil, static n'a rien à rattraper.
//
// Mesuré (i7-1260P, cpu-lang bench examples/parallel.cl), cycles par appel, 4 threads, spawns et
// join compris (≈ 38 000 cycles par spawn, l'un après l'autre) ; atomiques par itération d'après la
// co-simulation :
//
//                  E-cores simulé / mesuré   P-cores simulé / mesuré   atomiques / itération
//   tri_static        536 533 / 767 759         399 611 / 450 599          0
//   tri_dynamic       337 709 / 489 240         251 334 / 350 303          0,066 (1 / 16)
//   tri_guided        332 275 / 482 527         245 655 / 336 687          0,034
//   flat_static       283 964 / 338 514         189 137 / 211 013          0
//   flat_dynamic      261 036 / 618 420         170 031 / 564 659          0,063 (1 / 16)
//   flat_guided       261 026 / 314 679         170 021 / 231 925          0,001
//
// Le triangle en blocs égaux laisse le dernier thread finir seul : dynamic et guided gagnent
// 36 %. Des itérations égales et peu chères (≈ 1,4 cycle) : dynamic(16) prend le compteur toutes
// les 16 itérations, les 4 cœurs se disputent sa ligne, l'appel coûte le double. La co-simulation
// ne fait pas payer cette dispute (#592).

import std.thread

@data(n = 1024)
fn tri_static(out: ptr<u64>, n: u64) {
    parallel(threads = 4, split = static) for (var i: u64 = 0; i < n; i += 1) {
        var s: u64 = 0
        for (var j: u64 = 0; j < i; j += 1) {
            s += j ^ i
        }
        out[i] = s
    }
}

@data(n = 65536)
fn flat_static(a: ptr<u64>, b: ptr<u64>, n: u64) {
    parallel(threads = 4, split = static) for (var i: u64 = 0; i < n; i += 1) {
        b[i] = a[i] * 3 + 1
    }
}

@data(n = 1024)
fn tri_dynamic(out: ptr<u64>, n: u64) {
    parallel(threads = 4, split = dynamic(16)) for (var i: u64 = 0; i < n; i += 1) {
        var s: u64 = 0
        for (var j: u64 = 0; j < i; j += 1) {
            s += j ^ i
        }
        out[i] = s
    }
}

@data(n = 65536)
fn flat_dynamic(a: ptr<u64>, b: ptr<u64>, n: u64) {
    parallel(threads = 4, split = dynamic(16)) for (var i: u64 = 0; i < n; i += 1) {
        b[i] = a[i] * 3 + 1
    }
}

@data(n = 1024)
fn tri_guided(out: ptr<u64>, n: u64) {
    parallel(threads = 4, split = guided(4)) for (var i: u64 = 0; i < n; i += 1) {
        var s: u64 = 0
        for (var j: u64 = 0; j < i; j += 1) {
            s += j ^ i
        }
        out[i] = s
    }
}

@data(n = 65536)
fn flat_guided(a: ptr<u64>, b: ptr<u64>, n: u64) {
    parallel(threads = 4, split = guided(4)) for (var i: u64 = 0; i < n; i += 1) {
        b[i] = a[i] * 3 + 1
    }
}

// le même triangle sur un seul cœur : la référence
@data(n = 1024)
fn tri_one(out: ptr<u64>, n: u64) {
    for (var i: u64 = 0; i < n; i += 1) {
        var s: u64 = 0
        for (var j: u64 = 0; j < i; j += 1) {
            s += j ^ i
        }
        out[i] = s
    }
}

test "les trois répartitions donnent le même résultat" {
    var ref: [u64; 1024]
    var got: [u64; 1024]
    tri_one(&ref[0], 1024)
    tri_static(&got[0], 1024)
    assert(got[1023] == ref[1023])
    assert(got[700] == ref[700])
    tri_dynamic(&got[0], 1024)
    assert(got[1023] == ref[1023])
    assert(got[3] == ref[3])
    tri_guided(&got[0], 1000)
    assert(got[999] == ref[999])
    assert(got[0] == 0)
}
