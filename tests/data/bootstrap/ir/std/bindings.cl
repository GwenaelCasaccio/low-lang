// while (var x = next(&it)) and if (var x = find(a, n, k)) (bindings.expand): an Option<T> variable
// x__o1, its call before the loop and again at its end, its tag tested; x read only is x__o1.Some
// itself, x written gets its own copy; a name used elsewhere in the function becomes x__2.
// next(&it) is the method of the type it points to (generics.ADVANCE): Up__next.

import std.iter

struct Up {
    i: u64
    n: u64
}

impl Iterator<u64> for Up {
    fn next(it: mut ptr<Up>) -> Option<u64> {
        var i: u64 = it[0].i
        if (i < it[0].n) {
            it[0].i = i + 1
            return Option.Some(i * 3)
        }
        return Option.None
    }
}

fn find(a: ptr<u64>, n: u64, k: u64) -> Option<u64> {
    for (var i: u64 = 0; i < n; i += 1) {
        if (a[i] == k) {
            return Option.Some(i)
        }
    }
    return Option.None
}

fn total(a: ptr<u64>, n: u64) -> u64 {
    var it: Up
    it.i = 0
    it.n = n
    var x: u64 = 5
    var s: u64 = x
    while (var x = next(&it)) {
        x = x + 1
        s = s ^ x
        if (var j = find(a, n, s)) {
            s = s + j
        } else {
            s = s + 7
        }
    }
    return s
}
