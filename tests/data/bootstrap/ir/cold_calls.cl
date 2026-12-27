fn slow(a: u64, b: u64) -> u64 {
    return a ^ (b + 3)
}

fn note(p: ptr<u64>, a: u64) {
    p[a & 7] = a
}

fn f(p: ptr<u64>, n: u64, x: u64) -> u64 {
    var s: u64 = x
    var t: u64 = x + 1
    for (var i: u64 = 0; i < n; i += 1) {
        @cold
        if (p[i & 7] == 0) {
            s = slow(s, t)
            note(p, i)
            var u: u64 = slow(t, x)
            t = t + u
        }
        s = s + p[i & 7]
    }
    return s + t
}
