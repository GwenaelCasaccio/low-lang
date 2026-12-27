// slice<T> en ses deux parties (slices.py) : a.len, a[i], a.ptr, a[lo..hi], slice(p, n), une chaîne,
// un résultat slice (la paire), un appel qui rend une slice donné à un autre, une locale de longueur
// constante sans variable de longueur

fn count(s: slice<u8>, c: u8) -> u64 {
    var n: u64 = 0
    for (var i: u64 = 0; i < s.len; i += 1) {
        if (s[i] == c) {
            n += 1
        }
    }
    return n
}

fn rest(a: slice<u64>) -> slice<u64> {
    if (a.len == 0) {
        return a
    }
    return a[1..]
}

fn sum(a: slice<u64>) -> u64 {
    var t: u64 = 0
    var i: u64 = 0
    while (i < a.len) {
        t += a[i]
        i += 1
    }
    return t
}

fn f(p: ptr<u64>, n: u64, k: u64) -> u64 {
    var a: slice<u64> = slice(p, n)
    var b: slice<u64> = p[1..5]
    var r: u64 = sum(rest(a))
    r += b.len + u64(a.ptr[0])
    a = a[k..]
    r += sum(a[0..a.len]) + count("abca", 'a')
    if (b.len > 2) {
        b[0] = r
    }
    return r + sum(b)
}
