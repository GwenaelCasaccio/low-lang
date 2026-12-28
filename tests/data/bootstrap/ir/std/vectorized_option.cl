// An Option returned by a function whose @vectorize while is unrolled (regunions.rewrite walks past
// its overflow(wrap) mode): the result in two registers, generic or not.

import std.option

fn find(comptime T: type, a: ptr<T>, n: u64, x: T) -> Option<u64> {
    var i: u64 = 0
    @vectorize(unroll = 4)
    while (i < n && a[i] != x) {
        i += 1
    }
    if (i == n) {
        return Option.None
    }
    return Option.Some(i)
}

fn user(a: ptr<u8>, n: u64, x: u8) -> u64 {
    var o: Option<u64> = find(u8, a, n, x)
    if (o.tag == Option.Some) {
        return 1
    }
    return 0
}

fn find_plain(a: ptr<u8>, n: u64, x: u8) -> Option<u64> {
    var i: u64 = 0
    @vectorize(unroll = 4)
    while (i < n && a[i] != x) {
        i += 1
    }
    if (i == n) {
        return Option.None
    }
    return Option.Some(i)
}

fn user_plain(a: ptr<u8>, n: u64, x: u8) -> u64 {
    var o: Option<u64> = find_plain(a, n, x)
    if (o.tag == Option.Some) {
        return 1
    }
    return 0
}
