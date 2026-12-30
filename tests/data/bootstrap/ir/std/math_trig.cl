// std.math sin / cos / tanh / log over arrays and scalars: vector selects, an i64x4 constant held in a
// variable, 0 - x on integer lanes, and a tail call with mixed float and integer arguments.
import std.math

fn s64(d: ptr<f64>, a: ptr<f64>, n: u64) {
    sin_all_f64(d, a, n)
    cos_all_f64(d, a, n)
    tanh_all_f64(d, a, n)
    log_all_f64(d, a, n)
}

fn one(x: f64) -> f64 {
    var y: f64 = sin(f64, x)
    return y + cos(f64, x)
}
