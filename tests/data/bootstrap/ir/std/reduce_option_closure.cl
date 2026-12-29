// std.reduce from a file: max(f32, ...) returns an Option<f32> (regunions, a float carrier) from a
// generic whose body holds `comptime U = 8`; count takes a closure, and sum_f32 (a schedule) is
// copied after that closure.

import std.option
import std.reduce

const N = 256
global a: [f32; N] align 64
global u: [u64; N] align 64

fn main() -> i32 {
    var m: Option<f32> = max(f32, a, N)
    var r: i32 = 0
    if (m.tag == Option.Some) {
        r = i32(m.Some)
    }
    var lo: Option<u64> = min(u64, u, N)
    if (lo.tag == Option.None) {
        return 1
    }
    var xs: slice<f32> = slice(a, N)
    var k: u64 = count(f32, xs, |x| x > 10.0)
    var s: f32 = sum_f32(a, N)
    return r + i32(k) + i32(s) + i32(lo.Some)
}
