// The file's own interface (an impl for a struct, one never reached) next to std.hash's impls:
// the methods of both, renamed Type__f, in Python's order.

import std.hash

struct Pt {
    x: u64
    y: u64
}

interface Size {
    fn size(p: ptr<Self>) -> u64
}

impl Size for Pt {
    fn size(p: ptr<Pt>) -> u64 {
        return p[0].x * p[0].y
    }
}

impl Size for u8 {
    fn size(p: ptr<u8>) -> u64 {
        return 1
    }
}

fn area(comptime T: Size, p: ptr<T>) -> u64 {
    return T.size(p) + 1
}

fn twice(comptime K: Hash, k: K) -> u64 {
    return K.hash(k) + K.hash(k)
}

fn main(p: ptr<Pt>, k: u64) -> u64 {
    return area(Pt, p) + twice(u64, k)
}
