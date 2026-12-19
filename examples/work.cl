// std.work (#204) : fork/join récursif sur un pool, le vol de travail de Chase-Lev.
//
// sum_T : la somme de f(i) pour i de 0 à n, coupée en deux tâches jusqu'à des blocs de 256 ;
// celui qui coupe garde une moitié et pousse l'autre en bas de sa deque, les threads sans travail
// la volent en haut. T threads, celui qui appelle compris.

import std.work

struct Job {
    out: ptr<u64>
    stats: ptr<u64>
}

// la somme de i * i ^ (i >> 3) sur [lo, hi), coupée en deux jusqu'à 256
fn part(arg: u64, w: ptr<Work>) {
    var lo: u64 = arg >> 32
    var hi: u64 = arg & 4294967295
    while (hi - lo > 256) {
        var mid: u64 = (lo + hi) >> 1
        var right: u64 = (mid << 32) | hi
        work_spawn(w, &part, right)
        hi = mid
    }
    var s: u64 = 0
    for (var i: u64 = lo; i < hi; i += 1) {
        var sh: u64 = i >> 3
        s += (i * i) ^ sh
    }
    var out: ptr<u64> = ptr<u64>(w[0].user)
    atomic_add(out[0], s)
}

// T threads : out[0] la somme ; out[8] tâches, out[9] vols réussis, out[10] cas tentés. Le tas
// prend sa mémoire dans mem (n mots) : pas de mmap, que la co-simulation n'exécute pas
fn run(out: ptr<u64>, mem: ptr<u64>, n: u64, others: u64) {
    var h: Heap
    var bytes: u64 = 8 * n
    var ok: bool = heap_init_in(&h, ptr<u8>(u64(mem)), bytes)
    var w: Work
    ok = work_start(&w, &h, 0, 0, others, 0)
    if (!ok) {
        out[0] = 0
        out[8] = 0
        return
    }
    out[0] = 0
    w.user = u64(out)
    var whole: u64 = n
    work_spawn(&w, &part, whole)
    work_wait(&w)
    out[8] = work_tasks(&w)
    out[9] = work_steals(&w)
    out[10] = work_cas(&w)
    work_stop(&w, &h)
}

// le tri rapide de a[lo..hi) (w.user : a ; des u64 : la co-simulation perd les écritures de 4 octets
// dans un tableau d'entrée, #609) : la partition autour de la médiane de trois, la moitié
// de gauche poussée, celle de droite gardée ; sous 32 éléments, le tri par insertion
fn qsort_task(arg: u64, w: ptr<Work>) {
    var a: ptr<u64> = ptr<u64>(w[0].user)
    var lo: u64 = arg >> 32
    var hi: u64 = arg & 4294967295
    while (hi - lo > 32) {
        var mid: u64 = (lo + hi) >> 1
        var last: u64 = hi - 1
        var x: u64 = a[lo]
        var y: u64 = a[mid]
        var z: u64 = a[last]
        var p: u64 = select(x < y, select(y < z, y, select(x < z, z, x)), select(x < z, x, select(y < z, z, y)))
        var i: u64 = lo                    // [lo, i) <= p, [e, hi) >= p : e ne passe jamais sous lo
        var e: u64 = hi
        while (i < e) {
            while (a[i] < p) {
                i += 1
            }
            while (a[e - 1] > p) {
                e -= 1
            }
            if (i < e) {
                var t: u64 = a[i]
                a[i] = a[e - 1]
                a[e - 1] = t
                i += 1
                e -= 1
            }
        }
        var left: u64 = (lo << 32) | e
        work_spawn(w, &qsort_task, left)
        lo = i
    }
    for (var k: u64 = lo + 1; k < hi; k += 1) {
        var v: u64 = a[k]
        var m: u64 = k
        while (m > lo && a[m - 1] > v) {
            a[m] = a[m - 1]
            m -= 1
        }
        a[m] = v
    }
}

// a[0..n) trié sur 1 + others threads ; stats[0..3) : tâches, vols réussis, cas tentés ; le tas
// dans mem (m mots)
fn sort_on(a: ptr<u64>, mem: ptr<u64>, stats: ptr<u64>, n: u64, m: u64, others: u64) {
    var h: Heap
    var bytes: u64 = 8 * m
    var ok: bool = heap_init_in(&h, ptr<u8>(u64(mem)), bytes)
    var w: Work
    ok = work_start(&w, &h, 0, 0, others, 0)
    if (!ok) {
        stats[0] = 0
        return
    }
    w.user = u64(a)
    work_spawn(&w, &qsort_task, n)
    work_wait(&w)
    stats[0] = work_tasks(&w)
    stats[1] = work_steals(&w)
    stats[2] = work_cas(&w)
    work_stop(&w, &h)
}

@data(n = 8192, m = 65536, a = uniform(0, 1048575))
fn sort_1(a: ptr<u64>, mem: ptr<u64>, stats: ptr<u64>, n: u64, m: u64) {
    sort_on(a, mem, stats, n, m, 0)
}

@data(n = 8192, m = 65536, a = uniform(0, 1048575))
fn sort_4(a: ptr<u64>, mem: ptr<u64>, stats: ptr<u64>, n: u64, m: u64) {
    sort_on(a, mem, stats, n, m, 3)
}

@data(n = 65536)
fn sum_1(out: ptr<u64>, mem: ptr<u64>, n: u64) {
    run(out, mem, n, 0)
}

@data(n = 65536)
fn sum_2(out: ptr<u64>, mem: ptr<u64>, n: u64) {
    run(out, mem, n, 1)
}

@data(n = 65536)
fn sum_4(out: ptr<u64>, mem: ptr<u64>, n: u64) {
    run(out, mem, n, 3)
}

global MEM: [u64; 100000]
global KEYS: [u64; 50000]

test "fork/join : le même résultat à 1 et 4 threads, des vols" {
    var a: [u64; 16]
    var b: [u64; 16]
    sum_1(&a[0], &MEM[0], 100000)
    sum_4(&b[0], &MEM[0], 100000)
    assert(a[0] != 0)
    assert(a[0] == b[0])
    assert(a[9] == 0)
    assert(b[8] == a[8])
    // les contrats du pool : steals_per_task <= 0,1 (mesuré : 0,02) et cas_per_steal <= 4 (1,0 à 1,3)
    assert(b[9] * 10 <= b[8])
    assert(b[10] <= 4 * b[9] + 8)
}

test "tri rapide sur 4 threads : trié, les mêmes clés" {
    var x: u64 = 88172645463325252
    var total: u64 = 0
    for (var i: u64 = 0; i < 50000; i += 1) {
        x = x ^ (x << 13)
        x = x ^ (x >> 7)
        x = x ^ (x << 17)
        KEYS[i] = x & 1048575
        total += KEYS[i]
    }
    var stats: [u64; 8]
    sort_4(&KEYS[0], &MEM[0], &stats[0], 50000, 100000)
    assert(stats[0] > 100)
    assert(stats[1] * 10 <= stats[0])      // steals_per_task <= 0,1 (mesuré : 0,01 à 0,03)
    assert(stats[2] <= 4 * stats[1] + 8)   // cas_per_steal <= 4 (1,0 à 1,2)
    var after: u64 = KEYS[0]
    for (var k: u64 = 1; k < 50000; k += 1) {
        assert(KEYS[k - 1] <= KEYS[k])
        after += KEYS[k]
    }
    assert(after == total)
}
