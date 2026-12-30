// exp_all, exp_fast_all, log_all of std.math: vectors with integer constants (vpand [.LCk], dup),
// float masks (vcmpps, fcmgt / fcmeq + mvn), popcount of a mask (addv), the scalar rest by calls.
import std.math

fn e32(d: ptr<f32>, a: ptr<f32>, n: u64) {
    exp_all_f32(d, a, n)
    exp_fast_all_f32(d, a, n)
    log_all_f32(d, a, n)
}

fn e64(d: ptr<f64>, a: ptr<f64>, n: u64) {
    exp_all_f64(d, a, n)
    exp_fast_all_f64(d, a, n)
}
