// @opt(sroa(v)): the fields of a local struct held by value in variables; try(sroa(w)) refused
// (its address goes to a call) and reported, w left in memory; one() is optimized after keep()
// and sum() come first in the callees-first order.

struct S {
    a: u64
    b: u64
    c: u32
}

fn keep(s: ptr<S>) -> u64 {
    return s[0].a + 1
}

@opt(sroa(v), try(sroa(w)))
fn sum(n: u64) -> u64 {
    var v: S
    var w: S
    var x: u64 = 3
    v.a = n
    v.b = 2
    w.a = n
    for (var i: u64 = 0; i < n; i += 1) {
        v.b += v.a + x
        if (v.b > 100) {
            v.a = 1
        }
    }
    return v.a + v.b + keep(&w)
}

@opt(sroa(p))
fn one(k: u64) -> u64 {
    var p: S
    p.c = u32(k)
    p.a = k + 1
    return u64(p.c) + p.a
}
