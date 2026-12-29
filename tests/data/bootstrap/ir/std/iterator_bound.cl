// A comptime parameter bound by an interface that takes types, comptime I: Iterator<T>: the bound
// with T replaced (generics._typed), Iterator<u64> or Iterator<Pair>, must be implemented by the
// type given; I.next(it) is then that type's method, and while (var x = I.next(it)) binds its
// Option, in registers (u64) or in memory (a struct).

import std.option
import std.iter

struct Pair { a: u64, b: u64 }

struct Down { left: u64 }

struct Pairs { at: u64, n: u64 }

impl Iterator<u64> for Down {
    fn next(it: mut ptr<Down>) -> Option<u64> {
        if (it[0].left == 0) {
            return Option.None
        }
        it[0].left -= 1
        return Option.Some(it[0].left)
    }
}

impl Iterator<Pair> for Pairs {
    fn next(it: mut ptr<Pairs>) -> Option<Pair> {
        if (it[0].at == it[0].n) {
            return Option.None
        }
        var q: Pair
        q.a = it[0].at
        q.b = it[0].at * 2
        it[0].at += 1
        return Option.Some(q)
    }
}

fn total(comptime T: type, comptime I: Iterator<T>, it: mut ptr<I>) -> u64 {
    var n: u64 = 0
    while (var x = I.next(it)) {
        n += 1
    }
    return n
}

fn sum_down(k: u64) -> u64 {
    var d: Down
    d.left = k
    return total(u64, Down, &d)
}

fn sum_pairs(k: u64) -> u64 {
    var s: Pairs
    s.at = 0
    s.n = k
    return total(Pair, Pairs, &s)
}
