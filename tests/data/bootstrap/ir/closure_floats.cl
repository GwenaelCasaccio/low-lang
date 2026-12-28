// A closure that captures a float ([k], k: f32 or f64): the capture an extra parameter of the
// closure and of the generic's instance, in an xmm / v register.

fn apply(comptime T: type, dst: ptr<T>, a: ptr<T>, n: u64, comptime f: fn(T) -> T) {
    for (var i: u64 = 0; i < n; i += 1) {
        dst[i] = f(a[i])
    }
}

fn scale(a: ptr<f32>, c: ptr<f32>, n: u64, k: f32) {
    apply(f32, c, a, n, |x| [k] x * k + 1.0)
}

fn shift(a: ptr<f64>, c: ptr<f64>, n: u64, k: f64) {
    apply(f64, c, a, n, |x| [k] x - k)
}
