// Des threads qui exécutent des codes différents (MPMD, #193) : `cpu-lang sim -f pc` simule pc
// et les threads de son scope ensemble, chacun sur son cœur, avec une seule mémoire. Chaque
// thread a son horloge ; celui qui est en retard avance d'une instruction ; un load d'une ligne
// qu'un autre cœur a modifiée attend son transfert. Une timeline par cœur montre qui calcule,
// qui attend une ligne, qui attend ses threads, et le temps du noyau (spawn, join).
//
// Ce que le modèle ne sait pas encore (écart #518) : le store qui doit d'abord prendre la ligne
// (RFO) ne coûte rien à celui qui écrit ; les transferts ne se recouvrent pas ; un transfert
// coûte coherence_latency quel que soit le couple de cœurs (deux E-cores d'un même cluster
// partagent leur L2). Mesuré sur un i7-1260P (cpu-lang bench examples/mpmd.cl), en cycles
// par appel, threads compris :
//
//                       simulé      mesuré     écart
//   pc  (P-cores)        454 511    250 000   +82 %
//   pc  (E-cores)        506 413    187 000   +171 %
//   pp  (P-cores)        499 675    688 000   −27 %
//   pp  (E-cores)        551 011  1 058 000   −48 %
//
// Le producteur / consommateur va plus vite que simulé (le consommateur lit plusieurs cases
// par transfert quand le producteur a de l'avance), le ping-pong plus lentement (chaque passage
// de balle coûte aussi le RFO de celui qui écrit) : deux erreurs de sens opposé.

import std.thread

// un anneau de 64 cases : le producteur attend une place (tail), écrit la case, publie head
fn produce(ring: ptr<u64>, idx: ptr<u64>, n: u64) {
    for (var i: u64 = 0; i < n; i += 1) {
        var free: u64 = atomic_load(idx[8], acquire)
        while (i - free >= 64) {
            free = atomic_load(idx[8], acquire)
        }
        ring[i & 63] = i * 3
        var next: u64 = i + 1
        atomic_store(idx[0], next, release)
    }
}

// le consommateur attend head, lit la case, rend la place par tail (une autre ligne que head)
fn consume(ring: ptr<u64>, idx: ptr<u64>, n: u64, out: ptr<u64>) {
    var s: u64 = 0
    for (var i: u64 = 0; i < n; i += 1) {
        var ready: u64 = atomic_load(idx[0], acquire)
        while (ready <= i) {
            ready = atomic_load(idx[0], acquire)
        }
        s += ring[i & 63]
        var next: u64 = i + 1
        atomic_store(idx[8], next, release)
    }
    out[0] = s
}

@data(n = 2000)
fn pc(ring: ptr<u64>, idx: ptr<u64>, n: u64, out: ptr<u64>) {
    idx[0] = 0
    idx[8] = 0
    scope {
        spawn(stack = 16384) produce(ring, idx, n)
        spawn(stack = 16384) consume(ring, idx, n, out)
    }
}

// deux threads se renvoient une balle sur une ligne : ping écrit k et attend k + 1, pong attend k
// et écrit k + 1 ; chaque passage est un transfert de la ligne
fn ping(flag: ptr<u64>, n: u64) {
    for (var k: u64 = 0; k < 2 * n; k += 2) {
        atomic_store(flag[0], k, release)
        var next: u64 = k + 1
        var seen: u64 = atomic_load(flag[0], acquire)
        while (seen != next) {
            seen = atomic_load(flag[0], acquire)
        }
    }
}

fn pong(flag: ptr<u64>, n: u64) {
    for (var k: u64 = 0; k < 2 * n; k += 2) {
        var seen: u64 = atomic_load(flag[0], acquire)
        while (seen != k) {
            seen = atomic_load(flag[0], acquire)
        }
        var next: u64 = k + 1
        atomic_store(flag[0], next, release)
    }
}

@data(n = 2000)
fn pp(flag: ptr<u64>, n: u64) {
    flag[0] = 99
    scope {
        spawn(stack = 16384) ping(flag, n)
        spawn(stack = 16384) pong(flag, n)
    }
}

test "le consommateur reçoit tout, dans l'ordre" {
    var ring: [u64; 64]
    var idx: [u64; 16]
    var out: [u64; 1]
    pc(&ring[0], &idx[0], 5000, &out[0])
    assert(out[0] == 37492500)
}

test "la balle fait n allers-retours" {
    var flag: [u64; 8]
    pp(&flag[0], 3000)
    assert(flag[0] == 5999)
}
