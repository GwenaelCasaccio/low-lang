// A slice given where a generic takes a pair `a: ptr<T>, n: u64` (generics.aligned): the
// instance is made as usual, and slices.pairs writes the pointer and the length in its call.

import std.reduce

fn total(comptime T: type, a: ptr<T>, n: u64) -> T {
    var s: T = 0
    for (var i: u64 = 0; i < n; i += 1) {
        s += a[i]
    }
    return s
}

global g: [u64; 64] align 64
global h: [f32; 64] align 64

fn main() -> i32 {
    var xs: slice<u64> = slice(g, 64)
    var k: u64 = total(u64, xs)
    k += total(u64, xs[2..10])
    var fs: slice<f32> = slice(h, 64)
    k += count(f32, fs, |x| x > 10.0)
    return i32(k)
}
