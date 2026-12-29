// max(T, xs) on a slice: the generic max of std.reduce, not the operator max(x, y).
import std.reduce

fn top(xs: slice<i16>) -> i16 {
    var m: Option<i16> = max(i16, xs)
    if (m.tag == Option.None) {
        return 0
    }
    return m.Some
}

fn where_max(xs: slice<u8>) -> u64 {
    var q: Option<u64> = argmax(u8, xs)
    if (q.tag == Option.None) {
        return 0
    }
    return q.Some
}

fn wide_sum(a: ptr<u32>, n: u64) -> u64 {
    var s: u32 = 0
    var o: bool = 0
    s, o = sum_overflow(u32, a, n)
    return u64(s) + u64(o)
}
