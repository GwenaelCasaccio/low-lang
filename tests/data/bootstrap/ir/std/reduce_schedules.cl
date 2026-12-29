// import std.reduce: its schedules (sum_f32 = sum(T = f32, U = 4)...) name generic functions; their
// instances are made after the calls of the bodies and before those of the instances, then dropped
// when no call names them (base_only). The reductions of an instance (sum(i in 0..n, unroll = U))
// are written out like those of a function.

import std.reduce

fn twice(comptime T: type, a: ptr<T>, n: u64) -> T {
    return dot(T, a, a, n)
}

fn main_like(a: ptr<u32>, b: ptr<u64>, c: ptr<f32>, n: u64) -> u64 {
    var x: u32 = sum(u32, a, n)
    var y: u64 = twice(u64, b, n)
    var z: f32 = dot(f32, c, c, n)
    return u64(x) + y + u64(z) + sum(u64, b, n)
}
