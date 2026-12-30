// exp(f32, x) of std.math on a scalar: fma, select and bitcast in the instance of _exp32.
import std.math

fn e32(x: f32) -> f32 {
    return exp(f32, x)
}

fn e32_twice(x: f32) -> f32 {
    var y: f32 = exp(f32, x)
    return exp(f32, y * 0.5)
}
