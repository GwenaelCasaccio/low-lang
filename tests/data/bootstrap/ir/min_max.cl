// min(a, b), max(a, b) sur des entiers : mov, cmp, cmov (x86-64) ; cmp, csel (aarch64)
fn lo(a: u64, b: u64) -> u64 {
    return min(a, b)
}

fn hi(a: i64, b: i64) -> i64 {
    var m: i64 = max(a, b)
    return m
}

fn clamp(x: u64, l: u64, h: u64) -> u64 {
    var y: u64 = max(x, l)
    return min(y, h)
}

fn caps(p: ptr<u32>, n: u64) -> u32 {
    var best: u32 = 0
    for (var i: u64 = 0; i < n; i += 1) {
        best = max(best, p[i])
    }
    return best
}

fn small(x: i32) -> i32 {
    var r: i32 = min(x, 100)
    r = max(-5, r)
    return r
}

fn self_ref(a: u64, b: u64) -> u64 {
    a = min(b, a + 1)
    return a
}
