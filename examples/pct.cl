// examples/pct.cl : un anneau SPSC, éprouvé par l'exploration des ordonnancements (#208).
//
//   cpu-lang test examples/pct.cl --schedules 200     // ✔ : 200 ordonnancements PCT, aucun ne le casse
//
// Le producteur écrit la case, puis publie la queue (atomic_store release) ; le consommateur lit
// la queue (atomic_load acquire), puis la case. Inverser les deux écritures du producteur (la
// queue publiée avant la case) est un bogue d'ordre : sur la machine, il ne se voit presque
// jamais ; dans la co-simulation, un ordonnancement qui fait lire le consommateur entre les
// deux le trouve, et --seed le rejoue (tests/test_pct.py).

import std.thread

const SLOTS = 8

// r[0] : la tête (le consommateur l'avance), r[8] : la queue (le producteur), r[16..24] : les cases
fn produce(r: ptr<u64>, n: u64) {
    for (var i: u64 = 0; i < n; i += 1) {
        var head: u64 = atomic_load(r[0], acquire)
        while (i - head >= SLOTS) {
            pause()
            head = atomic_load(r[0], acquire)
        }
        var next: u64 = i + 1
        r[16 + (i & 7)] = next
        atomic_store(r[8], next, release)
    }
}

// les n valeurs, dans l'ordre : out[0] leur somme, out[1] celles qui n'étaient pas la bonne
fn consume(r: ptr<u64>, n: u64, out: ptr<u64>) {
    for (var i: u64 = 0; i < n; i += 1) {
        var tail: u64 = atomic_load(r[8], acquire)
        while (tail <= i) {
            pause()
            tail = atomic_load(r[8], acquire)
        }
        var v: u64 = r[16 + (i & 7)]
        out[0] += v
        if (v != i + 1) {
            out[1] += 1
        }
        var next: u64 = i + 1
        atomic_store(r[0], next, release)
    }
}

test "pct : un producteur, un consommateur, 20 valeurs dans l'ordre" {
    var r: [u64; 24]
    var out: [u64; 2]
    for (var k: u64 = 0; k < 24; k += 1) {
        r[k] = 0
    }
    out[0] = 0
    out[1] = 0
    scope {
        spawn(stack = 16384) produce(&r[0], 20)
        spawn(stack = 16384) consume(&r[0], 20, &out[0])
    }
    assert(out[1] == 0)
    assert(out[0] == 210)
}
