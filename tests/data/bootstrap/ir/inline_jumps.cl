// @inline copies whose return needs a jump (inline._jumps): a return in a loop, in a match, and
// before declarations, each `sink = e ; jmp f.1.end` with the label after the copy; the copy in a
// statement and in a while condition (the loop's latch); live ranges across the forward jump.

@inline
fn find(p: ptr<u64>, n: u64, x: u64) -> u64 {
    for (var i: u64 = 0; i < n; i += 1) {
        if (p[i] == x) {
            return i
        }
    }
    return n
}

@inline
fn pick(k: u64, a: u64, b: u64) -> u64 {
    match (k) {
        0 => {
            return a
        }
        1 => {
            return b
        }
        else => {
        }
    }
    return a + b
}

@inline
fn first(p: ptr<u64>, n: u64) -> u64 {
    if (n == 0) {
        if (p[0] == 1) {
            return 7
        }
    }
    var v: u64 = p[0] + n
    return v * 3
}

fn use(p: ptr<u64>, n: u64, x: u64) -> u64 {
    var at: u64 = find(p, n, x)
    var s: u64 = pick(at & 3, n, x) + first(p, at)
    while (find(p, n, s) == n) {
        s += 1
    }
    return s + at
}
