// async fn et await (#206) : une machine à états reprise par poll(&t), sa frame connue à la
// compilation, aucune allocation.
//
// drive : poll(&t) jusqu'à la fin de sum_ready, qui attend n fois ready ; chaque reprise passe par
// deux goto (sum_ready, puis la frame de ready, rangée dans la sienne). pingpong : deux tâches de
// std.task se passent la main par une cellule, un appel indirect par reprise. `cpu-lang asm`
// montre les points de reprise ; `cpu-lang layout`, les frames.

import std.option
import std.task

// prête quand la cellule atteint k
async fn ready(c: ptr<u64>, k: u64) -> u64 {
    await until(c[0] >= k)
    return c[0]
}

// la somme des n valeurs, chacune attendue
@expect(frame_bytes <= 64)
async fn sum_ready(c: ptr<u64>, n: u64) -> u64 {
    var s: u64 = 0
    for (var k: u64 = 0; k < n; k += 1) {
        var v: u64 = await ready(c, k + 1)
        s += v
    }
    return s
}

// une reprise par valeur : la cellule avance d'un cran entre deux poll
@data(n = 2000)
fn drive(c: ptr<u64>, n: u64) -> u64 {
    c[0] = 0
    var t: sum_ready.frame = sum_ready(c, n)
    var r: Option<u64> = poll(&t)
    while (r.tag == Option.None) {
        c[0] += 1
        r = poll(&t)
    }
    return r.Some
}

async fn ping(c: ptr<u64>, rounds: u64) {
    for (var k: u64 = 0; k < rounds; k += 1) {
        await until(c[0] == 2 * k)
        c[0] = 2 * k + 1
    }
}

async fn pong(c: ptr<u64>, rounds: u64) {
    for (var k: u64 = 0; k < rounds; k += 1) {
        await until(c[0] == 2 * k + 1)
        c[0] = 2 * k + 2
    }
}

// rounds allers-retours : 2 × rounds reprises, chacune par un appel indirect (std.task)
@data(rounds = 2000)
fn pingpong(c: ptr<u64>, rounds: u64) -> u64 {
    c[0] = 0
    var ts: Tasks
    task_init(&ts)
    var a: ping.frame = ping(c, rounds)
    var b: pong.frame = pong(c, rounds)
    var ok: bool = task_add(&ts, &a)
    ok = task_add(&ts, &b)
    return task_run(&ts)
}

test "async : sum_ready attend chaque valeur" {
    var c: [u64; 1]
    assert(drive(&c[0], 10) == 55)
    assert(c[0] == 10)
}

test "async : ping et pong, tour à tour" {
    var c: [u64; 1]
    assert(pingpong(&c[0], 100) == 200)
    assert(c[0] == 200)
}
