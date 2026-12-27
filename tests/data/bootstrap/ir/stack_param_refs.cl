// &h d'un paramètre passé par la pile : il reste dans sa case d'arrivée
fn setp(q: ptr<u64>, v: u64) {
    q[0] = v
}

fn eight(a: u64, b: u64, c: u64, d: u64, e: u64, f: u64, g: u64, h: u64) -> u64 {
    if (h == 0) {
        h = 5
    }
    if (a > b) {
        setp(&h, c + d)
    }
    return h + e + f + g
}


fn seven(a: u64, b: u64, c: u64, d: u64, e: u64, f: u64, g: u64) -> u64 {
    setp(&g, a)
    return g
}

fn both(a: u64, b: u64, c: u64, d: u64, e: u64, f: u64, g: u64, h: u64) -> u64 {
    var q: ptr<u64> = &g
    var r: ptr<u64> = &h
    setp(q, b)
    setp(r, q[0] + c)
    return g * h + a
}

fn loop_addr(a: u64, b: u64, c: u64, d: u64, e: u64, f: u64, g: u64, h: u64) -> u64 {
    var s: u64 = 0
    for (var i: u64 = 0; i < a; i += 1) {
        setp(&h, i)
        s += h + g
    }
    return s
}
