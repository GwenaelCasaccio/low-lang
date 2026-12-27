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

// e vit à travers des appels à une fonction C (elle écrit tous les caller-saved) sans registre
// callee-saved libre : laissé où l'appelant l'a mis, sa case [rsp + entry_offset] dans le cadre
// (exprs : spills[name] = entry_offset)
extern fn labs(x: i64) -> i64

fn keep(t: ptr<i64>, kd: i64, ln: i64, a: i64, b: i64, c: i64, d: i64, e: i64) -> i64 {
    var id: i64 = labs(kd)
    var u: i64 = labs(ln)
    t[1] = labs(a)
    t[2] = labs(b)
    t[3] = labs(c)
    t[4] = labs(d)
    return id + u + t[0] + kd + ln + a + b + c + d + e
}
