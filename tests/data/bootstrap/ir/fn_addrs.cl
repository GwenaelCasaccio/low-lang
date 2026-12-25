// &f, f une fonction : son adresse (lea [rip + f], adrp + add :lo12:f) ; fn(...) : une adresse de
// 64 bits sans signe, convertie, comparée, rangée dans une table ; une variable du même nom cache f
fn add1(a: u64, b: u64, c: u64, d: u64, e: u64, g: u64) {
    var x: u64 = a + 1
}

fn one(a: u64) -> u64 {
    return a + 1
}

fn take(f: fn(u64, u64, u64, u64, u64, u64), n: u64) -> u64 {
    var w: u64 = u64(f)
    return w + n
}

fn give(x: u64) -> u64 {
    return take(&add1, x)
}

fn table(t: ptr<fn(u64) -> u64>, x: u64) -> u64 {
    t[0] = &one
    return u64(t[x])
}

fn same(h: fn(u64) -> u64, x: u64) -> u64 {
    if (u64(h) == x) {
        return 1
    }
    var g: fn(u64) -> u64 = h
    return u64(g) >> 3
}

fn hide(x: u64) -> u64 {
    var one: u64 = x
    return one
}
