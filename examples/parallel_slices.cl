// parallel for sur des tranches (#91) : chaque thread reçoit ses sous-tranches, c[a..b] et a[a..b],
// disjointes par construction, et y exécute la boucle d'itérateur habituelle (vectorisée).
//
//   parallel(threads = 4) for (&o, x, y) in zip(c, a, b) { o = x * 3.0 + y }
//
// Aucune course possible, décidé à la compilation : le corps n'écrit que par ses places (&o) ou
// par p[i] avec i l'indice de enumerate ; les tranches parcourues ne s'y nomment pas (chaque
// thread n'en a qu'un morceau). La co-simulation le confirme : aucune ligne ne passe d'un thread
// à l'autre.
//
// Mesuré (i7-1260P, cpu-lang bench examples/parallel_slices.cl), cycles par appel, spawns et join
// compris :
//
//                  E-cores simulé / mesuré   P-cores simulé / mesuré
//   axpy_1         1 048 576 / 1 372 647      838 861 / 1 023 202
//   axpy_4           307 231 / 1 148 971      208 566 /   547 274
//
// 12 Mo lus et écrits, depuis la DRAM : sur les P-cores, 4 threads font 1,9 fois mieux ; les
// quatre E-cores d'un groupe partagent leur L2 et son accès à la mémoire, 1,2 fois seulement. La
// co-simulation ne fait pas payer la bande passante de la DRAM aux threads (#605).

import std.thread

@data(c.len = 1048576, a.len = 1048576, b.len = 1048576, a = uniform(0, 1), b = uniform(0, 1))
fn axpy_1(c: slice<f32>, a: slice<f32>, b: slice<f32>) {
    for (&o, x, y) in zip(c, a, b) {
        o = x * 3.0 + y
    }
}

@data(c.len = 1048576, a.len = 1048576, b.len = 1048576, a = uniform(0, 1), b = uniform(0, 1))
fn axpy_4(c: slice<f32>, a: slice<f32>, b: slice<f32>) {
    parallel(threads = 4) for (&o, x, y) in zip(c, a, b) {
        o = x * 3.0 + y
    }
}

// l'indice de enumerate est celui de la tranche entière, pas de la sous-tranche
fn ranks(out: ptr<u64>, a: slice<u64>) {
    parallel(threads = 3, split = dynamic(5)) for (i, x) in enumerate(a) {
        out[i] = x + i
    }
}

fn shortest(c: slice<u64>, a: slice<u64>) {
    parallel(threads = 4, split = guided(2)) for (&o, x) in zip_shortest(c, a) {
        o = x * 2 + 1
    }
}

fn positives(c: slice<i64>) {
    parallel(threads = 2) for &o in c if o < 0 {
        o = 0
    }
}

@bounds(check)
fn checked(c: slice<u64>, a: slice<u64>) {
    parallel(threads = 2) for (&o, x) in zip(c, a) {
        o = x
    }
}

test "chaque thread sa sous-tranche" {
    var a: [f32; 1003]
    var b: [f32; 1003]
    var c: [f32; 1003]
    var d: [f32; 1003]
    for (var i: u64 = 0; i < 1003; i += 1) {
        a[i] = f32(i)
        b[i] = 1.0
    }
    axpy_1(c[..], a[..], b[..])
    axpy_4(d[..], a[..], b[..])
    for (var j: u64 = 0; j < 1003; j += 1) {
        assert(c[j] == d[j])
    }
}

test "enumerate : l'indice de la tranche entière" {
    var a: [u64; 103]
    var out: [u64; 103]
    for (var i: u64 = 0; i < 103; i += 1) {
        a[i] = 7 * i
    }
    ranks(&out[0], a[..])
    for (var j: u64 = 0; j < 103; j += 1) {
        assert(out[j] == 8 * j)
    }
}

test "plus de threads que d'éléments, zip_shortest" {
    var a: [u64; 4]
    var c: [u64; 4]
    a[0] = 5
    a[1] = 6
    a[2] = 7
    c[2] = 77
    c[3] = 78
    shortest(c[0..2], a[0..3])
    assert(c[0] == 11)
    assert(c[1] == 13)
    assert(c[2] == 77)
    assert(c[3] == 78)
}

test "un filtre" {
    var c: [i64; 9]
    for (var i: u64 = 0; i < 9; i += 1) {
        c[i] = i64(i) - 4
    }
    positives(c[..])
    assert(c[0] == 0)
    assert(c[3] == 0)
    assert(c[4] == 0)
    assert(c[8] == 4)
}

test "zip vérifié : des longueurs égales" {
    var a: [u64; 8]
    var c: [u64; 8]
    a[5] = 9
    checked(c[..], a[..])
    assert(c[5] == 9)
}
