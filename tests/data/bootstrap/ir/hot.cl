// @hot(a, b): these variables get their registers first (allocate, homes, _register_choice); a
// parameter named there keeps its register when the others leave theirs; no view for them.

extern fn labs(x: i64) -> i64

@hot(hits, i, a, n)
fn quiet_hot(a: ptr<u64>, n: u64) -> u64 {
    var v0: u64 = a[0]
    var v1: u64 = a[1]
    var v2: u64 = a[2]
    var v3: u64 = a[3]
    var v4: u64 = a[4]
    var v5: u64 = a[5]
    var v6: u64 = a[6]
    var v7: u64 = a[7]
    var hits: u64 = 0
    var i: u64 = 0
    do {
        hits += a[i]
        if (a[i] == 7777) {
            v0 = v0 + v1 + v2
            v1 = v1 + v2 + v3
            v2 = v2 + v3 + v4
            v3 = v3 + v4 + v5
            v4 = v4 + v5 + v6
            v5 = v5 + v6 + v7
            v6 = v6 + v7 + v0
            v7 = v7 + v0 + v1
            v0 = u64(labs(i64(v0)))
        }
        i += 1
    } while (i < n)
    return hits + v0 + v1 + v2 + v3 + v4 + v5 + v6 + v7
}

@hot(k)
fn crowded(a: ptr<u64>, n: u64, k: u64) -> u64 {
    var x0: u64 = a[0]
    var x1: u64 = a[1]
    var x2: u64 = a[2]
    var x3: u64 = a[3]
    var x4: u64 = a[4]
    var x5: u64 = a[5]
    var x6: u64 = a[6]
    var x7: u64 = a[7]
    var x8: u64 = a[8]
    var x9: u64 = a[9]
    var x10: u64 = a[10]
    var x11: u64 = a[11]
    var x12: u64 = a[12]
    var s: u64 = 0
    var i: u64 = 0
    do {
        s += a[i] * x0 + x1 * x2 + x3 * x4 + x5 * x6 + x7 * x8 + x9 * x10 + x11 * x12
        i += 1
    } while (i < n)
    return s + k
}

@hot(p, q)
fn walk(base: ptr<u64>, other: ptr<u64>, n: u64) -> u64 {
    var p: ptr<u64> = base
    var q: ptr<u64> = other
    var s: u64 = 0
    var i: u64 = 0
    do {
        s += p[i] + q[i]
        i += 1
    } while (i < n)
    return s
}
