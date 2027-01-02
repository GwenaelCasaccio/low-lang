// ir.cl --validate (#931, P4) : chaque passe de @opt(...) qui change sa portée, prouvée sur les
// scalaires (inline, cse sans boucle) ; une passe qui ne change rien, sans preuve.

fn add(x: u64, y: u64) -> u64 {
    return x + y
}

fn clamp(x: i32, hi: i32) -> i32 {
    if (x > hi) {
        return hi
    }
    return x
}

@opt(inline(add))
fn one(a: u64, b: u64) -> u64 {
    var s: u64 = add(a, b)
    s = add(s, a)
    return s
}

@opt(inline(clamp), cse)
fn two(a: i32, b: i32) -> i32 {
    var u: i32 = clamp(a * b, 100)
    var v: i32 = a * b + u
    return v
}

fn three(a: u16, b: u16) -> u16 {
    var r: u16 = 0
    opt(cse) {
        var x: u16 = a ^ b
        var y: u16 = (a ^ b) & 255
        r = x + y
    }
    return r
}

@opt(try(inline(add)))
fn none(a: u64) -> u64 {
    return a + 1
}
