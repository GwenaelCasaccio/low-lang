// async fn and await: a state machine polled by poll(&t), frames inside frames.
import std.option

async fn ready(c: ptr<u64>, k: u64) -> u64 {
    await until(c[0] >= k)
    return c[0]
}

async fn twice(c: ptr<u64>, k: u64) -> u64 {
    var a: u64 = await ready(c, k)
    var b: u64 = 0
    b = await ready(c, a + 2)
    if (b > 100) {
        return 0
    }
    return a + b
}

async fn sum_ready(c: ptr<u64>, n: u64) -> u64 {
    var s: u64 = 0
    for (var k: u64 = 0; k < n; k += 1) {
        var v: u64 = await twice(c, k + 1)
        s += v
    }
    return s
}

async fn count_to(c: ptr<u64>, n: u64) {
    while (c[0] < n) {
        await until(c[0] % 2 == 1)
        c[0] += 1
    }
}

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

fn steps(c: ptr<u64>, n: u64) -> u64 {
    c[0] = 0
    var t: count_to.frame = count_to(c, n)
    var polls: u64 = 1
    while (!poll(&t)) {
        c[0] += 1
        polls += 1
    }
    return polls
}

test "async: frames inside frames" {
    var c: [u64; 1]
    assert(drive(&c[0], 3) > 0)
    assert(steps(&c[0], 6) > 1)
}
