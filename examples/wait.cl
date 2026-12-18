// wait / wake (#194) : un thread dort sur une cellule jusqu'à ce qu'un autre la change et le
// réveille ; rien ne tourne à vide pendant ce temps. Ce sont des appels système (futex).

import std.thread

// la balle passe par wait / wake : chacun dort jusqu'à son tour
fn sleeper(cell: ptr<u64>, n: u64) {
    for (var k: u64 = 0; k < 2 * n; k += 2) {
        var seen: u64 = atomic_load(cell[0], acquire)
        while (seen != k) {
            wait(cell, seen)
            seen = atomic_load(cell[0], acquire)
        }
        var next: u64 = k + 1
        atomic_store(cell[0], next, release)
        var woken: u64 = wake(cell, 1)
    }
}

fn waker(cell: ptr<u64>, n: u64) {
    for (var k: u64 = 1; k < 2 * n; k += 2) {
        var seen: u64 = atomic_load(cell[0], acquire)
        while (seen != k) {
            wait(cell, seen)
            seen = atomic_load(cell[0], acquire)
        }
        var next: u64 = k + 1
        atomic_store(cell[0], next, release)
        var woken: u64 = wake(cell, 1)
    }
}

@data(n = 200)
fn ball(cell: ptr<u64>, n: u64) {
    cell[0] = 0
    scope {
        spawn(stack = 16384) sleeper(cell, n)
        spawn(stack = 16384) waker(cell, n)
    }
}

// wake sans personne à réveiller : le prix de l'appel système seul
@data(n = 1000)
fn wake_alone(cell: ptr<u64>, n: u64) {
    for (var k: u64 = 0; k < n; k += 1) {
        var woken: u64 = wake(cell, 1)
    }
}

// wait sur une valeur qui n'y est plus : le noyau compare et rend aussitôt
@data(n = 1000)
fn wait_passes(cell: ptr<u64>, n: u64) {
    cell[0] = 1
    for (var k: u64 = 0; k < n; k += 1) {
        wait(cell, 0)
    }
}

test "un thread dort, l'autre le réveille" {
    var cell: [u64; 8]
    ball(&cell[0], 500)
    assert(cell[0] == 1000)
}

test "wake sans personne rend 0" {
    var cell: [u64; 8]
    cell[0] = 0
    assert(wake(&cell[0], 4) == 0)
    wait(&cell[0], 7)
}
