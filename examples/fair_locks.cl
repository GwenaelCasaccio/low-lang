// Verrous équitables (#196) : lock(m[i]) @ticket { } et lock(q[i]) @mcs(node) { }, contre le
// verrou simple (test and test-and-set). N threads ajoutent chacun n fois 1 au même compteur.
//
// @ticket : m[0] le prochain ticket, m[1] celui qui est servi. @mcs : q[0] le dernier arrivé ;
// chaque thread attend sur son maillon (node, ici &nodes[8 * k] : une ligne chacun).
//
// Mesuré (i7-1260P, cpu-lang bench examples/fair_locks.cl -f mcs_8 --uarch gracemont), cycles
// par prise sur les E-cores :
//
//                   2 threads   4 threads   8 threads
//   tas_N                 109         164         394
//   ticket_N              271         540         597
//   mcs_N                 402         425         407
//
// MCS coûte autant par prise quel que soit N (le total croît comme N) ; le verrou simple triple
// de 4 à 8. La co-simulation voit le verrou simple presque sans dispute (#518).
//
//   cpu-lang sim examples/fair_locks.cl -f mcs_4

import std.thread

// la barrière de départ : chacun s'annonce dans g[0], puis attend les k autres ; sans elle, les
// threads (un spawn coûte 38 000 cycles) passeraient l'un après l'autre sans se disputer le verrou
fn start(g: ptr<u64>, k: u64) {
    atomic_add(g[0], 1)
    var seen: u64 = atomic_load(g[0], acquire)
    while (seen < k) {
        pause()
        seen = atomic_load(g[0], acquire)
    }
}

fn bump_tas(m: ptr<u64>, c: ptr<u64>, n: u64, g: ptr<u64>, k: u64) {
    start(g, k)
    for (var i: u64 = 0; i < n; i += 1) {
        lock(m[0]) {
            c[0] += 1
        }
    }
}

fn bump_ticket(m: ptr<u64>, c: ptr<u64>, n: u64, g: ptr<u64>, k: u64) {
    start(g, k)
    for (var i: u64 = 0; i < n; i += 1) {
        lock(m[0]) @ticket {
            c[0] += 1
        }
    }
}

fn bump_mcs(q: ptr<u64>, node: ptr<u64>, c: ptr<u64>, n: u64, g: ptr<u64>, k: u64) {
    start(g, k)
    for (var i: u64 = 0; i < n; i += 1) {
        lock(q[0]) @mcs(node) {
            c[0] += 1
        }
    }
}

@data(n = 2000)
fn tas_2(m: ptr<u64>, c: ptr<u64>, n: u64) {
    m[0] = 0
    m[1] = 0
    c[0] = 0
    c[8] = 0
    scope {
        spawn(stack = 16384) bump_tas(m, c, n, &c[8], 2)
        spawn(stack = 16384) bump_tas(m, c, n, &c[8], 2)
    }
}

@data(n = 2000)
fn ticket_2(m: ptr<u64>, c: ptr<u64>, n: u64) {
    m[0] = 0
    m[1] = 0
    c[0] = 0
    c[8] = 0
    scope {
        spawn(stack = 16384) bump_ticket(m, c, n, &c[8], 2)
        spawn(stack = 16384) bump_ticket(m, c, n, &c[8], 2)
    }
}

@data(n = 2000)
fn mcs_2(q: ptr<u64>, nodes: ptr<u64>, c: ptr<u64>, n: u64) {
    q[0] = 0
    c[0] = 0
    c[8] = 0
    scope {
        spawn(stack = 16384) bump_mcs(q, &nodes[0], c, n, &c[8], 2)
        spawn(stack = 16384) bump_mcs(q, &nodes[8], c, n, &c[8], 2)
    }
}

@data(n = 2000)
fn tas_4(m: ptr<u64>, c: ptr<u64>, n: u64) {
    m[0] = 0
    m[1] = 0
    c[0] = 0
    c[8] = 0
    scope {
        spawn(stack = 16384) bump_tas(m, c, n, &c[8], 4)
        spawn(stack = 16384) bump_tas(m, c, n, &c[8], 4)
        spawn(stack = 16384) bump_tas(m, c, n, &c[8], 4)
        spawn(stack = 16384) bump_tas(m, c, n, &c[8], 4)
    }
}

@data(n = 2000)
fn ticket_4(m: ptr<u64>, c: ptr<u64>, n: u64) {
    m[0] = 0
    m[1] = 0
    c[0] = 0
    c[8] = 0
    scope {
        spawn(stack = 16384) bump_ticket(m, c, n, &c[8], 4)
        spawn(stack = 16384) bump_ticket(m, c, n, &c[8], 4)
        spawn(stack = 16384) bump_ticket(m, c, n, &c[8], 4)
        spawn(stack = 16384) bump_ticket(m, c, n, &c[8], 4)
    }
}

@data(n = 2000)
fn mcs_4(q: ptr<u64>, nodes: ptr<u64>, c: ptr<u64>, n: u64) {
    q[0] = 0
    c[0] = 0
    c[8] = 0
    scope {
        spawn(stack = 16384) bump_mcs(q, &nodes[0], c, n, &c[8], 4)
        spawn(stack = 16384) bump_mcs(q, &nodes[8], c, n, &c[8], 4)
        spawn(stack = 16384) bump_mcs(q, &nodes[16], c, n, &c[8], 4)
        spawn(stack = 16384) bump_mcs(q, &nodes[24], c, n, &c[8], 4)
    }
}

@data(n = 2000)
fn tas_8(m: ptr<u64>, c: ptr<u64>, n: u64) {
    m[0] = 0
    m[1] = 0
    c[0] = 0
    c[8] = 0
    scope {
        spawn(stack = 16384) bump_tas(m, c, n, &c[8], 8)
        spawn(stack = 16384) bump_tas(m, c, n, &c[8], 8)
        spawn(stack = 16384) bump_tas(m, c, n, &c[8], 8)
        spawn(stack = 16384) bump_tas(m, c, n, &c[8], 8)
        spawn(stack = 16384) bump_tas(m, c, n, &c[8], 8)
        spawn(stack = 16384) bump_tas(m, c, n, &c[8], 8)
        spawn(stack = 16384) bump_tas(m, c, n, &c[8], 8)
        spawn(stack = 16384) bump_tas(m, c, n, &c[8], 8)
    }
}

@data(n = 2000)
fn ticket_8(m: ptr<u64>, c: ptr<u64>, n: u64) {
    m[0] = 0
    m[1] = 0
    c[0] = 0
    c[8] = 0
    scope {
        spawn(stack = 16384) bump_ticket(m, c, n, &c[8], 8)
        spawn(stack = 16384) bump_ticket(m, c, n, &c[8], 8)
        spawn(stack = 16384) bump_ticket(m, c, n, &c[8], 8)
        spawn(stack = 16384) bump_ticket(m, c, n, &c[8], 8)
        spawn(stack = 16384) bump_ticket(m, c, n, &c[8], 8)
        spawn(stack = 16384) bump_ticket(m, c, n, &c[8], 8)
        spawn(stack = 16384) bump_ticket(m, c, n, &c[8], 8)
        spawn(stack = 16384) bump_ticket(m, c, n, &c[8], 8)
    }
}

@data(n = 2000)
fn mcs_8(q: ptr<u64>, nodes: ptr<u64>, c: ptr<u64>, n: u64) {
    q[0] = 0
    c[0] = 0
    c[8] = 0
    scope {
        spawn(stack = 16384) bump_mcs(q, &nodes[0], c, n, &c[8], 8)
        spawn(stack = 16384) bump_mcs(q, &nodes[8], c, n, &c[8], 8)
        spawn(stack = 16384) bump_mcs(q, &nodes[16], c, n, &c[8], 8)
        spawn(stack = 16384) bump_mcs(q, &nodes[24], c, n, &c[8], 8)
        spawn(stack = 16384) bump_mcs(q, &nodes[32], c, n, &c[8], 8)
        spawn(stack = 16384) bump_mcs(q, &nodes[40], c, n, &c[8], 8)
        spawn(stack = 16384) bump_mcs(q, &nodes[48], c, n, &c[8], 8)
        spawn(stack = 16384) bump_mcs(q, &nodes[56], c, n, &c[8], 8)
    }
}

test "quatre threads, aucune addition perdue" {
    var m: [u64; 8]
    var c: [u64; 16]
    var nodes: [u64; 64]
    ticket_4(&m[0], &c[0], 20000)
    assert(c[0] == 80000)
    assert(m[0] == 80000)
    assert(m[1] == 80000)
    mcs_4(&m[0], &nodes[0], &c[0], 20000)
    assert(c[0] == 80000)
    assert(m[0] == 0)
}
