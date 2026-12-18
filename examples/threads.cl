// Des threads (#190) : scope { spawn(stack = N) f(...) }, sans la libc.
//
//   cpu-lang test examples/threads.cl                 // les tests, sur cette machine
//   cpu-lang build examples/threads.cl -o threads && ./threads   // le coût d'un thread
//
// spawn(stack = N) f(a, &x) : f tourne dans un thread à lui, sur une pile de N octets (sous une
// page de garde). À la fin du scope, et à chaque sortie (return, break), chaque thread du scope est
// attendu (futex, sans tourner à vide) : rien de ce qu'il écrit ne se lit avant, et aucun thread
// ne survit au scope. f ne rend rien : ses résultats passent par des pointeurs. `cpu-lang expand`
// montre les appels à std.thread que deviennent scope et spawn.

import std.io
import std.sys
import std.thread

// la somme de a[0..n] dans out[0]
fn partial(a: ptr<u64>, n: u64, out: ptr<u64>) {
    var s: u64 = 0
    for (var i: u64 = 0; i < n; i += 1) {
        s += a[i]
    }
    out[0] = s
}

// la somme de a, en quatre morceaux, un thread chacun
fn sum4(a: ptr<u64>, n: u64) -> u64 {
    var parts: [u64; 4]
    var q: u64 = n / 4
    scope {
        spawn(stack = 16384) partial(a, q, &parts[0])
        spawn(stack = 16384) partial(&a[q], q, &parts[1])
        spawn(stack = 16384) partial(&a[2 * q], q, &parts[2])
        spawn(stack = 16384) partial(&a[3 * q], n - 3 * q, &parts[3])
    }
    return parts[0] + parts[1] + parts[2] + parts[3]
}

fn nothing(out: ptr<u64>) {
    out[0] = 1
}

// les nanosecondes d'un thread créé puis attendu, le meilleur de rounds essais
fn spawn_cost(rounds: u64) -> u64 {
    var best: u64 = 18446744073709551615
    var ts: [i64; 2]
    var done: [u64; 1]
    for (var k: u64 = 0; k < rounds; k += 1) {
        var r0: i64 = sys_clock_gettime(CLOCK_MONOTONIC, &ts[0])
        var t0: u64 = u64(ts[0]) * 1000000000 + u64(ts[1])
        scope {
            spawn(stack = 16384) nothing(&done[0])
        }
        var r1: i64 = sys_clock_gettime(CLOCK_MONOTONIC, &ts[0])
        var t1: u64 = u64(ts[0]) * 1000000000 + u64(ts[1])
        if (t1 - t0 < best) {
            best = t1 - t0
        }
    }
    return best
}

fn main() -> i32 {
    var ok: bool = print("un thread créé (mmap, clone3) puis attendu (futex, munmap), en ns : ")
    ok = print_u64(spawn_cost(2000))
    return 0
}

test "quatre threads se partagent une somme" {
    var a: [u64; 1003]
    for (var i: u64 = 0; i < 1003; i += 1) {
        a[i] = i
    }
    assert(sum4(&a[0], 1003) == 502503)
}

test "un thread de plus dans chaque scope, mille fois" {
    var t: u64 = spawn_cost(1000)
    assert(t > 0)
}
