// A float argument to return tail: in xmm0 / s0 for the jump (args=[... "zmm0"]), and in an
// inlined body, where the tail call is an ordinary call.

fn slow(p: ptr<f32>, n: u64, x: f32) -> u64 {
    p[n] = x
    return n + 1
}

@inline
fn push(p: ptr<f32>, n: u64, cap: u64, x: f32) -> u64 {
    @cold
    if (n == cap) {
        return tail slow(p, n, x)
    }
    p[n] = x * 2.0
    return n + 1
}

fn fill(p: ptr<f32>, cap: u64) -> u64 {
    var n: u64 = 0
    for (var i: u64 = 0; i < 10; i += 1) {
        n = push(p, n, cap, 1.5)
    }
    return n
}

fn direct(p: ptr<f32>, n: u64, x: f32) -> u64 {
    if (n > 4) {
        return tail slow(p, n, x)
    }
    return 0
}
