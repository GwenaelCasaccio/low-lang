// A schedule of an imported generic called by its name (schedule sum_f32 = sum(T = f32, U = 4)
// in std.reduce): the instance sum__f32 is made first, then copied with U = 4 under the name
// sum_f32, after the instances; its loop contracts are the schedule's (vs_c stays out of them).

import std.reduce

global a: [f32; 256] align 64
global b: [f32; 256] align 64
global w: [u64; 256] align 64

fn main() -> i32 {
    var s: f32 = sum_f32(a, 256)
    s = s + dot_f32(a, b, 256)
    var t: u64 = sum_u64(w, 256)
    return i32(s) + i32(t)
}
