// h = mulhi(a, b) : mov rax, a ; mul b ; mov h, rdx (x86), umulh (aarch64) ; l = a * b ensuite : mov l, rax (products)
fn wide(a: u64, b: u64) -> u64 {
    var hi: u64 = mulhi(a, b)
    var lo: u64 = a * b
    if (hi == 0) {
        return lo
    }
    return hi ^ lo
}

fn high(a: u64, b: u64) -> u64 {
    return mulhi(a, b) + 1
}

fn by_constant(a: u64) -> u64 {
    var h: u64 = mulhi(a, 0x9E3779B97F4A7C15)
    return h
}

fn from_memory(p: ptr<u64>, i: u64, b: u64) -> u64 {
    var h: u64 = mulhi(p[i], b)
    var g: u64 = mulhi(b, p[i + 1])
    return h + g
}

fn both(a: u64, b: u64, out: ptr<u64>) -> u64 {
    var hi: u64 = mulhi(a, b)
    var lo: u64 = a * b
    out[0] = lo
    out[1] = hi
    var again: u64 = b * a
    return again + 3
}

fn tested(a: u64, b: u64) -> u64 {
    if (mulhi(a, b) != 0) {
        return 1
    }
    var s: u64 = 0
    for (var i: u64 = 0; i < a; i += 1) {
        s += mulhi(i, b)
    }
    return s
}

fn ranged(a: u64, b: u64) -> u64 {
    var hi: u64 = mulhi(a, b)
    var lo: u64 = a
    lo *= b
    return hi ^ lo
}
