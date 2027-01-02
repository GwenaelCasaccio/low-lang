// sroa(v) d'une struct qui tient une slice<T> (slices._laid_out : v.s.ptr, v.s.len, deux
// variables) ou une union à niche (exprs._register_union : Option<ptr<T>>, sa charge seule)

import std.option

struct V {
    s: slice<u64>
    k: u64
}

struct N {
    o: Option<ptr<u64>>
    k: u64
}

@opt(try(sroa(v)))
fn walk(a: slice<u64>, n: u64) -> u64 {
    var v: V
    v.s = a
    v.k = n
    var t: u64 = 0
    for (var i: u64 = 0; i < v.s.len; i += 1) {
        t += v.s[i] + v.k
    }
    return t
}

@opt(try(sroa(v)))
fn lengths(a: slice<u64>, n: u64) -> u64 {
    var v: V
    v.s = a
    v.k = n
    return v.k + v.s.len
}

@opt(try(sroa(v)))
fn maybe(p: ptr<u64>, n: u64) -> u64 {
    var v: N
    v.o.Some = p
    v.k = n
    var q: ptr<u64> = v.o.Some
    return q[0] + v.k
}
