// le 7e entier et au-delà (System V) : stores [rsp + 8k] avant l'appel, outgoing au bas du cadre,
// chargés après le prologue chez l'appelée, stack_args dans l'IR ; aarch64 : huit registres

fn put(t: ptr<u64>, h: ptr<u64>, kind: u64, start: u64, end: u64, line: u64, column: u64) {
    t[0] = kind + start
    h[0] = end + line * column
}

fn node(t: ptr<u64>, kind: u64, ln: u64, a: u64, b: u64, c: u64, d: u64, e: u64) -> u64 {
    put(t, t, kind, ln, a, b, c)
    var x: u64 = d + e
    put(t, t, x, e, d, c, b + 1)
    return x + d
}

fn many(t: ptr<u64>, n: u64) -> u64 {
    var s: u64 = 0
    for (var i: u64 = 0; i < n; i += 1) {
        s += node(t, i, s, 1, 2, 3, t[i], i * 2)
    }
    return s
}
