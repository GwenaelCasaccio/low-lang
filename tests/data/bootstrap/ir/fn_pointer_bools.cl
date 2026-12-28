// A bool returned through a function's address: a fn(u64) -> bool parameter, a ptr<fn(u64) -> bool>
// table (not a bool in memory), the call's result kept in a bool and tested.

fn even(x: u64) -> bool {
    if ((x & 1) == 0) {
        return 1
    }
    return 0
}

fn big(x: u64) -> bool {
    if (x > 100) {
        return 1
    }
    return 0
}

fn count(f: fn(u64) -> bool, p: ptr<u64>, n: u64) -> u64 {
    var c: u64 = 0
    for (var i: u64 = 0; i < n; i += 1) {
        var ok: bool = f(p[i])
        if (ok) {
            c += 1
        }
    }
    return c
}

fn table(fs: ptr<fn(u64) -> bool>, k: u64, x: u64) -> u64 {
    var g: fn(u64) -> bool = fs[k]
    var hit: bool = g(x)
    if (hit) {
        return 1
    }
    return 0
}

fn use(p: ptr<u64>, n: u64) -> u64 {
    return count(&even, p, n) + count(&big, p, n)
}
