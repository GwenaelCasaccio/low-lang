// Option<f32> and Option<f64> in registers (regunions): the tag and one float carrier, `o.f`,
// returned as (u8, f32); None writes 0.0 in the carrier.

import std.option

global a: [f32; 8]
global d: [f64; 4]

fn first(n: u64) -> Option<f32> {
    if (n == 0) {
        return Option.None
    }
    return Option.Some(a[0])
}

fn scaled(x: f64, ok: u64) -> Option<f64> {
    if (ok == 0) {
        return Option.None
    }
    var r: Option<f64> = Option.Some(x * 2.0)
    return r
}

fn either(o: Option<f32>, fallback: f32) -> f32 {
    if (o.tag == Option.Some) {
        return o.Some
    }
    return fallback
}

fn twice(n: u64) -> Option<f32> {
    var x: f32 = first(n)?
    return Option.Some(x + x)
}

fn main() -> i32 {
    var m: Option<f32> = first(8)
    var k: f32 = either(m, 1.0)
    var t: Option<f32> = twice(3)
    if (t.tag == Option.Some) {
        k += t.Some
    }
    var s: Option<f64> = scaled(d[1], 1)
    if (s.tag == Option.None) {
        return 1
    }
    m = Option.None
    k += either(m, 2.0)
    return i32(k) + i32(s.Some)
}
