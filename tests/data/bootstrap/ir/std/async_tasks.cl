// std.task runs async fns without value in turn: task_add(&ts, &t) gets X__task and the frame.
import std.task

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

test "async: ping and pong in turn" {
    var c: [u64; 1]
    assert(pingpong(&c[0], 10) == 20)
    assert(c[0] == 20)
}
