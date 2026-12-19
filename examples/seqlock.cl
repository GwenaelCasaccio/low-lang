// Lecture majoritaire (#197) : lock(s[i]) @seq(write) / @seq(read), et lock(m[i]) @write / @read.
//
// Un écrivain met à jour une paire (d[0], d[1]) = (k, k) ; trois lecteurs la lisent sans cesse et
// comptent les paires incohérentes (d[0] != d[1]) : il n'y en a jamais.
//
// seqlock : le lecteur n'écrit rien ; il relit si la séquence était impaire ou a changé.
// lecteurs-écrivain : les lecteurs entrent ensemble (un compteur), l'écrivain qui attend passe
// avant les nouveaux lecteurs.

import std.thread

fn start(g: ptr<u64>, k: u64) {
    atomic_add(g[0], 1)
    var seen: u64 = atomic_load(g[0], acquire)
    while (seen < k) {
        pause()
        seen = atomic_load(g[0], acquire)
    }
}

// n écritures, chacune suivie de gap pause
fn write_seq(s: ptr<u64>, d: ptr<u64>, n: u64, gap: u64, g: ptr<u64>, k: u64) {
    start(g, k)
    for (var i: u64 = 1; i <= n; i += 1) {
        lock(s[0]) @seq(write) {
            d[0] = i
            d[1] = i
        }
        for (var j: u64 = 0; j < gap; j += 1) {
            pause()
        }
    }
}

// n lectures ; bad[0] reçoit le nombre de paires incohérentes, bad[1] la somme lue
fn read_seq(s: ptr<u64>, d: ptr<u64>, n: u64, bad: ptr<u64>, g: ptr<u64>, k: u64) {
    start(g, k)
    var wrong: u64 = 0
    var sum: u64 = 0
    for (var i: u64 = 0; i < n; i += 1) {
        var a: u64 = 0
        var b: u64 = 0
        lock(s[0]) @seq(read) {
            a = d[0]
            b = d[1]
        }
        if (a != b) {
            wrong += 1
        }
        sum += a
    }
    bad[0] = wrong
    bad[1] = sum
}

fn write_rw(m: ptr<u64>, d: ptr<u64>, n: u64, gap: u64, g: ptr<u64>, k: u64) {
    start(g, k)
    for (var i: u64 = 1; i <= n; i += 1) {
        lock(m[0]) @write {
            d[0] = i
            d[1] = i
        }
        for (var j: u64 = 0; j < gap; j += 1) {
            pause()
        }
    }
}

fn read_rw(m: ptr<u64>, d: ptr<u64>, n: u64, bad: ptr<u64>, g: ptr<u64>, k: u64) {
    start(g, k)
    var wrong: u64 = 0
    var sum: u64 = 0
    for (var i: u64 = 0; i < n; i += 1) {
        var a: u64 = 0
        var b: u64 = 0
        lock(m[0]) @read {
            a = d[0]
            b = d[1]
        }
        if (a != b) {
            wrong += 1
        }
        sum += a
    }
    bad[0] = wrong
    bad[1] = sum
}

// un écrivain (n / 64 écritures, 8 pause entre deux) et trois lecteurs (n lectures chacun)
@data(n = 20000)
fn seq_3(s: ptr<u64>, d: ptr<u64>, bad: ptr<u64>, n: u64) {
    s[0] = 0
    s[8] = 0
    d[0] = 0
    d[1] = 0
    scope {
        spawn(stack = 16384) write_seq(s, d, n / 64, 8, &s[8], 4)
        spawn(stack = 16384) read_seq(s, d, n, &bad[0], &s[8], 4)
        spawn(stack = 16384) read_seq(s, d, n, &bad[8], &s[8], 4)
        spawn(stack = 16384) read_seq(s, d, n, &bad[16], &s[8], 4)
    }
}

@data(n = 20000)
fn rw_3(m: ptr<u64>, d: ptr<u64>, bad: ptr<u64>, n: u64) {
    m[0] = 0
    m[8] = 0
    d[0] = 0
    d[1] = 0
    scope {
        spawn(stack = 16384) write_rw(m, d, n / 64, 8, &m[8], 4)
        spawn(stack = 16384) read_rw(m, d, n, &bad[0], &m[8], 4)
        spawn(stack = 16384) read_rw(m, d, n, &bad[8], &m[8], 4)
        spawn(stack = 16384) read_rw(m, d, n, &bad[16], &m[8], 4)
    }
}

test "lecture majoritaire : jamais une paire à moitié écrite" {
    var s: [u64; 16]
    var d: [u64; 8]
    var bad: [u64; 24]
    seq_3(&s[0], &d[0], &bad[0], 200000)
    assert(bad[0] == 0)
    assert(bad[8] == 0)
    assert(bad[16] == 0)
    assert(s[0] == 2 * (200000 / 64))
    assert(d[0] == 200000 / 64)
    assert(d[1] == 200000 / 64)
    rw_3(&s[0], &d[0], &bad[0], 200000)
    assert(bad[0] == 0)
    assert(bad[8] == 0)
    assert(bad[16] == 0)
    assert(s[0] == 0)
    assert(d[0] == 200000 / 64)
}
