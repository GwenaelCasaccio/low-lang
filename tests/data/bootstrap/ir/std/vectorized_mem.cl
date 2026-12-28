// std.mem compare: @vectorize(unroll = 4) inside a generic function, unfolded in its instances
// (compare__u8, compare__i64) with the concrete element types.

import std.mem

fn same(a: ptr<u8>, b: ptr<u8>, n: u64) -> i64 {
    return compare(u8, a, b, n)
}

fn order(a: ptr<i64>, b: ptr<i64>, n: u64) -> i64 {
    return compare(i64, a, b, n)
}
