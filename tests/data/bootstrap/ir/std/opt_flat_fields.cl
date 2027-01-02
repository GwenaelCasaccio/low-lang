// flatten(it) d'un itérateur qui tient une slice<T> (slices._laid_out : it.s.ptr, it.s.len) ou
// une union à niche (Option<ptr<T>> : it.o.Some seul)

import std.iter
import std.option

struct Each {
    s: slice<u64>
    i: u64
}

impl Iterator<u64> for Each {
    fn next(it: mut ptr<Each>) -> Option<u64> {
        var i: u64 = it[0].i
        if (i >= it[0].s.len) {
            return Option.None
        }
        it[0].i = i + 1
        return Option.Some(it[0].s[i])
    }
}

fn total(a: slice<u64>) -> u64 {
    var it: Each
    it.s = a
    it.i = 0
    var t: u64 = 0
    @opt(try(flatten(it)))
    while (var x = next(&it)) {
        t += x
    }
    return t
}

struct From {
    o: Option<ptr<u64>>
    i: u64
    n: u64
}

impl Iterator<u64> for From {
    fn next(it: mut ptr<From>) -> Option<u64> {
        var i: u64 = it[0].i
        if (i >= it[0].n) {
            return Option.None
        }
        it[0].i = i + 1
        var q: ptr<u64> = it[0].o.Some
        return Option.Some(q[i])
    }
}

fn summed(p: ptr<u64>, n: u64) -> u64 {
    var it: From
    it.o.Some = p
    it.i = 0
    it.n = n
    var t: u64 = 0
    @opt(try(flatten(it)))
    while (var x = next(&it)) {
        t += x
    }
    return t
}
