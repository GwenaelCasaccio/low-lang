// @inline f ending in return tail g(y): copied, each a plain call (_received); return tail f(a) in
// a caller with f's result keeps them as tail calls (_jumps_on)
fn g(x: u64) -> u64 {
    return x * 3
}

fn h(x: u64, y: u64) -> u64 {
    return x + y
}

@inline
fn pick(a: u64, b: u64) -> u64 {
    if (a < b) {
        return tail g(a)
    }
    return tail h(a, b)
}

fn uses(a: u64) -> u64 {
    var t: u64 = pick(a, 7)
    return t + 1
}

fn passes(a: u64, b: u64) -> u64 {
    return tail pick(a, b)
}

fn plain(a: u64, b: u64) -> u64 {
    return pick(b, a)
}
